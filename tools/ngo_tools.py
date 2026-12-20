import json
import math
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
NGO_PATH = BASE_DIR / "data" / "ngos.json"
APPROVED_PATH = BASE_DIR / "data" / "approved_plans.json"
NGO_STATE_PATH = BASE_DIR / "data" / "live_ngo_state.json"
LIVE_CAPACITIES_PATH = BASE_DIR / "data" / "live_capacities.json"
QUEUE_PATH = BASE_DIR / "data" / "pending_queue.json"

ALL_FOOD_CATEGORIES = [
    "cooked_meals",
    "veg",
    "non_veg",
    "packaged",
    "grains",
    "bakery",
    "sweets",
]

LOCALITY_COORDS = {
    "Hinjewadi": (18.5912, 73.7389),
    "Baner": (18.5590, 73.7868),
    "Kothrud": (18.5074, 73.8077),
    "Shivajinagar": (18.5308, 73.8475),
    "Koregaon Park": (18.5362, 73.8940),
    "Viman Nagar": (18.5679, 73.9143),
    "Hadapsar": (18.5089, 73.9260),
    "Wakad": (18.5987, 73.7629),
    "Pimpri": (18.6298, 73.7997),
}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.asin(math.sqrt(a)), 2)


def _load_seed_ngos() -> list[dict[str, Any]]:
    payload = json.loads(NGO_PATH.read_text(encoding="utf-8"))
    return payload["ngos"]


def _default_confirmed_timestamp() -> str:
    return datetime.now().replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")


def _load_ngo_state() -> dict[str, Any]:
    default_state: dict[str, Any] = {"overrides": {}, "custom_ngos": []}
    if NGO_STATE_PATH.exists():
        try:
            raw = NGO_STATE_PATH.read_text(encoding="utf-8").strip()
            if raw:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    overrides = parsed.get("overrides", {})
                    custom_ngos = parsed.get("custom_ngos", [])
                    return {
                        "overrides": overrides if isinstance(overrides, dict) else {},
                        "custom_ngos": custom_ngos if isinstance(custom_ngos, list) else [],
                    }
        except (OSError, json.JSONDecodeError):
            pass

    # Backward-compatible migration if legacy live_capacities.json exists
    if LIVE_CAPACITIES_PATH.exists():
        try:
            raw_caps = LIVE_CAPACITIES_PATH.read_text(encoding="utf-8").strip()
            if raw_caps:
                caps = json.loads(raw_caps)
                if isinstance(caps, dict):
                    for ngo_id, cap in caps.items():
                        default_state["overrides"][ngo_id] = {
                            "remaining_capacity_meals": max(0, int(cap))
                        }
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            pass
    return default_state


def _save_ngo_state(state: dict[str, Any]) -> None:
    NGO_STATE_PATH.write_text(
        json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def is_capacity_stale(ngo: dict[str, Any], max_age_hours: int = 24) -> bool:
    ts = ngo.get("last_confirmed_at")
    if not ts:
        return True
    try:
        confirmed_dt = datetime.fromisoformat(str(ts))
        return (datetime.now() - confirmed_dt) > timedelta(hours=max_age_hours)
    except ValueError:
        return True


def load_live_capacities() -> dict[str, int]:
    return {n["id"]: int(n["remaining_capacity_meals"]) for n in load_ngos()}


def reset_live_capacities(keep_custom_ngos: bool = False) -> list[dict[str, Any]]:
    state = _load_ngo_state() if keep_custom_ngos else {"overrides": {}, "custom_ngos": []}
    state["overrides"] = {}
    if not keep_custom_ngos:
        state["custom_ngos"] = []
    _save_ngo_state(state)
    if LIVE_CAPACITIES_PATH.exists():
        try:
            LIVE_CAPACITIES_PATH.unlink()
        except OSError:
            pass
    return load_ngos()


def load_ngos() -> list[dict[str, Any]]:
    seed_ngos = _load_seed_ngos()
    state = _load_ngo_state()
    overrides = state.get("overrides", {})
    custom_ngos = state.get("custom_ngos", [])
    default_ts = _default_confirmed_timestamp()

    combined: list[dict[str, Any]] = []
    for idx, ngo in enumerate(seed_ngos, start=1):
        copy = dict(ngo)
        copy["base_capacity_meals"] = int(ngo["remaining_capacity_meals"])
        copy["verified"] = bool(ngo.get("verified", True))
        copy["is_open_today"] = bool(ngo.get("is_open_today", True))
        copy["registration_id"] = ngo.get("registration_id", f"MH-PUNE-DEMO-{idx:02d}")
        copy["last_confirmed_at"] = ngo.get("last_confirmed_at", default_ts)
        copy["is_custom"] = False

        ov = overrides.get(ngo["id"], {})
        if isinstance(ov, dict):
            if "remaining_capacity_meals" in ov:
                copy["remaining_capacity_meals"] = max(0, int(ov["remaining_capacity_meals"]))
            if "open_until_hour" in ov:
                copy["open_until_hour"] = int(ov["open_until_hour"])
            if "is_open_today" in ov:
                copy["is_open_today"] = bool(ov["is_open_today"])
            if "verified" in ov:
                copy["verified"] = bool(ov["verified"])
            if "last_confirmed_at" in ov:
                copy["last_confirmed_at"] = ov["last_confirmed_at"]
            if "kyc_reviewed_at" in ov:
                copy["kyc_reviewed_at"] = ov["kyc_reviewed_at"]

        copy["capacity_stale"] = is_capacity_stale(copy)
        combined.append(copy)

    for custom in custom_ngos:
        if not isinstance(custom, dict) or not custom.get("id"):
            continue
        copy = dict(custom)
        copy["base_capacity_meals"] = int(
            custom.get("base_capacity_meals", custom.get("remaining_capacity_meals", 50))
        )
        copy["remaining_capacity_meals"] = max(0, int(custom.get("remaining_capacity_meals", 50)))
        copy["verified"] = bool(custom.get("verified", False))
        copy["is_open_today"] = bool(custom.get("is_open_today", True))
        copy["is_custom"] = True

        ov = overrides.get(copy["id"], {})
        if isinstance(ov, dict):
            if "remaining_capacity_meals" in ov:
                copy["remaining_capacity_meals"] = max(0, int(ov["remaining_capacity_meals"]))
            if "open_until_hour" in ov:
                copy["open_until_hour"] = int(ov["open_until_hour"])
            if "is_open_today" in ov:
                copy["is_open_today"] = bool(ov["is_open_today"])
            if "verified" in ov:
                copy["verified"] = bool(ov["verified"])
            if "last_confirmed_at" in ov:
                copy["last_confirmed_at"] = ov["last_confirmed_at"]
            if "kyc_reviewed_at" in ov:
                copy["kyc_reviewed_at"] = ov["kyc_reviewed_at"]

        copy["capacity_stale"] = is_capacity_stale(copy)
        combined.append(copy)

    return combined


def update_ngo_checkin(
    ngo_id: str,
    remaining_capacity_meals: int | None = None,
    open_until_hour: int | None = None,
    is_open_today: bool | None = None,
    verified: bool | None = None,
    mark_stale: bool = False,
) -> dict[str, Any] | None:
    """Simulate a daily NGO WhatsApp/portal check-in or admin verification update."""
    all_ngos = {n["id"]: n for n in load_ngos()}
    if ngo_id not in all_ngos:
        return None

    state = _load_ngo_state()
    ov = dict(state["overrides"].get(ngo_id, {}))
    if remaining_capacity_meals is not None:
        ov["remaining_capacity_meals"] = max(0, int(remaining_capacity_meals))
    if open_until_hour is not None:
        ov["open_until_hour"] = max(0, min(23, int(open_until_hour)))
    if is_open_today is not None:
        ov["is_open_today"] = bool(is_open_today)
    if verified is not None:
        ov["verified"] = bool(verified)

    if mark_stale:
        ov["last_confirmed_at"] = (datetime.now() - timedelta(hours=36)).isoformat(
            timespec="seconds"
        )
    else:
        ov["last_confirmed_at"] = datetime.now().isoformat(timespec="seconds")

    state["overrides"][ngo_id] = ov
    _save_ngo_state(state)
    return next((n for n in load_ngos() if n["id"] == ngo_id), None)


def onboard_ngo_partner(
    name: str,
    locality: str,
    capacity_meals: int,
    accepted_types: list[str],
    open_until_hour: int = 22,
    verified: bool = False,
    registration_id: str = "",
    contact_whatsapp_demo: str = "",
    contact_person: str = "",
) -> dict[str, Any]:
    """Onboard / register a new Pune NGO or shelter partner into live demo state."""
    existing = load_ngos()
    nums = []
    for n in existing:
        nid = str(n.get("id", ""))
        if nid.startswith("ngo-pune-") and nid.split("-")[-1].isdigit():
            nums.append(int(nid.split("-")[-1]))
    next_num = (max(nums) + 1) if nums else 8
    ngo_id = f"ngo-pune-{next_num:02d}"

    base_lat, base_lng = LOCALITY_COORDS.get(locality, (18.5204, 73.8567))
    # Tiny deterministic offset if another NGO already sits in the exact same locality
    same_loc_count = sum(1 for n in existing if n.get("locality") == locality)
    lat = round(base_lat + (same_loc_count * 0.0022), 4)
    lng = round(base_lng + (same_loc_count * 0.0022), 4)

    clean_types = [t for t in accepted_types if t] or ["cooked_meals", "veg"]
    display_name = name.strip()
    if "(Demo)" not in display_name:
        display_name = f"{display_name} (Demo)"

    now_iso = datetime.now().isoformat(timespec="seconds")
    new_ngo = {
        "id": ngo_id,
        "name": display_name,
        "locality": locality,
        "lat": lat,
        "lng": lng,
        "base_capacity_meals": max(1, int(capacity_meals)),
        "remaining_capacity_meals": max(1, int(capacity_meals)),
        "accepted_types": clean_types,
        "open_until_hour": max(0, min(23, int(open_until_hour))),
        "contact_whatsapp_demo": contact_whatsapp_demo.strip() or f"+91-00000-00{next_num:03d}",
        "contact_person": contact_person.strip() or "Shelter Coordinator",
        "registration_id": registration_id.strip() or f"MH-PUNE-DEMO-{next_num:02d}",
        "verified": bool(verified),
        "is_open_today": True,
        "submitted_at": now_iso,
        "last_confirmed_at": now_iso,
    }

    state = _load_ngo_state()
    state["custom_ngos"].append(new_ngo)
    _save_ngo_state(state)
    return next((n for n in load_ngos() if n["id"] == ngo_id), new_ngo)


def approve_ngo_kyc(ngo_id: str) -> dict[str, Any] | None:
    """Admin action: approve an NGO's KYC verification so it can receive dispatches."""
    all_ngos = {n["id"]: n for n in load_ngos()}
    if ngo_id not in all_ngos:
        return None

    now_iso = datetime.now().isoformat(timespec="seconds")
    state = _load_ngo_state()
    ov = dict(state["overrides"].get(ngo_id, {}))
    ov["verified"] = True
    ov["kyc_reviewed_at"] = now_iso
    ov["last_confirmed_at"] = now_iso
    state["overrides"][ngo_id] = ov
    _save_ngo_state(state)
    return next((n for n in load_ngos() if n["id"] == ngo_id), None)


def reject_or_revoke_ngo_kyc(
    ngo_id: str,
    remove_if_custom: bool = True,
) -> dict[str, Any]:
    """Admin action: reject a pending custom NGO (removing it) or revoke KYC verification."""
    all_ngos = {n["id"]: n for n in load_ngos()}
    target = all_ngos.get(ngo_id)
    if not target:
        return {"ok": False, "error": f"Unknown NGO ID '{ngo_id}'."}

    state = _load_ngo_state()
    is_custom = any(
        isinstance(c, dict) and c.get("id") == ngo_id for c in state.get("custom_ngos", [])
    )

    if remove_if_custom and is_custom:
        state["custom_ngos"] = [
            c for c in state.get("custom_ngos", []) if not (isinstance(c, dict) and c.get("id") == ngo_id)
        ]
        state["overrides"].pop(ngo_id, None)
        _save_ngo_state(state)
        return {
            "ok": True,
            "action": "removed",
            "ngo_id": ngo_id,
            "ngo_name": target["name"],
        }

    now_iso = datetime.now().isoformat(timespec="seconds")
    ov = dict(state["overrides"].get(ngo_id, {}))
    ov["verified"] = False
    ov["kyc_reviewed_at"] = now_iso
    state["overrides"][ngo_id] = ov
    _save_ngo_state(state)
    return {
        "ok": True,
        "action": "revoked",
        "ngo_id": ngo_id,
        "ngo_name": target["name"],
    }


def validate_allocations(
    pickup_locality: str,
    meals_count: int,
    food_category: str,
    allocations: list[dict[str, Any]],
    current_hour: int | None = None,
) -> dict[str, Any]:
    ngos_by_id = {n["id"]: n for n in load_ngos()}
    pickup_lat, pickup_lng = LOCALITY_COORDS.get(pickup_locality, (18.5204, 73.8567))
    hour = datetime.now().hour if current_hour is None else current_hour

    issues: list[str] = []
    warnings: list[str] = []
    verified_rows: list[dict[str, Any]] = []
    total_allocated = 0
    seen_ids: set[str] = set()

    for item in allocations:
        ngo_id = item.get("ngo_id", "")
        proposed = int(item.get("meals_allocated", 0))
        ngo = ngos_by_id.get(ngo_id)

        if not ngo:
            issues.append(f"Unknown NGO ID '{ngo_id}' rejected by Python validator.")
            continue
        if ngo_id in seen_ids:
            issues.append(f"Duplicate NGO allocation for '{ngo['name']}' rejected.")
            continue
        seen_ids.add(ngo_id)

        if not ngo.get("verified", True):
            issues.append(
                f"{ngo['name']}: blocked by KYC guardrail (not yet admin-verified)."
            )
            continue
        if not ngo.get("is_open_today", True):
            issues.append(
                f"{ngo['name']}: marked CLOSED tonight via daily NGO check-in."
            )
            continue
        if food_category and food_category not in ngo.get("accepted_types", []):
            accepted_str = ", ".join(ngo.get("accepted_types", []))
            issues.append(
                f"{ngo['name']}: does not accept '{food_category}' food "
                f"(accepts: {accepted_str})."
            )
            continue
        if proposed <= 0:
            issues.append(f"Non-positive meal allocation for '{ngo['name']}' rejected.")
            continue
        if proposed > ngo["remaining_capacity_meals"]:
            issues.append(
                f"{ngo['name']}: requested {proposed} meals exceeds live remaining capacity "
                f"({ngo['remaining_capacity_meals']})."
            )
            continue
        if hour > ngo["open_until_hour"]:
            issues.append(
                f"{ngo['name']}: closed at hour {hour} (open until {ngo['open_until_hour']}:00)."
            )
            continue

        if ngo.get("capacity_stale", False):
            warnings.append(
                f"{ngo['name']}: capacity not confirmed in the last 24h — coordinator should verify via phone/WhatsApp before dispatch."
            )

        dist_km = haversine_km(pickup_lat, pickup_lng, ngo["lat"], ngo["lng"])
        total_allocated += proposed
        verified_rows.append(
            {
                "ngo_id": ngo_id,
                "ngo_name": ngo["name"],
                "locality": ngo["locality"],
                "lat": ngo["lat"],
                "lng": ngo["lng"],
                "meals_allocated": proposed,
                "remaining_capacity_meals": ngo["remaining_capacity_meals"],
                "distance_km": dist_km,
                "contact_whatsapp_demo": ngo["contact_whatsapp_demo"],
                "rationale": item.get("rationale", ""),
            }
        )

    if total_allocated > meals_count:
        issues.append(
            f"Total allocated ({total_allocated}) exceeds available surplus ({meals_count})."
        )

    unallocated_meals = max(0, meals_count - total_allocated)
    co2_saved_kg = round(total_allocated * 2.5, 1)

    return {
        "valid": len(issues) == 0 and total_allocated > 0,
        "issues": issues,
        "warnings": warnings,
        "pickup_coords": {"lat": pickup_lat, "lng": pickup_lng},
        "total_allocated": total_allocated,
        "unallocated_meals": unallocated_meals,
        "co2_saved_kg": co2_saved_kg,
        "allocations": verified_rows,
    }


def check_live_capacity_conflicts(
    validation: dict[str, Any],
    food_category: str | None = None,
) -> list[str]:
    """Compare a previously validated plan against current live NGO state."""
    ngos_by_id = {n["id"]: n for n in load_ngos()}
    conflicts: list[str] = []
    for alloc in validation.get("allocations", []):
        ngo_id = alloc.get("ngo_id", "")
        requested = int(alloc.get("meals_allocated", 0))
        ngo = ngos_by_id.get(ngo_id)
        if not ngo:
            conflicts.append(f"NGO '{ngo_id}' is no longer available.")
            continue
        if not ngo.get("verified", True):
            conflicts.append(f"{ngo['name']} is currently unverified (KYC pending).")
            continue
        if not ngo.get("is_open_today", True):
            conflicts.append(f"{ngo['name']} was marked CLOSED tonight after this plan was generated.")
            continue
        if food_category and food_category not in ngo.get("accepted_types", []):
            conflicts.append(f"{ngo['name']} does not accept '{food_category}'.")
            continue
        live_cap = int(ngo["remaining_capacity_meals"])
        if requested > live_cap:
            conflicts.append(
                f"{ngo['name']} now has only {live_cap} meals remaining (plan requires {requested}). "
                "Live capacity changed since this plan was generated."
            )
    return conflicts


def save_approved_plan(
    record: dict[str, Any],
    initial_status: str = "APPROVED_BY_HUMAN",
) -> dict[str, Any]:
    existing: list[dict[str, Any]] = []
    if APPROVED_PATH.exists():
        raw = APPROVED_PATH.read_text(encoding="utf-8").strip()
        if raw:
            existing = json.loads(raw)

    existing_nums = []
    for item in existing:
        pid = str(item.get("plan_id", ""))
        if pid.startswith("DSP-") and pid[4:].isdigit():
            existing_nums.append(int(pid[4:]))
    next_num = (max(existing_nums) + 1) if existing_nums else (len(existing) + 1)

    saved_record = dict(record)
    saved_record.setdefault("plan_id", f"DSP-{next_num:03d}")
    saved_record["approved_at"] = datetime.now().isoformat(timespec="seconds")
    saved_record["status"] = initial_status
    saved_record["human_approved"] = True
    existing.append(saved_record)
    APPROVED_PATH.write_text(
        json.dumps(existing, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return saved_record


def approve_plan_and_deduct_capacity(
    record: dict[str, Any],
    meals_count: int,
    food_category: str,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Re-validate against live NGO state right at approval time, deduct capacity, and await NGO reply."""
    ctx = record.get("context", {})
    pickup_locality = ctx.get("pickup_locality", "Hinjewadi")
    prior_allocations = record.get("validation", {}).get("allocations", [])

    live_validation = validate_allocations(
        pickup_locality=pickup_locality,
        meals_count=max(
            int(meals_count),
            sum(int(a.get("meals_allocated", 0)) for a in prior_allocations),
        ),
        food_category=food_category,
        allocations=[
            {
                "ngo_id": a["ngo_id"],
                "meals_allocated": a["meals_allocated"],
                "rationale": a.get("rationale", ""),
            }
            for a in prior_allocations
        ],
    )

    if not live_validation["valid"]:
        return {
            "approved": False,
            "validation": live_validation,
            "saved_path": None,
            "plan_id": None,
        }

    # Reserve (deduct) approved meals from live NGO state
    state = _load_ngo_state()
    live_ngos_by_id = {n["id"]: n for n in load_ngos()}
    ngo_confirmations: dict[str, dict[str, Any]] = {}
    for alloc in live_validation["allocations"]:
        ngo_id = alloc["ngo_id"]
        meals = int(alloc["meals_allocated"])
        current_cap = int(live_ngos_by_id.get(ngo_id, {}).get("remaining_capacity_meals", 0))
        ov = dict(state["overrides"].get(ngo_id, {}))
        ov["remaining_capacity_meals"] = max(0, current_cap - meals)
        state["overrides"][ngo_id] = ov
        ngo_confirmations[ngo_id] = {
            "ngo_name": alloc["ngo_name"],
            "locality": alloc["locality"],
            "meals_allocated": meals,
            "contact_whatsapp_demo": alloc.get("contact_whatsapp_demo", ""),
            "status": "AWAITING_REPLY",
            "reply_text": None,
            "replied_at": None,
            "capacity_refunded": False,
        }
    _save_ngo_state(state)

    record_to_save = dict(record)
    record_to_save["validation"] = live_validation
    record_to_save["ngo_confirmations"] = ngo_confirmations
    saved_record = save_approved_plan(
        record_to_save, initial_status="AWAITING_NGO_CONFIRMATION"
    )

    if request_id:
        update_donor_request(
            request_id=request_id,
            status="APPROVED_BY_HUMAN",
            result=None,
        )

    return {
        "approved": True,
        "validation": live_validation,
        "saved_path": str(APPROVED_PATH),
        "plan_id": saved_record["plan_id"],
        "record": saved_record,
    }


def record_ngo_confirmation(
    plan_id: str,
    ngo_id: str,
    confirmed: bool,
) -> dict[str, Any]:
    """Record a simulated two-way NGO WhatsApp reply ('CONFIRMED' or 'UNAVAILABLE').

    If UNAVAILABLE, automatically refunds the reserved meals back into live NGO capacity.
    """
    if not APPROVED_PATH.exists():
        return {"updated": False, "error": "No approved plans log found."}
    try:
        raw = APPROVED_PATH.read_text(encoding="utf-8").strip()
        plans: list[dict[str, Any]] = json.loads(raw) if raw else []
    except (OSError, json.JSONDecodeError):
        return {"updated": False, "error": "Unable to read approved plans log."}

    target_plan = next((p for p in plans if p.get("plan_id") == plan_id), None)
    if not target_plan:
        return {"updated": False, "error": f"Dispatch '{plan_id}' not found."}

    confirmations = target_plan.get("ngo_confirmations")
    if not isinstance(confirmations, dict) or ngo_id not in confirmations:
        return {"updated": False, "error": f"NGO '{ngo_id}' not found in '{plan_id}'."}

    entry = confirmations[ngo_id]
    if entry.get("status") != "AWAITING_REPLY":
        return {
            "updated": False,
            "error": f"{entry.get('ngo_name', ngo_id)} already replied ({entry.get('status')}).",
        }

    now_iso = datetime.now().isoformat(timespec="seconds")
    refunded_meals = 0

    if confirmed:
        entry["status"] = "CONFIRMED"
        entry["reply_text"] = "CONFIRMED"
        entry["replied_at"] = now_iso
    else:
        entry["status"] = "DECLINED"
        entry["reply_text"] = "UNAVAILABLE"
        entry["replied_at"] = now_iso
        if not entry.get("capacity_refunded"):
            refunded_meals = int(entry.get("meals_allocated", 0))
            state = _load_ngo_state()
            live_ngos_by_id = {n["id"]: n for n in load_ngos()}
            current_cap = int(
                live_ngos_by_id.get(ngo_id, {}).get("remaining_capacity_meals", 0)
            )
            ov = dict(state["overrides"].get(ngo_id, {}))
            ov["remaining_capacity_meals"] = current_cap + refunded_meals
            state["overrides"][ngo_id] = ov
            _save_ngo_state(state)
            entry["capacity_refunded"] = True

    statuses = {c.get("status") for c in confirmations.values()}
    if statuses == {"CONFIRMED"}:
        target_plan["status"] = "CONFIRMED_BY_NGO"
    elif statuses == {"DECLINED"}:
        target_plan["status"] = "DECLINED_BY_NGO"
    elif "CONFIRMED" in statuses:
        target_plan["status"] = "PARTIALLY_CONFIRMED"
    else:
        target_plan["status"] = "AWAITING_NGO_CONFIRMATION"

    APPROVED_PATH.write_text(
        json.dumps(plans, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return {
        "updated": True,
        "plan": target_plan,
        "ngo_name": entry.get("ngo_name", ngo_id),
        "refunded_meals": refunded_meals,
        "overall_status": target_plan["status"],
    }


# ── Multi-Donor Incoming Queue Helpers ─────────────────────────────────────────
def load_donor_queue() -> list[dict[str, Any]]:
    if not QUEUE_PATH.exists():
        return []
    try:
        raw = QUEUE_PATH.read_text(encoding="utf-8").strip()
        if not raw:
            return []
        data = json.loads(raw)
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _save_donor_queue(items: list[dict[str, Any]]) -> None:
    QUEUE_PATH.write_text(
        json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def add_donor_request(
    donor_name: str,
    pickup_locality: str,
    meals_hint: int,
    description: str,
    language_mode: str,
    status: str = "PENDING",
    result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    queue = load_donor_queue()
    existing_nums = []
    for item in queue:
        rid = str(item.get("request_id", ""))
        if rid.startswith("REQ-") and rid[4:].isdigit():
            existing_nums.append(int(rid[4:]))
    next_num = (max(existing_nums) + 1) if existing_nums else 1
    ticket = {
        "request_id": f"REQ-{next_num:03d}",
        "donor_name": donor_name.strip() or f"{pickup_locality} Donor",
        "pickup_locality": pickup_locality,
        "meals_hint": int(meals_hint),
        "description": description.strip(),
        "language_mode": language_mode,
        "submitted_at": datetime.now().isoformat(timespec="seconds"),
        "status": status,
        "result": result,
    }
    queue.append(ticket)
    _save_donor_queue(queue)
    return ticket


def update_donor_request(
    request_id: str,
    status: str | None = None,
    result: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    queue = load_donor_queue()
    updated_ticket = None
    for item in queue:
        if item.get("request_id") == request_id:
            if status is not None:
                item["status"] = status
            if result is not None:
                item["result"] = result
            item["updated_at"] = datetime.now().isoformat(timespec="seconds")
            updated_ticket = item
            break
    if updated_ticket is not None:
        _save_donor_queue(queue)
    return updated_ticket


def remove_donor_request(request_id: str) -> None:
    queue = [item for item in load_donor_queue() if item.get("request_id") != request_id]
    _save_donor_queue(queue)


def clear_donor_queue() -> None:
    _save_donor_queue([])
