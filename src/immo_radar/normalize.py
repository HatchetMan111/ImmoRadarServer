"""Normalisierung von Roh-Inseraten aus beliebigen Portalen.

Alle Adapter liefern am Ende ein dict in diesem Schema (fehlende Felder
einfach weglassen/None). Ingest (ingest.py) schreibt daraus DB-Zeilen.
Reine Funktionen, keine I/O – gut testbar mit Fixtures.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any

# Felder, die in portal_listings landen (Reihenfolge wie DB-Spalten).
LISTING_FIELDS = (
    "portal", "portal_objekt_id", "url", "titel", "offer_type", "typ",
    "preis", "plz", "ort", "strasse", "zimmer", "wohnflaeche_m2",
    "grundstueck_m2", "baujahr", "energieklasse", "kaltmiete_monat",
    "beschreibung", "anbieter_typ", "fotos_json", "status",
)


def parse_float_de(raw: Any) -> float | None:
    """'1.234,56' / '89 m²' / 1234.5 → float oder None."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw).replace("\u00a0", " ").strip()
    if not s:
        return None
    # Erstes zahlenähnliches Token (Ziffern mit . , und Leerzeichen als
    # Tausendertrenner) herausziehen, dann Format entscheiden:
    #   Komma vorhanden        → deutsches Format (Punkte = Tausender)
    #   ein Punkt, 3 Nachziffern → Tausendertrenner ("1.234")
    #   ein Punkt, 1–2 Nachziffern → Dezimalpunkt ("2.5" aus XML-APIs)
    #   mehrere Punkte         → Tausendertrenner ("1.234.567")
    m = re.search(r"-?\d[\d.,\s]*\d|-?\d", s)
    if not m:
        return None
    token = m.group(0).strip().replace(" ", "")
    try:
        if "," in token:
            return float(token.replace(".", "").replace(",", "."))
        if token.count(".") >= 2:
            return float(token.replace(".", ""))
        if token.count(".") == 1:
            nachkomma = token.split(".", 1)[1]
            if len(nachkomma) == 3 and len(token) > 4:
                return float(token.replace(".", ""))
            return float(token)
        return float(token)
    except ValueError:
        return None


def parse_preis(raw: Any) -> float | None:
    """Preis parsen; 'VB'/'Verhandelbar'/'123.456 €' → Zahl oder None."""
    if isinstance(raw, dict):
        raw = raw.get("amount") or raw.get("value") or raw.get("price")
    return parse_float_de(raw)


def normalize_text(s: str | None) -> str:
    """Für Vergleiche: klein, ohne Umlaute/Sonderzeichen, ein Leerzeichen."""
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", str(s))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower().replace("ß", "ss")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def normalize_strasse(s: str | None) -> str:
    t = normalize_text(s)
    t = re.sub(r"\b(strasse|str|weg|allee|platz|ring|damm)\b", "str", t)
    return re.sub(r"\s+", " ", t).strip()


def plz5(raw: Any) -> str | None:
    if raw is None:
        return None
    m = re.search(r"\b(\d{5})\b", str(raw))
    return m.group(1) if m else None


# Reihenfolge wichtig: EFH-spezifische Muster vor dem allgemeinen
# "familienhaus" (MFH) – sonst frisst MFH auch das Einfamilienhaus.
_TYP_PATTERNS = (
    ("Grundstueck", r"grundst(ü|ue)ck|bauland|bauplatz"),
    ("EFH", r"einfamilienhaus|doppelhaus|reihenhaus|reihenendhaus|einfamilien"),
    ("MFH", r"familienhaus|multi.?familien|zinshaus|renditeobjekt|anlageobjekt"),
    ("ETW", r"eigentumswohnung|wohnung|penthouse|maisonette|apartment|etw\b"),
)


def detect_typ(text: str | None, category: str | None = None) -> str:
    hay = normalize_text(f"{category or ''} {text or ''}")
    for label, pat in _TYP_PATTERNS:
        # Pattern gegen Original-Text (Umlaut-Regex) + normalisierten Text
        if re.search(pat, f"{category or ''} {text or ''}", re.I) or re.search(
            pat.replace("(ü|ue)", "u"), hay
        ):
            return label
    return "sonstige"


def detect_offer_type(text: str | None, preis_label: str | None = None,
                      kaltmiete: Any = None) -> str:
    """Kauf oder Miete erkennen.

    `preis_label` trägt idealerweise die Portal-Kategorie (z. B.
    "Mietwohnungen" vs. "Eigentumswohnungen") – die ist bei Kleinanzeigen
    die einzige verlässliche Quelle, denn der Preis ist dort je nach
    Kategorie Monatskaltmiete ODER Kaufpreis und ein separates
    Kaltmieten-Feld existiert an Mietinseraten oft nicht. (Bug 14.12.2026:
    790-€-Mietwohnungen standen als "kauf" in der DB.)
    """
    hay = normalize_text(f"{preis_label or ''}")
    if "eigentum" in hay or "zum kauf" in hay or "kaufobjekt" in hay:
        return "kauf"
    if any(s in hay for s in ("kaltmiete", "warmmiete", "miete", "mietwohn",
                              "zur miete", "mietobjekt", "miethaus")):
        return "miete"
    if kaltmiete not in (None, ""):
        return "miete"
    # Titel-Fallback nur, wenn die Kategorie nichts hergibt.
    titel = normalize_text(text or "")
    if "kaltmiete" in titel or "warmmiete" in titel:
        return "miete"
    return "kauf"


def listing_hash(row: dict[str, Any]) -> str:
    """Inhalts-Hash für Änderungs-Snapshots (Preis/Status/Felder)."""
    parts = [
        str(row.get("preis") or ""),
        str(row.get("status") or "active"),
        str(row.get("titel") or ""),
        str(row.get("zimmer") or ""),
        str(row.get("wohnflaeche_m2") or ""),
        str(row.get("kaltmiete_monat") or ""),
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]


def clean_listing(raw: dict[str, Any], portal: str) -> dict[str, Any]:
    """Roh-dict eines Adapters ins DB-Schema zwingen (Typen + Defaults)."""
    row: dict[str, Any] = {f: raw.get(f) for f in LISTING_FIELDS}
    row["portal"] = portal
    row["portal_objekt_id"] = str(raw.get("portal_objekt_id") or raw.get("id") or "").strip()
    row["offer_type"] = "miete" if row.get("offer_type") == "miete" else "kauf"
    row["typ"] = row.get("typ") or "sonstige"
    row["preis"] = parse_preis(row.get("preis"))
    row["kaltmiete_monat"] = parse_float_de(row.get("kaltmiete_monat"))
    row["zimmer"] = parse_float_de(row.get("zimmer"))
    row["wohnflaeche_m2"] = parse_float_de(row.get("wohnflaeche_m2"))
    row["grundstueck_m2"] = parse_float_de(row.get("grundstueck_m2"))
    baujahr = parse_float_de(row.get("baujahr"))
    row["baujahr"] = int(baujahr) if baujahr else None
    row["plz"] = plz5(row.get("plz"))
    fotos = row.get("fotos_json") or raw.get("fotos") or []
    if isinstance(fotos, str):
        row["fotos_json"] = fotos
    else:
        import json

        row["fotos_json"] = json.dumps([str(f) for f in fotos][:12], ensure_ascii=False)
    row["status"] = row.get("status") or "active"
    if row["status"] not in ("active", "gone", "reserved", "sold"):
        row["status"] = "active"
    for f in ("url", "titel", "ort", "strasse", "energieklasse", "beschreibung", "anbieter_typ"):
        v = row.get(f)
        row[f] = str(v).strip()[:2000] if v is not None else None
    row["hash"] = listing_hash(row)
    return row
