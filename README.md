# 🏠 ImmoRadar – Immobilien-Metasuche zum Selbsthosten

**Repo:** https://github.com/HatchetMan111/ImmoRadarServer · Port `8782` ·
Proxmox-LXC (2 vCPU / 4 GB / 32 GB) · Einzeiler-Installer unten.

Selbst gehostete Immobilien-Metasuche als Proxmox-LXC:
Inserate aus mehreren Quellen sammeln, Dubletten zusammenführen,
**Preishistorie** führen (Preissenkungen!), **Rendite/Cashflow** pro Objekt
rechnen, Objekte **unter dem Archiv-Median** filtern und sich per
**Suchagent + Telegram/E-Mail** alarmieren lassen.

Stack wie die anderen LichtValley-LXCs: natives Python 3 (FastAPI) + SQLite
(WAL) + React/Vite-Frontend, **ein Port**, ein systemd-Service für API + UI +
Poller. Kein Docker, keine Datenbank-Migrationen, kein nginx.

> ⚠️ **Privatmodus = keine Authentifizierung.** Die Web-UI bindet an `0.0.0.0`.
> Nur im LAN/VPN betreiben, niemals Port-Forwarding ins Internet darauf zeigen.
> Öffentlicher Betrieb ist erst mit lizenzierten Datenquellen erlaubt
> (siehe „Modi“ + `docs/PHASE0.md`).

## Was es kann (MVP, Stand 0.1.0)

- **Suche & Filter:** PLZ/Ort, Kauf/Miete, Typ, Preis, Zimmer, **min. Rendite %,
  Cashflow > 0, % unter Archiv-Median, nur Preissenkungen**, Sortierung.
- **Objekt-Detail:** Preisverlauf (jeder Snapshot bei Änderung), alle
  Portal-Quellen, Vergleichsobjekte, Vermarktungsdauer, Merkliste.
- **Rendite-Rechner (eigen, transparent):** Kaufpreis + Nebenkosten
  (Grunderwerbsteuer je Bundesland, Notar, optional Makler) → Brutto-/Netto-
  Rendite, Cashflow/Monat, Eigenkapitalrendite. Alle Annahmen (Zins/Tilgung,
  Leerstand, Instandhaltung, Verwaltung) sind Einstellungen; Vorschau-API
  für Slider im Frontend.
- **„Unter Marktwert“ ohne externe Lizenzdaten:** rollierender €/m²-Median (90 Tage)
  je PLZ-5 → PLZ-3 → PLZ-2 aus dem eigenen Archiv, mit Mindest-Sample (n≥20)
  und ehrlicher Confidence („dünne Datenbasis“ statt Scheingenauigkeit).
  Das ist ein Angebots-Median, **kein Verkehrswert**.
- **Suchagenten:** gespeicherte Filter, Intervall-Abgleich, Alarm bei
  Neuobjekt/Preissenkung – per Telegram-Bot (eigener Bot, nur ausgehend) und
  optional SMTP-Mail. Doppelalarm-Schutz über die Seen-Tabelle.
- **Preishistorie:** Snapshot nur bei Änderung; Objekte, die in mehreren
  Poll-Durchläufen nicht mehr auftauchen → Status `gone` (datiert).

## Datenbeschaffung – die ehrliche Version

Details + Live-Befunde: [`docs/PHASE0.md`](docs/PHASE0.md). Kurz:

| Klasse | Weg | Status |
|---|---|---|
| **A** | Offizielle API/Feed (OpenImmo-XML von Maklern, eBay Browse) | OpenImmo-Adapter fertig, Feed per UI/Poll abrufbar; eBay später |
| **B** | Höfliches Scraping kleiner Portale (nur Privatmodus) | **Kleinanzeigen via Bestands-LXC** (`KleinanzeigenAPI-Proxmox`) – sequenziell, ≥5 s Pause. Scout24/Immowelt/meinestadt/immobilien.de antworten mit **401/403** (Phase-0-Probe) → kein Crawl bei 0 € |
| **C** | URL-Import (Link einfügen → Detailseite lesen) | Fertig; bei 401/403 ehrliche „blockiert“-Rückmeldung + **manuelle Erfassung** als Fallback-Button |
| **D** | Lizenzierter Aggregator (Apify o. ä.) | Schnittstelle vorhanden, bei 0 € deaktiviert |

Kein CAPTCHA-Solving, keine Proxy-Rotation zur Sperrumgehung. Das
Adapter-Health-Dashboard zeigt je Portal den letzten Lauf und die
401/403/429-Zähler – Scraper-Wartung ist der Hauptbetrieb und wird sichtbar.

### Kleinanzeigen-Daten einrichten

1. Bestands-LXC installieren (separates Repo `KleinanzeigenAPI-Proxmox`).
2. ImmoRadar mit dessen URL starten/installieren:
   `--kleinanzeigen-url http://<ct-ip>:8000` oder nachträglich in der
   Web-UI unter *Einstellungen* (`kleinanzeigen_base_url`) setzen.
3. Unter *Adapter & Daten* den Poll manuell testen; der Scheduler pollt
   danach automatisch (Suchbegriff/PLZ aus `archive_queries_json`).

## Installation (Proxmox-LXC, Einzeiler)

Auf dem **Proxmox-Host als root** ausführen (nicht im Container):

```sh
bash -c "$(wget -qLO - https://raw.githubusercontent.com/HatchetMan111/ImmoRadarServer/main/install/immo-radar.sh)"
```

Der Installer erstellt einen unprivilegierten LXC (`nesting=1,keyctl=1`,
Debian 12, **2 vCPU / 4 GB RAM / 32 GB Disk** – Archiv + Foto-URLs wachsen),
überträgt das Repo als Tarball, installiert Python/Node im Container, baut
das Frontend, schreibt `.env` (600) und startet den Service per
`enable` + `restart`. Am Ende prüft er `/api/health` im Container.

Optionen (hinter den Einzeiler hängen, z. B. `... " --id 260 --port 8782`):

| Option | Default | Beschreibung |
|---|---|---|
| `--id <n>` | nächste freie ID | CT-ID (≥100) |
| `--hostname <name>` | `immo-radar` | Container-Hostname (Update-Erkennung) |
| `--port <n>` | `8782` | Port der Web-UI/API |
| `--cores/--memory/--rootfs` | `2 / 4096 / 32` | Ressourcen |
| `--storage <name>` | erster aktiver Rootdir-Pool | Storage für Rootfs |
| `--kleinanzeigen-url <url>` | leer (Adapter aus) | Basis-URL des Kleinanzeigen-API-LXC |
| `--update` | – | Einzeiler erneut ausführen (CT wird per Hostname gefunden) |
| `--status` | – | Status + Service-Status + Stats ausgeben |
| `--uninstall` | – | Container löschen (mit `--yes` ohne Rückfrage) |

Existiert ein Container mit Hostname `immo-radar` bereits, schaltet der
Installer automatisch in den Update-Modus (DB in `/opt/immo-radar/data/`
bleibt erhalten).

## Konfiguration

3 Ebenen wie MediathekLoader: **Web-UI (DB-Tabelle `settings`) > `.env` >
Default**. Geheimnisse (Telegram-Token, SMTP-Passwort) werden in der
Oberfläche maskiert und nie zurückgeschrieben, wenn sie leer kommen.

Wichtigste Schlüssel (alle mit Feldhilfe in der Web-UI):

- `mode`: `privat` (Default) | `oeffentlich` – im Öffentlich-Modus werden
  Klasse-B/C-Adapter deaktiviert (nur A/D). Vor öffentlichem Betrieb
  **zwingend** auf `oeffentlich` stellen **und** nur lizenzierte Quellen
  (Aggregator/Feeds) nutzen – und ein Login/Auth wurde für Phase 3 noch
  nicht gebaut.
- `kleinanzeigen_base_url`, `kleinanzeigen_page_count` (klein halten!)
- `import_poll_min` (15), `agent_check_min` (15), `archive_poll_min` (360)
- `telegram_bot_token` / `telegram_chat_id`, `smtp_*` / `alert_email`
- Rendite-Defaults: `default_bundesland`, `zins_pct`, `tilgung_pct`,
  `kreditanteil_pct` (0 = ohne Kredit), `leerstand_pct`,
  `instandhaltung_eur_m2_jahr`, `verwaltung_eur_monat_je_objekt`
- `archive_queries_json`: `[{"query":"Wohnung","plz":""}]` für den
  gestaffelten DE-Delta-Crawl

## Entwicklung

```sh
# Backend lokal (Workers aus = kein Polling im Test)
IMMO_RADAR_DB=/tmp/immo.db IMMO_RADAR_WORKERS=0 PYTHONPATH=src python3 -m immo_radar.api
# Frontend-Dev (Vite proxyt /api → :8782)
cd web && npm install && npm run dev   # http://localhost:5185

# Tests
python3 test/test_smoke.py     # TestClient, Temp-DB, kein Netz
python3 test/test_engine.py    # Ingest/Dedup/Rendite/Adapter-Fixtures
bash test/mock-install.sh      # pct/pveam-Stubs: Installer-Befehle prüfen
bash -n install/immo-radar.sh install/immo-radar-inner.sh
```

## Roadmap / bekannte Lücken

- **Phase 2:** DE-Erst-Crawl nach PLZ-Regionen gestaffelt aktivieren
  (Scheduler + `archive_queries_json` sind da), Foto-pHash fürs Dedup
  (aktuell: Preis/Straße/Fläche/Zimmer-Regeln), Karte (Leaflet/OSM),
  Thumbnail-Cache mit TTL, tägliches DB-Backup.
- **Phase 3 (öffentlich):** Login/Mandanten, Lizenzfeed-Aggregator
  (Klasse D) gegen echtes Budget, Import von Grundstücksmarktberichten
  als Bewertungs-Kontext, Export-API.
- Ein Archiv seit 2018, wie es kommerzielle Anbieter haben, ist **nicht** kopierbar – das Archiv
  beginnt mit dem ersten eigenen Poll und wird mit der Zeit zur Stärke.
- Scout24/Immowelt-Vollabdeckung geht bei 0 € und ohne Umgehung der
  Bot-Mauer (401/403) bewusst nicht. URL-Import fängt, was lesbar ist;
  der Rest ist manuell erfasst (mit Preis-Polling der hinterlegten URL,
  sobald das Portal lesbar wird).

## Projektstruktur

```
src/immo_radar/
  api.py          FastAPI-App (Routen, Static-Frontend, Lifespan-Scheduler)
  db.py           SQLite-WAL, Schema (listings/snapshots/agents/alerts/health)
  config.py       3-Ebenen-Config (DB > .env > Default)
  normalize.py    Deutsche Zahlen/PLZ/Typ-Erkennung, Inserat-Hash
  ingest.py       Upsert, Dedup (auto/prüfen), Snapshot-Logik, gone-Erkennung
  rendite.py      Kaufnebenkosten + Rendite/Cashflow-Engine
  bewertung.py    Archiv-Median €/m² (PLZ-Fallback, Confidence)
  workers.py      Poll-Jobs (Import/Kleinanzeigen/Feed) + Agenten-Abgleich
  notify.py       Telegram + SMTP (nur ausgehend)
  adapters/       base (Vertrag+Transport), kleinanzeigen, url_import,
                  openimmo, aggregator (Stub, Klasse D)
web/              React+Vite (Objekte, Agenten, Adapter, Alarme, Einstellungen)
install/          immo-radar.sh (Outer, Proxmox-Host) + immo-radar-inner.sh (LXC)
systemd/          immo-radar.service (gehärtet, eigener User)
test/             test_smoke.py · test_engine.py · mock-install.sh
docs/PHASE0.md    Live-Befunde der Daten-Recherche (401/403-Probes etc.)
```

## Lizenz

MIT (siehe [`LICENSE`](LICENSE)). Scraping folgt den Regeln in
`docs/PHASE0.md` – die Nutzung bleibt auf eigene Verantwortung
(Privatmodus: LAN/VPN, keine Weitergabe gescrapter Daten).
