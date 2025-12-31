# SQL 파일을 읽어서 실행함. 데이터 정제 및 통합

import os
from pathlib import Path
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

def main():
    load_dotenv()
    db_url = os.getenv("DB_URL")
    if not db_url:
        raise RuntimeError("DB_URL이 .env에 없습니다.")

    engine = create_engine(db_url, future=True)
    #실행할 SQL 파일 경로 찾기
    sql_path = Path(__file__).resolve().parents[1] / "sql" / "01_gold_view.sql"
    sql_text = sql_path.read_text(encoding="utf-8")
    # SQL 문장 쪼개기
    #SQL 파일 안에 DROP, CREATE 등 여러 문장이 세미콜론으로 구분되어 있음
    #파이썬에서 한번에 실행하기 위해 세미콜론 기준으로 잘라서 리스트로 만들어줌
    statements = [s.strip() for s in sql_text.split(";") if s.strip()]
    #DB 연결 및 실행
    #engine.begin() : 트랜잭션을 시작
    with engine.begin() as conn:
        for stmt in statements:
            #쪼개놓은 문장을 하나씩 순서대로 실행
            conn.execute(text(stmt))

    print("[OK] gold_area_service_quarter replaced (dong_cd 포함)")

if __name__ == "__main__":
    main()
