"""Stamp or check a development build after GitHub assigns the PR number."""
import argparse
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
SERIES = r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)"
BUILD = rf"{SERIES}\.[1-9]\d*"
FIELDS = {
    "pyproject.toml": ('version = "', '"'),
    "src/c64_ultimate_mcp.py": ('__version__ = "', '"'),
    "inspector/index.html": ('<span id="build">Build ', '</span>'),
}


def stamp(root, series, pr, *, check=False):
    if not re.fullmatch(SERIES, series, re.ASCII) or pr < 1:
        raise ValueError("Use a major.minor series and a positive PR number")
    version = f"{series}.{pr}"
    pending = {}
    for filename, (prefix, suffix) in FIELDS.items():
        path = root / filename
        text = path.read_text(encoding="utf-8")
        pattern = rf"^{re.escape(prefix)}{BUILD}{re.escape(suffix)}$"
        updated, count = re.subn(pattern, f"{prefix}{version}{suffix}", text, flags=re.M)
        if count != 1:
            raise ValueError(f"Expected exactly one build field in {filename}")
        if updated != text:
            pending[path] = updated
    if check and pending:
        raise ValueError(f"Expected {version} in " + ", ".join(p.name for p in pending))
    for path, text in pending.items():
        path.write_text(text, encoding="utf-8")
    return version


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("series", help="Feature version, e.g. 0.2")
    parser.add_argument("pr", type=int, help="GitHub pull request number")
    parser.add_argument("--check", action="store_true", help="Report drift without editing")
    args = parser.parse_args()
    try:
        print(stamp(ROOT, args.series, args.pr, check=args.check))
    except ValueError as exc:
        parser.error(str(exc))
