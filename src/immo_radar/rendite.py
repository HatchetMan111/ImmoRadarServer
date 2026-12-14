"""Rendite-/Cashflow-Rechner (eigen, ohne externe Lizenzdaten).

Transparent: alle Annahmen sind Parameter mit Defaults aus den Settings.
Kaufnebenkosten: Grunderwerbsteuer je Bundesland + Notar/Grundbuch ~1,5 %
+ Makler, falls im Inserat angegeben (sonst 0 – ehrlicher als eine Annahme).
"""

from __future__ import annotations

from typing import Any

# Grunderwerbsteuersätze 2026 (je Land, Prozent).
GRUNDERWERB_PCT: dict[str, float] = {
    "Baden-Württemberg": 5.0, "Bayern": 3.5, "Berlin": 6.0,
    "Brandenburg": 6.5, "Bremen": 5.0, "Hamburg": 4.5, "Hessen": 6.0,
    "Mecklenburg-Vorpommern": 6.0, "Niedersachsen": 5.0,
    "Nordrhein-Westfalen": 6.5, "Rheinland-Pfalz": 5.0, "Saarland": 6.5,
    "Sachsen": 3.5, "Sachsen-Anhalt": 5.0, "Schleswig-Holstein": 6.5,
    "Thüringen": 5.0,
}


def nebenkosten(preis: float, bundesland: str,
                makler_pct: float = 0.0, notar_pct: float = 1.5) -> dict[str, float]:
    steuer = GRUNDERWERB_PCT.get(bundesland, 5.0)
    return {
        "grunderwerbsteuer_pct": steuer,
        "grunderwerbsteuer_eur": round(preis * steuer / 100, 2),
        "notar_eur": round(preis * notar_pct / 100, 2),
        "makler_eur": round(preis * makler_pct / 100, 2),
        "gesamt_eur": round(
            preis * steuer / 100 + preis * notar_pct / 100 + preis * makler_pct / 100, 2
        ),
    }


def compute(listing: dict[str, Any], settings: dict[str, Any],
            kaltmiete_monat: float | None = None,
            bundesland: str | None = None,
            makler_pct: float = 0.0) -> dict[str, Any] | None:
    """Rendite-Kennzahlen für ein Inserat. None, wenn Preis/Miete fehlen.

    Rückgabe enthält `miete_geschaetzt`, wenn keine Miete im Inserat stand
    und der übergebene Wert eine Schätzung aus bewertung.py ist (der Aufrufer
    setzt das Flag im dict, damit die UI es ehrlich kennzeichnen kann).
    """
    preis = listing.get("preis")
    if not preis or float(preis) <= 0:
        return None
    preis = float(preis)
    miete = kaltmiete_monat
    miete_aus_inserat = listing.get("kaltmiete_monat")
    if miete is None and miete_aus_inserat:
        miete = float(miete_aus_inserat)
    if not miete or float(miete) <= 0:
        return None
    miete = float(miete)

    land = bundesland or settings.get("default_bundesland") or "Baden-Württemberg"
    nk = nebenkosten(preis, land, makler_pct=makler_pct)
    gesamtinvest = preis + nk["gesamt_eur"]

    jahresmiete = miete * 12
    leerstand = jahresmiete * float(settings.get("leerstand_pct", 2.0)) / 100
    flaeche = float(listing.get("wohnflaeche_m2") or 0)
    instand = flaeche * float(settings.get("instandhaltung_eur_m2_jahr", 8.0))
    verwaltung = float(settings.get("verwaltung_eur_monat_je_objekt", 25.0)) * 12
    kosten_jahr = leerstand + instand + verwaltung

    brutto_rendite = jahresmiete / gesamtinvest * 100 if gesamtinvest else 0.0
    netto_jahr = jahresmiete - kosten_jahr

    kreditanteil = float(settings.get("kreditanteil_pct", 0))
    kredit = gesamtinvest * kreditanteil / 100
    ek = gesamtinvest - kredit
    zins_pct = float(settings.get("zins_pct", 3.5))
    tilgung_pct = float(settings.get("tilgung_pct", 2.0))
    zins_jahr = kredit * zins_pct / 100
    tilgung_jahr = kredit * tilgung_pct / 100
    cashflow_jahr = netto_jahr - zins_jahr - tilgung_jahr
    ek_rendite = ((cashflow_jahr + tilgung_jahr) / ek * 100) if ek > 0 else None

    return {
        "kaufpreis_eur": round(preis, 2),
        "nebenkosten": nk,
        "gesamtinvest_eur": round(gesamtinvest, 2),
        "kaltmiete_monat_eur": round(miete, 2),
        "miete_aus_inserat": bool(miete_aus_inserat),
        "jahreskaltmiete_eur": round(jahresmiete, 2),
        "kosten_jahr_eur": round(kosten_jahr, 2),
        "kosten_details": {
            "leerstand_eur": round(leerstand, 2),
            "instandhaltung_eur": round(instand, 2),
            "verwaltung_eur": round(verwaltung, 2),
        },
        "brutto_rendite_pct": round(brutto_rendite, 2),
        "netto_rendite_pct": round(netto_jahr / gesamtinvest * 100, 2) if gesamtinvest else None,
        "cashflow_monat_eur": round(cashflow_jahr / 12, 2),
        "cashflow_jahr_eur": round(cashflow_jahr, 2),
        "eigenkapital_eur": round(ek, 2),
        "kredit_eur": round(kredit, 2),
        "eigenkapital_rendite_pct": round(ek_rendite, 2) if ek_rendite is not None else None,
        "Bundesland": land,
    }
