"""도시별 확정 숙소 · 위치 지도 & 교통 허브 동선 가이드 (동행자 공유용 별도 페이지)."""

from __future__ import annotations

import html
import json
import urllib.parse
from typing import Any

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components


def _fmt_krw(amount: int | float) -> str:
    return f"₩{int(round(amount)):,}"


def _fmt_eur(amount_krw: int | float, eur_krw_rate: float) -> str:
    val = float(amount_krw) / eur_krw_rate if eur_krw_rate else 0.0
    return f"€{val:,.0f}"


def _fmt_dual(amount_krw: int | float, eur_krw_rate: float) -> str:
    return f"{_fmt_krw(amount_krw)} ({_fmt_eur(amount_krw, eur_krw_rate)})"


def _gmaps_dir_url(origin_lat: float, origin_lng: float, dest_lat: float, dest_lng: float, mode: str = "walking") -> str:
    params = urllib.parse.urlencode(
        {
            "api": "1",
            "origin": f"{origin_lat},{origin_lng}",
            "destination": f"{dest_lat},{dest_lng}",
            "travelmode": mode,
        }
    )
    return f"https://www.google.com/maps/dir/?{params}"


def _gmaps_place_url(lat: float, lng: float, query: str = "") -> str:
    q = query if query else f"{lat},{lng}"
    return f"https://www.google.com/maps/search/?api=1&query={urllib.parse.quote(q)}"


# ---------------------------------------------------------------------------
# Curated Companion Guide Metadata (Public-Repo Safe: No Booking Codes / Phones)
# ---------------------------------------------------------------------------

CITY_HUBS: dict[str, dict[str, Any]] = {
    "로마": {
        "subtitle": "2027.09.22~23 (입국 1박 · 호텔 선정중) & 2027.09.29~10.02 (복귀 3박 · 예약 확정)",
        "center": [41.9025, 12.5025],
        "zoom": 15,
        "transit_summary": (
            "인천→로마 피우미치노 공항(FCO) 도착 후 **레오나르도 익스프레스(32분, €14)** 또는 "
            "**공식 흰색 택시(고정 €55)**로 테르미니역 이동. 남부(나폴리) 왕복 고속열차와 "
            "지하철 A·B선이 모두 테르미니에 집중되어 있어 테르미니 북서/북동 안전 구역이 동선상 최적입니다."
        ),
        "hubs": [
            {
                "name": "로마 테르미니역 (Roma Termini)",
                "role": "공항철도 · 고속열차 · 지하철 A/B선",
                "lat": 41.9009,
                "lng": 12.5020,
                "kind": "hub",
            },
            {
                "name": "카스트로 프레토리오역 (지하철 B선)",
                "role": "콜로세움 직통 3정거장 (약 6분)",
                "lat": 41.9062,
                "lng": 12.5056,
                "kind": "landmark",
            },
            {
                "name": "레푸블리카 광장 · 오페라극장",
                "role": "첫날 1박 치안 최상 호텔 밀집 구역",
                "lat": 41.9024,
                "lng": 12.4962,
                "kind": "landmark",
            },
        ],
    },
    "소렌토": {
        "subtitle": "2027.09.23 ~ 09.26 (3박 · 예약 확정)",
        "center": [40.6266, 14.3755],
        "zoom": 16,
        "transit_summary": (
            "로마 테르미니 → 나폴리 중앙역(고속열차 약 1시간 10분) 후 사철(Circumvesuviana) 또는 전용차량으로 소렌토 진입. "
            "숙소가 **타소 광장(도보 4분)**과 **빌라 코무날레 전망대 엘리베이터(도보 3분)** 사이에 있어 "
            "카프리섬·아말피행 페리 항구(Marina Piccola)까지 계단 없이 이동 가능합니다."
        ),
        "hubs": [
            {
                "name": "소렌토 기차역 (Circumvesuviana)",
                "role": "나폴리행 기차 · SITA 버스 출발지",
                "lat": 40.6254,
                "lng": 14.3792,
                "kind": "hub",
            },
            {
                "name": "소렌토 항구 (Marina Piccola)",
                "role": "카프리섬 · 아말피 페리 터미널",
                "lat": 40.6289,
                "lng": 14.3746,
                "kind": "hub",
            },
            {
                "name": "타소 광장 (Piazza Tasso)",
                "role": "소렌토 중심가 · 식당·쇼핑 허브",
                "lat": 40.6263,
                "lng": 14.3758,
                "kind": "landmark",
            },
        ],
    },
    "아말피": {
        "subtitle": "2027.09.26 ~ 09.29 (3박 · 중복 확정, 최종 택1 예정)",
        "center": [40.6340, 14.6027],
        "zoom": 17,
        "transit_summary": (
            "소렌토 항구에서 페리(약 1시간 10분)로 **아말피 항구(Porto di Amalfi)** 도착. "
            "아말피는 언덕·계단 지형이 많지만, 확정된 두 숙소 모두 **두오모 광장 도보 1~2분·항구/버스터미널 도보 2~5분 평지권**에 위치해 "
            "포지타노(페리)·라벨로(SITA 버스) 당일치기 동선이 매우 뛰어납니다."
        ),
        "hubs": [
            {
                "name": "아말피 페리 항구 (Porto di Amalfi)",
                "role": "소렌토·포지타노·살레르노 페리 터미널",
                "lat": 40.6327,
                "lng": 14.6033,
                "kind": "hub",
            },
            {
                "name": "아말피 SITA 버스 터미널",
                "role": "라벨로행 버스 · 기상 악화 시 대체 버스",
                "lat": 40.6331,
                "lng": 14.6026,
                "kind": "hub",
            },
            {
                "name": "아말피 두오모 광장 (Piazza Duomo)",
                "role": "아말피 핵심 중심가 · 맛집·카페 밀집",
                "lat": 40.6343,
                "lng": 14.6028,
                "kind": "landmark",
            },
        ],
    },
}

STAY_PROFILES: list[dict[str, Any]] = [
    {
        "match_keywords": ["Urban Cozy Haven", "도심 속 아늑한 헤이븐", "Via dei Mille"],
        "city": "로마",
        "title": "도심 속 아늑한 헤이븐 (Urban Cozy Haven)",
        "badge": "✅ 예약 확정 (복귀 3박)",
        "marker_kind": "confirmed",
        "address": "Via dei Mille 41, Roma (테르미니 북동쪽 Marsala 안전 구역)",
        "lat": 41.9029,
        "lng": 12.5048,
        "checkin_checkout": "체크인 14:00 이후 / 체크아웃 11:00 이전",
        "room_spec": "집 전체 (아파트 · 최대 2인 · 흡연 금지)",
        "elevator_stairs": "엘리베이터 유무 사전 확인 필요 (도로 평지 접근)",
        "breakfast": "미포함 (인근 로컬 카페·마트 도보 1~2분)",
        "rating_summary": "에어비앤비 가성비 최상 · 테르미니 북동 안전 구역 호평",
        "pros": [
            "테르미니역(고속열차·공항철도) 도보 3~4분 평지 초역세권으로 귀국일 새벽/오전 공항 이동 부담 최소화",
            "3박 총 €500(박당 약 €167)으로 9월 말 로마 성수기 대비 압도적 가성비",
            "지하철 B선(Castro Pretorio) 도보 4분으로 콜로세움·포로 로마노 직통 6분 접근",
        ],
        "cons": [
            "화재경보기 미구비 (일산화탄소 경보기만 구비 — 휴대용 경보기 지참 권장)",
            "체크인 전 이탈리아 당국 신고용 2인 여권 정보 호스트에게 사전 제출 필수",
            "[체크 필요] 현재 예약서 게스트 인원 성인 1→2명 수정 확인 진행 중",
        ],
        "payment_cancel": "결제 예정 2027-09-16 / 무료취소 2027-09-24 14:00 (현지)",
        "routes": [
            {
                "from_name": "로마 테르미니역 (Roma Termini)",
                "from_lat": 41.9009,
                "from_lng": 12.5020,
                "distance": "약 300m",
                "duration": "도보 3~4분",
                "luggage_note": "평지 대로변 이동, 캐리어 끌기 수월",
            },
            {
                "from_name": "카스트로 프레토리오역 (지하철 B선)",
                "from_lat": 41.9062,
                "from_lng": 12.5056,
                "distance": "약 380m",
                "duration": "도보 4분",
                "luggage_note": "콜로세움까지 환승 없이 3정거장",
            },
        ],
    },
    {
        "match_keywords": ["Sorrento Time Guest House"],
        "city": "소렌토",
        "title": "Sorrento Time Guest House (Camera Mediterraneo)",
        "badge": "✅ 예약 확정 (소렌토 3박)",
        "marker_kind": "confirmed",
        "address": "소렌토 구시가지 (Piazza Tasso 도보 4분 · Villa Comunale 도보 3분)",
        "lat": 40.6257,
        "lng": 14.3719,
        "checkin_checkout": "체크인 15:00 이후 / 체크아웃 10:00~11:00",
        "room_spec": "집 전체 (구시가지 아파트 · 전용 발코니 · 욕실 단독)",
        "elevator_stairs": "있음 (3층 엘리베이터 완비 — 캐리어 이동 매우 편리)",
        "breakfast": "미포함 (인근 카페·베이커리 도보 1~2분)",
        "rating_summary": "★ 4.98 / 5.0 (후기 351건 · 에어비앤비 게스트 선호 최상위)",
        "pros": [
            "351건 후기 평점 ★4.98의 압도적 만족도, 청결도·호스트 응답·채광 극찬",
            "소렌토 구시가지에서 귀한 3층 엘리베이터 완비로 대형 캐리어 부담 제로",
            "타소 광장(336m)·빌라 코무날레 전망대(214m) 초근접, 화재·CO 경보기 완비",
        ],
        "cons": [
            "조식 미포함 & 현장 도시세 €24(2인 3박) 현금 별도 결제",
            "기차역(Circumvesuviana)에서 도보 8~10분 거리 (평지 대로변 직진)",
        ],
        "payment_cancel": "결제 예정 2027-09-10 / 무료취소 2027-09-18 15:00 (현지)",
        "routes": [
            {
                "from_name": "소렌토 기차역 (Circumvesuviana)",
                "from_lat": 40.6254,
                "from_lng": 14.3792,
                "distance": "약 650m",
                "duration": "도보 8~10분",
                "luggage_note": "Corso Italia 평지 대로변 직진 (택시 3분)",
            },
            {
                "from_name": "타소 광장 (Piazza Tasso)",
                "from_lat": 40.6263,
                "from_lng": 14.3758,
                "distance": "약 336m",
                "duration": "도보 4분",
                "luggage_note": "식당·투어 집결지·쇼핑 중심가 바로 접근",
            },
            {
                "from_name": "소렌토 항구 (Marina Piccola 페리)",
                "from_lat": 40.6289,
                "from_lng": 14.3746,
                "distance": "약 550m",
                "duration": "도보 7~9분",
                "luggage_note": "Villa Comunale 공공 엘리베이터 이용 시 계단 없이 하강",
            },
        ],
    },
    {
        "match_keywords": ["D'Amalfi Hospitality", "Domus Mariae"],
        "city": "아말피",
        "title": "D'Amalfi Hospitality (Domus Mariae) — 후보 A",
        "badge": "⚖️ 중복 확정 (아말피 택1 · 호텔)",
        "marker_kind": "duplicate",
        "address": "Piazza Duomo 26, Amalfi (두오모 광장 바로 앞)",
        "lat": 40.6341,
        "lng": 14.6029,
        "checkin_checkout": "체크인 14:00~15:00 / 체크아웃 10:00~11:00",
        "room_spec": "이코노미 더블룸 (14㎡ · 다소 협소 · 조식 포함)",
        "elevator_stairs": "있음 (3층 전 층 엘리베이터 완비 — 아말피 최상급 접근성)",
        "breakfast": "무료 조식 포함",
        "rating_summary": "Booking.com 9.0+ · 아말피 위치·엘리베이터·조식 최상 평가",
        "pros": [
            "두오모 광장 도보 1분(30m), 항구·버스터미널 도보 2~3분 완전 평지 초역세권",
            "아말피에서 매우 드문 전 층 엘리베이터 완비 + 무료 조식 포함",
            "총액 ₩837,831(도시세 포함)으로 Casa Palladino 대비 약 ₩9만 저렴",
        ],
        "cons": [
            "예약 객실(이코노미 더블룸)이 14㎡로 협소해 대형 캐리어 2개 동시 펼치기 빠듯함",
            "세탁기 없음 (현재 상위 객실 Classic/Comfort 가격 하락 시 업그레이드 모니터링 중)",
        ],
        "payment_cancel": "선결제 완료 / 무료취소 2027-09-19 10:00 (현지) 전 최종 결정",
        "routes": [
            {
                "from_name": "아말피 페리 항구 (Porto di Amalfi)",
                "from_lat": 40.6327,
                "from_lng": 14.6033,
                "distance": "약 180m",
                "duration": "도보 2~3분",
                "luggage_note": "계단 거의 없는 평지 직진 — 캐리어 이동 최상",
            },
            {
                "from_name": "아말피 SITA 버스 터미널",
                "from_lat": 40.6331,
                "from_lng": 14.6026,
                "distance": "약 130m",
                "duration": "도보 2분",
                "luggage_note": "라벨로행 버스 탑승 초근접",
            },
            {
                "from_name": "아말피 두오모 광장",
                "from_lat": 40.6343,
                "from_lng": 14.6028,
                "distance": "약 30m",
                "duration": "도보 1분",
                "luggage_note": "광장 바로 앞 초역세권",
            },
        ],
    },
    {
        "match_keywords": ["Casa Palladino"],
        "city": "아말피",
        "title": "Casa Palladino (Amalfi Centro) — 후보 B",
        "badge": "⚖️ 중복 확정 (아말피 택1 · 에어비앤비)",
        "marker_kind": "duplicate",
        "address": "Amalfi Centro (두오모 광장 도보 2분 · 163m)",
        "lat": 40.6353,
        "lng": 14.6019,
        "checkin_checkout": "체크인 15:00 이후 / 체크아웃 10:00~11:00",
        "room_spec": "집 전체 70㎡ (약 21평 · 침실 1 + 독립 거실 + 주방 · 세탁기/건조기)",
        "elevator_stairs": "엘리베이터 없음 (메인 거리에서 계단 약 26개 — 아말피 평균 대비 매우 적음)",
        "breakfast": "미포함 (주방 완비 & 두오모 인근 카페 도보 2분)",
        "rating_summary": "★ 4.93 / 5.0 (게스트 선호 · 슈퍼호스트 · 넓고 조용한 중심가)",
        "pros": [
            "70㎡(약 21평) 압도적 공간감 — D'Amalfi(14㎡) 대비 5배 넓은 침실+독립 거실",
            "세탁기·건조기 완비로 10박 11일 여정 중반 빨래 해결에 최적",
            "두오모 광장 도보 2분(163m) 초근접이면서 골목 안쪽이라 밤에 매우 조용함",
        ],
        "cons": [
            "엘리베이터 없이 계단 26개 이동 필요 (체크인/아웃 시 캐리어 운반)",
            "조식 미포함 & 현장 도시세 €18 별도 (총액 약 ₩92.8만 수준)",
        ],
        "payment_cancel": "결제 예정 2027-09-13 / 무료취소 2027-09-21 15:00 (현지)",
        "routes": [
            {
                "from_name": "아말피 페리 항구 (Porto di Amalfi)",
                "from_lat": 40.6327,
                "from_lng": 14.6033,
                "distance": "약 320m",
                "duration": "도보 4~5분",
                "luggage_note": "메인 거리 평지 + 진입 계단 26개",
            },
            {
                "from_name": "아말피 SITA 버스 터미널",
                "from_lat": 40.6331,
                "from_lng": 14.6026,
                "distance": "약 260m",
                "duration": "도보 3~4분",
                "luggage_note": "평지 접근 후 계단 26개",
            },
            {
                "from_name": "아말피 두오모 광장",
                "from_lat": 40.6343,
                "from_lng": 14.6028,
                "distance": "약 163m",
                "duration": "도보 2분",
                "luggage_note": "중심가 초근접 & 조용한 숙면 환경",
            },
        ],
    },
]


def _match_db_row(profile: dict[str, Any], confirmed_db_rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    for row in confirmed_db_rows:
        if row["city"] != profile["city"]:
            continue
        name_lower = row["name"].lower()
        if any(kw.lower() in name_lower for kw in profile["match_keywords"]):
            return row
    return None


def _build_leaflet_html(
    center: list[float],
    zoom: int,
    markers: list[dict[str, Any]],
    lines: list[dict[str, Any]],
    height_px: int = 380,
) -> str:
    markers_json = json.dumps(markers, ensure_ascii=False)
    lines_json = json.dumps(lines, ensure_ascii=False)
    return f"""
<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8" />
  <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
  <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
  <style>
    html, body, #map {{
      margin: 0; padding: 0; width: 100%; height: {height_px}px;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    }}
    .pin-label {{
      background: rgba(255,255,255,0.94);
      border: 1px solid #cbd5e1;
      border-radius: 6px;
      padding: 2px 6px;
      font-size: 11px;
      font-weight: 600;
      color: #0f172a;
      box-shadow: 0 1px 4px rgba(0,0,0,0.12);
      white-space: nowrap;
    }}
    .route-tooltip {{
      background: #0f172a;
      color: #f8fafc;
      border: none;
      border-radius: 999px;
      padding: 2px 7px;
      font-size: 11px;
      font-weight: 600;
    }}
    .legend {{
      background: rgba(255,255,255,0.95);
      padding: 8px 10px;
      border-radius: 8px;
      font-size: 11px;
      line-height: 1.6;
      box-shadow: 0 2px 8px rgba(0,0,0,0.15);
      color: #1e293b;
    }}
    .dot {{
      display: inline-block; width: 10px; height: 10px; border-radius: 50%;
      margin-right: 5px; vertical-align: middle;
    }}
  </style>
</head>
<body>
  <div id="map"></div>
  <script>
    const map = L.map('map', {{ scrollWheelZoom: false }}).setView({json.dumps(center)}, {zoom});
    const osmLayer = L.tileLayer('https://tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
      attribution: '&copy; OpenStreetMap contributors',
      maxZoom: 19
    }}).addTo(map);
    const esriLayer = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{{z}}/{{y}}/{{x}}', {{
      attribution: 'Tiles &copy; Esri',
      maxZoom: 19
    }});
    L.control.layers({{ 'OpenStreetMap': osmLayer, 'Esri Street': esriLayer }}, null, {{ position: 'topright' }}).addTo(map);

    const palette = {{
      confirmed: '#059669',
      duplicate: '#d97706',
      hub: '#2563eb',
      landmark: '#7c3aed',
      dining_kr: '#e11d48',
      dining_local: '#0d9488'
    }};

    const markers = {markers_json};
    const lines = {lines_json};
    const bounds = [];

    lines.forEach(line => {{
      const poly = L.polyline([line.from, line.to], {{
        color: line.color || '#2563eb',
        weight: 3,
        opacity: 0.75,
        dashArray: '6, 6'
      }}).addTo(map);
      if (line.label) {{
        poly.bindTooltip(line.label, {{
          permanent: true,
          direction: 'center',
          className: 'route-tooltip'
        }});
      }}
    }});

    markers.forEach(m => {{
      const color = palette[m.kind] || '#334155';
      const isStay = (m.kind === 'confirmed' || m.kind === 'duplicate');
      const isDining = (m.kind === 'dining_kr' || m.kind === 'dining_local');
      const radius = isStay ? 10 : (isDining ? 6.5 : 8);
      const circle = L.circleMarker([m.lat, m.lng], {{
        radius: radius,
        fillColor: color,
        color: '#ffffff',
        weight: isDining ? 1.8 : 2.5,
        opacity: 1,
        fillOpacity: 0.95
      }}).addTo(map);
      circle.bindPopup(m.popup);
      circle.bindTooltip(m.short_label, {{
        permanent: !isDining,
        direction: m.label_dir || 'top',
        offset: [0, -8],
        className: 'pin-label'
      }});
      if (!isDining) {{
        bounds.push([m.lat, m.lng]);
      }}
    }});

    if (bounds.length > 1) {{
      map.fitBounds(bounds, {{ padding: [45, 45], maxZoom: {zoom} }});
    }}

    const legend = L.control({{ position: 'bottomright' }});
    legend.onAdd = function() {{
      const div = L.DomUtil.create('div', 'legend');
      div.innerHTML =
        '<div><span class="dot" style="background:#059669"></span>확정 숙소</div>' +
        '<div><span class="dot" style="background:#d97706"></span>택1 확정 숙소</div>' +
        '<div><span class="dot" style="background:#2563eb"></span>기차역 · 항구 · 터미널</div>' +
        '<div><span class="dot" style="background:#7c3aed"></span>중심 광장 · 랜드마크</div>' +
        '<div><span class="dot" style="background:#e11d48"></span>🇰🇷 한국인 호평 맛집</div>' +
        '<div><span class="dot" style="background:#0d9488"></span>🇮🇹 로컬 호평 맛집·펍</div>';
      return div;
    }};
    legend.addTo(map);
  </script>
</body>
</html>
"""


def _render_stay_card(
    profile: dict[str, Any],
    db_row: dict[str, Any] | None,
    eur_krw_rate: float,
) -> None:
    price_krw = int(db_row["baseline_price_krw"]) if db_row else 0
    nights = int(db_row["nights"]) if db_row else 3
    checkin = db_row["checkin_date"] if db_row else ""
    checkout = db_row["checkout_date"] if db_row else ""
    platform = db_row["platform"] if db_row else ""

    with st.container(border=True):
        top_l, top_r = st.columns([3, 1])
        with top_l:
            st.markdown(f"### {profile['title']}")
            st.caption(
                f"{profile['badge']}  |  플랫폼: **{platform or '확정'}**  |  "
                f"일정: **{checkin} ~ {checkout} ({nights}박)**  |  📍 {profile['address']}"
            )
        with top_r:
            if price_krw > 0:
                per_night = price_krw / max(nights, 1)
                st.metric(
                    label=f"확정가 ({nights}박 총액)",
                    value=_fmt_krw(price_krw),
                    delta=f"박당 {_fmt_krw(per_night)} · {_fmt_eur(price_krw, eur_krw_rate)}",
                    delta_color="off",
                )

        c1, c2, c3 = st.columns(3)
        with c1:
            st.markdown("**⭐ 평점 & 평가**")
            st.write(profile["rating_summary"])
            st.markdown("**🛏️ 객실 / 공간**")
            st.write(profile["room_spec"])
        with c2:
            st.markdown("**🛗 엘리베이터 · 계단**")
            st.write(profile["elevator_stairs"])
            st.markdown("**🥐 조식**")
            st.write(profile["breakfast"])
        with c3:
            st.markdown("**🕒 체크인 / 체크아웃**")
            st.write(profile["checkin_checkout"])
            st.markdown("**💳 결제 · 무료취소 마감**")
            st.write(profile["payment_cancel"])

        st.divider()

        p_col, c_col = st.columns(2)
        with p_col:
            st.markdown("**👍 주요 후기 · 장점**")
            for item in profile["pros"]:
                st.markdown(f"- {item}")
        with c_col:
            st.markdown("**⚠️ 유의사항 · 체크포인트**")
            for item in profile["cons"]:
                st.markdown(f"- {item}")

        st.divider()

        st.markdown("**🚉 기차역 · 항구 · 중심가 동선 안내**")
        route_rows = []
        link_cols = st.columns(len(profile["routes"]) + 1)
        for idx, rt in enumerate(profile["routes"]):
            route_rows.append(
                {
                    "출발 허브 / 랜드마크": rt["from_name"],
                    "이동 거리": rt["distance"],
                    "소요 시간": rt["duration"],
                    "캐리어 · 동선 팁": rt["luggage_note"],
                }
            )
            dir_url = _gmaps_dir_url(rt["from_lat"], rt["from_lng"], profile["lat"], profile["lng"])
            with link_cols[idx]:
                st.link_button(
                    f"🗺️ {rt['from_name'].split('(')[0].strip()} → 숙소 길찾기",
                    dir_url,
                    use_container_width=True,
                )
        with link_cols[-1]:
            st.link_button(
                "📍 Google Maps 위치 보기",
                _gmaps_place_url(profile["lat"], profile["lng"], profile["address"]),
                use_container_width=True,
            )

        st.dataframe(pd.DataFrame(route_rows), width="stretch", hide_index=True)


def render_stays_guide_page(
    *,
    accommodations: list[dict[str, Any]],
    eur_krw_rate: float,
    rate_as_of: str,
    rate_is_live: bool,
) -> None:
    """Render the dedicated companion-facing confirmed accommodations & route guide page."""
    confirmed_db_rows = [a for a in accommodations if a["status"] == "예약 확정"]

    nav_l, nav_r = st.columns([4, 1])
    with nav_l:
        st.title("🗺️ 도시별 확정 숙소 · 위치 및 동선 가이드")
        rate_label = "실시간 환율" if rate_is_live else "기준 환율"
        st.caption(
            f"2027.09.22 ~ 10.02 (10박 11일 · 로마 → 소렌토 → 아말피 → 로마 귀국) | "
            f"💶 {rate_label}: €1 = ₩{eur_krw_rate:,.1f} ({rate_as_of})"
        )
    with nav_r:
        st.write("")
        if st.button("← 메인 트래커로 돌아가기", width="stretch"):
            st.session_state["active_page"] = "main"
            try:
                st.query_params.pop("page", None)
            except Exception:
                pass
            st.rerun()

    st.subheader("🧭 10박 11일 전체 숙박 한눈에 보기")
    ov1, ov2, ov3, ov4 = st.columns(4)
    with ov1:
        st.info(
            "**① 로마 입국 (9/22~23 · 1박)**\n\n"
            "⏳ **호텔 선정·모니터링 중**\n\n"
            "테르미니 북서/정문 안전 구역 4곳 추적\n"
            "(iQ · The Hive · UNA Decò · Artemide)"
        )
    with ov2:
        st.success(
            "**② 소렌토 (9/23~26 · 3박)**\n\n"
            "✅ **Sorrento Time Guest House**\n\n"
            "★4.98(351건) · 3층 엘리베이터 · 타소 광장 4분\n"
            "확정가 €719 (+도시세 €24)"
        )
    with ov3:
        st.warning(
            "**③ 아말피 (9/26~29 · 3박)**\n\n"
            "⚖️ **2곳 중복 확정 (최종 택1)**\n\n"
            "A. D'Amalfi (₩83.8만 · 조식·엘리베이터·14㎡)\n"
            "B. Casa Palladino (€630 · 70㎡·세탁기·26계단)"
        )
    with ov4:
        st.success(
            "**④ 로마 복귀 (9/29~10/2 · 3박)**\n\n"
            "✅ **도심 속 아늑한 헤이븐**\n\n"
            "Via dei Mille 41 · 테르미니 북동 도보 3~4분\n"
            "확정가 €500 (약 ₩71.7만)"
        )

    st.divider()

    tab_all, tab_rome, tab_sorrento, tab_amalfi = st.tabs(
        ["🌍 전체 여정 지도 & 요약표", "🏛️ 로마 (입국 1박 + 복귀 3박)", "🍋 소렌토 (3박 확정)", "🌊 아말피 (3박 택1 확정)"]
    )

    with tab_all:
        st.subheader("🗺️ 이탈리아 전체 확정 숙소 이동 동선 지도")
        overview_markers = [
            {
                "lat": 41.9029,
                "lng": 12.5048,
                "kind": "confirmed",
                "short_label": "①④ 로마: 도심 속 아늑한 헤이븐 (9/29~10/2)",
                "popup": "<b>로마 복귀 3박 (확정)</b><br/>도심 속 아늑한 헤이븐 · 테르미니 도보 3~4분<br/>€500 (약 ₩716,500)",
                "label_dir": "top",
            },
            {
                "lat": 40.6257,
                "lng": 14.3719,
                "kind": "confirmed",
                "short_label": "② 소렌토: Sorrento Time (9/23~26)",
                "popup": "<b>소렌토 3박 (확정)</b><br/>Sorrento Time Guest House · ★4.98(351건)<br/>€719 (+도시세 €24) · 엘리베이터",
                "label_dir": "left",
            },
            {
                "lat": 40.6347,
                "lng": 14.6024,
                "kind": "duplicate",
                "short_label": "③ 아말피: D'Amalfi / Casa Palladino (9/26~29)",
                "popup": "<b>아말피 3박 (중복 확정 택1)</b><br/>A: D'Amalfi Hospitality (₩837,831 · 엘리베이터·조식)<br/>B: Casa Palladino (€630 · 70㎡·세탁기)",
                "label_dir": "right",
            },
        ]
        overview_lines = [
            {
                "from": [41.9029, 12.5048],
                "to": [40.6257, 14.3719],
                "color": "#2563eb",
                "label": "9/23 고속열차+사철 (약 2.5시간)",
            },
            {
                "from": [40.6257, 14.3719],
                "to": [40.6347, 14.6024],
                "color": "#059669",
                "label": "9/26 페리 (약 1시간 10분)",
            },
        ]
        components.html(
            _build_leaflet_html([41.25, 13.55], 7, overview_markers, overview_lines, height_px=420),
            height=430,
        )

        st.subheader("📋 확정 숙소 핵심 스펙 한눈에 비교")
        summary_rows = []
        for p in STAY_PROFILES:
            row = _match_db_row(p, confirmed_db_rows)
            price_val = int(row["baseline_price_krw"]) if row else 0
            nights_val = int(row["nights"]) if row else 3
            summary_rows.append(
                {
                    "도시": p["city"],
                    "구분": p["badge"],
                    "숙소명": p["title"],
                    "일정": f"{row['checkin_date'][5:]}~{row['checkout_date'][5:]} ({nights_val}박)" if row else "-",
                    "확정가": _fmt_dual(price_val, eur_krw_rate) if price_val else "-",
                    "평점": p["rating_summary"].split("·")[0].strip(),
                    "엘리베이터/계단": p["elevator_stairs"].split("(")[0].strip(),
                    "핵심 허브 동선": f"{p['routes'][0]['from_name'].split('(')[0].strip()} {p['routes'][0]['duration']} ({p['routes'][0]['distance']})",
                }
            )
        st.dataframe(pd.DataFrame(summary_rows), width="stretch", hide_index=True)

        matched_ids = {_match_db_row(p, confirmed_db_rows)["id"] for p in STAY_PROFILES if _match_db_row(p, confirmed_db_rows)}
        extra_confirmed = [r for r in confirmed_db_rows if r["id"] not in matched_ids]
        if extra_confirmed:
            st.subheader("➕ 시트에 추가된 신규 확정 숙소")
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "도시": r["city"],
                            "숙소명": r["name"],
                            "플랫폼": r["platform"],
                            "일정": f"{r['checkin_date']} ~ {r['checkout_date']} ({r['nights']}박)",
                            "확정가": _fmt_dual(r["baseline_price_krw"], eur_krw_rate),
                            "무료취소 마감": r["free_cancel_deadline"] or "-",
                            "메모": r["notes"],
                        }
                        for r in extra_confirmed
                    ]
                ),
                width="stretch",
                hide_index=True,
            )

    CITY_DINING_PINS: dict[str, list[dict[str, Any]]] = {
        "로마": [
            {"name": "Osteria da Fortunata", "group": "kr", "lat": 41.8965, "lng": 12.4705, "desc": "🇰🇷 한국인 호평 · 생면 카르보나라 (★4.5)"},
            {"name": "Trattoria Da Enzo al 29", "group": "kr", "lat": 41.8881, "lng": 12.4777, "desc": "🇰🇷 한국인 호평 · 카초 에 페페 (★4.6)"},
            {"name": "Tonnarello", "group": "kr", "lat": 41.8895, "lng": 12.4696, "desc": "🇰🇷 한국인 호평 · 아마트리치아나 (★4.7)"},
            {"name": "Two Sizes", "group": "kr", "lat": 41.8992, "lng": 12.4704, "desc": "🇰🇷 한국인 호평 · 티라미수 (★4.7)"},
            {"name": "Giolitti", "group": "kr", "lat": 41.9012, "lng": 12.4776, "desc": "🇰🇷 한국인 호평 · 쌀맛 젤라또 (★4.4)"},
            {"name": "Roscioli Salumeria", "group": "local", "lat": 41.8944, "lng": 12.4743, "desc": "🇮🇹 로컬 호평 · 카르보나라·부라타 (★4.5 · 예약 필수)"},
            {"name": "Flavio al Velavevodetto", "group": "local", "lat": 41.8768, "lng": 12.4754, "desc": "🇮🇹 로컬 호평 · 테스타치오 전통 파스타 (★4.5)"},
            {"name": "Seu Pizza Illuminati", "group": "local", "lat": 41.8832, "lng": 12.4716, "desc": "🇮🇹 로컬 호평 · 모던 로마식 피자 (★4.4)"},
            {"name": "Ai Marmi", "group": "local", "lat": 41.8869, "lng": 12.4735, "desc": "🇮🇹 로컬 호평 · 바삭한 정통 로마 피자 (★4.3)"},
            {"name": "Ma Che Siete Venuti a Fà", "group": "local", "lat": 41.8913, "lng": 12.4702, "desc": "🇮🇹 로컬 호평 · 수제맥주 펍 (★4.6)"},
        ],
        "소렌토": [
            {"name": "Trattoria dei Mori", "group": "kr", "lat": 40.6271, "lng": 14.3741, "desc": "🇰🇷 한국인 호평 · 뇨끼 알라 소렌티나 (★4.8 · 예약 필수)"},
            {"name": "Ristorante Bagni Delfino", "group": "kr", "lat": 40.6254, "lng": 14.3666, "desc": "🇰🇷 한국인 호평 · 석양 테라스 봉골레 (★4.6 · 예약 필수)"},
            {"name": "'O Parrucchiano La Favorita", "group": "kr", "lat": 40.6258, "lng": 14.3739, "desc": "🇰🇷 한국인 호평 · 레몬 정원 카넬로니 (★4.1)"},
            {"name": "Trattoria Da Emilia", "group": "kr", "lat": 40.6250, "lng": 14.3672, "desc": "🇰🇷 한국인 호평 · 마리나 그란데 노포 (★4.2)"},
            {"name": "Raki Gelateria", "group": "kr", "lat": 40.6263, "lng": 14.3735, "desc": "🇰🇷 한국인 호평 · 아보카도·레몬 젤라또 (★4.8)"},
            {"name": "La Cantinaccia del Popolo", "group": "local", "lat": 40.6279, "lng": 14.3820, "desc": "🇮🇹 로컬 호평 · 줄서는 라구·플래터 노포 (★4.7)"},
            {"name": "Inn Bufalito", "group": "local", "lat": 40.6257, "lng": 14.3728, "desc": "🇮🇹 로컬 호평 · 부팔라 모짜렐라 전문 (★4.7)"},
            {"name": "Il Buco", "group": "local", "lat": 40.6274, "lng": 14.3746, "desc": "🇮🇹 로컬 호평 · 미쉐린 1스타 (★4.5 · 예약 필수)"},
            {"name": "Pizzeria da Franco", "group": "local", "lat": 40.6262, "lng": 14.3790, "desc": "🇮🇹 로컬 호평 · 나폴리 화덕피자 (★4.4)"},
            {"name": "The English Inn", "group": "local", "lat": 40.6260, "lng": 14.3744, "desc": "🇮🇹 로컬 호평 · 가든 테라스 펍 (★4.5)"},
        ],
        "아말피": [
            {"name": "Trattoria da Gemma", "group": "kr", "lat": 40.6347, "lng": 14.6025, "desc": "🇰🇷 한국인 호평 · 레몬 리조또 (★4.7 · 예약 필수)"},
            {"name": "Pasticceria Andrea Pansa", "group": "kr", "lat": 40.6344, "lng": 14.6027, "desc": "🇰🇷 한국인 호평 · 스폴리아텔라·레몬 딜라이트 (★4.7)"},
            {"name": "Trattoria Da Maria", "group": "kr", "lat": 40.6355, "lng": 14.6021, "desc": "🇰🇷 한국인 호평 · 아말피 가정식 (★4.6)"},
            {"name": "Cuoppo d'Amalfi", "group": "kr", "lat": 40.6345, "lng": 14.6024, "desc": "🇰🇷 한국인 호평 · 해산물 모둠 튀김 (★4.5)"},
            {"name": "Ristorante Marina Grande", "group": "kr", "lat": 40.6334, "lng": 14.6031, "desc": "🇰🇷 한국인 호평 · 해변 테라스 미쉐린 (★4.5)"},
            {"name": "L'Abside", "group": "local", "lat": 40.6343, "lng": 14.6018, "desc": "🇮🇹 로컬 호평 · 조용한 광장 레몬 파스타 (★4.6)"},
            {"name": "Taverna degli Apostoli", "group": "local", "lat": 40.6352, "lng": 14.6026, "desc": "🇮🇹 로컬 호평 · 수제 지티 제노베제 (★4.6)"},
            {"name": "A' Paranza (아트라니)", "group": "local", "lat": 40.6368, "lng": 14.6083, "desc": "🇮🇹 로컬 호평 · 아트라니 해산물 미쉐린 (★4.5)"},
            {"name": "Sensi Restaurant", "group": "local", "lat": 40.6339, "lng": 14.6030, "desc": "🇮🇹 로컬 호평 · 미쉐린 1스타 파인다이닝 (★4.7)"},
            {"name": "Gerry's Pub", "group": "local", "lat": 40.6384, "lng": 14.5964, "desc": "🇮🇹 로컬 호평 · 포제롤라 언덕 로컬 펍 (★4.7)"},
        ],
    }

    def _render_city_tab(city_name: str) -> None:
        hub_info = CITY_HUBS[city_name]
        city_profiles = [p for p in STAY_PROFILES if p["city"] == city_name]

        st.subheader(f"📍 {city_name} 숙소 위치 & 교통 허브 동선 지도")
        st.caption(hub_info["subtitle"])
        st.info(hub_info["transit_summary"])

        show_dining = st.checkbox(
            f"🍝 {city_name} 맛집·펍 10곳 핀 함께 보기 (🇰🇷 한국인 호평 5 / 🇮🇹 로컬 호평 5 — 마우스 오버 시 이름 표시)",
            value=True,
            key=f"map_dining_toggle_{city_name}",
        )

        markers: list[dict[str, Any]] = []
        lines: list[dict[str, Any]] = []

        for h in hub_info["hubs"]:
            markers.append(
                {
                    "lat": h["lat"],
                    "lng": h["lng"],
                    "kind": h["kind"],
                    "short_label": h["name"].split("(")[0].strip(),
                    "popup": f"<b>{html.escape(h['name'])}</b><br/>{html.escape(h['role'])}",
                    "label_dir": "bottom",
                }
            )

        for p in city_profiles:
            db_row = _match_db_row(p, confirmed_db_rows)
            price_str = _fmt_dual(db_row["baseline_price_krw"], eur_krw_rate) if db_row else ""
            markers.append(
                {
                    "lat": p["lat"],
                    "lng": p["lng"],
                    "kind": p["marker_kind"],
                    "short_label": p["title"].split("(")[0].strip(),
                    "popup": (
                        f"<b>{html.escape(p['title'])}</b><br/>"
                        f"{html.escape(p['badge'])}<br/>"
                        f"{html.escape(price_str)}<br/>"
                        f"{html.escape(p['rating_summary'])}"
                    ),
                    "label_dir": "top",
                }
            )
            primary_rt = p["routes"][0]
            lines.append(
                {
                    "from": [primary_rt["from_lat"], primary_rt["from_lng"]],
                    "to": [p["lat"], p["lng"]],
                    "color": "#059669" if p["marker_kind"] == "confirmed" else "#d97706",
                    "label": f"{primary_rt['duration']} ({primary_rt['distance']})",
                }
            )

        if show_dining:
            for d in CITY_DINING_PINS.get(city_name, []):
                markers.append(
                    {
                        "lat": d["lat"],
                        "lng": d["lng"],
                        "kind": "dining_kr" if d["group"] == "kr" else "dining_local",
                        "short_label": d["name"],
                        "popup": f"<b>{html.escape(d['name'])}</b><br/>{html.escape(d['desc'])}",
                        "label_dir": "top",
                    }
                )

        components.html(
            _build_leaflet_html(hub_info["center"], hub_info["zoom"], markers, lines, height_px=400),
            height=410,
        )

        if city_name == "로마":
            with st.container(border=True):
                st.markdown("#### ⏳ 입국 첫날 1박 (2027-09-22 ~ 09-23) — 치안 최우선 호텔 선정 중")
                st.markdown(
                    "- **일정 특성**: 9/22 `KE931` 19:35 로마 FCO 도착 → 야간 체크인 → 다음날 오전 짐 보관 후 나폴리행 고속열차 탑승\n"
                    "- **선정 기준**: 테르미니 북서/정문 안전 구역 · 24시간 프런트 · 무료 짐보관 · 엘리베이터 · Booking 평점 9.0+\n"
                    "- **현재 자동 모니터링 4곳**: `iQ Hotel Roma` (★9.4+, €349→목표 €260) · "
                    "`The Hive Hotel` (21㎡+, €311→목표 €240) · `UNA Hotels Decò Roma` (정문 2분, €304→목표 €230) · "
                    "`Hotel Artemide` (★9.4+, 2027년 9월 오픈 대기)"
                )

        if city_name == "아말피":
            with st.container(border=True):
                st.markdown("#### 🎾 Day 6 (9/27 포지타노 당일치기) 스페셜 스팟: Tennis al Settimo Piano Positano")
                t_l, t_r = st.columns([3, 1])
                with t_l:
                    st.markdown(
                        "- **위치**: Viale Pasitea 82, Positano (Piazza dei Mulini 도보 1분 · ★4.8) — 아말피에서 페리 25분 이동\n"
                        "- **이용 팁**: 절벽·폭포 뷰 인조잔디 코트 · **€60/시간**(라켓/볼 대여·샤워실 완비) · **사전 예약 필수** · 우천 외 취소 불가 · **현금(EUR) 결제 대비**"
                    )
                with t_r:
                    st.link_button("🎾 공식 사이트", "https://www.tennispositano.it/en/index.html", use_container_width=True)
                    st.link_button("📍 Google Maps", "https://maps.app.goo.gl/EXcjHGWfA6XrY5P57", use_container_width=True)

        if city_name == "아말피":
            st.subheader("⚖️ 아말피 확정 숙소 2곳 핵심 비교 (무료취소 마감 전 택1)")
            comp_df = pd.DataFrame(
                [
                    {"비교 항목": "총액 (3박 · 도시세 포함)", "후보 A: D'Amalfi Hospitality (호텔)": "약 ₩837,831 (약 €585)", "후보 B: Casa Palladino (에어비앤비)": "약 ₩928,000 (€630 + 도시세 €18)"},
                    {"비교 항목": "객실 크기 / 구성", "후보 A: D'Amalfi Hospitality (호텔)": "14㎡ 이코노미 더블룸 (협소)", "후보 B: Casa Palladino (에어비앤비)": "70㎡ 집 전체 (침실1 + 독립 거실 + 주방)"},
                    {"비교 항목": "엘리베이터 / 계단", "후보 A: D'Amalfi Hospitality (호텔)": "3층 전 층 엘리베이터 완비", "후보 B: Casa Palladino (에어비앤비)": "엘리베이터 없음 (계단 26개)"},
                    {"비교 항목": "조식 / 세탁", "후보 A: D'Amalfi Hospitality (호텔)": "무료 조식 포함 / 세탁기 없음", "후보 B: Casa Palladino (에어비앤비)": "조식 미포함 / 세탁기·건조기 완비"},
                    {"비교 항목": "두오모·항구 동선", "후보 A: D'Amalfi Hospitality (호텔)": "두오모 1분(30m) · 항구 2~3분 평지", "후보 B: Casa Palladino (에어비앤비)": "두오모 2분(163m) · 항구 4~5분(+26계단)"},
                    {"비교 항목": "무료취소 마감", "후보 A: D'Amalfi Hospitality (호텔)": "2027-09-19 10:00 (현지)", "후보 B: Casa Palladino (에어비앤비)": "2027-09-21 15:00 (현지)"},
                ]
            )
            st.dataframe(comp_df, width="stretch", hide_index=True)

        st.subheader(f"🏠 {city_name} 확정 숙소 상세 정보")
        for p in city_profiles:
            _render_stay_card(p, _match_db_row(p, confirmed_db_rows), eur_krw_rate)

    with tab_rome:
        _render_city_tab("로마")

    with tab_sorrento:
        _render_city_tab("소렌토")

    with tab_amalfi:
        _render_city_tab("아말피")
