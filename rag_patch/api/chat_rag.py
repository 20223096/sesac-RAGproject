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
def get_rag_instance(): #RAG 모델은 메모리를 많이 차지하므로 처음 한 번만 로딩
    global _rag_instance
    if _rag_instance is None:
        print("Loading RAG Model into memory... (This happens only once)")
        _rag_instance = RagIndex() #RAG 모델 생성
    return _rag_instance
class ChatRequest(BaseModel):
    question: str

#사용자의 질문에서 어디를 뽑아오기 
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

# 사용자가 말하는 단어를 DB 검색용 키워드로 변환 (매핑)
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

#db에 저장된 실제 구 이름 목록을 가져옴 
def _get_known_gus() -> List[str]:
    # [변경 4] 전역 _engine 사용
    if _engine is None:
        raise RuntimeError("DB Engine not initialized. Call create_chat_router first.")
        
    with _engine.begin() as conn:
        rows = conn.execute(text("SELECT DISTINCT gu_nm FROM commercial_area WHERE gu_nm IS NOT NULL ORDER BY gu_nm")).fetchall()
    return [r[0] for r in rows]
#추출한 키워드를 바탕으로 실제 상권 분석 데이터 가져오는 함수들
def _query_candidates(gu_nm: str, service_kw: str, limit: int = 3) -> List[Dict[str, Any]]:
    # score_area_service view is expected (from your existing pipeline)
    if _engine is None:
        return []
    if not service_kw:
        return []
    like = f"%{service_kw}%"
    sql = text("""
        SELECT
          area_cd, area_nm, gu_nm, dong_nm,
          service_nm, total_score,
          sales_amt, store_cnt, close_rate,
          total_flow, nearest_station_dist_m
        FROM score_area_service
        WHERE gu_nm = :gu_nm AND service_nm ILIKE :svc
        ORDER BY total_score DESC NULLS LAST
        LIMIT :limit
        """
    )
    with _engine.begin() as conn:
        rows = conn.execute(sql, {"gu_nm": gu_nm, "svc" : like, "limit" : limit}).mappings().all()
    return [dict(r) for r in rows]

#해당 지역 + 업종의 평균 매출, 점포 수, 폐업률 평균 계산
def _query_stats(gu_nm: str, service_kw: str) -> Dict[str, Any]:
    if _engine is None or not service_kw: return {}
    like = f"%{service_kw}%"
    sql = text("""
        SELECT AVG(sales_amt) AS avg_sales_amt, AVG(store_cnt) AS avg_store_cnt, AVG(close_rate) AS avg_close_rate
        FROM score_area_service WHERE gu_nm = :gu_nm AND service_nm ILIKE :svc
    """)
    with _engine.begin() as conn:
        row = conn.execute(sql, {"gu_nm": gu_nm, "svc": like}).mappings().first()
    return dict(row) if row else {}
# ==============================================================================
# 2. 의도 파악 (Intent Classification) [추가됨]
# ==============================================================================
def _is_policy_query(question: str) -> bool:
    """질문이 법률, 지원사업, 세금 관련인지 확인"""
    keywords = ["법률", "법", "지원", "정책", "보조금", "융자", "세금", "세제", "절차", "서류", "규제", "자격"]
    return any(k in question for k in keywords)

def _is_item_query(question: str) -> bool:
    """[NEW] 질문이 아이템 관련인지 판단"""
    keywords = ["아이템"]
    return any(k in question for k in keywords)
#[추가] 데이터가 없을 때 해당 구의 인기업종을 추천
def _query_popular_services(gu_nm:str, limit:int= 5) -> List[Dict[str, Any]]:
    if _engine is None: return []
    sql = text("""
        SELECT 
            service_nm, 
            AVG(total_score) as avg_score,
            SUM(store_cnt) as total_stores,
            CAST(AVG(sales_amt) AS BIGINT) as avg_sales,
            CAST(AVG(close_rate) AS FLOAT) as avg_close_rate
        FROM score_area_service
        WHERE gu_nm = :gu_nm
        GROUP BY service_nm
        ORDER BY avg_score DESC
        LIMIT :limit
    """)
    with _engine.begin() as conn:
        rows = conn.execute(sql, {"gu_nm" : gu_nm, "limit" : limit}).mappings().all()
    return [dict(r) for r in rows]

def _build_prompt_policy(question: str, rag_ctx :str) -> str:
    """[신규] 법률/지원사업 전용 프롬프트"""
    return f"""
너는 '창업 지원 정책 및 법률 전문가'다.
사용자의 질문에 대해 [참고 문서]를 근거로 핵심만 명확하게 설명하라.
[질문] {question}
[참고문서(법률/공고)]
{rag_ctx}
[작성 가이드]
1. **근거 중심** : 답변 시 "지원법 제O조에 따르면" 또는 "2024년 공고에 의하면"과 같이 출처를 명시할 것.
2. **대상 확인** : 자격 요건(나이, 업력 등)이나 지원 혜택(금액, 세금 감면율)을 구체적인 숫자로 제시할 것.
3. **지원 절차** : 지원기간을 구체적인 날짜로 제안하고 몇일 남았는지 제시해주기. 지원 절차를 이해하기 쉽게 자세하게 제시할 것.
4. **한계 인정** : 문서에 없는 내용은 지어내지 말고, 문서에 내용이 없을 때는 "제공된 문서에 관련 정보가 부족합니다. 더 많은 법률 정보를 알아보고 싶다면 국가법령정보센터(https://law.go.kr/main.html)를 참고하세요"라고 할 것.
    """.strip()

def _build_prompt_trend(question:str, rag_ctx : str) -> str:
    """[NEW] 트렌드/아이템 질문용 프롬프트 (DB 없이 문서만 활용)"""
    return f"""
너는 '창업 트렌드 및 아이템 분석가'다.
사용자의 질문에 대해 [참고 문서]의 트렌드 정보를 바탕으로 통찰력 있게 답변하라.
[질문] {question}
[참고 문서]
{rag_ctx}
[작성 가이드]
1. 2025-2026년 유망 업종이나 트렌드 키워드를 언급할 것.
2. 문서 내용을 바탕으로 추천 이유를 논리적으로 설명할 것.

""".strip()
def _build_prompt_normal(question: str, gu_nm: str, service_kw: str, candidates: List[Dict], stats: Dict, rag_ctx: str) -> str:
    return f"""
너는 '창업 입지 전문가'다. 사용자의 질문에 대해 데이터를 바탕으로 분석적으로 답변하라.

[질문] {question}
[지역] {gu_nm}
[업종] {service_kw}

[후보지 데이터]
{candidates}

[참고 문서]
{rag_ctx}

위 데이터를 바탕으로 추천 후보지를 제안하고, 선정 이유를 매출, 유동인구 등의 수치로 설명하라. 
"""
def _build_prompt_recommendation(question: str, gu_nm: str, service_kw: str, popular_services: List[Dict], rag_ctx: str) -> str:
    """
    [수정] 사용자가 특정 업종을 콕 집지 않았거나(일반 추천),
    혹은 검색한 업종 데이터가 없을 때 사용하는 통합 프롬프트.
    """
    
    # 1. 상황 판단 문구 생성
    if service_kw:
        # 사용자가 "커피"를 물었으나 데이터가 없어서 이 함수로 온 경우
        intro_context = f"사용자가 '{service_kw}'에 대해 물었으나 데이터가 부족하여, 대신 '{gu_nm}' 전체에서 유망한 업종을 제안하는 상황."
        intro_msg_guide = f"'{service_kw}'에 대한 상세 데이터는 부족하지만, 대신 현재 {gu_nm}에서 지표가 좋은 업종들을 분석해 드린다고 정중히 말할 것."
    else:
        # 사용자가 그냥 "추천해줘" 한 경우
        intro_context = f"사용자가 '{gu_nm}'의 유망 창업 업종 추천을 요청한 상황."
        intro_msg_guide = f"'{gu_nm}' 데이터를 분석한 결과, 창업하기 유리한 상위 업종들을 발견했다고 긍정적으로 시작할 것."

    # 2. 데이터 문자열 변환 (LLM이 읽기 좋게 설명 추가)
    data_desc = ""
    for item in popular_services:
        sales_val = item.get('avg_sales')
        if sales_val is not None:
            sales_str = f"{sales_val:,}원"
        else:
            sales_str = "데이터 없음"
        close_val = item.get('avg_close_rate')
        if close_val is not None:
            close_str = f"{close_val:.1f}%"
        else:
            close_str = "정보 없음"
        score_val = item.get('avg_score',0)

        data_desc += (
            f"- 업종명: {item['service_nm']} | 종합점수: {score_val:.2f} | "
            f"평균매출: {sales_str} | 평균폐업률: {close_str} | 점포수: {item['total_stores']}개\n"
        )

    return f"""
너는 논리적이고 통찰력 있는 'AI 창업 컨설턴트'다.
{intro_context}

[분석 대상 데이터: {gu_nm} 유망 업종 TOP 5]
{data_desc}

[참고 문서(RAG)]
{rag_ctx}

[작성 가이드]
1. **도입부**: {intro_msg_guide}
2. **추천 업종 분석**: 
    - 단순히 목록만 나열하지 말고, **왜 이 업종의 점수가 높은지** 데이터를 해석해서 설명해라.
    - 예: "한복점은 평균 매출이 OOO원으로 높고, 폐업률이 O%로 낮아 안정적입니다."
    - 예: "고시원은 매출 규모는 작지만 폐업률이 매우 낮아 생존율이 높습니다."
    - **(중요)** 수치(매출, 폐업률 등)를 근거로 들어야 한다.
3. **추가 조언**: RAG 문서를 참고하여, 해당 업종 창업 시 고려할 일반적인 팁을 한 문단 추가해라([DOC#] 인용) DOC3, DOC1 등 DOC에 따르면 이라는 말은 붙이지 마라.
4. **마무리**: "이 중 관심 있는 업종이 있다면 말씀해 주세요. 상세 상권 분석을 도와드리겠습니다."로 유도.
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
        client = OpenAI(api_key = api_key)
        model = os.getenv("OPENAI_MODEL", "gpt-4o")
        rag = get_rag_instance()

        print(f"\n[Chat Request] Question: {req.question}")
        # ------------------------------------------------------------------
        # [Step 1] 정책/법률/지원사업 질문인지 확인 (DB 조회 X)
        # ------------------------------------------------------------------
        if _is_policy_query(req.question):
            ctx, refs = rag.search(req.question, k=4) #vectorDB에서 관련 문서 4개 찾아오기
            prompt = _build_prompt_policy(req.question, ctx) # 찾아온 문서를 LLM에게 이거 읽고 대답해라고 던져줌 
            resp = client.chat.completions.create(
                model=model,
                messages = [{"role" : "user", "content" : prompt}],
                temperature=0.1 #팩트 전달이므로 창의성 낮춤
            )
            return {
                "answer" : resp.choices[0].message.content,
                "type" : "policy",
                "rag_refs" : refs
            }
        if _is_item_query(req.question):
            ctx, refs = rag.search(req.question, k=4)
            prompt = _build_prompt_trend(req.question, ctx)

            resp = client.chat.completions.create(
                model = model,
                messages=[{"role" : "user", "content" : prompt}],
                temperature = 0.1
            )
            return {
                "answer" : resp.choices[0].message.content,
                "type" : "policy",
                "rag_refs" : refs
            }
        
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
    #숫자 데이터 외에 마포구 상권의 특징 같은 줄글 설명이 필요함
        search_q = req.question if candidates else f"{gu_nm} 창업 유망 업종 선정 기준"
        ctx, refs = rag.search(search_q, k=3)
        

        if candidates:
            prompt = _build_prompt_normal(req.question, gu_nm, service_kw, candidates, stats, ctx)
        else:
            prompt = _build_prompt_recommendation(req.question, gu_nm, service_kw, popular_services, ctx)
       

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