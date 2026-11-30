"""Online SQLite backup: safe while the server is running."""
import sqlite3
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "data" / "qihuo.db"
OUT_DIR = ROOT / "backup"


def main():
    if not SRC.exists():
        print(f"database not found: {SRC}")
        return
    OUT_DIR.mkdir(exist_ok=True)
    target = OUT_DIR / f"qihuo_{datetime.now():%Y%m%d_%H%M%S}.db"
    src = sqlite3.connect(SRC)
    dst = sqlite3.connect(target)
    try:
        with dst:
            src.backup(dst)
    finally:
        dst.close()
        src.close()
    print(f"backup written: {target}")


if __name__ == "__main__":
    main()
