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


def size(n):
    return f"{n / 1048576:.1f} MB" if n > 1048576 else f"{-(-n // 1024)} KB"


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


def read(path):
    with path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.reader(fh)
        return next(reader), list(reader)


def write(path, header, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)
    return path.stat().st_size


def split(header, rows, folder):
    column = header.index("Mnemonic")
    groups = {}
    for row in rows:
        groups.setdefault(row[column], []).append(row)
    return [(name, write(folder / f"{name}.csv", header, groups[name]), len(groups[name])) for name in sorted(groups)]


def page(title, body):
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<link rel="stylesheet" href="/style.css">
</head>
<body>
{body}
</body>
</html>
"""


def link(href, text):
    return f'<a href="{html.escape(href)}">{html.escape(text)}</a>'


def department_page(term, departments):
    items = "\n".join(
        f"<li>{link(f'/data/course_data/{term}/{name}.csv', name)}"
        f" <small>{rows} sections, {size(nbytes)}</small></li>"
        for name, nbytes, rows in departments
    )
    title = f"{term_label(term)} courses by department"
    body = (
        f"<p>{link('/', 'tCF Data')}</p>\n<h1>{html.escape(title)}</h1>\n"
        f"<p>Every section in {html.escape(term_label(term))}: "
        f"{link(f'/data/course_data/{term}.csv', f'{term}.csv')}. "
        f"Column definitions: {link('/llms.txt', 'llms.txt')}.</p>\n<ul>\n{items}\n</ul>"
    )
    return page(title, body)


def index_page(groups):
    sections = []
    for group, files in groups.items():
        items = []
        for path, nbytes in files:
            stem = Path(path).stem
            extra = ""
            if group == "course_data":
                extra = f" {link(f'/data/course_data/{stem}/index.html', 'by department')}"
            items.append(f"<li>{link('/' + path, term_label(stem))}<span>{extra} <small>{size(nbytes)}</small></span></li>")
        sections.append(f"<h2>{html.escape(GROUPS.get(group, group))}</h2>\n<ul>\n" + "\n".join(items) + "\n</ul>")
    body = (
        "<h1>tCF Data</h1>\n"
        "<p>Course listings, grade distributions and student organizations at the University of Virginia, "
        "from theCourseForum. Every file is a CSV with a header row. Course files come whole and split by department. "
        f"{link('/llms.txt', 'llms.txt')} lists the URL patterns and what each column means.</p>\n"
        + "\n".join(sections)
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
        f"{{term}} is {{year}}_{{season}}, where {{season}} is january, spring, summer or fall, such as {example}. "
        "{MNEMONIC} is a subject code in capitals, such as CS, ECON or APMA.",
        "",
        f"- One department's sections in one term: {SITE_URL}/data/course_data/{{term}}/{{MNEMONIC}}.csv "
        f"(for example {SITE_URL}/data/course_data/{example}/CS.csv). Most are under 200 KB.",
        f"- Departments offered in a term: {SITE_URL}/data/course_data/{{term}}/index.html",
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
            header, rows = read(source)
            headers[group][stem] = {key(column): column for column in header}
            if group == "course_data":
                folder = out / "data" / "course_data" / stem
                departments = split(header, rows, folder)
                (folder / "index.html").write_text(department_page(stem, departments), encoding="utf-8")
                pages.append(f"/data/course_data/{stem}/index.html")
    for files in groups.values():
        files.sort(key=lambda item: (term_key(Path(item[0]).stem), item[0]), reverse=True)
    pages[2:] = sorted(pages[2:], key=lambda url: term_key(url.split("/")[3]), reverse=True)
    files = [{"path": path, "bytes": nbytes} for group in groups.values() for path, nbytes in group]
    (out / "manifest.json").write_text(json.dumps({"files": files}, indent=2), encoding="utf-8")
    (out / "index.html").write_text(index_page(groups), encoding="utf-8")
    (out / "llms.txt").write_text(llms(groups, headers), encoding="utf-8")
    (out / "sitemap.xml").write_text(sitemap(pages), encoding="utf-8")


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else root / "_site"
    build(root / "data", root / "site", out)
