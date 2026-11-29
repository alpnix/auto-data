"""
Offline tests for the shared data-agent harness: a fake LLM and fake web tools, no network.

  python -m unittest tests.test_harness -v
"""

import json
import unittest

from agents.harness.loop import merge, parse_reply, run_entity
from agents.harness.task import Budget, FieldSpec, Task


class FakeTools:
    usd_per_search = 0.001

    def __init__(self):
        self.searched, self.fetched = [], []

    def search(self, query):
        self.searched.append(query)
        return [{"title": f"hit for {query}", "url": f"https://example.edu/{len(self.searched)}", "snippet": "..."}]

    def fetch(self, url):
        self.fetched.append(url)
        return "Jane Doe received her PhD from Cornell University. " * 10


class FakeClient:
    """Returns the scripted replies in order (the last one repeats)."""

    def __init__(self, replies):
        self.replies, self.calls = list(replies), 0
        self.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}

    def complete(self, system, user, max_tokens):
        self.calls += 1
        self.usage["calls"] += 1
        self.usage["input_tokens"] += 1000
        self.usage["output_tokens"] += 100
        reply = self.replies[min(self.calls - 1, len(self.replies) - 1)]
        return reply if isinstance(reply, str) else json.dumps(reply)


def make_task(max_rounds=3):
    return Task(
        name="research", instructions="test", entities=[{"name": "Jane Doe"}],
        fields=[FieldSpec("phd"), FieldSpec("email")],
        budget=Budget(max_rounds=max_rounds, max_pages=10, pages_per_round=2, queries_per_round=2),
        entity_id=lambda e: e["name"], seed_queries=lambda e: [f"{e['name']} profile", f"{e['name']} cv"],
    )


def reply(phd, phd_c, email, email_c, queries=("next search",), urls=()):
    return {"answers": {"phd": phd, "email": email}, "confidence": {"phd": phd_c, "email": email_c},
            "next": {"queries": list(queries), "urls": list(urls)}}


class MergeTests(unittest.TestCase):
    def test_keeps_most_confident_value(self):
        a, c = {"phd": "Cornell"}, {"phd": 0.9}
        merge(a, c, {"phd": "Harvard"}, {"phd": 0.5}, ["phd"])
        self.assertEqual(a["phd"], "Cornell")
        merge(a, c, {"phd": "Cornell University"}, {"phd": 1.0}, ["phd"])
        self.assertEqual(a["phd"], "Cornell University")

    def test_not_found_never_replaces_a_real_value(self):
        a, c = {"email": "jd@example.edu"}, {"email": 0.6}
        merge(a, c, {"email": "Not available"}, {"email": 1.0}, ["email"])
        self.assertEqual(a["email"], "jd@example.edu")

    def test_unpacks_echoed_value_confidence_pairs(self):
        a, c = {}, {}
        merge(a, c, {"phd": ["Cornell University", 0.9]}, {}, ["phd"])
        self.assertEqual((a["phd"], c["phd"]), ("Cornell University", 0.9))

    def test_bad_confidence_counts_as_zero(self):
        a, c = {}, {}
        merge(a, c, {"phd": "Cornell"}, {"phd": "high"}, ["phd"])
        self.assertEqual(c["phd"], 0.0)


class ParseTests(unittest.TestCase):
    def test_prefers_the_object_with_answers(self):
        text = 'Plan: {"queries": ["x"]}\n' + json.dumps(reply("Cornell", 1.0, "a@b.edu", 1.0)) + '\nNote: {"x": 1}'
        self.assertEqual(parse_reply(text, ["phd", "email"])["answers"]["phd"], "Cornell")

    def test_accepts_a_flat_object_of_field_keys(self):
        r = parse_reply('{"phd": "Cornell", "email": "a@b.edu", "_confidence": {"phd": 0.9}}', ["phd", "email"])
        self.assertEqual((r["answers"]["phd"], r["confidence"]["phd"]), ("Cornell", 0.9))

    def test_braces_inside_strings_do_not_confuse_it(self):
        r = parse_reply(json.dumps(reply("Cornell {NY}", 1.0, "}", 1.0)), ["phd", "email"])
        self.assertEqual(r["answers"]["phd"], "Cornell {NY}")

    def test_nothing_usable_is_none(self):
        self.assertIsNone(parse_reply("I could not find anything.", ["phd"]))


class LoopTests(unittest.TestCase):
    def test_stops_early_when_confident(self):
        client = FakeClient([reply("Cornell University", 1.0, "jd@example.edu", 0.9)])
        r = run_entity(make_task(), {"name": "Jane Doe"}, client, "test-model", FakeTools(), log=lambda *_: None)
        self.assertEqual(r["stop_reason"], "confident")
        self.assertEqual(r["rounds"], 1)
        self.assertEqual(client.calls, 1)

    def test_not_found_needs_a_second_round(self):
        client = FakeClient([reply("Cornell University", 1.0, "Not available", 0.9)])
        r = run_entity(make_task(), {"name": "Jane Doe"}, client, "test-model", FakeTools(), log=lambda *_: None)
        self.assertEqual(r["stop_reason"], "confident")
        self.assertEqual(r["rounds"], 2)

    def test_runs_to_budget_when_never_confident(self):
        client = FakeClient([reply("Cornell?", 0.4, "Not available", 0.2, queries=("q1",)),
                             reply("Cornell?", 0.4, "Not available", 0.2, queries=("q2",)),
                             reply("Cornell?", 0.4, "Not available", 0.2, queries=("q3",))])
        r = run_entity(make_task(max_rounds=3), {"name": "Jane Doe"}, client, "test-model", FakeTools(), log=lambda *_: None)
        self.assertEqual(r["stop_reason"], "budget_rounds")
        self.assertEqual(r["rounds"], 3)

    def test_stops_when_model_asks_for_nothing_new(self):
        client = FakeClient([reply("Cornell?", 0.4, "x", 0.4, queries=())])
        r = run_entity(make_task(), {"name": "Jane Doe"}, client, "test-model", FakeTools(), log=lambda *_: None)
        self.assertEqual(r["stop_reason"], "nothing_left")

    def test_prose_around_json_is_tolerated_and_garbage_is_retried(self):
        good = "Here is my answer:\n```json\n" + json.dumps(reply("Cornell University", 1.0, "jd@example.edu", 1.0)) + "\n```"
        client = FakeClient(["not json at all", good])
        r = run_entity(make_task(), {"name": "Jane Doe"}, client, "test-model", FakeTools(), log=lambda *_: None)
        self.assertEqual(client.calls, 2)            # one retry
        self.assertEqual(r["bad_replies"], 0)
        self.assertEqual(r["answers"]["phd"], "Cornell University")

    def test_budget_limits_pages_per_round(self):
        tools = FakeTools()
        client = FakeClient([reply("Cornell University", 1.0, "jd@example.edu", 1.0)])
        run_entity(make_task(), {"name": "Jane Doe"}, client, "test-model", tools, log=lambda *_: None)
        self.assertLessEqual(len(tools.fetched), 2)
        self.assertLessEqual(len(tools.searched), 2)


class Progress(unittest.TestCase):
    def test_on_round_reports_each_round(self):
        rounds = []
        run_entity(make_task(max_rounds=2), {"name": "Jane Doe"},
                   FakeClient([reply("Cornell", 0.5, "x", 0.5)]), "m", FakeTools(),
                   log=lambda m: None, on_round=rounds.append)
        self.assertEqual([r["round"] for r in rounds], [1, 2])
        self.assertEqual(rounds[0]["answers"]["phd"], "Cornell")
        self.assertIn("cost_usd", rounds[0])

    def test_deadline_stops_before_a_round_that_would_not_finish(self):
        import time
        result = run_entity(make_task(max_rounds=3), {"name": "Jane Doe"},
                            FakeClient([reply("Cornell", 0.5, "x", 0.5)]), "m", FakeTools(),
                            log=lambda m: None, deadline=time.time() - 1)
        self.assertEqual(result["stop_reason"], "time_limit")
        self.assertEqual(result["rounds"], 1)     # the first round always runs


if __name__ == "__main__":
    unittest.main()
