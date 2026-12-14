"""Poller-Worker: Import-Polling, Kleinanzeigen-Delta, Agenten-Abgleich.

Muster wie Netzwerk-Scanner: ein asyncio-Lifespan-Task, der in einer
Schleife fällige Jobs per asyncio.to_thread ausführt. Die eigentlichen
Job-Funktionen sind synchron und direkt testbar; der Scheduler ist nur
die Uhr drumherum.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from . import bewertung, config as config_mod, rendite
from .adapters.base import BlockedError, TransportError, allowed_in_mode, build_adapters
from .db import Database, now_iso
from .ingest import ingest_listing, ingest_many, mark_missed
from .notify import format_event, notify

log = logging.getLogger("immo_radar.workers")


# --------------------------------------------------------------- Agenten
def matches_filter(listing: dict[str, Any], filt: dict[str, Any],
                   db: Database, settings: dict[str, Any],
                   rent_cache: dict | None = None) -> bool:
    """Prüft ein Inserat gegen die Filter eines Suchagenten (JSON)."""
    if filt.get("offer_type") and listing.get("offer_type") != filt["offer_type"]:
        return False
    if filt.get("typ") and filt["typ"] != "alle" and listing.get("typ") != filt["typ"]:
        return False
    if filt.get("plz") and str(listing.get("plz") or "") != str(filt["plz"]):
        prefix = str(filt["plz"])
        if not str(listing.get("plz") or "").startswith(prefix):
            return False
    if filt.get("ort"):
        hay = f"{listing.get('ort') or ''} {listing.get('titel') or ''}".lower()
        if str(filt["ort"]).lower() not in hay:
            return False
    if filt.get("q"):
        hay = f"{listing.get('titel') or ''} {listing.get('beschreibung') or ''} {listing.get('ort') or ''}".lower()
        if str(filt["q"]).lower() not in hay:
            return False
    preis = listing.get("preis")
    if filt.get("min_preis") and (preis is None or float(preis) < float(filt["min_preis"])):
        return False
    if filt.get("max_preis") and (preis is None or float(preis) > float(filt["max_preis"])):
        return False
    if filt.get("min_zimmer") and (listing.get("zimmer") is None
                                    or float(listing["zimmer"]) < float(filt["min_zimmer"])):
        return False
    if filt.get("min_wohnflaeche") and (listing.get("wohnflaeche_m2") is None
                                        or float(listing["wohnflaeche_m2"]) < float(filt["min_wohnflaeche"])):
        return False
    if filt.get("min_rendite_pct") or filt.get("cashflow_pos"):
        rent = listing.get("kaltmiete_monat")
        if not rent and rent_cache is not None:
            key = (listing.get("plz"), listing.get("typ"))
            if key not in rent_cache:
                rent_cache[key] = bewertung.median_eur_m2(
                    db, listing.get("plz"), listing.get("typ"), "miete"
                )["median_eur_m2"]
            med = rent_cache[key]
            if med and listing.get("wohnflaeche_m2"):
                rent = med * float(listing["wohnflaeche_m2"])
        r = rendite.compute(listing, settings, kaltmiete_monat=rent) if rent else None
        if r is None:
            return False
        if filt.get("min_rendite_pct") and r["brutto_rendite_pct"] < float(filt["min_rendite_pct"]):
            return False
        if filt.get("cashflow_pos") and r["cashflow_monat_eur"] <= 0:
            return False
    if filt.get("max_pct_unter_median") is not None:
        b = bewertung.bewerte_listing(db, listing)
        if b["pct_unter_median"] is None or b["pct_unter_median"] < float(filt["max_pct_unter_median"]):
            return False
    return True


def check_agents(db: Database, settings: dict[str, Any]) -> dict[str, Any]:
    """Aktive Agenten gegen noch nicht gemeldete Inserate abgleichen."""
    agents = db.query("SELECT * FROM search_agents WHERE active=1")
    gemeldet = 0
    rent_cache: dict = {}
    for agent in agents:
        try:
            filt = json.loads(agent["filter_json"] or "{}")
        except json.JSONDecodeError:
            filt = {}
        seen_rows = db.query("SELECT listing_id FROM agent_seen WHERE agent_id=?", (agent["id"],))
        seen_ids = {int(r["listing_id"]) for r in seen_rows}
        rows = db.query(
            "SELECT * FROM portal_listings WHERE status='active' ORDER BY first_seen DESC LIMIT 2000"
        )
        ts = now_iso()
        for listing in rows:
            if listing["id"] in seen_ids:
                continue
            # gesehen markieren, auch wenn kein Treffer (sonst Endlos-Prüfung)
            db.execute(
                "INSERT OR IGNORE INTO agent_seen(agent_id, listing_id, seen_at) VALUES(?,?,?)",
                (agent["id"], listing["id"], ts),
            )
            if not matches_filter(listing, filt, db, settings, rent_cache):
                continue
            gemeldet += 1
            notify(db, settings, "neu", listing,
                   detail=f"Suchagent {agent['name']}", listing_id=listing["id"],
                   agent_id=agent["id"])
        db.execute("UPDATE search_agents SET last_check=? WHERE id=?", (ts, agent["id"]))
    return {"agenten": len(agents), "gemeldet": gemeldet}


def _notify_preissenkungen(db: Database, settings: dict[str, Any], events: list[dict[str, Any]]) -> int:
    sent = 0
    for ev in events:
        if ev.get("kind") != "preissenkung":
            continue
        listing = db.query_one("SELECT * FROM portal_listings WHERE id=?", (ev["listing_id"],))
        if listing:
            notify(db, settings, "preissenkung", listing, detail=ev.get("detail", ""),
                   listing_id=ev["listing_id"])
            sent += 1
    return sent


# --------------------------------------------------------------- Poll-Jobs
def poll_imports(db: Database, settings: dict[str, Any], adapters: dict | None = None) -> dict[str, Any]:
    """Einzelobjekt-Polling aller URL-Importe (Preisänderungen)."""
    adapters = adapters or build_adapters(settings)
    if not allowed_in_mode(adapters["url_import"], settings.get("mode")):
        return {"importe": 0, "hinweis": "Öffentlich-Modus: URL-Import deaktiviert"}
    rows = db.query(
        "SELECT * FROM portal_listings WHERE portal LIKE '%import' AND status='active' AND url != ''"
    )
    adapter = adapters["url_import"]
    events: list[dict[str, Any]] = []
    fehler: list[str] = []
    seen_ids: set[int] = set()
    for row in rows:
        try:
            fresh = adapter.fetch_object(row["url"])
            res = ingest_listing(db, fresh)
            seen_ids.add(res["listing_id"])
            events.extend(res["events"])
            db.record_adapter_ok(adapter.name if hasattr(adapter, "name") else "url_import",
                                 adapter.klasse, seen=1)
        except BlockedError as exc:
            db.record_adapter_error(exc.portal, adapter.klasse, exc.status_code, str(exc))
            fehler.append(str(exc))
        except TransportError as exc:
            db.record_adapter_error(exc.portal, adapter.klasse, None, str(exc))
            fehler.append(str(exc))
        except Exception as exc:  # noqa: BLE001 – ein Objekt darf den Lauf nicht stoppen
            log.warning("Import-Poll %s fehlgeschlagen: %s", row.get("url"), exc)
    _notify_preissenkungen(db, settings, events)
    return {"importe": len(rows), "events": len(events), "fehler": fehler[:5]}


def poll_kleinanzeigen(db: Database, settings: dict[str, Any], query: dict[str, Any],
                       adapters: dict | None = None, *, notify_senkungen: bool = True) -> dict[str, Any]:
    """Delta-Lauf über die lokale Kleinanzeigen-API (min_publish_date)."""
    adapters = adapters or build_adapters(settings)
    adapter = adapters["kleinanzeigen"]
    if not allowed_in_mode(adapter, settings.get("mode")):
        db.record_adapter_disabled(adapter.name, adapter.klasse,
                                   "Öffentlich-Modus: Scraping deaktiviert")
        return {"gesehen": 0, "hinweis": "Öffentlich-Modus: Adapter deaktiviert"}
    q = dict(query or {})
    if not q.get("min_publish_date"):
        last = db.query_one("SELECT value FROM meta WHERE key='last_ka_poll'")
        if last and last["value"]:
            q["min_publish_date"] = last["value"]
    try:
        rows = adapter.search(q)
    except BlockedError as exc:
        db.record_adapter_error(exc.portal, adapter.klasse, exc.status_code, str(exc))
        raise
    except TransportError as exc:
        db.record_adapter_error(exc.portal, adapter.klasse, None, str(exc))
        raise
    res = ingest_many(db, rows)
    events = res["events"]
    if notify_senkungen:
        _notify_preissenkungen(db, settings, events)
    db.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES('last_ka_poll', ?)",
        (now_iso().replace("+00:00", ""),),
    )
    db.record_adapter_ok(adapter.name, adapter.klasse, seen=res["gesehen"])
    agent_res = check_agents(db, settings)
    return {"gesehen": res["gesehen"], "events": events, **agent_res}


def poll_openimmo_feed(db: Database, settings: dict[str, Any], quelle: str,
                       adapters: dict | None = None) -> dict[str, Any]:
    adapters = adapters or build_adapters(settings)
    adapter = adapters["openimmo_feed"]
    rows = adapter.fetch_feed(quelle)
    res = ingest_many(db, rows)
    _notify_preissenkungen(db, settings, res["events"])
    db.record_adapter_ok(adapter.name, adapter.klasse, seen=res["gesehen"])
    return res


# --------------------------------------------------------------- Scheduler
async def run_scheduler(db: Database,
                        settings_fn: Callable[[], dict[str, Any]],
                        tick_s: float = 30.0) -> None:
    """asyncio-Schleife wie im Netzwerk-Scanner: fällige Jobs per to_thread."""
    last: dict[str, float] = {"import": 0.0, "agent": 0.0, "archiv": 0.0}
    archiv_idx = 0
    log.info("ImmoRadar-Scheduler gestartet (Tick %ss)", tick_s)
    while True:
        try:
            settings = settings_fn()
            if not int(settings.get("paused") or 0):
                now = time.monotonic()
                if now - last["import"] >= float(settings.get("import_poll_min", 15)) * 60:
                    await asyncio.to_thread(poll_imports, db, config_mod.load(db))
                    last["import"] = now
                if now - last["agent"] >= float(settings.get("agent_check_min", 15)) * 60:
                    await asyncio.to_thread(check_agents, db, config_mod.load(db))
                    last["agent"] = now
                if now - last["archiv"] >= float(settings.get("archive_poll_min", 360)) * 60:
                    def _archiv() -> None:
                        nonlocal archiv_idx
                        cfg = config_mod.load(db)
                        try:
                            queries = json.loads(cfg.get("archive_queries_json") or "[]")
                        except json.JSONDecodeError:
                            queries = []
                        if not queries:
                            return
                        q = queries[archiv_idx % len(queries)]
                        archiv_idx += 1
                        try:
                            poll_kleinanzeigen(db, cfg, q or {})
                        except Exception as exc:  # noqa: BLE001
                            log.warning("Archiv-Poll fehlgeschlagen: %s", exc)

                    await asyncio.to_thread(_archiv)
                    last["archiv"] = now
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 – Scheduler darf nie sterben
            log.warning("Scheduler-Fehler: %s", exc)
        await asyncio.sleep(tick_s)
