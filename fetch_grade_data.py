"""Fetch grades from UVA's FOIA Grade Distribution app.

Run with: uv run python fetch_grade_data.py
"""

import argparse
import csv
import io
import json
import os
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import NamedTemporaryFile

import certifi
import requests
import websocket

HOST = "qlksnpn-apprd01.eservices.virginia.edu"
MASHUP_JS_URL = (
    f"https://{HOST}/extensions/FOIAGradeDistribution/FOIAGradeDistribution.js"
)

# App GUID is read off the mashup JS at runtime so a change on UVA's side
# surfaces as a clear error rather than an empty CSV. This is the fallback.
FALLBACK_APP_ID = "7fc7c70d-021f-4de0-9efc-97e4f8806e59"

TIMEOUT = 120
MAX_CELLS = 10000
MAX_LOST_FRACTION = 0.05
SEASON_ORDER = {"January": 1, "Spring": 2, "Summer": 3, "Fall": 4}

DATA_DIR = Path(__file__).resolve().parent / "data"
DEFAULT_OUTPUT_DIR = DATA_DIR / "grade_data"

# Grade buckets published by the FOIA app, in load_grades column order.
GRADE_COLUMNS = ["A+", "A", "A-", "B+", "B", "B-", "C+", "C", "C-", "DFW"]

# Output CSV columns (must match load_grades.py expectations)
OUTPUT_COLUMNS = [
    "Term Desc",
    "Subject",
    "Catalog Number",
    "Class Title",
    "Course ID",
    "Primary Instructor Name",
    "Class Section",
    "Class Num",
    "Class Academic Group",
    "Course GPA",
    "# of Students",
    *GRADE_COLUMNS,
]

# Expressions lifted from the app's own chart definitions so the numbers match
# what the FOIA page publishes.
STUDENT_COUNT = "Count(distinct [Student System ID])"
COURSE_GPA = (
    'Avg({< [Student Enrollment Status]={"Enrolled"},'
    '[Official Grade]={"A", "A+", "A-", "B", "B+", "B-", '
    '"C", "C+", "C-", "D", "D+", "D-", "F"}>}'
    "[Grade Points]/[Units Earned])"
)

# Let the engine round the GPA so the value matches what the FOIA page shows
# rather than reimplementing Qlik's rounding.
GPA_NUM_FORMAT = {
    "qType": "F",
    "qnDec": 2,
    "qUseThou": 0,
    "qFmt": "#,##0.00",
    "qDec": ".",
    "qThou": ",",
}

SECTION_DIMENSIONS = [
    "Class Num",
    "Subject",
    "Catalog Number",
    "Class Section",
    "Class Title",
    "=[Class Academic Group Desc]",
    "Primary Instructor Name",
    "Course ID",
]


class RejectedTerm(SystemExit):
    pass


def warn(message):
    prefix = "::warning::" if os.environ.get("GITHUB_ACTIONS") else "Warning: "
    print(f"{prefix}{message}", file=sys.stderr)


class QlikEngine:
    """Minimal JSON-RPC client for the Qlik Engine API over WebSocket."""

    def __init__(self, app_id):
        self.app_id = app_id
        self.request_id = 0
        self.socket = websocket.create_connection(
            f"wss://{HOST}/app/{app_id}",
            origin=f"https://{HOST}",
            timeout=TIMEOUT,
            sslopt={"ca_certs": certifi.where()},
        )
        self.doc = self.call(-1, "OpenDoc", {"qDocName": app_id})["qReturn"]["qHandle"]

    def call(self, handle, method, params):
        """Send one JSON-RPC request and return its result payload."""
        self.request_id += 1
        self.socket.send(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": self.request_id,
                    "handle": handle,
                    "method": method,
                    "params": params,
                }
            )
        )
        while True:
            message = json.loads(self.socket.recv())
            if message.get("id") != self.request_id:
                continue
            if "error" in message:
                raise RuntimeError(f"Qlik {method} failed: {message['error']}")
            return message["result"]

    def select(self, field, value):
        """Apply a single-value selection to a field. Returns True if it stuck."""
        handle = self.call(self.doc, "GetField", {"qFieldName": field})["qReturn"][
            "qHandle"
        ]
        return self.call(handle, "Select", {"qMatch": value, "qSoftLock": False})[
            "qReturn"
        ]

    def field_values(self, field):
        """Return listed values of a field paired with its selection state."""
        properties = {
            "qInfo": {"qType": "tcf-fetch-grades-list"},
            "qListObjectDef": {
                "qDef": {"qFieldDefs": [field]},
                "qInitialDataFetch": [
                    {"qTop": 0, "qLeft": 0, "qHeight": MAX_CELLS, "qWidth": 1}
                ],
            },
        }
        handle = self.call(self.doc, "CreateSessionObject", {"qProp": properties})[
            "qReturn"
        ]["qHandle"]
        layout = self.call(handle, "GetLayout", {})["qLayout"]["qListObject"]
        return [
            (cell.get("qText"), cell.get("qState"))
            for page in layout.get("qDataPages", [])
            for row in page.get("qMatrix", [])
            for cell in row
        ]

    def hypercube(self, dimensions, measures):
        """Build a session hypercube and page through every row of it."""
        properties = {
            "qInfo": {"qType": "tcf-fetch-grades"},
            "qHyperCubeDef": {
                "qDimensions": [
                    {"qDef": {"qFieldDefs": [d]}, "qNullSuppression": False}
                    for d in dimensions
                ],
                "qMeasures": [
                    {"qDef": {"qDef": m, "qNumFormat": GPA_NUM_FORMAT}}
                    if m == COURSE_GPA
                    else {"qDef": {"qDef": m}}
                    for m in measures
                ],
                "qInitialDataFetch": [],
                "qSuppressZero": True,
                "qMode": "S",
            },
        }
        handle = self.call(self.doc, "CreateSessionObject", {"qProp": properties})[
            "qReturn"
        ]["qHandle"]
        size = self.call(handle, "GetLayout", {})["qLayout"]["qHyperCube"]["qSize"]
        width, height = size["qcx"], size["qcy"]

        rows = []
        top = 0
        while top < height:
            page = {
                "qTop": top,
                "qLeft": 0,
                "qHeight": min(MAX_CELLS // width, height - top),
                "qWidth": width,
            }
            matrix = self.call(
                handle,
                "GetHyperCubeData",
                {"qPath": "/qHyperCubeDef", "qPages": [page]},
            )["qDataPages"][0]["qMatrix"]
            if not matrix:
                raise RuntimeError(f"Qlik returned {top} of {height} rows.")
            rows.extend([cell.get("qText") for cell in row] for row in matrix)
            top += len(matrix)
        return rows

    def close(self):
        self.socket.close()


def resolve_app_id():
    """Read the production app GUID out of the mashup JS, falling back to the
    last known value if the page cannot be reached."""
    try:
        response = requests.get(MASHUP_JS_URL, timeout=30)
        response.raise_for_status()
    except requests.RequestException as error:
        warn(f"could not read the app ID, using {FALLBACK_APP_ID}: {error}")
        return FALLBACK_APP_ID

    pattern = rf"{re.escape(HOST)}'.*?openApp\(\s*'([0-9a-f-]{{36}})'"
    match = re.search(pattern, response.text, re.DOTALL)
    if not match:
        raise RuntimeError(f"No app ID found in {MASHUP_JS_URL}.")
    return match.group(1)


def clean_text(text):
    """Collapse the runs of whitespace UVA leaves in titles."""
    return re.sub(r"\s+", " ", text or "").strip()


def format_sis_name(name):
    """Convert the semester file's "First Last" to "Last,First".

    Same transformation the legacy scraper applied, so the names in the
    output keep matching the Instructor rows load_grades looks them up in.
    """
    name = clean_text(name)
    if not name or name.lower() == "to be announced":
        return "..."
    parts = name.split(",")[0].strip().split()
    if len(parts) < 2:
        return "..."
    return f"{parts[-1]},{' '.join(parts[:-1])}"


def format_engine_name(name):
    """Normalise the engine's instructor name.

    The engine already publishes "Last,First", so this only rejects the
    placeholders. load_grades splits on that single comma and drops rows
    marked "...", so anything not in that shape becomes "...".
    """
    name = clean_text(name)
    if name.count(",") != 1 or name.lower() == "to be announced":
        return "..."
    return name


def sis_names(row):
    names = [
        format_sis_name(name)
        for number in range(1, 5)
        for name in (row.get(f"Instructor{number}") or "").split(",")
    ]
    return [name for name in dict.fromkeys(names) if name != "..."]


def load_sis_instructors(semester):
    """Prefer SIS instructor names from the current or archived schedule."""
    for directory in (DATA_DIR, DATA_DIR / "course_data"):
        path = directory / f"{semester}.csv"
        if path.is_file():
            with path.open(encoding="utf-8-sig", newline="") as handle:
                return {
                    row["ClassNumber"].strip(): sis_names(row)
                    for row in csv.DictReader(handle)
                    if row.get("ClassNumber")
                }
    warn(f"no schedule for {semester}, using UVA's legal instructor names.")
    return {}


def name_tokens(name):
    folded = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return set(re.findall(r"[a-z]+", folded.lower()))


def pick_instructor(names, engine_name):
    """Pick the SIS name closest to the engine's primary instructor, falling
    back to the engine's name for sections the semester file does not cover."""
    primary = format_engine_name(engine_name)
    if not names:
        return primary
    surname = name_tokens(primary.split(",")[0])

    def closeness(name):
        return (
            bool(surname & name_tokens(name.split(",")[0])),
            len(name_tokens(primary) & name_tokens(name)),
        )

    return max(names, key=closeness)


def build_rows(term, sections, grades, sis_instructors):
    """Join the per-section metadata cube to the per-grade counts cube."""
    counts = defaultdict(dict)
    for class_num, grade, count in grades:
        if grade in GRADE_COLUMNS:
            try:
                counts[class_num][grade] = int(count)
            except (TypeError, ValueError):
                counts[class_num][grade] = 0

    rows = {}
    for (
        class_num,
        subject,
        catalog_number,
        class_section,
        class_title,
        academic_group,
        instructor,
        course_id,
        students,
        gpa,
    ) in sorted(sections, key=lambda section: format_engine_name(section[6]) == "..."):
        # Co-taught sections repeat the class number once per instructor;
        # keep the first.
        if class_num in rows:
            continue
        row = {
            "Term Desc": term,
            "Subject": clean_text(subject),
            "Catalog Number": clean_text(catalog_number),
            "Class Title": clean_text(class_title),
            "Course ID": clean_text(course_id),
            "Primary Instructor Name": pick_instructor(
                sis_instructors.get(class_num.strip()), instructor
            ),
            "Class Section": clean_text(class_section),
            "Class Num": class_num,
            "Class Academic Group": clean_text(academic_group),
            "Course GPA": clean_text(gpa),
            "# of Students": clean_text(students),
        }
        for grade in GRADE_COLUMNS:
            row[grade] = counts[class_num].get(grade, 0)
        rows[class_num] = row

    return list(rows.values())


def recognized_terms(terms):
    terms_by_date = {}
    for term, _ in terms:
        year, _, season = (term or "").strip().partition(" ")
        if len(year) == 4 and year.isascii() and year.isdigit() and season in SEASON_ORDER:
            terms_by_date[int(year), SEASON_ORDER[season]] = f"{year} {season}"

    return [terms_by_date[key] for key in sorted(terms_by_date, reverse=True)]


def csv_path(output_dir, term):
    year, season = term.split()
    return output_dir / f"{year}_{season.lower()}.csv"


def fetch_term(engine, term):
    if not engine.select("Term Desc", term):
        raise RejectedTerm(f"{term} is not available in UVA's grade app.")
    selected = [
        name for name, state in engine.field_values("Term Desc") if state == "S"
    ]
    if selected != [term]:
        raise RejectedTerm(f"Could not verify selection for {term}.")

    sections = engine.hypercube(SECTION_DIMENSIONS, [STUDENT_COUNT, COURSE_GPA])
    grades = engine.hypercube(["Class Num", "FOIA Grade"], [STUDENT_COUNT])
    if not sections or not any(grade in GRADE_COLUMNS for _, grade, _ in grades):
        raise RejectedTerm(f"UVA returned no grade data for {term}.")
    return sections, grades


def render_csv(rows):
    ordered = sorted(
        rows,
        key=lambda row: (
            row["Subject"], row["Catalog Number"], row["Class Section"], row["Class Num"]
        )
    )
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=OUTPUT_COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(ordered)
    return buffer.getvalue()


def read_csv(text):
    reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    columns = reader.fieldnames or []
    rows = list(reader)
    if len(set(columns)) != len(columns):
        raise ValueError("CSV has duplicate column names")
    if any(None in row or None in row.values() for row in rows):
        raise ValueError("CSV has rows with the wrong number of fields")
    return columns, rows


def index_sections(rows, key_columns):
    indexed = {}
    for row in rows:
        key = tuple(row[column] for column in key_columns)
        if not all(key) or key in indexed:
            raise ValueError(f"Missing or duplicate section identifier: {key}")
        indexed[key] = row
    return indexed


def compare_csv(path, generated):
    """Print the comparison and return True when the existing CSV can be kept."""
    if not path.is_file():
        print(f"No existing CSV at {path}.")
        return False

    existing = path.read_bytes()
    if existing == generated.encode("utf-8"):
        print(f"{path} matches exactly.")
        return True

    try:
        old_columns, old_rows = read_csv(existing.decode("utf-8-sig"))
    except (ValueError, csv.Error) as error:
        print(f"{path} could not be compared: {error}")
        return False

    new_columns, new_rows = read_csv(generated)
    same_header = old_columns == new_columns
    print(f"Header and column order: {'match' if same_header else 'differ'}")
    if not same_header:
        print(f"Existing header: {', '.join(old_columns)}")
        print(f"Generated header: {', '.join(new_columns)}")
    print(f"Rows: {len(old_rows)} existing, {len(new_rows)} generated")

    shared = [column for column in new_columns if column in old_columns]
    key_columns = ("Class Num",)
    if "Class Num" not in shared:
        key_columns = ("Subject", "Catalog Number", "Class Section")
    if not set(key_columns).issubset(shared):
        print("Section comparison unavailable: no shared section identifier.")
        return False

    print(f"Matching sections by {', '.join(key_columns)}.")
    try:
        old = index_sections(old_rows, key_columns)
        new = index_sections(new_rows, key_columns)
    except ValueError as error:
        print(f"Section comparison unavailable: {error}")
        return False

    added = new.keys() - old.keys()
    removed = old.keys() - new.keys()
    changed = {}
    for key in sorted(old.keys() & new.keys()):
        fields = [column for column in shared if old[key][column] != new[key][column]]
        if fields:
            changed[key] = fields
    unchanged = len(old.keys() & new.keys()) - len(changed)
    print(
        f"Sections: {len(added)} added, {len(removed)} removed, "
        f"{len(changed)} changed, {unchanged} unchanged across shared columns"
    )
    for label, keys in (("Added", added), ("Removed", removed)):
        if keys:
            print(f"{label} examples: " + ", ".join("/".join(key) for key in sorted(keys)[:3]))
    if changed:
        counts = Counter(column for fields in changed.values() for column in fields)
        print("Changed fields (sections): " + ", ".join(
            f"{column} ({counts[column]})" for column in shared if column in counts
        ))
        for key, fields in list(changed.items())[:3]:
            details = ", ".join(
                f"{column}: {old[key][column]!r} -> {new[key][column]!r}"
                for column in fields
            )
            print(f"{'/'.join(key)}: {details}")

    same_data = same_header and not (added or removed or changed)
    if same_data:
        print("CSV data matches. Only formatting or row order differs.")
    return same_data


def normalized(row):
    return {name.replace(" ", "").lower(): str(value).strip() for name, value in row.items()}


def keep_known_instructors(path, rows):
    if not path.is_file():
        return
    try:
        _, old_rows = read_csv(path.read_text(encoding="utf-8-sig"))
    except (ValueError, csv.Error):
        return
    known = {}
    for row in map(normalized, old_rows):
        name = row.get("primaryinstructorname", "...")
        if name not in ("", "..."):
            known.setdefault(row.get("classnum"), name)
    for row in rows:
        if row["Primary Instructor Name"] == "...":
            row["Primary Instructor Name"] = known.get(row["Class Num"], "...")


def section_keys(rows, columns):
    return {tuple(row[column] for column in columns) for row in rows}


def has_grades(row):
    return any(row.get(grade.lower(), "") not in ("", "-", "0") for grade in GRADE_COLUMNS)


def check_losses(path, rows):
    if not path.is_file():
        return
    try:
        _, old_rows = read_csv(path.read_text(encoding="utf-8-sig"))
        old_rows = [normalized(row) for row in old_rows]
        rows = [normalized(row) for row in rows]
        columns = ("classnum",)
        if old_rows and "classnum" not in old_rows[0]:
            columns = ("subject", "catalognumber", "classsection")
        sections = section_keys(old_rows, columns), section_keys(rows, columns)
        graded = tuple(
            section_keys(filter(has_grades, source), columns) for source in (old_rows, rows)
        )
    except (ValueError, KeyError, csv.Error) as error:
        raise RejectedTerm(f"{path.name} could not be checked for losses: {error}.") from error
    for label, (old, new) in (("sections", sections), ("graded sections", graded)):
        lost = len(old - new)
        if old and lost / len(old) >= MAX_LOST_FRACTION:
            raise RejectedTerm(
                f"UVA's data is missing {lost} of the {len(old)} {label} in {path.name}."
            )


def write_csv(path, text):

    path.parent.mkdir(parents=True, exist_ok=True)
    handle = NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False
    )
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(text)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    print(f"Saved {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "semester", nargs="?",
        help="Semester to fetch, e.g. 2026_spring (default: every term)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Grade CSV directory (default: %(default)s)",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--compare", action="store_true",
        help="Compare the selected semester or every term without writing",
    )
    mode.add_argument("--list-terms", action="store_true", help="Print the two newest terms")
    parser.add_argument(
        "--force", action="store_true",
        help="Replace the selected semester even if sections would be lost",
    )
    args = parser.parse_args()
    semester = args.semester
    if args.list_terms and semester is not None:
        parser.error("--list-terms takes no semester")
    if args.force and semester is None:
        parser.error("--force needs a semester")
    if semester is not None:
        semester = semester.lower()
        year, _, season = semester.partition("_")
        if not re.fullmatch("[0-9]{4}", year) or season.title() not in SEASON_ORDER:
            parser.error("semester must be in year_season format, e.g. 2026_spring")
        term = f"{year} {season.title()}"

    engine = QlikEngine(resolve_app_id())
    try:
        if semester is None:
            terms = recognized_terms(engine.field_values("Term Desc"))
            if not terms:
                raise SystemExit("UVA's grade app returned no recognized terms.")
            if args.list_terms:
                for term in terms[:2]:
                    print(term)
                return
        else:
            terms = [term]

        failed = []
        for term in terms:
            path = csv_path(args.output_dir, term)
            print(f"Comparing {term} with {path}")
            try:
                sections, grades = fetch_term(engine, term)
                rows = build_rows(term, sections, grades, load_sis_instructors(path.stem))
                keep_known_instructors(path, rows)
                text = render_csv(rows)
                matches = compare_csv(path, text)
                if args.compare or matches:
                    continue
                if not args.force:
                    check_losses(path, rows)
                write_csv(path, text)
            except RejectedTerm as error:
                if semester is not None:
                    raise
                warn(f"{error} Nothing was written for {term}.")
            except (RuntimeError, OSError, websocket.WebSocketException) as error:
                if semester is not None:
                    raise
                warn(f"{term} failed: {error}")
                failed.append(term)
        if failed:
            raise SystemExit(f"Failed to fetch {', '.join(failed)}.")
    finally:
        engine.close()


if __name__ == "__main__":
    main()
