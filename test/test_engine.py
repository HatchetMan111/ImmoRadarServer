"""Engine- + Adapter-Tests mit Fixtures/Fake-Transport (kein Live-Netz).

Deckt ab: Normalisierung (deutsche Zahlen), Ingest/Dedup/Snapshots,
Kleinanzeigen-Mapping gegen die Bestands-API-Antwortform, URL-Import
(BlockedError bei 401 wie Phase-0-Probe + JSON-LD-Parsing),
OpenImmo-Parsing, Median-Fallback, Aggregator-Default AUS (0 €).
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from immo_radar import bewertung, config as config_mod, rendite  # noqa: E402
from immo_radar.adapters.base import BlockedError, TransportError  # noqa: E402
from immo_radar.adapters.aggregator import AggregatorAdapter  # noqa: E402
from immo_radar.adapters.kleinanzeigen import KleinanzeigenAdapter  # noqa: E402
from immo_radar.adapters.openimmo import OpenImmoAdapter  # noqa: E402
from immo_radar.adapters.url_import import UrlImportAdapter, portal_from_url  # noqa: E402
from immo_radar.db import Database  # noqa: E402
from immo_radar.ingest import ingest_listing  # noqa: E402
from immo_radar.normalize import clean_listing, parse_preis  # noqa: E402


def listing(portal, oid, **kw):
    base = {"portal_objekt_id": oid, "titel": "Beispiel", "offer_type": "kauf",
            "typ": "ETW", "preis": 200000, "plz": "70469", "ort": "Stuttgart",
            "strasse": "Hauptstr. 1", "zimmer": 3, "wohnflaeche_m2": 85,
            "kaltmiete_monat": 950}
    base.update(kw)
    return clean_listing(base, portal=portal)


def test_db_ingest_dedup() -> Database:
    tmp = tempfile.mkdtemp()
    db = Database(str(Path(tmp) / "t.db"))
    a = ingest_listing(db, listing("portal_a", "1"))
    assert a["ist_neu"] is True
    # Gleiches Objekt, anderes Portal, Preis ±1 % → auto-Dedup
    b = ingest_listing(db, listing("portal_b", "9", preis=201000, titel="Anderer Titel"))
    row_b = db.query_one("SELECT * FROM portal_listings WHERE id=?", (b["listing_id"],))
    assert row_b["dedup_status"] == "auto", row_b
    assert row_b["canonical_id"] == a["listing_id"]
    # Anderes Objekt (anderer Preis/Fläche) bleibt eigenständig
    c = ingest_listing(db, listing("portal_b", "10", preis=480000, wohnflaeche_m2=140))
    row_c = db.query_one("SELECT * FROM portal_listings WHERE id=?", (c["listing_id"],))
    assert row_c["dedup_status"] == "eigen", row_c
    # Preissenkung am selben Inserat
    d = ingest_listing(db, listing("portal_a", "1", preis=190000))
    assert d["ist_neu"] is False
    assert any(e["kind"] == "preissenkung" for e in d["events"]), d
    snaps = db.query("SELECT * FROM snapshots WHERE listing_id=?", (a["listing_id"],))
    assert len(snaps) == 2
    return db


def test_bewertung(db: Database) -> None:
    # Nur 3 Inserate in PLZ → unter MIN_SAMPLE: ehrlicher Hinweis statt Wert
    res = bewertung.median_eur_m2(db, "70469", "ETW", "kauf")
    assert res["hinweis"] and "Dünne" in res["hinweis"] or res["n"] < 20, res
    # 25 Streu-Inserate → Median belastbar
    for i in range(25):
        ingest_listing(db, listing("portal_c", f"s{i}", plz="70469",
                                   preis=200000 + i * 1000, wohnflaeche_m2=80,
                                   titel=f"Streu {i}"))
    res = bewertung.median_eur_m2(db, "70469", "ETW", "kauf")
    assert res["median_eur_m2"] and res["n"] >= 20, res


def test_erkennung() -> None:
    """Live-Bug 14.12.2026 (CT 109): Mietangebote standen als 'kauf' in der
    DB (790 € 'Kaufpreis') und ein Dreifamilienhaus als Typ 'sonstige'."""
    from immo_radar.normalize import detect_offer_type, detect_typ

    assert detect_offer_type("Gemütliche Wohnung", preis_label="Mietwohnungen") == "miete"
    assert detect_offer_type("Wohnung", preis_label="Eigentumswohnungen") == "kauf"
    assert detect_offer_type("Haus", preis_label="Häuser zur Miete") == "miete"
    assert detect_offer_type("Haus", preis_label="Häuser zum Kauf") == "kauf"
    assert detect_offer_type("Wohnung", kaltmiete=900) == "miete"
    assert detect_typ("Dreifamilienhaus in begehrter Lage") == "MFH"
    assert detect_typ("Mehrfamilienhaus mit 6 Einheiten") == "MFH"
    assert detect_typ("Einfamilienhaus mit Garten") == "EFH"
    assert detect_typ("Doppelhaushälfte") == "EFH"
    assert detect_typ("3-Zimmer-Wohnung") == "ETW"


def test_rendite() -> None:
    settings = dict(config_mod.DEFAULTS)
    out = rendite.compute({"preis": 200000, "wohnflaeche_m2": 85,
                           "kaltmiete_monat": 950}, settings,
                          bundesland="Bayern")
    assert out is not None
    assert out["nebenkosten"]["grunderwerbsteuer_pct"] == 3.5
    assert out["brutto_rendite_pct"] > 5
    assert rendite.compute({"preis": None}, settings) is None
    assert parse_preis("1.234,56 €") == 1234.56
    assert parse_preis("VB") is None


def test_kleinanzeigen_mapping() -> None:
    calls = []

    def fake(method, url, params=None, json_body=None, timeout=120.0):
        calls.append((method, url, params))
        if url.endswith("/inserate"):
            return 200, {"success": True, "results": [{
                "adid": "1234567890-220-12345",
                "url": "/s-immobilien/wohnung/1234567890-220-12345",
                "title": "3-Zi-Wohnung", "price": "200.000", "location": "70469 Stuttgart",
            }]}
        if "/inserat/" in url:
            assert params and params.get("batch_id"), "batch_id ist Pflicht!"
            return 200, {"data": {
                "id": "1234567890", "title": "3-Zi-Wohnung in Stuttgart",
                "status": "active",
                "price": {"amount": 200000, "currency": "EUR", "negotiable": False},
                "location": {"zip": "70469", "city": "Stuttgart", "state": "BW"},
                "media": {"images": {"count": 1, "urls": ["https://img.example/1.jpg"]}},
                "categories": [{"name": "Eigentumswohnungen"}],
                "details": {"Zimmer": "3", "Wohnfläche": "85 m²", "Baujahr": "1998"},
                "description": "Schöne Wohnung",
                "seller": {"name": "Max", "type": "private"},
            }}
        return 404, {}

    ad = KleinanzeigenAdapter("http://ka.example:8000", transport=fake, min_pause_s=0)
    rows = ad.search({"query": "Wohnung", "plz": "70469"})
    assert len(rows) == 1, rows
    r = rows[0]
    assert r["portal"] == "kleinanzeigen" and r["portal_objekt_id"] == "1234567890", r
    assert r["preis"] == 200000 and r["wohnflaeche_m2"] == 85 and r["zimmer"] == 3, r
    assert r["typ"] == "ETW" and r["plz"] == "70469", r
    assert r["baujahr"] == 1998, r  # Regression: parse_float_de("1998") war 199


def test_url_import_blocked_und_jsonld() -> None:
    assert portal_from_url("https://www.immobilienscout24.de/expose/123") == "scout24_import"

    def blocked(method, url, params=None, json_body=None, timeout=30.0):
        return 401, "unauthorized"

    ad = UrlImportAdapter(transport=blocked)
    try:
        ad.fetch_object("https://www.immobilienscout24.de/expose/123456")
        raise AssertionError("BlockedError erwartet")
    except BlockedError as exc:
        assert exc.status_code == 401 and exc.portal == "scout24_import"

    html = """<html><head><title>Penthouse Berlin 1290000 EUR</title>
      <meta property="og:title" content="Penthouse in Berlin-Mitte">
      <meta property="og:image" content="https://img.example/x.jpg">
      <script type="application/ld+json">{"@type":"RealEstateListing",
        "name":"Penthouse in Berlin-Mitte",
        "address":{"postalCode":"10115","addressLocality":"Berlin","streetAddress":"Torstr. 5"},
        "offers":{"@type":"Offer","price":"1290000","priceCurrency":"EUR"},
        "numberOfRooms":4}</script></head><body>140 m²</body></html>"""

    def ok(method, url, params=None, json_body=None, timeout=30.0):
        return 200, html

    ad = UrlImportAdapter(transport=ok)
    row = ad.fetch_object("https://www.immobilienscout24.de/expose/98765")
    assert row["preis"] == 1290000 and row["plz"] == "10115", row
    assert row["zimmer"] == 4 and row["wohnflaeche_m2"] == 140, row


def test_openimmo_und_aggregator() -> None:
    xml = """<?xml version="1.0"?>
    <openimmo><anbieter><objekt>
      <verwaltung_techn objektnr_extern="EXT-1"></verwaltung_techn>
      <objektkategorie><objektart>ETW</objektart></objektkategorie>
      <freitexte><objekttitel>Gemütliche ETW</objekttitel></freitexte>
      <geo><plz>70469</plz><ort>Stuttgart</ort><strasse>Hauptstr.</strasse><hausnr>3</hausnr></geo>
      <preise><kaufpreis>245000</kaufpreis></preise>
      <flaechen><wohnflaeche>72.5</wohnflaeche><anzahlzimmer>2.5</anzahlzimmer></flaechen>
    </objekt></anbieter></openimmo>"""
    # Struktur bewusst minimal: Parser darf nicht an der XSD scheitern.
    rows = OpenImmoAdapter().parse_openimmo(xml)
    assert rows and rows[0]["plz"] == "70469", rows

    settings = dict(config_mod.DEFAULTS)
    agg = AggregatorAdapter(settings)
    assert agg.enabled is False
    try:
        agg.search({})
        raise AssertionError("TransportError erwartet")
    except TransportError:
        pass


def main() -> int:
    db = test_db_ingest_dedup()
    test_bewertung(db)
    test_erkennung()
    test_rendite()
    test_kleinanzeigen_mapping()
    test_url_import_blocked_und_jsonld()
    test_openimmo_und_aggregator()
    print("ENGINE OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
