"""Throwaway local PostgreSQL 16 server for service tests (no Docker needed).

    python harness/test_db.py start   # initdb into .testdb/ (git-ignored), listen on 127.0.0.1:55433
    python harness/test_db.py stop
    python harness/test_db.py status

Service test suites create their OWN fresh database on this server from their own
db/init.sql (database-per-service holds in tests too) using:
    TEST_PG_ADMIN_URL=postgresql://postgres@127.0.0.1:55433/postgres   (default)
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / ".testdb"
PORT = int(os.getenv("TEST_PG_PORT", "55433"))


def _bin(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    for cand in Path("C:/Program Files/PostgreSQL").glob(f"*/bin/{name}.exe"):
        return str(cand)
    sys.exit(f"{name} not found - install PostgreSQL 16 client/server binaries")


def status() -> bool:
    if not DATA.exists():
        return False
    r = subprocess.run([_bin("pg_ctl"), "-D", str(DATA), "status"], capture_output=True, text=True)
    return r.returncode == 0


def start() -> None:
    if status():
        print(f"already running: postgresql://postgres@127.0.0.1:{PORT}/postgres")
        return
    if not (DATA / "PG_VERSION").exists():
        shutil.rmtree(DATA, ignore_errors=True)
        subprocess.run([_bin("initdb"), "-D", str(DATA), "-U", "postgres", "--auth=trust", "-E", "UTF8", "--locale=C"],
                       check=True, capture_output=True)
    subprocess.run([_bin("pg_ctl"), "-D", str(DATA), "-o", f"-p {PORT} -c listen_addresses=127.0.0.1 -c max_connections=300",
                    "-l", str(DATA / "server.log"), "-w", "start"], check=True,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # pipes would be inherited by the server and hang
    print(f"started: postgresql://postgres@127.0.0.1:{PORT}/postgres")


def stop() -> None:
    if status():
        subprocess.run([_bin("pg_ctl"), "-D", str(DATA), "-m", "fast", "stop"], check=True, capture_output=True)
    print("stopped")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    {"start": start, "stop": stop, "status": lambda: print("running" if status() else "stopped")}[cmd]()
