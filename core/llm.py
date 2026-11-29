"""
LLM access shared by the data agent (agents/harness) and the setup agent (agents/setup).

Three provider families are supported behind one tiny interface:
  anthropic  Claude via the official Anthropic SDK, authenticated with ANTHROPIC_API_KEY
  openai     any OpenAI-compatible HTTP API (OpenAI, DeepSeek), authenticated with an API key
  bedrock  Amazon Bedrock via the Converse API, authenticated with normal AWS credentials
           (AWS_PROFILE / access keys / instance role) — or, if AWS_BEARER_TOKEN_BEDROCK is
           set, via Bedrock's OpenAI-compatible endpoint with that key

Components:
  MODEL_CONFIGS         registry of supported chat models and how to reach them
  get_available_models  models that can be used right now (key or AWS credentials present)
  build_llm_client      returns an object with .complete(system, user, max_tokens) -> str
  HOSTED / KEY_NAMES    hosted mode and the credential names a visitor may supply per request

Credentials ("keys") are looked up in a per-request dict first (keys a visitor typed into the
web UI), then in the environment / .env. In hosted mode (the public Vercel deployment) the
environment is never consulted: only the visitor's own keys are used, so the server's AWS role
or any server-side variable can't be spent by visitors.
  chat_text / chat_json one call returning text, or parsed JSON (None if not valid JSON)
  client.usage          per-client running totals: calls, input_tokens, output_tokens
  estimate_cost         USD estimate for a usage dict from MODEL_CONFIGS[...]["price"]
"""

import json
import os
from typing import Dict, List, Optional

from dotenv import load_dotenv

load_dotenv()

# Hosted = the public deployment (Vercel sets VERCEL=1). AUTO_DATA_HOSTED=1 forces it locally for testing.
HOSTED = bool(os.getenv("VERCEL")) or os.getenv("AUTO_DATA_HOSTED") == "1"

# Credential names a request may carry (anything else in a request's key dict is ignored).
KEY_NAMES = (
    "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY",
    "AWS_BEARER_TOKEN_BEDROCK", "AWS_REGION",
    "SERPER_API_KEY", "GOOGLE_CUSTOM_SEARCH_KEY", "GOOGLE_CSE_ID",
)

# provider "openai": base_url + env_keys (first non-empty env var is the API key).
# provider "bedrock": the key is the Bedrock model / inference-profile id.
# use_completion_tokens: newer OpenAI models reject max_tokens in favour of max_completion_tokens.
# price: (USD per 1M input tokens, USD per 1M output tokens), on-demand list price as of 2026-11-24.
#   Claude direct: Anthropic's published API pricing.
#   Nova: third-party aggregator listings of Bedrock on-demand rates (AWS's page renders prices in JS).
#   Bedrock Claude 4.5 "us." profiles: INFERRED as the reported global rate ($1/$5, $3/$15) + ~10% geo
#   premium, not read from AWS - confirm on the Bedrock pricing page before quoting.
#   DeepSeek V3.2, gpt-oss-120b/20b, Gemma 3 27B, Llama 3.3 70B: AWS Price List API (AmazonBedrock,
#   us-east-1, on-demand standard tier), read 2026-11-28. The same API lists Bedrock Claude Haiku 4.5
#   "Regional" at $1.10/$5.50, matching the inferred rate below.
#   Missing price = cost not estimated (tokens are still counted).
MODEL_CONFIGS: Dict[str, Dict] = {
    # ── Amazon Bedrock (cheapest first) ──
    "us.amazon.nova-micro-v1:0":                      {"provider": "bedrock", "label": "Bedrock · Nova Micro", "price": (0.035, 0.14)},
    "us.amazon.nova-lite-v1:0":                       {"provider": "bedrock", "label": "Bedrock · Nova Lite", "price": (0.06, 0.24)},
    "us.amazon.nova-pro-v1:0":                        {"provider": "bedrock", "label": "Bedrock · Nova Pro", "price": (0.80, 3.20)},
    "us.anthropic.claude-haiku-4-5-20251001-v1:0":    {"provider": "bedrock", "label": "Bedrock · Claude Haiku 4.5", "price": (1.10, 5.50)},
    "us.anthropic.claude-sonnet-4-5-20250929-v1:0":   {"provider": "bedrock", "label": "Bedrock · Claude Sonnet 4.5", "price": (3.30, 16.50)},
    "deepseek.v3.2":                                  {"provider": "bedrock", "label": "Bedrock · DeepSeek V3.2", "price": (0.62, 1.85)},
    "openai.gpt-oss-120b-1:0":                        {"provider": "bedrock", "label": "Bedrock · OpenAI gpt-oss-120b", "price": (0.15, 0.60)},
    "us.meta.llama3-3-70b-instruct-v1:0":             {"provider": "bedrock", "label": "Bedrock · Llama 3.3 70B", "price": (0.72, 0.72)},
    "openai.gpt-oss-20b-1:0":                         {"provider": "bedrock", "label": "Bedrock · OpenAI gpt-oss-20b", "price": (0.07, 0.30)},
    "google.gemma-3-27b-it":                          {"provider": "bedrock", "label": "Bedrock · Google Gemma 3 27B", "price": (0.23, 0.38)},
    # ── Direct APIs ──
    "claude-haiku-5-5":  {"provider": "anthropic", "label": "Claude Haiku 5.5 (direct)", "env_keys": ["ANTHROPIC_API_KEY"],
                          "price": (0.10, 0.50)},
    "claude-sonnet-5-5": {"provider": "anthropic", "label": "Claude Sonnet 5.5 (direct)", "env_keys": ["ANTHROPIC_API_KEY"],
                          "fallbacks": True, "price": (2.00, 10.00)},
    "claude-opus-5-5":   {"provider": "anthropic", "label": "Claude Opus 5.5 (direct)", "env_keys": ["ANTHROPIC_API_KEY"],
                          "fallbacks": True, "price": (4.00, 20.00)},
    "deepseek-chat": {"provider": "openai", "label": "DeepSeek Chat (direct)", "base_url": "https://api.deepseek.com",
                      "env_keys": ["DEEPSEEK_API_KEY", "DEEPSEEK_API"]},
    "gpt-4o-mini":   {"provider": "openai", "label": "OpenAI GPT-4o Mini", "base_url": None, "env_keys": ["OPENAI_API_KEY"]},
    "gpt-5-nano":    {"provider": "openai", "label": "OpenAI GPT-5 Nano", "base_url": None, "env_keys": ["OPENAI_API_KEY"],
                      "use_completion_tokens": True},
}

DEFAULT_MODEL = "us.amazon.nova-lite-v1:0"


# ── credential discovery ─────────────────────────────────────────────────────

def get_key(name: str, keys: Optional[Dict] = None) -> Optional[str]:
    """`name` from the request's keys, else (not hosted) from the environment."""
    value = (keys or {}).get(name)
    if value:
        return value
    return None if HOSTED else (os.getenv(name) or None)


def _aws_region(keys: Optional[Dict] = None) -> str:
    return get_key("AWS_REGION", keys) or (None if HOSTED else os.getenv("AWS_DEFAULT_REGION")) or "us-east-1"


def _api_key_for(cfg: Dict, keys: Optional[Dict] = None) -> Optional[str]:
    return next((v for v in (get_key(k, keys) for k in cfg.get("env_keys", [])) if v), None)


def _aws_credentials_present(keys: Optional[Dict] = None) -> bool:
    """True if a Bedrock API key is given, or (not hosted) boto3 can resolve credentials
    (env vars, AWS_PROFILE, ~/.aws, instance role)."""
    if get_key("AWS_BEARER_TOKEN_BEDROCK", keys):
        return True
    if HOSTED:
        return False
    try:
        import boto3
        return boto3.Session().get_credentials() is not None
    except Exception:
        return False


def _is_available(cfg: Dict, keys: Optional[Dict] = None) -> bool:
    return _aws_credentials_present(keys) if cfg["provider"] == "bedrock" else bool(_api_key_for(cfg, keys))


def get_available_models(keys: Optional[Dict] = None) -> List[Dict]:
    """Models that can actually be used right now, in registry order."""
    return [{"id": mid, "label": cfg["label"], "provider": cfg["provider"]}
            for mid, cfg in MODEL_CONFIGS.items() if _is_available(cfg, keys)]


# ── clients ──────────────────────────────────────────────────────────────────

class _UsageMixin:
    """Running token totals for one client instance (one pipeline run / one setup call)."""

    def _init_usage(self):
        self.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}

    def _record(self, input_tokens, output_tokens):
        self.usage["calls"] += 1
        self.usage["input_tokens"] += int(input_tokens or 0)
        self.usage["output_tokens"] += int(output_tokens or 0)


def estimate_cost(model_id: str, usage: Dict) -> Optional[float]:
    """USD estimate from list prices; None if the model has no price in MODEL_CONFIGS."""
    price = MODEL_CONFIGS.get(model_id, {}).get("price")
    if not price or not usage:
        return None
    return (usage.get("input_tokens", 0) * price[0] + usage.get("output_tokens", 0) * price[1]) / 1_000_000


class OpenAICompatClient(_UsageMixin):
    """OpenAI SDK against any compatible endpoint (OpenAI, DeepSeek, Bedrock's /openai/v1)."""

    def __init__(self, model_id: str, api_key: str, base_url: Optional[str], use_completion_tokens: bool = False):
        from openai import OpenAI
        self.client = OpenAI(api_key=api_key, base_url=base_url)
        self.model_id = model_id
        self.token_param = "max_completion_tokens" if use_completion_tokens else "max_tokens"
        self._init_usage()

    def complete(self, system: str, user: str, max_tokens: int) -> str:
        response = self.client.chat.completions.create(
            model=self.model_id,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            **{self.token_param: max_tokens},
        )
        u = response.usage
        self._record(getattr(u, "prompt_tokens", 0), getattr(u, "completion_tokens", 0))
        return response.choices[0].message.content or ""


class AnthropicClient(_UsageMixin):
    """Claude via the official Anthropic SDK (Messages API).

    Current Claude models think adaptively and thinking tokens count against max_tokens, so the
    caller's budget (sized for the visible answer) gets fixed headroom on top. Effort is "low":
    extraction and config drafting don't benefit from deep reasoning.
    """

    THINKING_HEADROOM = 8000

    def __init__(self, model_id: str, api_key: str, fallbacks: bool = False):
        import anthropic
        self.client = anthropic.Anthropic(api_key=api_key)
        self.model_id = model_id
        self.fallbacks = fallbacks
        self._init_usage()

    def complete(self, system: str, user: str, max_tokens: int) -> str:
        kwargs = dict(
            model=self.model_id,
            max_tokens=max_tokens + self.THINKING_HEADROOM,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": "low"},
        )
        if self.fallbacks:
            # On a safety-classifier decline, the API re-runs the request on a fallback model.
            response = self.client.beta.messages.create(
                betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
        else:
            response = self.client.messages.create(**kwargs)
        # output_tokens includes thinking tokens, which are billed as output.
        self._record(response.usage.input_tokens, response.usage.output_tokens)
        if response.stop_reason == "refusal":
            return ""
        return "".join(block.text for block in response.content if block.type == "text")


class BedrockClient(_UsageMixin):
    """Amazon Bedrock Converse API with SigV4 (standard AWS credential chain)."""

    def __init__(self, model_id: str, region: str):
        import boto3
        self.client = boto3.client("bedrock-runtime", region_name=region)
        self.model_id = model_id
        self._init_usage()

    def complete(self, system: str, user: str, max_tokens: int) -> str:
        response = self.client.converse(
            modelId=self.model_id,
            system=[{"text": system}],
            messages=[{"role": "user", "content": [{"text": user}]}],
            inferenceConfig={"maxTokens": max_tokens, "temperature": 0},
        )
        usage = response.get("usage", {})
        self._record(usage.get("inputTokens"), usage.get("outputTokens"))
        return "".join(part.get("text", "") for part in response["output"]["message"]["content"])


def build_llm_client(model_id: str, keys: Optional[Dict] = None):
    """Client for `model_id`; raises ValueError if the model is unknown or has no credentials.
    `keys` are per-request credentials (see get_key)."""
    cfg = MODEL_CONFIGS.get(model_id)
    if not cfg:
        raise ValueError(f"Unknown model: {model_id}")
    if cfg["provider"] == "bedrock":
        region = _aws_region(keys)
        bearer = get_key("AWS_BEARER_TOKEN_BEDROCK", keys)
        if bearer:
            return OpenAICompatClient(model_id, bearer, f"https://bedrock-runtime.{region}.amazonaws.com/openai/v1")
        if not _aws_credentials_present(keys):
            raise ValueError(f"No AWS credentials for {model_id} (set AWS_PROFILE or AWS_BEARER_TOKEN_BEDROCK)")
        return BedrockClient(model_id, region)
    api_key = _api_key_for(cfg, keys)
    if not api_key:
        raise ValueError(f"No API key for {model_id} (tried {cfg['env_keys']})")
    if cfg["provider"] == "anthropic":
        return AnthropicClient(model_id, api_key, cfg.get("fallbacks", False))
    return OpenAICompatClient(model_id, api_key, cfg.get("base_url"), cfg.get("use_completion_tokens", False))


# ── calls ────────────────────────────────────────────────────────────────────

def chat_text(client, model_id: str, system: str, user: str, max_tokens: int) -> str:
    """Single completion; returns the text with any ``` fences stripped."""
    text = client.complete(system, user, max_tokens)
    if "```" in text:
        text = text.split("```", 2)[1]
        text = text.split("\n", 1)[1] if text.startswith(("json", "python")) else text
    return text.strip()


def chat_json(client, model_id: str, system: str, user: str, max_tokens: int) -> Optional[Dict]:
    """Like chat_text but parsed as JSON; None if the reply is not valid JSON. API errors propagate."""
    try:
        return json.loads(chat_text(client, model_id, system, user, max_tokens))
    except json.JSONDecodeError:
        return None
