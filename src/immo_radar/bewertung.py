"""Markt-Ersatz für externe Bewertungs-Lizenzdaten: Median-€/m² aus dem eigenen Archiv.

Rollierend (90 Tage), je PLZ-5 → PLZ-3 → PLZ-2 mit Fallback-Kette und
Mindest-Sample. Unterhalb der Schwelle lieber „zu dünne Daten“ sagen als
eine falsche Genauigkeit vorzutäuschen (bewusste Abweichung zu
kommerziellen Bewertungsdiensten, im README dokumentiert: Das ist ein
Angebots-Median, kein Verkehrswert).
"""

from __future__ import annotations

import statistics
from typing import Any

MIN_SAMPLE = 20
FENSTER_TAGE = 90


def _median_query(db, *, plz_prefix: str, typ: str | None,
                  offer_type: str) -> tuple[float | None, int]:
    rows = db.query(
        """SELECT preis / wohnflaeche_m2 AS qm_preis
             FROM portal_listings
             WHERE status='active' AND offer_type=?
               AND preis IS NOT NULL AND preis > 0
               AND wohnflaeche_m2 IS NOT NULL AND wohnflaeche_m2 >= 20
               AND plz LIKE ?
               AND (? IS NULL OR typ=?)
               AND julianday('now') - julianday(first_seen) <= ?""",
        (offer_type, plz_prefix + "%", typ, typ, FENSTER_TAGE),
    )
    werte = sorted(float(r["qm_preis"]) for r in rows if r["qm_preis"])
    if not werte:
        return None, 0
    return round(statistics.median(werte), 2), len(werte)


def median_eur_m2(db, plz: str | None, typ: str | None = None,
                  offer_type: str = "kauf") -> dict[str, Any]:
    """Median mit Fallback PLZ5 → PLZ3 → PLZ2. Confidence ehrlich mitliefern."""
    if not plz:
        return {"median_eur_m2": None, "n": 0, "stufe": None,
                "hinweis": "Keine PLZ am Objekt."}
    plz = str(plz)
    for stufe, prefix in (("PLZ 5", plz), ("PLZ 3", plz[:3]), ("PLZ 2", plz[:2])):
        median, n = _median_query(db, plz_prefix=prefix, typ=typ,
                                  offer_type=offer_type)
        if median is not None and n >= MIN_SAMPLE:
            return {"median_eur_m2": median, "n": n, "stufe": stufe,
                    "hinweis": None}
        if median is not None:
            # zu dünn auf dieser Stufe → weiter fallen, aber Ergebnis merken
            fallback = {"median_eur_m2": median, "n": n, "stufe": stufe,
                        "hinweis": "Dünne Datenbasis – Wert nur als Tendenz."}
            continue
        fallback = None
    return fallback or {"median_eur_m2": None, "n": 0, "stufe": None,
                        "hinweis": "Noch zu wenige Vergleichsobjekte im Archiv."}


def bewerte_listing(db, listing: dict[str, Any]) -> dict[str, Any]:
    """Median + Abweichung für ein Kauf-Inserat (None-sicher)."""
    preis = listing.get("preis")
    flaeche = listing.get("wohnflaeche_m2")
    res = median_eur_m2(db, listing.get("plz"), listing.get("typ"), "kauf")
    res["eigen_eur_m2"] = (
        round(float(preis) / float(flaeche), 2)
        if preis and flaeche else None
    )
    res["pct_unter_median"] = None
    if res["median_eur_m2"] and res["eigen_eur_m2"]:
        res["pct_unter_median"] = round(
            (1 - res["eigen_eur_m2"] / res["median_eur_m2"]) * 100, 1
        )
    # Miet-Schätzung für Rendite-Rechnung (nur wenn Inserat keine Miete hat)
    miete_res = median_eur_m2(db, listing.get("plz"), listing.get("typ"), "miete")
    res["miet_median_eur_m2"] = miete_res["median_eur_m2"]
    res["kaltmiete_geschaetzt_monat"] = (
        round(miete_res["median_eur_m2"] * float(flaeche), 2)
        if miete_res["median_eur_m2"] and flaeche else None
    )
    if miete_res["median_eur_m2"] is None:
        res["kaltmiete_geschaetzt_monat"] = None
    return res
