"""Streamlit UI that calls FastAPI /chat endpoint."""

import os
import requests
import streamlit as st
from dotenv import load_dotenv

load_dotenv()
API_BASE = os.getenv("API_BASE", "http://localhost:8000")

st.set_page_config(page_title="창업 입지 의사결정 챗봇", page_icon="🗺️", layout="wide")

st.title("🗺️ 창업 입지 의사결정 챗봇")
st.caption("질문 예: '마포구에서 카페 창업하려는데 어디가 좋아? 경쟁 적고 유동 많은 곳 3개 추천해줘'")

if "messages" not in st.session_state:
    st.session_state.messages = []

for m in st.session_state.messages:
    with st.chat_message(m["role"]):
        st.markdown(m["content"])

q = st.chat_input("질문을 입력하세요")
if q:
    st.session_state.messages.append({"role": "user", "content": q})
    with st.chat_message("user"):
        st.markdown(q)

    with st.chat_message("assistant"):
        with st.spinner("분석 중..."):
            r = requests.post(f"{API_BASE}/chat", json={"question": q}, timeout=120)
            data = r.json()

        if "error" in data:
            st.error(data["error"])
        else:
            st.markdown(data["answer"])

            # optional: show candidates table
            cand = data.get("candidates") or []
            if cand:
                st.subheader("후보 3개 (원자료)")
                st.dataframe(cand, use_container_width=True)

            refs = data.get("rag_refs") or []
            if refs:
                with st.expander("참고 문서(검색된 조각)"):
                    st.write(refs)

    st.session_state.messages.append({"role": "assistant", "content": data.get("answer", "")})
