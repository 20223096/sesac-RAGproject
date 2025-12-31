import os

from typing import Optional
import math
from dotenv import load_dotenv
load_dotenv()
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import create_engine, text
from fastapi import HTTPException
from pyproj import Transformer
from fastapi.responses import HTMLResponse
import requests

WGS84_TO_5181 = Transformer.from_crs("EPSG:4326", "EPSG:5181", always_xy=True)
KAKAO_REST_KEY = os.getenv("KAKAO_REST_KEY") 

DB_URL = os.getenv("DB_URL")
if not DB_URL:
    raise RuntimeError("DB URL이 .env에 없습니다.")
engine = create_engine(DB_URL, future=True)
app = FastAPI(title="OpenScope API", version="0.1")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
from rag_patch.api.chat_rag import create_chat_router
app.include_router(create_chat_router(engine))

@app.get("/map_embed", response_class=HTMLResponse)
#사용자가 웹 브라우저 주소창에 "/map_embed"라고 치면 이 함수가 실행됨
def map_embed(gu: str, service_cd: str, topk: int = 5):
    # 1) 기존 추천 결과 가져오기 (recommend_map 내부 로직 재사용해도 됨)
    data = recommend_map(gu=gu, service_cd=service_cd, topk=topk)
    items = data.get("items", [])
    out = []
    for r in items:
        x = r.get("x5181")
        y = r.get("y5181")
        if x is None or y is None:
            continue
        lat, lon = xy5181_to_latlon(x, y) # 좌표를 위도/경도로 바꿔줌
        rr = dict(r)
        rr["lat"] = lat
        rr["lon"] = lon
        out.append(rr)
    items_json = json.dumps(out, ensure_ascii=False)

    html = f"""
<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
  <title>OpenScope Map</title>

  <!-- Leaflet -->
  <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/>

  <!-- MarkerCluster -->
  <link rel="stylesheet" href="https://unpkg.com/leaflet.markercluster@1.5.3/dist/MarkerCluster.css"/>
  <link rel="stylesheet" href="https://unpkg.com/leaflet.markercluster@1.5.3/dist/MarkerCluster.Default.css"/>

  <style>
    html, body {{ height: 100%; margin: 0; }}
    .wrap {{
      display: grid;
      grid-template-columns: 1fr 360px;
      height: 100vh;
      background: #0b0c10;
    }}
    #map {{ height: 100%; width: 100%; }}
    .panel {{
      height: 100%;
      overflow: auto;
      background: #0f1117;
      border-left: 1px solid rgba(255,255,255,0.08);
      padding: 14px;
      color: #e6e6e6;
      font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI;
    }}
    .panel h3 {{ margin: 6px 0 10px; font-size: 16px; }}
    .muted {{ color: rgba(255,255,255,0.65); font-size: 12px; }}

    /* 추천 상권(빨간 원) 라벨: 줄바꿈/세로 깨짐 방지 */
    .area-tip {{
      white-space: nowrap !important;
      font-size: 12px;
      padding: 4px 8px;
      border-radius: 999px;
      background: rgba(255, 74, 74, 0.14);
      color: #ffb3b3;
      border: 1px solid rgba(255, 74, 74, 0.35);
      box-shadow: 0 6px 18px rgba(0,0,0,0.25);
    }}

    /* POI는 마우스오버 텍스트 최소화(세로 텍스트 원인 제거) */
    .poi-dot {{
      width: 10px; height: 10px;
      border-radius: 999px;
      background: #4aa3ff;
      border: 2px solid rgba(255,255,255,0.85);
      box-shadow: 0 4px 10px rgba(0,0,0,0.25);
    }}

    /* 팝업 카드 */
    .popup-card {{
      min-width: 220px;
      max-width: 280px;
      font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI;
    }}
    .popup-title {{ font-weight: 700; margin: 0 0 6px; font-size: 14px; }}
    .popup-row {{ margin: 2px 0; font-size: 12px; color: #2a2a2a; }}
    .popup-row b {{ color: #111; }}
    .popup-link a {{ color: #1a73e8; text-decoration: none; }}

    /* 패널 카드 */
    .card {{
      background: rgba(255,255,255,0.04);
      border: 1px solid rgba(255,255,255,0.08);
      border-radius: 14px;
      padding: 10px 10px;
      margin: 10px 0;
    }}
    .card .name {{ font-weight: 700; font-size: 13px; margin-bottom: 4px; }}
    .card .sub {{ font-size: 12px; color: rgba(255,255,255,0.7); line-height: 1.35; }}
    .badge {{
      display: inline-block;
      font-size: 11px;
      padding: 2px 8px;
      border-radius: 999px;
      border: 1px solid rgba(255,255,255,0.12);
      color: rgba(255,255,255,0.8);
      margin-top: 6px;
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <div id="map"></div>
    <div class="panel">
      <h3>선택한 추천지</h3>
      <div id="sel" class="muted">지도에서 빨간 원을 클릭하면 상세/주변 상호가 표시됩니다.</div>
      <div style="height:12px"></div>
      <h3>주변 상호</h3>
      <div id="poi" class="muted">아직 선택된 추천지가 없습니다.</div>
    </div>
  </div>

  <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
  <script src="https://unpkg.com/leaflet.markercluster@1.5.3/dist/leaflet.markercluster.js"></script>

  <script>
    const items = {items_json};

    // ✅ 예쁜 타일(둘 중 하나 선택)
    const tilesVoyager = "https://{{s}}.basemaps.cartocdn.com/rastertiles/voyager/{{z}}/{{x}}/{{y}}{{r}}.png";
    const tilesPositron = "https://{{s}}.basemaps.cartocdn.com/light_all/{{z}}/{{x}}/{{y}}{{r}}.png";

    const map = L.map('map', {{
      zoomControl: true,
      preferCanvas: true
    }});

    // 타일 적용
    L.tileLayer(tilesVoyager, {{
      maxZoom: 20,
      attribution: "&copy; OpenStreetMap &copy; CARTO"
    }}).addTo(map);

    // 초기 중심
    if (items.length) {{
      map.setView([items[0].lat, items[0].lon], 14);
    }} else {{
      map.setView([37.5665, 126.9780], 13);
    }}

    // POI 클러스터 레이어(파란 점)
    const poiCluster = L.markerClusterGroup({{
      showCoverageOnHover: false,
      spiderfyOnMaxZoom: true,
      chunkedLoading: true,
      chunkInterval: 120
    }});
    map.addLayer(poiCluster);

    function poiIcon() {{
      return L.divIcon({{
        className: "",
        html: '<div class="poi-dot"></div>',
        iconSize: [14, 14],
        iconAnchor: [7, 7]
      }});
    }}

    function popupHTML(p) {{
      const addr = p.address || "-";
      const cat  = p.category || "-";
      const dist = (p.dist_m ?? "-");
      const url  = p.place_url || "";
      return `
        <div class="popup-card">
          <div class="popup-title">${{p.name || "-"}}</div>
          <div class="popup-row"><b>분류</b>: ${{cat}}</div>
          <div class="popup-row"><b>거리</b>: ${{dist}}m</div>
          <div class="popup-row"><b>주소</b>: ${{addr}}</div>
          ${{url ? `<div class="popup-row popup-link"><a href="${{url}}" target="_blank">카카오 장소 열기</a></div>` : ""}}
        </div>
      `;
    }}

    function setPanelSelected(a) {{
      const el = document.getElementById("sel");
      el.innerHTML = `
        <div class="card">
          <div class="name">${{a.area_nm || "(구역명 없음)"}}</div>
          <div class="sub">${{a.gu_nm || ""}} ${{a.dong_nm || ""}}</div>
          <div class="sub">업종: ${{a.service_nm || ""}}</div>
          <div class="badge">total_score: ${{a.total_score ?? "-"}}</div>
        </div>
      `;
    }}

    function setPanelPOI(list) {{
      const el = document.getElementById("poi");
      if (!list || !list.length) {{
        el.innerHTML = `<div class="muted">주변 상호가 없습니다.</div>`;
        return;
      }}
      el.innerHTML = list.map(p => `
        <div class="card">
          <div class="name">${{p.name || "-"}}</div>
          <div class="sub">${{p.category || "-"}}</div>
          <div class="sub">${{p.address || "-"}}</div>
          <div class="badge">${{p.dist_m ?? "-"}}m</div>
        </div>
      `).join("");
    }}

    async function fetchPOI(lat, lon) {{
      const el = document.getElementById("poi");
      el.innerHTML = `<div class="muted">불러오는 중...</div>`;
      const qs = new URLSearchParams({{lat, lon, radius_m: 700, limit: 35}});
      const url = `/poi/kakao_nearby?${{qs.toString()}}`;
      const res = await fetch(url);
      if (!res.ok) {{
        el.innerHTML = `<div class="muted">POI 호출 실패: ${{res.status}}</div>`;
        return [];
      }}
      const data = await res.json();
      return data.items || [];
    }}

    // 추천 상권(빨간 원) 찍기
    let activeCircle = null;

    items.forEach(a => {{
      const circle = L.circleMarker([a.lat, a.lon], {{
        radius: 12,
        color: "#ff4a4a",
        weight: 2,
        fillColor: "#ff4a4a",
        fillOpacity: 0.20
      }});

      // ✅ 세로 글자 방지: tooltip을 no-wrap class로
      circle.bindTooltip(a.area_nm || "추천지", {{
        permanent: false,
        direction: "top",
        className: "area-tip",
        opacity: 0.95
      }});

      circle.on("click", async () => {{
        // 강조 표시
        if (activeCircle) activeCircle.setStyle({{fillOpacity: 0.20, radius: 12}});
        circle.setStyle({{fillOpacity: 0.35, radius: 16}});
        activeCircle = circle;

        // 부드러운 확대
        map.flyTo([a.lat, a.lon], 16, {{duration: 0.6}});

        // 패널 갱신
        setPanelSelected(a);

        // POI 요청
        const pois = await fetchPOI(a.lat, a.lon);

        // 지도에 POI 마커 갱신(클러스터)
        poiCluster.clearLayers();
        pois.forEach(p => {{
          const m = L.marker([p.lat, p.lon], {{ icon: poiIcon() }});
          m.bindPopup(popupHTML(p), {{ maxWidth: 320 }});
          poiCluster.addLayer(m);
        }});

        // 패널 POI 카드
        setPanelPOI(pois);
      }});

      circle.addTo(map);
    }});
  </script>
</body>
</html>
"""
    return HTMLResponse(html)

    

@app.get("/health")
def health():
    return {"ok" : True}
#중복을 제거한 업종 코드와 이름을 가져오기
@app.get("/services")
def services(limit: int= 3000):
    """
    업종 목록(코드/이름) 반환
    """
    q = text("""
        SELECT DISTINCT service_cd, service_nm
        FROM gold_latest
        WHERE service_cd IS NOT NULL AND service_nm IS NOT NULL
        ORDER BY service_nm
        LIMIT :limit             
    """)
    with engine.connect() as conn:
        rows = conn.execute(q, {"limit" : limit}).mappings().all()
    return {"count" : len(rows), "items" : rows}
from fastapi import Query
from sqlalchemy import text
# 사용자가 커피, 미용처럼 검색했을 때 해당 업종을 찾아줌, 부분일치 검색
@app.get("/services/search")
def services_search(
    q: str = Query(..., description="업종명 검색어 (예: 커피, 음료, 미용)"),
    limit: int = Query(50, ge=1, le=5000),
):
    q = (q or "").strip()
    if not q:
        return {"count": 0, "items": []}

    stmt = text("""
        SELECT DISTINCT service_cd, service_nm
        FROM gold_latest
        WHERE service_cd IS NOT NULL
          AND service_nm IS NOT NULL
          AND service_nm ILIKE :pat
        ORDER BY service_nm
        LIMIT :limit
    """)

    with engine.connect() as conn:
        rows = conn.execute(stmt, {"pat": f"%{q}%", "limit": limit}).mappings().all()

    return {"count": len(rows), "items": rows}

tr_5181_to_wgs84 = Transformer.from_crs("EPSG:5181", "EPSG:4326", always_xy=True)

def xy5181_to_latlon(x, y):
    lon, lat = tr_5181_to_wgs84.transform(float(x), float(y))
    return lat, lon
#점포수, 폐업률, 매출, 역세권 정보 등을 담아서 지표를 만들어서 top5만 추천해줌
@app.get("/recommend")
def recommend(
    gu:str = Query(..., description="예: 마포구"),
    service_nm : Optional[str] = Query(None, description="예: 커피-음료점"),
    service_cd : Optional[str] = Query(None, description="예: CS100001 (데이터에 맞게)"),
    topk: int = Query(5, ge=1, le=20),
):
    """
    특정 구 + 특정 업종에서 상위 상권 추천
    """
    if not service_nm and not service_cd:
        return {"error" : "service_nm 또는 service_cd 중 하나는 필수입니다."}
    
    where_service = "s.service_nm = :service_nm" if service_nm else "s.service_cd = :service_cd"
    q = text(f"""
        SELECT
             s.area_cd, s.area_nm, s.gu_nm, s.dong_nm,
             s.service_cd, s.service_nm,
             s.total_score,

             -- 근거 숫자
             s.store_cnt, s.close_rate, s.op_month_avg, s.sales_amt,
             s.nearest_station_nm, s.nearest_station_dist_m,
             s.stations_within_500m, s.busstops_within_500m,
             s.near_station_total_avg_2025,
             a.x AS x5181, a.y AS y5181

        FROM score_area_service s
        JOIN commercial_area a ON a.area_cd = s.area_cd
        WHERE s.gu_nm = :gu
             AND {where_service}
        ORDER BY s.total_score DESC
        LIMIT :topk
        """)
    
    params = {"gu" : gu, "topk" : topk}
    if service_nm:
        params["service_nm"] = service_nm
    else:
        params["service_cd"] = service_cd
    with engine.connect() as conn:
        rows = conn.execute(q, params).mappings().all()
    items = []
    for r in rows:
        rr = dict(r)
        try:
            lon, lat = tr_5181_to_wgs84.transform(float(rr["x5181"]), float(rr["y5181"]))
            rr["lon"] = lon
            rr["lat"] = lat
        except:
            rr["lon"] = None
            rr["lat"] = None
        items.append(rr)
    return {"gu" : gu, "service_nm" : service_nm, "service_cd" : service_cd, "topk" : topk, "items" : items}
def _to_float(x):
    if x is None:
        return None
    try:
        if isinstance(x, str):
            x = x.replace(",", "").strip()
        v = float(x)
        if math.isnan(v):
            return None
        return v
    except:
        return None
def fmt_int(x):
    v = _to_float(x)
    if v is None:
        return "N/A"
    return f"{int(round(v)):,}"
def fmt_float(x, nd=2):
    v = _to_float(x)
    if v is None:
        return None
    return round(v, nd)
def fmt_pct(x):
    v = fmt_float(x, 2)
    return f"{v}%" if v is not None else "N/A"
@app.get("/recommend_explain")
def recommend_explain(
    gu: str = Query(...),
    service_nm : Optional[str] = Query(None),
    service_cd : Optional[str] = Query(None),
    topk: int = Query(5, ge=1, le=20),
):
    if not service_nm and not service_cd:
        return {"error" : "service_nm또는 service_cd 중 하나는 필수입니다."}
    
    where_service = "s.service_nm = :service_nm" if service_nm else "s.service_cd = :service_cd"
    q = text(f"""
        SELECT
             s.area_cd, s.area_nm, s.gu_nm, s.dong_nm,
             s.service_cd, s.service_nm,
             s.total_score,
             s.store_cnt, s.close_rate, s.op_month_avg, s.sales_amt,
             s.nearest_station_nm, s.nearest_station_dist_m,
             s.stations_within_500m, s.busstops_within_500m,
             s.near_station_total_avg_2025
        FROM score_area_service s
        WHERE s.gu_nm = :gu
            AND {where_service}
        ORDER BY s.total_score DESC
        LIMIT :topk
    """)
    params = {"gu" : gu, "topk" : topk}
    if service_nm:
        params["service_nm"] = service_nm
    else:
        params["service_cd"] = service_cd
    with engine.connect() as conn:
        rows = conn.execute(q, params).mappings().all()

    if not rows:
        return {"gu" : gu, "service_nm" : service_nm, "service_cd" : service_cd, "items" : [], "explain" : "조건에 맞는 데이터가 없습니다. (구/업종명을 다시 확인하세요.)"}
    best = rows[0]
    explain = (
        f"**추천 1순위: {best['area_nm']} ({best.get('dong_nm','')})**\n\n"
        f"- 총점: {fmt_float(best['total_score'], 3)}\n"
        f"- 경쟁 강도(점포수): {fmt_int(best['store_cnt'])}개 (동일 업종)\n"
        f"- 생존 위험(폐업률): {fmt_pct(best['close_rate'])}\n"
        f"- 수요(추정매출): {fmt_int(best['sales_amt'])}\n"
        f"- 역세권: {best.get('nearest_station_nm','N/A')}까지 {fmt_int(best.get('nearest_station_dist_m'))}m\n"
        f"- 대중교통: 500m 내 지하철 {fmt_int(best.get('stations_within_500m'))}개 / 버스 {fmt_int(best.get('busstops_within_500m'))}개\n"
        f"- 지하철 승하차(2025 평균): {fmt_int(best.get('near_station_total_avg_2025'))}\n\n"
        f"**해석**: 경쟁이 과도하지 않으면서(점포수), 폐업률이 상대적으로 낮고(생존), 수요 지표(매출)와 역세권/승하차가 뒷받침되는 상권입니다."
    )
    return {
        "gu" : gu,
        "service_nm" : service_nm,
        "service_cd" : service_cd,
        "topk" : topk,
        "items" : rows,
        "explain" : explain
    }
#특정 상권 + 업종의 상세 데이터를 조회 
@app.get("/area_detail")

def area_detail(area_cd: str, service_cd: str):
    """
    특정 상권 + 업종의 상세 근거
    """
    q = text("""
       SELECT *
       FROM score_area_service
       WHERE area_cd = :area_cd AND service_cd = :service_cd
       LIMIT 1       
    """)
    with engine.connect() as conn:
        row = conn.execute(q, {"area_cd" : area_cd, "service_cd": service_cd}).mappings().first()
    return {"item" : row}

@app.get("/gus")
def gus(limit: int = 100):
    q = text("""
        SELECT DISTINCT gu_nm
        FROM gold_latest
        WHERE gu_nm IS NOT NULL
        ORDER BY gu_nm
        LIMIT :limit
    """)
    with engine.connect() as conn:
        rows = conn.execute(q, {"limit": limit}).scalars().all()
    return {"count": len(rows), "items": rows}

@app.get("/services_search")
def services_search(keyword: str, limit: int = 200):
    """
    업종명 부분검색 (예: keyword=음료)
    """
    q = text("""
        SELECT DISTINCT service_cd, service_nm
        FROM gold_latest
        WHERE service_nm ILIKE :kw
        ORDER BY service_nm
        LIMIT :limit
    """)
    with engine.connect() as conn:
        rows = conn.execute(q, {"kw": f"%{keyword}%", "limit": limit}).mappings().all()
    return {"count": len(rows), "items": rows}

#유동이눅가 많은 상권 순위
@app.get("/top_flow")
def top_flow(
    gu: Optional[str] = Query(None, description="예: 마포구 (없으면 서울 전체)"),
    topk: int = Query(10, ge=1, le=50),
):
    """
    유동인구(total_flow)가 큰 상권 TOP
    """
    where = "WHERE gu_nm = :gu" if gu else ""
    q = text(f"""
        SELECT area_cd, area_nm, gu_nm, dong_nm, total_flow, t_11_14_flow, t_17_21_flow,
               near_station_total_avg_2025, nearest_station_nm, nearest_station_dist_m
        FROM area_latest
        {where}
        ORDER BY total_flow DESC NULLS LAST
        LIMIT :topk
    """)
    params = {"topk": topk}
    if gu:
        params["gu"] = gu

    with engine.connect() as conn:
        rows = conn.execute(q, params).mappings().all()
    return {"gu": gu, "topk": topk, "items": rows}
#폐업률이 낮은 거 
@app.get("/lowest_close_rate")
def lowest_close_rate(
    gu: Optional[str] = Query(None, description="예: 마포구 (없으면 서울 전체)"),
    min_store: int = Query(50, ge=0, description="너무 작은 상권(점포 적음) 제외용"),
    topk: int = Query(10, ge=1, le=50),
):
    """
    폐업률(가중, close_rate_weighted)이 낮은 상권 TOP
    """
    where = "WHERE store_cnt_all >= :min_store"
    if gu:
        where += " AND gu_nm = :gu"

    q = text(f"""
        SELECT area_cd, area_nm, gu_nm, dong_nm,
               store_cnt_all, close_cnt_all, close_rate_weighted,
               total_flow, near_station_total_avg_2025
        FROM area_latest
        {where}
        ORDER BY close_rate_weighted ASC NULLS LAST
        LIMIT :topk
    """)
    params = {"topk": topk, "min_store": min_store}
    if gu:
        params["gu"] = gu

    with engine.connect() as conn:
        rows = conn.execute(q, params).mappings().all()
    return {"gu": gu, "min_store": min_store, "topk": topk, "items": rows}
#개업률이 높은 거 
@app.get("/top_open_rate")
def top_open_rate(
    gu: Optional[str] = Query(None),
    min_store: int = Query(50, ge=0),
    topk: int = Query(10, ge=1, le=50),
):
    """
    개업률(가중, open_rate_weighted)이 높은 상권 TOP (트렌디/성장 느낌)
    """
    where = "WHERE store_cnt_all >= :min_store"
    if gu:
        where += " AND gu_nm = :gu"

    q = text(f"""
        SELECT area_cd, area_nm, gu_nm, dong_nm,
               store_cnt_all, open_cnt_all, open_rate_weighted,
               total_flow, near_station_total_avg_2025
        FROM area_latest
        {where}
        ORDER BY open_rate_weighted DESC NULLS LAST
        LIMIT :topk
    """)
    params = {"topk": topk, "min_store": min_store}
    if gu:
        params["gu"] = gu

    with engine.connect() as conn:
        rows = conn.execute(q, params).mappings().all()
    return {"gu": gu, "min_store": min_store, "topk": topk, "items": rows}
def _minmax(x, lo, hi):
    if x is None:
        return 0.0
    if hi - lo == 0:
        return 0.0
    return float((x -lo) / (hi - lo))
#유리한 업종 추천
@app.get("/best_services")
def best_services(
    gu: str = Query(..., description="예: 마포구"),
    persona: str = Query("default", description = "default | 직장인 | 1인"),
    topk: int = Query(5, ge=1, le=20),
    area_topn: int = Query(5, ge=1, le=20),
):
    """
    업종 미정 사용자에게: '이 구에서 유리한 업종 후보 TOPk' 추천
    - score_area_service(이미 만들어둔 total_score)를 업종별로 집계해서 랭킹
    """
    sql = text("""
        WITH ranked AS (
            SELECT
                s.*,
                ROW_NUMBER() OVER (PARTITION BY s.service_cd ORDER BY s.total_score DESC) AS rn
            FROM score_area_service s
            WHERE s.gu_nm = :gu
        ),
        agg AS (
            SELECT
                service_cd,
                service_nm,
                MAX(total_score) AS best_score,
                AVG(total_score) FILTER (WHERE rn <= :area_topn) AS topn_avg_score,
                AVG(close_rate) FILTER (WHERE rn <= :area_topn) AS topn_avg_close,
                AVG(store_cnt)  FILTER (WHERE rn <= :area_topn) AS topn_avg_store,
                AVG(sales_amt)  FILTER (WHERE rn <= :area_topn) AS topn_avg_sales,
                AVG(near_station_total_avg_2025) FILTER (WHERE rn <= :area_topn) AS topn_avg_station
            FROM ranked
            GROUP BY service_cd, service_nm
        )
        SELECT *
        FROM agg
        WHERE best_score IS NOT NULL
        ORDER BY best_score DESC
        LIMIT 200
    """)
    with engine.connect() as conn:
        rows = conn.execute(sql, {"gu": gu, "area_topn": area_topn}).mappings().all()

    if not rows:
        return {"gu": gu, "persona": persona, "items": []}

    # --- persona별 가중치(간단 MVP) ---
    # 직장인: 역/승하차 비중↑, 1인: 경쟁(점포수) 페널티↑(보수적으로)
    if persona == "직장인":
        w = dict(score=0.45, sales=0.25, station=0.25, close=0.15, store=0.10)
    elif persona == "1인":
        w = dict(score=0.50, sales=0.25, station=0.15, close=0.20, store=0.20)
    else:
        w = dict(score=0.50, sales=0.25, station=0.20, close=0.15, store=0.15)

    # min-max 정규화 범위
    keys = ["topn_avg_score","topn_avg_sales","topn_avg_station","topn_avg_close","topn_avg_store"]
    mins = {k: min([r[k] for r in rows if r[k] is not None], default=0) for k in keys}
    maxs = {k: max([r[k] for r in rows if r[k] is not None], default=1) for k in keys}

    scored = []
    for r in rows:
        s_score   = _minmax(r["topn_avg_score"], mins["topn_avg_score"], maxs["topn_avg_score"])
        s_sales   = _minmax(r["topn_avg_sales"], mins["topn_avg_sales"], maxs["topn_avg_sales"])
        s_station = _minmax(r["topn_avg_station"], mins["topn_avg_station"], maxs["topn_avg_station"])
        s_close   = _minmax(r["topn_avg_close"], mins["topn_avg_close"], maxs["topn_avg_close"])
        s_store   = _minmax(r["topn_avg_store"], mins["topn_avg_store"], maxs["topn_avg_store"])

        final = (w["score"]*s_score + w["sales"]*s_sales + w["station"]*s_station) - (w["close"]*s_close + w["store"]*s_store)
        rr = dict(r)
        rr["final_score"] = float(final)
        scored.append(rr)

    scored.sort(key=lambda x: x["final_score"], reverse=True)
    return {"gu": gu, "persona": persona, "topk": topk, "items": scored[:topk]}

def _fmt(v, suffix=""):
    if v is None:
        return "-"
    try:
        return f"{v:,.0f}{suffix}" if isinstance(v, (int,float)) else str(v)
    except:
        return str(v)

def _explain_top1(row: dict) -> str:
    # N/A 없애고, 있는 값만 깔끔하게
    lines = []
    lines.append(f"**추천 1순위: {row.get('area_nm','-')} ({row.get('dong_nm','-')})**")
    lines.append(f"- 총점: {row.get('total_score','-'):.3f}" if isinstance(row.get("total_score"), (float,int)) else f"- 총점: {row.get('total_score','-')}")
    lines.append(f"- 경쟁(동일업종 점포수): {_fmt(row.get('store_cnt'), '개')}")
    lines.append(f"- 생존 리스크(폐업률): {_fmt(row.get('close_rate'), '%')}")
    lines.append(f"- 수요(추정매출): {_fmt(row.get('sales_amt'), '원')}")
    lines.append(f"- 역세권: {row.get('nearest_station_nm','-')} / {_fmt(row.get('nearest_station_dist_m'), 'm')}")
    lines.append(f"- 대중교통: 500m 내 지하철 {_fmt(row.get('stations_within_500m'), '개')} / 버스 {_fmt(row.get('busstops_within_500m'), '개')}")
    lines.append(f"- 지하철 승하차(2025 평균): {_fmt(row.get('near_station_total_avg_2025'))}")
    lines.append("")
    lines.append("**해석**: 유동/역세권/매출(수요) 대비 폐업률과 경쟁 강도가 과도하지 않아, 초반 입지 리스크가 비교적 낮은 후보입니다.")
    return "\n".join(lines)

@app.get("/recommend_map")
def recommend_map(
    gu: str = Query(..., description="예: 마포구"),
    service_nm: Optional[str] = Query(None),
    service_cd: Optional[str] = Query(None),
    topk: int = Query(5, ge=1, le=20),
):
    if not service_nm and not service_cd:
        return {"error": "service_nm 또는 service_cd 중 하나는 필수입니다."}

    where_service = "s.service_nm = :service_nm" if service_nm else "s.service_cd = :service_cd"

    q = text(f"""
        SELECT
            s.area_cd, s.area_nm, s.gu_nm, s.dong_nm,
            s.service_cd, s.service_nm,
            s.total_score,
            s.store_cnt, s.close_rate, s.op_month_avg, s.sales_amt,
            s.nearest_station_nm, s.nearest_station_dist_m,
            s.stations_within_500m, s.busstops_within_500m,
            s.near_station_total_avg_2025,
            a.x AS x5181, a.y AS y5181, a.area_m2
        FROM score_area_service s
        JOIN commercial_area a ON a.area_cd = s.area_cd
        WHERE s.gu_nm = :gu
          AND {where_service}
        ORDER BY s.total_score DESC
        LIMIT :topk
    """)

    params = {"gu": gu, "topk": topk}
    if service_nm:
        params["service_nm"] = service_nm
    else:
        params["service_cd"] = service_cd

    with engine.connect() as conn:
        rows = conn.execute(q, params).mappings().all()

    explain = _explain_top1(rows[0]) if rows else "추천 결과가 없습니다."
    return {"gu": gu, "service_nm": service_nm, "service_cd": service_cd, "topk": topk, "items": rows, "explain": explain}

@app.get("/insight/top_flow")
def top_flow(gu: Optional[str] = None, topk: int = Query(10, ge=1, le=50)):
    """
    유동(행정동 total_flow)이 큰 상권 TOP
    gold_latest가 area*service row라 유동 중복이 있을 수 있어서 area_cd로 집계
    """
    sql = text("""
        SELECT
            area_cd, area_nm, gu_nm, dong_nm,
            MAX(total_flow) AS total_flow
        FROM gold_latest
        WHERE (:gu IS NULL OR gu_nm = :gu)
          AND total_flow IS NOT NULL
        GROUP BY area_cd, area_nm, gu_nm, dong_nm
        ORDER BY total_flow DESC
        LIMIT :topk
    """)
    with engine.connect() as conn:
        rows = conn.execute(sql, {"gu" : gu, "topk" : topk}).mappings().all()
    return {"gu" : gu, "topk" : topk, "items" : rows}
#가중 평균 폐업률, 점포수를 곱해서 가중치를 둠
@app.get("/insight/lowest_close")
def lowest_close(
    gu: Optional[str] = None,
    topk: int = Query(10, ge=1, le=50),
):
    """
    (업종 미정 기준) 상권별 '가중평균 폐업률'이 낮은 TOP
    - store_cnt로 가중(점포가 거의 없는 업종의 극단값을 완화)
    """
    sql = text("""
        SELECT
            area_cd, area_nm, gu_nm, dong_nm,
            CASE 
              WHEN SUM(store_cnt) > 0 THEN SUM(close_rate * store_cnt) / SUM(store_cnt)
              ELSE NULL
            END AS w_close_rate,
            SUM(store_cnt) AS total_store_cnt
        FROM gold_latest
        WHERE (:gu IS NULL OR gu_nm = :gu)
          AND close_rate IS NOT NULL
          AND store_cnt IS NOT NULL
        GROUP BY area_cd, area_nm, gu_nm, dong_nm
        HAVING SUM(store_cnt) > 0
        ORDER BY w_close_rate ASC
        LIMIT :topk
    """)
    with engine.connect() as conn:
        rows = conn.execute(sql, {"gu" : gu, "topk" : topk}).mappings().all()
    return {"gu" : gu, "topk" : topk, "items" : rows}
#실제 주변에 있는 가게들을 찾아줌
@app.get("/poi/nearby")
def poi_nearby(
    lat: float=Query(...),
    lon:float=Query(...),
    radius_m: int = Query(500, ge=50, le=3000),
    limit:int = Query(30, ge=1, le=200),
    q:Optional[str] = Query(None, description="상호/업종 키워드 필터(예: 커피, 메가, 컴포즈)")
):
    x0, y0 = WGS84_TO_5181.transform(lon, lat)
    x_min, x_max = x0 - radius_m, x0 + radius_m
    y_min, y_max = y0- radius_m, y0 + radius_m

    kw = None
    if q:
        kw = f"%{q.strip()}%"
    stmt = text("""
       SELECT
            store_id, store_nm, cat_l_nm, cat_m_nm,
            lat, lon
            SQRT(POWER(x5181 - :x0, 2) + POWER(y5181 - :y0, 2)) AS dist_m
        FROM store_poi_seoul
        WHERE x5181 BETWEEN :x_min AND :x_max
            AND y5181 BETWEEN :y_min AND y_max
            AND (:kw IS NULL OR store_nm ILIKE :kw OR cat_m_nm ILIKE :kw OR cat_l_nm ILIKE :kw)
        ORDER BY dist_m ASC
        LIMIT :limit        
    """)
    with engine.connect() as conn:
        rows = conn.execute(stmt, {
            "x0" : x0, "y0" : y0,
            "x_min" : x_min, "x_max" : x_max,
            "y_min" : y_min, "y_max" : y_max,
            "kw" : kw,
            "limit" : limit
        }).mappings().all()
    return {"count" : len(rows), "items" : rows}

def _kakao_rest_key():
    return (os.getenv("KAKAO_REST_KEY") or "").strip().strip('"').strip("'")
#카카오맵 API를 직접 호출하여 특정 위도/경도 주변의 다양한 
#편의시설 정보를 실시간으로 가져오는 함수
@app.get("/poi/kakao_nearby")
def kakao_nearby(
    lat: float = Query(...),
    lon: float = Query(...),
    radius_m: int = Query(700, ge=50, le=20000),
    limit: int = Query(30, ge=1, le=45),
):
    key = _kakao_rest_key()
    if not key:
        raise HTTPException(status_code=500, detail="KAKAO_REST_KEY가 설정되지 않았습니다.")
# 검색하고 싶은 업종 코드들입니다. (카카오맵 API 문서 기준)
    # CE7: 카페, FD6: 음식점, CS2: 편의점, MT1: 대형마트, CT1: 문화시설, ...
    headers = {"Authorization": f"KakaoAK {key}"}
    category_codes = ["CE7", "FD6", "CS2", "MT1", "CT1", "AT4", "AD5", "SW8", "MT1", "CT1", "AT4", "BK9", "HP8", "PM9"]  # 카페/음식/편의/마트/문화/관광

    results = []
    seen = set()
    per_cat = max(3, min(10, limit // len(category_codes) + 2))

    for code in category_codes:
        #카테고리로 장소 검색
        url = "https://dapi.kakao.com/v2/local/search/category.json"
        params = {
            "category_group_code": code,
            "x": lon, "y": lat,
            "radius": radius_m,
            "size": per_cat,
            "sort": "distance",
        }
        r = requests.get(url, headers=headers, params=params, timeout=10)
        if r.status_code != 200:
            continue

        for d in r.json().get("documents", []):
            pid = d.get("id")
            if not pid or pid in seen:
                continue
            seen.add(pid)
            #상호명, 카테고리 전체 이름, 도로명 주소 등등 넣어주기 
            results.append({
                "id": pid,
                "name": d.get("place_name"),
                "category": d.get("category_name"),
                "address": d.get("road_address_name") or d.get("address_name"),
                "lat": float(d.get("y")),
                "lon": float(d.get("x")),
                "dist_m": int(float(d.get("distance") or 0)),
                "place_url": d.get("place_url"),
            })

    results.sort(key=lambda x: x["dist_m"])
    return {"count": min(len(results), limit), "items": results[:limit]}