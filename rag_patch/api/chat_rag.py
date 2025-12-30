"""RAG + DB + LLM orchestration as a FastAPI router.

Usage:
- include this router in api/main.py
- build rag index once: python scripts/build_rag_index.py
"""
import traceback
import os
import re
from typing import Optional, List, Dict, Any

from dotenv import load_dotenv
load_dotenv()

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import text
from openai import OpenAI
from sqlalchemy.engine import Engine

from rag_patch.api.rag_index import RagIndex


router = APIRouter(prefix="", tags=["chat"])
_engine : Optional[Engine] = None
_rag_instance : Optional[RagIndex] = None
def create_chat_router(db_engine: Engine):
    global _engine
    _engine = db_engine
    return router
def get_rag_instance():
    global _rag_instance
    if _rag_instance is None:
        print("Loading RAG Model into memory... (This happens only once)")
        _rag_instance = RagIndex()
    return _rag_instance
class ChatRequest(BaseModel):
    question: str


def _extract_gu(question: str, known_gus: List[str]) -> Optional[str]:
    # 1) direct match (e.g., "마포구")
    for gu in known_gus:
        if gu in question:
            return gu
    # 2) regex fallback
    m = re.search(r"([가-힣]+구)", question)
    if m and m.group(1) in known_gus:
        return m.group(1)
    return None


def _extract_service_kw(question: str) -> str:
    # MVP: simple keyword mapping
    q = question.lower()
    if any(x in q for x in ["카페", "커피", "coffee", "아메리카노"]):
        return "커피"  # '커피'가 포함된 모든 업종 검색 (LIKE %커피%)
    
    if any(x in q for x in ["치킨", "통닭", "닭강정"]):
        return "치킨"
        
    if any(x in q for x in ["술집", "주점", "호프", "맥주", "이자카야"]):
        return "주점" # '호프-주점' 등 검색 유도

    if "편의점" in q:
        return "편의점"
    
    if "한식" in q or "백반" in q:
        return "한식"
    return ""


def _get_known_gus() -> List[str]:
    # [변경 4] 전역 _engine 사용
    if _engine is None:
        raise RuntimeError("DB Engine not initialized. Call create_chat_router first.")
        
    with _engine.begin() as conn:
        rows = conn.execute(text("SELECT DISTINCT gu_nm FROM commercial_area WHERE gu_nm IS NOT NULL ORDER BY gu_nm")).fetchall()
    return [r[0] for r in rows]

def _query_candidates(gu_nm: str, service_kw: str, limit: int = 3) -> List[Dict[str, Any]]:
    # score_area_service view is expected (from your existing pipeline)
    if _engine is None:
        return []
    if not service_kw:
        return []
    like = f"%{service_kw}%"
    sql = text(
        """
        SELECT
          area_cd, area_nm, gu_nm, dong_nm, dong_cd,
          service_cd, service_nm,
          total_score,
          sales_amt,
          store_cnt,
          close_rate,
          stay_avg_all,
          total_flow,
          nearest_station_dist_m,
          stations_within_500m,
          busstops_within_500m
        FROM score_area_service
        WHERE gu_nm = :gu_nm
          AND service_nm ILIKE :svc
        ORDER BY total_score DESC NULLS LAST
        LIMIT :limit;
        """
    )
    with _engine.begin() as conn:
        rows = conn.execute(sql, {"gu_nm": gu_nm, "svc" : like, "limit" : limit}).mappings().all()
    return [dict(r) for r in rows]


def _query_stats(gu_nm: str, service_kw: str) -> Dict[str, Any]:
    if _engine is None or not service_kw: return {}
    like = f"%{service_kw}%"
    sql = text(
        """
        SELECT
          AVG(sales_amt) AS avg_sales_amt,
          AVG(store_cnt) AS avg_store_cnt,
          AVG(close_rate) AS avg_close_rate,
          AVG(stay_avg_all) AS avg_stay_all,
          AVG(total_flow) AS avg_total_flow
        FROM score_area_service
        WHERE gu_nm = :gu_nm
          AND service_nm ILIKE :svc;
        """
    )
    with _engine.begin() as conn:
        row = conn.execute(sql, {"gu_nm": gu_nm, "svc": like}).mappings().first()
    return dict(row) if row else {}

#[추가] 데이터가 없을 때 해당 구의 인기업종을 추천
def _query_popular_services(gu_nm:str, limit:int= 5) -> List[Dict[str, Any]]:
    if _engine is None: return []
    sql = text("""
        SELECT 
            service_nm, 
            AVG(total_score) as avg_score,
            SUM(store_cnt) as total_stores
        FROM score_area_service
        WHERE gu_nm = :gu_nm
        GROUP BY service_nm
        ORDER BY avg_score DESC
        LIMIT :limit
    """)
    with _engine.begin() as conn:
        rows = conn.execute(sql, {"gu_nm" : gu_nm, "limit" : limit}).mappings().all()
    return [dict(r) for r in rows]

def _build_prompt_normal(question: str, gu_nm: str, service_kw: str, candidates: List[Dict], stats: Dict, rag_ctx: str) -> str:
    return f"""
너는 '창업 입지 전문가'다. 사용자의 질문에 대해 데이터와 문서를 바탕으로 분석적으로 답변하라.

[질문] {question}

[CONTEXT: {gu_nm} '{service_kw}' 추천 후보지]
{candidates}

[CONTEXT: 지역 평균 지표]
{stats}

[CONTEXT: 참고 문서(RAG)]
{rag_ctx}

[작성 가이드]
1. **추천 결론**: 가장 추천하는 곳을 한 문장으로 요약.
2. **후보 비교**: 후보지들의 유동인구, 매출, 경쟁강도 등을 표로 비교.
3. **선정 이유**: 왜 이곳이 좋은지 3가지 이상의 구체적 수치(매출, 유동 등)를 들어 설명. 문서 내용이 있다면 [DOC#] 인용.
4. **주의사항(리스크)**: 경쟁이 너무 심하거나 폐업률이 높은 점 등 경고.
5. **추천 액션**: 현장 방문 시 확인해야 할 점.
""".strip()

def _build_prompt_fallback(question: str, gu_nm: str, service_kw: str, popular_services: List[Dict], rag_ctx: str) -> str:
    """
    원하는 데이터가 없을 때, 인기 업종을 역제안하는 프롬프트
    """
    svc_list_str = ", ".join([f"{item['service_nm']}(평점:{item['avg_score']:.2f})" for item in popular_services])
    
    return f"""
너는 친절한 창업 컨설턴트다. 
사용자가 '{gu_nm}'에서 '{service_kw if service_kw else "특정 업종"}'에 대해 물었으나, 현재 우리 데이터베이스에는 해당 업종의 상세 분석 데이터가 부족하다.

대신, '{gu_nm}'에서 현재 **종합 점수가 높은 유망 업종 TOP 5** 데이터를 찾았다.
사용자에게 정중히 사과하고, 이 유망 업종들을 제안해 달라.

[상황]
- 사용자 관심 지역: {gu_nm}
- 사용자 관심 업종: {service_kw} (데이터 없음)
- **추천 가능한 유망 업종**: {svc_list_str}

[CONTEXT: 참고 문서(일반적인 창업 팁)]
{rag_ctx}

[작성 가이드]
1. **현황 안내**: "{service_kw}에 대한 상세 데이터는 확인되지 않지만, 대신 {gu_nm}에서 뜨고 있는 업종을 분석해 드렸습니다." 라고 정중히 시작.
2. **유망 업종 제안**: 위 '추천 가능한 유망 업종' 목록을 바탕으로, 어떤 업종이 점수가 높고 점포수가 많은지 설명.
3. **선택 유도**: "이 중에서 관심 있는 업종을 말씀해 주시면, 상세 입지를 추천해 드릴 수 있습니다."라고 질문 유도.
4. **일반적인 팁**: 참고 문서(RAG) 내용을 바탕으로, 업종 선정 시 고려해야 할 일반적인 팁을 짧게 덧붙임([DOC#] 인용).
""".strip()
# --------------------------------------------------------------------------
# 3. 메인 엔드포인트
# --------------------------------------------------------------------------

@router.post("/chat")
def chat(req: ChatRequest):
    try:
    # 0) env
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            return {"error": "OPENAI_API_KEY is missing"}

    # 1) parse intent
        known_gus = _get_known_gus()
        gu_nm = _extract_gu(req.question, known_gus) or "마포구"  # MVP default
        service_kw = _extract_service_kw(req.question)

    # 2) 데이터 조회
        candidates = []
        stats= {}
        popular_services = []

        if service_kw:
            candidates = _query_candidates(gu_nm, service_kw, limit=3)
            stats = _query_stats(gu_nm, service_kw)
        if not candidates:
            popular_services = _query_popular_services(gu_nm, limit=5)
        

    # 3) doc retrieval (multi-pass, merged)
        rag = get_rag_instance()
        search_q = req.question if candidates else f"{gu_nm} 창업 유망 업종 선정 기준"
        ctx1, refs1 = rag.search(search_q, k=3)
        
        rag_ctx = ctx1
        refs = refs1

        if candidates:
            prompt = _build_prompt_normal(req.question, gu_nm, service_kw, candidates, stats, rag_ctx)
        else:
            prompt = _build_prompt_fallback(req.question, gu_nm, service_kw, popular_services, rag_ctx)
        client = OpenAI(api_key = api_key)
        model = os.getenv("OPENAI_MODEL", "gpt-4o")

        resp = client.chat.completions.create(
            model = model,
            messages = [
                {"role" : "system", "content" : "You are a helpful and data-driven business consultant."},
                {"role" : "user", "content" : prompt}
            ],
            temperature = 0.3
        )
        answer = resp.choices[0].message.content

        return {
            "answer" : answer,
            "gu_nm" : gu_nm,
            "service_kw" : service_kw,
            "candidates" : candidates,
            "popular_fallback" : popular_services,
            "rag_refs" : refs,
        }
    except Exception as e:
        # [핵심] 에러가 나면 서버를 끄지 말고, 에러 내용을 텍스트로 만들어서 프론트로 보냄
        error_log = traceback.format_exc()
        print(f"!!! 백엔드 에러 발생 !!!\n{error_log}") # 터미널에도 강제로 출력
        return {
            "error": "서버 내부 오류 발생",
            "detail": str(e),
            "trace": error_log,
            "answer": f"❌ 처리 중 오류가 발생했습니다.\n\n**오류 내용:** `{str(e)}`\n\n(터미널 로그를 확인하거나 관리자에게 문의하세요.)"
        }