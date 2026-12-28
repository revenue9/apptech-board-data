#!/usr/bin/env python3
"""Exit 0 when data.json's content_hash differs from HEAD, 1 when unchanged.

Used by the GitHub Actions workflow so days without new content do not create
noisy commits (updated_at and source check times are not part of the hash).
"""

import json
import subprocess
import sys
from pathlib import Path


def main() -> int:
    new = json.loads(Path("data.json").read_text(encoding="utf-8"))
    try:
        raw = subprocess.check_output(
            ["git", "show", "HEAD:data.json"], text=True, stderr=subprocess.DEVNULL
        )
        old = json.loads(raw) if raw.strip() else {}
    except (subprocess.CalledProcessError, ValueError):
        old = {}
    old_hash = str(old.get("content_hash") or "-")
    new_hash = str(new.get("content_hash") or "-")
    changed = old_hash != new_hash
    print(f"content_hash {old_hash[:16]} -> {new_hash[:16]} changed={changed}")
    return 0 if changed else 1


if __name__ == "__main__":
    sys.exit(main())
