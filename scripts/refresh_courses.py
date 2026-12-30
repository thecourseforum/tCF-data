import csv, io, sys, time
from pathlib import Path
import fetch_page as f

REPO = Path("data/course_data")
OUT = Path("refreshed")
OUT.mkdir(exist_ok=True)

def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)

def key(c):
    return (c.get("subject") or "", str(c.get("catalog_nbr") or ""))

def refresh(term):
    name = f.semester_for_term(term) + ".csv"
    target = OUT / name
    if target.exists():
        log(name, "already done"); return
    start = time.time()
    old_text = (REPO / name).read_text(encoding="utf-8-sig")
    old = list(csv.DictReader(io.StringIO(old_text, newline="")))
    known = {}
    for r in old:
        if (r.get("Description") or "").strip():
            known.setdefault((r["Mnemonic"].strip(), r["Number"].strip()), r["Description"])
    classes, pages, session = f.fetch_pages(term)
    log(name, f"{len(classes)} classes, {pages} pages, {time.time()-start:.0f}s")
    if not classes:
        raise SystemExit("no classes returned")
    pending = sum(f.labels_from_codes(c.get("crse_attr_value")) is None for c in classes)
    log(name, "attribute lookups needed:", pending)
    f.fill_attributes(classes, session, term)
    f.assign_descriptions(classes, known)
    missing = {}
    for c in classes:
        if not c.get("_description"):
            missing.setdefault(key(c), c)
    log(name, "descriptions to fetch:", len(missing))
    filled = {k: t for k, c in missing.items() if (t := f.catalog_description(session, term, c["class_nbr"]))}
    f.assign_descriptions(classes, filled)
    text = f.render_snapshot(classes, old_text)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8", newline="")
    tmp.replace(target)
    log(name, f"saved: {len(old)} -> {len(classes)} classes, {time.time()-start:.0f}s")

failed = []
for term in sys.argv[1:]:
    try:
        refresh(term)
    except (Exception, SystemExit) as e:
        log(term, "FAILED", repr(e)[:300]); failed.append(term)
if failed:
    raise SystemExit(f"failed: {failed}")
