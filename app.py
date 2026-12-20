import html
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import pydeck as pdk
import streamlit as st
from dotenv import load_dotenv

from agents.orchestrator import run_foodloop_pipeline
from tools.ngo_tools import (
    ALL_FOOD_CATEGORIES,
    APPROVED_PATH,
    LOCALITY_COORDS,
    add_donor_request,
    approve_ngo_kyc,
    approve_plan_and_deduct_capacity,
    check_live_capacity_conflicts,
    clear_donor_queue,
    haversine_km,
    load_donor_queue,
    load_ngos,
    onboard_ngo_partner,
    record_ngo_confirmation,
    reject_or_revoke_ngo_kyc,
    remove_donor_request,
    reset_live_capacities,
    update_donor_request,
    update_ngo_checkin,
)
from tools.whatsapp_service import (
    build_daily_checkin_prompt,
    get_twilio_config,
    is_placeholder_number,
    load_whatsapp_log,
    send_whatsapp_message,
)

load_dotenv()

LOGO_PATH = Path(__file__).resolve().parent / "assets" / "foodloop_logo.svg"

st.set_page_config(
    page_title="FoodLoop AI — Pune Surplus Rescue",
    page_icon=str(LOGO_PATH) if LOGO_PATH.exists() else "●",
    layout="wide",
    initial_sidebar_state="expanded",
)


def render_logo_svg(size: int = 44) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 64 64" fill="none" style="display:block;flex-shrink:0;">'
        f'<defs>'
        f'<linearGradient id="fl_bg_{size}" x1="6" y1="4" x2="58" y2="60" gradientUnits="userSpaceOnUse">'
        f'<stop offset="0%" stop-color="#34D399"/><stop offset="55%" stop-color="#059669"/><stop offset="100%" stop-color="#0F766E"/>'
        f'</linearGradient>'
        f'<linearGradient id="fl_gold_{size}" x1="22" y1="14" x2="46" y2="48" gradientUnits="userSpaceOnUse">'
        f'<stop offset="0%" stop-color="#FEF3C7"/><stop offset="100%" stop-color="#F59E0B"/>'
        f'</linearGradient>'
        f'</defs>'
        f'<rect x="2" y="2" width="60" height="60" rx="16" fill="url(#fl_bg_{size})"/>'
        f'<rect x="3" y="3" width="58" height="58" rx="15" stroke="#FFFFFF" stroke-opacity="0.28" stroke-width="1.5"/>'
        f'<path d="M18.5 28.5C19.8 21.4 26 16 33.4 16C40.1 16 45.7 20.3 47.6 26.3" stroke="#ECFDF5" stroke-width="3.6" stroke-linecap="round"/>'
        f'<path d="M44.5 22.8L48.1 27.1L51.5 22.4" stroke="#ECFDF5" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/>'
        f'<path d="M45.5 35.5C44.2 42.6 38 48 30.6 48C23.9 48 18.3 43.7 16.4 37.7" stroke="#A7F3D0" stroke-width="3.6" stroke-linecap="round"/>'
        f'<path d="M19.5 41.2L15.9 36.9L12.5 41.6" stroke="#A7F3D0" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/>'
        f'<path d="M32 23.5C36.8 24.4 40 28.2 39.2 33C38.4 37.6 34.4 40.3 29.6 39.6C25.3 38.9 24.2 34.4 25.5 30.3C26.7 26.5 29.1 24.4 32 23.5Z" fill="url(#fl_gold_{size})"/>'
        f'<path d="M28.2 36.6C30.4 33.4 32.8 31 35.8 28.8" stroke="#064E3B" stroke-width="2.2" stroke-linecap="round"/>'
        f'</svg>'
    )

LANGUAGES = ["English", "Hindi (हिन्दी)", "Marathi (मराठी)"]
MODELS = ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-2.5-flash"]
LOCALITIES = list(LOCALITY_COORDS.keys())
DISPATCH_TABS = ["1. Intake & Plan", "2. Reasoning Trace & Map", "3. Human Approval"]

DEMO_PRESETS: dict[str, dict[str, Any]] = {
    "corporate_lunch": {
        "label": "Corporate Lunch",
        "tag": "IT PARK · HOT VEG",
        "accent": "#34D399",
        "donor_name": "Hinjewadi IT Park Cafeteria",
        "badge": "Hinjewadi · 85 meals · Hot Veg",
        "pickup_locality": "Hinjewadi",
        "meals_hint": 85,
        "prompts": {
            "English": (
                "85 veg meals (paneer pulao, dal tadka, rotis) packed hot after IT park "
                "corporate lunch in Hinjewadi Phase 2, safe for 3 hours."
            ),
            "Hindi (हिन्दी)": (
                "हिंजवडी फेज 2 में कॉर्पोरेट लंच के बाद 85 वेज मील (पनीर पुलाव, दाल तड़का, रोटी) "
                "गर्म पैक हैं, 3 घंटे तक सुरक्षित।"
            ),
            "Marathi (मराठी)": (
                "हिंजवडी फेज २ मधील कॉर्पोरेट लंचनंतर ८५ शाकाहारी जेवण (पनीर पुलाव, डाळ तडका, पोळी) "
                "गरम पॅक आहेत, ३ तास सुरक्षित."
            ),
        },
    },
    "wedding_surplus": {
        "label": "Wedding Surplus",
        "tag": "BANQUET · MULTI-NGO SPLIT",
        "accent": "#FBBF24",
        "donor_name": "Kothrud Mangal Karyalaya",
        "badge": "Kothrud · 220 meals · Multi-NGO Split",
        "pickup_locality": "Kothrud",
        "meals_hint": 220,
        "prompts": {
            "English": (
                "220 veg wedding buffet meals (masale bhat, paneer sabzi, puri, gulab jamun) "
                "hygienically stored in insulated containers at a Kothrud banquet hall, safe for 4 hours."
            ),
            "Hindi (हिन्दी)": (
                "कोथरूड बैंक्वेट हॉल में शादी के बुफे का 220 वेज भोजन (मसाले भात, पनीर सब्जी, पूरी, "
                "गुलाब जामुन) साफ कंटेनरों में सुरक्षित है, 4 घंटे तक खाने योग्य।"
            ),
            "Marathi (मराठी)": (
                "कोथरूडमधील मंगल कार्यालयातून २२० शाकाहारी लग्नाचे जेवण (मसाले भात, पनीर भाजी, पुरी, "
                "गुलाब जामुन) स्वच्छ डब्यांमध्ये भरले आहे, ४ तास सुरक्षित."
            ),
        },
    },
    "late_night_bakery": {
        "label": "Late-Night Bakery",
        "tag": "ARTISAN · SEALED BAKERY",
        "accent": "#38BDF8",
        "donor_name": "Koregaon Park Artisan Bakery",
        "badge": "Koregaon Park · 45 meals · Sealed Bakery",
        "pickup_locality": "Koregaon Park",
        "meals_hint": 45,
        "prompts": {
            "English": (
                "45 assorted veg bakery packs (whole-wheat sandwiches, multigrain buns, croissants) "
                "individually sealed at closing time in Koregaon Park, ambient-safe for 8 hours."
            ),
            "Hindi (हिन्दी)": (
                "कोरेगांव पार्क बेकरी से बंद होते समय 45 सीलबंद वेज बेकरी पैक (सैंडविच, मल्टीग्रेन बन, "
                "क्रोइसैन), 8 घंटे तक सुरक्षित।"
            ),
            "Marathi (मराठी)": (
                "कोरेगाव पार्क बेकरीतून बंद करताना ४५ सीलबंद शाकाहारी बेकरी पॅक (सँडविच, मल्टीग्रेन बन, "
                "क्रोइसॅंट), ८ तास सुरक्षित."
            ),
        },
    },
}

ALL_PRESET_PROMPTS = {
    text for preset in DEMO_PRESETS.values() for text in preset["prompts"].values()
}

STATUS_COLORS = {
    "completed": ("#34D399", "rgba(16, 185, 129, 0.16)"),
    "recommended": ("#60A5FA", "rgba(59, 130, 246, 0.18)"),
    "passed": ("#34D399", "rgba(16, 185, 129, 0.18)"),
    "flagged": ("#FBBF24", "rgba(245, 158, 11, 0.18)"),
    "awaiting_approval": ("#A78BFA", "rgba(139, 92, 246, 0.18)"),
    "PENDING": ("#FBBF24", "rgba(245, 158, 11, 0.18)"),
    "PLANNED": ("#60A5FA", "rgba(59, 130, 246, 0.18)"),
    "APPROVED_BY_HUMAN": ("#34D399", "rgba(16, 185, 129, 0.18)"),
    "AWAITING_NGO_CONFIRMATION": ("#FBBF24", "rgba(245, 158, 11, 0.18)"),
    "AWAITING_REPLY": ("#FBBF24", "rgba(245, 158, 11, 0.18)"),
    "PARTIALLY_CONFIRMED": ("#60A5FA", "rgba(59, 130, 246, 0.18)"),
    "CONFIRMED_BY_NGO": ("#34D399", "rgba(16, 185, 129, 0.20)"),
    "CONFIRMED": ("#34D399", "rgba(16, 185, 129, 0.20)"),
    "DECLINED_BY_NGO": ("#F87171", "rgba(239, 68, 68, 0.18)"),
    "DECLINED": ("#F87171", "rgba(239, 68, 68, 0.18)"),
}


def inject_custom_css() -> None:
    st.markdown(
        """
        <style>
        @import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&family=Space+Grotesk:wght@600;700&display=swap');

        html, body, [class*="css"] {
            font-family: 'Plus Jakarta Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
        }
        #MainMenu { visibility: hidden; }
        footer { visibility: hidden; }

        /* Deep obsidian-forest ambient glow canvas */
        [data-testid="stAppViewContainer"] {
            background:
                radial-gradient(circle at 12% 0%, rgba(16, 185, 129, 0.14) 0%, rgba(7, 13, 11, 0) 38%),
                radial-gradient(circle at 88% 6%, rgba(245, 158, 11, 0.08) 0%, rgba(7, 13, 11, 0) 34%),
                radial-gradient(circle at 50% 100%, rgba(15, 118, 110, 0.10) 0%, rgba(7, 13, 11, 0) 45%),
                #070D0B;
        }
        [data-testid="stHeader"] {
            background: transparent !important;
        }
        .block-container {
            padding-top: 1.15rem !important;
            padding-bottom: 3rem !important;
            max-width: 1340px;
        }

        /* Sidebar */
        [data-testid="stSidebar"] {
            background: linear-gradient(180deg, #0B1311 0%, #080E0C 100%);
            border-right: 1px solid #1A2A24;
        }
        .sidebar-brand {
            display: flex;
            align-items: center;
            gap: 0.72rem;
            padding: 0.9rem 0.95rem;
            border-radius: 15px;
            background: linear-gradient(135deg, rgba(16, 185, 129, 0.16) 0%, rgba(15, 118, 110, 0.12) 100%);
            color: #F8FAFC;
            margin-bottom: 1rem;
            box-shadow: 0 10px 24px rgba(0, 0, 0, 0.35), inset 0 1px 0 rgba(52, 211, 153, 0.22);
            border: 1px solid rgba(52, 211, 153, 0.28);
        }
        .sidebar-brand-title {
            font-family: 'Space Grotesk', 'Plus Jakarta Sans', sans-serif;
            font-size: 1.12rem;
            font-weight: 700;
            letter-spacing: -0.02em;
            margin: 0;
            line-height: 1.15;
            color: #FFFFFF;
        }
        .sidebar-brand-sub {
            font-size: 0.72rem;
            color: #6EE7B7;
            margin: 0.14rem 0 0 0;
            font-weight: 500;
        }

        /* Pulsing live dot */
        @keyframes flPulse {
            0% { box-shadow: 0 0 0 0 rgba(52, 211, 153, 0.8); }
            70% { box-shadow: 0 0 0 8px rgba(52, 211, 153, 0); }
            100% { box-shadow: 0 0 0 0 rgba(52, 211, 153, 0); }
        }
        .live-dot {
            display: inline-block;
            width: 8px;
            height: 8px;
            border-radius: 50%;
            background: #34D399;
            animation: flPulse 2.1s infinite;
            flex-shrink: 0;
        }
        .amber-dot {
            display: inline-block;
            width: 8px;
            height: 8px;
            border-radius: 50%;
            background: #FBBF24;
            flex-shrink: 0;
        }

        /* Executive 2-Column Dark Glass Hero */
        .hero-card {
            position: relative;
            overflow: hidden;
            padding: 1.65rem 1.85rem;
            border-radius: 22px;
            background:
                radial-gradient(circle at 82% 16%, rgba(16, 185, 129, 0.26) 0%, rgba(16, 185, 129, 0) 46%),
                radial-gradient(circle at 14% 92%, rgba(251, 191, 36, 0.12) 0%, rgba(251, 191, 36, 0) 42%),
                linear-gradient(135deg, #091C17 0%, #0B2A22 50%, #0D3832 100%);
            color: #F8FAFC;
            margin-bottom: 1.1rem;
            box-shadow: 0 20px 50px rgba(0, 0, 0, 0.45), inset 0 1px 0 rgba(110, 231, 183, 0.25);
            border: 1px solid rgba(52, 211, 153, 0.28);
        }
        .hero-grid {
            display: grid;
            grid-template-columns: minmax(0, 1.55fr) minmax(270px, 0.95fr);
            gap: 1.5rem;
            align-items: center;
        }
        @media (max-width: 900px) {
            .hero-grid { grid-template-columns: 1fr; }
        }
        .hero-brand-row {
            display: flex;
            align-items: center;
            gap: 1rem;
            margin-bottom: 0.72rem;
        }
        .hero-logo-shell {
            padding: 5px;
            border-radius: 19px;
            background: rgba(16, 185, 129, 0.12);
            border: 1px solid rgba(52, 211, 153, 0.35);
            box-shadow: 0 0 28px rgba(16, 185, 129, 0.22);
        }
        .hero-kicker {
            display: inline-flex;
            align-items: center;
            gap: 0.42rem;
            font-size: 0.69rem;
            font-weight: 700;
            text-transform: uppercase;
            letter-spacing: 0.11em;
            color: #6EE7B7;
            background: rgba(16, 185, 129, 0.14);
            border: 1px solid rgba(52, 211, 153, 0.3);
            padding: 0.2rem 0.68rem;
            border-radius: 999px;
            margin-bottom: 0.34rem;
        }
        .hero-title {
            font-family: 'Space Grotesk', 'Plus Jakarta Sans', sans-serif;
            font-size: 2.1rem;
            font-weight: 700;
            letter-spacing: -0.03em;
            margin: 0;
            line-height: 1.1;
            color: #FFFFFF;
        }
        .hero-sub {
            font-size: 0.93rem;
            color: #CBD5E1;
            margin: 0;
            max-width: 640px;
            line-height: 1.52;
        }
        .pill-row {
            display: flex;
            flex-wrap: wrap;
            gap: 0.5rem;
            margin-top: 0.95rem;
        }
        .pill {
            display: inline-flex;
            align-items: center;
            gap: 0.38rem;
            padding: 0.3rem 0.78rem;
            border-radius: 999px;
            font-size: 0.76rem;
            font-weight: 600;
            border: 1px solid rgba(148, 163, 184, 0.24);
            background: rgba(15, 23, 21, 0.55);
            color: #E2E8F0;
            backdrop-filter: blur(8px);
        }
        .pill-green {
            border-color: rgba(52, 211, 153, 0.4);
            background: rgba(16, 185, 129, 0.18);
            color: #A7F3D0;
        }
        .pill-amber {
            border-color: rgba(251, 191, 36, 0.4);
            background: rgba(245, 158, 11, 0.16);
            color: #FDE68A;
        }

        /* Glassmorphic Live Network Pulse Panel inside Hero */
        .pulse-panel {
            background: rgba(7, 15, 13, 0.58);
            border: 1px solid rgba(52, 211, 153, 0.24);
            border-radius: 16px;
            padding: 1.05rem 1.2rem;
            backdrop-filter: blur(14px);
            box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.06);
        }
        .pulse-top {
            display: flex;
            align-items: center;
            justify-content: space-between;
            margin-bottom: 0.65rem;
        }
        .pulse-label {
            display: inline-flex;
            align-items: center;
            gap: 0.45rem;
            font-size: 0.71rem;
            font-weight: 700;
            text-transform: uppercase;
            letter-spacing: 0.09em;
            color: #6EE7B7;
        }
        .pulse-city {
            font-size: 0.72rem;
            font-weight: 600;
            color: #94A3B8;
        }
        .pulse-big {
            font-family: 'Space Grotesk', 'Plus Jakarta Sans', sans-serif;
            font-size: 1.8rem;
            font-weight: 700;
            color: #FFFFFF;
            line-height: 1.1;
        }
        .pulse-big span {
            font-size: 0.88rem;
            font-weight: 500;
            color: #94A3B8;
        }
        .pulse-bar-track {
            width: 100%;
            height: 7px;
            border-radius: 999px;
            background: rgba(148, 163, 184, 0.18);
            overflow: hidden;
            margin: 0.58rem 0 0.82rem 0;
        }
        .pulse-bar-fill {
            height: 100%;
            border-radius: 999px;
            background: linear-gradient(90deg, #10B981 0%, #34D399 65%, #FBBF24 100%);
            box-shadow: 0 0 12px rgba(52, 211, 153, 0.5);
        }
        .pulse-stats {
            display: grid;
            grid-template-columns: repeat(3, 1fr);
            gap: 0.5rem;
            border-top: 1px solid rgba(148, 163, 184, 0.16);
            padding-top: 0.68rem;
        }
        .pulse-stat-val {
            font-size: 0.98rem;
            font-weight: 700;
            color: #F8FAFC;
            line-height: 1.2;
        }
        .pulse-stat-lbl {
            font-size: 0.67rem;
            color: #94A3B8;
            text-transform: uppercase;
            letter-spacing: 0.05em;
        }

        /* Dark Workflow Stepper */
        .stepper-bar {
            display: grid;
            grid-template-columns: repeat(3, 1fr);
            gap: 0.75rem;
            margin-bottom: 1.05rem;
        }
        .step-chip {
            display: flex;
            align-items: center;
            gap: 0.75rem;
            padding: 0.75rem 1rem;
            border-radius: 14px;
            background: #0E1715;
            border: 1px solid #1C2D27;
            box-shadow: 0 4px 14px rgba(0, 0, 0, 0.22);
        }
        .step-chip.done {
            border-color: rgba(52, 211, 153, 0.38);
            background: linear-gradient(135deg, #0E1715 0%, rgba(16, 185, 129, 0.11) 100%);
        }
        .step-chip.active {
            border-color: #10B981;
            background: #101D1A;
            box-shadow: 0 6px 20px rgba(16, 185, 129, 0.16);
        }
        .step-num {
            width: 28px;
            height: 28px;
            border-radius: 10px;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            font-size: 0.8rem;
            font-weight: 800;
            flex-shrink: 0;
            background: #1A2823;
            color: #94A3B8;
        }
        .step-chip.done .step-num,
        .step-chip.active .step-num {
            background: linear-gradient(135deg, #10B981 0%, #059669 100%);
            color: #041F17;
            box-shadow: 0 0 12px rgba(16, 185, 129, 0.35);
        }
        .step-title {
            font-size: 0.85rem;
            font-weight: 700;
            color: #F1F5F9;
            line-height: 1.2;
        }
        .step-desc {
            font-size: 0.74rem;
            color: #94A3B8;
            line-height: 1.25;
            margin-top: 0.12rem;
        }

        /* Editorial Preset Cards */
        .preset-card-head {
            display: flex;
            align-items: center;
            justify-content: space-between;
            margin-bottom: 0.38rem;
        }
        .preset-tag {
            font-size: 0.67rem;
            font-weight: 800;
            letter-spacing: 0.07em;
            text-transform: uppercase;
            padding: 0.2rem 0.54rem;
            border-radius: 6px;
        }
        .preset-loc {
            font-size: 0.75rem;
            font-weight: 600;
            color: #94A3B8;
        }
        .preset-meals {
            font-family: 'Space Grotesk', 'Plus Jakarta Sans', sans-serif;
            font-size: 1.28rem;
            font-weight: 700;
            color: #F8FAFC;
            line-height: 1.15;
            margin: 0.15rem 0 0.14rem 0;
        }
        .preset-sub {
            font-size: 0.78rem;
            color: #94A3B8;
            margin-bottom: 0.65rem;
        }

        /* Dark Segmented Tabs (native tabs + stateful horizontal radio bar) */
        [data-baseweb="tab-list"],
        [data-testid="stRadio"] > div[role="radiogroup"] {
            gap: 0.38rem;
            background: #0D1614;
            padding: 0.35rem;
            border-radius: 14px;
            border: 1px solid #1C2D27;
            margin-bottom: 1rem;
            width: fit-content;
            flex-wrap: wrap;
        }
        [data-testid="stRadio"] > div[role="radiogroup"] > label {
            border-radius: 10px !important;
            padding: 0.5rem 1.15rem !important;
            margin: 0 !important;
            background: transparent !important;
            border: 1px solid transparent !important;
            cursor: pointer;
            transition: all 0.16s ease;
        }
        [data-testid="stRadio"] > div[role="radiogroup"] > label > div:first-child {
            display: none !important;
        }
        [data-testid="stRadio"] > div[role="radiogroup"] > label p {
            font-weight: 600 !important;
            font-size: 0.88rem !important;
            color: #94A3B8 !important;
            margin: 0 !important;
        }
        [data-testid="stRadio"] > div[role="radiogroup"] > label:hover {
            background: rgba(16, 185, 129, 0.08) !important;
        }
        [data-testid="stRadio"] > div[role="radiogroup"] > label:has(input:checked) {
            background: linear-gradient(135deg, #132822 0%, #16332B 100%) !important;
            border-color: rgba(52, 211, 153, 0.32) !important;
            box-shadow: 0 4px 12px rgba(0, 0, 0, 0.35), inset 0 1px 0 rgba(52, 211, 153, 0.28) !important;
        }
        [data-testid="stRadio"] > div[role="radiogroup"] > label:has(input:checked) p {
            color: #6EE7B7 !important;
            font-weight: 700 !important;
        }
        [data-baseweb="tab"] {
            border-radius: 10px !important;
            padding: 0.56rem 1.2rem !important;
            font-weight: 600 !important;
            font-size: 0.88rem !important;
            color: #94A3B8 !important;
            background: transparent !important;
            border: none !important;
            transition: all 0.16s ease;
        }
        [aria-selected="true"][data-baseweb="tab"] {
            background: linear-gradient(135deg, #132822 0%, #16332B 100%) !important;
            color: #6EE7B7 !important;
            font-weight: 700 !important;
            box-shadow: 0 4px 12px rgba(0, 0, 0, 0.35), inset 0 1px 0 rgba(52, 211, 153, 0.28) !important;
        }
        [data-baseweb="tab-highlight"] {
            display: none !important;
        }

        /* Dark Elevated KPI Metric Cards */
        [data-testid="stMetric"] {
            background: linear-gradient(180deg, #111D1A 0%, #0D1614 100%);
            border: 1px solid #1D2E28;
            border-top: 3px solid #10B981;
            border-radius: 15px;
            padding: 0.95rem 1.1rem;
            box-shadow: 0 6px 18px rgba(0, 0, 0, 0.28);
        }
        [data-testid="stMetricLabel"] {
            font-size: 0.73rem !important;
            font-weight: 700 !important;
            text-transform: uppercase;
            letter-spacing: 0.06em;
            color: #94A3B8 !important;
        }
        [data-testid="stMetricValue"] {
            font-family: 'Space Grotesk', 'Plus Jakarta Sans', sans-serif !important;
            font-size: 1.68rem !important;
            font-weight: 700 !important;
            color: #F8FAFC !important;
        }

        /* Dark Glass Cards, Inputs & Buttons */
        [data-testid="stVerticalBlockBorderWrapper"] {
            background: #0E1715;
            border-radius: 16px !important;
            border-color: #1D2E28 !important;
            box-shadow: 0 6px 18px rgba(0, 0, 0, 0.24);
        }
        .stButton > button {
            border-radius: 11px !important;
            font-weight: 600 !important;
            letter-spacing: -0.005em;
            transition: transform 0.14s ease, box-shadow 0.16s ease, border-color 0.16s ease;
        }
        .stButton > button[kind="primary"] {
            background: linear-gradient(135deg, #10B981 0%, #059669 100%) !important;
            color: #032219 !important;
            font-weight: 700 !important;
            border: 1px solid #34D399 !important;
            box-shadow: 0 4px 16px rgba(16, 185, 129, 0.28);
        }
        .stButton > button[kind="secondary"] {
            background: #13201D !important;
            border: 1px solid #243831 !important;
            color: #E2E8F0 !important;
        }
        .stButton > button:hover:not(:disabled) {
            transform: translateY(-1px);
            box-shadow: 0 8px 20px rgba(0, 0, 0, 0.35);
            border-color: #34D399 !important;
        }
        [data-testid="stExpander"] {
            background: #0E1715;
            border: 1px solid #1D2E28 !important;
            border-radius: 16px !important;
            box-shadow: 0 4px 14px rgba(0, 0, 0, 0.24);
        }

        /* Section Eyebrow */
        .section-eyebrow {
            font-size: 0.7rem;
            font-weight: 800;
            text-transform: uppercase;
            letter-spacing: 0.11em;
            color: #34D399;
            margin-bottom: 0.15rem;
        }

        /* Connected Vertical Timeline Trace */
        .timeline-wrap {
            position: relative;
            padding-left: 1.45rem;
        }
        .timeline-wrap::before {
            content: "";
            position: absolute;
            left: 6px;
            top: 12px;
            bottom: 12px;
            width: 2px;
            background: linear-gradient(180deg, #10B981 0%, #1E2E28 100%);
        }
        .trace-step {
            position: relative;
            padding: 0.85rem 1.05rem;
            border-radius: 13px;
            border: 1px solid #1D2E28;
            background: #0E1715;
            margin-bottom: 0.65rem;
            box-shadow: 0 4px 14px rgba(0, 0, 0, 0.24);
        }
        .trace-node {
            position: absolute;
            left: -1.45rem;
            top: 1rem;
            width: 14px;
            height: 14px;
            border-radius: 50%;
            border: 3px solid #070D0B;
            box-shadow: 0 0 10px rgba(52, 211, 153, 0.45);
        }
        .trace-header {
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 0.5rem;
            margin-bottom: 0.28rem;
        }
        .trace-stage {
            font-weight: 700;
            font-size: 0.92rem;
            color: #F8FAFC;
        }
        .trace-badge {
            font-size: 0.68rem;
            font-weight: 800;
            text-transform: uppercase;
            letter-spacing: 0.05em;
            padding: 0.16rem 0.58rem;
            border-radius: 999px;
        }
        .trace-detail {
            font-size: 0.85rem;
            color: #CBD5E1;
            line-height: 1.48;
        }

        /* Dark Analysis Info Card */
        .info-card {
            background: #0E1715;
            border: 1px solid #1D2E28;
            border-radius: 15px;
            padding: 1rem 1.2rem;
            box-shadow: 0 6px 18px rgba(0, 0, 0, 0.25);
            margin-bottom: 0.8rem;
        }
        .info-row {
            display: flex;
            justify-content: space-between;
            gap: 0.85rem;
            padding: 0.5rem 0;
            border-bottom: 1px solid #182621;
            font-size: 0.86rem;
        }
        .info-row:last-child { border-bottom: none; }
        .info-label {
            color: #94A3B8;
            font-weight: 600;
            flex-shrink: 0;
        }
        .info-val {
            color: #F8FAFC;
            font-weight: 600;
            text-align: right;
        }

        /* Dark Map Legend Bar */
        .legend-bar {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            gap: 1.15rem;
            padding: 0.7rem 1.05rem;
            border-radius: 13px;
            border: 1px solid #1D2E28;
            background: #0E1715;
            font-size: 0.83rem;
            color: #CBD5E1;
            margin-bottom: 0.75rem;
            box-shadow: 0 4px 12px rgba(0, 0, 0, 0.22);
        }
        .legend-dot {
            display: inline-block;
            width: 10px;
            height: 10px;
            border-radius: 50%;
            margin-right: 0.4rem;
            vertical-align: middle;
        }

        /* Authentic WhatsApp Dark Mode Chat Preview */
        .wa-phone-card {
            border-radius: 16px;
            overflow: hidden;
            border: 1px solid #1F352E;
            box-shadow: 0 12px 28px rgba(0, 0, 0, 0.42);
            margin-bottom: 0.8rem;
            background: #0B141A;
        }
        .wa-header-bar {
            display: flex;
            align-items: center;
            justify-content: space-between;
            padding: 0.74rem 1rem;
            background: linear-gradient(135deg, #16242B 0%, #1F2C34 100%);
            border-bottom: 1px solid rgba(255, 255, 255, 0.06);
            color: #E9EDEF;
        }
        .wa-header-left {
            display: flex;
            align-items: center;
            gap: 0.65rem;
        }
        .wa-header-title {
            font-weight: 700;
            font-size: 0.9rem;
            color: #E9EDEF;
            line-height: 1.15;
        }
        .wa-header-status {
            font-size: 0.71rem;
            color: #34D399;
        }
        .wa-header-pill {
            font-size: 0.67rem;
            font-weight: 800;
            text-transform: uppercase;
            letter-spacing: 0.05em;
            padding: 0.2rem 0.6rem;
            border-radius: 999px;
            background: rgba(16, 185, 129, 0.16);
            border: 1px solid rgba(52, 211, 153, 0.35);
            color: #6EE7B7;
        }
        .wa-chat-canvas {
            padding: 0.95rem 1rem;
            background:
                radial-gradient(circle at 80% 15%, rgba(16, 185, 129, 0.06) 0%, transparent 45%),
                #0B141A;
        }
        .wa-bubble {
            background: #005C4B;
            color: #E9EDEF;
            border-radius: 12px 2px 12px 12px;
            padding: 0.8rem 0.98rem 0.56rem 0.98rem;
            font-size: 0.82rem;
            line-height: 1.48;
            white-space: pre-wrap;
            box-shadow: 0 2px 8px rgba(0, 0, 0, 0.35);
            border: 1px solid rgba(52, 211, 153, 0.18);
            margin-left: 0.6rem;
        }
        .wa-bubble-meta {
            text-align: right;
            font-size: 0.68rem;
            color: rgba(233, 237, 239, 0.66);
            margin-top: 0.36rem;
        }
        .wa-ticks {
            color: #53BDEB;
            font-weight: 700;
            margin-left: 0.22rem;
        }

        .sim-banner {
            padding: 0.64rem 0.92rem;
            border-radius: 11px;
            border: 1px dashed rgba(251, 191, 36, 0.48);
            background: rgba(245, 158, 11, 0.11);
            color: #FDE68A;
            font-size: 0.81rem;
            margin-bottom: 0.75rem;
            line-height: 1.42;
        }
        .sim-banner-live {
            padding: 0.64rem 0.92rem;
            border-radius: 11px;
            border: 1px solid rgba(52, 211, 153, 0.4);
            background: rgba(16, 185, 129, 0.12);
            color: #A7F3D0;
            font-size: 0.81rem;
            margin-bottom: 0.75rem;
            line-height: 1.42;
        }
        .queue-meta {
            font-size: 0.79rem;
            color: #94A3B8;
            margin-bottom: 0.25rem;
        }

        /* 3-Portal Workspace Switcher & Role Banners */
        .portal-banner {
            padding: 1.15rem 1.35rem;
            border-radius: 18px;
            background:
                radial-gradient(circle at 86% 20%, rgba(16, 185, 129, 0.2) 0%, transparent 48%),
                linear-gradient(135deg, #0D1A16 0%, #0E1715 100%);
            border: 1px solid rgba(52, 211, 153, 0.3);
            margin-bottom: 1rem;
            box-shadow: 0 10px 28px rgba(0, 0, 0, 0.32);
        }
        .portal-banner-admin {
            padding: 1.15rem 1.35rem;
            border-radius: 18px;
            background:
                radial-gradient(circle at 86% 20%, rgba(251, 191, 36, 0.16) 0%, transparent 48%),
                linear-gradient(135deg, #16150E 0%, #0E1715 100%);
            border: 1px solid rgba(251, 191, 36, 0.34);
            margin-bottom: 1rem;
            box-shadow: 0 10px 28px rgba(0, 0, 0, 0.32);
        }
        .portal-banner-title {
            font-family: 'Space Grotesk', 'Plus Jakarta Sans', sans-serif;
            font-size: 1.42rem;
            font-weight: 700;
            color: #F8FAFC;
            margin: 0.12rem 0 0.24rem 0;
            letter-spacing: -0.02em;
        }
        .portal-banner-sub {
            font-size: 0.87rem;
            color: #CBD5E1;
            margin: 0;
            line-height: 1.48;
        }
        .kyc-chip-row {
            display: flex;
            flex-wrap: wrap;
            gap: 0.45rem;
            margin-top: 0.5rem;
        }
        .kyc-chip {
            font-size: 0.75rem;
            font-weight: 600;
            color: #CBD5E1;
            background: rgba(148, 163, 184, 0.12);
            border: 1px solid rgba(148, 163, 184, 0.22);
            border-radius: 8px;
            padding: 0.2rem 0.56rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def mask_phone_for_display(phone: str) -> str:
    raw = (phone or "").strip()
    if not raw:
        return "not configured"
    prefix = ""
    if raw.lower().startswith("whatsapp:"):
        prefix = "whatsapp:"
        raw = raw[9:].strip()
    digits = re.sub(r"\D", "", raw)
    if len(digits) >= 4:
        return f"{prefix}••••••{digits[-4:]}"
    return f"{prefix}••••"


def mask_wa_logs_for_display(logs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    masked: list[dict[str, Any]] = []
    for item in logs:
        row = dict(item)
        if row.get("to"):
            row["to"] = mask_phone_for_display(str(row["to"]))
        if row.get("from"):
            row["from"] = mask_phone_for_display(str(row["from"]))
        if row.get("preview"):
            row["preview"] = re.sub(
                r"\bHX[0-9a-fA-F]{8,}\b",
                "HX••••",
                str(row["preview"]),
            )
        masked.append(row)
    return masked


def init_session_state() -> None:
    st.session_state.setdefault("active_portal", "dispatch")
    st.session_state.setdefault("dispatch_tab", DISPATCH_TABS[0])
    st.session_state.setdefault("language_mode", LANGUAGES[0])
    st.session_state.setdefault("whatsapp_draft_language", LANGUAGES[0])
    st.session_state.setdefault("model_name", MODELS[0])
    st.session_state.setdefault("active_preset", "corporate_lunch")
    active_preset_key = st.session_state.get("active_preset", "corporate_lunch")
    active_preset = DEMO_PRESETS.get(active_preset_key, DEMO_PRESETS["corporate_lunch"])
    cur_lang = st.session_state.get("language_mode", LANGUAGES[0])
    default_desc = active_preset["prompts"].get(cur_lang, active_preset["prompts"]["English"])
    st.session_state.setdefault(
        "donor_name", st.session_state.get("_saved_donor_name", active_preset["donor_name"])
    )
    st.session_state.setdefault("pickup_locality", active_preset["pickup_locality"])
    st.session_state.setdefault("meals_hint", active_preset["meals_hint"])
    st.session_state.setdefault(
        "description", st.session_state.get("_saved_description", default_desc)
    )
    st.session_state.setdefault("twilio_test_phone", "")
    st.session_state.setdefault("twilio_content_sid", "")


def apply_preset(preset_key: str) -> None:
    preset = DEMO_PRESETS[preset_key]
    lang = st.session_state.get("language_mode", LANGUAGES[0])
    prompt_text = preset["prompts"].get(lang, preset["prompts"]["English"])
    st.session_state["active_preset"] = preset_key
    st.session_state["donor_name"] = preset["donor_name"]
    st.session_state["_saved_donor_name"] = preset["donor_name"]
    st.session_state["pickup_locality"] = preset["pickup_locality"]
    st.session_state["meals_hint"] = preset["meals_hint"]
    st.session_state["description"] = prompt_text
    st.session_state["_saved_description"] = prompt_text
    st.toast(f"Loaded scenario: {preset['label']} ({preset['meals_hint']} meals in {preset['pickup_locality']})")


def on_language_change() -> None:
    current_desc = st.session_state.get("description", st.session_state.get("_saved_description", "")).strip()
    active_key = st.session_state.get("active_preset")
    lang = st.session_state.get("language_mode", LANGUAGES[0])
    st.session_state["whatsapp_draft_language"] = lang
    if active_key in DEMO_PRESETS and (not current_desc or current_desc in ALL_PRESET_PROMPTS):
        new_prompt = DEMO_PRESETS[active_key]["prompts"][lang]
        st.session_state["description"] = new_prompt
        st.session_state["_saved_description"] = new_prompt


def load_approved_plans() -> list[dict[str, Any]]:
    if not APPROVED_PATH.exists():
        return []
    try:
        raw = APPROVED_PATH.read_text(encoding="utf-8").strip()
        if not raw:
            return []
        data = json.loads(raw)
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def activate_plan_in_session(
    result: dict[str, Any],
    description: str,
    pickup_locality: str,
    language_mode: str,
    meals_hint: int,
    donor_name: str,
    request_id: str | None = None,
) -> None:
    st.session_state["last_result"] = result
    st.session_state["last_context"] = {
        "description": description,
        "pickup_locality": pickup_locality,
        "language_mode": language_mode,
        "meals_hint": int(meals_hint),
        "donor_name": donor_name,
        "request_id": request_id,
    }
    st.session_state["whatsapp_draft_language"] = language_mode
    st.session_state.pop("whatsapp_target_ngo", None)


def seed_simultaneous_donors_demo() -> None:
    add_donor_request(
        donor_name="Hinjewadi IT Park Cafeteria (Donor A)",
        pickup_locality="Hinjewadi",
        meals_hint=85,
        description=(
            "85 veg meals (paneer pulao, dal tadka, rotis) packed hot after IT park "
            "corporate lunch in Hinjewadi Phase 2, safe for 3 hours."
        ),
        language_mode="English",
    )
    add_donor_request(
        donor_name="Wakad Tech Campus Mess (Donor B)",
        pickup_locality="Wakad",
        meals_hint=80,
        description=(
            "80 veg thali packs (jeera rice, rajma, chapatis) sealed hot after office lunch "
            "in Wakad near Hinjewadi, safe for 3 hours."
        ),
        language_mode="English",
    )


def build_map_and_summary(
    ngos: list[dict[str, Any]],
    validation: dict[str, Any],
    pickup_locality: str,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    pickup_coords = validation.get("pickup_coords", {})
    p_lat = float(pickup_coords.get("lat", LOCALITY_COORDS.get(pickup_locality, (18.5204, 73.8567))[0]))
    p_lng = float(pickup_coords.get("lng", LOCALITY_COORDS.get(pickup_locality, (18.5204, 73.8567))[1]))

    alloc_by_id = {a["ngo_id"]: a for a in validation.get("allocations", [])}
    coincident_ngo = any(
        abs(n["lat"] - p_lat) < 1e-4 and abs(n["lng"] - p_lng) < 1e-4 for n in ngos
    )
    p_display_lat = p_lat + 0.0014 if coincident_ngo else p_lat
    p_display_lng = p_lng - 0.0014 if coincident_ngo else p_lng

    map_points: list[dict[str, Any]] = [
        {
            "role": "Pickup Point",
            "name": f"Pickup Origin ({pickup_locality})",
            "locality": pickup_locality,
            "lat": p_display_lat,
            "lng": p_display_lng,
            "meals_label": f"{validation.get('total_allocated', 0)} meals dispatched",
            "capacity_label": f"{validation.get('unallocated_meals', 0)} unallocated",
            "distance_label": "0.0 km (Origin)",
            "color": [239, 68, 68, 240],
            "radius": 520,
        }
    ]

    route_arcs: list[dict[str, Any]] = []
    summary_rows: list[dict[str, Any]] = [
        {
            "Role": "Pickup Origin",
            "Location / NGO": f"Pickup Origin ({pickup_locality})",
            "Locality": pickup_locality,
            "KYC & Status": "Origin",
            "Allocated Meals": validation.get("total_allocated", 0),
            "Live Capacity": None,
            "Base Capacity": None,
            "Distance (km)": 0.0,
            "Open Until": "Immediate Pickup",
            "Accepted Food": "—",
            "Simulated Contact": "Donor / Coordinator",
            "_sort_group": 0,
        }
    ]

    for ngo in ngos:
        alloc = alloc_by_id.get(ngo["id"])
        dist_km = (
            alloc["distance_km"]
            if alloc
            else haversine_km(p_lat, p_lng, ngo["lat"], ngo["lng"])
        )
        allocated_meals = int(alloc["meals_allocated"]) if alloc else 0
        is_allocated = allocated_meals > 0
        live_cap = int(ngo["remaining_capacity_meals"])
        base_cap = int(ngo.get("base_capacity_meals", live_cap))
        is_verified = bool(ngo.get("verified", True))
        is_open = bool(ngo.get("is_open_today", True))
        is_stale = bool(ngo.get("capacity_stale", False))
        is_unavailable = (not is_verified) or (not is_open) or (live_cap <= 0)

        if not is_verified:
            kyc_status = "Pending KYC"
        elif not is_open:
            kyc_status = "Closed Tonight"
        elif is_stale:
            kyc_status = "Verified · Stale (>24h)"
        else:
            kyc_status = "Verified · Fresh"

        if is_allocated:
            point_role = "Allocated NGO"
            point_color = [16, 185, 129, 235]
            point_radius = 380 + min(allocated_meals * 3, 480)
            table_role = "Allocated NGO"
            sort_group = 1
        elif is_unavailable:
            point_role = "Unavailable NGO"
            point_color = [245, 158, 11, 175]
            point_radius = 230
            table_role = "Unavailable"
            sort_group = 3
        else:
            point_role = "Standby NGO"
            point_color = [100, 116, 139, 150]
            point_radius = 250
            table_role = "Standby NGO"
            sort_group = 2

        map_points.append(
            {
                "role": point_role,
                "name": ngo["name"],
                "locality": ngo["locality"],
                "lat": ngo["lat"],
                "lng": ngo["lng"],
                "meals_label": (
                    f"{allocated_meals} meals allocated"
                    if is_allocated
                    else f"{kyc_status}"
                ),
                "capacity_label": f"Live capacity: {live_cap} / {base_cap} meals",
                "distance_label": f"{dist_km} km from pickup",
                "color": point_color,
                "radius": point_radius,
            }
        )

        if is_allocated:
            route_arcs.append(
                {
                    "source_lat": p_display_lat,
                    "source_lng": p_display_lng,
                    "target_lat": ngo["lat"],
                    "target_lng": ngo["lng"],
                    "name": f"{pickup_locality} → {ngo['name']}",
                    "role": "Dispatch Route",
                    "locality": ngo["locality"],
                    "meals_label": f"{allocated_meals} meals",
                    "capacity_label": f"Live capacity: {live_cap} / {base_cap}",
                    "distance_label": f"{dist_km} km",
                }
            )

        summary_rows.append(
            {
                "Role": table_role,
                "Location / NGO": ngo["name"],
                "Locality": ngo["locality"],
                "KYC & Status": kyc_status,
                "Allocated Meals": allocated_meals,
                "Live Capacity": live_cap,
                "Base Capacity": base_cap,
                "Distance (km)": dist_km,
                "Open Until": f"{ngo['open_until_hour']:02d}:00",
                "Accepted Food": ", ".join(ngo.get("accepted_types", [])),
                "Simulated Contact": ngo["contact_whatsapp_demo"],
                "_sort_group": sort_group,
            }
        )

    summary_df = (
        pd.DataFrame(summary_rows)
        .sort_values(
            by=["_sort_group", "Allocated Meals", "Distance (km)"],
            ascending=[True, False, True],
        )
        .drop(columns=["_sort_group"])
        .reset_index(drop=True)
    )

    return pd.DataFrame(map_points), pd.DataFrame(route_arcs), summary_df


def render_dispatch_map(map_points_df: pd.DataFrame, route_arcs_df: pd.DataFrame) -> None:
    center_lat = float(map_points_df["lat"].mean())
    center_lng = float(map_points_df["lng"].mean())

    layers: list[pdk.Layer] = []
    if not route_arcs_df.empty:
        layers.append(
            pdk.Layer(
                "ArcLayer",
                data=route_arcs_df,
                get_source_position="[source_lng, source_lat]",
                get_target_position="[target_lng, target_lat]",
                get_source_color=[239, 68, 68, 220],
                get_target_color=[16, 185, 129, 230],
                get_width=4,
                pickable=True,
                auto_highlight=True,
            )
        )

    layers.append(
        pdk.Layer(
            "ScatterplotLayer",
            data=map_points_df,
            get_position="[lng, lat]",
            get_fill_color="color",
            get_radius="radius",
            radius_min_pixels=7,
            radius_max_pixels=26,
            stroked=True,
            get_line_color=[255, 255, 255, 210],
            line_width_min_pixels=1.5,
            pickable=True,
            auto_highlight=True,
        )
    )

    deck = pdk.Deck(
        map_style=None,
        initial_view_state=pdk.ViewState(
            latitude=center_lat,
            longitude=center_lng,
            zoom=11.1,
            pitch=28,
        ),
        layers=layers,
        tooltip={
            "html": (
                "<b>{role}: {name}</b><br/>"
                "Locality: {locality}<br/>"
                "{meals_label}<br/>"
                "{capacity_label}<br/>"
                "{distance_label}"
            ),
            "style": {
                "backgroundColor": "#0f172a",
                "color": "#f8fafc",
                "fontSize": "12px",
                "padding": "8px 10px",
                "borderRadius": "8px",
            },
        },
    )
    st.pydeck_chart(deck, width="stretch", height=420)


def build_whatsapp_handoff_draft(
    language_mode: str,
    pickup_locality: str,
    rec: dict[str, Any],
    selected_allocations: list[dict[str, Any]],
    donor_name: str = "",
    request_id: str | None = None,
    live_mode: bool = False,
) -> str:
    analysis = rec.get("analysis", {})
    dish_summary = analysis.get("dish_summary", "Surplus food")
    food_category = analysis.get("food_category", "cooked_meals")
    safety_notes = analysis.get("safety_notes", "Handle hygienically and distribute promptly.")
    logistics_plan = rec.get("logistics_plan", f"Coordinate pickup from {pickup_locality}.")
    total_meals = sum(int(a.get("meals_allocated", 0)) for a in selected_allocations)
    co2_kg = round(total_meals * 2.5, 1)
    ref_line = f" ({request_id})" if request_id else ""
    donor_label = f"{donor_name}, {pickup_locality}" if donor_name else pickup_locality

    if language_mode == "Hindi (हिन्दी)":
        ngo_lines = "\n".join(
            f"• {a['ngo_name']} ({a['locality']}): {a['meals_allocated']} मील | "
            f"दूरी: {a['distance_km']} किमी | संपर्क (डेमो): {a['contact_whatsapp_demo']}"
            for a in selected_allocations
        )
        header = (
            "[FoodLoop AI पुणे — Twilio WhatsApp Sandbox]"
            if live_mode
            else "[सिमुलेटेड डेमो संदेश — वास्तविक WhatsApp संदेश नहीं भेजा गया]"
        )
        return (
            f"{header}\n\n"
            f"नमस्ते FoodLoop AI पुणे टीम से{ref_line},\n"
            "अतिरिक्त भोजन पिकअप और वितरण की पुष्टि:\n\n"
            f"पिकअप स्थान: {donor_label}, पुणे\n"
            f"भोजन विवरण: {dish_summary} ({food_category})\n"
            f"कुल आवंटित भोजन: {total_meals} मील\n"
            f"अनुमानित CO2 बचत: {co2_kg} kg\n\n"
            "NGO आवंटन:\n"
            f"{ngo_lines}\n\n"
            f"सुरक्षा नोट: {safety_notes}\n"
            f"लॉजिस्टिक्स योजना: {logistics_plan}\n\n"
            "कृपया पिकअप कन्फर्म करने के लिए 'CONFIRMED' (या उपलब्ध न होने पर 'UNAVAILABLE') रिप्लाई करें।\n"
            "— FoodLoop AI (ह्यूमन-अप्रूव्ड डिस्पैच)"
        )

    if language_mode == "Marathi (मराठी)":
        ngo_lines = "\n".join(
            f"• {a['ngo_name']} ({a['locality']}): {a['meals_allocated']} जेवण | "
            f"अंतर: {a['distance_km']} किमी | संपर्क (डेमो): {a['contact_whatsapp_demo']}"
            for a in selected_allocations
        )
        header = (
            "[FoodLoop AI पुणे — Twilio WhatsApp Sandbox]"
            if live_mode
            else "[सिम्युलेटेड डेमो संदेश — कोणताही प्रत्यक्ष WhatsApp संदेश पाठवलेला नाही]"
        )
        return (
            f"{header}\n\n"
            f"नमस्कार, FoodLoop AI पुणे टीमकडून{ref_line},\n"
            "अतिरिक्त अन्न संकलन आणि वितरणाची माहिती:\n\n"
            f"पिकअप ठिकाण: {donor_label}, पुणे\n"
            f"अन्नाचा तपशील: {dish_summary} ({food_category})\n"
            f"एकूण वाटप केलेले जेवण: {total_meals}\n"
            f"अंदाजित CO2 बचत: {co2_kg} kg\n\n"
            "NGO वाटप तपशील:\n"
            f"{ngo_lines}\n\n"
            f"सुरक्षितता सूचना: {safety_notes}\n"
            f"वाहतूक योजना: {logistics_plan}\n\n"
            "पिकअप निश्चित करण्यासाठी कृपया 'CONFIRMED' (किंवा उपलब्ध नसल्यास 'UNAVAILABLE') रिप्लाय करा.\n"
            "— FoodLoop AI (मानवी मंजुरीसह डिस्पॅच)"
        )

    ngo_lines = "\n".join(
        f"• {a['ngo_name']} ({a['locality']}): {a['meals_allocated']} meals | "
        f"Distance: {a['distance_km']} km | Demo Contact: {a['contact_whatsapp_demo']}"
        for a in selected_allocations
    )
    header = (
        "[FoodLoop AI Pune — Twilio WhatsApp Sandbox]"
        if live_mode
        else "[SIMULATED DEMO DRAFT — Placeholder numbers only, no live WhatsApp message sent]"
    )
    return (
        f"{header}\n\n"
        f"Hello from FoodLoop AI Pune{ref_line},\n"
        "Surplus food rescue handoff ready for dispatch:\n\n"
        f"Pickup Location: {donor_label}, Pune\n"
        f"Food Summary: {dish_summary} ({food_category})\n"
        f"Allocated Meals: {total_meals} meals\n"
        f"Est. CO2 Saved: {co2_kg} kg\n\n"
        "Allocated NGO Partner(s):\n"
        f"{ngo_lines}\n\n"
        f"Safety Note: {safety_notes}\n"
        f"Logistics Plan: {logistics_plan}\n\n"
        "Reply 'CONFIRMED' to lock in pickup (or 'UNAVAILABLE' to release capacity).\n"
        "— FoodLoop AI (Human-Gated Dispatch)"
    )


def set_active_portal(portal_key: str) -> None:
    st.session_state["active_portal"] = portal_key


def sync_dispatch_tab() -> None:
    selected = st.session_state.get("_dispatch_tab_radio")
    if selected in DISPATCH_TABS:
        st.session_state["dispatch_tab"] = selected


def set_dispatch_tab(tab_name: str) -> None:
    if tab_name in DISPATCH_TABS:
        st.session_state["dispatch_tab"] = tab_name
        st.session_state["_dispatch_tab_radio"] = tab_name


def render_ngo_partner_portal(
    ngos: list[dict[str, Any]],
    eligible_ngos: list[dict[str, Any]],
    pending_kyc_ngos: list[dict[str, Any]],
    total_live_capacity: int,
    language_mode: str,
    twilio_cfg: dict[str, Any],
    twilio_test_phone: str,
    twilio_content_sid: str,
) -> None:
    stale_count = sum(1 for n in ngos if n.get("capacity_stale", False))
    st.markdown(
        """
        <div class="portal-banner">
            <div class="section-eyebrow">Shelter Self-Service Portal</div>
            <div class="portal-banner-title">NGO Partner Portal</div>
            <p class="portal-banner-sub">
                Shelters update tonight's live meal availability via 1-tap check-in or submit new partner
                registrations. Every newly registered NGO starts as <strong>Pending Admin KYC</strong> until
                verified in the <strong>Surplus Admin Portal</strong>.
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Verified & Open Tonight", f"{len(eligible_ngos)} / {len(ngos)}")
    k2.metric("Open Meal Capacity", f"{total_live_capacity} meals")
    k3.metric("Pending Admin KYC", len(pending_kyc_ngos))
    k4.metric("Stale Check-Ins (>24h)", stale_count)

    st.divider()
    checkin_col, register_col = st.columns(2, gap="large")

    with checkin_col:
        with st.container(border=True):
            st.markdown('<div class="section-eyebrow">Live Shelter Availability</div>', unsafe_allow_html=True)
            st.subheader("Daily NGO Check-In")
            st.caption(
                "Simulates each shelter's daily WhatsApp / portal check-in. Live capacity updates immediately "
                "feed Gemini dispatch matching and anti-double-booking guardrails."
            )

            ngo_labels = {
                (
                    f"{'[Verified] ' if n.get('verified', True) else '[Pending KYC] '}"
                    f"{n['name']} — {n['locality']} ({n['remaining_capacity_meals']} meals)"
                ): n["id"]
                for n in ngos
            }
            selected_label = st.selectbox(
                "Select Your NGO / Shelter",
                list(ngo_labels.keys()),
                key="portal_checkin_ngo_selector",
            )
            sel_id = ngo_labels[selected_label]
            sel_ngo = next(n for n in ngos if n["id"] == sel_id)

            is_ver = bool(sel_ngo.get("verified", True))
            is_open = bool(sel_ngo.get("is_open_today", True))
            is_stale = bool(sel_ngo.get("capacity_stale", False))

            ver_badge = (
                '<span class="trace-badge" style="color:#34D399; background:rgba(16,185,129,0.18);">KYC VERIFIED</span>'
                if is_ver
                else '<span class="trace-badge" style="color:#FBBF24; background:rgba(245,158,11,0.18);">PENDING ADMIN KYC</span>'
            )
            open_badge = (
                '<span class="trace-badge" style="color:#34D399; background:rgba(16,185,129,0.16);">OPEN TONIGHT</span>'
                if is_open
                else '<span class="trace-badge" style="color:#F87171; background:rgba(239,68,68,0.18);">CLOSED TONIGHT</span>'
            )
            fresh_badge = (
                '<span class="trace-badge" style="color:#FBBF24; background:rgba(245,158,11,0.18);">STALE &gt;24H</span>'
                if is_stale
                else '<span class="trace-badge" style="color:#60A5FA; background:rgba(59,130,246,0.18);">CONFIRMED FRESH</span>'
            )
            st.markdown(
                f"""
                <div style="display:flex; flex-wrap:wrap; gap:0.45rem; margin:0.35rem 0 0.55rem 0;">
                    {ver_badge} {open_badge} {fresh_badge}
                </div>
                <div class="queue-meta">
                    Reg ID: <code>{html.escape(str(sel_ngo.get('registration_id', '—')))}</code> ·
                    Accepted Food: <code>{html.escape(', '.join(sel_ngo.get('accepted_types', [])))}</code>
                </div>
                """,
                unsafe_allow_html=True,
            )

            if not is_ver:
                st.warning(
                    "This shelter is **awaiting Surplus Admin KYC approval**. You can still prepare your "
                    "daily capacity below, and once approved in the **Surplus Admin Portal**, dispatches "
                    "will automatically unlock."
                )

            st.caption("Quick 1-Tap Capacity Update (Simulated WhatsApp Reply):")
            qb1, qb2, qb3, qb4 = st.columns(4)
            for qcol, qlabel, qval in [
                (qb1, "Full (0)", 0),
                (qb2, "50 meals", 50),
                (qb3, "100 meals", 100),
                (qb4, "150 meals", 150),
            ]:
                with qcol:
                    if st.button(qlabel, key=f"portal_qcap_{sel_id}_{qval}", width="stretch"):
                        update_ngo_checkin(
                            sel_id,
                            remaining_capacity_meals=qval,
                            is_open_today=True,
                        )
                        st.session_state.pop(f"portal_chk_cap_{sel_id}", None)
                        st.session_state.pop(f"portal_chk_open_{sel_id}", None)
                        st.session_state["flash_success"] = (
                            f"Check-in saved for {sel_ngo['name']}: {qval} meals available tonight."
                        )
                        st.rerun()

            new_cap = st.number_input(
                "Remaining Meals Tonight",
                min_value=0,
                max_value=500,
                value=int(sel_ngo["remaining_capacity_meals"]),
                step=5,
                key=f"portal_chk_cap_{sel_id}",
            )
            new_hour = st.slider(
                "Open Until (24h)",
                min_value=18,
                max_value=23,
                value=max(18, min(23, int(sel_ngo["open_until_hour"]))),
                key=f"portal_chk_hr_{sel_id}",
            )
            new_open = st.checkbox(
                "Open to Receive Food Tonight",
                value=is_open,
                key=f"portal_chk_open_{sel_id}",
            )

            if st.button(
                "Save Daily Check-In",
                key=f"portal_save_chk_{sel_id}",
                type="primary",
                width="stretch",
            ):
                update_ngo_checkin(
                    sel_id,
                    remaining_capacity_meals=int(new_cap),
                    open_until_hour=int(new_hour),
                    is_open_today=new_open,
                    mark_stale=False,
                )
                st.session_state["flash_success"] = (
                    f"Saved check-in for {sel_ngo['name']} ({int(new_cap)} meals, "
                    f"{'Open' if new_open else 'Closed'} until {int(new_hour):02d}:00)."
                )
                st.rerun()

            wa_checkin_ready = twilio_cfg["configured"] and not is_placeholder_number(
                twilio_test_phone
            )
            if st.button(
                "Send Daily Check-In Prompt via WhatsApp",
                key=f"portal_send_wa_chk_{sel_id}",
                disabled=not wa_checkin_ready,
                width="stretch",
                help=(
                    f"Sends a real WhatsApp check-in prompt to {mask_phone_for_display(twilio_test_phone)} via Twilio Sandbox"
                    if wa_checkin_ready
                    else "Configure Twilio keys in .env and set your Sandbox test phone to send live WhatsApp prompts"
                ),
            ):
                prompt_text = build_daily_checkin_prompt(sel_ngo, language_mode=language_mode)
                wa_res = send_whatsapp_message(
                    to_number=twilio_test_phone,
                    body=prompt_text,
                    context_label="daily_ngo_checkin",
                    ngo_id=sel_id,
                    content_sid=twilio_content_sid,
                    content_variables={
                        "1": f"FoodLoop Check-In: {sel_ngo['name'].replace(' (Demo)', '')} ({sel_ngo['remaining_capacity_meals']} meals)",
                        "2": f"Open until {int(sel_ngo['open_until_hour']):02d}:00 - Reply CAP/CLOSED",
                    },
                )
                if wa_res["ok"]:
                    st.session_state["flash_success"] = (
                        f"Live WhatsApp check-in sent to `{mask_phone_for_display(wa_res['to'])}` (SID: `{wa_res['sid']}`)."
                    )
                    st.rerun()
                else:
                    st.error(wa_res["error"])

    with register_col:
        with st.container(border=True):
            st.markdown('<div class="section-eyebrow">New Partner Onboarding</div>', unsafe_allow_html=True)
            st.subheader("Register Your Pune NGO / Shelter")
            st.caption(
                "Submit your shelter details to join the FoodLoop Pune network. Applications enter "
                "**Pending Admin KYC** and are reviewed by the Surplus Admin."
            )
            with st.form("ngo_self_register_form", clear_on_submit=True):
                ob_name = st.text_input(
                    "NGO / Shelter Name",
                    placeholder="e.g., Wakad Asha Night Shelter",
                )
                ob_contact = st.text_input(
                    "Coordinator / Contact Person",
                    placeholder="e.g., Meera Deshmukh",
                )
                ob_c1, ob_c2 = st.columns(2)
                with ob_c1:
                    ob_locality = st.selectbox("Pune Locality", LOCALITIES)
                with ob_c2:
                    ob_cap = st.number_input(
                        "Daily Meal Capacity", min_value=10, max_value=500, value=75, step=5
                    )
                ob_c3, ob_c4 = st.columns(2)
                with ob_c3:
                    ob_hour = st.slider("Open Until (24h)", min_value=18, max_value=23, value=22)
                with ob_c4:
                    ob_reg = st.text_input(
                        "NGO Darpan / Charity Reg ID",
                        placeholder="e.g., MH-PUNE-2026-08",
                    )
                ob_types = st.multiselect(
                    "Accepted Food Categories",
                    ALL_FOOD_CATEGORIES,
                    default=["cooked_meals", "veg", "packaged"],
                )
                st.info(
                    "**KYC Guardrail:** Self-registered shelters start as **Pending Admin KYC** "
                    "and cannot receive food dispatches until approved in the **Surplus Admin Portal**."
                )
                submitted = st.form_submit_button(
                    "Submit Registration for Admin KYC",
                    type="primary",
                    width="stretch",
                )
                if submitted:
                    if not ob_name.strip():
                        st.error("Please enter an NGO or shelter name.")
                    elif not ob_types:
                        st.error("Select at least one accepted food category.")
                    else:
                        created = onboard_ngo_partner(
                            name=ob_name,
                            locality=ob_locality,
                            capacity_meals=int(ob_cap),
                            accepted_types=ob_types,
                            open_until_hour=int(ob_hour),
                            verified=False,
                            registration_id=ob_reg,
                            contact_person=ob_contact,
                        )
                        st.session_state["flash_success"] = (
                            f"Registration submitted for **{created['name']}** (`{created['id']}`) in "
                            f"{created['locality']}! Status: **Pending Admin KYC** — open "
                            "**Surplus Admin Portal** to review and approve."
                        )
                        st.rerun()

    st.divider()
    st.markdown('<div class="section-eyebrow">Live Partner Registry</div>', unsafe_allow_html=True)
    st.subheader("Pune NGO Partner Status Directory")
    dir_rows = []
    for n in ngos:
        kyc_lbl = "Verified & Live" if n.get("verified", True) else "Pending Admin KYC"
        open_lbl = "Open" if n.get("is_open_today", True) else "Closed"
        dir_rows.append(
            {
                "NGO / Shelter": n["name"],
                "Locality": n["locality"],
                "KYC Status": kyc_lbl,
                "Tonight": open_lbl,
                "Live Capacity": int(n["remaining_capacity_meals"]),
                "Base Capacity": int(n.get("base_capacity_meals", n["remaining_capacity_meals"])),
                "Open Until": f"{int(n['open_until_hour']):02d}:00",
                "Accepted Food": ", ".join(n.get("accepted_types", [])),
                "Reg ID": n.get("registration_id", "—"),
            }
        )
    st.dataframe(
        pd.DataFrame(dir_rows),
        width="stretch",
        hide_index=True,
        column_config={
            "Live Capacity": st.column_config.NumberColumn(format="%d"),
            "Base Capacity": st.column_config.NumberColumn(format="%d"),
        },
    )


def render_surplus_admin_portal(
    ngos: list[dict[str, Any]],
    eligible_ngos: list[dict[str, Any]],
    pending_kyc_ngos: list[dict[str, Any]],
    total_live_capacity: int,
    total_base_capacity: int,
    donor_queue: list[dict[str, Any]],
) -> None:
    approved_plans = load_approved_plans()
    verified_count = sum(1 for n in ngos if n.get("verified", True))

    st.markdown(
        """
        <div class="portal-banner-admin">
            <div class="section-eyebrow" style="color:#FBBF24;">Platform Governance &amp; KYC Control</div>
            <div class="portal-banner-title">Surplus Admin Portal</div>
            <p class="portal-banner-sub">
                Approve or reject NGO registrations submitted through the Partner Portal, enforce KYC &amp;
                freshness compliance across Pune shelters, and audit city-wide rescue dispatches.
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    a1, a2, a3, a4 = st.columns(4)
    a1.metric("Pending KYC Queue", len(pending_kyc_ngos))
    a2.metric("Verified Partners", f"{verified_count} / {len(ngos)}")
    a3.metric("Open Verified Meals", f"{total_live_capacity} / {total_base_capacity}")
    a4.metric("Approved Dispatches", len(approved_plans))

    st.divider()
    st.markdown('<div class="section-eyebrow" style="color:#FBBF24;">Onboarding Review Queue</div>', unsafe_allow_html=True)
    st.subheader(f"Pending NGO KYC Approvals ({len(pending_kyc_ngos)})")

    if not pending_kyc_ngos:
        with st.container(border=True):
            st.success(
                "Zero pending KYC applications — all registered Pune NGO partners are verified. "
                "To test the admin approval flow, register a new shelter in **NGO Partner Portal** "
                "(or revoke KYC on an existing NGO below)."
            )
    else:
        st.caption(
            "Unverified shelters are automatically blocked by the Python KYC guardrail in the Dispatch Console "
            "until an admin approves them below."
        )
        for pending in pending_kyc_ngos:
            pid = pending["id"]
            is_custom = bool(pending.get("is_custom", False))
            with st.container(border=True):
                info_c, act_c1, act_c2 = st.columns([3.6, 1.35, 1.25], vertical_alignment="center")
                with info_c:
                    source_tag = (
                        '<span class="trace-badge" style="color:#60A5FA; background:rgba(59,130,246,0.18);">NEW REGISTRATION</span>'
                        if is_custom
                        else '<span class="trace-badge" style="color:#F87171; background:rgba(239,68,68,0.18);">KYC SUSPENDED</span>'
                    )
                    submitted_str = pending.get("submitted_at") or pending.get("kyc_reviewed_at") or "Baseline"
                    contact_person = pending.get("contact_person", "Shelter Coordinator")
                    st.markdown(
                        f"""
                        <div class="trace-header">
                            <span class="trace-stage">{html.escape(str(pending['name']))} <span style="color:#94A3B8; font-weight:500;">({html.escape(str(pid))})</span></span>
                            <span>
                                <span class="trace-badge" style="color:#FBBF24; background:rgba(245,158,11,0.2);">PENDING KYC</span>
                                {source_tag}
                            </span>
                        </div>
                        <div class="kyc-chip-row">
                            <span class="kyc-chip">Locality: {html.escape(str(pending['locality']))}</span>
                            <span class="kyc-chip">Reg ID: {html.escape(str(pending.get('registration_id', '—')))}</span>
                            <span class="kyc-chip">Contact: {html.escape(str(contact_person))}</span>
                            <span class="kyc-chip">Capacity: {int(pending['remaining_capacity_meals'])} meals/night</span>
                            <span class="kyc-chip">Open until {int(pending['open_until_hour']):02d}:00</span>
                            <span class="kyc-chip">Food: {html.escape(', '.join(pending.get('accepted_types', [])))}</span>
                        </div>
                        <div class="queue-meta" style="margin-top:0.45rem;">
                            Demo Contact: <code>{html.escape(str(pending.get('contact_whatsapp_demo', '—')))}</code> ·
                            Submitted / Updated: {html.escape(str(submitted_str))}
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )
                with act_c1:
                    if st.button(
                        "Approve KYC",
                        key=f"admin_approve_kyc_{pid}",
                        type="primary",
                        width="stretch",
                    ):
                        approved_ngo = approve_ngo_kyc(pid)
                        if approved_ngo:
                            st.session_state["flash_success"] = (
                                f"Admin KYC Approved for **{approved_ngo['name']}** (`{pid}`)! "
                                "It is now live and eligible for Gemini surplus matching in **Dispatch Console**."
                            )
                            st.rerun()
                with act_c2:
                    reject_lbl = "Reject & Remove" if is_custom else "Keep Blocked"
                    if st.button(
                        reject_lbl,
                        key=f"admin_reject_kyc_{pid}",
                        type="secondary",
                        disabled=not is_custom,
                        width="stretch",
                        help=(
                            "Rejects this application and removes it from the partner directory"
                            if is_custom
                            else "Seed NGOs stay in the directory with KYC disabled until reinstated"
                        ),
                    ):
                        outcome = reject_or_revoke_ngo_kyc(pid, remove_if_custom=True)
                        if outcome.get("ok"):
                            st.session_state["flash_success"] = (
                                f"Rejected and removed NGO application **{outcome['ngo_name']}** (`{pid}`)."
                            )
                            st.rerun()

    st.divider()
    st.markdown('<div class="section-eyebrow">Network Compliance &amp; Controls</div>', unsafe_allow_html=True)
    st.subheader("Verified NGO Network Governance")

    gov_ctrl_col, gov_dir_col = st.columns([1.05, 1.95], gap="large")
    with gov_ctrl_col:
        with st.container(border=True):
            st.markdown("#### Quick Admin Actions")
            st.caption(
                "Manage KYC status, simulate stale (>24h) check-ins, or toggle shelter availability to "
                "test deterministic Python guardrails."
            )
            gov_labels = {
                f"{'[Verified]' if n.get('verified', True) else '[Pending KYC]'} {n['name']} ({n['locality']})": n["id"]
                for n in ngos
            }
            gov_selected = st.selectbox(
                "Select NGO Partner to Manage",
                list(gov_labels.keys()),
                key="admin_gov_ngo_selector",
            )
            gov_id = gov_labels[gov_selected]
            gov_ngo = next(n for n in ngos if n["id"] == gov_id)
            gov_ver = bool(gov_ngo.get("verified", True))
            gov_open = bool(gov_ngo.get("is_open_today", True))
            gov_stale = bool(gov_ngo.get("capacity_stale", False))

            st.caption(
                f"ID: `{gov_id}` · Reg: `{gov_ngo.get('registration_id', '—')}` · "
                f"Capacity: **{gov_ngo['remaining_capacity_meals']}/{gov_ngo.get('base_capacity_meals', gov_ngo['remaining_capacity_meals'])}**"
            )

            g_btn1, g_btn2 = st.columns(2)
            with g_btn1:
                if gov_ver:
                    if st.button(
                        "Revoke KYC",
                        key=f"admin_revoke_{gov_id}",
                        width="stretch",
                        help="Suspends KYC so the Python guardrail blocks dispatches to this NGO",
                    ):
                        reject_or_revoke_ngo_kyc(gov_id, remove_if_custom=False)
                        st.session_state["flash_success"] = (
                            f"KYC suspended for **{gov_ngo['name']}** — moved to Pending KYC Queue and blocked from dispatch."
                        )
                        st.rerun()
                else:
                    if st.button(
                        "Approve KYC",
                        key=f"admin_reinstate_{gov_id}",
                        type="primary",
                        width="stretch",
                    ):
                        approve_ngo_kyc(gov_id)
                        st.session_state["flash_success"] = (
                            f"KYC approved for **{gov_ngo['name']}** — now eligible for dispatch."
                        )
                        st.rerun()
            with g_btn2:
                if gov_stale:
                    if st.button("Mark Fresh", key=f"admin_fresh_{gov_id}", width="stretch"):
                        update_ngo_checkin(gov_id, mark_stale=False)
                        st.session_state["flash_success"] = (
                            f"Marked **{gov_ngo['name']}** check-in as confirmed fresh."
                        )
                        st.rerun()
                else:
                    if st.button("Mark Stale", key=f"admin_stale_{gov_id}", width="stretch"):
                        update_ngo_checkin(gov_id, mark_stale=True)
                        st.session_state["flash_success"] = (
                            f"Marked **{gov_ngo['name']}** check-in as stale (>24h) to test freshness guardrail."
                        )
                        st.rerun()

            toggle_open_lbl = "Force Close Tonight" if gov_open else "Re-Open Tonight"
            if st.button(toggle_open_lbl, key=f"admin_toggle_open_{gov_id}", width="stretch"):
                update_ngo_checkin(gov_id, is_open_today=not gov_open)
                st.session_state["flash_success"] = (
                    f"Updated **{gov_ngo['name']}** tonight status to **{'Open' if not gov_open else 'Closed'}**."
                )
                st.rerun()

            st.divider()
            st.caption("Demo Environment Maintenance:")
            m_col1, m_col2 = st.columns(2)
            with m_col1:
                if st.button("Reset NGOs", key="admin_reset_ngos_btn", width="stretch"):
                    reset_live_capacities(keep_custom_ngos=False)
                    st.session_state["flash_success"] = (
                        "Reset all Pune NGO capacities, KYC statuses, and custom registrations to baseline."
                    )
                    st.rerun()
            with m_col2:
                if st.button(
                    "Clear Queue",
                    key="admin_clear_queue_btn",
                    disabled=len(donor_queue) == 0,
                    width="stretch",
                ):
                    clear_donor_queue()
                    st.session_state["flash_success"] = "Cleared all tickets in the incoming donor queue."
                    st.rerun()

    with gov_dir_col:
        gov_rows = []
        for n in ngos:
            gov_rows.append(
                {
                    "ID": n["id"],
                    "NGO / Shelter": n["name"],
                    "Locality": n["locality"],
                    "Reg ID": n.get("registration_id", "—"),
                    "KYC": "Verified" if n.get("verified", True) else "Pending",
                    "Status": "Open" if n.get("is_open_today", True) else "Closed",
                    "Freshness": "Stale (>24h)" if n.get("capacity_stale", False) else "Fresh",
                    "Live / Base": f"{int(n['remaining_capacity_meals'])} / {int(n.get('base_capacity_meals', n['remaining_capacity_meals']))}",
                    "Accepted Food": ", ".join(n.get("accepted_types", [])),
                }
            )
        st.dataframe(pd.DataFrame(gov_rows), width="stretch", hide_index=True, height=380)

    st.divider()
    wa_logs = load_whatsapp_log()
    audit_col1, audit_col2 = st.columns(2, gap="large")
    with audit_col1:
        with st.expander(f"Approved Dispatches Audit ({len(approved_plans)} total)", expanded=False):
            if not approved_plans:
                st.caption("No approved dispatches logged yet.")
            else:
                compact_plans = [
                    {
                        "Dispatch": p.get("plan_id") or "—",
                        "Approved At": p.get("approved_at", "—"),
                        "Locality": p.get("context", {}).get("pickup_locality", "—"),
                        "Meals": p.get("validation", {}).get("total_allocated", 0),
                        "Status": p.get("status", "APPROVED_BY_HUMAN"),
                    }
                    for p in reversed(approved_plans[-12:])
                ]
                st.dataframe(pd.DataFrame(compact_plans), width="stretch", hide_index=True)
    with audit_col2:
        with st.expander(f"Twilio WhatsApp Activity Log ({len(wa_logs)} messages)", expanded=False):
            if not wa_logs:
                st.caption("No Twilio WhatsApp messages sent or received yet.")
            else:
                st.dataframe(
                    pd.DataFrame(mask_wa_logs_for_display(list(reversed(wa_logs[-12:])))),
                    width="stretch",
                    hide_index=True,
                )


# ── App Bootstrap ──────────────────────────────────────────────────────────────
inject_custom_css()
init_session_state()

ngos = load_ngos()
donor_queue = load_donor_queue()
twilio_cfg = get_twilio_config()
active_queue = [q for q in donor_queue if q.get("status") != "APPROVED_BY_HUMAN"]
eligible_ngos = [
    n for n in ngos if n.get("verified", True) and n.get("is_open_today", True)
]
pending_kyc_ngos = [n for n in ngos if not n.get("verified", True)]
total_live_capacity = sum(int(n["remaining_capacity_meals"]) for n in eligible_ngos)
total_base_capacity = sum(int(n.get("base_capacity_meals", n["remaining_capacity_meals"])) for n in ngos)

cap_pct = min(max((total_live_capacity / total_base_capacity) * 100.0 if total_base_capacity else 0.0, 0.0), 100.0)
wa_status_text = "Twilio Live" if twilio_cfg["configured"] else "Simulated"
wa_dot_html = '<span class="live-dot"></span>' if twilio_cfg["configured"] else '<span class="amber-dot"></span>'

st.markdown(
    f"""
    <div class="hero-card">
        <div class="hero-grid">
            <div>
                <div class="hero-brand-row">
                    <div class="hero-logo-shell">{render_logo_svg(54)}</div>
                    <div>
                        <div class="hero-kicker"><span class="live-dot"></span>Pune Rescue OS · Multi-Agent Dispatch</div>
                        <div class="hero-title">FoodLoop AI</div>
                    </div>
                </div>
                <p class="hero-sub">
                    Zero-waste surplus food coordination for Pune — combining multilingual Gemini intelligence,
                    deterministic Python KYC &amp; anti-double-booking guardrails, and human-gated two-way WhatsApp dispatch.
                </p>
                <div class="pill-row">
                    <span class="pill pill-green">Gemini recommends → Python validates → Human approves</span>
                    <span class="pill">English · हिन्दी · मराठी</span>
                    <span class="pill pill-amber">{wa_dot_html} WhatsApp: {wa_status_text}</span>
                </div>
            </div>
            <div class="pulse-panel">
                <div class="pulse-top">
                    <span class="pulse-label"><span class="live-dot"></span>Live Network Pulse</span>
                    <span class="pulse-city">Pune, IN</span>
                </div>
                <div class="pulse-big">{total_live_capacity} <span>/ {total_base_capacity} meals open</span></div>
                <div class="pulse-bar-track">
                    <div class="pulse-bar-fill" style="width:{cap_pct:.1f}%;"></div>
                </div>
                <div class="pulse-stats">
                    <div>
                        <div class="pulse-stat-val">{len(eligible_ngos)} / {len(ngos)}</div>
                        <div class="pulse-stat-lbl">Verified NGOs</div>
                    </div>
                    <div>
                        <div class="pulse-stat-val">{len(active_queue)}</div>
                        <div class="pulse-stat-lbl">Queued Donors</div>
                    </div>
                    <div>
                        <div class="pulse-stat-val">{cap_pct:.0f}%</div>
                        <div class="pulse-stat-lbl">Headroom</div>
                    </div>
                </div>
            </div>
        </div>
    </div>
    """,
    unsafe_allow_html=True,
)

# ── 3-Portal Workspace Switcher ────────────────────────────────────────────────
active_portal = st.session_state.get("active_portal", "dispatch")
admin_btn_label = (
    f"Surplus Admin Portal · {len(pending_kyc_ngos)} Pending KYC"
    if pending_kyc_ngos
    else "Surplus Admin Portal"
)

with st.container(border=True):
    sw1, sw2, sw3 = st.columns(3)
    with sw1:
        st.button(
            "Dispatch Console",
            key="portal_switch_dispatch",
            on_click=set_active_portal,
            args=("dispatch",),
            type="primary" if active_portal == "dispatch" else "secondary",
            width="stretch",
            help="Coordinator surplus intake, Gemini matching, Pune map, and human approval",
        )
    with sw2:
        st.button(
            "NGO Partner Portal",
            key="portal_switch_ngo",
            on_click=set_active_portal,
            args=("ngo_portal",),
            type="primary" if active_portal == "ngo_portal" else "secondary",
            width="stretch",
            help="Shelter daily meal check-in and new NGO partner registration",
        )
    with sw3:
        st.button(
            admin_btn_label,
            key="portal_switch_admin",
            on_click=set_active_portal,
            args=("admin_portal",),
            type="primary" if active_portal == "admin_portal" else "secondary",
            width="stretch",
            help="Review & approve pending NGO KYC registrations and manage network governance",
        )

# Fixed flash placeholder + floating toast so feedback is always visible even when scrolled down
flash_slot = st.empty()
flash_msg = st.session_state.pop("flash_success", None)
if flash_msg:
    flash_slot.success(flash_msg)
    st.toast(flash_msg)

# ── Sidebar Controls ───────────────────────────────────────────────────────────
with st.sidebar:
    st.markdown(
        f"""
        <div class="sidebar-brand">
            {render_logo_svg(36)}
            <div>
                <div class="sidebar-brand-title">FoodLoop AI</div>
                <div class="sidebar-brand-sub">Pune Surplus Rescue Ops</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.markdown('<div class="section-eyebrow">Dispatch Controls</div>', unsafe_allow_html=True)
    language_mode = st.selectbox(
        "Input & Handoff Language",
        LANGUAGES,
        key="language_mode",
        on_change=on_language_change,
    )
    model_name = st.selectbox("Gemini Model", MODELS, key="model_name")
    pickup_locality = st.selectbox(
        "Pickup Locality (Pune)",
        LOCALITIES,
        key="pickup_locality",
    )
    meals_hint = st.number_input(
        "Estimated Surplus Meals",
        min_value=5,
        max_value=1000,
        step=5,
        key="meals_hint",
    )

    st.divider()
    key_ok = bool(os.getenv("GEMINI_API_KEY", "").strip())
    if key_ok:
        st.success("Gemini API Key: Loaded")
    else:
        st.error("Gemini API Key: Missing in `.env`")

    if twilio_cfg["configured"]:
        st.success("Twilio WhatsApp Sandbox: Live")
        env_recipient = twilio_cfg.get("test_recipient", "")
        env_template = twilio_cfg.get("content_sid", "")
        st.caption(
            f"Server config hidden · Recipient: "
            f"`{mask_phone_for_display(env_recipient) if env_recipient else 'not set'}` · "
            f"Template: `{'loaded' if env_template else 'none'}`"
        )
        with st.expander("Override Sandbox Settings (Optional)", expanded=False):
            twilio_phone_override = st.text_input(
                "Sandbox Recipient Phone (E.164)",
                key="twilio_test_phone",
                placeholder="Leave blank to use server default",
                help="Optional session override. Leave blank to silently use TWILIO_TEST_RECIPIENT from server env.",
            )
            twilio_sid_override = st.text_input(
                "Template ContentSid (HX..., optional)",
                key="twilio_content_sid",
                placeholder="Leave blank to use server default",
                help="Optional session override. Leave blank to silently use TWILIO_CONTENT_SID from server env.",
            )
        twilio_test_phone = (twilio_phone_override or "").strip() or env_recipient
        twilio_content_sid = (twilio_sid_override or "").strip() or env_template
    else:
        twilio_test_phone = st.session_state.get("twilio_test_phone", "") or twilio_cfg.get("test_recipient", "")
        twilio_content_sid = st.session_state.get("twilio_content_sid", "") or twilio_cfg.get("content_sid", "")
        st.info(
            "WhatsApp Mode: Simulated Demo\n\n"
            "Add `TWILIO_ACCOUNT_SID` & `TWILIO_AUTH_TOKEN` to `.env` for live Twilio Sandbox messages.",
        )

    st.subheader("Live Pune NGO Capacities")
    st.caption(
        f"**{total_live_capacity} / {total_base_capacity} meals** open & verified · "
        f"**{len(eligible_ngos)}/{len(ngos)}** NGOs active · **{len(active_queue)}** queued"
    )
    with st.expander("View Per-NGO Live Capacity", expanded=False):
        for ngo in ngos:
            live_c = int(ngo["remaining_capacity_meals"])
            base_c = int(ngo.get("base_capacity_meals", live_c))
            pct = min(max((live_c / base_c) if base_c > 0 else 0.0, 0.0), 1.0)
            is_verified = bool(ngo.get("verified", True))
            is_open = bool(ngo.get("is_open_today", True))
            is_stale = bool(ngo.get("capacity_stale", False))

            if not is_verified:
                tag = "[KYC]"
                bar_color = "#64748B"
            elif not is_open:
                tag = "[Closed]"
                bar_color = "#64748B"
            elif live_c == 0:
                tag = "[Full]"
                bar_color = "#EF4444"
            elif is_stale:
                tag = "[Stale]"
                bar_color = "#F59E0B"
            elif pct <= 0.4:
                tag = "[Low]"
                bar_color = "#F59E0B"
            else:
                tag = "[Open]"
                bar_color = "#10B981"

            st.caption(
                f"{tag} **{ngo['locality']}** — {live_c}/{base_c} meals "
                f"({ngo['name'].replace(' (Demo)', '')})"
            )
            st.markdown(
                f"""
                <div style="width:100%; height:8px; border-radius:999px;
                            background:rgba(148,163,184,0.22); overflow:hidden;
                            margin-top:-0.45rem; margin-bottom:0.65rem;">
                    <div style="width:{pct * 100:.1f}%; height:100%;
                                background:{bar_color}; border-radius:999px;"></div>
                </div>
                """,
                unsafe_allow_html=True,
            )

    r1, r2 = st.columns(2)
    with r1:
        if st.button(
            "Reset NGOs",
            key="reset_caps_btn",
            width="stretch",
            help="Reset live capacities, check-ins, and custom onboarded NGOs back to baseline",
        ):
            reset_live_capacities(keep_custom_ngos=False)
            st.session_state["flash_success"] = (
                "Live Pune NGO capacities, check-ins, and directory reset to baseline."
            )
            st.rerun()
    with r2:
        if st.button(
            "Clear Queue",
            key="clear_queue_btn",
            disabled=len(donor_queue) == 0,
            width="stretch",
            help="Clear the simulated donor incoming queue",
        ):
            clear_donor_queue()
            st.session_state["flash_success"] = "Incoming donor queue cleared."
            st.rerun()

    st.caption(
        "Twilio WhatsApp Sandbox active — real messages only route to your configured test phone."
        if twilio_cfg["configured"]
        else "Simulated Pune hackathon fixture — add Twilio keys to .env to enable live WhatsApp."
    )

# ── Route to Selected Portal ───────────────────────────────────────────────────
if active_portal == "ngo_portal":
    render_ngo_partner_portal(
        ngos=ngos,
        eligible_ngos=eligible_ngos,
        pending_kyc_ngos=pending_kyc_ngos,
        total_live_capacity=total_live_capacity,
        language_mode=language_mode,
        twilio_cfg=twilio_cfg,
        twilio_test_phone=twilio_test_phone,
        twilio_content_sid=twilio_content_sid,
    )
    st.stop()

if active_portal == "admin_portal":
    render_surplus_admin_portal(
        ngos=ngos,
        eligible_ngos=eligible_ngos,
        pending_kyc_ngos=pending_kyc_ngos,
        total_live_capacity=total_live_capacity,
        total_base_capacity=total_base_capacity,
        donor_queue=donor_queue,
    )
    st.stop()

# ── Portal 1: Dispatch Console (3-Step Coordinator Workflow) ──────────────────
has_plan = bool(st.session_state.get("last_result"))
last_ctx_top = st.session_state.get("last_context", {})
last_rid_top = last_ctx_top.get("request_id")
last_approved_top = bool(
    last_rid_top
    and any(
        q.get("request_id") == last_rid_top and q.get("status") == "APPROVED_BY_HUMAN"
        for q in donor_queue
    )
)
s1_cls = "done" if has_plan else "active"
s2_cls = "done" if last_approved_top else ("active" if has_plan else "")
s3_cls = "done" if last_approved_top else ("active" if has_plan else "")
s1_icon = "✓" if s1_cls == "done" else "1"
s2_icon = "✓" if s2_cls == "done" else "2"
s3_icon = "✓" if s3_cls == "done" else "3"

st.markdown(
    f"""
    <div class="stepper-bar">
        <div class="step-chip {s1_cls}">
            <span class="step-num">{s1_icon}</span>
            <div>
                <div class="step-title">1. Intake &amp; Multi-Donor Queue</div>
                <div class="step-desc">Capture EN / HI / MR surplus or photo</div>
            </div>
        </div>
        <div class="step-chip {s2_cls}">
            <span class="step-num">{s2_icon}</span>
            <div>
                <div class="step-title">2. AI Trace &amp; Pune Map</div>
                <div class="step-desc">Inspect KYC, food-type &amp; live routes</div>
            </div>
        </div>
        <div class="step-chip {s3_cls}">
            <span class="step-num">{s3_icon}</span>
            <div>
                <div class="step-title">3. Human Gate &amp; WhatsApp</div>
                <div class="step-desc">Reserve meals &amp; confirm NGO pickup</div>
            </div>
        </div>
    </div>
    """,
    unsafe_allow_html=True,
)

# ── Stateful Lazy-Rendered 3-Tab Workflow ──────────────────────────────────────
pending_dispatch_tab = st.session_state.pop("_pending_dispatch_tab", None)
if pending_dispatch_tab in DISPATCH_TABS:
    st.session_state["dispatch_tab"] = pending_dispatch_tab
    st.session_state["_dispatch_tab_radio"] = pending_dispatch_tab

current_dispatch_tab = st.session_state.get("dispatch_tab", DISPATCH_TABS[0])
if current_dispatch_tab not in DISPATCH_TABS:
    current_dispatch_tab = DISPATCH_TABS[0]
    st.session_state["dispatch_tab"] = current_dispatch_tab
if st.session_state.get("_dispatch_tab_radio") not in DISPATCH_TABS:
    st.session_state["_dispatch_tab_radio"] = current_dispatch_tab

active_tab = st.radio(
    "Dispatch Workflow Stage",
    DISPATCH_TABS,
    horizontal=True,
    label_visibility="collapsed",
    key="_dispatch_tab_radio",
    on_change=sync_dispatch_tab,
)
st.session_state["dispatch_tab"] = active_tab

# ── TAB 1: Intake & Plan + Multi-Donor Incoming Queue ──────────────────────────
if active_tab == DISPATCH_TABS[0]:
    st.markdown('<div class="section-eyebrow">One-Click Pune Scenarios</div>', unsafe_allow_html=True)
    st.subheader("Quick Demo Presets")
    st.caption(
        "Pick a realistic Pune surplus scenario to auto-fill donor venue, locality, meal count, and localized details."
    )

    preset_cols = st.columns(len(DEMO_PRESETS))
    for col, (preset_key, preset) in zip(preset_cols, DEMO_PRESETS.items()):
        is_active = st.session_state.get("active_preset") == preset_key
        with col:
            with st.container(border=True):
                st.markdown(
                    f"""
                    <div class="preset-card-head">
                        <span class="preset-tag" style="color:{preset['accent']}; background:{preset['accent']}20; border:1px solid {preset['accent']}38;">{preset['tag']}</span>
                        <span class="preset-loc">{preset['pickup_locality']}</span>
                    </div>
                    <div class="preset-meals">{preset['label']}</div>
                    <div class="preset-sub">{preset['meals_hint']} meals · {preset['donor_name']}</div>
                    """,
                    unsafe_allow_html=True,
                )
                st.button(
                    "✓ Active Scenario" if is_active else "Load Scenario",
                    key=f"preset_btn_{preset_key}",
                    on_click=apply_preset,
                    args=(preset_key,),
                    type="primary" if is_active else "secondary",
                    width="stretch",
                )

    st.markdown('<div class="section-eyebrow" style="margin-top:0.85rem;">Surplus Food Intake</div>', unsafe_allow_html=True)
    with st.container(border=True):
        input_col, photo_col = st.columns([3, 2], gap="large")

        with input_col:
            donor_name = st.text_input(
                "Donor / Venue Name",
                key="donor_name",
                placeholder="e.g., Hinjewadi IT Park Cafeteria",
            )
            description = st.text_area(
                "Surplus Food Description",
                key="description",
                height=120,
                help="Describe dish types, estimated meal count, packaging, and safe holding window.",
            )
            st.session_state["_saved_donor_name"] = donor_name
            st.session_state["_saved_description"] = description
            st.caption(
                f"Active Form Context: **{donor_name or pickup_locality}** · **{pickup_locality}** · "
                f"**~{int(meals_hint)} meals** · **{language_mode}**"
            )

        with photo_col:
            uploaded_photo = st.file_uploader(
                "Optional Food Photo (Multimodal Gemini Vision)",
                type=["png", "jpg", "jpeg", "webp"],
                help="Attach a photo of packed trays or containers for visual food-category verification.",
            )
            if uploaded_photo is not None:
                st.image(uploaded_photo, caption="Attached surplus photo preview", width="stretch")

        action_col1, action_col2 = st.columns(2)
        run_disabled = not description.strip() or not key_ok
        queue_disabled = not description.strip()

        with action_col1:
            if st.button(
                "Run Multi-Agent Recommendation",
                type="primary",
                disabled=run_disabled,
                width="stretch",
            ):
                img_bytes = uploaded_photo.getvalue() if uploaded_photo else None
                img_mime = uploaded_photo.type if uploaded_photo else None
                try:
                    with st.spinner("Running Gemini multi-agent pipeline + live Python guardrail..."):
                        result = run_foodloop_pipeline(
                            description=description,
                            pickup_locality=pickup_locality,
                            meals_hint=int(meals_hint),
                            language_mode=language_mode,
                            image_bytes=img_bytes,
                            image_mime=img_mime,
                            model_name=model_name,
                        )
                        ticket = add_donor_request(
                            donor_name=donor_name,
                            pickup_locality=pickup_locality,
                            meals_hint=int(meals_hint),
                            description=description,
                            language_mode=language_mode,
                            status="PLANNED",
                            result=result,
                        )
                        activate_plan_in_session(
                            result=result,
                            description=description,
                            pickup_locality=pickup_locality,
                            language_mode=language_mode,
                            meals_hint=int(meals_hint),
                            donor_name=ticket["donor_name"],
                            request_id=ticket["request_id"],
                        )
                    st.session_state["_pending_dispatch_tab"] = DISPATCH_TABS[1]
                    st.session_state["flash_success"] = (
                        f"Ticket `{ticket['request_id']}` ({ticket['donor_name']}) planned and verified "
                        "against live NGO capacities. Review the AI trace & map below, then proceed to Human Approval."
                    )
                    st.rerun()
                except Exception as exc:
                    st.error(f"Pipeline execution failed: {exc}")

        with action_col2:
            if st.button(
                "Add to Donor Queue (Submit & Leave)",
                type="secondary",
                disabled=queue_disabled,
                width="stretch",
                help="Simulates a donor submitting surplus food into the shared coordinator queue without blocking.",
            ):
                ticket = add_donor_request(
                    donor_name=donor_name,
                    pickup_locality=pickup_locality,
                    meals_hint=int(meals_hint),
                    description=description,
                    language_mode=language_mode,
                    status="PENDING",
                )
                st.session_state["flash_success"] = (
                    f"Donor ticket `{ticket['request_id']}` ({ticket['donor_name']} · "
                    f"{ticket['meals_hint']} meals in {ticket['pickup_locality']}) added to the incoming queue."
                )
                st.rerun()

    # ── Multi-Donor Incoming Queue Panel ───────────────────────────────────────
    st.divider()
    q_header_col, q_demo_col = st.columns([3, 1.4])
    with q_header_col:
        st.subheader(f"Live Multi-Donor Incoming Queue ({len(active_queue)} active)")
        st.caption(
            "Multiple donors can submit simultaneously into `data/pending_queue.json`. "
            "The coordinator plans and approves tickets against live, deducting NGO capacities."
        )
    with q_demo_col:
        if st.button(
            "Queue 2 Simultaneous Donors",
            key="seed_multi_donor_btn",
            width="stretch",
            help="Adds Donor A (Hinjewadi, 85 meals) and Donor B (Wakad, 80 meals) at the same time to test anti-double-booking.",
        ):
            seed_simultaneous_donors_demo()
            st.session_state["flash_success"] = (
                "Queued 2 simultaneous donors (Hinjewadi 85 meals + Wakad 80 meals) competing near Sahyadri Kitchen (120 cap)!"
            )
            st.rerun()

    if not active_queue:
        st.info(
            "No pending donor tickets in the queue. Use **Add to Donor Queue** above or click "
            "**Queue 2 Simultaneous Donors** to demo concurrent donor intake & anti-double-booking."
        )
    else:
        for ticket in reversed(active_queue):
            rid = ticket["request_id"]
            t_status = ticket.get("status", "PENDING")
            fg, bg = STATUS_COLORS.get(t_status, ("#64748B", "rgba(100, 116, 139, 0.14)"))
            t_result = ticket.get("result")
            conflicts = (
                check_live_capacity_conflicts(
                    t_result["validation"],
                    food_category=t_result.get("recommendation", {})
                    .get("analysis", {})
                    .get("food_category"),
                )
                if isinstance(t_result, dict) and "validation" in t_result
                else []
            )

            with st.container(border=True):
                info_col, btn_col1, btn_col2 = st.columns([4.2, 1.35, 0.55], vertical_alignment="center")
                with info_col:
                    conflict_tag = (
                        ' <span class="trace-badge" style="color:#EF4444; background:rgba(239,68,68,0.16);">CAPACITY CONFLICT</span>'
                        if conflicts
                        else ""
                    )
                    st.markdown(
                        f"""
                        <div class="trace-header">
                            <span class="trace-stage">{html.escape(rid)} · {html.escape(ticket['donor_name'])}</span>
                            <span>
                                <span class="trace-badge" style="color:{fg}; background:{bg};">{html.escape(t_status)}</span>{conflict_tag}
                            </span>
                        </div>
                        <div class="queue-meta">
                            {html.escape(ticket['pickup_locality'])} · ~{int(ticket['meals_hint'])} meals ·
                            {html.escape(ticket['language_mode'])} · {html.escape(ticket.get('submitted_at', ''))}
                        </div>
                        <div class="trace-detail">{html.escape(ticket['description'])}</div>
                        """,
                        unsafe_allow_html=True,
                    )
                with btn_col1:
                    if t_result and not conflicts:
                        if st.button("Open Plan", key=f"open_{rid}", width="stretch"):
                            activate_plan_in_session(
                                result=t_result,
                                description=ticket["description"],
                                pickup_locality=ticket["pickup_locality"],
                                language_mode=ticket["language_mode"],
                                meals_hint=int(ticket["meals_hint"]),
                                donor_name=ticket["donor_name"],
                                request_id=rid,
                            )
                            st.session_state["_pending_dispatch_tab"] = DISPATCH_TABS[1]
                            st.session_state["flash_success"] = (
                                f"Loaded `{rid}` ({ticket['donor_name']}) — viewing Reasoning Trace & Pune Map."
                            )
                            st.rerun()
                    else:
                        btn_label = "Re-Plan" if conflicts else "Plan Dispatch"
                        if st.button(
                            btn_label,
                            key=f"plan_{rid}",
                            type="primary",
                            disabled=not key_ok,
                            width="stretch",
                        ):
                            try:
                                with st.spinner(f"Planning {rid} against live Pune NGO capacities..."):
                                    planned = run_foodloop_pipeline(
                                        description=ticket["description"],
                                        pickup_locality=ticket["pickup_locality"],
                                        meals_hint=int(ticket["meals_hint"]),
                                        language_mode=ticket["language_mode"],
                                        model_name=model_name,
                                    )
                                    update_donor_request(rid, status="PLANNED", result=planned)
                                    activate_plan_in_session(
                                        result=planned,
                                        description=ticket["description"],
                                        pickup_locality=ticket["pickup_locality"],
                                        language_mode=ticket["language_mode"],
                                        meals_hint=int(ticket["meals_hint"]),
                                        donor_name=ticket["donor_name"],
                                        request_id=rid,
                                    )
                                st.session_state["_pending_dispatch_tab"] = DISPATCH_TABS[1]
                                st.session_state["flash_success"] = (
                                    f"Planned `{rid}` ({ticket['donor_name']}) with live capacities — "
                                    "viewing Reasoning Trace & Pune Map."
                                )
                                st.rerun()
                            except Exception as exc:
                                st.error(f"Failed to plan {rid}: {exc}")
                with btn_col2:
                    if st.button("✕", key=f"del_{rid}", width="stretch", help=f"Dismiss {rid}"):
                        remove_donor_request(rid)
                        st.session_state["flash_success"] = f"Removed ticket `{rid}` from the incoming queue."
                        st.rerun()

    # Compact live summary strip if a plan is already loaded in session state
    existing_result = st.session_state.get("last_result")
    if existing_result:
        v = existing_result["validation"]
        r = existing_result["recommendation"]
        ctx_snap = st.session_state.get("last_context", {})
        rid_label = f" ({ctx_snap['request_id']})" if ctx_snap.get("request_id") else ""
        st.divider()
        st.markdown(f"**Active Plan Loaded in Tabs 2 & 3{rid_label}**")
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Guardrail", "PASS" if v["valid"] else "REVIEW")
        m2.metric("Allocated Meals", v["total_allocated"])
        m3.metric("Matched NGOs", len(v["allocations"]))
        m4.metric("Est. CO2 Saved", f"{v['co2_saved_kg']} kg")
        st.caption(
            f"**Category:** `{r['analysis']['food_category']}` · "
            f"**Dish Summary:** {r['analysis']['dish_summary']}"
        )

# ── TAB 2: Reasoning Trace & Map ───────────────────────────────────────────────
elif active_tab == DISPATCH_TABS[1]:
    result = st.session_state.get("last_result")
    if not result:
        st.info(
            "Run a dispatch or plan a queued donor ticket in **Tab 1** to inspect "
            "the multi-agent reasoning trace, pickup-to-NGO map, and live capacity table."
        )
    else:
        rec = result["recommendation"]
        validation = result["validation"]
        ctx = st.session_state.get("last_context", {})
        active_locality = ctx.get("pickup_locality", pickup_locality)
        active_donor = ctx.get("donor_name") or active_locality
        active_rid = ctx.get("request_id")

        if active_rid:
            st.caption(f"Inspecting Ticket **`{active_rid}`** · Donor: **{active_donor}** · Locality: **{active_locality}**")

        live_conflicts_tab2 = check_live_capacity_conflicts(
            validation, food_category=rec["analysis"]["food_category"]
        )
        if live_conflicts_tab2:
            st.error(
                "**Live NGO State Changed Since Planning (Guardrail):**\n- "
                + "\n- ".join(live_conflicts_tab2)
                + "\n\nGo to **Tab 3** (or **Tab 1 Queue**) and click **Re-Plan with Live Capacities**."
            )
        if validation.get("warnings"):
            st.warning(
                "**Freshness / Verification Advisory:**\n- "
                + "\n- ".join(validation["warnings"])
            )

        trace_col, analysis_col = st.columns([3, 2], gap="large")
        with trace_col:
            st.markdown('<div class="section-eyebrow">Agentic Pipeline</div>', unsafe_allow_html=True)
            st.subheader("Live Agent Reasoning Trace")
            steps_html = []
            for step in result["trace"]:
                fg, bg = STATUS_COLORS.get(
                    step["status"], ("#64748B", "rgba(100, 116, 139, 0.14)")
                )
                steps_html.append(
                    f'<div class="trace-step">'
                    f'<span class="trace-node" style="background:{fg};"></span>'
                    f'<div class="trace-header">'
                    f'<span class="trace-stage">{html.escape(str(step["stage"]))}</span>'
                    f'<span class="trace-badge" style="color:{fg}; background:{bg};">{html.escape(str(step["status"]))}</span>'
                    f'</div>'
                    f'<div class="trace-detail">{html.escape(str(step["detail"]))}</div>'
                    f'</div>'
                )
            st.markdown(
                f'<div class="timeline-wrap">{"".join(steps_html)}</div>',
                unsafe_allow_html=True,
            )

        with analysis_col:
            st.markdown('<div class="section-eyebrow">Structured Output</div>', unsafe_allow_html=True)
            st.subheader("Intake & Guardrail Summary")
            analysis = rec["analysis"]
            st.markdown(
                f"""
                <div class="info-card">
                    <div class="info-row">
                        <span class="info-label">Dish Summary</span>
                        <span class="info-val">{html.escape(str(analysis['dish_summary']))}</span>
                    </div>
                    <div class="info-row">
                        <span class="info-label">Food Category</span>
                        <span class="info-val"><code>{html.escape(str(analysis['food_category']))}</code></span>
                    </div>
                    <div class="info-row">
                        <span class="info-label">Estimated Meals</span>
                        <span class="info-val">{int(analysis['estimated_meals'])} meals</span>
                    </div>
                    <div class="info-row">
                        <span class="info-label">Normalized Language</span>
                        <span class="info-val">{html.escape(str(analysis['normalized_language']))}</span>
                    </div>
                    <div class="info-row">
                        <span class="info-label">Safety Notes</span>
                        <span class="info-val">{html.escape(str(analysis['safety_notes']))}</span>
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            if validation["issues"]:
                st.warning(
                    "**Python Validator Flags:**\n- " + "\n- ".join(validation["issues"])
                )
            elif not live_conflicts_tab2:
                st.success(
                    f"Python Guardrail PASSED — {validation['total_allocated']} meals validated "
                    f"across {len(validation['allocations'])} Pune NGO(s) with 0 violations."
                )

        st.divider()
        st.subheader("Pickup vs. Pune NGO Allocation Map")
        unavailable_count = sum(
            1
            for n in ngos
            if (not n.get("verified", True))
            or (not n.get("is_open_today", True))
            or int(n["remaining_capacity_meals"]) <= 0
        )
        standby_count = max(0, len(ngos) - len(validation["allocations"]) - unavailable_count)
        st.markdown(
            f"""
            <div class="legend-bar">
                <span><span class="legend-dot" style="background:#EF4444;"></span><strong>Pickup Origin</strong> ({html.escape(str(active_locality))})</span>
                <span><span class="legend-dot" style="background:#10B981;"></span><strong>Allocated NGO</strong> ({len(validation['allocations'])} matched)</span>
                <span><span class="legend-dot" style="background:#64748B;"></span><strong>Standby NGO</strong> ({standby_count} open)</span>
                <span><span class="legend-dot" style="background:#F59E0B;"></span><strong>Unavailable</strong> ({unavailable_count} closed/unverified/full)</span>
                <span><strong>Arcs</strong>: Pickup → NGO routes</span>
            </div>
            """,
            unsafe_allow_html=True,
        )

        map_points_df, route_arcs_df, summary_df = build_map_and_summary(
            ngos=ngos,
            validation=validation,
            pickup_locality=active_locality,
        )
        render_dispatch_map(map_points_df, route_arcs_df)

        st.subheader("Pickup vs. NGO Allocation Summary Table (Live Capacities & KYC)")
        st.dataframe(
            summary_df,
            width="stretch",
            hide_index=True,
            column_config={
                "Allocated Meals": st.column_config.NumberColumn(format="%d"),
                "Live Capacity": st.column_config.NumberColumn(format="%d"),
                "Base Capacity": st.column_config.NumberColumn(format="%d"),
                "Distance (km)": st.column_config.NumberColumn(format="%.2f km"),
            },
        )
        st.button(
            "Proceed to Human Approval & WhatsApp →",
            key="goto_tab3_from_tab2_btn",
            type="primary",
            on_click=set_dispatch_tab,
            args=(DISPATCH_TABS[2],),
            width="stretch",
        )

# ── TAB 3: Human Approval, Live Re-Validation, WhatsApp Draft & Audit Log ──────
else:
    result = st.session_state.get("last_result")
    if not result:
        st.info("No pending plan in this session yet. Generate or open a donor ticket in **Tab 1**.")
    else:
        rec = result["recommendation"]
        validation = result["validation"]
        ctx = st.session_state.get("last_context", {})
        active_locality = ctx.get("pickup_locality", pickup_locality)
        active_donor = ctx.get("donor_name", "")
        active_rid = ctx.get("request_id")
        ctx_language = ctx.get("language_mode", language_mode)
        ctx_meals_hint = int(ctx.get("meals_hint", rec["analysis"]["estimated_meals"]))

        # Check if this ticket was already approved in the queue
        queue_item = next((q for q in donor_queue if q.get("request_id") == active_rid), None) if active_rid else None
        already_approved = bool(queue_item and queue_item.get("status") == "APPROVED_BY_HUMAN")

        # Live anti-double-booking, KYC, open-status & food-type check against current NGO state
        live_conflicts = (
            []
            if already_approved
            else check_live_capacity_conflicts(
                validation, food_category=rec["analysis"]["food_category"]
            )
        )
        can_approve = validation["valid"] and not live_conflicts and not already_approved

        if active_rid:
            st.caption(
                f"Active Ticket: **`{active_rid}`** · Donor: **{active_donor or active_locality}** · "
                f"Status: **{'APPROVED_BY_HUMAN' if already_approved else 'AWAITING_APPROVAL'}**"
            )

        c1, c2, c3, c4 = st.columns(4)
        guardrail_label = (
            "APPROVED"
            if already_approved
            else ("CONFLICT" if live_conflicts else ("PASS" if validation["valid"] else "REVIEW"))
        )
        c1.metric("Python Guardrail", guardrail_label)
        c2.metric(
            "Validated Meals",
            validation["total_allocated"],
            delta=(
                f"{validation['unallocated_meals']} unallocated"
                if validation.get("unallocated_meals", 0) > 0
                else "100% allocated"
            ),
            delta_color="off",
        )
        c3.metric("NGOs Matched", len(validation["allocations"]))
        c4.metric("Est. CO2 Saved", f"{validation['co2_saved_kg']} kg")

        st.divider()
        plan_col, wa_col = st.columns([1.15, 1], gap="large")

        with plan_col:
            st.markdown('<div class="section-eyebrow">Human-in-the-Loop Gate</div>', unsafe_allow_html=True)
            st.subheader("Dispatch Plan for Review")
            st.markdown(
                f"""
                <div class="info-card">
                    <div class="info-row">
                        <span class="info-label">Dish Analysis</span>
                        <span class="info-val">{html.escape(str(rec['analysis']['dish_summary']))}</span>
                    </div>
                    <div class="info-row">
                        <span class="info-label">Safety Notes</span>
                        <span class="info-val">{html.escape(str(rec['analysis']['safety_notes']))}</span>
                    </div>
                    <div class="info-row">
                        <span class="info-label">Logistics Plan</span>
                        <span class="info-val">{html.escape(str(rec['logistics_plan']))}</span>
                    </div>
                    <div class="info-row">
                        <span class="info-label">Impact Summary</span>
                        <span class="info-val">{html.escape(str(rec['impact_summary']))}</span>
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

            if validation["allocations"]:
                live_ngo_map = {n["id"]: n for n in ngos}
                alloc_rows = []
                for a in validation["allocations"]:
                    live_cap = live_ngo_map.get(a["ngo_id"], {}).get(
                        "remaining_capacity_meals", a["remaining_capacity_meals"]
                    )
                    alloc_rows.append(
                        {
                            "NGO": a["ngo_name"],
                            "Locality": a["locality"],
                            "Allocated": a["meals_allocated"],
                            "Live Capacity Now": live_cap,
                            "Distance (km)": a["distance_km"],
                            "Demo WhatsApp": a["contact_whatsapp_demo"],
                            "Match Rationale": a["rationale"],
                        }
                    )
                st.dataframe(pd.DataFrame(alloc_rows), width="stretch", hide_index=True)
            else:
                st.warning("No valid NGO allocations passed the Python guardrail.")

            if validation.get("warnings") and not already_approved:
                st.warning(
                    "**Freshness Advisory (Confirm Before Dispatch):**\n- "
                    + "\n- ".join(validation["warnings"])
                )

            if already_approved:
                st.success(
                    f"Ticket `{active_rid}` has already been approved and deducted from live NGO capacities."
                )
            elif live_conflicts:
                st.error(
                    "**Double-Booking Prevented (Live Capacity Conflict):**\n- "
                    + "\n- ".join(live_conflicts)
                )
                if st.button(
                    "Re-Plan with Latest Live Capacities",
                    type="primary",
                    disabled=not key_ok,
                    width="stretch",
                ):
                    try:
                        with st.spinner("Re-running Gemini + Python against updated live capacities..."):
                            fallback_desc = st.session_state.get("_saved_description", "")
                            new_result = run_foodloop_pipeline(
                                description=ctx.get("description", fallback_desc),
                                pickup_locality=active_locality,
                                meals_hint=ctx_meals_hint,
                                language_mode=ctx_language,
                                model_name=model_name,
                            )
                            if active_rid:
                                update_donor_request(active_rid, status="PLANNED", result=new_result)
                            activate_plan_in_session(
                                result=new_result,
                                description=ctx.get("description", fallback_desc),
                                pickup_locality=active_locality,
                                language_mode=ctx_language,
                                meals_hint=ctx_meals_hint,
                                donor_name=active_donor,
                                request_id=active_rid,
                            )
                        st.session_state["flash_success"] = (
                            "Plan regenerated using the latest live NGO capacities!"
                        )
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Re-planning failed: {exc}")
            elif validation["issues"]:
                st.error(
                    "Approval is locked until validator issues are resolved:\n- "
                    + "\n- ".join(validation["issues"])
                )

            auto_send_wa = False
            wa_live_ready = twilio_cfg["configured"] and not is_placeholder_number(
                twilio_test_phone
            )
            if wa_live_ready and not already_approved:
                auto_send_wa = st.checkbox(
                    f"Also send live WhatsApp handoff to `{mask_phone_for_display(twilio_test_phone)}` on Approve",
                    value=False,
                    key="auto_send_wa_on_approve",
                )

            if st.button(
                "Approve & Reserve Capacity (Human Gate)",
                type="primary",
                disabled=not can_approve,
                width="stretch",
            ):
                outcome = approve_plan_and_deduct_capacity(
                    record={
                        "context": ctx,
                        "validation": validation,
                        "impact_summary": rec["impact_summary"],
                    },
                    meals_count=max(ctx_meals_hint, int(rec["analysis"]["estimated_meals"])),
                    food_category=rec["analysis"]["food_category"],
                    request_id=active_rid,
                )
                if outcome["approved"]:
                    st.session_state["last_result"]["validation"] = outcome["validation"]
                    wa_note = ""
                    if auto_send_wa and wa_live_ready:
                        live_draft = build_whatsapp_handoff_draft(
                            language_mode=st.session_state.get("whatsapp_draft_language", ctx_language),
                            pickup_locality=active_locality,
                            rec=rec,
                            selected_allocations=outcome["validation"]["allocations"],
                            donor_name=active_donor,
                            request_id=outcome["plan_id"],
                            live_mode=True,
                        )
                        allocs_approved = outcome["validation"]["allocations"]
                        ngo_summary = ", ".join(
                            f"{a['ngo_name'].replace(' (Demo)', '')} ({a['meals_allocated']})"
                            for a in allocs_approved
                        )
                        wa_res = send_whatsapp_message(
                            to_number=twilio_test_phone,
                            body=live_draft,
                            context_label="approved_dispatch_handoff",
                            plan_id=outcome["plan_id"],
                            content_sid=twilio_content_sid,
                            content_variables={
                                "1": f"FoodLoop {outcome['plan_id']}: {outcome['validation']['total_allocated']} meals from {active_locality}",
                                "2": f"{ngo_summary} - Reply CONFIRMED",
                            },
                        )
                        if wa_res["ok"]:
                            wa_note = f" Live WhatsApp sent to `{mask_phone_for_display(wa_res['to'])}` (SID: `{wa_res['sid']}`)."
                        else:
                            wa_note = f" (WhatsApp send warning: {wa_res['error']})"

                    st.session_state["flash_success"] = (
                        f"Dispatch `{outcome['plan_id']}` approved! Reserved "
                        f"{outcome['validation']['total_allocated']} meals from live NGO capacities — "
                        f"awaiting two-way NGO `CONFIRMED` reply below.{wa_note}"
                    )
                    st.rerun()
                else:
                    st.session_state["last_result"]["validation"] = outcome["validation"]
                    st.error(
                        "Approval blocked by live Python re-validation:\n- "
                        + "\n- ".join(outcome["validation"]["issues"])
                    )

        with wa_col:
            st.markdown('<div class="section-eyebrow">Multilingual Dispatch Card</div>', unsafe_allow_html=True)
            wa_mode_label = "Twilio Sandbox Live" if twilio_cfg["configured"] else "Simulated Demo"
            masked_phone_display = mask_phone_for_display(twilio_test_phone)
            wa_status_sub = (
                f"Connected · {masked_phone_display}"
                if (twilio_cfg["configured"] and twilio_test_phone)
                else "WhatsApp Business Preview"
            )
            if twilio_cfg["configured"]:
                st.markdown(
                    f"""
                    <div class="sim-banner-live">
                        <strong>Twilio Sandbox Connected:</strong> Live messages send ONLY to your configured
                        Sandbox test phone (<code>{html.escape(masked_phone_display)}</code>).
                        Synthetic NGO numbers (<code>+91-00000-00xxx</code>) are safely blocked.
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
            else:
                st.markdown(
                    """
                    <div class="sim-banner">
                        <strong>Simulated Demo Only:</strong> Drafts use synthetic placeholder numbers
                        (<code>+91-00000-00xxx</code>) and are <strong>not</strong> sent over WhatsApp.
                        Add Twilio Sandbox keys to <code>.env</code> to send live messages, or copy below.
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

            st.session_state.setdefault(
                "whatsapp_draft_language",
                st.session_state.get("language_mode", LANGUAGES[0]),
            )
            draft_lang = st.selectbox(
                "Handoff Draft Language",
                LANGUAGES,
                key="whatsapp_draft_language",
            )

            allocations = validation.get("allocations", [])
            if allocations:
                target_options = ["All Allocated NGOs (Combined)"] + [
                    f"{a['ngo_name']} ({a['meals_allocated']} meals)" for a in allocations
                ]
                selected_target = (
                    st.selectbox("Target Recipient", target_options, key="whatsapp_target_ngo")
                    if len(allocations) > 1
                    else target_options[1]
                )
                if selected_target == "All Allocated NGOs (Combined)":
                    selected_allocs = allocations
                else:
                    idx = target_options.index(selected_target) - 1
                    selected_allocs = [allocations[idx]]

                whatsapp_draft = build_whatsapp_handoff_draft(
                    language_mode=draft_lang,
                    pickup_locality=active_locality,
                    rec=rec,
                    selected_allocations=selected_allocs,
                    donor_name=active_donor,
                    request_id=active_rid,
                    live_mode=False,
                )
                now_hhmm = datetime.now().strftime("%I:%M %p").lstrip("0")
                wa_draft_html = html.escape(whatsapp_draft).replace("\n", "<br/>")
                wa_card_html = (
                    f'<div class="wa-phone-card">'
                    f'<div class="wa-header-bar">'
                    f'<div class="wa-header-left">'
                    f'{render_logo_svg(32)}'
                    f'<div>'
                    f'<div class="wa-header-title">FoodLoop AI Pune</div>'
                    f'<div class="wa-header-status">{html.escape(wa_status_sub)}</div>'
                    f'</div>'
                    f'</div>'
                    f'<span class="wa-header-pill">{wa_mode_label}</span>'
                    f'</div>'
                    f'<div class="wa-chat-canvas">'
                    f'<div class="wa-bubble">{wa_draft_html}<div class="wa-bubble-meta">{now_hhmm}<span class="wa-ticks">✓✓</span></div></div>'
                    f'</div>'
                    f'</div>'
                )
                st.markdown(wa_card_html, unsafe_allow_html=True)
                with st.expander("Copy Plain-Text Draft", expanded=False):
                    st.code(whatsapp_draft, language=None)

                wa_send_enabled = twilio_cfg["configured"] and not is_placeholder_number(
                    twilio_test_phone
                )
                if st.button(
                    "Send Live via Twilio WhatsApp",
                    key="send_live_wa_handoff_btn",
                    type="primary" if wa_send_enabled else "secondary",
                    disabled=not wa_send_enabled,
                    width="stretch",
                    help=(
                        f"Sends this {draft_lang} handoff message to {masked_phone_display} via Twilio WhatsApp Sandbox"
                        if wa_send_enabled
                        else "Add TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN to .env and configure your Sandbox phone"
                    ),
                ):
                    live_text = build_whatsapp_handoff_draft(
                        language_mode=draft_lang,
                        pickup_locality=active_locality,
                        rec=rec,
                        selected_allocations=selected_allocs,
                        donor_name=active_donor,
                        request_id=active_rid,
                        live_mode=True,
                    )
                    total_sel_meals = sum(int(a["meals_allocated"]) for a in selected_allocs)
                    ngo_sel_summary = ", ".join(
                        f"{a['ngo_name'].replace(' (Demo)', '')} ({a['meals_allocated']})"
                        for a in selected_allocs
                    )
                    wa_res = send_whatsapp_message(
                        to_number=twilio_test_phone,
                        body=live_text,
                        context_label="manual_dispatch_handoff",
                        ngo_id=selected_allocs[0]["ngo_id"] if len(selected_allocs) == 1 else None,
                        content_sid=twilio_content_sid,
                        content_variables={
                            "1": f"FoodLoop Pune: {total_sel_meals} meals from {active_locality}",
                            "2": f"{ngo_sel_summary} - Reply CONFIRMED",
                        },
                    )
                    if wa_res["ok"]:
                        wa_ok_msg = (
                            f"Sent via Twilio WhatsApp to `{mask_phone_for_display(wa_res['to'])}`! "
                            f"Message SID: `{wa_res['sid']}` (`{wa_res['status']}`)"
                        )
                        st.success(wa_ok_msg)
                        st.toast(f"WhatsApp sent to {mask_phone_for_display(wa_res['to'])} ({wa_res['status']})")
                    else:
                        st.error(wa_res["error"])
            else:
                st.caption("Generate a valid allocation to preview the WhatsApp handoff draft.")

    # ── Two-Way NGO Confirmation Tracker & Audit Log (always visible in Tab 3) ─
    st.divider()
    approved_plans = load_approved_plans()

    awaiting_plans = [
        p
        for p in reversed(approved_plans)
        if isinstance(p.get("ngo_confirmations"), dict)
        and any(
            c.get("status") == "AWAITING_REPLY"
            for c in p["ngo_confirmations"].values()
        )
    ]

    if awaiting_plans:
        st.subheader(
            f"Two-Way NGO Confirmation Tracker ({len(awaiting_plans)} awaiting reply)"
        )
        st.caption(
            "Food never leaves the donor venue blindly. Simulate each allocated NGO replying "
            "**`CONFIRMED`** (ready for pickup) or **`UNAVAILABLE`** (automatically refunds reserved meals back to live capacity)."
        )
        for plan in awaiting_plans:
            pid = plan.get("plan_id", "DSP")
            p_ctx = plan.get("context", {})
            p_status = plan.get("status", "AWAITING_NGO_CONFIRMATION")
            p_fg, p_bg = STATUS_COLORS.get(p_status, ("#F59E0B", "rgba(245,158,11,0.16)"))
            donor_disp = p_ctx.get("donor_name") or p_ctx.get("pickup_locality", "Pune")

            with st.container(border=True):
                st.markdown(
                    f"""
                    <div class="trace-header">
                        <span class="trace-stage">{html.escape(str(pid))} · {html.escape(str(donor_disp))} ({html.escape(str(p_ctx.get('pickup_locality', '—')))})</span>
                        <span class="trace-badge" style="color:{p_fg}; background:{p_bg};">{html.escape(str(p_status))}</span>
                    </div>
                    <div class="queue-meta">Approved at {html.escape(str(plan.get('approved_at', '—')))} · Reserved capacity pending NGO confirmation</div>
                    """,
                    unsafe_allow_html=True,
                )
                for ngo_id, entry in plan["ngo_confirmations"].items():
                    e_status = entry.get("status", "AWAITING_REPLY")
                    e_fg, e_bg = STATUS_COLORS.get(e_status, ("#64748B", "rgba(100,116,139,0.14)"))
                    r_col1, r_col2, r_col3 = st.columns([3.2, 1.35, 1.55], vertical_alignment="center")
                    with r_col1:
                        extra = ""
                        if e_status == "CONFIRMED":
                            extra = f" · Replied `CONFIRMED` at {entry.get('replied_at', '')}"
                        elif e_status == "DECLINED":
                            extra = " · Capacity automatically refunded"
                        st.markdown(
                            f"**{entry.get('ngo_name', ngo_id)}** ({entry.get('locality', '—')}) — "
                            f"**{entry.get('meals_allocated', 0)} meals** · "
                            f"`{entry.get('contact_whatsapp_demo', '')}`"
                        )
                        st.markdown(
                            f'<span class="trace-badge" style="color:{e_fg}; background:{e_bg};">{html.escape(e_status)}</span>'
                            f'<span style="font-size:0.82rem; opacity:0.85;">{html.escape(extra)}</span>',
                            unsafe_allow_html=True,
                        )
                    with r_col2:
                        if e_status == "AWAITING_REPLY":
                            if st.button(
                                "Reply: CONFIRMED",
                                key=f"ngo_confirm_{pid}_{ngo_id}",
                                type="primary",
                                width="stretch",
                            ):
                                res = record_ngo_confirmation(pid, ngo_id, confirmed=True)
                                if res.get("updated"):
                                    st.session_state["flash_success"] = (
                                        f"{res['ngo_name']} replied `CONFIRMED` for `{pid}` — "
                                        f"dispatch status is now **{res['overall_status']}**."
                                    )
                                    st.rerun()
                                else:
                                    st.error(res.get("error", "Unable to record confirmation."))
                    with r_col3:
                        if e_status == "AWAITING_REPLY":
                            if st.button(
                                "Reply: UNAVAILABLE",
                                key=f"ngo_decline_{pid}_{ngo_id}",
                                type="secondary",
                                width="stretch",
                                help="Simulates NGO declining pickup and automatically refunds reserved capacity",
                            ):
                                res = record_ngo_confirmation(pid, ngo_id, confirmed=False)
                                if res.get("updated"):
                                    st.session_state["flash_success"] = (
                                        f"{res['ngo_name']} replied `UNAVAILABLE` for `{pid}` — "
                                        f"**{res['refunded_meals']} meals automatically refunded** back to live NGO capacity."
                                    )
                                    st.rerun()
                                else:
                                    st.error(res.get("error", "Unable to record decline."))

        st.divider()

    st.subheader("Recent Approved Dispatches (`data/approved_plans.json`)")

    if not approved_plans:
        st.caption("No approved plans recorded yet. Approve a validated plan above to log it here.")
    else:
        def _active_meals_for_plan(plan_item: dict[str, Any]) -> int:
            confs = plan_item.get("ngo_confirmations")
            if isinstance(confs, dict) and confs:
                return sum(
                    int(c.get("meals_allocated", 0))
                    for c in confs.values()
                    if c.get("status") != "DECLINED"
                )
            return int(plan_item.get("validation", {}).get("total_allocated", 0))

        total_approved_meals = sum(_active_meals_for_plan(p) for p in approved_plans)
        total_approved_co2 = round(total_approved_meals * 2.5, 1)
        confirmed_dispatches = sum(
            1
            for p in approved_plans
            if p.get("status") in {"CONFIRMED_BY_NGO", "APPROVED_BY_HUMAN"}
        )

        h1, h2, h3, h4 = st.columns(4)
        h1.metric("Approved Dispatches", len(approved_plans))
        h2.metric("NGO-Confirmed", confirmed_dispatches)
        h3.metric("Active Meals Rescued", total_approved_meals)
        h4.metric("Cumulative CO2 Saved", f"{total_approved_co2} kg")

        recent_plans = list(reversed(approved_plans[-10:]))
        history_rows = []
        for plan in recent_plans:
            p_ctx = plan.get("context", {})
            p_val = plan.get("validation", {})
            p_allocs = p_val.get("allocations", [])
            confs = plan.get("ngo_confirmations")
            if isinstance(confs, dict) and confs:
                c_ok = sum(1 for c in confs.values() if c.get("status") == "CONFIRMED")
                c_dec = sum(1 for c in confs.values() if c.get("status") == "DECLINED")
                c_tot = len(confs)
                ngo_reply_summary = (
                    f"{c_ok}/{c_tot} Confirmed"
                    + (f" ({c_dec} Refunded)" if c_dec else "")
                )
            else:
                ngo_reply_summary = "Legacy Log"

            ngo_names = ", ".join(
                f"{a.get('ngo_name', 'Unknown')} ({a.get('meals_allocated', 0)})"
                for a in p_allocs
            )
            active_meals = _active_meals_for_plan(plan)
            history_rows.append(
                {
                    "Dispatch": plan.get("plan_id") or "—",
                    "Approved At": plan.get("approved_at", "—"),
                    "Donor / Locality": (
                        f"{p_ctx['donor_name']} ({p_ctx.get('pickup_locality', '—')})"
                        if p_ctx.get("donor_name")
                        else p_ctx.get("pickup_locality", "—")
                    ),
                    "Meals": active_meals,
                    "CO2 Saved (kg)": round(active_meals * 2.5, 1),
                    "NGO Replies": ngo_reply_summary,
                    "Allocated NGOs": ngo_names or "—",
                    "Status": plan.get("status", "APPROVED_BY_HUMAN"),
                }
            )

        st.dataframe(
            pd.DataFrame(history_rows),
            width="stretch",
            hide_index=True,
            column_config={
                "Meals": st.column_config.NumberColumn(format="%d"),
                "CO2 Saved (kg)": st.column_config.NumberColumn(format="%.1f kg"),
            },
        )

        with st.expander(f"Inspect Latest Approved Plan Details (showing up to {min(len(recent_plans), 5)})"):
            for idx, plan in enumerate(recent_plans[:5], start=1):
                p_ctx = plan.get("context", {})
                active_meals = _active_meals_for_plan(plan)
                pid_prefix = f"{plan['plan_id']} · " if plan.get("plan_id") else ""
                st.markdown(
                    f"**#{idx} · {pid_prefix}{plan.get('approved_at', '—')} · "
                    f"{p_ctx.get('pickup_locality', '—')} "
                    f"({active_meals} meals · {round(active_meals * 2.5, 1)} kg CO2 · `{plan.get('status', 'APPROVED_BY_HUMAN')}`)**"
                )
                st.caption(f"Input ({p_ctx.get('language_mode', '—')}): {p_ctx.get('description', '—')}")
                if plan.get("impact_summary"):
                    st.write(plan["impact_summary"])
                if idx < min(len(recent_plans), 5):
                    st.divider()

    # ── Live WhatsApp Delivery & Inbound Webhook Log ───────────────────────────
    wa_logs = load_whatsapp_log()
    with st.expander(f"Twilio WhatsApp Activity Log ({len(wa_logs)} messages)", expanded=False):
        log_h1, log_h2 = st.columns([4, 1])
        with log_h1:
            st.caption(
                "Tracks real outbound Twilio Sandbox messages and inbound NGO replies received via `whatsapp_webhook.py`."
            )
        with log_h2:
            if st.button("Refresh", key="refresh_wa_log_btn", width="stretch"):
                st.rerun()
        if not wa_logs:
            st.caption("No Twilio WhatsApp messages sent or received yet.")
        else:
            st.dataframe(
                pd.DataFrame(mask_wa_logs_for_display(list(reversed(wa_logs[-15:])))),
                width="stretch",
                hide_index=True,
            )
