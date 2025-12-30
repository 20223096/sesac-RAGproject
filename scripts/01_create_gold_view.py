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

    sql_path = Path(__file__).resolve().parents[1] / "sql" / "01_gold_view.sql"
    sql_text = sql_path.read_text(encoding="utf-8")

    statements = [s.strip() for s in sql_text.split(";") if s.strip()]

    with engine.begin() as conn:
        for stmt in statements:
            conn.execute(text(stmt))

    print("[OK] gold_area_service_quarter replaced (dong_cd 포함)")

if __name__ == "__main__":
    main()
