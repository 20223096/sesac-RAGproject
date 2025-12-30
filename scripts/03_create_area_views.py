import os
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

load_dotenv()
DB_URL = os.getenv("DB_URL")
if not DB_URL:
    raise RuntimeError("DB_URL이 .env에 없습니다.")
engine = create_engine(DB_URL, future=True)

SQL = """
DROP VIEW IF EXISTS area_latest;
-- gold_latest(최신 분기, 상권+업종 행)를 "상권 단위"로 집계
CREATE VIEW area_latest AS
SELECT
    area_cd,
    MAX(area_nm) AS area_nm,
    MAX(gu_nm) AS gu_nm,
    MAX(dong_nm)  AS dong_nm, 

    --유동(분기, 행정동 기반이라 업종마다 값이 반복됨 -> MAX로 대표값)
    MAX(total_flow) AS total_flow,
    MAX(t_11_14_flow) AS t_11_14_flow,
    MAX(t_17_21_flow) AS t_17_21_flow,

    -- 역세권/승하차(업종마다 반복 -> MAX)
    MAX(near_station_total_avg_2025) AS near_station_total_avg_2025,
    MAX(nearest_station_nm)          AS nearest_station_nm,
    MIN(nearest_station_dist_m)      AS nearest_station_dist_m,

    MAX(stations_within_500m)        AS stations_within_500m,
    MAX(busstops_within_500m)        AS busstops_within_500m,

    -- 상권 전체(모든 업종 합산)
    SUM(COALESCE(store_cnt,0)) AS store_cnt_all,
    SUM(COALESCE(open_cnt,0))  AS open_cnt_all,
    SUM(COALESCE(close_cnt,0)) AS close_cnt_all,

    -- "상권 전체" 개업/폐업률: (개업점포수 / 전체점포수) * 100 같은 가중 집계
    (SUM(COALESCE(open_cnt,0))::double precision  / NULLIF(SUM(COALESCE(store_cnt,0)),0)) * 100 AS open_rate_weighted,
    (SUM(COALESCE(close_cnt,0))::double precision / NULLIF(SUM(COALESCE(store_cnt,0)),0)) * 100 AS close_rate_weighted,

    -- 수요(매출)도 합산(업종별 매출이 있는 경우)
    SUM(COALESCE(sales_amt,0)) AS sales_amt_all
FROM gold_latest
GROUP BY area_cd;
"""

def main():
    with engine.begin() as conn:
        conn.execute(text(SQL))
    print("[OK] View created: area_latest")
if __name__ == "__main__":
    main()