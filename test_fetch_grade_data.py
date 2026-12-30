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
    def __init__(self, terms, empty=(), broken=()):
        self.broken = broken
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
        if self.selected in self.broken:
            raise RuntimeError("page missing")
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

    def write_existing(self, name, count):
        rows = [
            dict.fromkeys(grades.OUTPUT_COLUMNS, "0") | {"Class Num": str(10001 + n)}
            for n in range(count)
        ]
        path = self.output / name
        path.write_text(grades.render_csv(rows))
        return path, path.read_text()

    def test_default_run_updates_every_term(self):
        existing, _ = self.write_existing("2026_spring.csv", 1)
        engine = FakeEngine(["2021 January", "2026 Spring", "2026 Summer"])
        self.run_main(engine)
        self.assertEqual(engine.fetched, ["2026 Summer", "2026 Spring", "2021 January"])
        self.assertIn("2026 Spring,CS,2100", existing.read_text())
        self.assertTrue((self.output / "2021_january.csv").is_file())

    def test_term_that_would_lose_sections_is_kept(self):
        existing, before = self.write_existing("2026_spring.csv", 20)
        self.run_main(FakeEngine(["2025 Fall", "2026 Spring"]))
        self.assertEqual(existing.read_text(), before)
        self.assertTrue((self.output / "2025_fall.csv").is_file())

    def test_term_that_lost_all_grades_is_kept(self):
        existing, before = self.write_existing("2026_spring.csv", 1)
        self.run_main(FakeEngine(["2026 Spring"], empty=["2026 Spring"]))
        self.assertEqual(existing.read_text(), before)

    def test_unlisted_term_is_kept(self):
        existing, before = self.write_existing("2015_spring.csv", 1)
        self.run_main(FakeEngine(["2026 Spring"]))
        self.assertEqual(existing.read_text(), before)

    def test_named_term_needs_force_to_lose_sections(self):
        existing, before = self.write_existing("2026_spring.csv", 20)
        with self.assertRaisesRegex(SystemExit, "19 of the 20 sections"):
            self.run_main(FakeEngine(["2026 Spring"]), "2026_spring")
        self.assertEqual(existing.read_text(), before)
        self.run_main(FakeEngine(["2026 Spring"]), "2026_spring", "--force")
        self.assertIn("2026 Spring,CS,2100", existing.read_text())

    def test_failed_term_does_not_discard_the_others(self):
        engine = FakeEngine(["2025 Fall", "2026 Spring", "2026 Summer"], broken=["2026 Spring"])
        with self.assertRaisesRegex(SystemExit, "Failed to fetch 2026 Spring"):
            self.run_main(engine)
        self.assertEqual(
            sorted(path.name for path in self.output.iterdir()), ["2025_fall.csv", "2026_summer.csv"]
        )

    def test_losing_grade_counts_is_rejected(self):
        path = self.output / "2026_spring.csv"
        path.write_text("Class Num,A\n10001,12\n10002,0\n")
        grades.check_losses(path, [{"Class Num": "10001", "A": 11}, {"Class Num": "10002", "A": 0}])
        with self.assertRaisesRegex(grades.RejectedTerm, "graded sections"):
            grades.check_losses(
                path, [{"Class Num": "10001", "A": 0}, {"Class Num": "10002", "A": 0}]
            )

    def test_known_instructor_is_not_replaced_by_a_blank(self):
        path = self.output / "2026_spring.csv"
        path.write_text(
            "Class Num,Primary Instructor Name\n10001,...\n10001,\"Doe,Jane\"\n10002,\"Roe,Sam\"\n"
        )
        rows = [
            {"Class Num": "10001", "Primary Instructor Name": "..."},
            {"Class Num": "10002", "Primary Instructor Name": "Poe,Ann"},
            {"Class Num": "10003", "Primary Instructor Name": "..."},
        ]
        grades.keep_known_instructors(path, rows)
        self.assertEqual(
            [row["Primary Instructor Name"] for row in rows], ["Doe,Jane", "Poe,Ann", "..."]
        )

    def test_unreadable_file_is_rejected(self):
        path = self.output / "2026_spring.csv"
        for text in ("Class Num,A\n10001\n", "Name\nx\n"):
            path.write_text(text)
            with self.assertRaisesRegex(grades.RejectedTerm, "could not be checked"):
                grades.check_losses(path, [{"Class Num": "10001", "A": 1}])

    def test_loss_limit_is_five_percent(self):
        path, _ = self.write_existing("2026_spring.csv", 100)
        rows = [{"Class Num": str(10001 + n)} for n in range(100)]
        grades.check_losses(path, rows[:96])
        with self.assertRaises(grades.RejectedTerm):
            grades.check_losses(path, rows[:95])

    def test_loss_check_with_other_header_spelling(self):
        path = self.output / "2021_spring.csv"
        path.write_text("TermDesc,ClassNum\n2021 Spring,10001\n")
        grades.check_losses(path, [{"Class Num": "10001"}])
        with self.assertRaises(grades.RejectedTerm):
            grades.check_losses(path, [{"Class Num": "10002"}])

    def test_loss_check_without_class_numbers(self):
        path = self.output / "2015_spring.csv"
        path.write_text("Subject,Catalog Number,Class Section\nCS,2100,001\n")
        row = {"Subject": "CS", "Catalog Number": "2100", "Class Section": "001"}
        grades.check_losses(path, [row])
        with self.assertRaises(grades.RejectedTerm):
            grades.check_losses(path, [row | {"Class Section": "002"}])

    def test_term_without_grades_does_not_block_the_others(self):
        self.run_main(FakeEngine(["2026 Summer", "2026 Fall"], empty=["2026 Fall"]))
        self.assertEqual([path.name for path in self.output.iterdir()], ["2026_summer.csv"])

    def test_named_term_without_grades_is_an_error(self):
        with self.assertRaisesRegex(SystemExit, "no grade data"):
            self.run_main(FakeEngine(["2026 Fall"], empty=["2026 Fall"]), "2026_fall")

    def test_compare_writes_nothing(self):
        engine = FakeEngine(["2025 Fall", "2026 Spring", "2026 Summer"])
        self.run_main(engine, "--compare")
        self.assertEqual(engine.fetched, ["2026 Summer", "2026 Spring", "2025 Fall"])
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
        self.assertIn("could not read the app ID", errors.getvalue())


class InstructorTest(unittest.TestCase):
    def test_named_row_wins_over_a_blank_one(self):
        section = ["10001", "CS", "2100", "001", "DSA", "Engineering", "...", "1", "12", "4.00"]
        named = [*section[:6], "Doe,Jane", *section[7:]]
        rows = grades.build_rows("2026 Spring", [section, named], [], {})
        self.assertEqual([row["Primary Instructor Name"] for row in rows], ["Doe,Jane"])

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
        self.assertEqual(self.pick("James,Daniel", "To be Announced"), "James,Daniel")
        self.assertEqual(self.pick("", "Matthew Hudson"), "Hudson,Matthew")
        self.assertEqual(self.pick("", ""), "...")

    def test_missing_schedule_warns(self):
        errors = io.StringIO()
        with redirect_stderr(errors):
            self.assertEqual(grades.load_sis_instructors("1900_spring"), {})
        self.assertIn("1900_spring", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
