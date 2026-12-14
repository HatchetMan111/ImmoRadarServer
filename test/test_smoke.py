"""Smoke-Test wie MediathekLoader: TestClient, Temp-DB, kein Netz, keine Worker."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fastapi.testclient import TestClient  # noqa: E402

from immo_radar.api import create_app  # noqa: E402


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        db = str(Path(tmp) / "test.db")
        app = create_app(db, start_workers=False)
        c = TestClient(app)

        r = c.get("/api/health"); assert r.status_code == 200, r.text
        assert r.json()["ok"] is True

        r = c.get("/api/adapters"); assert r.status_code == 200
        portals = {a["portal"] for a in r.json()}
        assert "kleinanzeigen" in portals and "aggregator" in portals, portals

        # Config: Geheimnis maskieren
        r = c.post("/api/config", json={"werte": {"telegram_bot_token": "123456:ABCdefTOKEN"}})
        assert r.status_code == 200, r.text
        r = c.get("/api/config")
        tok = r.json()["werte"]["telegram_bot_token"]
        assert tok["is_set"] is True and "ABCdefTOKEN" not in tok["preview"], tok

        # Manuelles Objekt mit Miete → Rendite muss berechenbar sein
        r = c.post("/api/objects/manual", json={
            "portal_objekt_id": "test-1", "titel": "Testwohnung", "plz": "10115",
            "ort": "Berlin", "typ": "ETW", "offer_type": "kauf", "preis": 200000,
            "zimmer": 2, "wohnflaeche_m2": 80, "kaltmiete_monat": 1100,
            "url": "https://example.invalid/objekt/1",
        })
        assert r.status_code == 200, r.text
        canonical = r.json()["canonical_id"]

        r = c.get("/api/objects?plz=101"); assert r.status_code == 200
        assert r.json()["gesamt"] == 1, r.text
        assert r.json()["objekte"][0]["rendite"]["brutto_rendite_pct"] > 5

        r = c.get(f"/api/objects/{canonical}"); assert r.status_code == 200, r.text
        assert len(r.json()["snapshots"]) == 1
        assert r.json()["rendite"]["kaltmiete_monat_eur"] == 1100

        # Gleiche ID, niedrigerer Preis → Preissenkung + Snapshot 2
        r = c.post("/api/objects/manual", json={
            "portal_objekt_id": "test-1", "titel": "Testwohnung", "plz": "10115",
            "ort": "Berlin", "typ": "ETW", "offer_type": "kauf", "preis": 180000,
            "zimmer": 2, "wohnflaeche_m2": 80, "kaltmiete_monat": 1100,
        })
        assert r.status_code == 200 and r.json()["ist_neu"] is False
        r = c.get(f"/api/objects/{canonical}")
        assert len(r.json()["snapshots"]) == 2
        assert r.json()["hat_preissenkung"] is True

        r = c.get("/api/objects?nur_preissenkung=1")
        assert r.json()["gesamt"] == 1

        # Suchagent: Die Manuell-Anlage prüft Agenten sofort mit (Route ruft
        # check_agents) – der Treffer liegt also schon als Alarm vor, und
        # ein erneuter Check darf NICHT doppelt melden.
        r = c.post("/api/agents", json={"name": "T1", "filter": {
            "offer_type": "kauf", "min_rendite_pct": 4.0}})
        assert r.status_code == 200, r.text
        agent_id = r.json()["id"]
        c.post("/api/objects/manual", json={
            "portal_objekt_id": "test-2", "titel": "Renderloft", "plz": "50667",
            "ort": "Köln", "typ": "ETW", "preis": 150000, "zimmer": 3,
            "wohnflaeche_m2": 100, "kaltmiete_monat": 1300,
        })
        r = c.get("/api/alerts?limit=50")
        assert any(a.get("kind") == "neu" and a.get("agent_id") == agent_id
                   for a in r.json()), r.json()
        r = c.post(f"/api/agents/{agent_id}/check", json={})
        assert r.status_code == 200 and r.json()["gemeldet"] == 0, r.text
        r2 = c.post(f"/api/agents/{agent_id}/check", json={})
        assert r2.json()["gemeldet"] == 0, "Doppelalarm!"

        # Rendite-Preview
        r = c.post("/api/rendite/preview", json={
            "kaufpreis": 300000, "kaltmiete_monat": 1000, "wohnflaeche_m2": 90,
            "bundesland": "Bayern", "kreditanteil_pct": 50})
        assert r.status_code == 200 and r.json()["nebenkosten"]["grunderwerbsteuer_pct"] == 3.5

        # Import-Validierung (kein Netz nötig)
        r = c.post("/api/import", json={"url": "keine-url"})
        assert r.status_code == 422

        print("SMOKE OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
