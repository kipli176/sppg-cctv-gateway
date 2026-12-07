"""Initialize the on-device database (single-site self-service model).

The panel configures itself through the web wizard; this script only ensures
the SQLite schema exists. Run it manually if you want to pre-create the DB
before starting the service (optional — the app also inits on startup).
"""
from __future__ import annotations

import database


def main() -> None:
    database.init_db()
    print("Database siap (sites.db). Jalankan: python run.py")


if __name__ == "__main__":
    main()
