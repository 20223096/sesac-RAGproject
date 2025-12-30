import os
import json
import requests
import streamlit as st
from dotenv import load_dotenv
import pandas as pd

load_dotenv()

API_URL = os.getenv("API_URL", "http://localhost:8000")

st.set_page_config(page_title="창업입지 추천 챗봇", layout="wide")

st.title("창업입지 추천 챗봇 (의사결정형)")
st.caption("DB 지표 + RAG 문서 + GPT 답변")

if "messages" not in st.session_state:
    st.session_state.messages = []

with st.sidebar:
    st.subheader("설정")
    st.write("API_URL:", API_URL)
    st.markdown("- FastAPI에 /chat 엔드포인트가 있어야 합니다.")
    st.markdown("- .env에 OPENAI_API_KEY, DB_URL 설정")

    if st.button("대화 초기화"):
        st.session_state.messages = []
        st.rerun()

# Render history
for m in st.session_state.messages:
    with st.chat_message(m["role"]):
        st.markdown(m["content"])

q = st.chat_input("예: 마포구에서 카페 창업하려면 어디가 좋아? 경쟁 적고 유동 많은 곳 3개 추천해줘")

if q:
    st.session_state.messages.append({"role": "user", "content": q})
    with st.chat_message("user"):
        st.markdown(q)

    with st.chat_message("assistant"):
        data = None
        with st.spinner("분석 중..."):
            r = requests.post(f"{API_URL}/chat", json={"question": q}, timeout=120)
        if r.status_code != 200:
            st.error(f"API 오류: {r.status_code}\n{r.text}")
        else:
            data = r.json()
            st.markdown(data.get("answer", ""))

            # Optional: show top candidates table
            cands = data.get("candidates") or []
            if cands:
                st.divider()
                st.subheader("후보 상권 3개 (DB 지표)")
                df = pd.DataFrame(cands)
                st.dataframe(df, use_container_width=True)

            refs = data.get("rag_refs") or []
            if refs:
                st.divider()
                st.subheader("RAG 근거(문서 발췌)")
                st.write(refs)

    # 대화 히스토리 저장
    answer = ""
    try:
        answer = (data.get("answer", "") if isinstance(data, dict) else "")
    except Exception:
        answer = ""
    st.session_state.messages.append({"role": "assistant", "content": answer})