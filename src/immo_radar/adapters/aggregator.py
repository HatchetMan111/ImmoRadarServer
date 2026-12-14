"""Klasse-D-Adapter: lizenzierte Aggregatoren (Apify, Bright Data o. ä.).

Bei 0 € Budget standardmäßig DEAKTIVIERT – die Schnittstelle existiert,
damit Scout24/Immowelt-Vollabdeckung später ohne Umbau nachgerüstet
werden kann (dann im Öffentlich-Modus, mit Vertrag).

Konfiguration (Settings/Env): aggregator_url + aggregator_token.
Erwartetes Antwortformat: JSON-Liste normalisierter Inserate oder
{"results": [...]} – Mapping über dasselbe clean_listing wie überall.
"""

from __future__ import annotations

from typing import Any

from .base import PortalAdapter, Transport, TransportError


class AggregatorAdapter(PortalAdapter):
    name = "aggregator"
    klasse = "D"

    def __init__(self, settings: dict[str, Any], transport: Transport | None = None):
        super().__init__(transport)
        self.url = (settings.get("aggregator_url") or "").rstrip("/")
        self.token = settings.get("aggregator_token") or ""

    @property
    def enabled(self) -> bool:
        return bool(self.url)

    def search(self, query: dict[str, Any]) -> list[dict[str, Any]]:
        if not self.enabled:
            raise TransportError(
                self.name,
                "Aggregator deaktiviert (kein aggregator_url gesetzt; "
                "0-€-Betrieb). Siehe README, Phase 3.",
            )
        payload = self._request("GET", f"{self.url}/search", params={
            "q": query.get("query") or "",
            "plz": query.get("plz") or "",
            "token": self.token or None,
        }, timeout=120.0)
        items = payload.get("results") if isinstance(payload, dict) else payload
        if not isinstance(items, list):
            raise TransportError(self.name, f"Unerwartete Aggregator-Antwort: {str(payload)[:160]}")
        out = []
        for item in items:
            if isinstance(item, dict):
                row = dict(item)
                row.setdefault("portal_objekt_id", str(item.get("id") or item.get("portal_objekt_id") or ""))
                out.append(self._clean(row))
        return [r for r in out if r["portal_objekt_id"]]
