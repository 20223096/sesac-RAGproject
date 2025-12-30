-- ✅ 기존 뷰 완전 삭제 (컬럼 변경 때문에 OR REPLACE가 막힘)
DROP VIEW IF EXISTS gold_area_service_quarter CASCADE;

-- gold_area_service_quarter: 상권×업종×분기 "골드" 뷰 (안전추출 버전)
CREATE VIEW gold_area_service_quarter AS
SELECT
  a.area_cd,
  a.area_nm,
  a.gu_cd,
  a.gu_nm,
  a.dong_cd,
  a.dong_nm,
  a.x,
  a.y,
  a.area_m2,

  s.quarter,
  s.service_cd,
  s.service_nm,

  NULLIF(REGEXP_REPLACE(to_jsonb(s)->>'store_cnt',     '[^0-9\-\.]', '', 'g'), '')::numeric AS store_cnt,
  NULLIF(REGEXP_REPLACE(to_jsonb(s)->>'open_cnt',      '[^0-9\-\.]', '', 'g'), '')::numeric AS open_cnt,
  NULLIF(REGEXP_REPLACE(to_jsonb(s)->>'close_cnt',     '[^0-9\-\.]', '', 'g'), '')::numeric AS close_cnt,
  NULLIF(REGEXP_REPLACE(to_jsonb(s)->>'franchise_cnt', '[^0-9\-\.]', '', 'g'), '')::numeric AS franchise_cnt,
  NULLIF(REGEXP_REPLACE(to_jsonb(s)->>'close_rate',    '[^0-9\-\.]', '', 'g'), '')::numeric AS close_rate,

  COALESCE(
    NULLIF(REGEXP_REPLACE(to_jsonb(ci)->>'op_month_avg','[^0-9\-\.]','','g'), '')::numeric,
    NULLIF(REGEXP_REPLACE(to_jsonb(ci)->>'op_month',    '[^0-9\-\.]','','g'), '')::numeric
  ) AS op_month_avg,

  NULLIF(REGEXP_REPLACE(to_jsonb(sa)->>'sales_amt','[^0-9\-\.]','','g'), '')::numeric AS sales_amt,

  COALESCE(
    NULLIF(REGEXP_REPLACE(to_jsonb(ci)->>'change_index','[^0-9\-\.]','','g'), '')::numeric,
    NULLIF(REGEXP_REPLACE(to_jsonb(ci)->>'change_idx',  '[^0-9\-\.]','','g'), '')::numeric
  ) AS change_index,

  COALESCE(
    NULLIF(REGEXP_REPLACE(to_jsonb(f)->>'total_flow',  '[^0-9\-\.]','','g'), '')::numeric,
    NULLIF(REGEXP_REPLACE(to_jsonb(f)->>'flow_cnt_q',  '[^0-9\-\.]','','g'), '')::numeric,
    NULLIF(REGEXP_REPLACE(to_jsonb(f)->>'flow_cnt',    '[^0-9\-\.]','','g'), '')::numeric,
    NULLIF(REGEXP_REPLACE(to_jsonb(f)->>'flow_total',  '[^0-9\-\.]','','g'), '')::numeric
  ) AS total_flow,

  COALESCE(
    NULLIF(REGEXP_REPLACE(to_jsonb(f)->>'t_11_14_flow','[^0-9\-\.]','','g'), '')::numeric,
    NULLIF(REGEXP_REPLACE(to_jsonb(f)->>'flow_11_14',  '[^0-9\-\.]','','g'), '')::numeric
  ) AS t_11_14_flow,

  COALESCE(
    NULLIF(REGEXP_REPLACE(to_jsonb(f)->>'t_17_21_flow','[^0-9\-\.]','','g'), '')::numeric,
    NULLIF(REGEXP_REPLACE(to_jsonb(f)->>'flow_17_21',  '[^0-9\-\.]','','g'), '')::numeric
  ) AS t_17_21_flow,

  COALESCE(
    NULLIF(REGEXP_REPLACE(to_jsonb(f)->>'flow_male_q',   '[^0-9\-\.]','','g'), '')::numeric,
    NULLIF(REGEXP_REPLACE(to_jsonb(f)->>'flow_male',     '[^0-9\-\.]','','g'), '')::numeric,
    NULLIF(REGEXP_REPLACE(to_jsonb(f)->>'male_flow',     '[^0-9\-\.]','','g'), '')::numeric,
    NULLIF(REGEXP_REPLACE(to_jsonb(f)->>'flow_male_cnt', '[^0-9\-\.]','','g'), '')::numeric
  ) AS flow_male_q,

  COALESCE(
    NULLIF(REGEXP_REPLACE(to_jsonb(f)->>'flow_female_q',   '[^0-9\-\.]','','g'), '')::numeric,
    NULLIF(REGEXP_REPLACE(to_jsonb(f)->>'flow_female',     '[^0-9\-\.]','','g'), '')::numeric,
    NULLIF(REGEXP_REPLACE(to_jsonb(f)->>'female_flow',     '[^0-9\-\.]','','g'), '')::numeric,
    NULLIF(REGEXP_REPLACE(to_jsonb(f)->>'flow_female_cnt', '[^0-9\-\.]','','g'), '')::numeric
  ) AS flow_female_q,

  ac.nearest_station_nm,
  ac.nearest_station_dist_m,
  ac.stations_within_500m,
  ac.busstops_within_500m,
  ac.near_station_total_avg_2025

FROM commercial_area a
LEFT JOIN store_quarterly s
  ON a.area_cd = s.area_cd
LEFT JOIN sales_quarterly sa
  ON a.area_cd = sa.area_cd
 AND s.quarter = sa.quarter
 AND s.service_cd = sa.service_cd
LEFT JOIN change_index_quarterly ci
  ON a.area_cd = ci.area_cd
 AND s.quarter = ci.quarter
LEFT JOIN flow_dong_quarterly f
  ON a.dong_cd = f.dong_cd
 AND s.quarter = f.quarter
LEFT JOIN area_accessibility ac
  ON a.area_cd = ac.area_cd
;
