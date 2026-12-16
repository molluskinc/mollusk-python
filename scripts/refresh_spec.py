#!/usr/bin/env python3
"""Refresh the vendored API spec (spec/openapi.yaml) from the public URL, then run the contract test.

    python scripts/refresh_spec.py            # download and replace
    python scripts/refresh_spec.py --check    # exit 1 if the vendored copy is out of date

Standard library only. No key is needed: the spec is public.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import sys
import urllib.request
from pathlib import Path

URL = "https://geocoder.mollusk.io/openapi.yaml"
DEST = Path(__file__).resolve().parent.parent / "spec" / "openapi.yaml"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=URL)
    ap.add_argument("--check", action="store_true", help="only compare; exit 1 when they differ")
    args = ap.parse_args()

    req = urllib.request.Request(args.url, headers={"User-Agent": "mollusk-python-spec-refresh"})
    with urllib.request.urlopen(req, timeout=30) as r:
        new = r.read().decode("utf-8")
    old = DEST.read_text(encoding="utf-8") if DEST.exists() else ""
    if new == old:
        print(f"up to date (sha256 {hashlib.sha256(new.encode()).hexdigest()[:16]})")
        return 0
    diff = list(difflib.unified_diff(old.splitlines(), new.splitlines(), "vendored", "live", lineterm="", n=1))
    print("\n".join(diff[:200]))
    if len(diff) > 200:
        print(f"... {len(diff) - 200} more diff lines")
    if args.check:
        return 1
    DEST.write_text(new, encoding="utf-8")
    print(
        f"wrote {DEST} (sha256 {hashlib.sha256(new.encode()).hexdigest()[:16]}); now run: pytest tests/test_contract.py"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
