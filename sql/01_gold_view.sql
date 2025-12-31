-- ✅ 기존 뷰 완전 삭제 (컬럼 변경 때문에 OR REPLACE가 막힘)
DROP VIEW IF EXISTS gold_area_service_quarter CASCADE;

-- gold_area_service_quarter: 상권×업종×분기 "골드" 뷰 (안전추출 버전)
CREATE VIEW gold_area_service_quarter AS
SELECT
  a.area_cd, --상권 코드 이름
  a.area_nm, -- 상권 이름
  a.gu_cd, -- 자치구
  a.gu_nm, 
  a.dong_cd, -- 동
  a.dong_nm,
  a.x, -- 좌표
  a.y,
  a.area_m2, -- 면적

  s.quarter,
  s.service_cd, -- 업종코드
  s.service_nm, -- 업종이름

  NULLIF(REGEXP_REPLACE(to_jsonb(s)->>'store_cnt',     '[^0-9\-\.]', '', 'g'), '')::numeric AS store_cnt,
  NULLIF(REGEXP_REPLACE(to_jsonb(s)->>'open_cnt',      '[^0-9\-\.]', '', 'g'), '')::numeric AS open_cnt,
  NULLIF(REGEXP_REPLACE(to_jsonb(s)->>'close_cnt',     '[^0-9\-\.]', '', 'g'), '')::numeric AS close_cnt,
  NULLIF(REGEXP_REPLACE(to_jsonb(s)->>'franchise_cnt', '[^0-9\-\.]', '', 'g'), '')::numeric AS franchise_cnt,
  NULLIF(REGEXP_REPLACE(to_jsonb(s)->>'close_rate',    '[^0-9\-\.]', '', 'g'), '')::numeric AS close_rate,
-- JSON 같은 문자열을 깨끗한 숫자로 변환하는 역할
-- to_jsonb(s) ->> store_cnt : JSON 데이터에서 점포수 값을 텍스트로 꺼내기 -> 숫자 0-9, -, .을 제외한 모든 문자를 제거, 만약 결과가 빈 문자열이라면 NULL로 바꿈
 -- 점포수, 개업수, 폐업수, 프랜차이즈 수, 폐업률, 매출액, 평균 영업개월, 상권 변화 지표 등을 정제함
  COALESCE(
    NULLIF(REGEXP_REPLACE(to_jsonb(ci)->>'op_month_avg','[^0-9\-\.]','','g'), '')::numeric,
    NULLIF(REGEXP_REPLACE(to_jsonb(ci)->>'op_month',    '[^0-9\-\.]','','g'), '')::numeric
  ) AS op_month_avg,

  NULLIF(REGEXP_REPLACE(to_jsonb(sa)->>'sales_amt','[^0-9\-\.]','','g'), '')::numeric AS sales_amt,
-- COALESCE 사용 : 컬럼명이 op_month_avg일 수도 있고 op_month일 수도 있어서 둘 중 값이 있는 것을 가져오도록 처리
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
-- 가장 가까운 지하철역 이름, 거리, 반경 500m내 정류장 수, 예상 승하차 인원 등을 가져오기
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
-- 상권 코드 기준으로 매출, 점포 데이터 붙이고 유동인구는 행정동 코드기준으로 붙임
