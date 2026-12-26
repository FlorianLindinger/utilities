"""Fail if files to publish name a Windows user folder or this repository's folder."""

import re
import sys
from pathlib import Path

_PLACEHOLDERS = {"username", "public", "default"}


def local_paths(content: str, root: Path) -> list[str]:
    """Find paths of this computer, also with the repeated backslashes of nested JSON."""
    text = re.sub(r"[\\/]+", "/", content)
    found = {
        match[0] for match in re.finditer(r"[a-z]:/users/([^/\"'\r\n]+)", text, re.IGNORECASE)
        if match[1].lower() not in _PLACEHOLDERS
    }
    if root.as_posix().lower() in text.lower():
        found.add(root.as_posix())
    return sorted(found)


def main(files: list[str]) -> int:
    root = Path(__file__).resolve().parents[2]
    failed = False
    for file in map(Path, files):
        for path in local_paths(file.read_text(encoding="utf-8"), root):
            print(f"ERROR: {file.name} contains a path of this computer: {path}", file=sys.stderr)
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
