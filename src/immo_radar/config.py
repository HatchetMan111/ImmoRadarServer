"""ImmoRadar – Konfiguration aus Datenbank und Umgebung.

Gleiches 3-Ebenen-Muster wie MediathekLoader: Oberfläche (DB) gewinnt,
dann .env (Umgebung), dann Default. Geheimnisse werden in der
öffentlichen Ansicht maskiert.
"""

from __future__ import annotations

import logging
import os
from typing import Any

log = logging.getLogger("immo_radar.config")

DEFAULTS: dict[str, Any] = {
    # Betrieb
    "cookie_mode": "privat",        # 'privat' | 'oeffentlich' (Phase 3, hier nur Schalter)
    "paused": 0,                    # 1 = Poller pausiert
    # Poller (Intervalle in Minuten)
    "import_poll_min": 15,          # Einzelobjekt-Polling für URL-Importe
    "agent_check_min": 15,          # Suchagenten-Abgleich
    "archive_poll_min": 360,        # DE-Archiv-Delta je Adapter
    # Kleinanzeigen-API (Bestands-LXC im LAN, DanielWTE-Scraper)
    "kleinanzeigen_base_url": "",   # z. B. http://10.120.1.150:8000
    "kleinanzeigen_page_count": 1,
    # Benachrichtigung
    "telegram_bot_token": "",
    "telegram_chat_id": "",
    "smtp_host": "",
    "smtp_port": 587,
    "smtp_user": "",
    "smtp_password": "",
    "smtp_from": "",
    "alert_email": "",
    # Bewertung / Rendite (Defaults, im Detail pro Objekt überschreibbar)
    "default_bundesland": "Baden-Württemberg",
    "zins_pct": 3.5,
    "tilgung_pct": 2.0,
    "kreditanteil_pct": 0,          # 0 = ohne Kredit rechnen (Default wie im Plan)
    "leerstand_pct": 2.0,
    "instandhaltung_eur_m2_jahr": 8.0,
    "verwaltung_eur_monat_je_objekt": 25.0,
    # Archiv
    "archive_queries_json": "[]",   # [{query, plz}] – gestaffelte DE-Crawl-Suchen
    "gone_miss_limit": 3,           # Durchläufe ohne Sichtung → 'gone'
}

SECRET_KEYS: frozenset[str] = frozenset(
    {"telegram_bot_token", "smtp_password"}
)

INT_KEYS = frozenset({
    "paused", "import_poll_min", "agent_check_min", "archive_poll_min",
    "kleinanzeigen_page_count", "smtp_port", "gone_miss_limit",
})
BOOL_KEYS = frozenset({"paused"})
FLOAT_KEYS = frozenset({
    "zins_pct", "tilgung_pct", "kreditanteil_pct", "leerstand_pct",
    "instandhaltung_eur_m2_jahr", "verwaltung_eur_monat_je_objekt",
})

FIELD_META: dict[str, dict[str, str]] = {
    "mode": {"label": "Modus", "hint": "'privat' = Homelab (Scraping kleiner Portale ok). 'oeffentlich' deaktiviert Scraping-Adapter – nur mit lizenzierten Daten betreiben.", "group": "Betrieb"},
    "paused": {"label": "Poller pausiert", "hint": "1 = keine automatischen Abrufe.", "group": "Betrieb"},
    "import_poll_min": {"label": "Import-Polling (min)", "hint": "Wie oft importierte Einzelobjekte auf Preisänderungen geprüft werden.", "group": "Poller"},
    "agent_check_min": {"label": "Agenten-Prüfung (min)", "hint": "Abgleich der Suchagenten gegen neue Objekte.", "group": "Poller"},
    "archive_poll_min": {"label": "Archiv-Polling (min)", "hint": "Delta-Lauf je Archiv-Adapter (DE-weit, bewusst langsam).", "group": "Poller"},
    "kleinanzeigen_base_url": {"label": "Kleinanzeigen-API-URL", "hint": "Basis-URL des Bestands-LXC (KleinanzeigenAPI-Proxmox), z. B. http://10.120.1.150:8000. Leer = Adapter deaktiviert.", "group": "Quellen"},
    "kleinanzeigen_page_count": {"label": "Kleinanzeigen Seiten je Lauf", "hint": "Klein halten (1–3), API ist sequenziell und drosselt bei Last.", "group": "Quellen"},
    "telegram_bot_token": {"label": "Telegram Bot-Token", "hint": "Von @BotFather. Bleibt nur im Container (.env/DB), wird maskiert angezeigt.", "group": "Alarme"},
    "telegram_chat_id": {"label": "Telegram Chat-ID", "hint": "Ziel-Chat für Alarme (eigene ID oder Gruppen-ID).", "group": "Alarme"},
    "smtp_host": {"label": "SMTP-Host", "hint": "Optional – Mail-Alarm nur wenn gesetzt.", "group": "Alarme"},
    "smtp_port": {"label": "SMTP-Port", "hint": "", "group": "Alarme"},
    "smtp_user": {"label": "SMTP-User", "hint": "", "group": "Alarme"},
    "smtp_password": {"label": "SMTP-Passwort", "hint": "", "group": "Alarme"},
    "smtp_from": {"label": "SMTP-Absender", "hint": "", "group": "Alarme"},
    "alert_email": {"label": "Alarm-E-Mail", "hint": "Empfänger für Neuobjekt-/Preissenkungs-Mails.", "group": "Alarme"},
    "default_bundesland": {"label": "Bundesland (Default)", "hint": "Für Grunderwerbsteuer, wenn das Objekt kein Bundesland mitliefert.", "group": "Rendite"},
    "zins_pct": {"label": "Kreditzins %", "hint": "Nur relevant bei Kreditanteil > 0.", "group": "Rendite"},
    "tilgung_pct": {"label": "Tilgung %", "hint": "", "group": "Rendite"},
    "kreditanteil_pct": {"label": "Kreditanteil %", "hint": "0 = ohne Kredit (Cashflow = Mietüberschuss vor Tilgung).", "group": "Rendite"},
    "leerstand_pct": {"label": "Leerstand %", "hint": "Annahme auf die Jahreskaltmiete.", "group": "Rendite"},
    "instandhaltung_eur_m2_jahr": {"label": "Instandhaltung €/m²/Jahr", "hint": "", "group": "Rendite"},
    "verwaltung_eur_monat_je_objekt": {"label": "Verwaltung €/Monat", "hint": "Pauschale je Objekt.", "group": "Rendite"},
    "archive_queries_json": {"label": "Archiv-Suchen (JSON)", "hint": "Liste {query, plz} für den gestaffelten DE-Crawl, z. B. [{\"query\":\"Wohnung\",\"plz\":\"\"}].", "group": "Quellen"},
    "gone_miss_limit": {"label": "Gone-Schwelle", "hint": "So viele Poll-Durchläufe ohne Sichtung, bis ein Objekt als 'gone' gilt.", "group": "Poller"},
}

GROUP_ORDER = ["Betrieb", "Poller", "Quellen", "Alarme", "Rendite"]

_TRUE = ("1", "true", "ja", "yes", "on")
_FALSE = ("0", "false", "nein", "no", "off")


def _coerce(key: str, raw: Any) -> Any:
    default = DEFAULTS.get(key)
    if isinstance(raw, bool):
        return raw
    if key in BOOL_KEYS:
        if isinstance(raw, str):
            low = raw.strip().lower()
            if low in _TRUE:
                return 1
            if low in _FALSE:
                return 0
        try:
            return 1 if int(raw) else 0
        except (TypeError, ValueError):
            return default
    if key in INT_KEYS:
        try:
            return int(float(raw))
        except (TypeError, ValueError):
            return default
    if key in FLOAT_KEYS:
        try:
            return float(str(raw).replace(",", "."))
        except (TypeError, ValueError):
            return default
    return "" if raw is None else str(raw)


# Präfix IMMO_RADAR_ – Install-Skript schreibt die .env exakt so.
ENV_MAP = {f"IMMO_RADAR_{k.upper()}": k for k in DEFAULTS}


def load(db=None, env: dict[str, str] | None = None) -> dict[str, Any]:
    """Wirksame Konfiguration liefern (DB > Umgebung > Default)."""
    env = env if env is not None else dict(os.environ)
    result: dict[str, Any] = dict(DEFAULTS)
    for env_name, key in ENV_MAP.items():
        if env.get(env_name):
            result[key] = _coerce(key, env[env_name])
    if db is not None:
        try:
            rows = db.conn.execute("SELECT key, value FROM settings").fetchall()
        except Exception as exc:  # noqa: BLE001
            log.debug("settings nicht lesbar: %s", exc)
            rows = []
        for row in rows:
            key = row["key"]
            if key in DEFAULTS:
                result[key] = _coerce(key, row["value"])
    for k in ("import_poll_min", "agent_check_min", "archive_poll_min"):
        if result[k] < 1:
            result[k] = 1
    if result.get("cookie_mode") not in ("privat", "oeffentlich"):
        result["cookie_mode"] = "privat"
    return result


def public_view(settings: dict[str, Any]) -> dict[str, Any]:
    """Konfiguration für die Oberfläche – Geheimnisse maskiert."""
    out: dict[str, Any] = {}
    for key, value in settings.items():
        if key in SECRET_KEYS:
            secret = str(value or "")
            out[key] = {"is_set": bool(secret), "preview": _mask(secret)}
        else:
            out[key] = value
    return out


def _mask(secret: str) -> str:
    if not secret:
        return ""
    if len(secret) <= 8:
        return "*" * len(secret)
    return secret[:2] + "*" * (len(secret) - 6) + secret[-4:]


def save(db, values: dict[str, Any]) -> list[str]:
    """Werte speichern. Rückgabe: Liste der veränderten Schlüssel."""
    changed: list[str] = []
    with db.transaction() as con:
        for key, raw in values.items():
            if key not in DEFAULTS:
                continue
            if key in SECRET_KEYS and (raw is None or str(raw) == ""):
                continue
            if raw is None:
                continue
            text = str(raw)
            old = con.execute(
                "SELECT value FROM settings WHERE key=?", (key,)
            ).fetchone()
            old_value = old["value"] if old is not None else None
            if old_value is not None and str(old_value) == text:
                continue
            con.execute(
                """INSERT INTO settings(key, value, updated_at) VALUES(?,?,?)
                   ON CONFLICT(key) DO UPDATE SET
                     value=excluded.value, updated_at=excluded.updated_at""",
                (key, text, _now()),
            )
            changed.append(key)
    return changed


def _now() -> str:
    from .db import now_iso

    return now_iso()
