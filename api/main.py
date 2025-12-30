import os
from typing import Optional
import math
from dotenv import load_dotenv
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import create_engine, text
from fastapi import HTTPException
from pyproj import Transformer
from fastapi.responses import HTMLResponse
import requests

WGS84_TO_5181 = Transformer.from_crs("EPSG:4326", "EPSG:5181", always_xy=True)

load_dotenv()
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
def map_embed(gu: str, service_cd: str, topk: int = 5):
    # 1) 기존 추천 결과 가져오기 (recommend_map 내부 로직 재사용해도 됨)
    data = recommend_map(gu=gu, service_cd=service_cd, topk=topk)
    items = data.get("items", [])

    # 2) EPSG:5181 -> WGS84 변환 (x5181,y5181 -> lon,lat)
    tr = Transformer.from_crs("EPSG:5181", "EPSG:4326", always_xy=True)
    for it in items:
        try:
            lon, lat = tr.transform(float(it["x5181"]), float(it["y5181"]))
            it["lon"] = lon
            it["lat"] = lat
        except:
            it["lon"], it["lat"] = None, None

    kakao_key = (os.getenv("KAKAO_JS_KEY", "") or "").strip()
    if not kakao_key:
        return HTMLResponse("<h3>KAKAO_JS_KEY가 없습니다.</h3>", status_code=500)

    js_items = json.dumps(items, ensure_ascii=False)

    html = f"""
<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <meta name="referrer" content="origin" />
  <style>
    body {{ margin:0; font-family:system-ui; background:#0b0b0b; color:#eee; }}
    .wrap {{ display:flex; gap:16px; padding:12px; height:820px; box-sizing:border-box; }}
    #map {{ flex:2; border-radius:12px; }}
    .panel {{ flex:1; border:1px solid #222; border-radius:12px; padding:12px; overflow:auto; }}
  </style>
</head>
<body>
  <div class="wrap">
    <div id="map"></div>
    <div class="panel">
      <h3 style="margin:0 0 8px;">선택한 구역 상세</h3>
      <div id="detail">빨간 구역(원/폴리곤)을 클릭하면 상세가 표시됩니다.</div>
      <hr style="border-color:#333; margin:12px 0;" />
      <h3 style="margin:0 0 8px;">주변 상호명(POI)</h3>
      <div id="nearby">클릭한 구역 기준 반경 내 상호명을 불러옵니다.</div>
    </div>
  </div>

  <script>
    function __sdkFail() {{
      document.getElementById("map").innerHTML =
        "<div style='padding:16px;background:#222;border-radius:12px;'>SDK load FAIL</div>";
    }}
  </script>

  <script src="https://dapi.kakao.com/v2/maps/sdk.js?appkey={kakao_key}&autoload=false&libraries=services,clusterer,drawing"
          onerror="__sdkFail()"></script>

  <script>
    const items = {js_items};

    function setDetail(item) {{
      document.getElementById("detail").innerHTML = `
        <div><b>${{item.area_nm || item.dong_nm || "구역"}}</b></div>
        <div>total_score: <b>${{item.total_score ?? "-"}}</b></div>
        <div style="margin-top:8px;color:#aaa;">(클릭 시 주변 상호명도 로드)</div>
      `;
    }}

    async function loadNearby(item) {{
      // TODO: 네 백엔드 /nearby 구현 후 연결
      document.getElementById("nearby").innerHTML = "(/nearby 구현 필요)";
    }}

    function initMap() {{
      const valid = items.filter(x => x.lat && x.lon);
      const center = valid.length ? new kakao.maps.LatLng(valid[0].lat, valid[0].lon)
                                  : new kakao.maps.LatLng(37.5665, 126.9780);

      const map = new kakao.maps.Map(document.getElementById("map"), {{
        center, level: 6
      }});
      map.addControl(new kakao.maps.ZoomControl(), kakao.maps.ControlPosition.RIGHT);

      const bounds = new kakao.maps.LatLngBounds();

      valid.forEach(item => {{
        const pos = new kakao.maps.LatLng(item.lat, item.lon);
        bounds.extend(pos);

        const circle = new kakao.maps.Circle({{
          center: pos, radius: 250,
          strokeWeight: 2, strokeColor: '#ff3b30', strokeOpacity: 0.9,
          fillColor: '#ff3b30', fillOpacity: 0.25
        }});
        circle.setMap(map);

        kakao.maps.event.addListener(circle, 'click', () => {{
          setDetail(item);
          loadNearby(item);
          map.panTo(pos);
          map.setLevel(3);
        }});
      }});

      if (valid.length) map.setBounds(bounds);
    }}

    if (window.kakao && window.kakao.maps && window.kakao.maps.load) {{
      window.kakao.maps.load(initMap);
    }} else {{
      __sdkFail();
    }}
  </script>
</body>
</html>
"""
    return HTMLResponse(html)

@app.get("/health")
def health():
    return {"ok" : True}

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

    headers = {"Authorization": f"KakaoAK {key}"}
    category_codes = ["CE7", "FD6", "CS2", "MT1", "CT1", "AT4"]  # 카페/음식/편의/마트/문화/관광

    results = []
    seen = set()
    per_cat = max(5, min(15, limit // len(category_codes) + 2))

    for code in category_codes:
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