"""
Offline tests for the job loader (agents/harness/jobs.py): built-in jobs, run overrides, and
the rule that jobs from a request are data only.

  python -m unittest tests.test_jobs
"""

import unittest

from agents.harness.jobs import job_from_spec, list_jobs, load_job


class BuiltInJobs(unittest.TestCase):
    def test_both_jobs_are_listed(self):
        names = {j["name"] for j in list_jobs()}
        self.assertTrue({"faculty", "college-audit"} <= names)

    def test_faculty_job_has_rows_answer_key_and_seed_searches(self):
        task = load_job("faculty", limit=2)
        self.assertEqual(task.name, "research")
        self.assertEqual(len(task.entities), 2)
        first = task.entities[0]
        self.assertEqual(first["institution"], "Amherst College")       # "164465 - ... (MA)" cleaned
        self.assertIn(task.entity_id(first), task.reference)
        self.assertTrue(task.seed_queries(first)[0].startswith(first["name"]))

    def test_audit_job_has_codebook_fields_and_checks(self):
        task = load_job("college-audit", ids=["C001"])
        self.assertEqual(task.name, "audit")
        self.assertEqual(task.entities[0]["institution_name"], "Davidson College")
        self.assertIn("need_blind", {f.key for f in task.fields})
        self.assertIsNotNone(task.finalize)
        self.assertEqual(task.seed_urls(task.entities[0]), [task.entities[0]["admissions_url"]])


class Overrides(unittest.TestCase):
    def test_rows_typed_by_hand_get_ids(self):
        task = load_job("college-audit", rows=[{"institution_name": "Bowdoin College"}])
        self.assertEqual(task.entity_id(task.entities[0]), "row-1")
        self.assertEqual(task.seed_urls(task.entities[0]), [])           # no admissions_url: no seed URL

    def test_chosen_fields_keep_defaults_and_add_new_ones(self):
        task = load_job("college-audit", ids=["C001"],
                        fields=[{"key": "need_blind"}, {"label": "Dining options", "description": "Meal plans"}])
        by_key = {f.key: f for f in task.fields}
        self.assertEqual(list(by_key), ["need_blind", "dining_options"])
        self.assertTrue(by_key["need_blind"].allowed)                    # codebook definition kept
        self.assertEqual(by_key["dining_options"].description, "Meal plans")
        self.assertIn("notes", task.output_columns)                       # checks write their flags there

    def test_answer_key_covers_only_this_runs_rows_and_fields(self):
        task = load_job("faculty", limit=1, fields=[{"key": "phd"}])
        (only,) = task.reference.values()
        self.assertEqual(set(only), {"phd"})


class Untrusted(unittest.TestCase):
    def test_a_request_cannot_attach_checks(self):
        spec = {"name": "x", "fields": [{"key": "a"}], "rows_data": [{"name": "n"}], "checks": "college_audit"}
        with self.assertRaises(ValueError):
            job_from_spec(spec, trusted=False)

    def test_unknown_job_names_are_rejected(self):
        for name in ("../etc", "nope", ""):
            with self.assertRaises(ValueError):
                load_job(name)


if __name__ == "__main__":
    unittest.main()
