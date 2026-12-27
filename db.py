"""Hybrid SQLite (local) + Google Sheets (Streamlit Cloud) database layer.

When running on Streamlit Community Cloud with `GSHEETS_SPREADSHEET_ID` and
`[gcp_service_account]` configured in `st.secrets`, all reads and writes go
directly to Google Sheets so data persists across container restarts.
When running locally without secrets, it transparently falls back to SQLite.
"""

from __future__ import annotations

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
        "price_krw", "mileage_required", "seat_status", "note",
    ],
    "itinerary": [
        "id", "trip_date", "day_label", "city", "route_plan", "reservation_info", "confirmed",
    ],
    "dining_spots": [
        "id", "city", "name", "category", "rating", "review_count", "signature_menu", "note",
    ],
}

INT_COLUMNS = {
    "id", "nights", "baseline_price_krw", "free_cancellation", "breakfast_included",
    "non_smoking", "no_pets", "is_airbnb", "abnb_entire_private_bath",
    "abnb_free_cancel", "abnb_guest_favorite", "abnb_near_hub",
    "accommodation_id", "price_krw", "mileage_required", "confirmed", "review_count",
}
FLOAT_COLUMNS = {"rating"}


# ---------------------------------------------------------------------------
# Backend Detection & Google Sheets Client
# ---------------------------------------------------------------------------

def _get_gsheets_secrets() -> tuple[str, dict[str, Any]] | None:
    """Return (spreadsheet_id, service_account_dict) if configured in st.secrets."""
    try:
        import streamlit as st

        spreadsheet_id = st.secrets.get("GSHEETS_SPREADSHEET_ID")
        sa_info = st.secrets.get("gcp_service_account")
        if spreadsheet_id and sa_info:
            return str(spreadsheet_id).strip(), dict(sa_info)
    except Exception:
        pass
    return None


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


def _read_gsheet_table(table_name: str) -> list[dict[str, Any]]:
    import streamlit as st

    @st.cache_data(ttl=60, show_spinner=False)
    def _cached_read(tbl: str) -> list[dict[str, Any]]:
        ss = _get_spreadsheet()
        ws = ss.worksheet(tbl)
        return _parse_sheet_rows(tbl, ws.get_all_values())

    return [dict(r) for r in _cached_read(table_name)]


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(r.get("id", 0)) for r in rows), default=0) + 1


# ---------------------------------------------------------------------------
# Validation & Sample Data
# ---------------------------------------------------------------------------

def _validate_platform(platform: str) -> str:
    cleaned = platform.strip()
    if cleaned.lower() in EXCLUDED_PLATFORMS or "agoda" in cleaned.lower() or "아고다" in cleaned:
        raise ValueError("아고다(Agoda)는 모니터링 제외 플랫폼입니다.")
    return cleaned


def _sample_dataset() -> dict[str, list[list[Any]]]:
    """Return initial sample rows (without header) keyed by table name."""
    accommodations = [
        [1, "로마", "Hotel Artemide (테르미니 인근)", "부킹닷컴", "모니터링", "2027-09-22", "2027-09-23", 1, 345000, 1, 1, 1, 1, 0, 0, 0, 0, 0, "", "2027-09-19", "테르미니역 도보 8분, 조식 평점 우수"],
        [2, "로마", "Monti Boutique Apartment", "에어비앤비", "모니터링", "2027-09-22", "2027-09-23", 1, 290000, 1, 0, 1, 1, 1, 1, 1, 1, 1, "", "2027-09-17", "몬티 지구, 콜로세움·테르미니 도보권, 엘리베이터 유"],
        [3, "소렌토", "Sorrento Time Guest House", "에어비앤비", "예약 확정", "2027-09-23", "2027-09-26", 3, 1030327, 1, 0, 1, 1, 1, 1, 1, 1, 1, "SAMPLE-SRT-01", "2027-09-18 15:00", "Piazza Tasso 336m, 3층 엘리베이터, ★4.98(351건)"],
        [4, "소렌토", "La Piazzetta Guest House", "부킹닷컴", "모니터링", "2027-09-23", "2027-09-26", 3, 1126338, 1, 1, 1, 1, 0, 0, 0, 0, 0, "", "2027-09-18", "부티크 B&B, 조식 포함, 목표가 ₩960,000 이하"],
        [5, "소렌토", "Maison il Conservatorio Sorrento", "호텔스닷컴", "모니터링", "2027-09-23", "2027-09-26", 3, 1271071, 1, 1, 1, 1, 0, 0, 0, 0, 0, "", "2027-09-19", "24시간 컨시어지, 엘리베이터, 조식 포함"],
        [6, "아말피", "D'Amalfi Hospitality (Domus Mariae)", "호텔스닷컴", "예약 확정", "2027-09-26", "2027-09-29", 3, 837831, 1, 1, 1, 1, 0, 0, 0, 0, 0, "SAMPLE-AMF-01", "2027-09-19 10:00", "두오모 광장 26, 이코노미 더블룸, 조식 포함 · 기존가 대비 5%↓ 시 즉시 재예약 검토"],
        [7, "아말피", "Casa Palladino (Amalfi Centro)", "에어비앤비", "예약 확정", "2027-09-26", "2027-09-29", 3, 902790, 1, 0, 1, 1, 1, 1, 1, 1, 1, "SAMPLE-AMF-02", "2027-09-21 15:00", "두오모 도보 2분(163m), 70㎡ 집 전체, 계단 26개, ★4.93"],
        [8, "아말피", "Amalfi Centro Sea View", "익스피디아", "모니터링", "2027-09-26", "2027-09-29", 3, 1145000, 1, 1, 1, 1, 0, 0, 0, 0, 0, "", "2027-09-20", "20㎡ 바다뷰, 방음 우수, 목표가 ₩945,000 이하"],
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
    ]
    return_flight_logs = [
        [1, "2026-11-15", "대한항공 (KE)", "로마(FCO) → 인천(ICN)", "이코노미 (마일리지)", 1380000, 52500, "대기", "성수기 1인 52,500마일 기준"],
        [2, "2026-11-28", "대한항공 (KE)", "로마(FCO) → 인천(ICN)", "이코노미 (마일리지)", 1350000, 52500, "좌석 1석", "10/2 귀국편, 2인 동시 발권 모니터링"],
        [3, "2026-12-10", "대한항공 (KE)", "런던(LHR) → 인천(ICN)", "이코노미 (마일리지)", 1420000, 52500, "좌석 2석", "비즈니스 1인 취소 후 이코노미 2인 전환 검토"],
        [4, "2026-12-18", "대한항공 (KE)", "로마(FCO) → 인천(ICN)", "이코노미 (마일리지)", 1290000, 52500, "좌석 2석", "현금가 소폭 하락, 마일리지 좌석 오픈"],
        [5, "2026-12-26", "대한항공 (KE)", "로마(FCO) → 인천(ICN)", "이코노미 (마일리지)", 1265000, 52500, "좌석 2석", "유류할증료 인하 반영, 발권 적기 검토"],
        [6, "2026-12-26", "아시아나 (OZ)", "로마(FCO) → 인천(ICN)", "이코노미 (현금)", 1195000, 0, "좌석 여유", "현금 대체편 비교 기준"],
    ]
    itinerary = [
        [1, "2027-09-22", "Day 1 (수)", "로마", "인천(ICN) → 로마(FCO) 도착, 테르미니 체크인 및 야경 산책", "대한항공 KE 마일리지 2인 발권 확정 (70,000마일)", 1],
        [2, "2027-09-23", "Day 2 (목)", "로마 → 소렌토", "로마 테르미니 → 나폴리(고속열차) → 소렌토 이동, 타소 광장 산책", "Sorrento Time Guest House 확정 (SAMPLE-SRT-01)", 1],
        [3, "2027-09-24", "Day 3 (금)", "소렌토 (카프리)", "소렌토 항구 → 카프리섬 페리 당일치기 (푸른 동굴·아나카프리)", "페리 현장/사전 예매 예정", 0],
        [4, "2027-09-25", "Day 4 (토)", "소렌토", "소렌토 구시가지·마리나 그란데 여유 일정 및 레몬 농장 투어", "Sorrento Time Guest House 숙박", 1],
        [5, "2027-09-26", "Day 5 (일)", "소렌토 → 아말피", "소렌토 → 아말피 페리 이동(결항 시 광역버스), 두오모 광장 탐방", "D'Amalfi Hospitality / Casa Palladino 중복 확정(택1)", 1],
        [6, "2027-09-27", "Day 6 (월)", "아말피 (포지타노)", "아말피 → 포지타노 페리 당일치기, 스피아지아 그란데 & 절벽 뷰 카페", "페리 티켓 사전 예매 예정", 0],
        [7, "2027-09-28", "Day 7 (화)", "아말피 (라벨로)", "아말피 → 라벨로(버스/택시), 빌라 침브로네·빌라 루폴로 정원", "빌라 침브로네 입장권 현장 구매", 0],
        [8, "2027-09-29", "Day 8 (수)", "아말피 → 이동", "아말피 → 나폴리 공항(NAP) 전용 픽업 차량(4.5시간 전 출발)", "전용 픽업 차량 사전 예약 필요", 0],
        [9, "2027-10-02", "Day 11 (토)", "귀국", "유럽(로마/런던) → 인천(ICN) 귀국편 탑승", "귀국편 마일리지/현금 모니터링 중", 0],
    ]
    dining_spots = [
        [1, "로마", "Roscioli Salumeria con Cucina", "식당", 4.7, 5420, "카르보나라, 부라타 치즈", "최소 1개월 전 온라인 예약 필수"],
        [2, "로마", "Ma Che Siete Venuti a Fà", "펍", 4.6, 2890, "이탈리아 로컬 크래프트 비어", "트라스테베레 유명 수제맥주 펍"],
        [3, "로마", "Trattoria Da Enzo al 29", "식당", 4.6, 6150, "카초 에 페페, 아티초크 튀김", "오픈런 추천, 웨이팅 긴 편"],
        [4, "소렌토", "Trattoria dei Mori", "식당", 4.8, 1980, "뇨끼 알라 소렌티나, 해산물 파스타", "타소 광장 인근, 가성비·친절도 최상"],
        [5, "소렌토", "The English Inn", "펍", 4.5, 1320, "생맥주, 리몬첼로 스프리츠", "가든 테라스 분위기 좋은 펍"],
        [6, "소렌토", "Ristorante Bagni Delfino", "식당", 4.6, 2410, "봉골레, 그릴 문어", "마리나 그란데 바다 위 테라스 석양 명소"],
        [7, "아말피", "Trattoria da Gemma", "식당", 4.7, 1650, "레몬 리조또, 제노베제 파스타", "아말피 두오모 인근 미슐랭 추천, 테라스석 예약"],
        [8, "아말피", "Pasticceria Andrea Pansa", "카페", 4.7, 3210, "스폴리아텔라, 레몬 딜라이트", "1830년 오픈, 두오모 바로 앞"],
        [9, "아말피", "L'Abside", "식당", 4.6, 1120, "스칼로피네, 아말피 레몬 파스타", "조용한 광장, 점심 식사 추천"],
        [10, "아말피", "Gerry's Pub", "펍", 4.5, 740, "로컬 에일, 아페롤 스프리츠", "아말피 저녁 가볍게 한잔하기 좋은 펍"],
    ]
    return {
        "accommodations": accommodations,
        "accommodation_prices": accommodation_prices,
        "return_flight_logs": return_flight_logs,
        "itinerary": itinerary,
        "dining_spots": dining_spots,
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
                price_krw INTEGER NOT NULL,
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
                note TEXT DEFAULT ''
            );
            """
        )

        count = conn.execute("SELECT COUNT(*) FROM accommodations").fetchone()[0]
        if count == 0:
            sample = _sample_dataset()
            for tbl, rows in sample.items():
                cols = TABLE_COLUMNS[tbl]
                placeholders = ", ".join(["?"] * len(cols))
                conn.executemany(
                    f"INSERT INTO {tbl} ({', '.join(cols)}) VALUES ({placeholders})",
                    rows,
                )


def _init_gsheets() -> None:
    """Ensure all 5 worksheets exist in Google Sheets and seed sample data if empty."""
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
        ws.update(
            f"A{target_row_idx}:U{target_row_idx}",
            [updated_values],
            value_input_option="USER_ENTERED",
        )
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
        rows.sort(key=lambda r: (r["recorded_date"], int(r["id"])))
        return rows

    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM return_flight_logs ORDER BY recorded_date ASC, id ASC"
        ).fetchall()
        return [dict(r) for r in rows]


def add_return_flight_log(
    *,
    recorded_date: str,
    airline: str,
    route: str,
    cabin_class: str,
    price_krw: int,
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
                int(price_krw),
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
                recorded_date, airline, route, cabin_class, price_krw, mileage_required, seat_status, note
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                recorded_date,
                airline.strip(),
                route.strip(),
                cabin_class.strip(),
                int(price_krw),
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
    db_path: Path = DB_PATH,
) -> list[dict[str, Any]]:
    if is_cloud_backend():
        rows = _read_gsheet_table("dining_spots")
        if city and city != "전체":
            rows = [r for r in rows if r["city"] == city]
        if category and category != "전체":
            rows = [r for r in rows if r["category"] == category]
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
    note: str = "",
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
                note.strip(),
            ],
            value_input_option="USER_ENTERED",
        )
        _clear_gsheets_cache()
        return

    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO dining_spots (city, name, category, rating, review_count, signature_menu, note)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                city,
                name.strip(),
                category,
                round(float(rating), 1),
                int(review_count),
                signature_menu.strip(),
                note.strip(),
            ),
        )
