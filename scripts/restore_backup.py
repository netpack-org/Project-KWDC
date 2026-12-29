"""
Puts a KTM-WDC backup into an EMPTY database.

    python scripts/restore_backup.py kwdc-20261230-031500.jsonl.gz "postgresql://...new empty database..."

It stops without changing anything when the database already has rows. Never point it at the live database.
"""
import os
import sys
from pathlib import Path

if len(sys.argv) != 3:
    sys.exit(__doc__)
os.environ["DATABASE_URL"] = sys.argv[2]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine  # noqa: E402

from backend.services.backup import restore  # noqa: E402

url = sys.argv[2].replace("postgres://", "postgresql://", 1)
counts = restore(Path(sys.argv[1]).read_bytes(), create_engine(url))
print(f"Done: {sum(counts.values())} rows in {len(counts)} tables.")
