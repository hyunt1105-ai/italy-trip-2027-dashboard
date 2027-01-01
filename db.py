"""Hybrid SQLite (local) + Google Sheets (Streamlit Cloud) database layer.

When running on Streamlit Community Cloud with `GSHEETS_SPREADSHEET_ID` and
`[gcp_service_account]` configured in `st.secrets`, all reads and writes go
directly to Google Sheets so data persists across container restarts.
When running locally without secrets, it transparently falls back to SQLite.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import secrets
import sqlite3
from pathlib import Path
from typing import Any

DB_PATH = Path(__file__).resolve().parent / "trip_tracker.db"

ALLOWED_CITIES = ("로마", "소렌토", "아말피")
ALLOWED_PLATFORMS = (
    "호텔스닷컴",
    "부킹닷컴",
    "익스피디아",
    "에어비앤비",
    "공식 홈페이지",
)
EXCLUDED_PLATFORMS = {"agoda", "아고다"}
BUDGET_CATEGORIES = (
    "항공 (유류/세금)",
    "숙소",
    "교통 (열차/페리/픽업)",
    "식비·펍",
    "투어·입장권",
    "기타",
)
PREP_CATEGORIES = (
    "숙소·항공 마감",
    "사전예약·입장권",
    "교통 예매",
    "맛집 예약",
    "행정·결제·통신",
)

TABLE_COLUMNS: dict[str, list[str]] = {
    "accommodations": [
        "id", "city", "name", "platform", "status", "checkin_date", "checkout_date",
        "nights", "baseline_price_krw", "free_cancellation", "breakfast_included",
        "non_smoking", "no_pets", "is_airbnb", "abnb_entire_private_bath",
        "abnb_free_cancel", "abnb_guest_favorite", "abnb_near_hub",
        "booking_ref", "free_cancel_deadline", "notes",
    ],
    "accommodation_prices": [
        "id", "accommodation_id", "recorded_date", "price_krw", "note",
    ],
    "return_flight_logs": [
        "id", "recorded_date", "airline", "route", "cabin_class",
        "tax_surcharge_krw", "mileage_required", "seat_status", "note",
    ],
    "itinerary": [
        "id", "trip_date", "day_label", "city", "route_plan", "reservation_info", "confirmed",
    ],
    "dining_spots": [
        "id", "city", "name", "category", "rating", "review_count", "signature_menu",
        "reservation_status", "reservation_url", "google_maps_url", "note", "review_group",
    ],
    "budget_items": [
        "id", "category", "item_name", "estimated_krw", "mileage", "status", "note",
    ],
    "prep_tasks": [
        "id", "due_date", "category", "task_name", "priority", "status", "action_url", "note",
    ],
}

INT_COLUMNS = {
    "id", "nights", "baseline_price_krw", "free_cancellation", "breakfast_included",
    "non_smoking", "no_pets", "is_airbnb", "abnb_entire_private_bath",
    "abnb_free_cancel", "abnb_guest_favorite", "abnb_near_hub",
    "accommodation_id", "price_krw", "tax_surcharge_krw", "mileage_required",
    "confirmed", "review_count", "estimated_krw", "mileage",
}
FLOAT_COLUMNS = {"rating"}


# ---------------------------------------------------------------------------
# Backend Detection & Google Sheets Client
# ---------------------------------------------------------------------------

_LAST_CLOUD_ERROR: str | None = None


def _extract_spreadsheet_id(raw: str) -> str:
    val = str(raw).strip()
    if "/spreadsheets/d/" in val:
        part = val.split("/spreadsheets/d/", 1)[1]
        return part.split("/", 1)[0].split("?", 1)[0].strip()
    return val


def _normalize_sa_info(raw_sa: Any) -> dict[str, Any] | None:
    import json

    if isinstance(raw_sa, str):
        s = raw_sa.strip()
        if not s:
            return None
        try:
            sa = json.loads(s)
        except Exception:
            return None
    else:
        try:
            sa = dict(raw_sa)
        except Exception:
            return None

    if not isinstance(sa, dict) or not sa.get("client_email") or not sa.get("private_key"):
        return None
    if isinstance(sa.get("private_key"), str):
        sa["private_key"] = sa["private_key"].replace("\\n", "\n")
    return sa


def _get_gsheets_secrets() -> tuple[str, dict[str, Any]] | None:
    """Return (spreadsheet_id, service_account_dict) if configured in st.secrets."""
    try:
        import streamlit as st

        spreadsheet_id = None
        for key in ("GSHEETS_SPREADSHEET_ID", "SPREADSHEET_ID", "GOOGLE_SHEET_ID", "SHEET_ID"):
            val = st.secrets.get(key)
            if val is not None and str(val).strip():
                spreadsheet_id = _extract_spreadsheet_id(str(val))
                break

        sa_info = None
        for key in ("gcp_service_account", "google_service_account", "service_account", "GCP_SERVICE_ACCOUNT_JSON"):
            raw = st.secrets.get(key)
            if raw is not None:
                sa_info = _normalize_sa_info(raw)
                if sa_info:
                    break

        if spreadsheet_id and sa_info:
            return spreadsheet_id, sa_info
    except Exception:
        pass
    return None


def get_cloud_status_diagnostics() -> dict[str, Any]:
    """Return safe (non-secret) diagnostics for cloud Google Sheets setup."""
    has_sheet_id = False
    has_sa = False
    try:
        import streamlit as st

        for key in ("GSHEETS_SPREADSHEET_ID", "SPREADSHEET_ID", "GOOGLE_SHEET_ID", "SHEET_ID"):
            val = st.secrets.get(key)
            if val is not None and str(val).strip():
                has_sheet_id = True
                break
        for key in ("gcp_service_account", "google_service_account", "service_account", "GCP_SERVICE_ACCOUNT_JSON"):
            raw = st.secrets.get(key)
            if raw is not None and _normalize_sa_info(raw):
                has_sa = True
                break
    except Exception:
        pass
    return {
        "connected": is_cloud_backend(),
        "has_sheet_id": has_sheet_id,
        "has_sa": has_sa,
        "last_error": _LAST_CLOUD_ERROR,
    }


def is_cloud_backend() -> bool:
    return _get_gsheets_secrets() is not None


def get_backend_name() -> str:
    return "☁️ Google Sheets (클라우드 영구 저장)" if is_cloud_backend() else "💾 SQLite (로컬)"


def _get_spreadsheet():
    """Return an authenticated gspread Spreadsheet object (cached via Streamlit)."""
    import gspread
    from google.oauth2.service_account import Credentials
    import streamlit as st

    @st.cache_resource(show_spinner=False)
    def _connect(spreadsheet_id: str, sa_items: tuple[tuple[str, Any], ...]):
        sa_dict = dict(sa_items)
        scopes = [
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive",
        ]
        creds = Credentials.from_service_account_info(sa_dict, scopes=scopes)
        client = gspread.authorize(creds)
        return client.open_by_key(spreadsheet_id)

    cfg = _get_gsheets_secrets()
    assert cfg is not None
    spreadsheet_id, sa_dict = cfg
    return _connect(spreadsheet_id, tuple(sorted(sa_dict.items())))


def _clear_gsheets_cache() -> None:
    try:
        import streamlit as st
        st.cache_data.clear()
    except Exception:
        pass


def _ws_update_range(ws, range_name: str, values: list[list[Any]]) -> None:
    """Update a Google Sheets range safely across both gspread 6.x and 5.x."""
    try:
        ws.update(values=values, range_name=range_name, value_input_option="USER_ENTERED")
    except TypeError:
        ws.update(range_name, values, value_input_option="USER_ENTERED")


def _parse_sheet_rows(table_name: str, values: list[list[str]]) -> list[dict[str, Any]]:
    if len(values) <= 1:
        return []
    headers = values[0]
    expected_cols = TABLE_COLUMNS[table_name]
    rows: list[dict[str, Any]] = []
    for raw_row in values[1:]:
        if not any(str(cell).strip() for cell in raw_row):
            continue
        padded = list(raw_row) + [""] * (len(headers) - len(raw_row))
        raw_map = dict(zip(headers, padded))
        # Backward compatibility if sheet still has price_krw instead of tax_surcharge_krw
        if "tax_surcharge_krw" not in raw_map and "price_krw" in raw_map:
            raw_map["tax_surcharge_krw"] = raw_map["price_krw"]
        parsed: dict[str, Any] = {}
        for col in expected_cols:
            val = str(raw_map.get(col, "")).strip()
            if col in INT_COLUMNS:
                try:
                    parsed[col] = int(float(val)) if val != "" else 0
                except ValueError:
                    parsed[col] = 0
            elif col in FLOAT_COLUMNS:
                try:
                    parsed[col] = float(val) if val != "" else 0.0
                except ValueError:
                    parsed[col] = 0.0
            else:
                parsed[col] = val
        rows.append(parsed)
    return rows


def _read_gsheet_table_uncached(table_name: str) -> list[dict[str, Any]]:
    ss = _get_spreadsheet()
    ws = ss.worksheet(table_name)
    return _parse_sheet_rows(table_name, ws.get_all_values())


def _read_gsheet_table(table_name: str) -> list[dict[str, Any]]:
    try:
        import streamlit as st

        return [dict(r) for r in _cached_read_v2(table_name)]
    except Exception:
        return _read_gsheet_table_uncached(table_name)


try:
    import streamlit as _st

    @_st.cache_data(ttl=60, show_spinner=False)
    def _cached_read_v2(table_name: str) -> list[dict[str, Any]]:
        return _read_gsheet_table_uncached(table_name)
except Exception:
    def _cached_read_v2(table_name: str) -> list[dict[str, Any]]:
        return _read_gsheet_table_uncached(table_name)


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(r.get("id", 0)) for r in rows), default=0) + 1


# ---------------------------------------------------------------------------
# Validation & Sample Data (Anonymized for Public Repo)
# ---------------------------------------------------------------------------

def _validate_platform(platform: str) -> str:
    cleaned = platform.strip()
    if cleaned.lower() in EXCLUDED_PLATFORMS or "agoda" in cleaned.lower() or "아고다" in cleaned:
        raise ValueError("아고다(Agoda)는 모니터링 제외 플랫폼입니다.")
    return cleaned


def _sample_dataset() -> dict[str, list[list[Any]]]:
    """Return initial sample rows (without header) keyed by table name."""
    accommodations = [
        [1, "로마", "Hotel Artemide (테르미니 인근)", "부킹닷컴", "모니터링", "2027-09-22", "2027-09-23", 1, 345000, 1, 1, 1, 1, 0, 0, 0, 0, 0, "", "2027-09-19", "테르미니역 도보 7~8분(Via Nazionale 치안 최상), 조식 평점 우수·무료 미니바 · 2027년 9월 재고 오픈 대기(목표가 €280 이하)"],
        [2, "로마", "Monti Boutique Apartment", "에어비앤비", "모니터링", "2027-09-22", "2027-09-23", 1, 290000, 1, 0, 1, 1, 1, 1, 1, 1, 1, "", "2027-09-17", "몬티 지구, 콜로세움·테르미니 도보권, 엘리베이터 유"],
        [3, "소렌토", "Sorrento Time Guest House", "에어비앤비", "예약 확정", "2027-09-23", "2027-09-26", 3, 1030327, 1, 0, 1, 1, 1, 1, 1, 1, 1, "SAMPLE-SRT-01", "2027-09-18 15:00", "Piazza Tasso 336m, 3층 엘리베이터, ★4.98(351건)"],
        [4, "소렌토", "La Piazzetta Guest House", "부킹닷컴", "모니터링", "2027-09-23", "2027-09-26", 3, 1126338, 1, 1, 1, 1, 0, 0, 0, 0, 0, "", "2027-09-18", "부티크 B&B, 조식 포함, 목표가 ₩960,000 이하"],
        [5, "소렌토", "Maison il Conservatorio Sorrento", "호텔스닷컴", "모니터링", "2027-09-23", "2027-09-26", 3, 1271071, 1, 1, 1, 1, 0, 0, 0, 0, 0, "", "2027-09-19", "24시간 컨시어지, 엘리베이터, 조식 포함"],
        [6, "아말피", "D'Amalfi Hospitality (Domus Mariae)", "호텔스닷컴", "예약 확정", "2027-09-26", "2027-09-29", 3, 837831, 1, 1, 1, 1, 0, 0, 0, 0, 0, "SAMPLE-AMF-01", "2027-09-19 10:00", "두오모 광장 26, 이코노미 더블룸, 조식 포함 · 기존가 대비 5%↓ 시 즉시 재예약 검토"],
        [7, "아말피", "Casa Palladino (Amalfi Centro)", "에어비앤비", "예약 확정", "2027-09-26", "2027-09-29", 3, 902790, 1, 0, 1, 1, 1, 1, 1, 1, 1, "SAMPLE-AMF-02", "2027-09-21 15:00", "두오모 도보 2분(163m), 70㎡ 집 전체, 계단 26개, ★4.93"],
        [8, "아말피", "Amalfi Centro Sea View", "익스피디아", "모니터링", "2027-09-26", "2027-09-29", 3, 1145000, 1, 1, 1, 1, 0, 0, 0, 0, 0, "", "2027-09-20", "20㎡ 바다뷰, 방음 우수, 목표가 ₩945,000 이하"],
        [9, "로마", "도심 속 아늑한 헤이븐 (Urban Cozy Haven · Via dei Mille 41)", "에어비앤비", "예약 확정", "2027-09-29", "2027-10-02", 3, 716500, 1, 0, 1, 0, 1, 1, 1, 0, 1, "SAMPLE-ROM-01", "2027-09-24 14:00", "테르미니 북동쪽(Marsala) 안전구역 도보 3~4분, €500.00 결제 예정 2027-09-16, 화재경보기 미구비 · [필수체크] 게스트 인원 성인 1→2명 수정 확인 필요"],
        [10, "로마", "iQ Hotel Roma (테르미니 북서·오페라극장)", "부킹닷컴", "모니터링", "2027-09-22", "2027-09-23", 1, 500117, 1, 0, 1, 1, 0, 0, 0, 0, 0, "", "2027-09-21", "테르미니 도보 5분·레푸블리카 치안 최상, 24h 프런트·무료 짐보관·엘리베이터, ★9.4+, 목표가 ₩372,580(€260) 이하"],
        [11, "로마", "The Hive Hotel (Via Torino 안전 대로변)", "부킹닷컴", "모니터링", "2027-09-22", "2027-09-23", 1, 445663, 1, 0, 1, 1, 0, 0, 0, 0, 0, "", "2027-09-21", "테르미니 도보 5분·Via Torino 치안 우수, 21㎡+ 현대식 객실·24h 프런트·무료 짐보관·엘리베이터, 목표가 ₩343,920(€240) 이하"],
        [12, "로마", "UNA Hotels Decò Roma (테르미니 정문 2분)", "부킹닷컴", "모니터링", "2027-09-22", "2027-09-23", 1, 435632, 1, 0, 1, 1, 0, 0, 0, 0, 0, "", "2027-09-21", "테르미니 정문 도보 2분(동선 최단), 4성급 보안·24h 프런트·무료 짐보관·엘리베이터, 목표가 ₩329,590(€230) 이하"],
    ]
    accommodation_prices = [
        [1, 1, "2026-11-15", 355000, "초기 관측"],
        [2, 1, "2026-12-01", 345000, "기준 시세"],
        [3, 1, "2026-12-15", 338000, "소폭 하락"],
        [4, 1, "2026-12-26", 332000, "연말 프로모션"],
        [5, 2, "2026-11-15", 295000, "초기 관측"],
        [6, 2, "2026-12-05", 290000, "기준 시세"],
        [7, 2, "2026-12-26", 285000, "보합"],
        [8, 3, "2026-11-10", 1050000, "초기 관측"],
        [9, 3, "2026-12-01", 1030327, "예약 확정가 (€719)"],
        [10, 3, "2026-12-15", 1030327, "변동 없음"],
        [11, 3, "2026-12-26", 1025000, "환율 소폭 반영"],
        [12, 4, "2026-11-10", 1140000, "초기 관측"],
        [13, 4, "2026-12-01", 1126338, "기준 시세 (€786)"],
        [14, 4, "2026-12-15", 1090500, "€761 실측"],
        [15, 4, "2026-12-26", 1068000, "추가 인하 (-5.2%)"],
        [16, 5, "2026-11-20", 1295000, "초기 관측"],
        [17, 5, "2026-12-10", 1271071, "기준 시세 (€887)"],
        [18, 5, "2026-12-26", 1248000, "소폭 하락"],
        [19, 6, "2026-11-15", 919062, "이전 예약가"],
        [20, 6, "2026-12-05", 837831, "현 예약 확정가"],
        [21, 6, "2026-12-18", 815000, "호텔스닷컴 회원가 하락"],
        [22, 6, "2026-12-26", 785000, "연말 특가 (-6.3% 하락!)"],
        [23, 7, "2026-11-20", 925000, "초기 관측"],
        [24, 7, "2026-12-08", 902790, "예약 확정가 (€630)"],
        [25, 7, "2026-12-26", 895000, "환율 반영 소폭 하락"],
        [26, 8, "2026-11-25", 1160000, "초기 관측"],
        [27, 8, "2026-12-12", 1145000, "기준 시세 (€799)"],
        [28, 8, "2026-12-26", 1118000, "소폭 하락"],
        [29, 9, "2026-12-27", 716500, "예약 확정가 (€500.00, 결제 예정 2027-09-16)"],
        [30, 10, "2026-12-27", 500117, "초기 실측 (€349, Booking.com 무료취소 기준)"],
        [31, 11, "2026-12-27", 445663, "초기 실측 (€311, Booking.com 무료취소 기준)"],
        [32, 12, "2026-12-27", 435632, "초기 실측 (€304, Booking.com 무료취소 기준)"],
    ]
    # Return flight mileage award monitoring: 로마(FCO) -> 인천(ICN) KE932, 실제 월별 공시 유류할증료 + 유럽발 공항세 기준
    return_flight_logs = [
        [1, "2026-10-01", "대한항공 (KE932)", "로마(FCO) → 인천(ICN)", "이코노미 (마일리지)", 392000, 52500, "공시 기준", "2026년 10월 23단계 기준 (유류 약 ₩320,000 + 유럽발 공항세 약 ₩72,000, 환율 변동)"],
        [2, "2026-11-01", "대한항공 (KE932)", "로마(FCO) → 인천(ICN)", "이코노미 (마일리지)", 432000, 52500, "공시 기준", "2026년 11월 27단계 인상 (유류 약 ₩360,000 + 유럽발 공항세 약 ₩72,000)"],
        [3, "2026-12-01", "대한항공 (KE932)", "로마(FCO) → 인천(ICN)", "이코노미 (마일리지)", 408400, 52500, "공시 기준", "2026년 12월 25단계 인하 (유류 편도 ₩336,400 + 유럽발 공항세 약 ₩72,000)"],
        [4, "2027-01-01", "대한항공 (KE932)", "로마(FCO) → 인천(ICN)", "이코노미 (마일리지)", 304900, 52500, "발권 적기 🔥", "2027년 1월 17단계 대폭 인하 확정! (유류 편도 ₩232,900 + 공항세 약 ₩72,000 · 전월 대비 ₩10.4만↓)"],
        [5, "2027-01-01", "대한항공 (KE932)", "로마(FCO) → 인천(ICN)", "이코노미 (마일리지 · X)", 343700, 52500, "발권 확정 ✅", "2026-12-31 실발권 완료 (2인 별도 동일편 · 1인 항공사부과금 ₩284,700 + 세금 ₩59,000 = ₩343,700, 2인 105,000M + ₩687,400, 무료환불 ~2027-07-03)"],
    ]
    # Itinerary: Rome -> Sorrento -> Amalfi -> Rome -> ICN
    itinerary = [
        [1, "2027-09-22", "Day 1 (수)", "✈️ 출국 · 로마", "[항공 KE931: ICN T2 13:20 → FCO T3 19:30 (13h10m)] 공항철도(FL1/레오나르도)로 로마 체크인 및 휴식", "대한항공 KE931 A350-900 마일리지 2인 별도 발권 확정 (70,000M + ₩513,800) · 첫날 1박 호텔 동적 모니터링 중", 1],
        [2, "2027-09-23", "Day 2 (목)", "🚆 이동일 · 로마 → 소렌토", "[고속열차 1h10m + 사철/차량 1h] 로마 테르미니 → 나폴리 → 소렌토 이동, 타소 광장 산책", "Sorrento Time Guest House 확정 · 고속열차 5~6월 오픈 예매", 1],
        [3, "2027-09-24", "Day 3 (금)", "소렌토 (카프리)", "[페리 왕복 25분] 소렌토 항구 → 카프리섬 당일치기 (푸른 동굴·아나카프리)", "카프리 페리 사전/현장 예매 예정", 0],
        [4, "2027-09-25", "Day 4 (토)", "소렌토", "소렌토 구시가지·마리나 그란데 여유 일정 및 레몬 농장 투어", "Sorrento Time Guest House 숙박", 1],
        [5, "2027-09-26", "Day 5 (일)", "⛴️ 이동일 · 소렌토 → 아말피", "[페리 1h10m (결항 시 SITA 버스)] 소렌토 항구 → 아말피 항구 이동, 두오모 광장 탐방", "D'Amalfi Hospitality / Casa Palladino 중복 확정(택1)", 1],
        [6, "2027-09-27", "Day 6 (월)", "아말피 (포지타노)", "[페리 왕복 25분] 포지타노 당일치기 · Tennis al Settimo Piano 테니스 & 스피아지아 그란데", "페리 티켓 & 포지타노 테니스 코트 사전 예약 필요", 0],
        [7, "2027-09-28", "Day 7 (화)", "아말피 (라벨로)", "[SITA 버스/택시 30분] 아말피 → 라벨로, 빌라 침브로네·빌라 루폴로 정원", "빌라 침브로네 입장권 현장 구매", 0],
        [8, "2027-09-29", "Day 8 (수)", "🚆 이동일 · 아말피 → 로마", "[페리/차량 1h + 고속열차 2h] 아말피 → 살레르노/나폴리 → 로마 테르미니 복귀 & 체크인", "도심 속 아늑한 헤이븐 (Urban Cozy Haven · 에어비앤비 3박) 확정", 1],
        [9, "2027-09-30", "Day 9 (목)", "로마", "바티칸 박물관 · 성 베드로 대성당 · 천사의 성 투어", "바티칸 공식 티켓 60일 전 예약 필수", 0],
        [10, "2027-10-01", "Day 10 (금)", "로마", "콜로세움 · 포로 로마노 · 트라스테베레 저녁 & 기념품 쇼핑", "콜로세움 공식 통합권 30일 전 예매", 0],
        [11, "2027-10-02", "Day 11 (토)", "✈️ 귀국 · 로마 → 인천", "[항공 KE932: FCO T3 21:25 → ICN T2 10/3 15:55 (11h30m)] 공항철도(32분) 이동 후 대한항공 마일리지 귀국", "대한항공 KE932 A350-900 마일리지 2인 별도 발권 확정 (105,000M + ₩687,400)", 1],
    ]
    dining_spots = [
        [1, "로마", "Osteria da Fortunata", "식당", 4.5, 18500, "생면 카르보나라, 스트로짜프레티", "워크인", "https://www.osteriadafortunata.it/", "https://www.google.com/maps/search/?api=1&query=Osteria+da+Fortunata+Via+del+Pellegrino+11+Roma", "한국인 최애 생면 파스타 맛집, 오픈런 추천", "🇰🇷 한국인 호평"],
        [2, "로마", "Trattoria Da Enzo al 29", "식당", 4.6, 10547, "카초 에 페페, 아티초크 튀김", "예약 불가 (오픈런)", "https://www.daenzoal29.com/en/contatti/", "https://www.google.com/maps/search/?api=1&query=Trattoria+Da+Enzo+al+29+Via+dei+Vascellari+29+Roma", "트라스테베레 대표 맛집, 오픈 30~60분 전 줄서기", "🇰🇷 한국인 호평"],
        [3, "로마", "Tonnarello", "식당", 4.7, 39800, "아마트리치아나, 티라미수", "워크인", "https://tonnarello.it/", "https://www.google.com/maps/search/?api=1&query=Tonnarello+Via+della+Paglia+1+Roma", "회전율 빠르고 한국인 입맛에 실패 없는 파스타", "🇰🇷 한국인 호평"],
        [4, "로마", "Two Sizes", "카페", 4.7, 9400, "피스타치오·오리지널 티라미수", "워크인", "https://www.twosizes.it/", "https://www.google.com/maps/search/?api=1&query=Two+Sizes+Via+del+Governo+Vecchio+88+Roma", "나보나 광장 인근, 한국인 티라미수 1순위", "🇰🇷 한국인 호평"],
        [5, "로마", "Giolitti", "카페", 4.4, 34200, "리조(쌀)·피스타치오 젤라또", "워크인", "https://www.giolitti.it/", "https://www.google.com/maps/search/?api=1&query=Giolitti+Via+degli+Uffici+del+Vicario+40+Roma", "판테온 인근 120년 전통, 쌀맛 젤라또 필수", "🇰🇷 한국인 호평"],
        [6, "로마", "Roscioli Salumeria con Cucina", "식당", 4.5, 6822, "카르보나라, 부라타 치즈, 와인", "예약 필수", "https://salumeriaroscioli.com/en/pages/prenota", "https://www.google.com/maps/search/?api=1&query=Roscioli+Salumeria+con+Cucina+Via+dei+Giubbonari+21+Roma", "최소 1~2개월 전 온라인 예약 필수, 미식가 성지", "🇮🇹 로컬 호평"],
        [7, "로마", "Flavio al Velavevodetto", "식당", 4.5, 6400, "카르보나라, 카초 에 페페, 꼬리찜", "예약 필수", "https://www.ristorantevelavevodetto.it/", "https://www.google.com/maps/search/?api=1&query=Flavio+al+Velavevodetto+Via+di+Monte+Testaccio+97+Roma", "테스타치오 지구 현지인 1티어 로마 전통 트라토리아", "🇮🇹 로컬 호평"],
        [8, "로마", "Seu Pizza Illuminati", "식당", 4.4, 4587, "모던 로마식 화덕피자, 수플리", "예약 필수", "https://www.seupizza.com/", "https://www.google.com/maps/search/?api=1&query=Seu+Pizza+Illuminati+Via+Angelo+Bargoni+10+Roma", "세계 피자 랭킹 최상위권, 트라스테베레 인근", "🇮🇹 로컬 호평"],
        [9, "로마", "Ai Marmi", "식당", 4.3, 6641, "바삭한 정통 로마식 피자, 수플리", "워크인", "https://www.google.com/maps/search/?api=1&query=Ai+Marmi+Viale+di+Trastevere+53+Roma", "https://www.google.com/maps/search/?api=1&query=Ai+Marmi+Viale+di+Trastevere+53+Roma", "로컬이 사랑하는 얇고 바삭한 로마식 피자 노포", "🇮🇹 로컬 호평"],
        [10, "로마", "Ma Che Siete Venuti a Fà", "펍", 4.6, 3894, "이탈리아 로컬 크래프트 비어 (16탭)", "워크인", "https://www.football-pub.com/", "https://www.google.com/maps/search/?api=1&query=Ma+Che+Siete+Venuti+a+Fa+Via+Benedetta+25+Roma", "트라스테베레 유명 수제맥주 펍, 저녁 2차 추천", "🇮🇹 로컬 호평"],
        [11, "소렌토", "Trattoria dei Mori", "식당", 4.8, 1980, "뇨끼 알라 소렌티나, 해산물 파스타", "예약 필수", "https://trattoriadeimori.plateform.app/reserve", "https://www.google.com/maps/search/?api=1&query=Trattoria+dei+Mori+Via+San+Nicola+20+Sorrento", "한국인 극찬 1순위, 타소 광장 인근·친절도 최상", "🇰🇷 한국인 호평"],
        [12, "소렌토", "Ristorante Bagni Delfino", "식당", 4.6, 2410, "봉골레, 그릴 문어, 레몬 파스타", "예약 필수", "https://www.ristoranteildelfinosorrento.com/", "https://www.google.com/maps/search/?api=1&query=Ristorante+Bagni+Delfino+Via+Marina+Grande+216+Sorrento", "마리나 그란데 바다 위 석양 테라스석 예약 필수", "🇰🇷 한국인 호평"],
        [13, "소렌토", "Ristorante 'O Parrucchiano La Favorita", "식당", 4.1, 7784, "카넬로니 원조, 레몬 리조또", "예약 권장", "https://www.parrucchiano.com/", "https://www.google.com/maps/search/?api=1&query=O+Parrucchiano+La+Favorita+Corso+Italia+71+Sorrento", "1868년 오픈 레몬 나무 정원 분위기 명소", "🇰🇷 한국인 호평"],
        [14, "소렌토", "Trattoria Da Emilia dal 1947", "식당", 4.2, 3573, "해산물 튀김, 뇨끼, 봉골레", "워크인", "https://www.daemilia.it/", "https://www.google.com/maps/search/?api=1&query=Trattoria+Da+Emilia+Via+Marina+Grande+62+Sorrento", "마리나 그란데 바닷가 가성비 노포, 오픈런 추천", "🇰🇷 한국인 호평"],
        [15, "소렌토", "Raki Gelateria", "카페", 4.8, 2650, "아보카도·레몬·리코타 젤라또", "워크인", "https://www.rakigelato.com/", "https://www.google.com/maps/search/?api=1&query=Raki+Via+San+Cesareo+48+Sorrento", "구시가지 최고 평점 수제 젤라또 맛집", "🇰🇷 한국인 호평"],
        [16, "소렌토", "La Cantinaccia del Popolo", "식당", 4.7, 6729, "라구 파스타, 생햄·치즈 플래터", "예약 불가 (오픈런)", "https://www.google.com/maps/search/?api=1&query=La+Cantinaccia+del+Popolo+Sorrento", "https://www.google.com/maps/search/?api=1&query=La+Cantinaccia+del+Popolo+Vico+Terzo+Rota+6+Sorrento", "현지인·미식가 줄서는 소렌토 대표 가성비 노포", "🇮🇹 로컬 호평"],
        [17, "소렌토", "Inn Bufalito", "식당", 4.7, 2950, "부팔라 모짜렐라, 버팔로 버거·파스타", "예약 권장", "https://www.innbufalito.it/", "https://www.google.com/maps/search/?api=1&query=Inn+Bufalito+Vico+II+Fuoro+21+Sorrento", "구시가지 골목 안쪽 캄파니아 물소치즈 전문점", "🇮🇹 로컬 호평"],
        [18, "소렌토", "Il Buco", "식당", 4.5, 1032, "지중해 해산물 코스 (미쉐린 1스타)", "예약 필수", "https://www.ilbucoristorante.it/", "https://www.google.com/maps/search/?api=1&query=Il+Buco+Piazza+Sant+Antonino+5+Sorrento", "기념일 저녁 추천, 16세기 수도원 지하 미쉐린 레스토랑", "🇮🇹 로컬 호평"],
        [19, "소렌토", "Pizzeria da Franco", "식당", 4.4, 3400, "정통 나폴리 화덕 마르게리타", "워크인", "https://www.google.com/maps/search/?api=1&query=Pizzeria+da+Franco+Corso+Italia+265+Sorrento", "https://www.google.com/maps/search/?api=1&query=Pizzeria+da+Franco+Corso+Italia+265+Sorrento", "현지인이 즐겨 찾는 합리적 가격의 나폴리 화덕피자", "🇮🇹 로컬 호평"],
        [20, "소렌토", "The English Inn", "펍", 4.5, 1320, "생맥주, 리몬첼로 스프리츠", "워크인", "https://www.englishinn-rooms.it/en/english-inn-pub/", "https://www.google.com/maps/search/?api=1&query=English+Inn+Pub+Corso+Italia+55+Sorrento", "Corso Italia 가든 테라스 펍, 저녁 한잔 추천", "🇮🇹 로컬 호평"],
        [21, "아말피", "Trattoria da Gemma", "식당", 4.7, 1650, "레몬 리조또, 제노베제 파스타", "예약 필수", "https://trattoria.trattoriadagemma.com/booking/", "https://www.google.com/maps/search/?api=1&query=Trattoria+Da+Gemma+Via+Fra+Gerardo+Sasso+11+Amalfi", "1872년 전통 아말피 대표 맛집, 테라스석 사전예약", "🇰🇷 한국인 호평"],
        [22, "아말피", "Pasticceria Andrea Pansa", "카페", 4.7, 3210, "스폴리아텔라, 레몬 딜라이트", "워크인", "https://www.pasticceriapansa.com/", "https://www.google.com/maps/search/?api=1&query=Pasticceria+Andrea+Pansa+Piazza+Duomo+40+Amalfi", "1830년 오픈, 두오모 바로 앞 필수 디저트 카페", "🇰🇷 한국인 호평"],
        [23, "아말피", "Trattoria Da Maria", "식당", 4.6, 3330, "레몬 파스타, 해산물 튀김, 화덕피자", "예약 권장", "https://www.amalfitrattoriadamaria.com/en/", "https://www.google.com/maps/search/?api=1&query=Trattoria+Da+Maria+Via+Lorenzo+D+Amalfi+14+Amalfi", "1968년 오픈 두오모 인근, 한국인 만족도 높은 가정식", "🇰🇷 한국인 호평"],
        [24, "아말피", "Cuoppo d'Amalfi", "식당", 4.5, 2900, "해산물 모둠 튀김 (쿠오포)", "워크인", "https://www.google.com/maps/search/?api=1&query=Cuoppo+d+Amalfi+Via+Supportico+Rua+6+Amalfi", "https://www.google.com/maps/search/?api=1&query=Cuoppo+d+Amalfi+Via+Supportico+Rua+6+Amalfi", "두오모 골목길 종이콘 해산물 튀김·맥주 간식", "🇰🇷 한국인 호평"],
        [25, "아말피", "Ristorante Marina Grande", "식당", 4.5, 1950, "해산물 파스타, 새우 요리", "예약 필수", "https://www.ristorantemarinagrande.com/en/", "https://www.google.com/maps/search/?api=1&query=Ristorante+Marina+Grande+Viale+della+Regione+4+Amalfi", "미쉐린 추천, 해변 바로 앞 오션뷰 테라스 레스토랑", "🇰🇷 한국인 호평"],
        [26, "아말피", "L'Abside", "식당", 4.6, 1120, "아말피 레몬 탈리올리니, 제노베제", "예약 권장", "https://ristorantelabside.it/en/", "https://www.google.com/maps/search/?api=1&query=Ristorante+L+Abside+Piazza+dei+Dogi+31+Amalfi", "Piazza dei Dogi 조용한 광장, 현지인 추천 트라토리아", "🇮🇹 로컬 호평"],
        [27, "아말피", "Taverna degli Apostoli", "식당", 4.6, 890, "수제 지티 제노베제, 해산물 스페셜", "예약 권장", "https://www.google.com/maps/search/?api=1&query=Taverna+degli+Apostoli+Via+Sant+Anna+1+Amalfi", "https://www.google.com/maps/search/?api=1&query=Taverna+degli+Apostoli+Via+Sant+Anna+1+Amalfi", "관광객 거리 벗어난 숨은 로컬 미식 식당", "🇮🇹 로컬 호평"],
        [28, "아말피", "A' Paranza (아트라니)", "식당", 4.5, 700, "신선한 지중해 해산물 파스타·생선", "예약 필수", "https://www.ristoranteparanza.com/", "https://www.google.com/maps/search/?api=1&query=A+Paranza+Via+Dragone+1+Atrani", "아말피에서 도보 10분 이웃마을 아트라니 미쉐린 추천", "🇮🇹 로컬 호평"],
        [29, "아말피", "Sensi Restaurant", "식당", 4.7, 680, "현대적 지중해 파인다이닝 (미쉐린 1스타)", "예약 필수", "https://www.sensiamalfi.it/", "https://www.google.com/maps/search/?api=1&query=Sensi+Restaurant+Via+Pietro+Comite+4+Amalfi", "바다 전망 테라스에서 즐기는 아말피 최고급 다이닝", "🇮🇹 로컬 호평"],
        [30, "아말피", "Gerry's Pub", "펍", 4.7, 665, "로컬 에일, 아페롤 스프리츠", "워크인", "https://www.gerryspub.it/", "https://www.google.com/maps/search/?api=1&query=Gerrys+Pub+Piazza+Gaetano+Amodio+3+Amalfi", "포제롤라 언덕 로컬 펍(아말피 중심 차량 5~10분), 야경 굿", "🇮🇹 로컬 호평"],
    ]
    budget_items = [
        [1, "항공 (유류/세금)", "출국편 ICN→FCO 유류할증료·세금 (2인 확정)", 513800, 70000, "확정", "대한항공 KE931 (9/22 13:20→19:30, A350-900) 이코노미(X) 2인 별도 발권 확정 (1인 35,000M + ₩256,900)"],
        [2, "항공 (유류/세금)", "귀국편 FCO→ICN 유류할증료·세금 (2인 확정)", 687400, 105000, "확정", "대한항공 KE932 (10/2 21:25→10/3 15:55, A350-900) 이코노미(X) 2인 별도 발권 확정 (1인 52,500M + ₩343,700)"],
        [3, "숙소", "로마 입국 숙소 (9/22, 1박 예상)", 300000, 0, "예상", "테르미니 북서/티부르티나/오스티엔세 안전구역 1박 예상가"],
        [4, "숙소", "로마 복귀 숙소 (9/29~10/2, 3박 확정)", 716500, 0, "확정", "도심 속 아늑한 헤이븐 (Urban Cozy Haven) €500.00 (결제 예정 2027-09-16)"],
        [5, "숙소", "소렌토 숙소 (9/23~9/26, 3박 확정)", 1064719, 0, "확정", "Sorrento Time €719 + 현장 도시세 €24 포함"],
        [6, "숙소", "아말피 숙소 (9/26~9/29, 3박 확정 택1)", 837831, 0, "확정", "D'Amalfi Hospitality 기준 (Casa Palladino 선택 시 약 ₩928,000)"],
        [7, "교통 (열차/페리/픽업)", "이탈리아 고속열차·페리·공항철도 (2인)", 480000, 0, "예상", "로마↔나폴리/살레르노 왕복, 소렌토-카프리-아말피-포지타노 페리"],
        [8, "식비·펍", "10박 11일 식비·카페·펍 (2인, 일 €140 기준)", 2000000, 0, "예상", "조식 포함 숙소 활용 시 절감 가능"],
        [9, "투어·입장권", "바티칸·콜로세움·빌라 침브로네 등 (2인)", 350000, 0, "예상", "사전 온라인 예매 수수료 포함"],
    ]
    prep_tasks = [
        [1, "2027-01-01", "숙소·항공 마감", "대한항공 출국(KE931)·귀국(KE932) 2인 마일리지 발권", "필수", "완료", "https://www.koreanair.com/", "✅ 2027-01-01 왕복 2인 별도 발권 모두 확정! 출국 KE931(9/22 13:20→19:30, 70,000M+₩513,800) / 귀국 KE932(10/2 21:25→10/3 15:55, 105,000M+₩687,400) — 총 175,000M + ₩1,201,200"],
        [2, "2027-03-31", "숙소·항공 마감", "로마 미정 숙소 예약 (입국 9/22 1박)", "필수", "미완료", "https://www.booking.com/", "테르미니 북서/티부르티나/오스티엔세 안전권 · 24h 프런트 · 짐보관 · 엘리베이터 (동적 8.8+ 모니터링, ≤€280)"],
        [3, "2027-06-01", "교통 예매", "이탈리아 고속열차 얼리버드 예매 (로마↔나폴리/살레르노)", "필수", "미완료", "https://www.trenitalia.com/en.html", "출발 3~4개월 전 오픈 시 Super Economy 특가 예매 (Italo와 비교)"],
        [4, "2027-07-15", "행정·결제·통신", "여권 유효기간 확인 (귀국일 기준 6개월+ 권장) & EU ETIAS 신청 여부 확인", "필수", "미완료", "https://travel-europe.europa.eu/etias_en", "2027년 시행 시 온라인 사전 승인 필수 (1인 €7)"],
        [5, "2027-07-20", "교통 예매", "남부 해안 페리 예매 (소렌토↔카프리, 소렌토→아말피, 아말피↔포지타노)", "필수", "미완료", "https://www.travelmar.it/en/", "대형 캐리어 수하물 티켓 별도 추가 · 기상 결항 대비 SITA 버스 확인"],
        [6, "2027-07-31", "사전예약·입장권", "바티칸 박물관 & 시스티나 성당 공식 티켓 예매 (방문 60일 전 오픈)", "필수", "미완료", "https://tickets.museivaticani.va/", "9/30 방문 기준 60일 전 정각 오픈 즉시 예매 (대행사 대비 1/3 가격)"],
        [7, "2027-08-01", "맛집 예약", "로마 Roscioli Salumeria con Cucina 온라인 사전 예약", "필수", "미완료", "https://salumeriaroscioli.com/en/pages/prenota", "최소 1~2개월 전 예약 필수, 카르보나라·부라타"],
        [8, "2027-08-15", "맛집 예약", "소렌토 Trattoria dei Mori / Bagni Delfino & 아말피 Da Gemma 예약", "필수", "미완료", "https://trattoria.trattoriadagemma.com/booking/", "석양 테라스석(Bagni Delfino) 및 Da Gemma 온라인 예약 확정"],
        [9, "2027-09-01", "사전예약·입장권", "콜로세움 · 포로 로마노 · 팔라티노 공식 티켓 예매 (방문 30일 전 오픈)", "필수", "미완료", "https://ticketing.colosseo.it/", "10/1 방문 기준 30일 전 오픈, 실명제(여권 원본 지참 필수)"],
        [10, "2027-09-10", "숙소·항공 마감", "소렌토 Sorrento Time Guest House 결제 승인 확인", "필수", "미완료", "https://www.airbnb.co.kr/", "카드 자동 결제 확인 (무료취소 마감 9/18 15:00)"],
        [11, "2027-09-13", "숙소·항공 마감", "아말피 Casa Palladino 결제 확인 및 D'Amalfi와 최종 택1 결정", "필수", "미완료", "https://www.hotels.com/", "D'Amalfi 무료취소 마감(9/19 10:00) 전 반드시 1곳 취소!"],
        [12, "2027-09-15", "행정·결제·통신", "유럽 eSIM 구매·설치, 해외결제 카드(Visa/Master) & 유로 현금 €250 환전", "필수", "미완료", "https://www.google.com/maps", "현장 도시세(소렌토€24+아말피€18+로마€48+) 소액권 현금 + 오프라인 지도 저장"],
        [13, "2027-09-15", "행정·결제·통신", "해외 여행자 보험 가입 (휴대품·항공지연·의료비 보장)", "권장", "미완료", "https://www.kakaopay.com/", "출발 1주 전 2인 일괄 가입"],
        [14, "2027-09-16", "숙소·항공 마감", "로마 복귀 도심 속 아늑한 헤이븐(Urban Cozy Haven) 결제 승인 확인", "필수", "미완료", "https://www.airbnb.co.kr/", "€500.00 자동 결제 확인 (무료취소 마감 9/24 14:00, 화재경보기 미구비)"],
        [15, "2027-01-05", "숙소·항공 마감", "로마 3박 숙소(Urban Cozy Haven) 게스트 인원 성인 1→2명 수정 확인", "필수", "미완료", "https://www.airbnb.co.kr/", "현재 예약 확인서에 성인 1명으로 등록됨. 에어비앤비 예약 변경 요청으로 2명 수정 및 추가요금 여부 확인."],
        [16, "2027-08-15", "사전예약·입장권", "포지타노 절벽 테니스 코트 예약 (Tennis al Settimo Piano · 9/27 방문)", "권장", "미완료", "https://www.tennispositano.it/en/index.html", "Viale Pasitea 82(Piazza dei Mulini 도보 1분) · ★4.8 · €60/시간(인조잔디·라켓/볼 대여·샤워실) · 사전예약 필수 · 우천 외 취소 불가 · 현금(EUR) 결제 대비"],
    ]
    return {
        "accommodations": accommodations,
        "accommodation_prices": accommodation_prices,
        "return_flight_logs": return_flight_logs,
        "itinerary": itinerary,
        "dining_spots": dining_spots,
        "budget_items": budget_items,
        "prep_tasks": prep_tasks,
    }


# ---------------------------------------------------------------------------
# SQLite Connection & Initialization
# ---------------------------------------------------------------------------

def get_connection(db_path: Path = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: Path = DB_PATH) -> None:
    """Initialize either Google Sheets (cloud) or SQLite (local) and seed if empty."""
    if is_cloud_backend():
        _init_gsheets()
        return

    with get_connection(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS accommodations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                city TEXT NOT NULL,
                name TEXT NOT NULL,
                platform TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT '모니터링',
                checkin_date TEXT NOT NULL,
                checkout_date TEXT NOT NULL,
                nights INTEGER NOT NULL DEFAULT 3,
                baseline_price_krw INTEGER NOT NULL,
                free_cancellation INTEGER NOT NULL DEFAULT 1,
                breakfast_included INTEGER NOT NULL DEFAULT 0,
                non_smoking INTEGER NOT NULL DEFAULT 1,
                no_pets INTEGER NOT NULL DEFAULT 1,
                is_airbnb INTEGER NOT NULL DEFAULT 0,
                abnb_entire_private_bath INTEGER NOT NULL DEFAULT 0,
                abnb_free_cancel INTEGER NOT NULL DEFAULT 0,
                abnb_guest_favorite INTEGER NOT NULL DEFAULT 0,
                abnb_near_hub INTEGER NOT NULL DEFAULT 0,
                booking_ref TEXT DEFAULT '',
                free_cancel_deadline TEXT DEFAULT '',
                notes TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS accommodation_prices (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                accommodation_id INTEGER NOT NULL,
                recorded_date TEXT NOT NULL,
                price_krw INTEGER NOT NULL,
                note TEXT DEFAULT '',
                FOREIGN KEY (accommodation_id) REFERENCES accommodations(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS return_flight_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recorded_date TEXT NOT NULL,
                airline TEXT NOT NULL,
                route TEXT NOT NULL,
                cabin_class TEXT NOT NULL,
                tax_surcharge_krw INTEGER NOT NULL,
                mileage_required INTEGER NOT NULL DEFAULT 0,
                seat_status TEXT NOT NULL DEFAULT '좌석 있음',
                note TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS itinerary (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trip_date TEXT NOT NULL,
                day_label TEXT NOT NULL,
                city TEXT NOT NULL,
                route_plan TEXT NOT NULL,
                reservation_info TEXT DEFAULT '',
                confirmed INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS dining_spots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                city TEXT NOT NULL,
                name TEXT NOT NULL,
                category TEXT NOT NULL,
                rating REAL NOT NULL,
                review_count INTEGER NOT NULL DEFAULT 0,
                signature_menu TEXT DEFAULT '',
                reservation_status TEXT DEFAULT '워크인',
                reservation_url TEXT DEFAULT '',
                google_maps_url TEXT DEFAULT '',
                note TEXT DEFAULT '',
                review_group TEXT DEFAULT '🇰🇷 한국인 호평'
            );

            CREATE TABLE IF NOT EXISTS budget_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL,
                item_name TEXT NOT NULL,
                estimated_krw INTEGER NOT NULL DEFAULT 0,
                mileage INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT '예상',
                note TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS prep_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                due_date TEXT NOT NULL,
                category TEXT NOT NULL,
                task_name TEXT NOT NULL,
                priority TEXT NOT NULL DEFAULT '필수',
                status TEXT NOT NULL DEFAULT '미완료',
                action_url TEXT DEFAULT '',
                note TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS app_settings (
                setting_key TEXT PRIMARY KEY,
                setting_value TEXT NOT NULL,
                updated_at TEXT DEFAULT ''
            );
            """
        )

        sample = _sample_dataset()
        if conn.execute("SELECT COUNT(*) FROM accommodations").fetchone()[0] == 0:
            for tbl, rows in sample.items():
                cols = TABLE_COLUMNS[tbl]
                placeholders = ", ".join(["?"] * len(cols))
                conn.executemany(
                    f"INSERT INTO {tbl} ({', '.join(cols)}) VALUES ({placeholders})",
                    rows,
                )
        else:
            for extra_tbl in ("budget_items", "prep_tasks"):
                if conn.execute(f"SELECT COUNT(*) FROM {extra_tbl}").fetchone()[0] == 0:
                    cols = TABLE_COLUMNS[extra_tbl]
                    placeholders = ", ".join(["?"] * len(cols))
                    conn.executemany(
                        f"INSERT INTO {extra_tbl} ({', '.join(cols)}) VALUES ({placeholders})",
                        sample[extra_tbl],
                    )
            _migrate_existing_sqlite(conn, sample)


def _is_combined_rome_budget(name: str) -> bool:
    s = str(name or "")
    return "로마" in s and ("4박" in s or ("입국" in s and "3박" in s) or ("1박" in s and "3박" in s))


def _migrate_existing_sqlite(conn: sqlite3.Connection, sample: dict[str, list[list[Any]]]) -> None:
    """Idempotently migrate older SQLite schemas/seed rows while preserving user edits."""
    # 1) Ensure review_group column exists on dining_spots
    d_cols = {row[1] for row in conn.execute("PRAGMA table_info(dining_spots)").fetchall()}
    if "review_group" not in d_cols:
        conn.execute("ALTER TABLE dining_spots ADD COLUMN review_group TEXT DEFAULT '🇰🇷 한국인 호평'")

    # 2) Split legacy combined Rome 4-night budget item into 2 rows (1-night entry + 3-night return)
    budget_rows = conn.execute("SELECT id, item_name FROM budget_items").fetchall()
    old_rome = next((r for r in budget_rows if _is_combined_rome_budget(r["item_name"])), None)
    if old_rome:
        conn.execute(
            """
            UPDATE budget_items
            SET item_name = ?, estimated_krw = ?, status = ?, note = ?
            WHERE id = ?
            """,
            (
                "로마 입국 숙소 (9/22, 1박 예상)",
                300000,
                "예상",
                "테르미니 북서/정문 안전구역 호텔 1박 예상가",
                old_rome["id"],
            ),
        )
        has_return_rome = any("로마 복귀 숙소" in str(r["item_name"]) for r in budget_rows)
        if not has_return_rome:
            conn.execute(
                """
                INSERT INTO budget_items (category, item_name, estimated_krw, mileage, status, note)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    "숙소",
                    "로마 복귀 숙소 (9/29~10/2, 3박 확정)",
                    716500,
                    0,
                    "확정",
                    "도심 속 아늑한 헤이븐 (Urban Cozy Haven) €500.00 (결제 예정 2027-09-16)",
                ),
            )

    # 3) Backfill missing Rome confirmed & 1st-night hotel accommodations if absent
    has_haven = conn.execute(
        "SELECT 1 FROM accommodations WHERE name LIKE '%Urban Cozy Haven%' OR name LIKE '%아늑한 헤이븐%'"
    ).fetchone()
    if not has_haven:
        acc_cols = TABLE_COLUMNS["accommodations"][1:]
        acc_ph = ", ".join(["?"] * len(acc_cols))
        for row in sample["accommodations"]:
            if int(row[0]) >= 9:
                cur = conn.execute(
                    f"INSERT INTO accommodations ({', '.join(acc_cols)}) VALUES ({acc_ph})",
                    row[1:],
                )
                new_acc_id = cur.lastrowid
                conn.execute(
                    "INSERT INTO accommodation_prices (accommodation_id, recorded_date, price_krw, note) VALUES (?, ?, ?, ?)",
                    (new_acc_id, "2026-12-27", int(row[8]), "초기 반영가"),
                )

    # 4) Upgrade legacy fake sample flight logs to real monthly Korean Air tiers
    has_legacy_flight = conn.execute(
        "SELECT 1 FROM return_flight_logs WHERE recorded_date = '2026-11-15' AND tax_surcharge_krw = 228000"
    ).fetchone()
    if has_legacy_flight:
        conn.execute("DELETE FROM return_flight_logs")
        cols = TABLE_COLUMNS["return_flight_logs"]
        ph = ", ".join(["?"] * len(cols))
        conn.executemany(
            f"INSERT INTO return_flight_logs ({', '.join(cols)}) VALUES ({ph})",
            sample["return_flight_logs"],
        )

    # 5) Upgrade legacy itinerary without KE931/KE932 flight times
    has_ke931 = conn.execute(
        "SELECT 1 FROM itinerary WHERE route_plan LIKE '%KE931%'"
    ).fetchone()
    if not has_ke931 and conn.execute("SELECT COUNT(*) FROM itinerary").fetchone()[0] <= 11:
        conn.execute("DELETE FROM itinerary")
        cols = TABLE_COLUMNS["itinerary"]
        ph = ", ".join(["?"] * len(cols))
        conn.executemany(
            f"INSERT INTO itinerary ({', '.join(cols)}) VALUES ({ph})",
            sample["itinerary"],
        )

    # 6) Upgrade dining_spots to 30 curated KR/Local spots if still on initial <=12 sample rows
    if conn.execute("SELECT COUNT(*) FROM dining_spots").fetchone()[0] <= 12:
        conn.execute("DELETE FROM dining_spots")
        cols = TABLE_COLUMNS["dining_spots"]
        ph = ", ".join(["?"] * len(cols))
        conn.executemany(
            f"INSERT INTO dining_spots ({', '.join(cols)}) VALUES ({ph})",
            sample["dining_spots"],
        )

    # 7) Backfill Positano Tennis Court task if absent
    has_tennis = conn.execute(
        "SELECT 1 FROM prep_tasks WHERE task_name LIKE '%Tennis al Settimo Piano%' OR task_name LIKE '%테니스%'"
    ).fetchone()
    if not has_tennis:
        for row in sample["prep_tasks"]:
            if "Tennis al Settimo Piano" in str(row[3]):
                cols = TABLE_COLUMNS["prep_tasks"][1:]
                ph = ", ".join(["?"] * len(cols))
                conn.execute(
                    f"INSERT INTO prep_tasks ({', '.join(cols)}) VALUES ({ph})",
                    row[1:],
                )
                break


def _init_gsheets() -> None:
    """Ensure all 7 worksheets exist in Google Sheets, seed if empty, and run safe migrations."""
    ss = _get_spreadsheet()
    existing_titles = {ws.title for ws in ss.worksheets()}
    sample = _sample_dataset()
    seeded_any = False

    for tbl, cols in TABLE_COLUMNS.items():
        if tbl not in existing_titles:
            ws = ss.add_worksheet(title=tbl, rows=200, cols=len(cols))
            ws.update([cols] + sample[tbl], value_input_option="USER_ENTERED")
            seeded_any = True
        else:
            ws = ss.worksheet(tbl)
            values = ws.get_all_values()
            if not values:
                ws.update([cols] + sample[tbl], value_input_option="USER_ENTERED")
                seeded_any = True

    # Safe idempotent migration: split legacy combined Rome 4-night budget row if still present
    try:
        ws_b = ss.worksheet("budget_items")
        b_vals = ws_b.get_all_values()
        if len(b_vals) > 1:
            has_return_rome = any("로마 복귀 숙소" in str(r[2]) for r in b_vals[1:] if len(r) > 2)
            for idx, r in enumerate(b_vals[1:], start=2):
                if len(r) > 2 and _is_combined_rome_budget(str(r[2])):
                    _ws_update_range(
                        ws_b,
                        f"A{idx}:G{idx}",
                        [[r[0], "숙소", "로마 입국 숙소 (9/22, 1박 예상)", 300000, 0, "예상", "테르미니 북서/정문 안전구역 호텔 1박 예상가"]],
                    )
                    if not has_return_rome:
                        max_id = max((int(x[0]) for x in b_vals[1:] if x and str(x[0]).isdigit()), default=0)
                        ws_b.append_row(
                            [max_id + 1, "숙소", "로마 복귀 숙소 (9/29~10/2, 3박 확정)", 716500, 0, "확정", "도심 속 아늑한 헤이븐 (Urban Cozy Haven) €500.00 (결제 예정 2027-09-16)"],
                            value_input_option="USER_ENTERED",
                        )
                    seeded_any = True
                    break
    except Exception:
        pass

    if seeded_any:
        _clear_gsheets_cache()


# ---------------------------------------------------------------------------
# Query & Mutation Helpers (Hybrid)
# ---------------------------------------------------------------------------

def _enrich_accommodations(
    accs: list[dict[str, Any]],
    prices: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    city_order = {"로마": 1, "소렌토": 2, "아말피": 3}
    latest_by_acc: dict[int, dict[str, Any]] = {}
    for p in sorted(prices, key=lambda x: (x["recorded_date"], x["id"])):
        latest_by_acc[int(p["accommodation_id"])] = p

    enriched: list[dict[str, Any]] = []
    for a in accs:
        row = dict(a)
        latest_rec = latest_by_acc.get(int(row["id"]))
        latest_price = int(latest_rec["price_krw"]) if latest_rec else int(row["baseline_price_krw"])
        row["latest_price_krw"] = latest_price
        row["latest_recorded_date"] = latest_rec["recorded_date"] if latest_rec else None

        base = int(row["baseline_price_krw"]) or 1
        drop_pct = round((base - latest_price) / base * 100.0, 2)
        row["drop_pct"] = drop_pct
        row["is_drop_alert"] = drop_pct >= 5.0
        row["is_amalfi_confirmed_alert"] = (
            row["city"] == "아말피" and row["status"] == "예약 확정" and drop_pct >= 5.0
        )
        enriched.append(row)

    enriched.sort(
        key=lambda r: (
            city_order.get(r["city"], 4),
            0 if r["status"] == "예약 확정" else 1,
            int(r["id"]),
        )
    )
    return enriched


def fetch_accommodations_with_latest_price(db_path: Path = DB_PATH) -> list[dict[str, Any]]:
    if is_cloud_backend():
        accs = _read_gsheet_table("accommodations")
        prices = _read_gsheet_table("accommodation_prices")
        return _enrich_accommodations(accs, prices)

    with get_connection(db_path) as conn:
        accs = [dict(r) for r in conn.execute("SELECT * FROM accommodations").fetchall()]
        prices = [dict(r) for r in conn.execute("SELECT * FROM accommodation_prices").fetchall()]
    return _enrich_accommodations(accs, prices)


def fetch_price_history(city: str | None = None, db_path: Path = DB_PATH) -> list[dict[str, Any]]:
    if is_cloud_backend():
        accs = {int(a["id"]): a for a in _read_gsheet_table("accommodations")}
        prices = _read_gsheet_table("accommodation_prices")
        joined: list[dict[str, Any]] = []
        for p in prices:
            acc = accs.get(int(p["accommodation_id"]))
            if not acc:
                continue
            if city and city != "전체" and acc["city"] != city:
                continue
            joined.append(
                {
                    "id": p["id"],
                    "accommodation_id": p["accommodation_id"],
                    "city": acc["city"],
                    "name": acc["name"],
                    "platform": acc["platform"],
                    "status": acc["status"],
                    "baseline_price_krw": acc["baseline_price_krw"],
                    "recorded_date": p["recorded_date"],
                    "price_krw": p["price_krw"],
                    "note": p["note"],
                }
            )
        joined.sort(key=lambda r: (r["recorded_date"], int(r["id"])))
        return joined

    query = """
        SELECT
            ap.id, ap.accommodation_id, a.city, a.name, a.platform, a.status,
            a.baseline_price_krw, ap.recorded_date, ap.price_krw, ap.note
        FROM accommodation_prices ap
        JOIN accommodations a ON a.id = ap.accommodation_id
    """
    params: list[Any] = []
    if city and city != "전체":
        query += " WHERE a.city = ?"
        params.append(city)
    query += " ORDER BY ap.recorded_date ASC, ap.id ASC"
    with get_connection(db_path) as conn:
        return [dict(r) for r in conn.execute(query, params).fetchall()]


def add_accommodation(
    *,
    city: str,
    name: str,
    platform: str,
    status: str,
    checkin_date: str,
    checkout_date: str,
    nights: int,
    baseline_price_krw: int,
    recorded_date: str,
    free_cancellation: bool,
    breakfast_included: bool,
    non_smoking: bool,
    no_pets: bool,
    abnb_entire_private_bath: bool = False,
    abnb_free_cancel: bool = False,
    abnb_guest_favorite: bool = False,
    abnb_near_hub: bool = False,
    booking_ref: str = "",
    free_cancel_deadline: str = "",
    notes: str = "",
    db_path: Path = DB_PATH,
) -> int:
    clean_platform = _validate_platform(platform)
    is_airbnb = 1 if clean_platform == "에어비앤비" else 0
    payload = [
        city,
        name.strip(),
        clean_platform,
        status,
        checkin_date,
        checkout_date,
        int(nights),
        int(baseline_price_krw),
        int(free_cancellation),
        int(breakfast_included),
        int(non_smoking),
        int(no_pets),
        is_airbnb,
        int(abnb_entire_private_bath) if is_airbnb else 0,
        int(abnb_free_cancel) if is_airbnb else 0,
        int(abnb_guest_favorite) if is_airbnb else 0,
        int(abnb_near_hub) if is_airbnb else 0,
        booking_ref.strip(),
        free_cancel_deadline.strip(),
        notes.strip(),
    ]

    if is_cloud_backend():
        ss = _get_spreadsheet()
        acc_id = _next_id(_read_gsheet_table("accommodations"))
        price_id = _next_id(_read_gsheet_table("accommodation_prices"))
        ss.worksheet("accommodations").append_row([acc_id, *payload], value_input_option="USER_ENTERED")
        ss.worksheet("accommodation_prices").append_row(
            [price_id, acc_id, recorded_date, int(baseline_price_krw), "신규 등록 기준가"],
            value_input_option="USER_ENTERED",
        )
        _clear_gsheets_cache()
        return acc_id

    with get_connection(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO accommodations (
                city, name, platform, status, checkin_date, checkout_date, nights,
                baseline_price_krw, free_cancellation, breakfast_included, non_smoking, no_pets,
                is_airbnb, abnb_entire_private_bath, abnb_free_cancel, abnb_guest_favorite,
                abnb_near_hub, booking_ref, free_cancel_deadline, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            payload,
        )
        acc_id = cur.lastrowid
        conn.execute(
            """
            INSERT INTO accommodation_prices (accommodation_id, recorded_date, price_krw, note)
            VALUES (?, ?, ?, ?)
            """,
            (acc_id, recorded_date, int(baseline_price_krw), "신규 등록 기준가"),
        )
        return acc_id


def add_price_record(
    accommodation_id: int,
    recorded_date: str,
    price_krw: int,
    note: str = "",
    db_path: Path = DB_PATH,
) -> None:
    if is_cloud_backend():
        ss = _get_spreadsheet()
        price_id = _next_id(_read_gsheet_table("accommodation_prices"))
        ss.worksheet("accommodation_prices").append_row(
            [price_id, int(accommodation_id), recorded_date, int(price_krw), note.strip()],
            value_input_option="USER_ENTERED",
        )
        _clear_gsheets_cache()
        return

    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO accommodation_prices (accommodation_id, recorded_date, price_krw, note)
            VALUES (?, ?, ?, ?)
            """,
            (int(accommodation_id), recorded_date, int(price_krw), note.strip()),
        )


def update_accommodation(
    accommodation_id: int,
    *,
    status: str,
    baseline_price_krw: int,
    free_cancellation: bool,
    breakfast_included: bool,
    non_smoking: bool,
    no_pets: bool,
    abnb_entire_private_bath: bool,
    abnb_free_cancel: bool,
    abnb_guest_favorite: bool,
    abnb_near_hub: bool,
    booking_ref: str,
    free_cancel_deadline: str,
    notes: str,
    db_path: Path = DB_PATH,
) -> None:
    if is_cloud_backend():
        ss = _get_spreadsheet()
        ws = ss.worksheet("accommodations")
        all_vals = ws.get_all_values()
        if not all_vals:
            return
        headers = all_vals[0]
        target_row_idx = None
        existing_row: dict[str, Any] = {}
        for idx, raw in enumerate(all_vals[1:], start=2):
            if raw and str(raw[0]).strip() == str(int(accommodation_id)):
                target_row_idx = idx
                padded = list(raw) + [""] * (len(headers) - len(raw))
                existing_row = dict(zip(headers, padded))
                break
        if target_row_idx is None:
            return

        existing_row.update(
            {
                "status": status,
                "baseline_price_krw": int(baseline_price_krw),
                "free_cancellation": int(free_cancellation),
                "breakfast_included": int(breakfast_included),
                "non_smoking": int(non_smoking),
                "no_pets": int(no_pets),
                "abnb_entire_private_bath": int(abnb_entire_private_bath),
                "abnb_free_cancel": int(abnb_free_cancel),
                "abnb_guest_favorite": int(abnb_guest_favorite),
                "abnb_near_hub": int(abnb_near_hub),
                "booking_ref": booking_ref.strip(),
                "free_cancel_deadline": free_cancel_deadline.strip(),
                "notes": notes.strip(),
            }
        )
        updated_values = [existing_row.get(col, "") for col in TABLE_COLUMNS["accommodations"]]
        _ws_update_range(ws, f"A{target_row_idx}:U{target_row_idx}", [updated_values])
        _clear_gsheets_cache()
        return

    with get_connection(db_path) as conn:
        conn.execute(
            """
            UPDATE accommodations
            SET status = ?,
                baseline_price_krw = ?,
                free_cancellation = ?,
                breakfast_included = ?,
                non_smoking = ?,
                no_pets = ?,
                abnb_entire_private_bath = ?,
                abnb_free_cancel = ?,
                abnb_guest_favorite = ?,
                abnb_near_hub = ?,
                booking_ref = ?,
                free_cancel_deadline = ?,
                notes = ?
            WHERE id = ?
            """,
            (
                status,
                int(baseline_price_krw),
                int(free_cancellation),
                int(breakfast_included),
                int(non_smoking),
                int(no_pets),
                int(abnb_entire_private_bath),
                int(abnb_free_cancel),
                int(abnb_guest_favorite),
                int(abnb_near_hub),
                booking_ref.strip(),
                free_cancel_deadline.strip(),
                notes.strip(),
                int(accommodation_id),
            ),
        )


def fetch_return_flight_logs(db_path: Path = DB_PATH) -> list[dict[str, Any]]:
    if is_cloud_backend():
        rows = _read_gsheet_table("return_flight_logs")
    else:
        with get_connection(db_path) as conn:
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM return_flight_logs ORDER BY recorded_date ASC, id ASC"
                ).fetchall()
            ]

    normalized: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        if "tax_surcharge_krw" not in item:
            item["tax_surcharge_krw"] = int(item.get("price_krw", 0) or 0)
        else:
            item["tax_surcharge_krw"] = int(item.get("tax_surcharge_krw", 0) or 0)
        item["mileage_required"] = int(item.get("mileage_required", 0) or 0)
        item["airline"] = str(item.get("airline", "") or "")
        item["route"] = str(item.get("route", "") or "")
        item["cabin_class"] = str(item.get("cabin_class", "") or "")
        item["seat_status"] = str(item.get("seat_status", "") or "")
        item["note"] = str(item.get("note", "") or "")
        normalized.append(item)

    normalized.sort(key=lambda r: (str(r.get("recorded_date", "")), int(r.get("id", 0) or 0)))
    return normalized


def add_return_flight_log(
    *,
    recorded_date: str,
    airline: str,
    route: str,
    cabin_class: str,
    tax_surcharge_krw: int,
    mileage_required: int,
    seat_status: str,
    note: str = "",
    db_path: Path = DB_PATH,
) -> None:
    if is_cloud_backend():
        ss = _get_spreadsheet()
        next_id = _next_id(_read_gsheet_table("return_flight_logs"))
        ss.worksheet("return_flight_logs").append_row(
            [
                next_id,
                recorded_date,
                airline.strip(),
                route.strip(),
                cabin_class.strip(),
                int(tax_surcharge_krw),
                int(mileage_required),
                seat_status.strip(),
                note.strip(),
            ],
            value_input_option="USER_ENTERED",
        )
        _clear_gsheets_cache()
        return

    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO return_flight_logs (
                recorded_date, airline, route, cabin_class, tax_surcharge_krw,
                mileage_required, seat_status, note
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                recorded_date,
                airline.strip(),
                route.strip(),
                cabin_class.strip(),
                int(tax_surcharge_krw),
                int(mileage_required),
                seat_status.strip(),
                note.strip(),
            ),
        )


def fetch_itinerary(db_path: Path = DB_PATH) -> list[dict[str, Any]]:
    if is_cloud_backend():
        rows = _read_gsheet_table("itinerary")
        rows.sort(key=lambda r: (r["trip_date"], int(r["id"])))
        return rows

    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM itinerary ORDER BY trip_date ASC, id ASC"
        ).fetchall()
        return [dict(r) for r in rows]


def add_itinerary_item(
    *,
    trip_date: str,
    day_label: str,
    city: str,
    route_plan: str,
    reservation_info: str,
    confirmed: bool,
    db_path: Path = DB_PATH,
) -> None:
    if is_cloud_backend():
        ss = _get_spreadsheet()
        next_id = _next_id(_read_gsheet_table("itinerary"))
        ss.worksheet("itinerary").append_row(
            [
                next_id,
                trip_date,
                day_label.strip(),
                city.strip(),
                route_plan.strip(),
                reservation_info.strip(),
                int(confirmed),
            ],
            value_input_option="USER_ENTERED",
        )
        _clear_gsheets_cache()
        return

    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO itinerary (trip_date, day_label, city, route_plan, reservation_info, confirmed)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                trip_date,
                day_label.strip(),
                city.strip(),
                route_plan.strip(),
                reservation_info.strip(),
                int(confirmed),
            ),
        )


def fetch_dining_spots(
    city: str | None = None,
    category: str | None = None,
    review_group: str | None = None,
    db_path: Path = DB_PATH,
) -> list[dict[str, Any]]:
    if is_cloud_backend():
        rows = _read_gsheet_table("dining_spots")
        for r in rows:
            if not str(r.get("review_group", "")).strip():
                r["review_group"] = "🇰🇷 한국인 호평"
        if city and city != "전체":
            rows = [r for r in rows if r["city"] == city]
        if category and category != "전체":
            rows = [r for r in rows if r["category"] == category]
        if review_group and review_group != "전체":
            rows = [r for r in rows if r.get("review_group") == review_group]
        rows.sort(key=lambda r: (-float(r["rating"]), -int(r["review_count"]), int(r["id"])))
        return rows

    query = "SELECT * FROM dining_spots WHERE 1=1"
    params: list[Any] = []
    if city and city != "전체":
        query += " AND city = ?"
        params.append(city)
    if category and category != "전체":
        query += " AND category = ?"
        params.append(category)
    if review_group and review_group != "전체":
        query += " AND review_group = ?"
        params.append(review_group)
    query += " ORDER BY rating DESC, review_count DESC, id ASC"
    with get_connection(db_path) as conn:
        return [dict(r) for r in conn.execute(query, params).fetchall()]


def add_dining_spot(
    *,
    city: str,
    name: str,
    category: str,
    rating: float,
    review_count: int,
    signature_menu: str,
    reservation_status: str = "워크인",
    reservation_url: str = "",
    google_maps_url: str = "",
    note: str = "",
    review_group: str = "🇰🇷 한국인 호평",
    db_path: Path = DB_PATH,
) -> None:
    if is_cloud_backend():
        ss = _get_spreadsheet()
        next_id = _next_id(_read_gsheet_table("dining_spots"))
        ss.worksheet("dining_spots").append_row(
            [
                next_id,
                city,
                name.strip(),
                category,
                round(float(rating), 1),
                int(review_count),
                signature_menu.strip(),
                reservation_status.strip(),
                reservation_url.strip(),
                google_maps_url.strip(),
                note.strip(),
                review_group.strip(),
            ],
            value_input_option="USER_ENTERED",
        )
        _clear_gsheets_cache()
        return

    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO dining_spots (
                city, name, category, rating, review_count, signature_menu,
                reservation_status, reservation_url, google_maps_url, note, review_group
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                city,
                name.strip(),
                category,
                round(float(rating), 1),
                int(review_count),
                signature_menu.strip(),
                reservation_status.strip(),
                reservation_url.strip(),
                google_maps_url.strip(),
                note.strip(),
                review_group.strip(),
            ),
        )


def fetch_budget_items(db_path: Path = DB_PATH) -> list[dict[str, Any]]:
    cat_rank = {c: idx for idx, c in enumerate(BUDGET_CATEGORIES)}

    def _sort_key(r: dict[str, Any]) -> tuple[int, int, int]:
        cat = str(r.get("category", ""))
        name = str(r.get("item_name", ""))
        sub_rank = 5
        if cat == "숙소":
            if "로마 입국" in name:
                sub_rank = 1
            elif "로마 복귀" in name or "로마" in name:
                sub_rank = 2
            elif "소렌토" in name:
                sub_rank = 3
            elif "아말피" in name:
                sub_rank = 4
        return (cat_rank.get(cat, 99), sub_rank, int(r.get("id", 0)))

    if is_cloud_backend():
        rows = _read_gsheet_table("budget_items")
        rows.sort(key=_sort_key)
        return rows

    with get_connection(db_path) as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM budget_items ORDER BY id ASC").fetchall()]
        rows.sort(key=_sort_key)
        return rows


def add_budget_item(
    *,
    category: str,
    item_name: str,
    estimated_krw: int,
    mileage: int,
    status: str,
    note: str = "",
    db_path: Path = DB_PATH,
) -> None:
    if is_cloud_backend():
        ss = _get_spreadsheet()
        next_id = _next_id(_read_gsheet_table("budget_items"))
        ss.worksheet("budget_items").append_row(
            [
                next_id,
                category.strip(),
                item_name.strip(),
                int(estimated_krw),
                int(mileage),
                status.strip(),
                note.strip(),
            ],
            value_input_option="USER_ENTERED",
        )
        _clear_gsheets_cache()
        return

    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO budget_items (category, item_name, estimated_krw, mileage, status, note)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                category.strip(),
                item_name.strip(),
                int(estimated_krw),
                int(mileage),
                status.strip(),
                note.strip(),
            ),
        )


def update_budget_item(
    item_id: int,
    *,
    estimated_krw: int,
    mileage: int,
    status: str,
    note: str = "",
    db_path: Path = DB_PATH,
) -> None:
    if is_cloud_backend():
        ss = _get_spreadsheet()
        ws = ss.worksheet("budget_items")
        all_vals = ws.get_all_values()
        if not all_vals:
            return
        headers = all_vals[0]
        for idx, raw in enumerate(all_vals[1:], start=2):
            if raw and str(raw[0]).strip() == str(int(item_id)):
                padded = list(raw) + [""] * (len(headers) - len(raw))
                existing = dict(zip(headers, padded))
                existing.update(
                    {
                        "estimated_krw": int(estimated_krw),
                        "mileage": int(mileage),
                        "status": status.strip(),
                        "note": note.strip(),
                    }
                )
                updated = [existing.get(col, "") for col in TABLE_COLUMNS["budget_items"]]
                _ws_update_range(ws, f"A{idx}:G{idx}", [updated])
                _clear_gsheets_cache()
                return
        return

    with get_connection(db_path) as conn:
        conn.execute(
            """
            UPDATE budget_items
            SET estimated_krw = ?, mileage = ?, status = ?, note = ?
            WHERE id = ?
            """,
            (int(estimated_krw), int(mileage), status.strip(), note.strip(), int(item_id)),
        )


def fetch_prep_tasks(db_path: Path = DB_PATH) -> list[dict[str, Any]]:
    if is_cloud_backend():
        rows = _read_gsheet_table("prep_tasks")
    else:
        with get_connection(db_path) as conn:
            rows = [
                dict(r)
                for r in conn.execute("SELECT * FROM prep_tasks ORDER BY due_date ASC, id ASC").fetchall()
            ]
    rows.sort(key=lambda r: (str(r.get("due_date", "")), int(r.get("id", 0) or 0)))
    return rows


def add_prep_task(
    *,
    due_date: str,
    category: str,
    task_name: str,
    priority: str = "필수",
    status: str = "미완료",
    action_url: str = "",
    note: str = "",
    db_path: Path = DB_PATH,
) -> None:
    if is_cloud_backend():
        ss = _get_spreadsheet()
        next_id = _next_id(_read_gsheet_table("prep_tasks"))
        ss.worksheet("prep_tasks").append_row(
            [
                next_id,
                due_date,
                category.strip(),
                task_name.strip(),
                priority.strip(),
                status.strip(),
                action_url.strip(),
                note.strip(),
            ],
            value_input_option="USER_ENTERED",
        )
        _clear_gsheets_cache()
        return

    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO prep_tasks (due_date, category, task_name, priority, status, action_url, note)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                due_date,
                category.strip(),
                task_name.strip(),
                priority.strip(),
                status.strip(),
                action_url.strip(),
                note.strip(),
            ),
        )


def update_prep_task(
    task_id: int,
    *,
    status: str,
    due_date: str,
    action_url: str = "",
    note: str = "",
    db_path: Path = DB_PATH,
) -> None:
    if is_cloud_backend():
        ss = _get_spreadsheet()
        ws = ss.worksheet("prep_tasks")
        all_vals = ws.get_all_values()
        if not all_vals:
            return
        headers = all_vals[0]
        for idx, raw in enumerate(all_vals[1:], start=2):
            if raw and str(raw[0]).strip() == str(int(task_id)):
                padded = list(raw) + [""] * (len(headers) - len(raw))
                existing = dict(zip(headers, padded))
                existing.update(
                    {
                        "status": status.strip(),
                        "due_date": due_date.strip(),
                        "action_url": action_url.strip(),
                        "note": note.strip(),
                    }
                )
                updated = [existing.get(col, "") for col in TABLE_COLUMNS["prep_tasks"]]
                _ws_update_range(ws, f"A{idx}:H{idx}", [updated])
                _clear_gsheets_cache()
                return
        return

    with get_connection(db_path) as conn:
        conn.execute(
            """
            UPDATE prep_tasks
            SET status = ?, due_date = ?, action_url = ?, note = ?
            WHERE id = ?
            """,
            (status.strip(), due_date.strip(), action_url.strip(), note.strip(), int(task_id)),
        )


# ---------------------------------------------------------------------------
# App Settings & Access PIN Helpers (Hybrid Google Sheets / SQLite)
# ---------------------------------------------------------------------------

def hash_pin(pin: str) -> str:
    """Return a salted SHA-256 hash string for storing an access PIN safely."""
    salt = secrets.token_hex(8)
    digest = hashlib.sha256(f"{salt}:{pin}".encode("utf-8")).hexdigest()
    return f"sha256:{salt}:{digest}"


def verify_pin(pin: str, stored_value: str) -> bool:
    """Verify a candidate PIN against a salted SHA-256 hash (or legacy plaintext)."""
    if not stored_value:
        return False
    if stored_value.startswith("sha256:"):
        parts = stored_value.split(":", 2)
        if len(parts) != 3:
            return False
        _, salt, expected_hex = parts
        candidate_hex = hashlib.sha256(f"{salt}:{pin}".encode("utf-8")).hexdigest()
        return hmac.compare_digest(candidate_hex, expected_hex)
    return hmac.compare_digest(pin, stored_value)


def _read_gsheet_settings() -> dict[str, str]:
    ss = _get_spreadsheet()
    existing_titles = {ws.title for ws in ss.worksheets()}
    if "app_settings" not in existing_titles:
        return {}
    ws = ss.worksheet("app_settings")
    vals = ws.get_all_values()
    result: dict[str, str] = {}
    for row in vals[1:]:
        if len(row) >= 2 and str(row[0]).strip():
            result[str(row[0]).strip()] = str(row[1]).strip()
    return result


def get_setting(key: str, db_path: Path = DB_PATH) -> str | None:
    if is_cloud_backend():
        try:
            settings = _read_gsheet_settings()
            val = settings.get(key)
            return val if val else None
        except Exception:
            return None

    with get_connection(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS app_settings (
                setting_key TEXT PRIMARY KEY,
                setting_value TEXT NOT NULL,
                updated_at TEXT DEFAULT ''
            )
            """
        )
        row = conn.execute(
            "SELECT setting_value FROM app_settings WHERE setting_key = ?",
            (key,),
        ).fetchone()
        return str(row["setting_value"]) if row and row["setting_value"] else None


def set_setting(key: str, value: str, db_path: Path = DB_PATH) -> None:
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    if is_cloud_backend():
        ss = _get_spreadsheet()
        existing_titles = {ws.title for ws in ss.worksheets()}
        if "app_settings" not in existing_titles:
            ws = ss.add_worksheet(title="app_settings", rows=50, cols=3)
            ws.update([["setting_key", "setting_value", "updated_at"], [key, value, now_iso]], value_input_option="USER_ENTERED")
            _clear_gsheets_cache()
            return

        ws = ss.worksheet("app_settings")
        vals = ws.get_all_values()
        if not vals:
            ws.update([["setting_key", "setting_value", "updated_at"], [key, value, now_iso]], value_input_option="USER_ENTERED")
            _clear_gsheets_cache()
            return

        for idx, row in enumerate(vals[1:], start=2):
            if row and str(row[0]).strip() == key:
                _ws_update_range(ws, f"A{idx}:C{idx}", [[key, value, now_iso]])
                _clear_gsheets_cache()
                return
        ws.append_row([key, value, now_iso], value_input_option="USER_ENTERED")
        _clear_gsheets_cache()
        return

    with get_connection(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS app_settings (
                setting_key TEXT PRIMARY KEY,
                setting_value TEXT NOT NULL,
                updated_at TEXT DEFAULT ''
            )
            """
        )
        conn.execute(
            """
            INSERT INTO app_settings (setting_key, setting_value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(setting_key) DO UPDATE SET
                setting_value = excluded.setting_value,
                updated_at = excluded.updated_at
            """,
            (key, value, now_iso),
        )

