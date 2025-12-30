import requests
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
import json
import os
import urllib.parse
import folium
from streamlit_folium import st_folium

st.set_page_config(page_title="OpenScope - 창업 입지 올인원", layout="wide", initial_sidebar_state="collapsed")

#사이드바/토글 버튼 숨기기
st.markdown("""
<style>
[data-testid="stSidebar"] {display:none;}
[data-testid="collapsedControl"] {display:none;}
</style>
""", unsafe_allow_html=True)
# API URL 설정 (환경변수 또는 기본값)
API = os.getenv("API_URL", "http://127.0.0.1:8000").rstrip("/")

# --------------------------------------------------------------------------
# 공통 함수
# --------------------------------------------------------------------------
def to_wgs84(df: pd.DataFrame) -> pd.DataFrame:
    try:
        from pyproj import Transformer
        tr = Transformer.from_crs("EPSG:5181", "EPSG:4326", always_xy=True)
        lon, lat = tr.transform(df["x5181"].astype(float).values, df["y5181"].astype(float).values)
        df["lon"] = lon
        df["lat"] = lat
    except Exception as e:
        pass # 조용히 무시 (좌표 변환 실패 시 지도만 안 나옴)
    return df
import os, json
import streamlit as st
import streamlit.components.v1 as components

def show_map_embed(gu: str, service_cd: str, topk: int = 5, height: int = 820):
    qs = urllib.parse.urlencode({"gu": gu, "service_cd": service_cd, "topk": topk})
    url = f"{API}/map_embed?{qs}"
    components.iframe(url, height=height, scrolling=False)

@st.cache_data(ttl=300)
def get_gus():
    try:
        # 타임아웃을 짧게 주어 서버 꺼짐 확인
        return requests.get(f"{API}/gus", timeout=60).json()["items"]
    except:
        return []

@st.cache_data(ttl=300)
def get_services():
    try:
        return requests.get(f"{API}/services", timeout=3).json()["items"]
    except:
        return []

def call_json(path, params=None):
    try:
        r = requests.get(f"{API}{path}", params=params, timeout=30)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        st.error(f"API 호출 오류: {e}")
        return {}
def fetch_pois_kakao(lat: float, lon: float, radius_m: int = 700, limit: int = 35):
    # 백엔드에 새로 만든 /poi/kakao_nearby 호출
    return call_json("/poi/kakao_nearby", {"lat": lat, "lon": lon, "radius_m": radius_m, "limit": limit}).get("items", [])

def render_reco_map(items, height=820):
    """
    items: /recommend 또는 /recommend_map 의 items (lat/lon 포함 권장)
    - 빨간 원으로 추천지를 찍고
    - 클릭하면 가장 가까운 추천지를 선택 → 확대(zoom up) → 주변 POI 마커 표시
    """
    # lat/lon 없으면 to_wgs84로 보정 시도
    df_items = pd.DataFrame(items)
    if "lat" not in df_items.columns and "x5181" in df_items.columns:
        df_items = to_wgs84(df_items)
        items = df_items.to_dict("records")

    valid = [it for it in items if it.get("lat") is not None and it.get("lon") is not None]
    if not valid:
        st.warning("지도에 표시할 좌표가 없습니다. (backend에서 lat/lon 붙이거나 x5181/y5181을 내려줘야 함)")
        return None

    picked = st.session_state.get("picked_area")
    pois = st.session_state.get("picked_pois", [])

    # 중심/줌
    center = [valid[0]["lat"], valid[0]["lon"]]
    zoom = 13
    if picked:
        center = [picked["lat"], picked["lon"]]
        zoom = 16  # ✅ 클릭하면 확 확대

    m = folium.Map(location=center, zoom_start=zoom, tiles="CartoDB positron")

    # 추천지 빨간 원 + 마커
    for it in valid:
        lat, lon = it["lat"], it["lon"]
        folium.Circle(
            location=[lat, lon],
            radius=250,
            color="#ff3b30",
            weight=2,
            fill=True,
            fill_opacity=0.25
        ).add_to(m)

        folium.Marker(
            location=[lat, lon],
            tooltip=f"{it.get('area_nm','구역')} (클릭하면 확대+상호명)",
            popup=f"{it.get('area_nm','구역')} / score={it.get('total_score','-')}"
        ).add_to(m)

    # 선택된 추천지 주변 상호(POI) 마커
    if picked and pois:
        for p in pois:
            folium.CircleMarker(
                location=[p["lat"], p["lon"]],
                radius=5,
                fill=True,
                fill_opacity=0.9,
                tooltip=p["name"],
                popup=f'{p["name"]}<br>{p.get("category","")}<br>{p.get("address","")}'
            ).add_to(m)

    out = st_folium(m, height=height, width=None)

    # 클릭 감지
    click = out.get("last_clicked") if out else None
    if not click:
        return picked

    clat, clon = click["lat"], click["lng"]

    # 클릭 위치와 가장 가까운 추천지 선택(원 클릭 느낌)
    best = None
    best_d = 1e18
    for it in valid:
        d = (it["lat"] - clat) ** 2 + (it["lon"] - clon) ** 2
        if d < best_d:
            best_d = d
            best = it

    if not best:
        return picked

    # 새로 선택된 경우에만 POI 갱신
    prev = st.session_state.get("picked_area")
    changed = (prev is None) or (prev.get("area_cd") != best.get("area_cd"))

    st.session_state["picked_area"] = best
    if changed:
        st.session_state["picked_pois"] = fetch_pois_kakao(best["lat"], best["lon"], radius_m=700, limit=35)
        st.rerun()

    return best

# --------------------------------------------------------------------------
# UI 구성
# --------------------------------------------------------------------------
st.title("OpenScope - 창업 입지 & AI 코치")

# 백엔드 연결 상태 체크
if not get_gus():
    st.error("⚠️ 백엔드 서버가 응답하지 않습니다. 터미널에서 'uvicorn api.main:app --reload'를 실행했는지 확인하세요.")

#st.tabs. 대신 : 선택 상태가 유지되는 가로탭
page = st.radio(
    label="",
    options=["🚀 빠른 탐색", "📊 상세 리포트", "💡 인사이트", "🤖 AI 창업 코치(Chat)"],
    horizontal=True,
    key="active_page"
)
if page == "🚀 빠른 탐색":
    colL, colR = st.columns([1,2], gap="large")
    with colL:
        gu_list = get_gus()
        gu = st.selectbox("구 선택", gu_list if gu_list else ["데이터 없음"], key="q_gu")
        persona = st.selectbox("타겟/상황", ["default","직장인","1인"], key="q_persona")
        topk = st.slider("업종 후보 개수", 3, 10, 5, key="q_topk")

        if st.button("이 구에서 유리한 업종 후보 뽑기", type="primary", key="btn_best"):
            resp = call_json("/best_services", {"gu": gu, "persona": persona, "topk": topk})
            st.session_state["best_services"] = resp

    with colR:
        resp = st.session_state.get("best_services")
        if not resp:
            st.info("왼쪽에서 구/타겟 선택 후 버튼을 눌러보세요.")
        else:
            st.subheader(f"{resp.get('gu', '')} – 업종 후보 TOP {resp.get('topk', 0)}")
            if "items" in resp:
                df = pd.DataFrame(resp["items"])
                show_cols = ["service_nm","final_score","best_score","topn_avg_score","topn_avg_close"]
                st.dataframe(df[show_cols], use_container_width=True)

                pick = st.selectbox("업종 하나 골라서 상권 추천 보기", df["service_nm"].tolist(), key="pick_service")
                service_cd = df.loc[df["service_nm"]==pick, "service_cd"].iloc[0]

                if st.button("선택 업종으로 추천 상권 TOP5 지도 보기", key="btn_map"):
                    st.session_state["show_map"] = True

                    rec = call_json("/recommend", {"gu": resp["gu"], "service_cd": service_cd, "topk": 5})
                    st.session_state["rec_map"] = rec

    # 선택 초기화
                    st.session_state["picked_area"] = None
                    st.session_state["picked_pois"] = []
                if st.session_state.get("show_map"):
                    rec_map = st.session_state.get("rec_map", {})
                    st.write("DEBUG /recommend 응답 키:", list(rec_map.keys()) if isinstance(rec_map, dict) else type(rec_map))
                    if isinstance(rec_map, dict) and "items" in rec_map and len(rec_map["items"]) > 0:
                        st.write("DEBUG item[0] keys:", list(rec_map["items"][0].keys()))

    # 응답 이상 체크
                    if not isinstance(rec_map, dict) or "items" not in rec_map:
                        st.error(f"/recommend 응답이 이상합니다: {rec_map}")
                    elif not rec_map["items"]:
                        st.warning("추천 결과(items)가 비었습니다. (쿼리 조건/데이터 확인)")
                    else:
                        items = rec_map["items"]
                    picked = render_reco_map(items, height=820)
                    st.markdown("### 선택한 추천지 상세")
                    pa = st.session_state.get("picked_area")
                    if pa:
                        st.write(f"**{pa.get('area_nm','')}** / {pa.get('dong_nm','')}")
                        st.write("total_score:", pa.get("total_score"))

                        st.markdown("### 주변 상호명(카카오 Places REST)")
                        pois = st.session_state.get("picked_pois", [])
                        if pois:
                            st.dataframe(pd.DataFrame(pois)[["name","category","address","dist_m"]], use_container_width=True)
                        else:
                            st.info("아직 주변 상호를 불러오지 못했습니다. (KAKAO_REST_KEY / /poi/kakao_nearby 확인)")
                    else:
                        st.info("지도에서 빨간 원/마커 근처를 클릭하면 확대되고 주변 상호가 표시됩니다.")
# --------------------------------------------------------------------------
# [페이지 2] 상세 리포트 (네 기존 tab2 내용을 그대로 넣어)
# --------------------------------------------------------------------------
elif page == "📊 상세 리포트":
    colL, colR = st.columns([1,2], gap="large")
    with colL:
        gu2 = st.selectbox("구", get_gus(), key="gu2")
        keyword = st.text_input("업종 검색(예: 카페, 치킨)", key="keyword")

        services = get_services()
        if keyword:
            sresp = call_json("/services/search", {"q": keyword, "limit": 50})
            if sresp: services = sresp.get("items", [])

        service_list = [s["service_nm"] for s in services]
        service_nm = st.selectbox("업종 선택", service_list if service_list else ["검색 필요"], key="service_nm")

        service_cd = ""
        if service_list and service_nm != "검색 필요":
            service_cd = [s["service_cd"] for s in services if s["service_nm"]==service_nm][0]

        topk2 = st.slider("추천 상권 개수", 3, 20, 5, key="topk2")

        if st.button("추천 상권 뽑기", type="primary", key="btn2"):
            rec = call_json("/recommend_map", {"gu": gu2, "service_cd": service_cd, "topk": topk2})
            st.session_state["rec2"] = rec

    with colR:
        rec = st.session_state.get("rec2")
        if rec:
            st.markdown(rec.get("explain", ""))
            rdf = pd.DataFrame(rec.get("items", []))
            rdf = to_wgs84(rdf)
            if "lat" in rdf.columns:
                st.map(rdf[["lat","lon"]])
            st.dataframe(rdf, use_container_width=True)
        else:
            st.info("업종을 선택하고 추천 버튼을 누르세요.")

# --------------------------------------------------------------------------
# [페이지 3] 인사이트 (네 기존 tab3 내용을 그대로 넣어)
# --------------------------------------------------------------------------
elif page == "💡 인사이트":
    gu3 = st.selectbox("구(선택)", ["(전체)"] + get_gus(), key="gu3")
    gu_param = None if gu3 == "(전체)" else gu3

    c1, c2 = st.columns(2)
    with c1:
        st.subheader("유동(행정동) TOP")
        if st.button("유동 많은 상권 TOP10", key="btn_flow"):
            r = call_json("/insight/top_flow", {"gu": gu_param, "topk": 10})
            if r: st.dataframe(pd.DataFrame(r.get("items", [])), use_container_width=True)

    with c2:
        st.subheader("폐업률 낮은 TOP")
        if st.button("폐업률 낮은 상권 TOP10", key="btn_close"):
            r = call_json("/insight/lowest_close", {"gu": gu_param, "topk": 10})
            if r: st.dataframe(pd.DataFrame(r.get("items", [])), use_container_width=True)

# --------------------------------------------------------------------------
# [페이지 4] 챗봇 (UI 어색함 + 탭 튐 해결)
# --------------------------------------------------------------------------
else:
    st.subheader("🤖 AI 창업 코치 (RAG + GPT)")
    st.caption("질문 예: '마포구에서 카페 창업하려는데 어디가 좋아? 경쟁 적고 유동 많은 곳 3개 추천해줘'")

    # ✅ 채팅 상태
    if "messages" not in st.session_state:
        st.session_state.messages = []
    if "pending_question" not in st.session_state:
        st.session_state.pending_question = None

    # ✅ 메시지 표시 영역(항상 입력창 위에)
    chat_box = st.container()
    with chat_box:
        for m in st.session_state.messages:
            with st.chat_message(m["role"]):
                st.markdown(m["content"])

    # ✅ 입력창(항상 맨 아래)
    q = st.chat_input("질문을 입력하세요")

    # 1) 사용자가 입력하면: 저장 → pending 세팅 → rerun
    if q:
        st.session_state.messages.append({"role": "user", "content": q})
        st.session_state.pending_question = q
        st.rerun()

    # 2) pending이 있으면: 백엔드 호출 → 답변 저장 → pending 해제 → rerun
    if st.session_state.pending_question:
        pq = st.session_state.pending_question

        with st.chat_message("assistant"):
            with st.spinner("AI가 데이터를 분석하고 문서를 검색중입니다..."):
                try:
                    r = requests.post(f"{API}/chat", json={"question": pq}, timeout=120)
                    if r.status_code == 200:
                        data = r.json()
                        answer = data.get("answer", "응답이 없습니다.")
                        st.markdown(answer)

                        # 후보지 표
                        cands = data.get("candidates")
                        if cands:
                            with st.expander("📊 데이터 근거 (후보지 상세)"):
                                st.dataframe(pd.DataFrame(cands), use_container_width=True)

                        # 참고 문서
                        refs = data.get("rag_refs")
                        if refs:
                            with st.expander("📚 참고 문서 (RAG 검색 결과)"):
                                st.write(refs)

                        st.session_state.messages.append({"role": "assistant", "content": answer})
                    else:
                        err_msg = f"서버 오류 ({r.status_code}): {r.text}"
                        st.error(err_msg)
                        st.session_state.messages.append({"role": "assistant", "content": err_msg})

                except requests.exceptions.ReadTimeout:
                    err_msg = "시간 초과! 백엔드에서 모델 로딩이 너무 오래 걸립니다."
                    st.error(err_msg)
                    st.session_state.messages.append({"role": "assistant", "content": err_msg})
                except Exception as e:
                    err_msg = f"연결 오류: {e}"
                    st.error(err_msg)
                    st.session_state.messages.append({"role": "assistant", "content": err_msg})

        # pending 해제 후 rerun → 방금 답변도 위쪽 히스토리에 깔끔히 정렬됨
        st.session_state.pending_question = None
        st.rerun()
