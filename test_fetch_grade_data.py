"""Offline checks for the grade fetcher. No UVA calls."""

import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import requests

import fetch_grade_data as grades


class FakeEngine:
    def __init__(self, terms, empty=()):
        self.terms = terms
        self.empty = empty
        self.selected = None
        self.fetched = []

    def field_values(self, field):
        return [(term, "S" if term == self.selected else "X") for term in self.terms]

    def select(self, field, value):
        self.selected = value
        return value in self.terms

    def hypercube(self, dimensions, measures):
        if self.selected in self.empty:
            return []
        if "FOIA Grade" in dimensions:
            return [["10001", "A", "12"]]
        self.fetched.append(self.selected)
        return [
            ["10001", "CS", "2100", "001", "DSA", "Engineering", "Doe,Jane", "1", "12", "4.00"]
        ]

    def close(self):
        pass


class MainTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.output = Path(directory.name)

    def run_main(self, engine, *argv):
        with (
            patch.object(grades, "QlikEngine", return_value=engine),
            patch.object(grades, "resolve_app_id", return_value="app"),
            patch.object(grades, "load_sis_instructors", return_value={}),
            patch("sys.argv", ["fetch_grade_data.py", "--output-dir", str(self.output), *argv]),
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
        ):
            grades.main()

    def test_default_run_only_adds_missing_terms(self):
        existing = self.output / "2026_spring.csv"
        existing.write_text("keep me")
        engine = FakeEngine(["2021 January", "2026 Spring", "2026 Summer"])
        self.run_main(engine)
        self.assertEqual(engine.fetched, ["2026 Summer", "2021 January"])
        self.assertEqual(existing.read_text(), "keep me")
        self.assertTrue((self.output / "2021_january.csv").is_file())

    def test_default_run_with_nothing_missing_fetches_nothing(self):
        (self.output / "2026_spring.csv").write_text("keep me")
        engine = FakeEngine(["2026 Spring"])
        self.run_main(engine)
        self.assertEqual(engine.fetched, [])

    def test_term_without_grades_does_not_block_the_others(self):
        self.run_main(FakeEngine(["2026 Summer", "2026 Fall"], empty=["2026 Fall"]))
        self.assertEqual([path.name for path in self.output.iterdir()], ["2026_summer.csv"])

    def test_named_term_without_grades_is_an_error(self):
        with self.assertRaisesRegex(SystemExit, "no grade data"):
            self.run_main(FakeEngine(["2026 Fall"], empty=["2026 Fall"]), "2026_fall")

    def test_named_term_replaces_its_file(self):
        existing = self.output / "2026_spring.csv"
        existing.write_text("old")
        self.run_main(FakeEngine(["2026 Spring"]), "2026_spring")
        self.assertIn("2026 Spring,CS,2100", existing.read_text())

    def test_compare_writes_nothing(self):
        engine = FakeEngine(["2025 Fall", "2026 Spring", "2026 Summer"])
        self.run_main(engine, "--compare")
        self.assertEqual(engine.fetched, ["2026 Summer", "2026 Spring"])
        self.assertEqual(list(self.output.iterdir()), [])


class HypercubeTest(unittest.TestCase):
    def engine(self, pages):
        engine = grades.QlikEngine.__new__(grades.QlikEngine)
        engine.doc = 1
        engine.call = Mock(
            side_effect=[
                {"qReturn": {"qHandle": 2}},
                {"qLayout": {"qHyperCube": {"qSize": {"qcx": 1, "qcy": 2}}}},
                *[{"qDataPages": [{"qMatrix": page}]} for page in pages],
            ]
        )
        return engine

    def test_reads_every_page(self):
        engine = self.engine([[[{"qText": "a"}]], [[{"qText": "b"}]]])
        self.assertEqual(engine.hypercube(["x"], []), [["a"], ["b"]])

    def test_empty_page_before_the_end_is_an_error(self):
        engine = self.engine([[[{"qText": "a"}]], []])
        with self.assertRaisesRegex(RuntimeError, "1 of 2 rows"):
            engine.hypercube(["x"], [])


class AppIdTest(unittest.TestCase):
    def test_reads_the_id(self):
        app_id = "0" * 36
        text = f"host: '{grades.HOST}', x; openApp( '{app_id}')"
        with patch.object(grades.requests, "get", return_value=Mock(text=text)):
            self.assertEqual(grades.resolve_app_id(), app_id)

    def test_changed_page_is_an_error(self):
        with patch.object(grades.requests, "get", return_value=Mock(text="new page")):
            with self.assertRaisesRegex(RuntimeError, "No app ID"):
                grades.resolve_app_id()

    def test_unreachable_page_warns_and_falls_back(self):
        errors = io.StringIO()
        with (
            patch.object(grades.requests, "get", side_effect=requests.ConnectionError("down")),
            redirect_stderr(errors),
        ):
            self.assertEqual(grades.resolve_app_id(), grades.FALLBACK_APP_ID)
        self.assertIn("Warning", errors.getvalue())


class InstructorTest(unittest.TestCase):
    def pick(self, engine_name, *instructors):
        row = {f"Instructor{n}": name for n, name in enumerate(instructors, 1)}
        return grades.pick_instructor(grades.sis_names(row), engine_name)

    def test_picks_the_primary_among_several(self):
        self.assertEqual(self.pick("Rous,Benjamin Wood", "Qi Shen, Benjamin Rous"), "Rous,Benjamin")
        self.assertEqual(self.pick("Rous,Benjamin Wood", "Qi Shen", "Benjamin Rous"), "Rous,Benjamin")

    def test_first_name_matches_a_changed_surname(self):
        self.assertEqual(
            self.pick("Miller,Lauren Elizabeth", "Nischal Acharya, Lauren Simkins"), "Simkins,Lauren"
        )

    def test_accents_do_not_block_a_match(self):
        self.assertEqual(self.pick("Padron,Ricardo", "Ana Diaz, Ricardo Padr\u00f3n"), "Padr\u00f3n,Ricardo")

    def test_no_match_keeps_the_first_sis_name(self):
        self.assertEqual(self.pick("James,Daniel", "Matthew Hudson, Jun Park"), "Hudson,Matthew")

    def test_missing_names(self):
        self.assertEqual(self.pick("James,Daniel", "To Be Announced", ""), "James,Daniel")
        self.assertEqual(self.pick("", "Matthew Hudson"), "Hudson,Matthew")
        self.assertEqual(self.pick("", ""), "...")

    def test_missing_schedule_warns(self):
        errors = io.StringIO()
        with redirect_stderr(errors):
            self.assertEqual(grades.load_sis_instructors("1900_spring"), {})
        self.assertIn("1900_spring", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
