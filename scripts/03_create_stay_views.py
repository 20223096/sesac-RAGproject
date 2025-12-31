#생활인구 데이터의 컬럼명이 제각각이어도 알아서 찾아서 처리하는 지능형 전처리 스크립트
# 컬럼 이름이 바뀌어도 알아서 찾아서 처리하기
# 생활인구 데이터를 알아볼 수 있게 시간별로 처리하고 자료가 많으니까 미리 저장해둠 
import os
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
# DB에서 실제 테이블의 컬럼 목록을 가져오는 함수
def get_cols(engine, table: str):
    q = text("""
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema='public' AND table_name=:t
        ORDER BY ordinal_position
    """)
    with engine.connect() as conn:
        return [r[0] for r in conn.execute(q, {"t": table}).all()]
#후보군 중에서 실제 컬럼 이름과 매칭되는 것을 찾는 함수
#완전 일치하면 선택, 부분 일치하면 선택, 파일마다 컬럼명이 다른 걸 유연하게 처리하기 위함
def pick(cols, candidates):
    lower = {c.lower(): c for c in cols}
    # 1) 완전 일치(대소문자 무시)
    for cand in candidates:
        if cand.lower() in lower:
            return lower[cand.lower()]
    # 2) 부분 포함
    for c in cols:
        for cand in candidates:
            if cand.lower() in c.lower():
                return c
    return None

def main():
    load_dotenv()
    db_url = os.getenv("DB_URL")
    if not db_url:
        raise RuntimeError("DB_URL이 .env에 없습니다.")

    engine = create_engine(db_url, future=True)

    cols = get_cols(engine, "pop_snapshot_dong")
    print("[DEBUG] pop_snapshot_dong cols:", cols)

    # pop_snapshot_dong 안에서 실제 컬럼명이 뭔지 자동 추론
    col_dong = pick(cols, ["dong_cd", "행정동코드", "adstrd", "동코드", "dong"])
    col_ymd  = pick(cols, ["ymd", "기준일", "date", "일자"])
    col_hh   = pick(cols, ["hh", "시간대", "hour", "time"])
    col_pop  = pick(cols, ["total_pop", "생활인구", "총생활인구", "lvpop", "인구수", "total"])

    missing = []
    if not col_dong: missing.append("dong_cd(행정동코드)")
    if not col_ymd:  missing.append("ymd(기준일)")
    if not col_hh:   missing.append("hh(시간대)")
    if not col_pop:  missing.append("total_pop(생활인구수)")

    if missing:
        raise RuntimeError(
            f"[ERROR] pop_snapshot_dong에서 필요한 컬럼을 못 찾았습니다: {missing}\n"
            f"현재 컬럼: {cols}\n"
            f"→ pop_snapshot_dong 컬럼명이 특이하면 이 출력 그대로 나한테 보내줘."
        )

    print("[OK] mapped columns =>",
          {"dong": col_dong, "ymd": col_ymd, "hh": col_hh, "pop": col_pop})

    # ✅ 의존성 위쪽부터 내리고(stay쪽 수정 가능하게)
    # ✅ 그리고 stay_dong_2025 / area_stay_2025 다시 만든다

    ##Materialized View 생성(중요), 더러운 데이터 청소(특수문자 제거, 날짜 형식 통일)
    #Materialized View: 물리적으로 저장. 생활인구 데이터는 너무 많아서 느림 그래서 미리 계산해서 넣어두겠다는 뜻
    sql = f"""
    -- 의존성 상단부터 DROP (혹시 남아있어도 CASCADE로 정리)
    DROP VIEW IF EXISTS score_area_service CASCADE;
    DROP VIEW IF EXISTS area_latest CASCADE;
    DROP VIEW IF EXISTS gold_latest CASCADE;

    DROP VIEW IF EXISTS area_stay_2025 CASCADE;
    DROP MATERIALIZED VIEW IF EXISTS stay_dong_2025;

    CREATE MATERIALIZED VIEW stay_dong_2025 AS
    WITH t AS (
        SELECT
            TRIM(CAST("{col_dong}" AS text)) AS dong_cd,

            -- 기준일: 숫자만 뽑아 앞 8자리(YYYYMMDD)
            SUBSTRING(REGEXP_REPLACE(CAST("{col_ymd}" AS text), '\\\\D', '', 'g') FROM 1 FOR 8) AS ymd,

            -- 시간대: "0" / "00~01" / "00~01시" 등 방어
            CASE
              WHEN CAST("{col_hh}" AS text) ~ '^\\\\d{{1,2}}$' THEN CAST("{col_hh}" AS int)
              ELSE CAST(SUBSTRING(CAST("{col_hh}" AS text) FROM '(\\\\d{{1,2}})') AS int)
            END AS hh,

            -- 인구: 콤마/문자 제거 후 숫자화
            NULLIF(REGEXP_REPLACE(CAST("{col_pop}" AS text), '[^0-9.]', '', 'g'), '')::numeric AS total_pop
        FROM pop_snapshot_dong
    )
    SELECT
        dong_cd,
        AVG(total_pop) AS stay_avg_all,
        AVG(total_pop) FILTER (WHERE hh BETWEEN 11 AND 14) AS stay_avg_lunch,
        AVG(total_pop) FILTER (WHERE hh BETWEEN 18 AND 21) AS stay_avg_evening,
        AVG(total_pop) FILTER (WHERE hh BETWEEN 0 AND 5)   AS stay_avg_night,
        MAX(total_pop) AS stay_peak
    FROM t
    WHERE ymd BETWEEN '20250101' AND '20251231'
    GROUP BY dong_cd;

    CREATE INDEX IF NOT EXISTS ix_stay_dong_2025_dong_cd ON stay_dong_2025(dong_cd);

    CREATE VIEW area_stay_2025 AS
    SELECT
        a.area_cd, a.area_nm, a.gu_nm, a.dong_nm, a.dong_cd,
        s.stay_avg_all, s.stay_avg_lunch, s.stay_avg_evening, s.stay_avg_night, s.stay_peak
    FROM commercial_area a
    LEFT JOIN stay_dong_2025 s
      ON a.dong_cd = s.dong_cd;
    """

    statements = [s.strip() for s in sql.split(";") if s.strip()]

    with engine.begin() as conn:
        for st in statements:
            conn.execute(text(st))

    print("[OK] stay views created: stay_dong_2025, area_stay_2025")
    print("👉 이제 다음을 순서대로 다시 실행하세요:")
    print("   1) python scripts/02_create_views.py")
    print("   2) python scripts/03_create_area_views.py (area_latest 쓰면)")

if __name__ == "__main__":
    main()
