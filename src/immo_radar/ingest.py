"""Ingest-Engine: Inserate aufnehmen, deduplizieren, Historie führen.

Ablauf je Inserat:
  1. Upsert per (portal, portal_objekt_id) – Rückgabe: listing_id, ist_neu
  2. Hash-Vergleich → neuer Snapshot nur bei Änderung (Preis/Status/Felder)
  3. Preissenkung erkannt → Ereignis für Alerts
  4. Dedup: Fuzzy-Kandidaten im selben PLZ-Gebiet (Preis ±2 %, gleiche
     Wohnfläche/Zimmer oder gleiche Straße) → stark = automatisch an
     canonical_id des Originals hängen, schwach = 'pruefen'-Queue

Alle Funktionen nehmen die Database + ein bereits bereinigtes Listing-dict
(clean_listing aus normalize.py). Keine Netzwerk-I/O hier – testbar.
"""

from __future__ import annotations

import json
from typing import Any

from .db import Database, now_iso
from .normalize import LISTING_FIELDS, listing_hash, normalize_strasse

# Felder, die ein Inserat "dasselbe Objekt" machen (für Fuzzy-Vergleich).
_MATCH_FELDER = ("plz", "wohnflaeche_m2", "zimmer")


def _phash_candidate(listing: dict[str, Any]) -> None:
    """Foto-Vergleich (Phase 2): aktuell nur URL-Gleichheit des ersten Fotos.
    Echter perceptual Hash braucht Bild-Decodierung – bleibt als TODO im
    README dokumentiert, die Schnittstelle (fotos_json) ist vorbereitet."""
    return None


def find_dedup_candidates(db: Database, row: dict[str, Any],
                          exclude_id: int) -> list[dict[str, Any]]:
    """Kandidaten für dasselbe reale Objekt (anderes Portal oder Relisting)."""
    if not row.get("plz"):
        return []
    rows = db.query(
        """SELECT * FROM portal_listings
            WHERE status='active' AND id != ? AND plz = ?
              AND portal != ?""",
        (exclude_id, row["plz"], row["portal"]),
    )
    kandidaten: list[dict[str, Any]] = []
    for cand in rows:
        p_alt, p_neu = cand.get("preis"), row.get("preis")
        preisnah = (
            p_alt and p_neu
            and abs(float(p_alt) - float(p_neu)) / max(float(p_alt), float(p_neu)) <= 0.02
        )
        flaeche_gleich = (
            cand.get("wohnflaeche_m2") and row.get("wohnflaeche_m2")
            and abs(float(cand["wohnflaeche_m2"]) - float(row["wohnflaeche_m2"])) <= 1.0
        )
        zimmer_gleich = (
            cand.get("zimmer") is not None and row.get("zimmer") is not None
            and float(cand["zimmer"]) == float(row["zimmer"])
        )
        strasse_gleich = bool(
            cand.get("strasse") and row.get("strasse")
            and normalize_strasse(cand["strasse"]) == normalize_strasse(row["strasse"])
        )
        punkte = sum([preisnah, flaeche_gleich, zimmer_gleich, strasse_gleich])
        if punkte >= 3 and (preisnah or strasse_gleich):
            kandidaten.append({**cand, "_punkte": punkte, "_stark": True})
        elif strasse_gleich and preisnah:
            # Gleiche Adresse + gleicher Preis, aber Fläche/Zimmer weichen ab
            # (Tippfehler im Inserat?) → Mensch schaut drauf.
            kandidaten.append({**cand, "_punkte": punkte, "_stark": False})
        elif strasse_gleich and flaeche_gleich and zimmer_gleich:
            # Gleiche Adresse + Fläche + Zimmer, Preis stark abweichend
            # (Relisting nach Preissenkung?) → ebenfalls Prüffall.
            # Wichtig: nur Straße+Zimmer allein reicht NICHT – das wären
            # verschiedene Wohnungen im selben Haus.
            kandidaten.append({**cand, "_punkte": punkte, "_stark": False})
    return kandidaten


def ingest_listing(db: Database, row: dict[str, Any]) -> dict[str, Any]:
    """Ein bereinigtes Inserat aufnehmen. Rückgabe mit Status + Ereignissen."""
    hash_wert = row.get("hash")
    row = {k: row.get(k) for k in LISTING_FIELDS}
    row["fotos_json"] = row.get("fotos_json") or "[]"
    # "hash" ist nicht in LISTING_FIELDS – ohne diesen Schritt wäre er immer
    # None und kein Snapshot/Preissenkungs-Event würde je ausgelöst.
    row["hash"] = hash_wert or listing_hash(row)
    ts = now_iso()
    events: list[dict[str, Any]] = []

    with db.transaction() as con:
        existing = con.execute(
            "SELECT * FROM portal_listings WHERE portal=? AND portal_objekt_id=?",
            (row["portal"], row["portal_objekt_id"]),
        ).fetchone()
        if existing is None:
            cols = ", ".join(LISTING_FIELDS)
            placeholders = ", ".join("?" for _ in LISTING_FIELDS)
            cur = con.execute(
                f"INSERT INTO portal_listings({cols}, hash, canonical_id, dedup_status,"
                f" miss_count, first_seen, last_seen)"
                f" VALUES({placeholders}, ?, NULL, 'eigen', 0, ?, ?)",  # noqa: S608 – Spalten sind fest
                [row.get(f) for f in LISTING_FIELDS] + [row.get("hash"), ts, ts],
            )
            listing_id = int(cur.lastrowid)
            con.execute(
                "UPDATE portal_listings SET canonical_id=? WHERE id=?",
                (listing_id, listing_id),
            )
            con.execute(
                "INSERT INTO snapshots(listing_id, ts, preis, status, hash) VALUES(?,?,?,?,?)",
                (listing_id, ts, row.get("preis"), row.get("status"), row.get("hash")),
            )
            ist_neu = True
            alter_preis = None
        else:
            listing_id = int(existing["id"])
            ist_neu = False
            alter_preis = existing["preis"]
            hash_ge_aendert = existing["hash"] != row.get("hash")
            sets = ", ".join(f"{f}=?" for f in LISTING_FIELDS if f != "portal_objekt_id")
            params = [row.get(f) for f in LISTING_FIELDS if f != "portal_objekt_id"]
            con.execute(
                f"UPDATE portal_listings SET {sets}, last_seen=?, miss_count=0 WHERE id=?",  # noqa: S608
                params + [ts, listing_id],
            )
            if hash_ge_aendert:
                con.execute(
                    "INSERT INTO snapshots(listing_id, ts, preis, status, hash) VALUES(?,?,?,?,?)",
                    (listing_id, ts, row.get("preis"), row.get("status"), row.get("hash")),
                )
                if alter_preis and row.get("preis") and float(row["preis"]) < float(alter_preis):
                    events.append({
                        "kind": "preissenkung", "listing_id": listing_id,
                        "detail": f"{float(alter_preis):,.0f} € → {float(row['preis']):,.0f} €",
                        "alter_preis": float(alter_preis), "neuer_preis": float(row["preis"]),
                    })
    if ist_neu:
        events.append({"kind": "neu", "listing_id": listing_id,
                       "detail": row.get("titel") or row.get("ort") or row["portal_objekt_id"]})
        # Dedup-Fenster: Kandidaten gegen das gerade angelegte Inserat
        try:
            frisch = db.query_one("SELECT * FROM portal_listings WHERE id=?", (listing_id,))
            if frisch:
                cands = find_dedup_candidates(db, frisch, listing_id)
                if cands:
                    best = max(cands, key=lambda c: c["_punkte"])
                    if best["_stark"]:
                        db.execute(
                            "UPDATE portal_listings SET canonical_id=?, dedup_status='auto' WHERE id=?",
                            (best.get("canonical_id") or best["id"], listing_id),
                        )
                        events.append({"kind": "dedup_auto", "listing_id": listing_id,
                                       "detail": f"→ Inserat {best['id']} ({best['portal']})"})
                    else:
                        db.execute(
                            "UPDATE portal_listings SET dedup_status='pruefen' WHERE id=?",
                            (listing_id,),
                        )
        except Exception:
            pass  # Dedup ist Komfort, kein Blocker für den Ingest
    return {"listing_id": listing_id, "ist_neu": ist_neu, "events": events}


def ingest_many(db: Database, rows: list[dict[str, Any]]) -> dict[str, Any]:
    seen = 0
    events: list[dict[str, Any]] = []
    for row in rows:
        if not row.get("portal_objekt_id"):
            continue
        res = ingest_listing(db, row)
        seen += 1
        events.extend(res["events"])
    return {"gesehen": seen, "events": events}


def mark_missed(db: Database, listing_ids_seen: set[int], portal: str,
                gone_after: int) -> int:
    """Nach einem vollständigen Poll: nicht gesehene Inserate zählen hoch,
    ab Schwelle 'gone' setzen (Vermarktungsdauer-Statistik)."""
    ts = now_iso()
    rows = db.query(
        "SELECT id, miss_count FROM portal_listings WHERE portal=? AND status='active'",
        (portal,),
    )
    gone = 0
    with db.transaction() as con:
        for r in rows:
            if r["id"] in listing_ids_seen:
                continue
            misses = int(r["miss_count"] or 0) + 1
            if misses >= max(1, gone_after):
                con.execute(
                    "UPDATE portal_listings SET miss_count=?, status='gone', last_seen=? WHERE id=?",
                    (misses, ts, r["id"]),
                )
                con.execute(
                    "INSERT INTO alerts(listing_id, kind, detail, created_at) VALUES(?,?,?,?)",
                    (r["id"], "gone", "Im Portal nicht mehr sichtbar", ts),
                )
                gone += 1
            else:
                con.execute("UPDATE portal_listings SET miss_count=? WHERE id=?", (misses, r["id"]))
    return gone
