"""Klasse-B-Adapter: Kleinanzeigen über den bestehenden lokalen Scraper-LXC.

Der Bestands-Service (KleinanzeigenAPI-Proxmox, DanielWTE-Scraper) macht
das Browser-Scraping mit Chromium in seinem eigenen LXC. Hier wird nur
dessen HTTP-API konsumiert: sequenziell, Timeout ≥120 s – exakt die
Regeln aus dessen AGENT.md. Kein Chromium im ImmoRadar-LXC nötig.

Endpunkte (Bestand): GET /inserate, GET /inserat/{id}?batch_id=… (Pflicht).
Die Detail-Antwort liefert details{key:value} mit deutschen Keys
(Zimmer/Wohnfläche/…), die hier flexibel (case-insensitive, Teilstring)
ausgelesen werden.
"""

from __future__ import annotations

import re
import time
from typing import Any
from urllib.parse import urlparse

from ..normalize import detect_offer_type, detect_typ, parse_float_de, parse_preis, plz5
from .base import PortalAdapter, Transport, TransportError


def _detail_gett(details: dict[str, Any], *nadeln: str) -> Any:
    """Wert aus details-Dict finden: Key enthält eine der Nadeln (lower)."""
    for key, val in (details or {}).items():
        low = str(key).lower()
        if any(n in low for n in nadeln):
            return val
    return None


class KleinanzeigenAdapter(PortalAdapter):
    name = "kleinanzeigen"
    klasse = "B"

    def __init__(self, base_url: str, page_count: int = 1,
                 transport: Transport | None = None, min_pause_s: float = 5.0):
        super().__init__(transport)
        self.base_url = (base_url or "").rstrip("/")
        self.page_count = max(1, min(int(page_count or 1), 3))
        self.min_pause_s = min_pause_s
        self._session = "immo-radar-1"  # batch_id für /inserat (Pflicht)
        self._last_call = 0.0

    def _pause(self) -> None:
        wait = self.min_pause_s - (time.monotonic() - self._last_call)
        if wait > 0 and self._last_call:
            time.sleep(wait)
        self._last_call = time.monotonic()

    # ------------------------------------------------------------- Suche
    def search(self, query: dict[str, Any]) -> list[dict[str, Any]]:
        if not self.base_url:
            raise TransportError(self.name, "kleinanzeigen_base_url ist leer (Adapter deaktiviert).")
        params: dict[str, Any] = {
            "query": query.get("query") or "",
            "page_count": query.get("page_count") or self.page_count,
        }
        if query.get("plz"):
            params["location"] = query["plz"]
        if query.get("radius_km"):
            params["radius"] = query["radius_km"]
        if query.get("min_preis"):
            params["min_price"] = query["min_preis"]
        if query.get("max_preis"):
            params["max_price"] = query["max_preis"]
        if query.get("min_publish_date"):
            params["min_publish_date"] = query["min_publish_date"]

        self._pause()
        payload = self._request("GET", f"{self.base_url}/inserate", params=params)
        if not isinstance(payload, dict) or not payload.get("success", True):
            raise TransportError(self.name, f"Unerwartete Antwort: {str(payload)[:200]}")
        results = payload.get("results") or []
        out: list[dict[str, Any]] = []
        for item in results:
            seg = self._ad_segment(item)
            if not seg:
                continue
            try:
                self._pause()
                detail = self._request(
                    "GET", f"{self.base_url}/inserat/{seg}",
                    params={"batch_id": self._session},
                )
            except Exception:
                detail = None  # Detail optional – Listendaten sind trotzdem nutzbar
            out.append(self._normalize(item, detail))
        return out

    def fetch_object(self, url: str) -> dict[str, Any]:
        if not self.base_url:
            raise TransportError(self.name, "kleinanzeigen_base_url ist leer (Adapter deaktiviert).")
        seg = self._segment_from_url(url)
        if not seg:
            raise TransportError(self.name, f"Keine Inserat-ID in URL erkennbar: {url}")
        self._pause()
        detail = self._request(
            "GET", f"{self.base_url}/inserat/{seg}",
            params={"batch_id": self._session},
        )
        item = {"adid": seg, "url": url}
        return self._normalize(item, detail)

    # ------------------------------------------------------------- Mapping
    @staticmethod
    def _ad_segment(item: dict[str, Any]) -> str | None:
        url = item.get("url") or ""
        seg = re.search(r"-(\d{6,})(?:-|\.|/|$)", url) or re.search(r"/(\d{6,}[\w-]*)$", url)
        if seg:
            return seg.group(0).strip("/") if seg.group(0).startswith("-") else seg.group(1)
        adid = item.get("adid") or item.get("id")
        return str(adid) if adid else None

    @staticmethod
    def _segment_from_url(url: str) -> str | None:
        path = urlparse(url).path.rstrip("/")
        last = path.rsplit("/", 1)[-1]
        return last if re.match(r"\d{6,}", last) else None

    def _normalize(self, item: dict[str, Any], detail: Any) -> dict[str, Any]:
        data = detail.get("data") if isinstance(detail, dict) else None
        if not isinstance(data, dict):
            data = detail if isinstance(detail, dict) else {}
        title = data.get("title") or item.get("title") or ""
        details = data.get("details") or {}
        loc = data.get("location") or {}
        price_obj = data.get("price") or {}
        preis = parse_preis(price_obj.get("amount")) if isinstance(price_obj, dict) else parse_preis(item.get("price"))
        if preis is None and isinstance(price_obj, dict):
            preis = parse_preis(price_obj)
        if preis is None:
            preis = parse_preis(item.get("price"))

        zimmer = parse_float_de(_detail_gett(details, "zimmer"))
        wohnflaeche = parse_float_de(_detail_gett(details, "wohnfläche", "wohnflache", "fläche", "flaeche"))
        grundstueck = parse_float_de(_detail_gett(details, "grundstück", "grundstueck", "grundst"))
        baujahr = parse_float_de(_detail_gett(details, "baujahr", "bau"))
        kaltmiete = parse_float_de(_detail_gett(details, "kaltmiete", "kalt miete"))

        plz = plz5(loc.get("zip") or item.get("location"))
        ort = loc.get("city") or (str(item.get("location") or "").split(" ", 1)[-1] if item.get("location") else None)
        url = item.get("url") or data.get("url") or ""
        if url and not url.startswith("http"):
            url = "https://www.kleinanzeigen.de" + (url if url.startswith("/") else "/" + url)

        media = data.get("media") or {}
        images = ((media.get("images") or {}).get("urls") if isinstance(media.get("images"), dict) else None) or []
        seller = data.get("seller") or {}

        cats = data.get("categories") or []
        cat_text = " ".join(str(c.get("name", c)) if isinstance(c, dict) else str(c) for c in cats)

        # Reine adid (data.id) bevorzugen; das URL-Segment
        # "1234567890-220-12345" enthält Kategorie-IDs – nur der erste
        # Zahlenblock ist die Inserats-ID (Dedup-Anker!).
        _roh_id = str(data.get("id") or item.get("adid") or self._segment_from_url(url) or "")
        _objekt_id = _roh_id.split("-")[0] or _roh_id
        return self._clean({
            "portal_objekt_id": _objekt_id,
            "url": url,
            "titel": title,
            # Kategorie entscheidet (Miet- vs. Eigentumswohnungen) – der
            # KA-Preis ist je nach Kategorie Miete ODER Kaufpreis.
            "offer_type": detect_offer_type(title, preis_label=cat_text, kaltmiete=kaltmiete),
            "typ": detect_typ(cat_text or title, category=cat_text),
            "preis": preis,
            "plz": plz,
            "ort": ort,
            "strasse": _detail_gett(details, "straße", "strasse", "adresse"),
            "zimmer": zimmer,
            "wohnflaeche_m2": wohnflaeche,
            "grundstueck_m2": grundstueck,
            "baujahr": baujahr,
            "energieklasse": _detail_gett(details, "energie"),
            "kaltmiete_monat": kaltmiete,
            "beschreibung": data.get("description") or item.get("description") or "",
            "anbieter_typ": seller.get("type") if isinstance(seller, dict) else None,
            "fotos": [str(u) for u in images][:12],
            "status": data.get("status") or "active",
        })
