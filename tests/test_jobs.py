"""
Offline tests for the job loader (agents/harness/jobs.py): built-in jobs, run overrides, new
job folders dropped in with no code changes, and the rule that jobs from a request are data only.

  python -m unittest tests.test_jobs
"""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agents.harness import jobs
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


class DropInJobs(unittest.TestCase):
    """A new folder under jobs/ is a new job: instructions + a dataset, no Python changes."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.jobs_dir = Path(tmp.name)
        patcher = mock.patch.object(jobs, "JOBS_DIR", self.jobs_dir)
        patcher.start()
        self.addCleanup(patcher.stop)

    def add_job(self, name, files):
        folder = self.jobs_dir / name
        folder.mkdir()
        for filename, content in files.items():
            if isinstance(content, (dict, list)):
                content = json.dumps(content)
            if isinstance(content, str):
                (folder / filename).write_text(content, encoding="utf-8")
            else:                                  # a callable that writes the file itself
                content(folder / filename)
        return folder

    def quietly(self, fn, *args, **kwargs):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            return fn(*args, **kwargs), err.getvalue()

    def test_instructions_and_a_dataset_are_enough(self):
        self.add_job("museums", {
            "job.json": {"title": "Museum directors", "rows": {"file": "museums.csv", "columns": {"museum": "Museum"}}},
            "instructions.md": "Find each museum's director.",
            # Excel's CSV export starts with a byte-order mark; blank cells are unknown, not expected blanks
            "museums.csv": "\ufeffMuseum,Director,Founded\nThe Met,Max Hollein,1870\nMoMA,,1929\n",
        })
        (job,) = list_jobs()
        self.assertEqual((job["name"], job["rows"], job["has_answer_key"], job["id_column"]),
                         ("museums", 2, True, "museum"))
        task = load_job("museums")
        self.assertEqual(task.instructions, "Find each museum's director.")
        self.assertEqual([f.key for f in task.fields], ["director", "founded"])   # the non-input columns
        self.assertEqual(task.entities, [{"museum": "The Met"}, {"museum": "MoMA"}])
        self.assertEqual(task.reference, {"The Met": {"director": "Max Hollein", "founded": "1870"},
                                          "MoMA": {"founded": "1929"}})

    def test_separate_xlsx_answer_key_matched_by_label(self):
        from openpyxl import Workbook

        def write_key(path):
            wb = Workbook()
            wb.active.append(["Full Name", "Bachelor's", "Unrelated"])
            wb.active.append(["Jane Doe", "Carleton College", "x"])
            wb.active.append(["John Roe", None, "y"])
            wb.save(path)

        self.add_job("people", {
            "job.json": {"rows": {"file": "people.json", "id": "name"},
                         "fields": [{"key": "bachelors", "label": "Bachelor's"}],
                         "answer_key": {"file": "key.xlsx", "id": "Full Name"}},
            "instructions.md": "Find degrees.",
            "people.json": [{"name": "Jane Doe"}, {"name": "John Roe"}],
            "key.xlsx": write_key,
        })
        task = load_job("people")
        self.assertEqual(task.entities, [{"name": "Jane Doe"}, {"name": "John Roe"}])
        self.assertEqual(task.reference, {"Jane Doe": {"bachelors": "Carleton College"}})

    def test_json_answer_key_in_the_shape_of_ground_truth(self):
        self.add_job("people", {
            "job.json": {"rows": {"file": "people.csv"}, "fields": [{"key": "phd"}], "answer_key": {"file": "key.json"}},
            "people.csv": "name\nJane Doe\n",
            "key.json": {"Jane Doe": {"phd": "Cornell University", "not_a_field": "ignored", "email": ""}},
        })
        self.assertEqual(load_job("people").reference, {"Jane Doe": {"phd": "Cornell University"}})

    def test_a_broken_folder_is_skipped_and_the_others_still_load(self):
        good = {"job.json": {"rows": {"file": "r.csv"}, "fields": [{"key": "a"}]}, "r.csv": "name\nx\n"}
        self.add_job("good", good)
        self.add_job("bad-json", {"job.json": "{not json"})
        self.add_job("Bad_Name", good)
        self.add_job("missing-file", {"job.json": {"rows": {"file": "nope.csv"}, "fields": [{"key": "a"}]}})
        self.add_job("escapes", {"job.json": {"rows": {"file": "../good/r.csv"}, "fields": [{"key": "a"}]}})
        self.add_job("no-fields", {"job.json": {"rows": {"file": "r.csv"}}, "r.csv": "name\nx\n"})
        listed, warnings = self.quietly(list_jobs)
        self.assertEqual([j["name"] for j in listed], ["good"])
        for name in ("bad-json", "Bad_Name", "missing-file", "escapes", "no-fields"):
            self.assertIn(f"jobs/{name}", warnings)
        with self.assertRaisesRegex(ValueError, "inside jobs/escapes"):
            load_job("escapes")

    def test_the_web_app_lists_a_dropped_in_job(self):
        import app
        self.add_job("museums", {
            "job.json": {"title": "Museum directors", "rows": {"file": "m.csv", "columns": {"museum": "Museum"}}},
            "m.csv": "Museum,Director\nThe Met,Max Hollein\n",
        })
        body = app.app.test_client().get("/api/jobs").get_json()
        listed = body["jobs"] if isinstance(body, dict) else body
        self.assertEqual([j["name"] for j in listed], ["museums"])


class CommandLineOnly(unittest.TestCase):
    def test_honor_codes_loads_with_an_answer_key(self):
        task = load_job("honor-codes", limit=5)
        self.assertEqual(len(task.entities), 5)
        self.assertTrue(all(task.reference.get(task.entity_id(e)) for e in task.entities))
        self.assertIn("expulsion_possible", {f.key for f in task.fields})

    def test_web_false_jobs_stay_off_the_web_app(self):
        self.assertNotIn("honor-codes", {j["name"] for j in list_jobs()})
        self.assertIn("honor-codes", {j["name"] for j in list_jobs(include_cli_only=True)})
        import app
        self.assertEqual(app.app.test_client().get("/api/jobs/honor-codes").status_code, 404)
        with self.assertRaises(ValueError):
            app.build_task({"job": "honor-codes", "rows": [{"institution": "Davidson College"}]})

    def test_no_personal_data_in_the_dataset(self):
        text = (jobs.JOBS_DIR / "honor-codes" / "honor_codes.csv").read_text(encoding="utf-8")
        self.assertNotRegex(text, r"[\w.+-]+@[\w-]+\.(edu|com|org)")


class Untrusted(unittest.TestCase):
    def test_a_request_cannot_attach_checks(self):
        spec = {"name": "x", "fields": [{"key": "a"}], "rows_data": [{"name": "n"}], "checks": "college_audit"}
        with self.assertRaises(ValueError):
            job_from_spec(spec, trusted=False)

    def test_a_request_cannot_make_the_server_read_files(self):
        spec = {"name": "x", "fields": [{"key": "a"}], "rows": {"file": "../../.env", "id": "name"},
                "answer_key": {"file": "../../.env"}}
        task = job_from_spec(spec, trusted=False)
        self.assertEqual((task.entities, task.reference), ([], {}))

    def test_unknown_job_names_are_rejected(self):
        for name in ("../etc", "nope", ""):
            with self.assertRaises(ValueError):
                load_job(name)


if __name__ == "__main__":
    unittest.main()
