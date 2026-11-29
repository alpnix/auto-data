#!/usr/bin/env bash
# Deploy the hosted bring-your-own-key demo to Vercel (production).
#
#   scripts/deploy_vercel.sh            # project "auto-data-c2i" -> auto-data-c2i.vercel.app
#   VERCEL_PROJECT=my-copy scripts/deploy_vercel.sh
#   VERCEL_SCOPE=<team> scripts/deploy_vercel.sh   # first deploy, if your account has several teams
#
# Vercel only reads requirements.txt, and the repo's one pulls in torch and Milvus for local
# runs. So this builds a clean copy in a temp dir with an allow-list of files (never .env,
# results/ or data/vectordb/), swaps in deploy/requirements-vercel.txt, serves static/ from
# public/, and deploys that. No server-side API keys are set: visitors bring their own.
# Needs the Vercel CLI, logged in (`vercel login`).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PROJECT="${VERCEL_PROJECT:-auto-data-c2i}"
SCOPE=(); [ -n "${VERCEL_SCOPE:-}" ] && SCOPE=(--scope "$VERCEL_SCOPE")
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

copy() { rsync -a --exclude '__pycache__' --exclude '*.pyc' --exclude '.DS_Store' "$ROOT/$1" "$STAGE/$(dirname "$1")/"; }
mkdir -p "$STAGE/agents" "$STAGE/config" "$STAGE/public"
copy app.py
copy agents/__init__.py
copy agents/research
copy core
copy config/pipeline_config.py   # sample config: the hosted default dataset
copy templates
copy static
cp -R "$STAGE/static" "$STAGE/public/static"   # served by Vercel's CDN
cp "$ROOT/deploy/requirements-vercel.txt" "$STAGE/requirements.txt"
cp "$ROOT/deploy/vercel.json" "$STAGE/vercel.json"
echo "3.12" > "$STAGE/.python-version"

# Reuse the local project link (.vercel/ is gitignored) or create it on first deploy.
if [ -f "$ROOT/.vercel/project.json" ]; then
  cp -R "$ROOT/.vercel" "$STAGE/.vercel"
else
  (cd "$STAGE" && vercel link --yes --project "$PROJECT" ${SCOPE[@]+"${SCOPE[@]}"})
  cp -R "$STAGE/.vercel" "$ROOT/.vercel"
fi

echo "Staged files:"; (cd "$STAGE" && find . -type f -not -path './.vercel/*' | sort | sed 's/^/  /')
(cd "$STAGE" && vercel deploy --prod --yes)
