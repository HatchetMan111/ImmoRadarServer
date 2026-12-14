"""SQLite-Zugriff für ImmoRadar.

Eine Datei, ein Writer, WAL-Mode (wie MediathekLoader). Tabellen:

  * portal_listings   – ein Inserat pro Portal (Rohbasis, Snapshot-Anker)
  * snapshots         – Preis-/Status-Historie je Inserat (nur bei Änderung)
  * search_agents     – gespeicherte Filter-Suchen mit Alarm-Zustand
  * agent_seen        – welche Inserate ein Agent schon gemeldet hat
  * alerts            – Ereignis-Protokoll (neu / preissenkung / gone)
  * adapter_health    – Laufstatus je Portal-Adapter (401/403/429-Zähler)
  * saved_objects     – Merkliste (auf canonical_id des besten Inserats)
  * settings / meta   – Konfiguration (3-Ebenen) + Schema-Version

Dedup: `canonical_id` auf portal_listings gruppiert Portaleinträge zum
selben realen Objekt. Default ist die eigene Inserat-ID; der Fuzzy-Abgleich
beim Ingest hängt Duplikate an das Original. Unsichere Treffer bekommen
`dedup_status='pruefen'` und landen in der UI-Prüfqueue.
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
  key        TEXT PRIMARY KEY,
  value      TEXT NOT NULL,
  updated_at TEXT
);

CREATE TABLE IF NOT EXISTS portal_listings (
  id                INTEGER PRIMARY KEY AUTOINCREMENT,
  portal            TEXT NOT NULL,
  portal_objekt_id  TEXT NOT NULL,
  url               TEXT,
  titel             TEXT,
  offer_type        TEXT NOT NULL DEFAULT 'kauf',   -- kauf|miete
  typ               TEXT,                            -- ETW|EFH|MFH|Grundstueck|sonstige
  preis             REAL,
  plz               TEXT,
  ort               TEXT,
  strasse           TEXT,
  zimmer            REAL,
  wohnflaeche_m2    REAL,
  grundstueck_m2    REAL,
  baujahr           INTEGER,
  energieklasse     TEXT,
  kaltmiete_monat   REAL,
  beschreibung      TEXT,
  anbieter_typ      TEXT,
  fotos_json        TEXT NOT NULL DEFAULT '[]',
  status            TEXT NOT NULL DEFAULT 'active', -- active|gone|reserved|sold
  hash              TEXT,
  canonical_id      INTEGER,
  dedup_status      TEXT NOT NULL DEFAULT 'eigen',  -- eigen|auto|pruefen|manuell
  miss_count        INTEGER NOT NULL DEFAULT 0,
  first_seen        TEXT NOT NULL,
  last_seen         TEXT NOT NULL,
  UNIQUE(portal, portal_objekt_id)
);

CREATE TABLE IF NOT EXISTS snapshots (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  listing_id INTEGER NOT NULL REFERENCES portal_listings(id),
  ts         TEXT NOT NULL,
  preis      REAL,
  status     TEXT,
  hash       TEXT
);

CREATE TABLE IF NOT EXISTS search_agents (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  name            TEXT NOT NULL,
  filter_json     TEXT NOT NULL DEFAULT '{}',
  active          INTEGER NOT NULL DEFAULT 1,
  last_check      TEXT,
  created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_seen (
  agent_id   INTEGER NOT NULL REFERENCES search_agents(id),
  listing_id INTEGER NOT NULL REFERENCES portal_listings(id),
  seen_at    TEXT NOT NULL,
  PRIMARY KEY(agent_id, listing_id)
);

CREATE TABLE IF NOT EXISTS alerts (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  agent_id   INTEGER,
  listing_id INTEGER,
  kind       TEXT NOT NULL,          -- neu|preissenkung|gone|adapter
  detail     TEXT,
  sent_at    TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS adapter_health (
  portal        TEXT PRIMARY KEY,
  klasse        TEXT,                -- A|B|C|D (siehe adapters/base.py)
  status        TEXT NOT NULL DEFAULT 'unknown',  -- ok|blocked|error|disabled
  last_ok       TEXT,
  last_error    TEXT,
  last_error_at TEXT,
  consec_fail   INTEGER NOT NULL DEFAULT 0,
  hits_401      INTEGER NOT NULL DEFAULT 0,
  hits_403      INTEGER NOT NULL DEFAULT 0,
  hits_429      INTEGER NOT NULL DEFAULT 0,
  total_seen    INTEGER NOT NULL DEFAULT 0,
  updated_at    TEXT
);

CREATE TABLE IF NOT EXISTS saved_objects (
  canonical_id INTEGER PRIMARY KEY,
  note         TEXT,
  created_at   TEXT NOT NULL
);
"""

INDEXES = """
CREATE INDEX IF NOT EXISTS idx_listings_portal_id ON portal_listings(portal, portal_objekt_id);
CREATE INDEX IF NOT EXISTS idx_listings_canonical ON portal_listings(canonical_id);
CREATE INDEX IF NOT EXISTS idx_listings_plz ON portal_listings(plz);
CREATE INDEX IF NOT EXISTS idx_listings_status ON portal_listings(status);
CREATE INDEX IF NOT EXISTS idx_snapshots_listing ON snapshots(listing_id, ts);
CREATE INDEX IF NOT EXISTS idx_alerts_created ON alerts(created_at DESC);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    """Dünner SQLite-Wrapper. Ein Thread, ein Connection-Objekt mit Lock."""

    def __init__(self, path: str):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self.conn.executescript(SCHEMA)
            self.conn.executescript(INDEXES)
            self.conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
            self.conn.commit()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                yield self.conn
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise

    def query(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def query_one(self, sql: str, params: tuple = ()) -> dict[str, Any] | None:
        with self._lock:
            row = self.conn.execute(sql, params).fetchone()
            return dict(row) if row is not None else None

    def execute(self, sql: str, params: tuple = ()) -> int:
        with self._lock:
            cur = self.conn.execute(sql, params)
            self.conn.commit()
            return cur.lastrowid or 0

    # ---------------------------------------------------------- Adapter-Health
    def record_adapter_ok(self, portal: str, klasse: str, seen: int = 0) -> None:
        ts = now_iso()
        with self.transaction() as con:
            con.execute(
                """INSERT INTO adapter_health(portal, klasse, status, last_ok,
                       consec_fail, total_seen, updated_at)
                   VALUES(?,?,?,?,0,?,?)
                   ON CONFLICT(portal) DO UPDATE SET
                     klasse=excluded.klasse, status='ok', last_ok=excluded.last_ok,
                     last_error=NULL, consec_fail=0,
                     total_seen=total_seen+excluded.total_seen,
                     updated_at=excluded.updated_at""",
                (portal, klasse, "ok", ts, seen, ts),
            )

    def record_adapter_error(self, portal: str, klasse: str, status_code: int | None,
                             message: str) -> None:
        ts = now_iso()
        col = {401: "hits_401", 403: "hits_403", 429: "hits_429"}.get(status_code or 0)
        status = "blocked" if status_code in (401, 403, 429) else "error"
        with self.transaction() as con:
            con.execute(
                """INSERT INTO adapter_health(portal, klasse, status, last_error,
                       last_error_at, consec_fail, updated_at)
                   VALUES(?,?,?,?,?,?,?)
                   ON CONFLICT(portal) DO UPDATE SET
                     klasse=excluded.klasse, status=excluded.status,
                     last_error=excluded.last_error, last_error_at=excluded.last_error_at,
                     consec_fail=consec_fail+1, updated_at=excluded.updated_at""",
                (portal, klasse, status, str(message)[:300], ts, 1, ts),
            )
            if col:
                con.execute(
                    f"UPDATE adapter_health SET {col}={col}+1 WHERE portal=?",  # noqa: S608 – col ist eine feste Map
                    (portal,),
                )

    def record_adapter_disabled(self, portal: str, klasse: str, reason: str) -> None:
        ts = now_iso()
        with self.transaction() as con:
            con.execute(
                """INSERT INTO adapter_health(portal, klasse, status, last_error, updated_at)
                   VALUES(?,?, 'disabled', ?, ?)
                   ON CONFLICT(portal) DO UPDATE SET
                     klasse=excluded.klasse, status='disabled',
                     last_error=excluded.last_error, updated_at=excluded.updated_at""",
                (portal, klasse, reason[:300], ts),
            )

    def record_adapter_ready(self, portal: str, klasse: str) -> None:
        """Adapter ist einsatzbereit (z. B. URL-Import), war aber noch nie
        erfolgreich im Einsatz – weder 'ok' (kein last_ok-Lauf) noch
        'disabled' (er ist ja aktiv)."""
        ts = now_iso()
        with self.transaction() as con:
            con.execute(
                """INSERT INTO adapter_health(portal, klasse, status, updated_at)
                   VALUES(?,?, 'ready', ?)
                   ON CONFLICT(portal) DO UPDATE SET
                     klasse=excluded.klasse,
                     status=CASE WHEN adapter_health.status='disabled'
                                 THEN 'ready' ELSE adapter_health.status END,
                     updated_at=excluded.updated_at""",
                (portal, klasse, ts),
            )
