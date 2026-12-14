"""Adapter-Vertrag + HTTP-Transport (nur Stdlib, keine Zusatz-Deps).

Klassen (Reihenfolge der Legalität):
  A – offizielle API/Feed (öffentlich-tauglich): eBay Browse, OpenImmo-Feeds
  B – höfliches Scraping kleiner Portale (nur Privatmodus): Kleinanzeigen
      über den bestehenden lokalen Scraper-LXC
  C – URL-Import (Nutzer liefert die URL, wir lesen die Detailseite):
      Scout24/Immowelt & Co. – Phase-0-Probe: deren Server antworten
      automatisierten Requests mit 401/403, der Import meldet das ehrlich
      als „blockiert“ statt zu scheitern oder Umgehungen zu versuchen.
  D – lizenzierte Aggregatoren (Apify o. ä.): Schnittstelle vorhanden,
      bei 0 € Budget deaktiviert; im Öffentlich-Modus der einzige Weg
      zu Scout24/Immowelt-Vollabdeckung.

Kein CAPTCHA-Solving, keine Proxy-Rotation zur Sperrumgehung.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Callable

from ..normalize import clean_listing

# Transport-Signatur: (method, url, params, json_body, timeout) -> (status, obj|text)
Transport = Callable[[str, str, dict | None, Any, float], tuple[int, Any]]

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 ImmoRadar/0.1"
)


class BlockedError(Exception):
    """Portal hat mit 401/403/429 geantwortet (Bot-Schutz/Drossel)."""

    def __init__(self, status_code: int, portal: str, message: str = ""):
        super().__init__(message or f"{portal}: HTTP {status_code}")
        self.status_code = status_code
        self.portal = portal


class TransportError(Exception):
    """Netzwerk-/Parsing-Fehler ohne HTTP-Status des Portals."""

    def __init__(self, portal: str, message: str):
        super().__init__(message)
        self.portal = portal


def urllib_transport(method: str, url: str, params: dict | None = None,
                     json_body: Any = None, timeout: float = 120.0) -> tuple[int, Any]:
    if params:
        from urllib.parse import urlencode

        sep = "&" if "?" in url else "?"
        url = url + sep + urlencode({k: v for k, v in params.items() if v not in (None, "")})
    data = json.dumps(json_body).encode("utf-8") if json_body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("User-Agent", USER_AGENT)
    req.add_header("Accept", "application/json, text/html;q=0.9")
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 – URLs kommen vom Nutzer/Adapter
            body = resp.read().decode("utf-8", errors="replace")
            ctype = resp.headers.get_content_charset() or ""
            if "json" in (resp.headers.get("Content-Type") or "") or body.lstrip()[:1] in "{[":
                try:
                    return resp.status, json.loads(body)
                except json.JSONDecodeError:
                    return resp.status, body
            return resp.status, body
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")[:2000]
    except Exception as exc:  # noqa: BLE001 – Netzwerkfehler als Status 0
        return 0, str(exc)


class PortalAdapter:
    """Basisklasse. Unterklassen setzen `name`/`klasse` und überschreiben
    mindestens `search` oder `fetch_object`."""

    name = "base"
    klasse = "B"  # A|B|C|D

    def __init__(self, transport: Transport | None = None):
        self.transport = transport or urllib_transport

    # ------------------------------------------------------------- Vertrag
    def search(self, query: dict[str, Any]) -> list[dict[str, Any]]:
        """Suche → Liste normalisierter Listing-dicts. Default: unsupported."""
        raise TransportError(self.name, f"Adapter {self.name} unterstützt keine Suche.")

    def fetch_object(self, url: str) -> dict[str, Any]:
        """Einzelobjekt per URL → normalisiertes Listing-dict."""
        raise TransportError(self.name, f"Adapter {self.name} unterstützt keinen URL-Import.")

    # ------------------------------------------------------------- Helfer
    def _request(self, method: str, url: str, params: dict | None = None,
                 json_body: Any = None, timeout: float = 120.0) -> Any:
        status, payload = self.transport(method, url, params, json_body, timeout)
        if status in (401, 403, 429):
            raise BlockedError(status, self.name, f"{self.name}: HTTP {status}")
        if status == 0:
            raise TransportError(self.name, str(payload)[:300])
        if status >= 400:
            raise TransportError(self.name, f"{self.name}: HTTP {status}: {str(payload)[:200]}")
        return payload

    def _clean(self, raw: dict[str, Any]) -> dict[str, Any]:
        return clean_listing(raw, portal=self.name)

    def health_seed(self) -> dict[str, Any]:
        return {"portal": self.name, "klasse": self.klasse}


def build_adapters(settings: dict[str, Any],
                   transport: Transport | None = None) -> dict[str, PortalAdapter]:
    """Alle Adapter instanziieren. Importe hier, damit Tests nur Module
    laden, die sie brauchen (und ein kaputter Adapter den Rest nicht killt)."""
    from .aggregator import AggregatorAdapter
    from .kleinanzeigen import KleinanzeigenAdapter
    from .openimmo import OpenImmoAdapter
    from .url_import import UrlImportAdapter

    adapters: dict[str, PortalAdapter] = {
        "kleinanzeigen": KleinanzeigenAdapter(
            settings.get("kleinanzeigen_base_url") or "",
            page_count=int(settings.get("kleinanzeigen_page_count") or 1),
            transport=transport,
        ),
        "url_import": UrlImportAdapter(transport=transport),
        "openimmo_feed": OpenImmoAdapter(transport=transport),
        "aggregator": AggregatorAdapter(settings, transport=transport),
    }
    return adapters


def allowed_in_mode(adapter: PortalAdapter, mode: str) -> bool:
    """Öffentlich-Modus: nur A (Feed/API) und D (lizenziert). Kein Scraping."""
    if (mode or "privat") == "oeffentlich":
        return adapter.klasse in ("A", "D")
    return True
