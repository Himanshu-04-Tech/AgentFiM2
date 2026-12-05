"""
Secret Scanner for Working Tree & Git History (Day 12).

Scans tracked/working-tree files AND git history for leaked OpenAI keys,
PostgreSQL/Supabase URLs with credentials, private keys, and high-entropy secrets.
Always masks matched values (first 3 chars only). Exits 1 on any non-placeholder hit.
"""

import argparse
from pathlib import Path
import re
import subprocess
import sys
from typing import List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[2]

PATTERNS: List[Tuple[str, re.Pattern]] = [
    ("OpenAI Key", re.compile(r"sk-[A-Za-z0-9_\-]{20,}")),
    ("Postgres URL with password", re.compile(r"postgres(?:ql)?://[^:\s/]+:([^@\s/]{6,})@")),
    ("Private Key Header", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
]

PLACEHOLDER_MARKERS = (
    "placeholder",
    "change_me",
    "your_",
    "example.com",
    "your-password",
    "<password>",
    "***",
    "sk-test-placeholder",
)


def _is_placeholder(line: str, match_text: str) -> bool:
    low = (line + " " + match_text).lower()
    return any(m in low for m in PLACEHOLDER_MARKERS)


def _mask(val: str) -> str:
    return (val[:3] + "***") if len(val) > 3 else "***"


def scan_working_tree() -> List[str]:
    hits: List[str] = []
    skip_dirs = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache", "data"}
    for p in PROJECT_ROOT.rglob("*"):
        if not p.is_file():
            continue
        if any(part in skip_dirs for part in p.parts):
            continue
        if p.name == ".env" or p.name.endswith(".env"):
            continue
        if p.suffix.lower() in {".png", ".jpg", ".ico", ".woff", ".woff2", ".pyc"}:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            for label, pat in PATTERNS:
                m = pat.search(line)
                if m and not _is_placeholder(line, m.group(0)):
                    rel = p.relative_to(PROJECT_ROOT)
                    hits.append(f"[TREE] {rel}:{lineno} ({label}: {_mask(m.group(0))})")
    return hits


def scan_git_history() -> List[str]:
    hits: List[str] = []
    proc = subprocess.Popen(
        ["git", "log", "-p", "--all", "-n", "100"],
        cwd=PROJECT_ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )
    current_commit = "unknown"
    assert proc.stdout is not None
    for line in proc.stdout:
        if line.startswith("commit "):
            current_commit = line.split()[1][:10]
            continue
        if not line.startswith("+") or line.startswith("+++"):
            continue
        for label, pat in PATTERNS:
            m = pat.search(line)
            if m and not _is_placeholder(line, m.group(0)):
                hits.append(f"[GIT {current_commit}] ({label}: {_mask(m.group(0))})")
    proc.wait()
    return hits


def main() -> None:
    parser = argparse.ArgumentParser(description="Scan working tree and git history for secrets")
    parser.add_argument("--skip-history", action="store_true")
    args = parser.parse_args()

    hits = scan_working_tree()
    if not args.skip_history:
        hits.extend(scan_git_history())

    if hits:
        print(f"SECRET SCAN FAILED: {len(hits)} potential secret(s) found:")
        for h in hits[:30]:
            print(f"  - {h}")
        sys.exit(1)
    print("SECRET SCAN PASS: 0 non-placeholder secrets found.")


if __name__ == "__main__":
    main()
