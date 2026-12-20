import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

from tools.ngo_tools import (
    APPROVED_PATH,
    BASE_DIR,
    load_ngos,
    record_ngo_confirmation,
    update_ngo_checkin,
)

WHATSAPP_LOG_PATH = BASE_DIR / "data" / "whatsapp_log.json"
DEFAULT_SANDBOX_FROM = "whatsapp:+14155238886"


def get_twilio_config() -> dict[str, Any]:
    account_sid = os.getenv("TWILIO_ACCOUNT_SID", "").strip()
    auth_token = os.getenv("TWILIO_AUTH_TOKEN", "").strip()
    from_number = os.getenv("TWILIO_WHATSAPP_FROM", DEFAULT_SANDBOX_FROM).strip() or DEFAULT_SANDBOX_FROM
    test_recipient = os.getenv("TWILIO_TEST_RECIPIENT", "").strip()
    content_sid = os.getenv("TWILIO_CONTENT_SID", "").strip()
    configured = bool(account_sid and auth_token)
    return {
        "configured": configured,
        "account_sid": account_sid,
        "auth_token": auth_token,
        "from_number": format_whatsapp_address(from_number),
        "test_recipient": test_recipient,
        "content_sid": content_sid,
    }


def is_placeholder_number(phone: str) -> bool:
    digits = re.sub(r"\D", "", phone or "")
    if not digits:
        return True
    # Block synthetic demo numbers like +91-00000-00101
    return "00000" in digits or len(digits) < 10


def normalize_e164(phone: str) -> str:
    cleaned = (phone or "").strip()
    if cleaned.lower().startswith("whatsapp:"):
        cleaned = cleaned[9:].strip()
    has_plus = cleaned.startswith("+")
    digits = re.sub(r"\D", "", cleaned)
    if not digits:
        return ""
    if has_plus:
        return f"+{digits}"
    # Default 10-digit Indian mobile numbers to +91
    if len(digits) == 10:
        return f"+91{digits}"
    return f"+{digits}"


def format_whatsapp_address(phone: str) -> str:
    e164 = normalize_e164(phone)
    return f"whatsapp:{e164}" if e164 else ""


def load_whatsapp_log() -> list[dict[str, Any]]:
    if not WHATSAPP_LOG_PATH.exists():
        return []
    try:
        raw = WHATSAPP_LOG_PATH.read_text(encoding="utf-8").strip()
        if not raw:
            return []
        data = json.loads(raw)
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _append_whatsapp_log(entry: dict[str, Any]) -> None:
    log = load_whatsapp_log()
    entry["timestamp"] = datetime.now().isoformat(timespec="seconds")
    log.append(entry)
    # Keep last 50 entries
    WHATSAPP_LOG_PATH.write_text(
        json.dumps(log[-50:], indent=2, ensure_ascii=False), encoding="utf-8"
    )


def _sanitize_template_var(value: str, max_len: int = 120) -> str:
    # WhatsApp Content API rejects newlines, tabs, or >4 consecutive spaces in template variables.
    cleaned = re.sub(r"\s+", " ", str(value or "")).strip()
    return cleaned[:max_len] or "FoodLoop Pune"


def _build_default_content_variables(body: str, context_label: str) -> dict[str, str]:
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in (body or "").splitlines() if ln.strip()]
    var1 = _sanitize_template_var(lines[0] if lines else f"FoodLoop AI ({context_label})")
    var2 = _sanitize_template_var(
        lines[1] if len(lines) > 1 else datetime.now().strftime("%d %b %I:%M %p")
    )
    return {"1": var1, "2": var2}


def send_whatsapp_message(
    to_number: str,
    body: str,
    context_label: str = "dispatch_handoff",
    plan_id: str | None = None,
    ngo_id: str | None = None,
    content_sid: str | None = None,
    content_variables: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Send a real WhatsApp message via Twilio WhatsApp Sandbox REST API.

    Supports both freeform `Body` messages and Twilio Content API templates
    (`ContentSid` + `ContentVariables`, required on newer Twilio Trial accounts).
    """
    cfg = get_twilio_config()
    if not cfg["configured"]:
        return {
            "ok": False,
            "error": (
                "Twilio credentials are not configured yet. Add TWILIO_ACCOUNT_SID and "
                "TWILIO_AUTH_TOKEN to your .env file."
            ),
        }

    if is_placeholder_number(to_number):
        return {
            "ok": False,
            "error": (
                f"Blocked sending to synthetic placeholder number '{to_number}'. "
                "Enter your own real WhatsApp number joined to Twilio Sandbox (e.g. +9198xxxxxxxx)."
            ),
        }

    to_addr = format_whatsapp_address(to_number)
    if not to_addr:
        return {"ok": False, "error": "Invalid recipient phone number."}

    url = f"https://api.twilio.com/2010-04-01/Accounts/{cfg['account_sid']}/Messages.json"
    effective_content_sid = (content_sid or cfg.get("content_sid") or "").strip()

    if effective_content_sid:
        raw_vars = (
            content_variables
            if isinstance(content_variables, dict) and content_variables
            else _build_default_content_variables(body, context_label)
        )
        sanitized_vars = {
            str(k): _sanitize_template_var(v) for k, v in raw_vars.items()
        }
        payload: dict[str, str] = {
            "From": cfg["from_number"],
            "To": to_addr,
            "ContentSid": effective_content_sid,
            "ContentVariables": json.dumps(sanitized_vars, ensure_ascii=False),
        }
        log_preview = f"[Template {effective_content_sid}] " + " | ".join(
            f"{k}={v}" for k, v in sanitized_vars.items()
        )
    else:
        payload = {
            "From": cfg["from_number"],
            "To": to_addr,
            "Body": body.strip(),
        }
        log_preview = body.strip()

    try:
        resp = requests.post(
            url,
            data=payload,
            auth=(cfg["account_sid"], cfg["auth_token"]),
            timeout=15,
        )
        try:
            resp_json = resp.json()
        except ValueError:
            resp_json = {"raw": resp.text[:300]}

        if 200 <= resp.status_code < 300:
            sid = resp_json.get("sid", "")
            status = resp_json.get("status", "queued")
            _append_whatsapp_log(
                {
                    "direction": "OUTBOUND",
                    "channel": "twilio_whatsapp_sandbox",
                    "to": to_addr,
                    "from": cfg["from_number"],
                    "sid": sid,
                    "status": status,
                    "context": context_label,
                    "plan_id": plan_id,
                    "ngo_id": ngo_id,
                    "preview": log_preview[:140],
                }
            )
            return {
                "ok": True,
                "sid": sid,
                "status": status,
                "to": to_addr,
            }

        err_msg = resp_json.get("message") or f"Twilio HTTP {resp.status_code}"
        if "contentsid" in str(err_msg).lower() and not effective_content_sid:
            err_msg = (
                f"{err_msg}. Paste your Twilio Template ContentSid (HX...) into the sidebar "
                "or set TWILIO_CONTENT_SID=HX... in .env."
            )
        _append_whatsapp_log(
            {
                "direction": "OUTBOUND",
                "channel": "twilio_whatsapp_sandbox",
                "to": to_addr,
                "from": cfg["from_number"],
                "sid": "",
                "status": f"ERROR ({resp.status_code})",
                "context": context_label,
                "plan_id": plan_id,
                "ngo_id": ngo_id,
                "preview": str(err_msg)[:140],
            }
        )
        return {"ok": False, "error": f"Twilio error ({resp.status_code}): {err_msg}"}
    except requests.RequestException as exc:
        return {"ok": False, "error": f"Network error contacting Twilio API: {exc}"}


def build_daily_checkin_prompt(ngo: dict[str, Any], language_mode: str = "English") -> str:
    name = ngo.get("name", "NGO Partner")
    cap = ngo.get("remaining_capacity_meals", 0)
    close_hr = ngo.get("open_until_hour", 22)
    ngo_id = ngo.get("id", "")

    if language_mode == "Hindi (हिन्दी)":
        return (
            f"नमस्ते {name},\n"
            "FoodLoop AI पुणे से दैनिक क्षमता जांच:\n"
            f"वर्तमान स्थिति: {cap} मील | खुलने का समय: {close_hr:02d}:00 बजे तक\n\n"
            "कृपया आज की क्षमता अपडेट करने के लिए रिप्लाई करें:\n"
            f"• `CAP 100` (या अपनी संख्या, जैसे `CAP 80 {ngo_id}`)\n"
            "• `CLOSED` (यदि आज बंद / पूर्ण है)\n"
            "• पिकअप की पुष्टि के लिए `CONFIRMED` या `UNAVAILABLE` लिखें।"
        )

    if language_mode == "Marathi (मराठी)":
        return (
            f"नमस्कार {name},\n"
            "FoodLoop AI पुणे कडून दैनिक क्षमता तपासणी:\n"
            f"सध्याची स्थिती: {cap} जेवण | वेळ: {close_hr:02d}:00 वाजेपर्यंत\n\n"
            "आजची क्षमता अपडेट करण्यासाठी कृपया रिप्लाय करा:\n"
            f"• `CAP 100` (किंवा तुमची संख्या, उदा. `CAP 80 {ngo_id}`)\n"
            "• `CLOSED` (आज बंद / पूर्ण असल्यास)\n"
            "• पिकअपसाठी `CONFIRMED` किंवा `UNAVAILABLE` रिप्लाय करा."
        )

    return (
        f"Hello {name},\n"
        "Daily capacity check-in from FoodLoop AI Pune:\n"
        f"Current status: {cap} meals capacity | Open until {close_hr:02d}:00\n\n"
        "Reply with one of these quick commands:\n"
        f"• CAP 100 (updates tonight's meal capacity; optional NGO ID: CAP 100 {ngo_id})\n"
        "• CLOSED (marks NGO closed tonight)\n"
        "• CONFIRMED or UNAVAILABLE (for any pending surplus pickup)"
    )


def _find_latest_awaiting_dispatch(ngo_id_hint: str | None = None) -> tuple[str, str] | None:
    if not APPROVED_PATH.exists():
        return None
    try:
        raw = APPROVED_PATH.read_text(encoding="utf-8").strip()
        plans: list[dict[str, Any]] = json.loads(raw) if raw else []
    except (OSError, json.JSONDecodeError):
        return None

    for plan in reversed(plans):
        confs = plan.get("ngo_confirmations")
        if not isinstance(confs, dict):
            continue
        if ngo_id_hint and ngo_id_hint in confs:
            if confs[ngo_id_hint].get("status") == "AWAITING_REPLY":
                return plan.get("plan_id", ""), ngo_id_hint
        for nid, entry in confs.items():
            if entry.get("status") == "AWAITING_REPLY":
                return plan.get("plan_id", ""), nid
    return None


def _resolve_ngo_for_inbound(from_number: str, body: str) -> str:
    # 1. Explicit NGO ID mentioned in message (e.g., "CAP 80 ngo-pune-02")
    match = re.search(r"(ngo-pune-\d+)", body.lower())
    if match:
        return match.group(1)

    # 2. Match sender phone against NGO directory
    sender_e164 = normalize_e164(from_number)
    ngos = load_ngos()
    for ngo in ngos:
        if normalize_e164(ngo.get("contact_whatsapp_demo", "")) == sender_e164:
            return ngo["id"]

    # 3. Fallback for single-phone Twilio Sandbox demo: use latest awaiting NGO or first NGO
    latest = _find_latest_awaiting_dispatch()
    if latest:
        return latest[1]
    return ngos[0]["id"] if ngos else "ngo-pune-01"


def handle_inbound_whatsapp_reply(from_number: str, body: str) -> str:
    """Process a real inbound WhatsApp reply from Twilio webhook and return reply text."""
    text = (body or "").strip()
    upper = text.upper()
    ngo_id = _resolve_ngo_for_inbound(from_number, text)

    _append_whatsapp_log(
        {
            "direction": "INBOUND",
            "channel": "twilio_whatsapp_webhook",
            "to": get_twilio_config()["from_number"],
            "from": from_number,
            "sid": "",
            "status": "RECEIVED",
            "context": "inbound_reply",
            "ngo_id": ngo_id,
            "preview": text[:140],
        }
    )

    # 1. Two-way dispatch confirmation: CONFIRMED / YES
    if re.search(r"\b(CONFIRMED|CONFIRM|YES|OK)\b", upper) or any(
        w in text for w in ("कन्फर्म", "हो", "निश्चित")
    ):
        target = _find_latest_awaiting_dispatch(ngo_id_hint=ngo_id)
        if not target:
            return (
                "FoodLoop AI: No pending dispatch is awaiting confirmation right now. "
                "Reply 'CAP 100' to update tonight's capacity or 'CLOSED' to close for tonight."
            )
        plan_id, target_ngo_id = target
        res = record_ngo_confirmation(plan_id, target_ngo_id, confirmed=True)
        if res.get("updated"):
            return (
                f"✅ Confirmed! {res['ngo_name']} is locked in for dispatch {plan_id}. "
                f"Overall status: {res['overall_status']}. Thank you for rescuing surplus food in Pune!"
            )
        return f"FoodLoop AI: {res.get('error', 'Could not record confirmation.')}"

    # 2. Two-way dispatch decline + auto capacity refund: UNAVAILABLE / DECLINE / NO
    if re.search(r"\b(UNAVAILABLE|DECLINE|DECLINED|CANCEL|NO)\b", upper):
        target = _find_latest_awaiting_dispatch(ngo_id_hint=ngo_id)
        if not target:
            return "FoodLoop AI: No pending dispatch found to decline."
        plan_id, target_ngo_id = target
        res = record_ngo_confirmation(plan_id, target_ngo_id, confirmed=False)
        if res.get("updated"):
            return (
                f"❌ Noted — {res['ngo_name']} marked UNAVAILABLE for {plan_id}. "
                f"{res['refunded_meals']} reserved meals have been automatically refunded to live capacity."
            )
        return f"FoodLoop AI: {res.get('error', 'Could not record decline.')}"

    # 3. Daily Check-In: CLOSED / FULL
    if re.search(r"\b(CLOSED|CLOSE|FULL)\b", upper):
        updated = update_ngo_checkin(ngo_id, remaining_capacity_meals=0, is_open_today=False)
        if updated:
            return (
                f"🚫 Updated: {updated['name']} is marked CLOSED tonight (0 meals). "
                "FoodLoop AI will pause dispatches until your next check-in."
            )
        return "FoodLoop AI: Could not locate your NGO profile."

    # 4. Daily Check-In: CAP <number> [UNTIL <hour>] or bare number
    cap_match = re.search(r"\b(?:CAP|MEALS|CAPACITY)?\s*(\d{1,3})\b", upper)
    if cap_match:
        new_cap = int(cap_match.group(1))
        until_match = re.search(r"\bUNTIL\s*(\d{1,2})\b", upper)
        new_hour = int(until_match.group(1)) if until_match else None
        updated = update_ngo_checkin(
            ngo_id,
            remaining_capacity_meals=new_cap,
            open_until_hour=new_hour,
            is_open_today=new_cap > 0,
        )
        if updated:
            return (
                f"✅ Daily Check-In Saved for {updated['name']}!\n"
                f"Live Capacity: {updated['remaining_capacity_meals']} meals | "
                f"Open Until: {updated['open_until_hour']:02d}:00"
            )

    return (
        "FoodLoop AI Pune Commands:\n"
        "• CONFIRMED — confirm latest surplus pickup\n"
        "• UNAVAILABLE — decline & auto-refund reserved capacity\n"
        "• CAP 100 — set tonight's meal capacity to 100\n"
        "• CLOSED — mark shelter closed tonight"
    )
