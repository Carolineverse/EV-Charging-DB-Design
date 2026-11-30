"""Create the user-approved, empty EV_WEB_TEST database from course SQL sources."""
import re
import secrets
import subprocess
import tempfile
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = next(ROOT.glob("04_*"))
TARGET = "EV_WEB_TEST"


def execute(sql, database):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".sql", delete=False) as batch:
        batch.write(sql)
    try:
        result = subprocess.run(
            ["sqlcmd", "-S", r".\SQLEXPRESS", "-d", database, "-E", "-C", "-I", "-b", "-f", "65001", "-i", batch.name],
            capture_output=True,
        )
    finally:
        Path(batch.name).unlink()
    if result.returncode:
        # Source expansion contains the generated encryption master key.
        # Print only SQL Server's error output, never the input batch.
        raise RuntimeError((result.stdout + result.stderr).decode("utf-8", errors="replace")[-2500:])


def expand(path):
    source = path.read_text(encoding="utf-8-sig")
    def include(match):
        relative = match[1].strip().replace("\\", "/")
        return expand(SOURCE / relative)
    return re.sub(r"^:r\s+(.+)$", include, source, flags=re.MULTILINE)


if __name__ == "__main__":
    execute("""
        IF DB_ID(N'EV_WEB_TEST') IS NOT NULL
            THROW 51000, 'EV_WEB_TEST already exists. Inspect it before proceeding.', 1;
        CREATE DATABASE EV_WEB_TEST;
    """, "master")
    sql = expand(SOURCE / "install_all.sql").replace("EV_B_TEST", TARGET)
    os.environ["EV_MASTER_KEY_PASSWORD"] = secrets.token_urlsafe(36)
    execute(sql, TARGET)
    print("Created and initialized EV_WEB_TEST.")
