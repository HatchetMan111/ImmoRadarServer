"""Klasse-A-Adapter: OpenImmo-XML-Feeds (Makler/Regionalportale).

OpenImmo ist der deutsche Standard, mit dem Makler-CRMs Inserate in
Portale veröffentlichen. Ein öffentlicher Makler-Feed (XML-Datei oder
URL) ist die sauberste legale Datenquelle überhaupt – Bestand = nur
dessen eigene Objekte. Namespace-agnostisches Parsen über lokale
Elementnamen, damit es ohne die volle OpenImmo-XSD auskommt.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from ..normalize import detect_offer_type, detect_typ, parse_float_de, parse_preis, plz5
from .base import PortalAdapter, TransportError


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _children_texts(elem: ET.Element) -> dict[str, str]:
    out: dict[str, str] = {}
    for child in elem.iter():
        name = _local(child.tag)
        if child.text and child.text.strip():
            out.setdefault(name, child.text.strip())
    return out


class OpenImmoAdapter(PortalAdapter):
    name = "openimmo_feed"
    klasse = "A"

    def fetch_feed(self, quelle: str) -> list[dict[str, Any]]:
        """quelle = lokale Datei oder http(s)-URL auf eine OpenImmo-XML."""
        if quelle.startswith("http"):
            payload = self._request("GET", quelle, timeout=60.0)
            xml_text = payload if isinstance(payload, str) else ""
            if not xml_text.startswith("<"):
                raise TransportError(self.name, f"Keine XML-Antwort von {quelle}")
        else:
            p = Path(quelle)
            if not p.is_file():
                raise TransportError(self.name, f"Feed-Datei nicht gefunden: {quelle}")
            xml_text = p.read_text(encoding="utf-8", errors="replace")
        return self.parse_openimmo(xml_text)

    # fetch_object/search des Vertrags: für Feeds nicht sinnvoll, aber
    # die Methoden existieren, damit der Worker sie einheitlich aufruft.
    def search(self, query: dict[str, Any]) -> list[dict[str, Any]]:
        quelle = query.get("feed_url") or query.get("feed_path") or ""
        if not quelle:
            raise TransportError(self.name, "OpenImmo-Adapter braucht feed_url/feed_path in der Suche.")
        return self.fetch_feed(quelle)

    def parse_openimmo(self, xml_text: str) -> list[dict[str, Any]]:
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError as exc:
            raise TransportError(self.name, f"OpenImmo-XML unlesbar: {exc}") from exc
        out: list[dict[str, Any]] = []
        for elem in root.iter():
            if _local(elem.tag) != "objekt":
                continue
            t = _children_texts(elem)
            titel = t.get("objekttitel") or t.get("titel") or ""
            preis = parse_preis(t.get("kaufpreis") or t.get("nettokaltmiete") or t.get("preis"))
            kalt = parse_float_de(t.get("nettokaltmiete"))
            plz = plz5(t.get("plz") or t.get("postleitzahl"))
            out.append(self._clean({
                "portal_objekt_id": t.get("objektnr_extern") or t.get("oid") or str(len(out)),
                "url": t.get("url") or t.get("link") or "",
                "titel": titel,
                "offer_type": detect_offer_type(titel, kaltmiete=kalt,
                                                  preis_label=t.get("vermarktungsart")),
                "typ": detect_typ(titel, category=t.get("objektart")),
                "preis": preis,
                "plz": plz,
                "ort": t.get("ort"),
                "strasse": " ".join(x for x in (t.get("strasse"), t.get("hausnr")) if x) or None,
                "zimmer": parse_float_de(t.get("anzahlzimmer") or t.get("zimmer")),
                "wohnflaeche_m2": parse_float_de(t.get("wohnflaeche") or t.get("flaeche")),
                "grundstueck_m2": parse_float_de(t.get("grundstuecksflaeche")),
                "baujahr": parse_float_de(t.get("baujahr")),
                "energieklasse": t.get("endenergiebedarf") or t.get("energieklasse"),
                "kaltmiete_monat": kalt,
                "beschreibung": t.get("objektbeschreibung") or t.get("beschreibung") or "",
                "anbieter_typ": "business",
                "fotos": [],
                "status": "active",
            }))
        return out
