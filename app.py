"""2027 남부 이탈리아(로마·소렌토·아말피) 여행 통합 트래커 대시보드."""

from __future__ import annotations

from datetime import date
import json
import urllib.request

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

import db
import stays_guide

TRIP_START_DATE = date(2027, 9, 22)
TRIP_END_DATE = date(2027, 10, 2)
FALLBACK_EUR_KRW = 1433.0

st.set_page_config(
    page_title="2027 남부 이탈리아 여행 통합 트래커",
    page_icon="🇮🇹",
    layout="wide",
)


def _get_secret_str(key: str) -> str | None:
    try:
        val = st.secrets.get(key)
        return str(val).strip() if val is not None and str(val).strip() else None
    except Exception:
        return None


# Ensure latest db migrations run immediately after deploy (clears stale Streamlit cache once)
SCHEMA_SYNC_VERSION = 3
if st.session_state.get("_schema_sync_version") != SCHEMA_SYNC_VERSION:
    st.cache_data.clear()
    st.session_state["_schema_sync_version"] = SCHEMA_SYNC_VERSION

# Initialize DB before auth check so persisted admin-configured PIN can be verified
db.init_db()


def _verify_access_password(candidate: str, stored_hash: str | None, secret_pin: str | None, admin_pin: str | None) -> bool:
    if not candidate:
        return False
    if admin_pin and db.verify_pin(candidate, admin_pin):
        return True
    if stored_hash:
        return db.verify_pin(candidate, stored_hash)
    if secret_pin:
        return db.verify_pin(candidate, secret_pin)
    return False


_secret_pin = _get_secret_str("APP_PIN")
_admin_pin = _get_secret_str("ADMIN_PIN")
_stored_pin_hash = db.get_setting("access_pin_hash")

if not _stored_pin_hash and not _secret_pin:
    # First-time setup: let the operator set the access password right in the UI
    _, center_col, _ = st.columns([1, 2, 1])
    with center_col:
        st.title("🔐 초기 접속 비밀번호 설정")
        st.info(
            "아직 접속 비밀번호가 설정되지 않았습니다. 운영자께서 사이트 접속용 비밀번호를 설정해 주세요.\n\n"
            "설정된 비밀번호는 암호화(SHA-256)되어 저장되며, 로그인 후 언제든 상단 **🔐 보안 설정**에서 변경할 수 있습니다."
        )
        with st.form("initial_pin_setup_form"):
            new_pin = st.text_input("새 접속 비밀번호 (4자 이상)", type="password")
            confirm_pin = st.text_input("비밀번호 확인", type="password")
            if st.form_submit_button("✅ 비밀번호 설정 및 입장", type="primary", width="stretch"):
                if len(new_pin.strip()) < 4:
                    st.error("비밀번호는 4자 이상으로 입력해 주세요.")
                elif new_pin.strip() != confirm_pin.strip():
                    st.error("비밀번호 확인이 일치하지 않습니다.")
                else:
                    db.set_setting("access_pin_hash", db.hash_pin(new_pin.strip()))
                    st.session_state["authenticated"] = True
                    st.success("접속 비밀번호가 설정되었습니다!")
                    st.rerun()
    st.stop()

if not st.session_state.get("authenticated", False):
    _, center_col, _ = st.columns([1, 2, 1])
    with center_col:
        st.title("🔒 2027 남부 이탈리아 여행 트래커")
        st.caption("개인·동행자 전용 페이지입니다. 운영자가 설정한 접속 비밀번호를 입력해 주세요.")
        fail_count = int(st.session_state.get("auth_fail_count", 0))
        with st.form("pin_login_form"):
            pin_input = st.text_input("접속 비밀번호", type="password", placeholder="비밀번호 입력")
            if st.form_submit_button("🔓 입장하기", type="primary", width="stretch"):
                if _verify_access_password(pin_input.strip(), _stored_pin_hash, _secret_pin, _admin_pin):
                    st.session_state["authenticated"] = True
                    st.session_state["auth_fail_count"] = 0
                    st.rerun()
                else:
                    st.session_state["auth_fail_count"] = fail_count + 1
                    st.error("비밀번호가 올바르지 않습니다.")
        if fail_count >= 5:
            st.warning("비밀번호 입력 오류가 반복되고 있습니다. 운영자에게 비밀번호를 확인해 주세요.")
    st.stop()


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_eur_krw_rate() -> tuple[float, str, bool]:
    """Fetch live EUR -> KRW exchange rate with graceful fallback."""
    endpoints = [
        ("https://api.frankfurter.app/latest?from=EUR&to=KRW", "frankfurter"),
        ("https://open.er-api.com/v6/latest/EUR", "open-er-api"),
    ]
    for url, kind in endpoints:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "italy-trip-tracker/1.0"})
            with urllib.request.urlopen(req, timeout=4) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            rates = data.get("rates", {})
            krw = rates.get("KRW")
            if krw and float(krw) > 500:
                as_of = str(data.get("date") or data.get("time_last_update_utc") or date.today().isoformat())[:16]
                return round(float(krw), 2), as_of, True
        except Exception:
            continue
    return FALLBACK_EUR_KRW, "오프라인 기본값", False


eur_krw_rate, rate_as_of, rate_is_live = fetch_eur_krw_rate()

# Subtle styling for alert banners & cards
st.markdown(
    """
    <style>
    .alert-banner {
        background: linear-gradient(90deg, #fff1f2 0%, #ffe4e6 100%);
        border-left: 6px solid #e11d48;
        padding: 14px 18px;
        border-radius: 8px;
        margin-bottom: 14px;
        color: #881337;
    }
    .alert-banner strong {
        color: #9f1239;
    }
    .confirmed-flight-card {
        background: linear-gradient(90deg, #ecfdf5 0%, #d1fae5 100%);
        border-left: 6px solid #059669;
        padding: 16px 20px;
        border-radius: 8px;
        margin-bottom: 16px;
        color: #064e3b;
    }
    .policy-badge {
        display: inline-block;
        background-color: #f1f5f9;
        color: #334155;
        padding: 4px 10px;
        border-radius: 999px;
        font-size: 0.85rem;
        margin-bottom: 10px;
        border: 1px solid #cbd5e1;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


def fmt_krw(amount: int | float) -> str:
    return f"₩{int(round(amount)):,}"


def krw_to_eur(amount_krw: int | float) -> float:
    return float(amount_krw) / eur_krw_rate if eur_krw_rate else 0.0


def fmt_eur(amount_krw: int | float) -> str:
    return f"€{krw_to_eur(amount_krw):,.0f}"


def fmt_dual(amount_krw: int | float) -> str:
    return f"{fmt_krw(amount_krw)} ({fmt_eur(amount_krw)})"


# ---------------------------------------------------------------------------
# Load Data for KPIs & Alerts
# ---------------------------------------------------------------------------
accommodations = db.fetch_accommodations_with_latest_price()

# Route to dedicated Confirmed Stays & Transit Guide page when requested via URL or button
if st.query_params.get("page") == "stays_guide":
    st.session_state["active_page"] = "stays_guide"
if st.session_state.get("active_page") == "stays_guide":
    stays_guide.render_stays_guide_page(
        accommodations=accommodations,
        eur_krw_rate=eur_krw_rate,
        rate_as_of=rate_as_of,
        rate_is_live=rate_is_live,
    )
    st.stop()

itinerary_rows = db.fetch_itinerary()
budget_items = db.fetch_budget_items()

today = date.today()
dday_delta = (TRIP_START_DATE - today).days
dday_text = f"D-{dday_delta}" if dday_delta > 0 else ("D-Day!" if dday_delta == 0 else f"D+{abs(dday_delta)}")

confirmed_acc = [a for a in accommodations if a["status"] == "예약 확정"]
confirmed_booking_count = 1 + len(confirmed_acc)  # 출국 항공권 1건 + 확정 숙소

drop_alerts_all = [a for a in accommodations if a["is_drop_alert"]]
amalfi_confirmed_alerts = [a for a in accommodations if a["is_amalfi_confirmed_alert"]]

total_budget_krw = sum(int(b["estimated_krw"]) for b in budget_items)
confirmed_budget_krw = sum(int(b["estimated_krw"]) for b in budget_items if b["status"] == "확정")
total_mileage = sum(int(b["mileage"]) for b in budget_items)

# ---------------------------------------------------------------------------
# Header & Top KPI Cards
# ---------------------------------------------------------------------------
h_col1, h_col2, h_col3 = st.columns([4.4, 1.1, 1.0])
with h_col1:
    st.title("🇮🇹 2027 남부 이탈리아 여행 통합 트래커")
    rate_label = "실시간 환율" if rate_is_live else "기준 환율"
    st.caption(
        f"일정: {TRIP_START_DATE.strftime('%Y.%m.%d')} ~ {TRIP_END_DATE.strftime('%Y.%m.%d')} "
        f"(로마 → 소렌토 → 아말피 → 로마 귀국) | 저장소: {db.get_backend_name()} | "
        f"💶 {rate_label}: €1 = ₩{eur_krw_rate:,.1f} ({rate_as_of})"
    )
with h_col2:
    st.write("")
    if st.button("🔄 시트·환율 새로고침", width="stretch"):
        st.cache_data.clear()
        st.rerun()
with h_col3:
    st.write("")
    with st.popover("🔐 보안 설정", use_container_width=True):
        st.markdown("**운영자 접속 비밀번호 변경**")
        with st.form("change_pin_form"):
            cur_pin = st.text_input("현재 비밀번호", type="password")
            nxt_pin = st.text_input("새 비밀번호 (4자 이상)", type="password")
            nxt_pin_confirm = st.text_input("새 비밀번호 확인", type="password")
            if st.form_submit_button("💾 비밀번호 변경", type="primary", width="stretch"):
                if not _verify_access_password(cur_pin.strip(), _stored_pin_hash, _secret_pin, _admin_pin):
                    st.error("현재 비밀번호가 일치하지 않습니다.")
                elif len(nxt_pin.strip()) < 4:
                    st.error("새 비밀번호는 4자 이상이어야 합니다.")
                elif nxt_pin.strip() != nxt_pin_confirm.strip():
                    st.error("새 비밀번호 확인이 일치하지 않습니다.")
                else:
                    db.set_setting("access_pin_hash", db.hash_pin(nxt_pin.strip()))
                    st.success("비밀번호가 안전하게 변경되었습니다.")
                    st.rerun()
        st.divider()
        diag = db.get_cloud_status_diagnostics()
        st.markdown("**☁️ 클라우드 저장소 연동 상태**")
        st.caption(
            f"• 시트 ID (`GSHEETS_SPREADSHEET_ID`): {'✅ 설정됨' if diag['has_sheet_id'] else '❌ 미설정'}\n"
            f"• 서비스 계정 (`[gcp_service_account]`): {'✅ 설정됨' if diag['has_sa'] else '❌ 미설정'}\n"
            f"• 현재 모드: **{db.get_backend_name()}**"
        )
        if not diag["connected"]:
            st.caption("우측 하단 `Manage app → Settings → Secrets`에 위 두 항목을 입력하면 즉시 클라우드(Google Sheets)로 전환됩니다.")
        st.divider()
        if st.button("🚪 로그아웃 (화면 잠금)", width="stretch"):
            st.session_state["authenticated"] = False
            st.rerun()
        st.caption("💡 비상 시 Streamlit Cloud Secrets의 `ADMIN_PIN`으로도 접속할 수 있습니다.")

kpi1, kpi2, kpi3, kpi4 = st.columns(4)
with kpi1:
    st.metric(
        label="📅 여행 D-Day (출국 9/22)",
        value=dday_text,
        delta=f"출발일 {TRIP_START_DATE.isoformat()}",
        delta_color="off",
    )
with kpi2:
    st.metric(
        label="✅ 확정 예약 수",
        value=f"{confirmed_booking_count}건",
        delta=f"출국 항공권 1건 + 확정 숙소 {len(confirmed_acc)}건",
        delta_color="off",
    )
with kpi3:
    st.metric(
        label="🔔 5% 이상 가격 하락 알림",
        value=f"{len(drop_alerts_all)}건",
        delta=f"아말피 확정 숙소 알림 {len(amalfi_confirmed_alerts)}건"
        if amalfi_confirmed_alerts
        else "아말피 확정 숙소 특이 변동 없음",
        delta_color="inverse" if amalfi_confirmed_alerts else "off",
    )
with kpi4:
    st.metric(
        label="💰 전체 예상 현금 견적",
        value=fmt_krw(total_budget_krw),
        delta=f"약 {fmt_eur(total_budget_krw)} · 마일리지 {total_mileage:,}M",
        delta_color="off",
    )

# Prominent highlight alert for confirmed Amalfi accommodation(s) dropping >= 5%
if amalfi_confirmed_alerts:
    for item in amalfi_confirmed_alerts:
        saved = item["baseline_price_krw"] - item["latest_price_krw"]
        st.markdown(
            f"""
            <div class="alert-banner">
                🚨 <strong>[아말피 확정 숙소 5% 이상 가격 하락 알림]</strong>
                &nbsp;<strong>{item['name']}</strong> ({item['platform']})<br/>
                기존 확정가 <strong>{fmt_dual(item['baseline_price_krw'])}</strong> →
                최근 가격 <strong>{fmt_dual(item['latest_price_krw'])}</strong>
                (<strong>-{item['drop_pct']:.1f}%</strong>, 약 <strong>{fmt_dual(saved)} 절감</strong> 가능)
                · 무료취소 마감: {item['free_cancel_deadline'] or '확인 필요'}
            </div>
            """,
            unsafe_allow_html=True,
        )

nav_banner_l, nav_banner_r = st.columns([4, 2])
with nav_banner_l:
    st.info("🗺️ **동행자 공유용 별도 페이지**: 도시별 확정 숙소 위치 지도 · 평점/후기 · 기차역/항구 동선을 한눈에 확인하세요.")
with nav_banner_r:
    st.write("")
    if st.button("🏠 도시별 확정 숙소 · 지도·동선 가이드 열기", type="primary", width="stretch"):
        st.session_state["active_page"] = "stays_guide"
        try:
            st.query_params["page"] = "stays_guide"
        except Exception:
            pass
        st.rerun()

st.divider()

# ---------------------------------------------------------------------------
# Main Tabs
# ---------------------------------------------------------------------------
tab2, tab1, tab3 = st.tabs(
    ["✈️ 항공권 · 전체 견적 & 일정", "🏨 숙소 모니터링", "✅ 준비 체크리스트 & 필수 가이드"]
)

# ===========================================================================
# TAB 1: 숙소 모니터링
# ===========================================================================
with tab1:
    st.markdown(
        '<span class="policy-badge">🚫 아고다(Agoda) 제외 정책 적용 중 · 허용 채널: 호텔스닷컴, 부킹닷컴, 익스피디아, 에어비앤비, 공식 홈페이지</span>',
        unsafe_allow_html=True,
    )

    # --- Filter Panel ---
    with st.container(border=True):
        st.subheader("🔍 숙소 조건 필터")
        f_col1, f_col2 = st.columns([1, 2])
        with f_col1:
            selected_city = st.radio(
                "도시 선택",
                options=["전체", *db.ALLOWED_CITIES],
                horizontal=True,
            )
        with f_col2:
            st.markdown("**기본 숙소 조건**")
            c1, c2, c3, c4 = st.columns(4)
            f_free_cancel = c1.checkbox("무료 취소", value=False)
            f_breakfast = c2.checkbox("조식 포함", value=False)
            f_non_smoking = c3.checkbox("금연", value=False)
            f_no_pets = c4.checkbox("반려동물 불가", value=False)

        st.markdown("**에어비앤비 후보 평가 기준 필터**")
        a1, a2, a3, a4, a5 = st.columns(5)
        f_only_airbnb = a1.checkbox("에어비앤비만 보기", value=False)
        f_abnb_entire = a2.checkbox("단독 공간·욕실 단독", value=False)
        f_abnb_cancel = a3.checkbox("무료 취소(에어비앤비)", value=False)
        f_abnb_fav = a4.checkbox("게스트 선호", value=False)
        f_abnb_hub = a5.checkbox("교통 허브/관광지 인접", value=False)

    # Apply filters
    filtered_acc = []
    for a in accommodations:
        if selected_city != "전체" and a["city"] != selected_city:
            continue
        if f_free_cancel and not a["free_cancellation"]:
            continue
        if f_breakfast and not a["breakfast_included"]:
            continue
        if f_non_smoking and not a["non_smoking"]:
            continue
        if f_no_pets and not a["no_pets"]:
            continue
        if f_only_airbnb and not a["is_airbnb"]:
            continue
        if f_abnb_entire and not a["abnb_entire_private_bath"]:
            continue
        if f_abnb_cancel and not a["abnb_free_cancel"]:
            continue
        if f_abnb_fav and not a["abnb_guest_favorite"]:
            continue
        if f_abnb_hub and not a["abnb_near_hub"]:
            continue
        filtered_acc.append(a)

    # --- Price Trend Line Chart (Plotly) ---
    st.subheader("📈 도시별 숙소 가격 변동 추이")
    chart_city = st.segmented_control(
        "차트 도시 보기",
        options=["전체", *db.ALLOWED_CITIES],
        default=selected_city,
        key="chart_city_selector",
    )
    chart_city = chart_city or "전체"

    history_rows = db.fetch_price_history(city=chart_city)
    filtered_ids = {a["id"] for a in filtered_acc}
    any_condition_filter = any(
        [
            f_free_cancel,
            f_breakfast,
            f_non_smoking,
            f_no_pets,
            f_only_airbnb,
            f_abnb_entire,
            f_abnb_cancel,
            f_abnb_fav,
            f_abnb_hub,
        ]
    )
    if any_condition_filter:
        history_rows = [r for r in history_rows if r["accommodation_id"] in filtered_ids]

    if history_rows:
        df_hist = pd.DataFrame(history_rows)
        df_hist["label"] = df_hist["city"] + " | " + df_hist["name"] + " (" + df_hist["status"] + ")"
        df_hist["price_eur"] = df_hist["price_krw"].apply(lambda v: round(krw_to_eur(v), 1))
        fig = px.line(
            df_hist,
            x="recorded_date",
            y="price_krw",
            color="label",
            markers=True,
            hover_data={
                "platform": True,
                "baseline_price_krw": ":,.0f",
                "price_krw": ":,.0f",
                "price_eur": ":,.0f",
                "note": True,
                "label": False,
            },
            labels={
                "recorded_date": "기록일",
                "price_krw": "가격 (KRW)",
                "price_eur": "유로 환산 (€)",
                "label": "숙소",
                "platform": "플랫폼",
                "baseline_price_krw": "기준/예약가 (KRW)",
                "note": "메모",
            },
        )
        for a in accommodations:
            if a["city"] == "아말피" and a["status"] == "예약 확정":
                if chart_city in ("전체", "아말피") and (
                    not any_condition_filter or a["id"] in filtered_ids
                ):
                    target_5pct = int(a["baseline_price_krw"] * 0.95)
                    fig.add_hline(
                        y=target_5pct,
                        line_dash="dot",
                        line_color="#e11d48",
                        annotation_text=f"{a['name']} 5%↓ 기준 ({fmt_dual(target_5pct)})",
                        annotation_position="bottom right",
                        annotation_font_color="#be123c",
                    )

        fig.update_layout(
            height=410,
            yaxis_tickformat=",",
            legend_title_text="숙소 목록",
            hovermode="x unified",
            margin=dict(l=20, r=20, t=30, b=20),
        )
        st.plotly_chart(fig, width="stretch")
    else:
        st.info("선택한 필터 조건에 해당하는 가격 추이 데이터가 없습니다.")

    # --- Accommodations Table ---
    st.subheader(f"📋 모니터링 숙소 목록 ({len(filtered_acc)}건)")
    if filtered_acc:
        table_rows = []
        for a in filtered_acc:
            conds = []
            if a["free_cancellation"]:
                conds.append("무료취소")
            if a["breakfast_included"]:
                conds.append("조식")
            if a["non_smoking"]:
                conds.append("금연")
            if a["no_pets"]:
                conds.append("반려동물X")

            if a["is_airbnb"]:
                abnb_score = (
                    a["abnb_entire_private_bath"]
                    + a["abnb_free_cancel"]
                    + a["abnb_guest_favorite"]
                    + a["abnb_near_hub"]
                )
                abnb_text = f"{abnb_score}/4 충족"
            else:
                abnb_text = "-"

            if a["is_amalfi_confirmed_alert"]:
                alert_badge = "🚨 아말피 5%↓"
            elif a["is_drop_alert"]:
                alert_badge = "🔔 5%↓ 하락"
            else:
                alert_badge = "-"

            table_rows.append(
                {
                    "도시": a["city"],
                    "상태": f"✅ {a['status']}" if a["status"] == "예약 확정" else a["status"],
                    "숙소명": a["name"],
                    "플랫폼": a["platform"],
                    "일정": f"{a['checkin_date'][5:]}~{a['checkout_date'][5:]} ({a['nights']}박)",
                    "기준/예약가 (원화·유로)": fmt_dual(a["baseline_price_krw"]),
                    "최근 가격 (원화·유로)": fmt_dual(a["latest_price_krw"]),
                    "변동률": f"{-a['drop_pct']:+.1f}%",
                    "알림": alert_badge,
                    "조건": " · ".join(conds),
                    "에어비앤비 평가": abnb_text,
                    "무료취소 마감": a["free_cancel_deadline"] or "-",
                }
            )
        st.dataframe(pd.DataFrame(table_rows), width="stretch", hide_index=True)
    else:
        st.warning("현재 필터 조건을 만족하는 숙소가 없습니다. 필터를 완화해 보세요.")

    # --- Price Input / Edit & New Accommodation Forms ---
    st.subheader("✏️ 가격 입력 · 숙소 조건 수정 및 신규 등록")
    form_tab1, form_tab2 = st.tabs(["가격 기록 추가 / 조건 수정", "신규 숙소 등록"])

    with form_tab1:
        if accommodations:
            acc_map = {f"[{a['city']}] {a['name']} ({a['platform']})": a for a in accommodations}
            selected_label = st.selectbox("대상 숙소 선택", list(acc_map.keys()))
            target = acc_map[selected_label]

            col_left, col_right = st.columns(2)

            with col_left:
                price_currency = st.radio(
                    "입력 통화 선택",
                    options=["EUR (€)", "KRW (₩)"],
                    horizontal=True,
                    key="price_log_currency",
                )
                with st.form("add_price_form"):
                    st.markdown("**1) 새 관측 가격 기록 추가**")
                    rec_date = st.date_input("기록일", value=today)
                    if price_currency == "EUR (€)":
                        default_eur = round(krw_to_eur(target["latest_price_krw"]), 2)
                        entered_eur = st.number_input(
                            f"관측 가격 (EUR € · 실시간 환율 ₩{eur_krw_rate:,.1f} 자동 환산)",
                            min_value=10.0,
                            max_value=20000.0,
                            value=max(10.0, float(default_eur)),
                            step=10.0,
                        )
                        new_price_krw = int(round(entered_eur * eur_krw_rate))
                        st.caption(f"→ 원화 환산 저장액: **{fmt_krw(new_price_krw)}**")
                    else:
                        new_price_krw = int(
                            st.number_input(
                                "관측 가격 (KRW ₩)",
                                min_value=10000,
                                max_value=20000000,
                                value=int(target["latest_price_krw"]),
                                step=5000,
                            )
                        )
                        st.caption(f"→ 유로 환산: **{fmt_eur(new_price_krw)}**")

                    price_note = st.text_input("메모", placeholder="예: 회원가 특가 / 환율 반영")
                    submitted_price = st.form_submit_button("💾 가격 기록 저장", width="stretch")
                    if submitted_price:
                        note_text = price_note.strip()
                        if price_currency == "EUR (€)" and f"€{entered_eur:g}" not in note_text:
                            note_text = f"€{entered_eur:,.0f} (환율 {eur_krw_rate:,.1f}) {note_text}".strip()
                        db.add_price_record(
                            target["id"],
                            rec_date.isoformat(),
                            int(new_price_krw),
                            note_text,
                        )
                        st.success("새 가격 기록이 저장되었습니다.")
                        st.rerun()

            with col_right:
                with st.form("edit_acc_form"):
                    st.markdown("**2) 예약 상태 · 조건 · 에어비앤비 평가 수정**")
                    e_status = st.selectbox(
                        "예약 상태",
                        options=["예약 확정", "모니터링"],
                        index=0 if target["status"] == "예약 확정" else 1,
                    )
                    e_baseline = st.number_input(
                        f"기준/예약 확정가 (KRW · 현재 약 {fmt_eur(target['baseline_price_krw'])})",
                        min_value=10000,
                        max_value=20000000,
                        value=int(target["baseline_price_krw"]),
                        step=5000,
                    )
                    ec1, ec2 = st.columns(2)
                    e_free_cancel = ec1.checkbox("무료 취소", value=bool(target["free_cancellation"]))
                    e_breakfast = ec2.checkbox("조식 포함", value=bool(target["breakfast_included"]))
                    e_non_smoking = ec1.checkbox("금연", value=bool(target["non_smoking"]))
                    e_no_pets = ec2.checkbox("반려동물 불가", value=bool(target["no_pets"]))

                    st.caption("에어비앤비 후보 평가 기준 (에어비앤비 숙소용)")
                    ea1, ea2 = st.columns(2)
                    e_abnb_entire = ea1.checkbox(
                        "단독 공간·욕실 단독", value=bool(target["abnb_entire_private_bath"])
                    )
                    e_abnb_cancel = ea2.checkbox(
                        "무료 취소(에어비앤비)", value=bool(target["abnb_free_cancel"])
                    )
                    e_abnb_fav = ea1.checkbox(
                        "게스트 선호", value=bool(target["abnb_guest_favorite"])
                    )
                    e_abnb_hub = ea2.checkbox(
                        "교통 허브/관광지 인접", value=bool(target["abnb_near_hub"])
                    )

                    e_ref = st.text_input("예약 번호", value=target["booking_ref"] or "")
                    e_deadline = st.text_input(
                        "무료 취소 마감일", value=target["free_cancel_deadline"] or ""
                    )
                    e_notes = st.text_area("비고", value=target["notes"] or "", height=70)

                    submitted_edit = st.form_submit_button("✅ 숙소 정보 업데이트", width="stretch")
                    if submitted_edit:
                        db.update_accommodation(
                            target["id"],
                            status=e_status,
                            baseline_price_krw=int(e_baseline),
                            free_cancellation=e_free_cancel,
                            breakfast_included=e_breakfast,
                            non_smoking=e_non_smoking,
                            no_pets=e_no_pets,
                            abnb_entire_private_bath=e_abnb_entire,
                            abnb_free_cancel=e_abnb_cancel,
                            abnb_guest_favorite=e_abnb_fav,
                            abnb_near_hub=e_abnb_hub,
                            booking_ref=e_ref,
                            free_cancel_deadline=e_deadline,
                            notes=e_notes,
                        )
                        st.success("숙소 정보가 업데이트되었습니다.")
                        st.rerun()

    with form_tab2:
        new_acc_currency = st.radio(
            "신규 숙소 기준가 통화",
            options=["EUR (€)", "KRW (₩)"],
            horizontal=True,
            key="new_acc_currency",
        )
        with st.form("new_acc_form"):
            st.markdown("**신규 모니터링 숙소 등록 (아고다 제외)**")
            n1, n2, n3 = st.columns(3)
            n_city = n1.selectbox("도시", options=list(db.ALLOWED_CITIES))
            n_platform = n2.selectbox("플랫폼 (아고다 제외)", options=list(db.ALLOWED_PLATFORMS))
            n_status = n3.selectbox("상태", options=["모니터링", "예약 확정"])

            n_name = st.text_input("숙소명", placeholder="예: Grand Hotel Excelsior Vittoria")
            d1, d2, d3 = st.columns(3)
            n_checkin = d1.date_input("체크인", value=date(2027, 9, 29))
            n_checkout = d2.date_input("체크아웃", value=date(2027, 10, 2))
            if new_acc_currency == "EUR (€)":
                n_eur = d3.number_input("초기 기준가 (EUR €)", min_value=10.0, max_value=20000.0, value=600.0, step=10.0)
                n_price_krw = int(round(n_eur * eur_krw_rate))
                st.caption(f"→ 실시간 환율 환산액: **{fmt_krw(n_price_krw)}**")
            else:
                n_price_krw = int(
                    d3.number_input("초기 기준가 (KRW ₩)", min_value=10000, max_value=20000000, value=850000, step=10000)
                )

            st.markdown("**기본 조건**")
            nc1, nc2, nc3, nc4 = st.columns(4)
            n_free_cancel = nc1.checkbox("무료 취소", value=True)
            n_breakfast = nc2.checkbox("조식 포함", value=True)
            n_non_smoking = nc3.checkbox("금연", value=True)
            n_no_pets = nc4.checkbox("반려동물 불가", value=True)

            st.markdown("**에어비앤비 후보 평가 기준 (플랫폼이 에어비앤비일 때 적용)**")
            na1, na2, na3, na4 = st.columns(4)
            n_abnb_entire = na1.checkbox("단독 공간·욕실 단독", value=True)
            n_abnb_cancel = na2.checkbox("무료 취소(에어비앤비)", value=True)
            n_abnb_fav = na3.checkbox("게스트 선호", value=True)
            n_abnb_hub = na4.checkbox("교통 허브/관광지 인접", value=True)

            m1, m2 = st.columns(2)
            n_ref = m1.text_input("예약 번호 (선택)")
            n_deadline = m2.text_input("무료 취소 마감일 (선택)", placeholder="예: 2027-09-24 15:00")
            n_notes = st.text_input("메모 (선택)")

            submitted_new = st.form_submit_button("➕ 숙소 등록", width="stretch")
            if submitted_new:
                if not n_name.strip():
                    st.error("숙소명을 입력해 주세요.")
                elif n_checkout <= n_checkin:
                    st.error("체크아웃 날짜는 체크인 날짜보다 이후여야 합니다.")
                else:
                    try:
                        db.add_accommodation(
                            city=n_city,
                            name=n_name,
                            platform=n_platform,
                            status=n_status,
                            checkin_date=n_checkin.isoformat(),
                            checkout_date=n_checkout.isoformat(),
                            nights=(n_checkout - n_checkin).days,
                            baseline_price_krw=int(n_price_krw),
                            recorded_date=today.isoformat(),
                            free_cancellation=n_free_cancel,
                            breakfast_included=n_breakfast,
                            non_smoking=n_non_smoking,
                            no_pets=n_no_pets,
                            abnb_entire_private_bath=n_abnb_entire,
                            abnb_free_cancel=n_abnb_cancel,
                            abnb_guest_favorite=n_abnb_fav,
                            abnb_near_hub=n_abnb_hub,
                            booking_ref=n_ref,
                            free_cancel_deadline=n_deadline,
                            notes=n_notes,
                        )
                        st.success(f"'{n_name}' 숙소가 등록되었습니다.")
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))

# ===========================================================================
# TAB 2: 항공권 · 전체 견적 & 일정
# ===========================================================================
with tab2:
    # --- Full Trip Budget Estimator & Management ---
    st.subheader("💰 전체 여행 예상 견적 요약 및 관리")
    b1, b2, b3, b4 = st.columns(4)
    b1.metric("총 예상 현금 지출", fmt_krw(total_budget_krw), delta=f"약 {fmt_eur(total_budget_krw)}", delta_color="off")
    b2.metric("확정 지출", fmt_krw(confirmed_budget_krw), delta=f"약 {fmt_eur(confirmed_budget_krw)}", delta_color="off")
    rem_krw = total_budget_krw - confirmed_budget_krw
    b3.metric("미확정 예상 지출", fmt_krw(rem_krw), delta=f"약 {fmt_eur(rem_krw)}", delta_color="off")
    b4.metric("총 소요 마일리지", f"{total_mileage:,} 마일")

    if budget_items:
        df_budget = pd.DataFrame(budget_items)
        b_col1, b_col2 = st.columns([2, 3])
        with b_col1:
            chart_mode = st.radio(
                "차트 보기",
                ["카테고리별", "숙소·항목별 상세"],
                horizontal=True,
                key="budget_chart_mode",
            )
            if chart_mode == "카테고리별":
                cat_sum = df_budget.groupby("category", as_index=False)["estimated_krw"].sum()
                fig_budget = px.pie(
                    cat_sum,
                    names="category",
                    values="estimated_krw",
                    hole=0.45,
                    title="카테고리별 예상 현금 비중",
                )
            else:
                fig_budget = px.pie(
                    df_budget,
                    names="item_name",
                    values="estimated_krw",
                    hole=0.45,
                    title="항목별 예상 현금 비중 (로마 입국·복귀 분리)",
                )
            fig_budget.update_traces(textposition="inside", textinfo="percent+label")
            fig_budget.update_layout(height=360, showlegend=False, margin=dict(l=10, r=10, t=40, b=10))
            st.plotly_chart(fig_budget, width="stretch")

        with b_col2:
            df_b_display = df_budget[
                ["category", "item_name", "estimated_krw", "mileage", "status", "note"]
            ].copy()
            df_b_display["eur_display"] = df_b_display["estimated_krw"].apply(fmt_eur)
            df_b_display["estimated_krw"] = df_b_display["estimated_krw"].apply(fmt_krw)
            df_b_display["mileage"] = df_b_display["mileage"].apply(
                lambda m: f"{int(m):,} M" if int(m) > 0 else "-"
            )
            df_b_display["status"] = df_b_display["status"].apply(
                lambda s: f"✅ {s}" if s == "확정" else f"📝 {s}"
            )
            df_b_display = df_b_display[
                ["category", "item_name", "estimated_krw", "eur_display", "mileage", "status", "note"]
            ]
            df_b_display.columns = ["카테고리", "항목", "원화 (KRW)", "유로 환산 (€)", "마일리지", "상태", "메모"]
            st.dataframe(df_b_display, width="stretch", hide_index=True)

    b_form1, b_form2 = st.columns(2)
    with b_form1:
        with st.expander("✏️ 기존 견적 항목 수정"):
            if budget_items:
                b_map = {f"[{b['category']}] {b['item_name']}": b for b in budget_items}
                sel_b_label = st.selectbox("수정할 견적 항목", list(b_map.keys()))
                sel_b = b_map[sel_b_label]
                eb_curr = st.radio(
                    "수정 통화", ["KRW (₩)", "EUR (€)"], horizontal=True, key="edit_budget_curr"
                )
                with st.form("edit_budget_form"):
                    eb1, eb2 = st.columns(2)
                    if eb_curr == "EUR (€)":
                        eb_eur = eb1.number_input(
                            "금액 (EUR €)", min_value=0.0, max_value=50000.0,
                            value=round(krw_to_eur(sel_b["estimated_krw"]), 1), step=10.0
                        )
                        eb_krw = int(round(eb_eur * eur_krw_rate))
                        st.caption(f"→ 원화 환산: **{fmt_krw(eb_krw)}**")
                    else:
                        eb_krw = int(
                            eb1.number_input(
                                "금액 (KRW ₩)", min_value=0, max_value=50000000,
                                value=int(sel_b["estimated_krw"]), step=10000
                            )
                        )
                    eb_mile = eb2.number_input(
                        "마일리지", min_value=0, max_value=1000000,
                        value=int(sel_b["mileage"]), step=1000
                    )
                    eb_status = st.selectbox(
                        "상태", ["예상", "확정"],
                        index=1 if sel_b["status"] == "확정" else 0
                    )
                    eb_note = st.text_input("메모", value=sel_b["note"] or "")
                    if st.form_submit_button("💾 견적 수정 저장", width="stretch"):
                        db.update_budget_item(
                            sel_b["id"],
                            estimated_krw=int(eb_krw),
                            mileage=int(eb_mile),
                            status=eb_status,
                            note=eb_note,
                        )
                        st.success("견적 항목이 업데이트되었습니다.")
                        st.rerun()

    with b_form2:
        with st.expander("➕ 새 견적 항목 추가"):
            nb_curr = st.radio(
                "입력 통화", ["EUR (€)", "KRW (₩)"], horizontal=True, key="new_budget_curr"
            )
            with st.form("add_budget_form"):
                nb1, nb2 = st.columns(2)
                nb_cat = nb1.selectbox("카테고리", list(db.BUDGET_CATEGORIES))
                nb_status = nb2.selectbox("상태", ["예상", "확정"], key="new_budget_status")
                nb_name = st.text_input("항목명", placeholder="예: 나폴리↔소렌토 전용 차량 픽업")
                nb3, nb4 = st.columns(2)
                if nb_curr == "EUR (€)":
                    nb_eur = nb3.number_input("금액 (EUR €)", min_value=0.0, max_value=50000.0, value=150.0, step=10.0)
                    nb_krw = int(round(nb_eur * eur_krw_rate))
                    st.caption(f"→ 원화 환산: **{fmt_krw(nb_krw)}**")
                else:
                    nb_krw = int(
                        nb3.number_input("금액 (KRW ₩)", min_value=0, max_value=50000000, value=200000, step=10000)
                    )
                nb_mile = nb4.number_input("마일리지", min_value=0, max_value=1000000, value=0, step=1000)
                nb_note = st.text_input("메모 (선택)", key="new_budget_note")
                if st.form_submit_button("💾 견적 항목 추가", width="stretch"):
                    if not nb_name.strip():
                        st.error("항목명을 입력해 주세요.")
                    else:
                        db.add_budget_item(
                            category=nb_cat,
                            item_name=nb_name,
                            estimated_krw=int(nb_krw),
                            mileage=int(nb_mile),
                            status=nb_status,
                            note=nb_note,
                        )
                        st.success("새 견적 항목이 추가되었습니다.")
                        st.rerun()

    st.divider()

    # --- Outbound & Return Confirmed Flight Cards ---
    st.subheader("✈️ 출국·귀국 항공편 (왕복 2인 마일리지 발권 확정)")
    st.markdown(
        """
        <div class="confirmed-flight-card">
            ✅ <strong>[출국 확정] 인천(ICN T2) → 로마(FCO T3) · 대한항공 KE 931 (Airbus A350-900)</strong><br/>
            • 운항 시각: <strong>2027-09-22 (수) 13:20 ICN T2 출발 → 19:30 FCO T3 도착</strong> (13시간 10분 · 평수기 직항)<br/>
            • 발권 내역: <strong>2인 일반석(X) 별도 발권 확정</strong> · 1인 35,000마일 + ₩256,900 (유류 ₩232,900 + 세금 ₩24,000) → <strong>2인 70,000마일 + ₩513,800</strong> · 무료수하물 1PC · 무료환불 ~2027-06-23
        </div>
        <div class="confirmed-flight-card" style="margin-top: 8px;">
            ✅ <strong>[귀국 확정] 로마(FCO T3) → 인천(ICN T2) · 대한항공 KE 932 (Airbus A350-900)</strong><br/>
            • 운항 시각: <strong>2027-10-02 (토) 21:25 FCO T3 출발 → 10/3 (일) 15:55 ICN T2 도착</strong> (11시간 30분 · 성수기 직항)<br/>
            • 발권 내역: <strong>2인 일반석(X) 별도 발권 확정</strong> · 1인 52,500마일 + ₩343,700 (항공사부과금 ₩284,700 + 공항세 ₩59,000) → <strong>2인 105,000마일 + ₩687,400</strong> · 무료수하물 1PC · 무료환불 ~2027-07-03<br/>
            • 왕복 2인 총계: <strong>175,000마일 + ₩1,201,200</strong> (※ 별도 예약번호 2인 나란히 사전 좌석 배정 및 동승자 예약 연결(TCP) 권장)
        </div>
        """,
        unsafe_allow_html=True,
    )

    # --- Return Flight Historical Fuel Surcharge Log ---
    st.subheader("🛬 귀국편 유류할증료·세금 기록 (로마 FCO → 인천 ICN · KE 932)")
    st.caption(
        "• 귀국 확정편: **대한항공 KE 932 (2027-10-02 토 · FCO T3 21:25 출발 → ICN T2 익일 15:55 도착)**\n"
        "• 유류할증료(YR)는 매월 1일 발권일 기준 고시되며, 실발권(2026-12-31, ₩343,700/인) 및 월별 공시 추이를 함께 보관합니다."
    )
    flight_logs = db.fetch_return_flight_logs()

    if flight_logs:
        df_flights = pd.DataFrame(flight_logs)
        if "tax_surcharge_krw" not in df_flights.columns:
            df_flights["tax_surcharge_krw"] = df_flights.get("price_krw", 0)
        df_flights["tax_surcharge_krw"] = pd.to_numeric(
            df_flights["tax_surcharge_krw"], errors="coerce"
        ).fillna(0).astype(int)
        df_flights["mileage_required"] = pd.to_numeric(
            df_flights.get("mileage_required", 0), errors="coerce"
        ).fillna(0).astype(int)
        df_flights["series"] = (
            df_flights["airline"].astype(str) + " | " + df_flights["route"].astype(str)
        )

        f_chart = go.Figure()
        for series_name, grp in df_flights.groupby("series"):
            hover_texts = [
                (
                    f"<b>{series_name}</b><br>"
                    f"기록일: {row['recorded_date']}<br>"
                    f"유류할증료·세금(1인): {fmt_dual(row['tax_surcharge_krw'])}<br>"
                    f"필요 마일리지(1인): {int(row['mileage_required']):,}마일<br>"
                    f"좌석 현황: {row['seat_status']}"
                )
                for _, row in grp.iterrows()
            ]
            f_chart.add_trace(
                go.Scatter(
                    x=grp["recorded_date"].astype(str).tolist(),
                    y=grp["tax_surcharge_krw"].tolist(),
                    mode="lines+markers",
                    name=f"{series_name} (유류·세금)",
                    text=hover_texts,
                    hovertemplate="%{text}<extra></extra>",
                )
            )
        f_chart.update_layout(
            height=320,
            xaxis_title="기록일",
            yaxis_title="유류할증료·공항세 (KRW, 1인)",
            yaxis_tickformat=",",
            hovermode="x unified",
            margin=dict(l=20, r=20, t=20, b=20),
        )
        st.plotly_chart(f_chart, width="stretch")

        df_f_display = df_flights[
            [
                "recorded_date",
                "airline",
                "route",
                "cabin_class",
                "tax_surcharge_krw",
                "mileage_required",
                "seat_status",
                "note",
            ]
        ].copy()
        df_f_display["tax_surcharge_krw"] = df_f_display["tax_surcharge_krw"].apply(fmt_dual)
        df_f_display["mileage_required"] = df_f_display["mileage_required"].apply(
            lambda m: f"{int(m):,} 마일" if int(m) > 0 else "-"
        )
        df_f_display.columns = [
            "기록일",
            "항공사",
            "노선",
            "좌석/유형",
            "유류할증료·세금 (1인)",
            "필요 마일리지 (1인)",
            "좌석 현황",
            "메모",
        ]
        st.dataframe(df_f_display.iloc[::-1], width="stretch", hide_index=True)

    with st.expander("➕ 귀국편 유류할증료·마일리지 기록 추가"):
        with st.form("add_flight_log_form"):
            fl1, fl2, fl3 = st.columns(3)
            fl_date = fl1.date_input("기록일", value=today)
            fl_airline = fl2.text_input("항공사", value="대한항공 (KE)")
            fl_route = fl3.text_input("노선", value="로마(FCO) → 인천(ICN)")

            fl4, fl5, fl6, fl7 = st.columns(4)
            fl_cabin = fl4.selectbox("좌석 유형", ["이코노미 (마일리지)", "비즈니스 (마일리지)"])
            fl_tax = fl5.number_input("유류할증료·세금 (KRW, 1인)", min_value=0, max_value=2000000, value=343700, step=5000)
            fl_miles = fl6.number_input("필요 마일리지 (1인)", min_value=0, max_value=500000, value=52500, step=500)
            fl_seat = fl7.selectbox("좌석 현황", ["발권 확정 ✅", "좌석 2석", "좌석 1석", "대기", "매진"])

            fl_note = st.text_input("메모", placeholder="예: 10/2 로마→인천 성수기 유류할증료 변동 확인")
            if st.form_submit_button("💾 귀국편 기록 저장", width="stretch"):
                db.add_return_flight_log(
                    recorded_date=fl_date.isoformat(),
                    airline=fl_airline,
                    route=fl_route,
                    cabin_class=fl_cabin,
                    tax_surcharge_krw=int(fl_tax),
                    mileage_required=int(fl_miles),
                    seat_status=fl_seat,
                    note=fl_note,
                )
                st.success("귀국편 모니터링 기록이 저장되었습니다.")
                st.rerun()

    st.divider()

    # --- Confirmed Bookings Summary ---
    st.subheader("✅ 확정 예약 내역 요약")
    confirmed_summary = [
        {
            "구분": "항공권 (출국)",
            "도시/노선": "인천(ICN T2) → 로마(FCO T3)",
            "항목명": "대한항공 KE 931 (A350-900 · X 일반석 2인)",
            "일정": "2027-09-22 13:20 → 19:30",
            "금액/마일리지": "70,000 마일 + ₩513,800 (2인)",
            "예약번호": "2인 별도 발권 확정",
            "무료취소 마감": "2027-06-23 (출발 91일 전)",
        },
        {
            "구분": "항공권 (귀국)",
            "도시/노선": "로마(FCO T3) → 인천(ICN T2)",
            "항목명": "대한항공 KE 932 (A350-900 · X 일반석 2인)",
            "일정": "2027-10-02 21:25 → 10/3 15:55",
            "금액/마일리지": "105,000 마일 + ₩687,400 (2인)",
            "예약번호": "2인 별도 발권 확정",
            "무료취소 마감": "2027-07-03 (출발 91일 전)",
        },
    ]
    for a in confirmed_acc:
        confirmed_summary.append(
            {
                "구분": f"숙소 ({a['platform']})",
                "도시/노선": a["city"],
                "항목명": a["name"],
                "일정": f"{a['checkin_date']} ~ {a['checkout_date']} ({a['nights']}박)",
                "금액/마일리지": fmt_dual(a["baseline_price_krw"]),
                "예약번호": a["booking_ref"] or "-",
                "무료취소 마감": a["free_cancel_deadline"] or "-",
            }
        )
    st.dataframe(pd.DataFrame(confirmed_summary), width="stretch", hide_index=True)

    st.divider()

    # --- Daily Itinerary & Route Timeline ---
    st.subheader("🗺️ 일자별 동선 타임라인 (로마 → 소렌토 → 아말피 → 로마 귀국)")
    st.caption("✈️ 출국·귀국 항공편(KE931/KE932) 및 도시 간 **이동일·이동편**을 한눈에 구분해 표시합니다.")
    if itinerary_rows:
        import re

        def _classify_move_day(city_text: str, plan_text: str) -> str:
            combined = f"{city_text} {plan_text}"
            if "출국" in combined or "KE931" in combined:
                return "✈️ 출국일"
            if "귀국" in combined or "KE932" in combined:
                return "✈️ 귀국일"
            if "이동일" in combined or "→" in city_text:
                return "⛴️ 이동일" if "페리" in combined and "고속열차" not in combined else "🚆 이동일"
            if "당일치기" in combined:
                return "🚤 근교 투어"
            return "📍 체류"

        def _extract_transit(plan_text: str) -> tuple[str, str]:
            m = re.match(r"^\[([^\]]+)\]\s*(.*)$", str(plan_text).strip())
            if m:
                return m.group(1).strip(), m.group(2).strip()
            return "-", str(plan_text).strip()

        df_itin = pd.DataFrame(itinerary_rows)
        df_itin["구분"] = [
            _classify_move_day(str(r["city"]), str(r["route_plan"]))
            for _, r in df_itin.iterrows()
        ]
        extracted = df_itin["route_plan"].apply(_extract_transit)
        df_itin["주요 이동편"] = [x[0] for x in extracted]
        df_itin["상세 일정"] = [x[1] for x in extracted]
        df_itin["상태"] = df_itin["confirmed"].apply(lambda c: "✅ 확정" if c else "📝 예정")
        df_itin_display = df_itin[
            ["trip_date", "day_label", "구분", "city", "주요 이동편", "상세 일정", "reservation_info", "상태"]
        ]
        df_itin_display.columns = [
            "날짜", "일차", "구분", "도시/구간", "주요 이동편", "주요 동선 및 일정", "예약 / 메모", "상태"
        ]
        st.dataframe(df_itin_display, width="stretch", hide_index=True)

    with st.expander("➕ 일정 항목 추가"):
        with st.form("add_itinerary_form"):
            it1, it2, it3 = st.columns(3)
            it_date = it1.date_input("날짜", value=date(2027, 9, 29))
            it_label = it2.text_input("일차", placeholder="예: Day 8 (수)")
            it_city = it3.text_input("도시/구간", placeholder="예: 🚆 이동일 · 아말피 → 로마")
            it_plan = st.text_input("주요 동선 및 계획", placeholder="예: [고속열차 2h] 아말피 → 로마 복귀")
            it_res = st.text_input("예약 내역 / 메모")
            it_conf = st.checkbox("확정 여부", value=False)
            if st.form_submit_button("💾 일정 추가", width="stretch"):
                if not it_plan.strip():
                    st.error("주요 동선 및 계획을 입력해 주세요.")
                else:
                    db.add_itinerary_item(
                        trip_date=it_date.isoformat(),
                        day_label=it_label or it_date.strftime("%m/%d"),
                        city=it_city or "로마",
                        route_plan=it_plan,
                        reservation_info=it_res,
                        confirmed=it_conf,
                    )
                    st.success("일정이 추가되었습니다.")
                    st.rerun()

    st.divider()

    # --- Dining & Pub Candidates (Sorted by Rating, Korean vs Local Split) ---
    st.subheader("🍝 맛집 · 펍 후보 리스트 (도시별 10곳 · 한국인 호평 5 / 로컬 호평 5)")
    df_col1, df_col2, df_col3, df_col4 = st.columns([1.6, 1.8, 1.4, 1.8])
    d_city = df_col1.selectbox("도시 필터", ["전체", *db.ALLOWED_CITIES], key="dining_city")
    d_group = df_col2.selectbox("추천 유형", ["전체", "🇰🇷 한국인 호평", "🇮🇹 로컬 호평"], key="dining_group")
    d_cat = df_col3.selectbox("카테고리", ["전체", "식당", "펍", "카페"], key="dining_cat")
    d_only_res = df_col4.checkbox("🔴 예약 필수 / 🟡 권장만", value=False, key="dining_only_res")

    dining_rows = db.fetch_dining_spots(city=d_city, category=d_cat, review_group=d_group)
    if d_only_res:
        dining_rows = [
            r for r in dining_rows
            if "필수" in str(r.get("reservation_status", "")) or "권장" in str(r.get("reservation_status", ""))
        ]

    kr_cnt = sum(1 for r in dining_rows if "한국인" in str(r.get("review_group", "")))
    local_cnt = sum(1 for r in dining_rows if "로컬" in str(r.get("review_group", "")))
    st.caption(f"표시 중: 총 **{len(dining_rows)}곳** (🇰🇷 한국인 호평 {kr_cnt}곳 · 🇮🇹 로컬 호평 {local_cnt}곳)")

    def _fmt_res_badge(status: str) -> str:
        s = str(status or "워크인").strip()
        if "필수" in s:
            return f"🔴 {s}"
        if "권장" in s:
            return f"🟡 {s}"
        if "불가" in s:
            return f"🟠 {s}"
        return f"🟢 {s}"

    if dining_rows:
        df_dining = pd.DataFrame(dining_rows)
        for col in ("reservation_status", "reservation_url", "google_maps_url", "review_group"):
            if col not in df_dining.columns:
                df_dining[col] = ""
        df_dining["평점"] = df_dining["rating"].apply(lambda r: f"★ {float(r):.1f}")
        df_dining["리뷰 수"] = df_dining["review_count"].apply(lambda c: f"{int(c):,}건")
        df_dining["예약 여부"] = df_dining["reservation_status"].apply(_fmt_res_badge)
        df_d_display = df_dining[
            [
                "city",
                "review_group",
                "category",
                "name",
                "예약 여부",
                "평점",
                "리뷰 수",
                "signature_menu",
                "reservation_url",
                "google_maps_url",
                "note",
            ]
        ].copy()
        df_d_display.columns = [
            "도시",
            "추천 유형",
            "구분",
            "상호명",
            "예약 여부",
            "리뷰 평점",
            "리뷰 수",
            "대표 메뉴",
            "예약/공식 링크",
            "구글 맵",
            "메모",
        ]
        st.dataframe(
            df_d_display,
            width="stretch",
            hide_index=True,
            column_config={
                "예약/공식 링크": st.column_config.LinkColumn(
                    "예약/공식 링크", display_text="🔗 예약·사이트"
                ),
                "구글 맵": st.column_config.LinkColumn(
                    "구글 맵", display_text="📍 지도 열기"
                ),
            },
        )
    else:
        st.info("조건에 맞는 맛집/펍 후보가 없습니다.")

    with st.expander("➕ 맛집 · 펍 후보 추가"):
        with st.form("add_dining_form"):
            dn1, dn2, dn_g, dn3 = st.columns([1.2, 1.0, 1.5, 2.0])
            dn_city = dn1.selectbox("도시", list(db.ALLOWED_CITIES), key="new_dining_city")
            dn_cat = dn2.selectbox("구분", ["식당", "펍", "카페"], key="new_dining_cat")
            dn_group = dn_g.selectbox("추천 유형", ["🇰🇷 한국인 호평", "🇮🇹 로컬 호평"], key="new_dining_group")
            dn_name = dn3.text_input("상호명", placeholder="예: Osteria da Fortunata")
            dn4, dn5, dn6, dn7 = st.columns([1, 1, 1.5, 2])
            dn_rating = dn4.number_input("리뷰 평점", min_value=1.0, max_value=5.0, value=4.6, step=0.1)
            dn_reviews = dn5.number_input("리뷰 수", min_value=0, max_value=100000, value=500, step=50)
            dn_res_status = dn6.selectbox(
                "예약 여부", ["예약 필수", "예약 권장", "워크인", "예약 불가 (오픈런)"], key="new_dining_res"
            )
            dn_menu = dn7.text_input("대표 메뉴", placeholder="예: 생면 파스타, 티라미수")
            u1, u2 = st.columns(2)
            dn_res_url = u1.text_input("예약/공식 링크 URL (선택)", placeholder="https://...")
            dn_map_url = u2.text_input("구글 맵 URL (비워두면 자동 생성)", placeholder="https://www.google.com/maps/...")
            dn_note = st.text_input("메모 (예약/웨이팅 팁 등)")
            if st.form_submit_button("💾 맛집·펍 추가", width="stretch"):
                if not dn_name.strip():
                    st.error("상호명을 입력해 주세요.")
                else:
                    import urllib.parse

                    final_map_url = dn_map_url.strip() or (
                        "https://www.google.com/maps/search/?api=1&query="
                        + urllib.parse.quote_plus(f"{dn_name.strip()} {dn_city} Italy")
                    )
                    db.add_dining_spot(
                        city=dn_city,
                        name=dn_name,
                        category=dn_cat,
                        rating=float(dn_rating),
                        review_count=int(dn_reviews),
                        signature_menu=dn_menu,
                        reservation_status=dn_res_status,
                        reservation_url=dn_res_url,
                        google_maps_url=final_map_url,
                        note=dn_note,
                        review_group=dn_group,
                    )
                    st.success(f"'{dn_name}'이(가) 후보 리스트에 추가되었습니다.")
                    st.rerun()

# ===========================================================================
# TAB 3: 준비 체크리스트 & 필수 가이드 (후속 업무 원클릭 연계)
# ===========================================================================
with tab3:
    import urllib.parse

    st.subheader("✅ 사전 예약 · 출발 준비 체크리스트 (후속 업무 바로가기)")
    st.caption(
        "각 항목의 **🔗 바로 처리하기**로 공식 예약·신청 페이지에 직행하고, "
        "**📅 캘린더 등록**을 눌러 Google 캘린더에 마감 알림을 바로 추가할 수 있습니다."
    )

    prep_tasks = db.fetch_prep_tasks()
    total_tasks = len(prep_tasks)
    done_tasks = sum(1 for t in prep_tasks if t.get("status") == "완료")
    open_required = [
        t for t in prep_tasks if t.get("status") != "완료" and t.get("priority") == "필수"
    ]
    next_due = next((t for t in prep_tasks if t.get("status") != "완료"), None)

    p1, p2, p3 = st.columns(3)
    p1.metric("전체 준비 진행률", f"{done_tasks} / {total_tasks}건", delta=f"{int(done_tasks / total_tasks * 100) if total_tasks else 0}% 완료", delta_color="off")
    p2.metric("남은 필수 업무", f"{len(open_required)}건", delta="사전예약·마감 중심", delta_color="off")
    if next_due:
        p3.metric("다음 주요 마감일", str(next_due["due_date"]), delta=str(next_due["task_name"])[:28], delta_color="off")
    else:
        p3.metric("다음 주요 마감일", "모두 완료!", delta="출발 준비 끝", delta_color="off")

    if total_tasks:
        st.progress(done_tasks / total_tasks)

    pf1, pf2 = st.columns([2, 2])
    sel_prep_cat = pf1.selectbox("카테고리 필터", ["전체", *db.PREP_CATEGORIES], key="prep_cat_filter")
    only_incomplete = pf2.checkbox("미완료 / 진행중 항목만 보기", value=False, key="prep_only_open")

    filtered_tasks = []
    for t in prep_tasks:
        if sel_prep_cat != "전체" and t.get("category") != sel_prep_cat:
            continue
        if only_incomplete and t.get("status") == "완료":
            continue
        filtered_tasks.append(t)

    def _build_gcal_url(task_row: dict) -> str:
        due_str = str(task_row.get("due_date", "")).replace("-", "")
        if len(due_str) != 8 or not due_str.isdigit():
            due_str = "20270901"
        title = f"[이탈리아 여행] {task_row.get('task_name', '')}"
        details = f"{task_row.get('note', '')}\n링크: {task_row.get('action_url', '')}".strip()
        params = urllib.parse.urlencode(
            {
                "action": "TEMPLATE",
                "text": title,
                "dates": f"{due_str}/{due_str}",
                "details": details,
            }
        )
        return f"https://calendar.google.com/calendar/render?{params}"

    def _calc_due_dday(due_str: str) -> str:
        try:
            y, m, d = [int(x) for x in str(due_str).split("-")[:3]]
            diff = (date(y, m, d) - today).days
            if diff > 0:
                return f"D-{diff}"
            if diff == 0:
                return "D-Day"
            return f"D+{abs(diff)}"
        except Exception:
            return "-"

    if filtered_tasks:
        task_display_rows = []
        for t in filtered_tasks:
            st_val = str(t.get("status", "미완료"))
            st_badge = "✅ 완료" if st_val == "완료" else ("🔄 진행중" if st_val == "진행중" else "⬜ 미완료")
            pr_val = str(t.get("priority", "필수"))
            pr_badge = "🔴 필수" if pr_val == "필수" else "🟡 권장"
            task_display_rows.append(
                {
                    "목표 마감일": t.get("due_date", ""),
                    "D-Day": _calc_due_dday(t.get("due_date", "")),
                    "중요도": pr_badge,
                    "카테고리": t.get("category", ""),
                    "할 일": t.get("task_name", ""),
                    "상태": st_badge,
                    "바로 처리": t.get("action_url", ""),
                    "캘린더 알림": _build_gcal_url(t),
                    "메모": t.get("note", ""),
                }
            )
        st.dataframe(
            pd.DataFrame(task_display_rows),
            width="stretch",
            hide_index=True,
            column_config={
                "바로 처리": st.column_config.LinkColumn("바로 처리", display_text="🔗 바로 처리하기"),
                "캘린더 알림": st.column_config.LinkColumn("캘린더 알림", display_text="📅 캘린더 등록"),
            },
        )
    else:
        st.info("표시할 준비 항목이 없습니다.")

    tf1, tf2 = st.columns(2)
    with tf1:
        with st.expander("✏️ 할 일 상태 변경 (완료 체크 / 마감일·메모 수정)"):
            if prep_tasks:
                t_map = {f"[{t['due_date']}] {t['task_name']} ({t['status']})": t for t in prep_tasks}
                sel_t_label = st.selectbox("대상 할 일 선택", list(t_map.keys()))
                sel_t = t_map[sel_t_label]
                with st.form("update_prep_task_form"):
                    ut1, ut2 = st.columns(2)
                    st_opts = ["미완료", "진행중", "완료"]
                    ut_status = ut1.selectbox(
                        "진행 상태",
                        st_opts,
                        index=st_opts.index(sel_t["status"]) if sel_t["status"] in st_opts else 0,
                    )
                    ut_due = ut2.text_input("목표 마감일 (YYYY-MM-DD)", value=str(sel_t["due_date"]))
                    ut_url = st.text_input("바로가기 링크 URL", value=str(sel_t.get("action_url", "")))
                    ut_note = st.text_input("메모", value=str(sel_t.get("note", "")))
                    if st.form_submit_button("💾 상태 업데이트", width="stretch"):
                        db.update_prep_task(
                            sel_t["id"],
                            status=ut_status,
                            due_date=ut_due,
                            action_url=ut_url,
                            note=ut_note,
                        )
                        st.success("할 일 상태가 업데이트되었습니다.")
                        st.rerun()

    with tf2:
        with st.expander("➕ 새 준비 항목 추가"):
            with st.form("add_prep_task_form"):
                nt1, nt2, nt3 = st.columns(3)
                nt_due = nt1.date_input("목표 마감일", value=date(2027, 8, 1))
                nt_cat = nt2.selectbox("카테고리", list(db.PREP_CATEGORIES), key="new_prep_cat")
                nt_prio = nt3.selectbox("중요도", ["필수", "권장"], key="new_prep_prio")
                nt_name = st.text_input("할 일 내용", placeholder="예: 보르게세 미술관 티켓 예매")
                nt_url = st.text_input("바로가기 URL (선택)", placeholder="https://...")
                nt_note = st.text_input("메모 (선택)", key="new_prep_note")
                if st.form_submit_button("💾 할 일 추가", width="stretch"):
                    if not nt_name.strip():
                        st.error("할 일 내용을 입력해 주세요.")
                    else:
                        db.add_prep_task(
                            due_date=nt_due.isoformat(),
                            category=nt_cat,
                            task_name=nt_name,
                            priority=nt_prio,
                            status="미완료",
                            action_url=nt_url,
                            note=nt_note,
                        )
                        st.success("새 준비 항목이 추가되었습니다.")
                        st.rerun()

    st.divider()

    # --- Essential Southern Italy Traveler Guide ---
    st.subheader("🧭 이탈리아 남부·로마 여행자 필수 실전 가이드")
    g1, g2 = st.columns(2)
    with g1:
        with st.container(border=True):
            st.markdown("#### 💶 현장 도시세·현금 & 카드 결제 팁")
            st.markdown(
                f"""
                - **현장 도시세(City Tax) 현금 준비** (숙박비와 별도 현장 EUR 결제):
                  - 소렌토 3박(2인): **€24** (약 {fmt_krw(24 * eur_krw_rate)})
                  - 아말피 3박(2인): **€18** (약 {fmt_krw(18 * eur_krw_rate)})
                  - 로마 4박(2인, 3~4성급 기준): **€48~€60** (약 {fmt_krw(54 * eur_krw_rate)})
                - **권장 현금 환전액**: 소액권(€5·€10·€20) 위주 **€250~€300** (약 {fmt_krw(275 * eur_krw_rate)})
                - **카드 주의**: 이탈리아 소규모 식당·카페는 **Amex 거절**이 잦으므로 **Visa/Mastercard(트래블월렛·트래블로그 등)**를 주 결제로 챙기세요.
                """
            )

        with st.container(border=True):
            st.markdown("#### 🚆 핵심 이동·교통 플랜B")
            st.markdown(
                """
                - **로마 FCO 공항 ↔ 테르미니역**: 레오나르도 익스프레스(32분, €14) 또는 **흰색 공식 택시 시내 고정요금 €55** (호객행위 사설 택시 절대 금지).
                - **나폴리 중앙역 ↔ 소렌토**: 사철(Circumvesuviana)은 혼잡·소매치기 주의. 캐리어가 크다면 **Campania Express 급행** 또는 전용 픽업 권장.
                - **소렌토 ↔ 아말피·포지타노 페리**: 대형 캐리어는 **수하물 티켓 별도 구매** 필요. 강풍 결항 시 **SITA 광역버스** 또는 택시로 즉시 전환.
                """
            )

    with g2:
        with st.container(border=True):
            st.markdown("#### 🛡️ 안전·복장·식당 매너 체크")
            st.markdown(
                """
                - **소매치기 주의 구간**: 로마 테르미니역, 지하철, 콜로세움 주변, 나폴리 중앙역. 크로스백 앞쪽 착용 + 스마트폰 스트랩 강력 권장.
                - **성당 복장 규정**: 바티칸(성 베드로 대성당)·아말피 두오모는 **어깨·무릎 노출 시 입장 불가** (얇은 스카프/가디건 지참).
                - **식당 매너**: 영수증의 **`Coperto`(자릿세, 1인 €2~4)**는 정상 요금이며 별도 팁은 의무가 아닙니다. 물 주문 시 **`Naturale`(생수)** / **`Frizzante`(탄산수)**를 구분해 말씀하세요.
                - **전압/통신**: 230V(이탈리아 3구 콘센트용 멀티어댑터 1~2개 권장) · 아말피 해안 터널 구간 대비 **구글 맵 오프라인 지도** 미리 다운로드.
                """
            )

        with st.container(border=True):
            st.markdown("#### 🆘 현지 긴급 연락처")
            st.markdown(
                """
                - **유럽 통합 긴급전화 (경찰·구급·소방)**: `112`
                - **주이탈리아 대한민국 대사관 (로마)**: `+39 06 802461`
                - **대사관 긴급연락처 (사건·사고 24시간)**: `+39 335 185 0499`
                - **외교부 영사콜센터 (한국)**: `+82 2 3210 0404`
                - **여권 사본·예약 바우처**: Google Drive 오프라인 저장 + 종이 사본 1부 분리 보관 권장
                """
            )
