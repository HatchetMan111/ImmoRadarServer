# Phase 0 – Live-Befunde zur Datenbeschaffung (14.12.2026)

Vor dem ersten Code geprüft (von dieser Maschine/IP aus):

| Quelle | Ergebnis | Konsequenz für ImmoRadar |
|---|---|---|
| Monid-Katalog („real estate listings Germany Immobilien“) | Nur US-Portale (Zillow, Realtor.com, Homes.com, Crexi) – **kein DE-Inserat** | Monid ist für DE-Immobilien keine Datenquelle (0 €-Plan bleibt Selbstbau) |
| immobilienscout24.de (Startseite) | HTTP 200 mit Browser-UA | – |
| immobilienscout24.de (**Suche + Detail**) | **HTTP 401** (Bot-Mauer) | Kein Voll-Crawler bei 0 €. URL-Import meldet 401 ehrlich als „blockiert“; Objekt dann manuell erfassen. Vollabdeckung nur über lizenzierten Aggregator (Phase 3, Klasse D) |
| immowelt.de | **HTTP 403** | Wie Scout24: URL-Import/Manuell, kein Crawl |
| meinestadt.de/immobilien | **HTTP 403** | Nicht als Klasse-B-Portal gestartet |
| immobilien.de | **HTTP 403** | Nicht als Klasse-B-Portal gestartet |
| kleinanzeigen.de (Suche) | HTTP 200, JSON-LD vorhanden | **Klasse-B-Startportal** über den bestehenden lokalen Scraper-LXC (`KleinanzeigenAPI-Proxmox`, DanielWTE-API, sequenziell + ≥5 s Pause) |
| ebay.de | HTTP 403 (Website); Browse-API ist offiziell, Immobilienbestand aber marginal | Optionaler Klasse-A-Adapter (später), niedrige Priorität |
| Kommerzielle Referenz-Website | HTTP 200 | Funktionsumfang als Vorlage: Metasuche, Preishistorie, Rendite-Filter, Suchagenten, externe Bewertung (hier durch eigenen Median ersetzt) |

## Adapter-Klassen (Legalität absteigend)

- **A – Offizielle API/Feed:** OpenImmo-XML (Makler-Feeds), eBay Browse-API. Öffentlich-tauglich.
- **B – Höfliches Scraping:** nur Privatmodus. Aktuell nur Kleinanzeigen über die Bestands-API (≥5 s Pause, kleine `page_count`, Backoff bei 429). Keine CAPTCHA-Umgehung.
- **C – URL-Import:** Nutzer gibt die Inserats-URL vor → Detailseite wird gelesen (JSON-LD/OG). Bei 401/403 ehrliche Blocked-Rückmeldung + manuelle Erfassung als Fallback (in der UI vorhanden).
- **D – Lizenzierter Aggregator:** Schnittstelle vorhanden (`adapters/aggregator.py`), bei 0 € deaktiviert. Einzig legaler Weg zu Scout24/Immowelt-Vollabdeckung im Öffentlich-Modus.

## Rechtliche Leitplanken (keine Rechtsberatung)

Portal-AGBs verbieten automatisierten Abruf; §87b UrhG schützt die Datenbanken.
Privatmodus = Homelab, LAN/VPN, keine Weitergabe, keine Kontaktdaten-Publikation,
keine Umgehung von Sperren. Ein öffentlicher Betrieb ist erst mit
lizenzierten Datenquellen (Klasse A/D) zulässig – der Modus-Schalter
`mode=oeffentlich` deaktiviert B/C-Adapter genau dafür.
