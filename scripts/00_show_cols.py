import os
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

load_dotenv()
engine = create_engine(os.getenv("DB_URL"), future= True)

def show(table: str):
    q = text("""
        SELECT column_name, data_type
        FROM information_schema.columns
        WHERE table_schema='public' AND table_name=:t
        ORDER BY ordinal_position
    """)
    with engine.connect() as conn:
        rows = conn.execute(q, {"t": table}).all()

    print(f"\n== {table} columns ==")
    for c, t in rows:
        print(f"- {c} ({t})")

if __name__ == "__main__":
    show("pop_snapshot_dong")