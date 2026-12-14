"""ImmoRadar – FastAPI-Anwendung.

Liefert die gebaute web/dist als Frontend aus und darunter die JSON-API.
Bindet an 0.0.0.0 ohne Authentifizierung (LAN/VPN; der Öffentlich-Modus
mit Login ist Phase 3 und im README als eigenes Gate dokumentiert).

Endpunkte:
  GET    /api/health
  GET    /api/stats
  GET    /api/config | POST /api/config
  GET    /api/objects?...            Suche (kanonisch gruppiert)
  GET    /api/objects/{canonical_id} Detail inkl. Preisverlauf + Vergleich
  POST   /api/rendite/preview        Rechner-Vorschau (Slider-Werte)
  POST   /api/import {url}           URL-Import (Klasse C); 409 wenn blockiert
  POST   /api/objects/manual         Manuelle Erfassung (Fallback)
  GET    /api/agents | POST | DELETE /api/agents/{id} | POST .../check
  GET    /api/alerts
  GET    /api/adapters               Adapter-Health (401/403/429-Zähler)
  POST   /api/poll/kleinanzeigen     Manueller Kleinanzeigen-Lauf
  POST   /api/poll/imports           Manueller Import-Poll
  GET    /api/dedup/pruefen | POST /api/dedup/merge | POST /api/dedup/split
  GET    /api/saved | POST /api/saved | DELETE /api/saved/{canonical_id}
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, bewertung, config as config_mod, rendite, workers
from .adapters.base import BlockedError, TransportError, build_adapters
from .db import Database, now_iso
from .ingest import ingest_listing
from .normalize import clean_listing

log = logging.getLogger("immo_radar.api")

DB_PATH = os.environ.get("IMMO_RADAR_DB", "/opt/immo-radar/data/immo-radar.db")
WEB_DIST = Path(os.environ.get("IMMO_RADAR_WEB", "/opt/immo-radar/web/dist"))
HOST = os.environ.get("IMMO_RADAR_HOST", "0.0.0.0")
PORT = int(os.environ.get("IMMO_RADAR_PORT", "8782"))
WORKERS_ENABLED = os.environ.get("IMMO_RADAR_WORKERS", "1") != "0"


# --------------------------------------------------------------- Helfer
def _settings(db: Database) -> dict[str, Any]:
    return config_mod.load(db)


def _latest_preissenkung(db: Database, listing_ids: list[int]) -> bool:
    if not listing_ids:
        return False
    marks = ",".join("?" for _ in listing_ids)
    # marks enthält nur "?"-Platzhalter (keine Nutzereingabe im SQL-Text).
    rows = db.query(
        f"""SELECT listing_id, preis FROM snapshots
             WHERE listing_id IN ({marks}) ORDER BY listing_id, ts""",
        tuple(listing_ids),
    )
    last: dict[int, float] = {}
    for r in rows:
        if r["preis"] is None:
            continue
        lid = int(r["listing_id"])
        if lid in last and float(r["preis"]) < last[lid] - 0.01:
            return True
        last[lid] = float(r["preis"])
    return False


def _enrich(db: Database, listing: dict[str, Any], settings: dict[str, Any]) -> dict[str, Any]:
    """Rendite + Median-Bewertung an ein Listing hängen (ehrlich markiert)."""
    out = dict(listing)
    try:
        out["fotos"] = json.loads(listing.get("fotos_json") or "[]")
    except json.JSONDecodeError:
        out["fotos"] = []
    b = bewertung.bewerte_listing(db, listing)
    out["bewertung"] = b
    miete = listing.get("kaltmiete_monat") or b.get("kaltmiete_geschaetzt_monat")
    r = rendite.compute(listing, settings, kaltmiete_monat=miete) if miete else None
    if r is not None and not listing.get("kaltmiete_monat"):
        r["miete_geschaetzt"] = True
    out["rendite"] = r
    return out


def _object_row(db: Database, group: list[dict[str, Any]], settings: dict[str, Any]) -> dict[str, Any]:
    rep = dict(group[0])
    canonical_id = rep.get("canonical_id") or rep["id"]
    enriched = _enrich(db, rep, settings)
    enriched["canonical_id"] = canonical_id
    enriched["quellen_portale"] = sorted({g["portal"] for g in group})
    enriched["anzahl_inserate"] = len(group)
    enriched["hat_preissenkung"] = _latest_preissenkung(db, [int(g["id"]) for g in group])
    enriched["gespeichert"] = db.query_one(
        "SELECT canonical_id FROM saved_objects WHERE canonical_id=?", (canonical_id,)
    ) is not None
    return enriched


@asynccontextmanager
async def lifespan(app: FastAPI):
    db: Database = app.state.db
    task = None
    if WORKERS_ENABLED:
        task = asyncio.create_task(workers.run_scheduler(db, lambda: _settings(db)))
        app.state.scheduler_task = task
    try:
        yield
    finally:
        if task:
            task.cancel()


def create_app(db_path: str | None = None, *, start_workers: bool | None = None) -> FastAPI:
    global WORKERS_ENABLED
    if start_workers is not None:
        WORKERS_ENABLED = start_workers
    db = Database(db_path or DB_PATH)
    app = FastAPI(title="ImmoRadar", version=__version__, lifespan=lifespan)
    app.state.db = db
    app.add_middleware(
        CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
    )

    # Adapter-Health beim Start seeden, damit das Dashboard auch ohne
    # ersten Lauf zeigt, was konfiguriert/fehlt.
    def _seed_health() -> None:
        settings = _settings(db)
        adapters = build_adapters(settings)
        if not settings.get("kleinanzeigen_base_url"):
            db.record_adapter_disabled("kleinanzeigen", "B", "kleinanzeigen_base_url nicht gesetzt")
        db.record_adapter_disabled("url_import", adapters["url_import"].klasse, "aktiv (URL-Import)")
        if not settings.get("aggregator_url"):
            db.record_adapter_disabled("aggregator", "D", "0-€-Betrieb: deaktiviert")

    try:
        _seed_health()
    except Exception as exc:  # noqa: BLE001
        log.debug("Health-Seed übersprungen: %s", exc)

    # ------------------------------------------------------------ Basis
    @app.get("/api/health")
    def health() -> dict[str, Any]:
        n = db.query_one("SELECT COUNT(*) AS n FROM portal_listings WHERE status='active'")
        return {"ok": True, "version": __version__, "aktive_inserate": int(n["n"]) if n else 0,
                "mode": _settings(db).get("mode", "privat")}

    @app.get("/api/stats")
    def stats() -> dict[str, Any]:
        def count(sql: str, params: tuple = ()) -> int:
            row = db.query_one(sql, params)
            return int(row["n"]) if row else 0

        return {
            "inserate_aktiv": count("SELECT COUNT(*) n FROM portal_listings WHERE status='active'"),
            "inserate_gesamt": count("SELECT COUNT(*) n FROM portal_listings"),
            "portale": [r["portal"] for r in db.query(
                "SELECT DISTINCT portal FROM portal_listings ORDER BY portal")],
            "suchagenten": count("SELECT COUNT(*) n FROM search_agents WHERE active=1"),
            "alerts_24h": count(
                "SELECT COUNT(*) n FROM alerts WHERE julianday('now')-julianday(created_at)<=1"),
            "preissenkungen": count(
                "SELECT COUNT(*) n FROM alerts WHERE kind='preissenkung'"),
        }

    @app.get("/api/config")
    def get_config() -> dict[str, Any]:
        settings = _settings(db)
        return {"werte": config_mod.public_view(settings),
                "felder": config_mod.FIELD_META, "gruppen": config_mod.GROUP_ORDER}

    @app.post("/api/config")
    async def post_config(request: Request) -> dict[str, Any]:
        body = await request.json()
        values = body.get("werte") or body
        # Maskierte Geheimnisse ("***") nicht zurückschreiben
        clean = {k: v for k, v in values.items()
                 if not (k in config_mod.SECRET_KEYS and isinstance(v, str)
                         and set(v) <= set("*•·"))}
        changed = config_mod.save(db, clean)
        return {"gespeichert": True, "geaendert": changed,
                "werte": config_mod.public_view(_settings(db))}

    # ------------------------------------------------------------ Objekte
    @app.get("/api/objects")
    def list_objects(q: str = "", plz: str = "", typ: str = "", offer_type: str = "",
                     min_preis: float | None = None, max_preis: float | None = None,
                     min_zimmer: float | None = None, min_rendite: float | None = None,
                     cashflow_pos: int = 0, nur_preissenkung: int = 0,
                     unter_median_pct: float | None = None,
                     sort: str = "neu", limit: int = Query(50, le=200),
                     offset: int = 0) -> dict[str, Any]:
        where = ["status='active'"]
        params: list[Any] = []
        if plz:
            where.append("plz LIKE ?")
            params.append(plz + "%")
        if typ:
            where.append("typ=?")
            params.append(typ)
        if offer_type:
            where.append("offer_type=?")
            params.append(offer_type)
        if min_preis is not None:
            where.append("preis>=?")
            params.append(min_preis)
        if max_preis is not None:
            where.append("preis<=?")
            params.append(max_preis)
        if min_zimmer is not None:
            where.append("zimmer>=?")
            params.append(min_zimmer)
        if q:
            where.append("(titel LIKE ? OR ort LIKE ? OR strasse LIKE ?)")
            params.extend([f"%{q}%"] * 3)
        rows = db.query(
            f"SELECT * FROM portal_listings WHERE {' AND '.join(where)} ORDER BY first_seen DESC LIMIT 4000",
            tuple(params),
        )
        groups: dict[int, list[dict[str, Any]]] = {}
        for r in rows:
            groups.setdefault(int(r.get("canonical_id") or r["id"]), []).append(r)
        settings = _settings(db)
        objects = [_object_row(db, g, settings) for g in groups.values()]
        if nur_preissenkung:
            objects = [o for o in objects if o["hat_preissenkung"]]
        if min_rendite is not None:
            objects = [o for o in objects if o.get("rendite")
                       and o["rendite"]["brutto_rendite_pct"] >= min_rendite]
        if cashflow_pos:
            objects = [o for o in objects if o.get("rendite")
                       and o["rendite"]["cashflow_monat_eur"] > 0]
        if unter_median_pct is not None:
            objects = [o for o in objects if o.get("bewertung", {}).get("pct_unter_median") is not None
                       and o["bewertung"]["pct_unter_median"] >= unter_median_pct]
        if sort == "preis_auf":
            objects.sort(key=lambda o: o.get("preis") or 1e18)
        elif sort == "rendite":
            objects.sort(key=lambda o: -((o.get("rendite") or {}).get("brutto_rendite_pct") or -1))
        elif sort == "cashflow":
            objects.sort(key=lambda o: -((o.get("rendite") or {}).get("cashflow_monat_eur") or -1e18))
        total = len(objects)
        return {"objekte": objects[offset:offset + limit], "gesamt": total,
                "limit": limit, "offset": offset}

    @app.get("/api/objects/{canonical_id}")
    def object_detail(canonical_id: int) -> dict[str, Any]:
        group = db.query(
            "SELECT * FROM portal_listings WHERE canonical_id=? ORDER BY id", (canonical_id,)
        )
        if not group:
            raise HTTPException(404, "Objekt nicht gefunden")
        settings = _settings(db)
        obj = _object_row(db, group, settings)
        ids = [int(g["id"]) for g in group]
        marks = ",".join("?" for _ in ids)
        obj["snapshots"] = db.query(
            f"SELECT ts, preis, status, listing_id FROM snapshots WHERE listing_id IN ({marks}) ORDER BY ts",  # noqa: S608
            tuple(ids),
        )
        obj["inserate"] = group
        rep = group[0]
        vergleich: list[dict[str, Any]] = []
        if rep.get("plz"):
            kandidaten = db.query(
                """SELECT * FROM portal_listings WHERE status='active' AND plz LIKE ?
                     AND typ=? AND id NOT IN (%s)
                     AND wohnflaeche_m2 BETWEEN ? AND ?
                     AND preis IS NOT NULL ORDER BY ABS(preis-?) LIMIT 8"""
                % marks,
                tuple([str(rep["plz"])[:3] + "%", rep.get("typ"),
                       (rep.get("wohnflaeche_m2") or 0) * 0.8,
                       (rep.get("wohnflaeche_m2") or 1e9) * 1.25,
                       rep.get("preis") or 0] + ids),
            )
            vergleich = [_enrich(db, k, settings) for k in kandidaten]
        obj["vergleich"] = vergleich
        obj["vermarktung_tage"] = None
        try:
            from datetime import datetime

            first = datetime.fromisoformat(str(rep["first_seen"]).replace("Z", "+00:00"))
            last = datetime.fromisoformat(str(rep["last_seen"]).replace("Z", "+00:00"))
            obj["vermarktung_tage"] = max(0, (last - first).days)
        except Exception:  # noqa: BLE001
            pass
        return obj

    @app.post("/api/rendite/preview")
    async def rendite_preview(request: Request) -> dict[str, Any]:
        body = await request.json()
        settings = dict(_settings(db))
        for key in ("zins_pct", "tilgung_pct", "kreditanteil_pct", "leerstand_pct",
                    "instandhaltung_eur_m2_jahr", "verwaltung_eur_monat_je_objekt"):
            if body.get(key) is not None:
                settings[key] = body[key]
        listing = {
            "preis": body.get("kaufpreis") or body.get("preis") or 0,
            "wohnflaeche_m2": body.get("wohnflaeche_m2"),
            "kaltmiete_monat": body.get("kaltmiete_monat"),
        }
        result = rendite.compute(
            listing, settings,
            kaltmiete_monat=body.get("kaltmiete_monat"),
            bundesland=body.get("bundesland"),
            makler_pct=float(body.get("makler_pct") or 0),
        )
        if result is None:
            raise HTTPException(422, "Kaufpreis und Kaltmiete werden benötigt.")
        return result

    # ------------------------------------------------------------ Import
    @app.post("/api/import")
    async def import_url(request: Request) -> dict[str, Any]:
        body = await request.json()
        url = str(body.get("url") or "").strip()
        if not url.startswith("http"):
            raise HTTPException(422, "URL muss mit http(s) beginnen.")
        settings = _settings(db)
        adapter = build_adapters(settings)["url_import"]
        if not workers.allowed_in_mode(adapter, settings.get("mode")):
            raise HTTPException(403, "Im Öffentlich-Modus sind URL-Importe deaktiviert.")
        try:
            row = adapter.fetch_object(url)
        except BlockedError as exc:
            db.record_adapter_error(exc.portal, adapter.klasse, exc.status_code, str(exc))
            raise HTTPException(409, {
                "blocked": True, "status": exc.status_code, "portal": exc.portal,
                "hinweis": str(exc),
            }) from exc
        except TransportError as exc:
            db.record_adapter_error(exc.portal, adapter.klasse, None, str(exc))
            raise HTTPException(502, str(exc)) from exc
        res = ingest_listing(db, row)
        db.record_adapter_ok(row["portal"], adapter.klasse, seen=1)
        listing = db.query_one("SELECT * FROM portal_listings WHERE id=?", (res["listing_id"],))
        workers.check_agents(db, settings)
        return {"listing_id": res["listing_id"], "ist_neu": res["ist_neu"],
                "canonical_id": listing.get("canonical_id") if listing else res["listing_id"],
                "events": res["events"]}

    @app.post("/api/objects/manual")
    async def create_manual(request: Request) -> dict[str, Any]:
        body = await request.json()
        body.setdefault("portal", "manuell")
        if not body.get("portal_objekt_id"):
            body["portal_objekt_id"] = f"manuell-{now_iso()}"
        row = clean_listing(body, portal="manuell")
        res = ingest_listing(db, row)
        listing = db.query_one("SELECT * FROM portal_listings WHERE id=?", (res["listing_id"],))
        workers.check_agents(db, _settings(db))
        return {"listing_id": res["listing_id"], "ist_neu": res["ist_neu"],
                "canonical_id": listing.get("canonical_id") if listing else res["listing_id"]}

    # ------------------------------------------------------------ Agenten
    @app.get("/api/agents")
    def list_agents() -> list[dict[str, Any]]:
        out = db.query("SELECT * FROM search_agents ORDER BY created_at DESC")
        for a in out:
            try:
                a["filter"] = json.loads(a.pop("filter_json") or "{}")
            except json.JSONDecodeError:
                a["filter"] = {}
        return out

    @app.post("/api/agents")
    async def create_agent(request: Request) -> dict[str, Any]:
        body = await request.json()
        name = str(body.get("name") or "Suchauftrag").strip()[:120]
        filt = body.get("filter") or {}
        agent_id = db.execute(
            "INSERT INTO search_agents(name, filter_json, active, created_at) VALUES(?,?,1,?)",
            (name, json.dumps(filt, ensure_ascii=False), now_iso()),
        )
        # Bestehende Inserate einmalig gegenchecken, damit der Agent
        # nicht erst beim nächsten Poll "Neues" meldet, was schon da ist –
        # es sei denn, der Nutzer wünscht die Sofort-Prüfung explizit.
        if body.get("sofort_pruefen"):
            workers.check_agents(db, _settings(db))
        return {"id": agent_id, "name": name}

    @app.delete("/api/agents/{agent_id}")
    def delete_agent(agent_id: int) -> dict[str, Any]:
        db.execute("DELETE FROM agent_seen WHERE agent_id=?", (agent_id,))
        db.execute("DELETE FROM search_agents WHERE id=?", (agent_id,))
        return {"geloescht": True}

    @app.post("/api/agents/{agent_id}/toggle")
    def toggle_agent(agent_id: int) -> dict[str, Any]:
        row = db.query_one("SELECT active FROM search_agents WHERE id=?", (agent_id,))
        if not row:
            raise HTTPException(404, "Suchagent nicht gefunden")
        db.execute("UPDATE search_agents SET active=? WHERE id=?",
                   (0 if row["active"] else 1, agent_id))
        return {"aktiv": not bool(row["active"])}

    @app.post("/api/agents/{agent_id}/check")
    def check_agent_now(agent_id: int) -> dict[str, Any]:
        row = db.query_one("SELECT * FROM search_agents WHERE id=?", (agent_id,))
        if not row:
            raise HTTPException(404, "Suchagent nicht gefunden")
        # Nur diesen Agenten prüfen: über check_agents laufen alle, danach
        # ist der Zustand konsistent (Seen-Tabelle verhindert Doppelalarme).
        return workers.check_agents(db, _settings(db))

    @app.get("/api/alerts")
    def list_alerts(limit: int = Query(100, le=500)) -> list[dict[str, Any]]:
        rows = db.query(
            """SELECT a.*, l.titel, l.ort, l.plz, l.preis, l.portal, l.canonical_id
                 FROM alerts a LEFT JOIN portal_listings l ON l.id=a.listing_id
                ORDER BY a.created_at DESC LIMIT ?""",
            (limit,),
        )
        return rows

    # ------------------------------------------------------------ Adapter/Poll
    @app.get("/api/adapters")
    def list_adapters() -> list[dict[str, Any]]:
        return db.query("SELECT * FROM adapter_health ORDER BY portal")

    @app.post("/api/poll/kleinanzeigen")
    async def poll_ka(request: Request) -> dict[str, Any]:
        body = await request.json() if (await request.body()) else {}
        query = body.get("query") if isinstance(body, dict) else {}
        try:
            return workers.poll_kleinanzeigen(db, _settings(db), query or {})
        except BlockedError as exc:
            raise HTTPException(429 if exc.status_code == 429 else 502,
                                f"{exc.portal}: HTTP {exc.status_code} – siehe Adapter-Health") from exc
        except TransportError as exc:
            raise HTTPException(502, str(exc)) from exc

    @app.post("/api/poll/imports")
    def poll_imports_now() -> dict[str, Any]:
        return workers.poll_imports(db, _settings(db))

    @app.post("/api/poll/openimmo")
    async def poll_openimmo(request: Request) -> dict[str, Any]:
        body = await request.json()
        quelle = str(body.get("quelle") or body.get("feed_url") or "").strip()
        if not quelle:
            raise HTTPException(422, "quelle (Dateipfad oder URL) fehlt.")
        try:
            return workers.poll_openimmo_feed(db, _settings(db), quelle)
        except TransportError as exc:
            raise HTTPException(502, str(exc)) from exc

    # ------------------------------------------------------------ Dedup
    @app.get("/api/dedup/pruefen")
    def dedup_queue() -> list[dict[str, Any]]:
        return db.query(
            "SELECT * FROM portal_listings WHERE dedup_status='pruefen' ORDER BY first_seen DESC LIMIT 200"
        )

    @app.post("/api/dedup/merge")
    async def dedup_merge(request: Request) -> dict[str, Any]:
        body = await request.json()
        listing_id = int(body.get("listing_id") or 0)
        in_id = int(body.get("in_id") or 0)
        ziel = db.query_one("SELECT canonical_id FROM portal_listings WHERE id=?", (in_id,))
        if not ziel:
            raise HTTPException(404, "Ziel-Inserat nicht gefunden")
        db.execute(
            "UPDATE portal_listings SET canonical_id=?, dedup_status='manuell' WHERE id=?",
            (ziel["canonical_id"] or in_id, listing_id),
        )
        return {"ok": True}

    @app.post("/api/dedup/split")
    async def dedup_split(request: Request) -> dict[str, Any]:
        body = await request.json()
        listing_id = int(body.get("listing_id") or 0)
        db.execute(
            "UPDATE portal_listings SET canonical_id=id, dedup_status='eigen' WHERE id=?",
            (listing_id,),
        )
        return {"ok": True}

    # ------------------------------------------------------------ Merkliste
    @app.get("/api/saved")
    def list_saved() -> list[dict[str, Any]]:
        rows = db.query(
            """SELECT s.canonical_id, s.note, s.created_at FROM saved_objects s
                ORDER BY s.created_at DESC"""
        )
        return rows

    @app.post("/api/saved")
    async def save_object(request: Request) -> dict[str, Any]:
        body = await request.json()
        canonical_id = int(body.get("canonical_id") or 0)
        db.execute(
            "INSERT OR REPLACE INTO saved_objects(canonical_id, note, created_at) VALUES(?,?,?)",
            (canonical_id, str(body.get("note") or ""), now_iso()),
        )
        return {"ok": True}

    @app.delete("/api/saved/{canonical_id}")
    def unsave_object(canonical_id: int) -> dict[str, Any]:
        db.execute("DELETE FROM saved_objects WHERE canonical_id=?", (canonical_id,))
        return {"ok": True}

    # ------------------------------------------------------------ Frontend
    if WEB_DIST.is_dir():
        assets = WEB_DIST / "assets"
        if assets.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path.startswith("api/"):
                raise HTTPException(404, "Unbekannte API-Route")
            index = WEB_DIST / "index.html"
            if index.is_file():
                return FileResponse(str(index))
            raise HTTPException(404, "Frontend nicht gebaut (web/dist fehlt)")

    return app


def main() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    uvicorn.run(create_app(), host=HOST, port=PORT)


if __name__ == "__main__":
    main()
