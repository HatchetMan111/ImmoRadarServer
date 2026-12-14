"""Benachrichtigungen: Telegram-Bot und SMTP-Mail (beide optional).

Nur ausgehende Verbindungen – die App braucht keine eingehenden Ports.
Ohne konfigurierten Kanal werden Ereignisse trotzdem in der alerts-Tabelle
gespeichert und in der Oberfläche gezeigt.
"""

from __future__ import annotations

import json
import logging
import smtplib
import urllib.request
from email.message import EmailMessage
from typing import Any

log = logging.getLogger("immo_radar.notify")


def send_telegram(settings: dict[str, Any], text: str) -> bool:
    token = settings.get("telegram_bot_token") or ""
    chat = settings.get("telegram_chat_id") or ""
    if not token or not chat:
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    body = json.dumps({"chat_id": chat, "text": text, "disable_web_page_preview": True}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310
            return resp.status == 200
    except Exception as exc:  # noqa: BLE001
        log.warning("Telegram-Alarm fehlgeschlagen: %s", exc)
        return False


def send_email(settings: dict[str, Any], betreff: str, text: str) -> bool:
    host = settings.get("smtp_host") or ""
    to = settings.get("alert_email") or ""
    sender = settings.get("smtp_from") or settings.get("smtp_user") or ""
    if not host or not to:
        return False
    msg = EmailMessage()
    msg["Subject"] = betreff
    msg["From"] = sender
    msg["To"] = to
    msg.set_content(text)
    try:
        with smtplib.SMTP(host, int(settings.get("smtp_port") or 587), timeout=30) as smtp:
            smtp.starttls()
            user = settings.get("smtp_user") or ""
            pw = settings.get("smtp_password") or ""
            if user:
                smtp.login(user, pw)
            smtp.send_message(msg)
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("E-Mail-Alarm fehlgeschlagen: %s", exc)
        return False


def format_event(kind: str, listing: dict[str, Any], detail: str = "") -> str:
    titel = listing.get("titel") or "Objekt"
    ort = " ".join(x for x in (listing.get("plz"), listing.get("ort")) if x)
    preis = listing.get("preis")
    preis_txt = f"{float(preis):,.0f} €".replace(",", ".") if preis else "Preis auf Anfrage"
    basis = f"{titel}\n{ort} · {preis_txt}"
    if kind == "preissenkung":
        return f"📉 Preissenkung\n{basis}\n{detail}"
    if kind == "gone":
        return f"🏁 Nicht mehr inseriert\n{basis}"
    if kind == "adapter":
        return f"⚠️ Adapter-Problem\n{detail}"
    return f"🏠 Neues Objekt\n{basis}" + (f"\n{detail}" if detail else "")


def notify(db, settings: dict[str, Any], kind: str, listing: dict[str, Any],
           detail: str = "", listing_id: int | None = None,
           agent_id: int | None = None) -> dict[str, bool]:
    """Ereignis ablegen + über konfigurierte Kanäle versenden.
    Rückgabe: {'telegram': bool, 'email': bool} (False = nicht konfiguriert/fehlgeschlagen)."""
    from .db import now_iso

    text = format_event(kind, listing, detail)
    sent: dict[str, bool] = {}
    sent["telegram"] = send_telegram(settings, text)
    sent["email"] = send_email(settings, f"[ImmoRadar] {text.splitlines()[0]}", text)
    with db.transaction() as con:
        con.execute(
            "INSERT INTO alerts(agent_id, listing_id, kind, detail, sent_at, created_at)"
            " VALUES(?,?,?,?,?,?)",
            (agent_id, listing_id, kind, detail or text.split("\n", 1)[-1],
             now_iso() if (sent["telegram"] or sent["email"]) else None, now_iso()),
        )
    return sent
