"""
Offline tests for answer-key scoring (agents/harness/evaluation.py), in particular fields a job lists
in `score_unordered` (e.g. department_1 / department_2), which are matched in any order.

  python -m unittest tests.test_evaluation
"""

import unittest

from agents.harness.evaluation import Evaluator
from agents.harness.jobs import job_from_spec, load_job

FIELDS = [{"key": "department_1"}, {"key": "department_2"}, {"key": "rank"}]
DEPTS = [["department_1", "department_2"]]


def correct(ev):
    return {k: r["symbol"] in ("🟢", "🟡") for k, r in ev["fields"].items() if r["status"] != "no_ground_truth"}


class UnorderedFields(unittest.TestCase):
    def setUp(self):
        self.ev = Evaluator()
        self.truth = {"department_1": "American Studies", "department_2": "History", "rank": "Full"}

    def test_swapped_departments_score_as_correct(self):
        answers = {"department_1": "History", "department_2": "American Studies", "rank": "Full"}
        r = self.ev.evaluate_entity("x", answers, self.truth, FIELDS, unordered=DEPTS)
        self.assertEqual(correct(r), {"department_1": True, "department_2": True, "rank": True})
        self.assertEqual(r["fields"]["department_1"]["paired_with"], "department_2")

    def test_without_the_setting_order_still_matters(self):
        answers = {"department_1": "History", "department_2": "American Studies"}
        r = self.ev.evaluate_entity("x", answers, self.truth, FIELDS)
        self.assertEqual(correct(r)["department_1"], False)
        self.assertNotIn("paired_with", r["fields"]["department_1"])

    def test_each_known_value_must_be_found_once(self):
        # The same department twice can't cover both known values.
        answers = {"department_1": "History", "department_2": "History"}
        r = self.ev.evaluate_entity("x", answers, self.truth, FIELDS, unordered=DEPTS)
        self.assertEqual(sum(correct(r)[k] for k in ("department_1", "department_2")), 1)

    def test_a_missing_department_is_still_wrong(self):
        # History is found (in the "wrong" slot); American Studies is not, and that still counts against it.
        answers = {"department_1": "History", "department_2": "Not available"}
        r = self.ev.evaluate_entity("x", answers, self.truth, FIELDS, unordered=DEPTS)
        self.assertEqual(correct(r), {"department_1": True, "department_2": False, "rank": False})
        self.assertEqual(r["summary"]["missing"] + r["summary"]["misses"], 2)

    def test_a_wrong_department_is_still_wrong(self):
        answers = {"department_1": "Anthropology", "department_2": "Sociology"}
        r = self.ev.evaluate_entity("x", answers, self.truth, FIELDS, unordered=DEPTS)
        self.assertEqual(sum(correct(r)[k] for k in ("department_1", "department_2")), 0)

    def test_order_kept_when_nothing_is_gained(self):
        answers = {"department_1": "American Studies", "department_2": "History"}
        r = self.ev.evaluate_entity("x", answers, self.truth, FIELDS, unordered=DEPTS)
        self.assertNotIn("paired_with", r["fields"]["department_1"])

    def test_one_known_department_cannot_be_moved_to_an_unscored_field(self):
        # Key has only department_1; an answer in department_2 is not re-paired onto it.
        truth = {"department_1": "English", "department_2": ""}
        answers = {"department_1": "Film", "department_2": "English"}
        r = self.ev.evaluate_entity("x", answers, truth, FIELDS, unordered=DEPTS)
        self.assertEqual(correct(r), {"department_1": False})


class JobSetting(unittest.TestCase):
    def test_faculty_job_scores_departments_in_any_order(self):
        self.assertEqual(load_job("faculty", limit=1).unordered, DEPTS)

    def test_groups_are_validated(self):
        base = {"name": "x", "fields": [{"key": "a"}, {"key": "b"}], "rows_data": [{"name": "n"}]}
        self.assertEqual(job_from_spec({**base, "score_unordered": [["a", "b"]]}).unordered, [["a", "b"]])
        self.assertEqual(job_from_spec({**base, "score_unordered": [["a", "zzz"]]}).unordered, [])
        for bad in ("a,b", [["a"]], [["a", "a"]], [["a", 1]], [list("abcde")]):
            with self.assertRaises(ValueError):
                job_from_spec({**base, "score_unordered": bad})


if __name__ == "__main__":
    unittest.main()
