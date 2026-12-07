import csv
import html
import json
import re
import shutil
import sys
from pathlib import Path

SITE_URL = "https://data.course.forum"
TERM = re.compile(r"(\d{4})_(january|spring|summer|fall)")
SEASON_ORDER = {"january": 1, "spring": 2, "summer": 3, "fall": 4}
EXCLUDED = ("grade_data/test/",)
GROUPS = {"course_data": "Courses", "grade_data": "Grades", "club_data": "Clubs"}

COLUMNS = {
    "course_data": [
        ("ClassNumber", "SIS class number. Unique within a term."),
        ("Mnemonic", "Subject code, such as CS or ECON."),
        ("Number", "Catalog number, such as 2100. Mnemonic and Number together name a course."),
        ("Section", "Section number."),
        ("Type", "Section type, such as Lecture, Discussion, Laboratory, SEM (seminar) or IND (independent study)."),
        ("Units", 'Credits: a number, or a range such as "1 - 12".'),
        ("Instructor1-4", "Up to four instructors."),
        ("Days1-4", 'Up to four meetings: days and times, such as "MoWe 3:30pm - 4:45pm".'),
        ("Room1-4", "Room for each meeting."),
        ("MeetingDates1-4", 'First and last date of each meeting, as "MM/DD/YYYY - MM/DD/YYYY".'),
        ("Title", "Course title."),
        ("Topic", "Topic, for topics courses."),
        ("Status", "Open, Closed or Wait List."),
        ("Enrollment", "Students enrolled."),
        ("EnrollmentLimit", "Section capacity."),
        ("Waitlist", "Students on the wait list."),
        ("WaitlistLimit", "Wait list capacity."),
        ("Description", "Catalog description."),
        ("Disciplines", 'College of Arts & Sciences requirement areas the section counts for, separated by "$".'),
        ("Cost", 'Course materials label: "No Cost Course Materials" or "Low Cost Course Materials".'),
    ],
    "grade_data": [
        ("Term Desc", 'Term, such as "2025 Spring".'),
        ("Subject", "Subject code, such as CS. Matches Mnemonic in the course files."),
        ("Catalog Number", "Catalog number. Matches Number in the course files."),
        ("Class Title", "Course title."),
        ("Course ID", "SIS course ID."),
        ("Primary Instructor Name", 'Instructor, as "Last,First".'),
        ("Class Section", "Section number."),
        ("Class Num", "SIS class number. Matches ClassNumber in the course files."),
        ("Class Academic Group", 'School, such as "College & Graduate Arts & Sci".'),
        ("Course GPA", "Mean GPA of the section."),
        ("# of Students", "Number of students."),
        ("A+ to C-", "Number of students who received each grade."),
        ("DFW", "Number of D, F and withdrawal grades."),
    ],
    "club_data": [
        ("Name", "Organization name."),
        ("Categories", 'Categories, separated by "$".'),
        ("Application", "True or False."),
        ("Description", "Description."),
        ("Time", "Meeting time as the organization wrote it. Often blank."),
        ("Photo", "Image file name."),
    ],
}


def term_key(name):
    match = TERM.fullmatch(name)
    return (int(match[1]), SEASON_ORDER[match[2]]) if match else (0, 0)


def term_label(name):
    match = TERM.fullmatch(name)
    return f"{match[2].capitalize()} {match[1]}" if match else name


def sources(data):
    found = {}
    ordered = sorted(data.rglob("*.csv"), key=lambda p: (-len(p.relative_to(data).parts), p))
    for path in ordered:
        rel = path.relative_to(data)
        if rel.as_posix().startswith(EXCLUDED):
            continue
        if len(rel.parts) == 1:
            if not TERM.fullmatch(rel.stem):
                continue
            rel = Path("course_data") / rel.name
        found[rel.as_posix()] = path
    return found


def read_header(path):
    with path.open(newline="", encoding="utf-8-sig") as fh:
        return next(csv.reader(fh))


def page(title, body):
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<link rel="icon" type="image/svg+xml" href="/logo.svg">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&display=swap">
<link rel="stylesheet" href="/style.css">
</head>
<body>
<header class="header">
<div class="header__inner">
<a href="/" class="header__logo"><img src="/logo.svg" alt="" width="32" height="32"><span>theCourseForum</span><span class="header__tag">Data</span></a>
<nav class="header__nav"><a href="/llms.txt">llms.txt</a><a href="https://thecourseforum.com">theCourseForum</a></nav>
</div>
</header>
<main>
{body}
</main>
<footer class="footer">A student-run nonprofit CIO at the University of Virginia.</footer>
</body>
</html>
"""


def link(href, text):
    return f'<a href="{html.escape(href)}">{html.escape(text)}</a>'


def term_table(files):
    years = {}
    others = []
    for path, _ in files:
        match = TERM.fullmatch(Path(path).stem)
        if match:
            years.setdefault(match[1], {})[match[2]] = path
        else:
            others.append(path)
    rows = []
    for year in sorted(years, reverse=True):
        cells = "".join(
            f"<td>{link('/' + years[year][season], season.capitalize())}</td>" if season in years[year] else "<td></td>"
            for season in SEASON_ORDER
        )
        rows.append(f"<tr><th>{year}</th>{cells}</tr>")
    parts = ['<table class="terms">\n' + "\n".join(rows) + "\n</table>"] if rows else []
    if others:
        parts.append("<ul>\n" + "\n".join(f"<li>{link('/' + path, Path(path).name)}</li>" for path in others) + "\n</ul>")
    return "\n".join(parts)


def index_page(groups):
    sections = {}
    for group, files in groups.items():
        sections[group] = f'<section class="card">\n<h2>{html.escape(GROUPS.get(group, group))}</h2>\n{term_table(files)}\n</section>'
    paired = [sections.pop(group) for group in ("course_data", "grade_data") if group in sections]
    blocks = ['<div class="columns">\n' + "\n".join(paired) + "\n</div>"] if paired else []
    blocks.extend(sections.values())
    body = (
        "<h1>Data</h1>\n"
        '<p class="lead">Course listings, grade distributions and student organizations at the University of Virginia, '
        "as CSV files with a header row. "
        f"{link('/llms.txt', 'llms.txt')} lists the URL patterns and what each column means.</p>\n"
        + "\n".join(blocks)
    )
    return page("tCF Data", body)


def key(column):
    return column.replace(" ", "").lower()


def expand(name):
    if name == "A+ to C-":
        return ["A+", "A", "A-", "B+", "B", "B-", "C+", "C", "C-"]
    match = re.fullmatch(r"(.+)1-4", name)
    return [f"{match[1]}{n}" for n in range(1, 5)] if match else [name]


def coverage(headers, column):
    names = sorted(headers, key=term_key)
    have = [name for name in names if key(column) in headers[name]]
    if len(have) == len(names):
        return None
    if have and names[names.index(have[0]):] == have:
        return f"Present from {have[0]} on."
    missing = [name for name in names if name not in have]
    if len(missing) <= len(have):
        return "Missing in " + ", ".join(missing) + "."
    return "Present only in " + ", ".join(have) + "."


def column_lines(group, headers):
    lines = []
    documented = set()
    for name, text in COLUMNS[group]:
        columns = expand(name)
        documented.update(key(column) for column in columns)
        where = coverage(headers, columns[0]) if headers else None
        lines.append(f"- {name}: {text}" + (f" {where}" if where else ""))
    extra = {}
    for term in sorted(headers, key=term_key):
        for column in headers[term].keys() - documented:
            extra.setdefault(headers[term][column], []).append(term)
    lines.extend(f"- {column}: Not described. Present only in {', '.join(terms)}." for column, terms in sorted(extra.items()))
    if group == "grade_data":
        lines.append("\nHeader spelling varies in a few files, such as TermDesc for Term Desc. Match column names ignoring spaces and case.")
    return "\n".join(lines)


def llms(groups, headers):
    courses = [Path(p).stem for p, _ in groups.get("course_data", [])]
    grades = [Path(p).stem for p, _ in groups.get("grade_data", [])]
    clubs = [p for p, _ in groups.get("club_data", [])]
    example = courses[0] if courses else "2026_fall"
    parts = [
        "# tCF Data",
        "",
        "> Course listings, grade distributions and student organizations at the University of Virginia, "
        "published by theCourseForum as CSV files. Each file is UTF-8 with a header row. "
        "Course files for terms the registrar has published are refreshed daily from SIS.",
        "",
        "## URL patterns",
        "",
        f"{{term}} is {{year}}_{{season}}, where {{season}} is january, spring, summer or fall, such as {example}.",
        "",
        f"- Every section in a term: {SITE_URL}/data/course_data/{{term}}.csv. These run to several MB.",
        f"- Grade distributions for a term: {SITE_URL}/data/grade_data/{{term}}.csv",
        *[f"- Student organizations: {SITE_URL}/{path}" for path in clubs],
        f"- Machine-readable list of the whole-term files with sizes: {SITE_URL}/manifest.json",
        "",
        "## Terms",
        "",
        "- Course terms, newest first: " + ", ".join(courses),
        "- Grade terms, newest first: " + ", ".join(grades),
        "",
        "## Course columns",
        "",
        column_lines("course_data", headers["course_data"]),
        "",
        "## Grade columns",
        "",
        column_lines("grade_data", headers["grade_data"]),
        "",
        "## Organization columns",
        "",
        column_lines("club_data", {}),
        "",
    ]
    return "\n".join(parts)


def sitemap(urls):
    entries = "\n".join(f"  <url><loc>{html.escape(SITE_URL + url)}</loc></url>" for url in urls)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{entries}\n</urlset>\n"
    )


def build(data: Path, site: Path, out: Path) -> None:
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(site, out)
    groups = {}
    headers = {"course_data": {}, "grade_data": {}}
    pages = ["/", "/llms.txt"]
    found = sources(data)
    for rel in sorted(found, key=lambda r: (list(GROUPS).index(r.split("/")[0]) if r.split("/")[0] in GROUPS else len(GROUPS), r)):
        source = found[rel]
        group = rel.split("/")[0] if "/" in rel else "files"
        dest = out / "data" / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, dest)
        groups.setdefault(group, []).append((f"data/{rel}", source.stat().st_size))
        stem = Path(rel).stem
        if group in headers and rel.count("/") == 1 and TERM.fullmatch(stem):
            headers[group][stem] = {key(column): column for column in read_header(source)}
    for files in groups.values():
        files.sort(key=lambda item: (term_key(Path(item[0]).stem), item[0]), reverse=True)
    files = [{"path": path, "bytes": nbytes} for group in groups.values() for path, nbytes in group]
    (out / "manifest.json").write_text(json.dumps({"files": files}, indent=2), encoding="utf-8")
    (out / "index.html").write_text(index_page(groups), encoding="utf-8")
    (out / "llms.txt").write_text(llms(groups, headers), encoding="utf-8")
    (out / "sitemap.xml").write_text(sitemap(pages), encoding="utf-8")


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else root / "_site"
    build(root / "data", root / "site", out)
