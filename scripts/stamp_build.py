"""Stamp a PR build from the baseline and completed GitHub milestones."""
import argparse
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
BASELINE = (0, 1)
ENDPOINT = "repos/azcoigreach/c64-ultimate-mcp/milestones?state=closed&per_page=100"
RECORD = "Completed milestone IDs: "
BUILD = r"[0-9]+\.[0-9]+\.[1-9][0-9]*"
FIELDS = {
    "pyproject.toml": ('version = "', '"'),
    "src/c64_ultimate_mcp.py": ('__version__ = "', '"'),
    "inspector/index.html": ('<span id="build">Build ', '</span>'),
}


def closed_milestones():
    """An API failure must never be treated as an empty milestone list."""
    result = subprocess.run(
        ["gh", "api", "--paginate", ENDPOINT, "--jq", ".[].number"],
        check=True, capture_output=True, text=True,
    )
    return {int(value) for value in result.stdout.split()}


def stamp(root, pr, closed, *, check=False):
    if pr < 1:
        raise ValueError("Use a positive GitHub PR number")
    history = root / "BUILDS.md"
    text = history.read_text(encoding="utf-8")
    records = [line for line in text.splitlines() if line.startswith(RECORD)]
    if len(records) != 1:
        raise ValueError("Expected one completed milestone record in BUILDS.md")
    recorded = records[0].removeprefix(RECORD)
    previous = set() if recorded == "none" else {int(n) for n in recorded.split(",")}
    # Preserve prior milestones if one is subsequently reopened or removed.
    completed = previous.union(closed)
    if any(number < 1 for number in completed):
        raise ValueError("Invalid milestone number")
    major, minor = BASELINE
    version = f"{major}.{minor + len(completed)}.{pr}"
    pending = {}
    if completed != previous:
        ids = ", ".join(str(n) for n in sorted(completed))
        pending[history] = text.replace(records[0], RECORD + ids)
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
    parser.add_argument("pr", type=int, help="GitHub pull request number")
    parser.add_argument("--check", action="store_true", help="Report drift without editing")
    parser.add_argument("--offline", action="store_true", help="Use the recorded milestones only")
    args = parser.parse_args()
    try:
        closed = set() if args.offline else closed_milestones()
        print(stamp(ROOT, args.pr, closed, check=args.check))
    except subprocess.CalledProcessError as exc:
        parser.error(exc.stderr.strip() or "GitHub milestone lookup failed")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
