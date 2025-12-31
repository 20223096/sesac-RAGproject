# SQL파일 두번째를 실행, 최신 데이터 추출 및 점수 산출을 만듦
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

    sql_path = Path(__file__).resolve().parents[1] / "sql" / "02_views.sql"
    sql_text = sql_path.read_text(encoding="utf-8")

    # 세미콜론 단위로 실행 (빈 문장 제거)
    statements = [s.strip() for s in sql_text.split(";") if s.strip()]

    with engine.begin() as conn:
        for stmt in statements:
            conn.execute(text(stmt))
    print("[OK] Views created: gold_latest, score_area_service")

if __name__ == "__main__":
    main()
