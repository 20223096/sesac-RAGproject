# 테이블이 DB에 어떻게 만들어져 있는지 확인하는 도구
import os
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

# DB 연결 엔진 생성
load_dotenv()
engine = create_engine(os.getenv("DB_URL"), future= True)

def show(table: str):
    #SQL 쿼리 정의
    #information_schema.columns : DB의 메타데이터를 담고있다.
    # t : 나중에 파이썬 변수로 채워넣을 구멍(파라미터)

    q = text("""
        SELECT column_name, data_type
        FROM information_schema.columns
        WHERE table_schema='public' AND table_name=:t
        ORDER BY ordinal_position
    """)
    #위에서 뚫어놓은 구멍(t)에 table을 넣음
    with engine.connect() as conn:
        rows = conn.execute(q, {"t": table}).all()

    print(f"\n== {table} columns ==")
    for c, t in rows:
        print(f"- {c} ({t})")

if __name__ == "__main__":
    #스크립트 실행시 pop_snapshot_dong 테이블 정보를 조회
    show("pop_snapshot_dong")