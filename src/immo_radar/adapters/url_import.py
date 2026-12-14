"""Klasse-C-Adapter: URL-Import (Nutzer liefert den Link, wir lesen ihn).

Phase-0-Befund (14.12.2026): ImmobilienScout24.de antwortet auf
Suche/Detail mit HTTP 401, Immowelt.de mit 403 – auch mit Browser-UA.
Dieser Adapter versucht es trotzdem sauber (JSON-LD / OpenGraph aus der
Detailseite), meldet 401/403 aber ehrlich als BlockedError mit dem
Hinweis auf die manuelle Erfassung. Keine Umgehung, kein CAPTCHA-Solving.

Für Portale ohne Bot-Mauer (viele kleine/Makler-Seiten, Kleinanzeigen-
Detailseiten) liefert der Import direkt verwertbare Daten.
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlparse

from ..normalize import detect_offer_type, detect_typ, parse_float_de, parse_preis, plz5
from .base import BlockedError, PortalAdapter, TransportError

_PORTAL_HOSTS = (
    ("immobilienscout24.de", "scout24"),
    ("immowelt.de", "immowelt"),
    ("kleinanzeigen.de", "kleinanzeigen"),
    ("meinestadt.de", "meinestadt"),
    ("immobilien.de", "immobilien_de"),
    ("willhaben.at", "willhaben"),
    ("homegate.ch", "homegate"),
    ("immoscout24.ch", "immoscout_ch"),
)


def portal_from_url(url: str) -> str:
    host = urlparse(url).netloc.lower()
    for suffix, name in _PORTAL_HOSTS:
        if suffix in host:
            return f"{name}_import"
    return "url_import"


def objekt_id_from_url(url: str) -> str:
    for pat in (r"/expose/(\d+)", r"/expose/([\w-]+)", r"-(\d{6,})(?:[/?&#]|$)", r"/(\d{6,})/?$"):
        m = re.search(pat, url)
        if m:
            return m.group(1)
    import hashlib

    return "url-" + hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]


class UrlImportAdapter(PortalAdapter):
    name = "url_import"
    klasse = "C"

    def fetch_object(self, url: str) -> dict[str, Any]:
        if not url.startswith("http"):
            raise TransportError(self.name, "URL muss mit http(s) beginnen.")
        portal = portal_from_url(url)
        self.name = portal  # Health wird pro Zielportal geführt
        try:
            status, payload = self.transport("GET", url, None, None, 30.0)
        finally:
            pass
        if status in (401, 403, 429):
            raise BlockedError(
                status, portal,
                f"{portal}: HTTP {status} – Portal blockt automatisierte Abrufe. "
                "Bitte Objekt manuell erfassen (Button in der Oberfläche).",
            )
        if status == 0 or status >= 400:
            raise TransportError(portal, f"{portal}: HTTP {status}: {str(payload)[:160]}")
        html = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        return self._parse(html, url, portal)

    # ------------------------------------------------------------- Parsing
    def _parse(self, html: str, url: str, portal: str) -> dict[str, Any]:
        ld = self._json_ld(html)
        og = self._meta_props(html)

        titel = og.get("og:title") or ld.get("name") or self._title_tag(html)
        preis = None
        offers = ld.get("offers") if isinstance(ld, dict) else None
        if isinstance(offers, dict):
            preis = parse_preis(offers.get("price"))
        if preis is None:
            m = re.search(r'"(?:price|kaufpreis)"\s*:\s*"?([\d.,]+)"?', html, re.I)
            if m:
                preis = parse_preis(m.group(1))

        addr = ld.get("address") if isinstance(ld, dict) else None
        addr = addr if isinstance(addr, dict) else {}
        plz = plz5(addr.get("postalCode") or og.get("product:pretax_price:currency"))
        if not plz:
            m = re.search(r"\b(\d{5})\s+[A-ZÄÖÜ]", html)
            plz = m.group(1) if m else None

        zimmer = parse_float_de(self._json_num(ld, ("numberOfRooms", "numRooms")))
        flaeche = parse_float_de(
            self._json_num(ld, ("floorSize",))
            or self._regex_num(html, r'(\d{1,4}(?:[.,]\d+)?)\s*m²')
        )
        kalt = parse_float_de(self._json_num(ld, ("rentalPrice",)))
        beschreibung = og.get("og:description") or ld.get("description") or ""
        fotos = [og["og:image"]] if og.get("og:image") else []
        for img in re.findall(r'"(?:image|bilder?)"\s*:\s*"(https?://[^"]+)"', html, re.I)[:6]:
            if img not in fotos:
                fotos.append(img)

        typ = detect_typ(f"{titel} {beschreibung}")
        return self._clean({
            "portal": portal,
            "portal_objekt_id": objekt_id_from_url(url),
            "url": url,
            "titel": titel,
            "offer_type": detect_offer_type(titel, kaltmiete=kalt),
            "typ": typ,
            "preis": preis,
            "plz": plz,
            "ort": addr.get("addressLocality"),
            "strasse": addr.get("streetAddress"),
            "zimmer": zimmer,
            "wohnflaeche_m2": flaeche,
            "kaltmiete_monat": kalt,
            "beschreibung": beschreibung,
            "fotos": fotos[:12],
            "status": "active",
        })

    @staticmethod
    def _json_num(obj: Any, keys: tuple[str, ...]) -> Any:
        if isinstance(obj, dict):
            for k in keys:
                if k in obj:
                    v = obj[k]
                    if isinstance(v, dict):
                        v = v.get("value")
                    return v
            for v in obj.values():
                found = UrlImportAdapter._json_num(v, keys)
                if found is not None:
                    return found
        elif isinstance(obj, list):
            for v in obj:
                found = UrlImportAdapter._json_num(v, keys)
                if found is not None:
                    return found
        return None

    @staticmethod
    def _json_ld(html: str) -> dict[str, Any]:
        for m in re.finditer(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html, re.S | re.I):
            try:
                data = json.loads(m.group(1).strip())
            except json.JSONDecodeError:
                continue
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict):
                        return item
            if isinstance(data, dict):
                return data
        return {}

    @staticmethod
    def _meta_props(html: str) -> dict[str, str]:
        out: dict[str, str] = {}
        for m in re.finditer(r'<meta[^>]+property="([^"]+)"[^>]*content="([^"]*)"', html, re.I):
            out[m.group(1).lower()] = m.group(2)
        for m in re.finditer(r'<meta[^>]+content="([^"]*)"[^>]*property="([^"]+)"', html, re.I):
            out[m.group(2).lower()] = m.group(1)
        return out

    @staticmethod
    def _title_tag(html: str) -> str | None:
        m = re.search(r"<title>(.*?)</title>", html, re.S | re.I)
        return re.sub(r"\s+", " ", m.group(1)).strip() if m else None

    @staticmethod
    def _regex_num(html: str, pat: str) -> Any:
        m = re.search(pat, html)
        return m.group(1) if m else None
