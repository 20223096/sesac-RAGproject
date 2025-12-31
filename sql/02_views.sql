--가장 최근 분기 데이터만 뽑아서 체류 인구 정보를 붙인 것

-- 의존성 때문에 area_latest까지 같이 정리
DROP VIEW IF EXISTS area_latest CASCADE;
DROP VIEW IF EXISTS score_area_service CASCADE;
DROP VIEW IF EXISTS gold_latest CASCADE;
-- CASCADE는 이 뷰를 참조하는 다른 뷰까지 강제로 삭제한다는 뜻. 컬럼 변경시 에러 방지용
-- 최신 분기 + 체류인구 조인
CREATE VIEW gold_latest AS
WITH latest AS (
  SELECT MAX(quarter) AS q
  FROM gold_area_service_quarter 
)
-- 가장 큰 최신 분기값 하나를 찾아냄
-- gold_area_service_quarter는 모든 데이터를 깨끗하게 청소해서 한곳에 모아둔 창고
SELECT
  ga.*,
  st.stay_avg_all,
  st.stay_avg_lunch,
  st.stay_avg_evening,
  st.stay_avg_night,
  st.stay_peak
FROM gold_area_service_quarter ga
JOIN latest l
  ON ga.quarter = l.q
LEFT JOIN commercial_area ca
  ON ca.area_cd = ga.area_cd
LEFT JOIN area_stay_2025 st
  ON st.dong_cd = ca.dong_cd;
-- 전체 데이터 중 최신 분기 데이터만 남긴 다음에 주거/체류 인구 데이터를 행정동 기준으로 붙임
-- 추천 점수 뷰
-- 각 상권/업종별로 얼마나 장사하기 좋은지 점수를 매기는 로직

CREATE VIEW score_area_service AS
WITH base AS (
  SELECT
    *,
    GREATEST(0, 1 - (COALESCE(nearest_station_dist_m, 999999) / 500.0)) AS station_score,
    COALESCE(store_cnt, 0) AS competition_raw,
    COALESCE(sales_amt, 0) AS demand_raw,
    COALESCE(close_rate, 0) AS close_rate_raw,
    COALESCE(op_month_avg, 0) AS op_month_raw,
    COALESCE(stations_within_500m,0) + COALESCE(busstops_within_500m,0) AS transit_cnt_raw,
    COALESCE(near_station_total_avg_2025, 0) AS ridership_raw,
    COALESCE(stay_avg_all, 0) AS stay_raw
  FROM gold_latest
),
scored AS (
  SELECT
    *,
    (demand_raw - MIN(demand_raw) OVER (PARTITION BY service_cd))
      / NULLIF(MAX(demand_raw) OVER (PARTITION BY service_cd) - MIN(demand_raw) OVER (PARTITION BY service_cd), 0) AS demand_score,

    1 - (
      (competition_raw - MIN(competition_raw) OVER (PARTITION BY service_cd))
      / NULLIF(MAX(competition_raw) OVER (PARTITION BY service_cd) - MIN(competition_raw) OVER (PARTITION BY service_cd), 0)
    ) AS competition_score,

    1 - (
      (close_rate_raw - MIN(close_rate_raw) OVER (PARTITION BY service_cd))
      / NULLIF(MAX(close_rate_raw) OVER (PARTITION BY service_cd) - MIN(close_rate_raw) OVER (PARTITION BY service_cd), 0)
    ) AS survival_score_close,

    (ridership_raw - MIN(ridership_raw) OVER (PARTITION BY service_cd))
      / NULLIF(MAX(ridership_raw) OVER (PARTITION BY service_cd) - MIN(ridership_raw) OVER (PARTITION BY service_cd), 0) AS ridership_score,

    (transit_cnt_raw - MIN(transit_cnt_raw) OVER (PARTITION BY service_cd))
      / NULLIF(MAX(transit_cnt_raw) OVER (PARTITION BY service_cd) - MIN(transit_cnt_raw) OVER (PARTITION BY service_cd), 0) AS transit_score,

    (stay_raw - MIN(stay_raw) OVER (PARTITION BY service_cd))
      / NULLIF(MAX(stay_raw) OVER (PARTITION BY service_cd) - MIN(stay_raw) OVER (PARTITION BY service_cd), 0) AS stay_score
  FROM base
)
SELECT
  *,
  (
    0.28 * COALESCE(demand_score, 0)
    + 0.28 * COALESCE(competition_score, 0)
    + 0.20 * COALESCE(survival_score_close, 0)
    + 0.08 * COALESCE(station_score, 0)
    + 0.06 * COALESCE(ridership_score, 0)
    + 0.10 * COALESCE(stay_score, 0)
  ) AS total_score
FROM scored;
