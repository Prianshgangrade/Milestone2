"""Repository secret scan (DEP-02). Exit 0 when clean, 1 when a finding is printed.

    .venv/Scripts/python harness/secret_scan.py [--root PATH]

Findings are printed as `file:line: RULE (value REDACTED)` - the matched value is never shown.
A local `.env` is fine as long as Git ignores it; its contents are never read.
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "dist", ".testdb", "__pycache__", ".pytest_cache", ".mypy_cache"}
SKIP_EXT = {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".ico", ".zip", ".gz", ".whl", ".pyc", ".exe", ".dll", ".docx", ".woff", ".woff2"}
CODE_EXT = {".py", ".ts", ".tsx", ".js", ".mjs", ".cjs", ".json", ".md"}
MAX_BYTES = 5 * 1024 * 1024

NAME = r"[A-Z0-9_]*(?:_KEY|_SECRET|PASSWORD|_PASS)"
RULES = [
    ("AZURE_STORAGE_ACCOUNT_KEY", re.compile(r"AccountKey=[A-Za-z0-9+/=]{40,}")),
    ("PEM_PRIVATE_KEY", re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----")),
    ("OPENAI_STYLE_KEY", re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{20,}")),
    ("AWS_ACCESS_KEY", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("AWS_SECRET_KEY", re.compile(r"(?i)aws_secret_access_key\s*[=:]\s*['\"]?[A-Z0-9/+=]{40}")),
]
JWT_RULE = ("HARDCODED_JWT", re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"))
QUOTED_ASSIGN = re.compile(rf"\b({NAME})\b['\"]?\s*[:=]\s*(['\"])(.*?)\2")
ENV_ASSIGN = re.compile(rf"^\s*(?:export\s+|-\s+)?['\"]?({NAME})['\"]?\s*[:=]\s*([^\s#'\"]*)\s*(?:#.*)?$")
DUMMY_WORDS = ("test", "dummy", "fake", "example", "mock", "sample", "changeme", "placeholder", "xxxx")


def is_test_path(rel: Path) -> bool:
    parts = [p.lower() for p in rel.parts]
    name = parts[-1]
    return any(p in ("tests", "test", "__tests__") for p in parts[:-1]) or name.startswith("test_") \
        or ".test." in name or ".spec." in name or name == "conftest.py"


def is_placeholder(value: str) -> bool:
    v = value.strip()
    return (not v or v.startswith("<") or "${" in v or v.startswith("$") or v.lower() in ("none", "null", "true", "false")
            or v.startswith("your-") or v.startswith("os.") or v.startswith("process.env"))


def looks_real(value: str, in_test: bool) -> bool:
    if is_placeholder(value) or len(value.strip()) < 8:
        return False
    if in_test:  # tests may hold short dummy literals; only long, non-dummy values look like real keys
        return len(value.strip()) >= 20 and not any(w in value.lower() for w in DUMMY_WORDS)
    return True


def git_ignored(root: Path, path: Path) -> bool:
    try:
        return subprocess.run(["git", "check-ignore", "-q", str(path)], cwd=root,
                              capture_output=True).returncode == 0
    except OSError:  # git not available: fall back to the root .gitignore listing .env
        gi = root / ".gitignore"
        return gi.exists() and ".env" in gi.read_text(encoding="utf-8", errors="replace").split()


def is_env_file(name: str) -> bool:
    return (name == ".env" or name.startswith(".env.")) and name != ".env.example"


def scan_text(rel: Path, text: str):
    in_test = is_test_path(rel)
    code = rel.suffix.lower() in CODE_EXT
    for no, line in enumerate(text.splitlines(), 1):
        for rule, rx in RULES:
            if rx.search(line):
                yield no, rule
        if not in_test and JWT_RULE[1].search(line):
            yield no, JWT_RULE[0]
        for m in QUOTED_ASSIGN.finditer(line):
            if looks_real(m.group(3), in_test):
                yield no, f"HARDCODED_{m.group(1)}"
        if not code:
            m = ENV_ASSIGN.match(line)
            if m and looks_real(m.group(2), in_test):
                yield no, f"HARDCODED_{m.group(1)}"


def scan(root: Path) -> list[str]:
    findings = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if any(p in SKIP_DIRS for p in rel.parts) or not path.is_file():
            continue
        if is_env_file(path.name):
            if not git_ignored(root, path):
                findings.append(f"{rel.as_posix()}:0: ENV_FILE_NOT_GITIGNORED (value REDACTED)")
            continue  # never read a local env file
        if path.suffix.lower() in SKIP_EXT or path.stat().st_size > MAX_BYTES:
            continue
        data = path.read_bytes()
        if b"\0" in data[:8192]:
            continue
        text = data.decode("utf-8", errors="replace")
        for no, rule in scan_text(rel, text):
            findings.append(f"{rel.as_posix()}:{no}: {rule} (value REDACTED)")
    return findings


def main() -> int:
    ap = argparse.ArgumentParser(description="Scan the repository for committed secrets.")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    root = Path(ap.parse_args().root).resolve()
    findings = scan(root)
    for f in findings:
        print(f)
    if findings:
        print(f"secret_scan: {len(findings)} finding(s) - FAIL")
        return 1
    print("secret_scan: clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
