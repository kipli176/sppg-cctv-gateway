"""SQLite persistence for the SPPG CCTV Gateway (self-service, ON-DEVICE).

Three logical stores live in one file (``sites.db``):

* ``sites``   — the local device's single site row (site_id = 'local').
* ``secrets`` — site-scoped secrets (WireGuard keys, DVR passwords, VPN creds).
  These are NEVER exposed through the API once stored.
* ``logs``    — recent deploy/verify log lines.

This module is dependency-free (stdlib ``sqlite3`` only).
"""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "sites.db"
_lock = threading.Lock()

SITE_COLUMNS = [
    "site_id", "nama_lokasi", "ip_dvr", "dvr_brand", "port_onvif", "port_rtsp",
    "port_sdk", "subnet_lan", "lan_interface", "vpn_type", "vpn_interface",
    "wg_address", "wg_server_endpoint", "wg_server_public_key",
    "wg_allowed_ips", "wg_persistent_keepalive",
    "status_tunnel", "status_dvr", "last_deploy", "last_verify",
    "verify_results", "created_at", "updated_at",
]

DEFAULT_VALUES: dict[str, object] = {
    "nama_lokasi": "Lokasi SPPG",
    "dvr_brand": "hikvision",
    "port_onvif": 80,
    "port_rtsp": 554,
    "port_sdk": 8000,
    "subnet_lan": "",
    "lan_interface": "eth0",
    "vpn_type": "wireguard",
    "vpn_interface": "wg0",
    "wg_address": "",
    "wg_server_endpoint": "",
    "wg_server_public_key": "",
    "wg_allowed_ips": "0.0.0.0/0",
    "wg_persistent_keepalive": 25,
    "status_tunnel": "unknown",
    "status_dvr": "unknown",
    "last_deploy": "",
    "last_verify": "",
    "verify_results": "",
}

# Secret keys the UI/API tracks for the "is configured" flags.
SECRET_KEYS = [
    "dvr_admin_username",
    "dvr_admin_password",
    "wg_private_key",
    "openvpn_config",
]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sites (
  site_id                 TEXT PRIMARY KEY,
  nama_lokasi             TEXT NOT NULL,
  ip_dvr                  TEXT NOT NULL,
  dvr_brand               TEXT NOT NULL DEFAULT 'hikvision',
  port_onvif              INTEGER NOT NULL DEFAULT 80,
  port_rtsp               INTEGER NOT NULL DEFAULT 554,
  port_sdk                INTEGER NOT NULL DEFAULT 8000,
  subnet_lan              TEXT NOT NULL DEFAULT '',
  lan_interface           TEXT NOT NULL DEFAULT 'eth0',
  vpn_type                TEXT NOT NULL DEFAULT 'wireguard',
  vpn_interface           TEXT NOT NULL DEFAULT 'wg0',
  wg_address              TEXT NOT NULL DEFAULT '',
  wg_server_endpoint      TEXT NOT NULL DEFAULT '',
  wg_server_public_key    TEXT NOT NULL DEFAULT '',
  wg_allowed_ips          TEXT NOT NULL DEFAULT '0.0.0.0/0',
  wg_persistent_keepalive INTEGER NOT NULL DEFAULT 25,
  status_tunnel           TEXT NOT NULL DEFAULT 'unknown',
  status_dvr              TEXT NOT NULL DEFAULT 'unknown',
  last_deploy             TEXT NOT NULL DEFAULT '',
  last_verify             TEXT NOT NULL DEFAULT '',
  verify_results          TEXT NOT NULL DEFAULT '',
  created_at              TEXT NOT NULL,
  updated_at              TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS secrets (
  site_id TEXT NOT NULL,
  key     TEXT NOT NULL,
  value   TEXT NOT NULL,
  PRIMARY KEY (site_id, key)
);

CREATE TABLE IF NOT EXISTS logs (
  id      INTEGER PRIMARY KEY AUTOINCREMENT,
  site_id TEXT NOT NULL,
  ts      TEXT NOT NULL,
  stream  TEXT NOT NULL,
  line    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_logs_site ON logs(site_id, id);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    with _lock, _conn() as conn:
        conn.executescript(_SCHEMA)
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(sites)")]
        if "verify_results" not in cols:
            conn.execute(
                "ALTER TABLE sites ADD COLUMN verify_results TEXT NOT NULL DEFAULT ''"
            )
        if "dvr_brand" not in cols:
            conn.execute(
                "ALTER TABLE sites ADD COLUMN dvr_brand TEXT NOT NULL DEFAULT 'hikvision'"
            )


# --------------------------------------------------------------------------- #
# Sites
# --------------------------------------------------------------------------- #

def _secrets_present(site_id: str) -> dict[str, bool]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT key FROM secrets WHERE site_id = ?", (site_id,)
        ).fetchall()
    present = {k: False for k in SECRET_KEYS}
    for r in rows:
        if r["key"] in present:
            present[r["key"]] = True
    return present


def _attach(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["secrets_present"] = _secrets_present(d["site_id"])
    raw = d.get("verify_results") or ""
    try:
        d["verify_results"] = json.loads(raw) if raw else []
    except Exception:
        d["verify_results"] = []
    return d


def list_sites() -> list[dict]:
    with _conn() as conn:
        rows = conn.execute("SELECT * FROM sites ORDER BY created_at DESC").fetchall()
    return [_attach(r) for r in rows]


def get_site(site_id: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute(
            "SELECT * FROM sites WHERE site_id = ?", (site_id,)
        ).fetchone()
    return _attach(row) if row else None


def create_site(data: dict) -> dict:
    t = now()
    values: dict[str, object] = dict(DEFAULT_VALUES)
    values.update(data)
    values["site_id"] = data["site_id"]
    values["created_at"] = t
    values["updated_at"] = t
    cols = [c for c in SITE_COLUMNS]
    placeholders = ", ".join("?" for _ in cols)
    params = [values.get(c) for c in cols]
    sql = f"INSERT INTO sites ({', '.join(cols)}) VALUES ({placeholders})"
    with _lock, _conn() as conn:
        conn.execute(sql, params)
    return get_site(data["site_id"])


def update_site(site_id: str, data: dict) -> dict | None:
    if not data:
        return get_site(site_id)
    data = dict(data)
    data["updated_at"] = now()
    allowed = [c for c in SITE_COLUMNS if c in data and c != "site_id"]
    if not allowed:
        return get_site(site_id)
    sets = ", ".join(f"{c} = ?" for c in allowed)
    params = [data[c] for c in allowed] + [site_id]
    sql = f"UPDATE sites SET {sets} WHERE site_id = ?"
    with _lock, _conn() as conn:
        conn.execute(sql, params)
    return get_site(site_id)


def delete_site(site_id: str) -> None:
    with _lock, _conn() as conn:
        conn.execute("DELETE FROM sites WHERE site_id = ?", (site_id,))
        conn.execute("DELETE FROM secrets WHERE site_id = ?", (site_id,))
        conn.execute("DELETE FROM logs WHERE site_id = ?", (site_id,))


# --------------------------------------------------------------------------- #
# Secrets
# --------------------------------------------------------------------------- #

def set_secret(site_id: str, key: str, value: str) -> None:
    with _lock, _conn() as conn:
        conn.execute(
            "INSERT INTO secrets (site_id, key, value) VALUES (?, ?, ?) "
            "ON CONFLICT(site_id, key) DO UPDATE SET value = excluded.value",
            (site_id, key, value),
        )


def set_secrets(site_id: str, mapping: dict[str, str]) -> None:
    for key, value in mapping.items():
        if value not in (None, ""):
            set_secret(site_id, key, str(value))


def get_secret(site_id: str, key: str) -> str | None:
    with _conn() as conn:
        row = conn.execute(
            "SELECT value FROM secrets WHERE site_id = ? AND key = ?",
            (site_id, key),
        ).fetchone()
    return row["value"] if row else None


def get_all_secrets(site_id: str) -> dict[str, str]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT key, value FROM secrets WHERE site_id = ?", (site_id,)
        ).fetchall()
    return {r["key"]: r["value"] for r in rows}


def delete_secret(site_id: str, key: str) -> None:
    with _lock, _conn() as conn:
        conn.execute(
            "DELETE FROM secrets WHERE site_id = ? AND key = ?", (site_id, key)
        )


def set_verify_results(site_id: str, results: list[dict]) -> None:
    with _lock, _conn() as conn:
        conn.execute(
            "UPDATE sites SET verify_results = ?, updated_at = ? WHERE site_id = ?",
            (json.dumps(results), now(), site_id),
        )


# --------------------------------------------------------------------------- #
# Logs
# --------------------------------------------------------------------------- #

LOG_RETENTION = 2000  # keep the most recent N lines per site


def append_log(site_id: str, stream: str, line: str) -> None:
    with _lock, _conn() as conn:
        conn.execute(
            "INSERT INTO logs (site_id, ts, stream, line) VALUES (?, ?, ?, ?)",
            (site_id, now(), stream, line),
        )
        conn.execute(
            "DELETE FROM logs WHERE site_id = ? AND id NOT IN "
            "(SELECT id FROM logs WHERE site_id = ? ORDER BY id DESC LIMIT ?)",
            (site_id, site_id, LOG_RETENTION),
        )


def get_logs(site_id: str, limit: int = 500) -> list[dict]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT ts, stream, line FROM logs WHERE site_id = ? "
            "ORDER BY id DESC LIMIT ?",
            (site_id, limit),
        ).fetchall()
    return [dict(r) for r in reversed(rows)]


def clear_logs(site_id: str) -> None:
    with _lock, _conn() as conn:
        conn.execute("DELETE FROM logs WHERE site_id = ?", (site_id,))


# --------------------------------------------------------------------------- #
# Status summary
# --------------------------------------------------------------------------- #

def summary() -> dict[str, int]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT status_tunnel, status_dvr FROM sites"
        ).fetchall()
    total = len(rows)
    tunnel_up = sum(1 for r in rows if r["status_tunnel"] == "up")
    dvr_up = sum(1 for r in rows if r["status_dvr"] == "up")
    return {"total": total, "tunnel_up": tunnel_up, "dvr_up": dvr_up}
