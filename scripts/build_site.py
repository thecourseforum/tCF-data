import json
import shutil
import sys
from pathlib import Path


def build(data: Path, site: Path, out: Path) -> None:
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(site, out)
    files = []
    for csv in sorted(data.rglob("*.csv")):
        rel = csv.relative_to(data)
        dest = out / "data" / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(csv, dest)
        files.append({"path": f"data/{rel.as_posix()}", "bytes": csv.stat().st_size})
    (out / "manifest.json").write_text(json.dumps({"files": files}, indent=2))


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else root / "_site"
    build(root / "data", root / "site", out)
