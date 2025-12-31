import os
import re
import csv
import glob
import math
import numpy as np
import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from pyproj import Transformer

# KDTree(빠른 최근접/반경 카운트)
try:
    from scipy.spatial import cKDTree
    HAS_KDTREE = True
except Exception:
    HAS_KDTREE = False

load_dotenv()
DB_URL = os.getenv("DB_URL")

# =========================
# 0) 파일 경로 설정 (너 환경에 맞게만 수정)
# =========================
PATH_AREA = r"data/서울시 상권분석서비스(영역-상권).csv"

STORE_FILES = [
    r"data/서울시 상권분석서비스(점포-상권)_2024년.csv",
    r"data/서울시_상권분석서비스(점포-상권)_2023년.csv",  # 있으면 추가
]

SALES_FILES = [
    r"data/서울시 상권분석서비스(추정매출-상권)_2024년.csv",
    r"data/서울시_상권분석서비스(추정매출-상권)_2023년.csv", # 있으면 추가
]

PATH_CHANGE = r"data/서울시 상권분석서비스(상권변화지표-상권).csv"

PATH_LOCAL_PEOPLE_GLOB = r"data/LOCAL_PEOPLE_DONG_2025*.csv"

PATH_FLOW_DONG = r"data/서울시 상권분석서비스(길단위인구-행정동).csv"  # (분기) 행정동 유동인구(상권생활인구 대체)

PATH_SUBWAY_STATIONS = r"data/서울교통공사_1_8호선 역사 좌표(위경도) 정보_20250814.csv"
PATH_CARD_SUBWAY_GLOB = r"data/CARD_SUBWAY_MONTH_2025*.csv"  # 예: CARD_SUBWAY_MONTH_202501.csv ... 202512.csv

PATH_BUSSTOP = r"data/국토교통부_전국 버스정류장 위치정보_20251031.csv"
PATH_HOUSEHOLDS = r"data/세대원수별+세대수_20251227155135.csv"

PATH_STORE_POI = r"data/소상공인시장진흥공단_상가(상권)정보_서울_202510.csv"  # (옵션) 근처 실제 가게 리스트용

# 최신 4분기만 쓸지(속도/리스크 감소)
ONLY_LATEST_4Q = True

# 버스정류장: 전국 파일에서 서울만 필터링할 문자열
BUS_CITY_KEYWORD = "서울"

# 상권좌표(영역-상권)의 좌표계: EPSG:5181 (미터 단위)
# 지하철/버스/상가정보는 위경도 EPSG:4326 -> 5181로 변환해서 거리 계산
WGS84_TO_5181 = Transformer.from_crs("EPSG:4326", "EPSG:5181", always_xy=True)
# 좌표 변환기 정의 (위도/경도, GPS 쓰면 나오는 것) -> 중부원점, 미터 단위 좌표계
#이유 : 500m 반경으로 계산하려면 위경도로는 계산이 어렵고 부정확해서 좌표로 변환함 
# =========================
# 유틸
# =========================
def read_csv_auto(path, encoding_candidates=("utf-8-sig","cp949","euc-kr","utf-8"), **kwargs):
    last_err = None 
    for enc in encoding_candidates: #candidates에 있는 인코딩 방식을 하나씩 꺼내서 담기
        try: #즉 여러 인코딩 방식을 시도해보기
            return pd.read_csv(path, encoding=enc, **kwargs)
        except Exception as e:
            last_err = e
    raise last_err

def to_str(df, cols): #상권코드나 행정동코드는 사실 식별자나 다름없기 때문에 string으로 바꿔줘야함
    for c in cols:
        if c in df.columns:
            df[c] = df[c].astype(str)
    return df

def normalize_station_name(s: str) -> str:
    
    if pd.isna(s):
        return ""
    s = str(s).strip()
    # 괄호 내용 제거: "수유(강북구청)" -> "수유"
    s = re.sub(r"\(.*?\)", "", s)
    # 끝의 "역" 제거(데이터에 따라 있을 수도/없을 수도)
    s = re.sub(r"역$", "", s)
    # 공백 제거
    s = s.replace(" ", "")
    return s
#서로 다른 데이터셋을 합칠 때 역 이름이 달라도 합쳐질 수 있게 하기

def normalize_dong_name(s: str) -> str: #동 이름도 통일하기
    if pd.isna(s):
        return ""
    return str(s).strip().replace(" ", "")

def pick_latest4_from_quarters(quarters): #데이터가 10년치가 있어도 분석에는 보통 최신 1년 데이터가 가장 중요하므로 나머지 걸러내기
    qs = sorted(set([str(q) for q in quarters if pd.notna(q)]))
    return qs[-4:] if len(qs) >= 4 else qs

def ensure_kdtree():
    if not HAS_KDTREE:
        raise RuntimeError("scipy가 없어 KDTree를 못 씁니다. `pip install scipy` 해주세요.")

# =========================
# 1) DB 스키마 생성
# =========================
#vector라는 확장 기능 설치, 상권 정보, 분기별 점포 현황(경쟁강도와 생존율), 분기별 추정 매출, 상권 변화 지표, 행정동 생활인구 , 접근성 여부, 혼자 사는 사람이 많은 동네인지
# 상권별 접근성 피처- 파생 테이블, 개별 가게들의 점 위치 데이터
DDL = """
CREATE EXTENSION IF NOT EXISTS vector;

DROP TABLE IF EXISTS commercial_area CASCADE;
CREATE TABLE commercial_area (
  area_cd        text PRIMARY KEY, -- 상권코드
  area_nm        text, -- 상권 이름
  area_type_cd   text, -- 상권 구분 코드
  area_type_nm   text, -- 상권 구분 이름
  gu_cd          text, -- 자치구 코드
  gu_nm          text, -- 자치구 이름
  dong_cd        text, -- 행정동코드
  dong_nm        text, -- 행정동 이름
  x              double precision,
  y              double precision,
  area_m2        double precision
);

DROP TABLE IF EXISTS store_quarterly CASCADE;
CREATE TABLE store_quarterly (
  quarter        text, -- 분기
  area_cd        text, -- 상권 코드
  service_cd     text, -- 업종 코드
  service_nm     text, -- 업종 이름
  store_cnt      integer, -- 전체 점포 수
  similar_cnt    integer, -- 유사 업종 점포 수
  open_rate      double precision, -- 개업률
  open_cnt       integer, -- 개업 점포 수
  close_rate     double precision, -- 폐업률
  close_cnt      integer, -- 폐업 점포 수 
  franchise_cnt  integer, -- 프랜차이즈 점포 수 
  PRIMARY KEY (quarter, area_cd, service_cd)
);

DROP TABLE IF EXISTS sales_quarterly CASCADE;
CREATE TABLE sales_quarterly (
  quarter        text,
  area_cd        text,
  service_cd     text,
  service_nm     text,
  sales_amt      double precision, -- 분기 총 매출금액
  sales_cnt      double precision, -- 분기 총 결제 건수
  wkday_amt      double precision, -- 주중 매출 금액
  wkend_amt      double precision, -- 주말 매출 금액
  t_00_06_amt    double precision, -- 시간대별 매출
  t_06_11_amt    double precision,
  t_11_14_amt    double precision,
  t_14_17_amt    double precision,
  t_17_21_amt    double precision,
  t_21_24_amt    double precision,
  male_amt       double precision, -- 남성 매출
  female_amt     double precision, -- 여성 매출
  PRIMARY KEY (quarter, area_cd, service_cd)
);

DROP TABLE IF EXISTS change_index_quarterly CASCADE;
CREATE TABLE change_index_quarterly (
  quarter        text,
  area_cd        text,
  change_idx     text, -- 변화 지표 코드
  change_idx_nm  text, -- 변화 지표 이름
  op_month_avg   double precision, -- 평균 영업 기간
  close_month_avg double precision, -- 폐업 전 평균 영업 기간
  PRIMARY KEY (quarter, area_cd)
);

-- 행정동 생활인구(월/시간대 스냅샷)
DROP TABLE IF EXISTS pop_snapshot_dong CASCADE;
CREATE TABLE pop_snapshot_dong (
  ymd           text,
  hour          text,
  dong_cd       text,
  total_pop     double precision, -- 총 생활인구 수 
  PRIMARY KEY (ymd, dong_cd, hour)
);

-- 행정동 분기 유동(길단위인구-행정동)
DROP TABLE IF EXISTS flow_dong_quarterly CASCADE;
CREATE TABLE flow_dong_quarterly (
  quarter       text,
  dong_cd       text,
  dong_nm       text,
  total_flow    double precision, -- 총 유동인구
  male_flow     double precision, -- 남성 유동인구
  female_flow   double precision, -- 여성 유동인구
  t_00_06_flow  double precision, -- 시간대별 유동인구
  t_06_11_flow  double precision,
  t_11_14_flow  double precision,
  t_14_17_flow  double precision,
  t_17_21_flow  double precision,
  t_21_24_flow  double precision,
  PRIMARY KEY (quarter, dong_cd)
);

-- 지하철역 좌표(1~8호선)
DROP TABLE IF EXISTS subway_station CASCADE;
CREATE TABLE subway_station (
  line          text,
  station_nm    text, -- 역이름
  station_nm_n  text, -- 정규화된 역 이름
  lat           double precision, -- 위도 경도
  lon           double precision,
  x5181         double precision, -- 미터 좌표
  y5181         double precision,
  PRIMARY KEY (line, station_nm_n)
);

-- 지하철 카드 승하차(월 집계)
DROP TABLE IF EXISTS subway_ridership_month CASCADE;
CREATE TABLE subway_ridership_month (
  yyyymm        text,
  line          text,
  station_nm    text,
  station_nm_n  text,
  ride          double precision, -- 승차 인원
  alight        double precision, -- 하차 인원 
  total         double precision,
  PRIMARY KEY (yyyymm, line, station_nm_n)
);

-- 버스정류장(서울만 추출)
DROP TABLE IF EXISTS bus_stop_seoul CASCADE;
CREATE TABLE bus_stop_seoul (
  stop_id       text PRIMARY KEY,
  stop_nm       text, -- 정류장 이름 
  lat           double precision,
  lon           double precision,
  x5181         double precision,
  y5181         double precision
);

-- 1인가구(세대원수별 세대수) - 동별
DROP TABLE IF EXISTS households_dong CASCADE;
CREATE TABLE households_dong (
  quarter_label text,
  gu_nm         text,
  dong_nm       text,
  dong_nm_n     text,
  total_hh      double precision, -- 전체 세대 수
  one_hh        double precision, -- 1인 세대수
  one_ratio     double precision -- 1인 세대 비율
);

-- 상권별 접근성/역세권 피처(파생)
DROP TABLE IF EXISTS area_accessibility CASCADE;
CREATE TABLE area_accessibility (
  area_cd                 text PRIMARY KEY, -- 상권 코드
  nearest_line            text, -- 가장 가까운 지하철 호선
  nearest_station_nm      text, -- 가장 가까운 역 이름
  nearest_station_dist_m  double precision, -- 가장 가까운 역까지의 거리
  stations_within_500m    integer, -- 반경 500m 내 지하철역 개수
  busstops_within_500m    integer, -- 반경 500m 내 버스정류장 개수
  near_station_total_avg_2025 double precision -- 근처 역의 2025년 평균 이용객 수
);

-- (옵션) 실제 상가 POI
DROP TABLE IF EXISTS store_poi_seoul CASCADE;
CREATE TABLE store_poi_seoul (
  store_id     text PRIMARY KEY,
  store_nm     text, -- 상호명
  cat_l_nm     text,
  cat_m_nm     text,
  lon          double precision,
  lat          double precision,
  x5181        double precision,
  y5181        double precision -- 좌표
);
"""

# =========================
# 2) 로딩 함수들
# =========================
#상권 기준 정보 로딩
def load_commercial_area(engine):
    df = read_csv_auto(PATH_AREA)
    df.columns = df.columns.str.strip()

    # 키 문자열 통일
    df = to_str(df, ["상권_코드","자치구_코드","행정동_코드"])

    out = pd.DataFrame({
        "area_cd": df["상권_코드"],
        "area_nm": df["상권_코드_명"],
        "area_type_cd": df["상권_구분_코드"],
        "area_type_nm": df["상권_구분_코드_명"],
        "gu_cd": df["자치구_코드"],
        "gu_nm": df["자치구_코드_명"],
        "dong_cd": df["행정동_코드"],
        "dong_nm": df["행정동_코드_명"].astype(str),
        "x": pd.to_numeric(df["엑스좌표_값"], errors="coerce"),
        "y": pd.to_numeric(df["와이좌표_값"], errors="coerce"),
        "area_m2": pd.to_numeric(df["영역_면적"], errors="coerce"),
    }).drop_duplicates(subset=["area_cd"])

    out.to_sql("commercial_area", engine, if_exists="append", index=False, method="multi", chunksize=20000)
    print("[OK] commercial_area:", len(out))
#점포 데이터 로딩
def load_store_quarterly(engine, quarters_keep=None):
    dfs = []
    for p in STORE_FILES:
        if os.path.exists(p):
            d = read_csv_auto(p)
            d.columns = d.columns.str.strip()
            dfs.append(d)
    if not dfs:
        raise FileNotFoundError("STORE_FILES 경로를 확인하세요.")

    df = pd.concat(dfs, ignore_index=True)
    df = to_str(df, ["기준_년분기_코드","상권_코드","서비스_업종_코드"])

    if quarters_keep is not None:
        df = df[df["기준_년분기_코드"].isin(quarters_keep)]

    out = pd.DataFrame({
        "quarter": df["기준_년분기_코드"],
        "area_cd": df["상권_코드"],
        "service_cd": df["서비스_업종_코드"],
        "service_nm": df["서비스_업종_코드_명"],
        "store_cnt": pd.to_numeric(df["점포_수"], errors="coerce").fillna(0).astype(int),
        "similar_cnt": pd.to_numeric(df["유사_업종_점포_수"], errors="coerce").fillna(0).astype(int),
        "open_rate": pd.to_numeric(df["개업_율"], errors="coerce"),
        "open_cnt": pd.to_numeric(df["개업_점포_수"], errors="coerce").fillna(0).astype(int),
        "close_rate": pd.to_numeric(df["폐업_률"], errors="coerce"),
        "close_cnt": pd.to_numeric(df["폐업_점포_수"], errors="coerce").fillna(0).astype(int),
        "franchise_cnt": pd.to_numeric(df["프랜차이즈_점포_수"], errors="coerce").fillna(0).astype(int),
    }).drop_duplicates(subset=["quarter","area_cd","service_cd"])

    out.to_sql("store_quarterly", engine, if_exists="append", index=False, method="multi", chunksize=20000)
    print("[OK] store_quarterly:", len(out))
# 매출 데이터 로딩, 매출 금액 컬럼들 처리
def load_sales_quarterly(engine, quarters_keep=None):
    dfs = []
    for p in SALES_FILES:
        if os.path.exists(p):
            d = read_csv_auto(p)
            d.columns = d.columns.str.strip()
            dfs.append(d)
    if not dfs:
        print("[SKIP] SALES_FILES 없음")
        return

    df = pd.concat(dfs, ignore_index=True)
    df = to_str(df, ["기준_년분기_코드","상권_코드","서비스_업종_코드"])

    if quarters_keep is not None:
        df = df[df["기준_년분기_코드"].isin(quarters_keep)]

    # 필요한 컬럼만(너무 큰 테이블 방지)
    out = pd.DataFrame({
        "quarter": df["기준_년분기_코드"],
        "area_cd": df["상권_코드"],
        "service_cd": df["서비스_업종_코드"],
        "service_nm": df["서비스_업종_코드_명"],
        "sales_amt": pd.to_numeric(df.get("당월_매출_금액"), errors="coerce"),
        "sales_cnt": pd.to_numeric(df.get("당월_매출_건수"), errors="coerce"),
        "wkday_amt": pd.to_numeric(df.get("주중_매출_금액"), errors="coerce"),
        "wkend_amt": pd.to_numeric(df.get("주말_매출_금액"), errors="coerce"),
        "t_00_06_amt": pd.to_numeric(df.get("시간대_00~06_매출_금액"), errors="coerce"),
        "t_06_11_amt": pd.to_numeric(df.get("시간대_06~11_매출_금액"), errors="coerce"),
        "t_11_14_amt": pd.to_numeric(df.get("시간대_11~14_매출_금액"), errors="coerce"),
        "t_14_17_amt": pd.to_numeric(df.get("시간대_14~17_매출_금액"), errors="coerce"),
        "t_17_21_amt": pd.to_numeric(df.get("시간대_17~21_매출_금액"), errors="coerce"),
        "t_21_24_amt": pd.to_numeric(df.get("시간대_21~24_매출_금액"), errors="coerce"),
        "male_amt": pd.to_numeric(df.get("남성_매출_금액"), errors="coerce"),
        "female_amt": pd.to_numeric(df.get("여성_매출_금액"), errors="coerce"),
    }).drop_duplicates(subset=["quarter","area_cd","service_cd"])

    out.to_sql("sales_quarterly", engine, if_exists="append", index=False, method="multi", chunksize=20000)
    print("[OK] sales_quarterly:", len(out))
#상권 변화 지표 로딩
def load_change_index(engine, quarters_keep=None):
    df = read_csv_auto(PATH_CHANGE)
    df.columns = df.columns.str.strip()
    df = to_str(df, ["기준_년분기_코드","상권_코드"])

    if quarters_keep is not None:
        df = df[df["기준_년분기_코드"].isin(quarters_keep)]

    out = pd.DataFrame({
        "quarter": df["기준_년분기_코드"],
        "area_cd": df["상권_코드"],
        "change_idx": df["상권_변화_지표"],
        "change_idx_nm": df["상권_변화_지표_명"],
        "op_month_avg": pd.to_numeric(df["운영_영업_개월_평균"], errors="coerce"),
        "close_month_avg": pd.to_numeric(df["폐업_영업_개월_평균"], errors="coerce"),
    }).drop_duplicates(subset=["quarter","area_cd"])

    out.to_sql("change_index_quarterly", engine, if_exists="append", index=False, method="multi", chunksize=20000)
    print("[OK] change_index_quarterly:", len(out))
#생활인구 로딩 
def load_pop_snapshot_dong(engine):
    
    files = sorted(glob.glob(PATH_LOCAL_PEOPLE_GLOB))
    print("[DEBUG] LOCAL file glob:", PATH_LOCAL_PEOPLE_GLOB)
    print("[DEBUG] matched files:", len(files))
    if not files:
        raise FileNotFoundError(f"LOCAL_PEOPLE 파일이 없음: {PATH_LOCAL_PEOPLE_GLOB}")
    df0 = read_csv_auto(files[0], dtype=str, index_col=False)
    df0.columns = [str(c).strip().replace("\ufeff", "") for c in df0.columns]
    print("[DEBUG] sample file:", files[0])
    print("[DEBUG] columns:", list(df0.columns))
    
    def map_cols(df):
        df.columns = [str(c).strip().replace("\ufeff", "") for c in df.columns]
        def find_col(candidates):
            for c in candidates:
                if c in df.columns:
                    return c
            for col in df.columns:
                for key in candidates:
                    if key in col:
                        return col
            return None
        col_date = find_col(["기준일ID", "기준일자", "기준일", "DATE", "date"])
        col_hour = find_col(["시간대구분", "시간대", "시간", "TIME", "hour"])
        col_dong = find_col(["행정동코드", "행정동_코드", "행정동 코드", "H_CODE", "dong_cd"])
        col_pop = find_col(["총생활인구수", "생활인구수", "총생활인구", "TOTAL_POP", "total_pop"])

        missing= [k for k, v in {
            "date" : col_date, "hour": col_hour, "dong" : col_dong, "pop" : col_pop, 
        }.items() if v is None]

        if missing:
            raise KeyError(f"LOCAL_PEOPLE 컬럼 매핑 실패 : {missing}\n현재 컬럼 : {list(df.columns)}")
        return col_date, col_hour, col_dong, col_pop
    frames = []
    for path in files:
        df = read_csv_auto(path, dtype=str, index_col = False)
        col_date, col_hour, col_dong, col_pop = map_cols(df)

        part = pd.DataFrame({
            "ymd" : df[col_date].astype(str).str.strip(),
            "hour" : df[col_hour].astype(str).str.strip().str.zfill(2),
            "dong_cd" : df[col_dong].astype(str).str.strip(),
            "total_pop" : pd.to_numeric(df[col_pop], errors="coerce"),
        }).dropna(subset=["ymd", "hour", "dong_cd"])

        frames.append(part)

    out = (pd.concat(frames, ignore_index=True)
           .drop_duplicates(subset=["ymd", "dong_cd", "hour"]))
    out.to_sql("pop_snapshot_dong", engine, if_exists="append",
               index=False, method="multi", chunksize=50000)
    
    print("[OK] pop_snapshot_dong:", len(out), "files:", len(files))
#유동인구 로딩
def load_flow_dong_quarterly(engine, quarters_keep=None):
    df = read_csv_auto(PATH_FLOW_DONG)
    df.columns = df.columns.str.strip()
    df = to_str(df, ["기준_년분기_코드","행정동_코드"])

    if quarters_keep is not None:
        df = df[df["기준_년분기_코드"].isin(quarters_keep)]

    out = pd.DataFrame({
        "quarter": df["기준_년분기_코드"],
        "dong_cd": df["행정동_코드"],
        "dong_nm": df["행정동_코드_명"],
        "total_flow": pd.to_numeric(df["총_유동인구_수"], errors="coerce"),
        "male_flow": pd.to_numeric(df["남성_유동인구_수"], errors="coerce"),
        "female_flow": pd.to_numeric(df["여성_유동인구_수"], errors="coerce"),
        "t_00_06_flow": pd.to_numeric(df["시간대_00_06_유동인구_수"], errors="coerce"),
        "t_06_11_flow": pd.to_numeric(df["시간대_06_11_유동인구_수"], errors="coerce"),
        "t_11_14_flow": pd.to_numeric(df["시간대_11_14_유동인구_수"], errors="coerce"),
        "t_14_17_flow": pd.to_numeric(df["시간대_14_17_유동인구_수"], errors="coerce"),
        "t_17_21_flow": pd.to_numeric(df["시간대_17_21_유동인구_수"], errors="coerce"),
        "t_21_24_flow": pd.to_numeric(df["시간대_21_24_유동인구_수"], errors="coerce"),
    }).drop_duplicates(subset=["quarter","dong_cd"])

    out.to_sql("flow_dong_quarterly", engine, if_exists="append", index=False, method="multi", chunksize=20000)
    print("[OK] flow_dong_quarterly:", len(out))
# 지하철역 로딩 
def load_subway_station(engine):
    df = read_csv_auto(PATH_SUBWAY_STATIONS)
    df.columns = df.columns.str.strip()

    df["호선"] = df["호선"].astype(str).str.replace(".0","", regex=False)
    df["역명_n"] = df["역명"].apply(normalize_station_name)

    # 좌표 변환
    lon = pd.to_numeric(df["경도"], errors="coerce").values
    lat = pd.to_numeric(df["위도"], errors="coerce").values
    x5181, y5181 = WGS84_TO_5181.transform(lon, lat)

    out = pd.DataFrame({
        "line": df["호선"].astype(str) + "호선",
        "station_nm": df["역명"].astype(str),
        "station_nm_n": df["역명_n"].astype(str),
        "lat": lat,
        "lon": lon,
        "x5181": x5181,
        "y5181": y5181,
    }).dropna(subset=["station_nm_n","x5181","y5181"]).drop_duplicates(subset=["line","station_nm_n"])

    out.to_sql("subway_station", engine, if_exists="append", index=False, method="multi", chunksize=20000)
    print("[OK] subway_station:", len(out))

def read_csv_with_fallback(path, encodings=("utf-8-sig", "cp949", "euc-kr", "utf-8")):
    last_err = None
    for enc in encodings:
        try:
            # python 엔진 + on_bad_lines 로 컬럼 들쭉날쭉에도 최대한 버팀
            df = pd.read_csv(path, encoding=enc, dtype=str, engine="python", on_bad_lines="skip")
            return df, enc
        except Exception as e:
            last_err = e
    raise last_err

#지하철 이용개수는 역의 활화
def load_card_subway_month(engine):
    files = sorted(glob.glob(PATH_CARD_SUBWAY_GLOB))
    if not files:
        print("[SKIP] CARD_SUBWAY_MONTH 파일 없음 (PATH_CARD_SUBWAY_GLOB 확인)")
        return

    all_rows = []
    for path in files:
        df, enc = read_csv_with_fallback(path)
        # 어떤 인코딩으로 읽혔는지 로그
        print("[DEBUG] CARD file:", os.path.basename(path), "encoding:", enc)

        # dummy 컬럼 추가(가끔 데이터에 빈 컬럼 하나 더 붙는 문제 회피)
        df.columns = df.columns.astype(str).str.strip()

        df = df.loc[:, ~df.columns.str.match(f"^Unnamed")]

        df = df.dropna(axis=1, how="all")

        # 1~8호선만 우선(역좌표가 1~8호선이라 매칭 안정)
        if "노선명" in df.columns:
            df = df[df["노선명"].isin([f"{i}호선" for i in range(1, 9)])].copy()
        else:
            raise KeyError(f"노선명 컬럼이 없습니다. 현재 컬럼: {list(df.columns)}")

        # 컬럼명 변형 대비(승차/하차 컬럼명이 다를 수 있음)
        def find_col(candidates):
            for c in candidates:
                if c in df.columns:
                    return c
            for col in df.columns:
                for key in candidates:
                    if key in col:
                        return col
            return None

        col_date = find_col(["사용일자", "일자", "DATE", "date"])
        col_line = find_col(["노선명", "호선", "line"])
        col_stnm = find_col(["역명", "지하철역", "station"])
        col_ride = find_col(["승차총승객수", "승차", "승차인원"])
        col_algt = find_col(["하차총승객수", "하차", "하차인원"])

        missing = [k for k,v in {
            "사용일자": col_date, "노선명": col_line, "역명": col_stnm,
            "승차": col_ride, "하차": col_algt
        }.items() if v is None]
        if missing:
            raise KeyError(f"CARD_SUBWAY 컬럼 매핑 실패: {missing}\n현재 컬럼: {list(df.columns)}")

        df["역명_n"] = df[col_stnm].apply(normalize_station_name)
        df["yyyymm"] = df[col_date].astype(str).str.slice(0, 6)
        df["ride"] = pd.to_numeric(df[col_ride], errors="coerce")
        df["alight"] = pd.to_numeric(df[col_algt], errors="coerce")

        g = df.groupby(["yyyymm", col_line, "역명_n"], as_index=False).agg(
            ride=("ride","sum"),
            alight=("alight","sum"),
        )
        g["total"] = g["ride"] + g["alight"]
        g["station_nm"] = g["역명_n"]
        g = g.rename(columns={col_line: "line", "역명_n":"station_nm_n"})

        all_rows.append(g[["yyyymm","line","station_nm","station_nm_n","ride","alight","total"]])

    out = pd.concat(all_rows, ignore_index=True).drop_duplicates(subset=["yyyymm","line","station_nm_n"])
    out.to_sql("subway_ridership_month", engine, if_exists="append", index=False, method="multi", chunksize=20000)
    print("[OK] subway_ridership_month:", len(out), "months:", out["yyyymm"].nunique())

#버스
def load_bus_stop_seoul(engine):
    # 전국 파일이 커서 chunk로 서울만 필터
    chunks = []
    for chunk in pd.read_csv(PATH_BUSSTOP, encoding="cp949", chunksize=200000):
        chunk.columns = chunk.columns.str.strip()
        # 도시명에 "서울" 포함된 것만
        mask = chunk["도시명"].astype(str).str.contains(BUS_CITY_KEYWORD, na=False)
        part = chunk[mask].copy()
        if len(part):
            chunks.append(part)

    if not chunks:
        print("[WARN] bus_stop_seoul: 서울 데이터가 0건. BUS_CITY_KEYWORD 확인")
        return

    df = pd.concat(chunks, ignore_index=True)

    lon = pd.to_numeric(df["경도"], errors="coerce").values
    lat = pd.to_numeric(df["위도"], errors="coerce").values
    x5181, y5181 = WGS84_TO_5181.transform(lon, lat)

    out = pd.DataFrame({
        "stop_id": df["정류장번호"].astype(str),
        "stop_nm": df["정류장명"].astype(str),
        "lat": lat,
        "lon": lon,
        "x5181": x5181,
        "y5181": y5181,
    }).dropna(subset=["stop_id","x5181","y5181"]).drop_duplicates(subset=["stop_id"])

    out.to_sql("bus_stop_seoul", engine, if_exists="append", index=False, method="multi", chunksize=20000)
    print("[OK] bus_stop_seoul:", len(out))
#1인 가구
def load_households(engine):
    # 2줄 헤더(분기 라벨 + 항목 라벨) -> MultiIndex로 읽고 flatten
    df = pd.read_csv(PATH_HOUSEHOLDS, encoding="utf-8-sig", header=[0,1])
    # flatten columns: (quarter_label, item)
    new_cols = []
    for a,b in df.columns:
        if a.startswith("동별"):
            new_cols.append(a)  # 동별(1)
        elif b.startswith("동별"):
            new_cols.append(b)
        else:
            new_cols.append(f"{a}|{b}")
    df.columns = new_cols

    # 분기 라벨 (예: "2025 3/4")
    quarter_label = [c.split("|")[0] for c in df.columns if "|" in c][0]

    gu_col = "동별(1)"
    dong_col = "동별(2)"
    total_col = f"{quarter_label}|전체세대"
    one_col = f"{quarter_label}|1인세대"

    out = pd.DataFrame({
        "quarter_label": quarter_label,
        "gu_nm": df[gu_col].astype(str),
        "dong_nm": df[dong_col].astype(str),
        "dong_nm_n": df[dong_col].astype(str).apply(normalize_dong_name),
        "total_hh": pd.to_numeric(df[total_col], errors="coerce"),
        "one_hh": pd.to_numeric(df[one_col], errors="coerce"),
    })

    # 소계/합계 제거하고 동 레벨만
    out = out[(out["dong_nm"] != "소계") & (out["gu_nm"] != "합계")].copy()
    out["one_ratio"] = out["one_hh"] / out["total_hh"]

    out.to_sql("households_dong", engine, if_exists="append", index=False, method="multi", chunksize=20000)
    print("[OK] households_dong:", len(out), "quarter_label:", quarter_label)

def load_store_poi(engine):
    if not os.path.exists(PATH_STORE_POI):
        print("[SKIP] store_poi 없음")
        return

    df = read_csv_auto(PATH_STORE_POI, dtype=str)
    df.columns = df.columns.str.strip()

    lon = pd.to_numeric(df["경도"], errors="coerce").values
    lat = pd.to_numeric(df["위도"], errors="coerce").values
    x5181, y5181 = WGS84_TO_5181.transform(lon, lat)

    out = pd.DataFrame({
        "store_id": df["상가업소번호"].astype(str),
        "store_nm": df["상호명"].astype(str),
        "cat_l_nm": df.get("상권업종대분류명", ""),
        "cat_m_nm": df.get("상권업종중분류명", ""),
        "lon": lon,
        "lat": lat,
        "x5181": x5181,
        "y5181": y5181,
    }).dropna(subset=["store_id","x5181","y5181"]).drop_duplicates(subset=["store_id"])

    out.to_sql("store_poi_seoul", engine, if_exists="append", index=False, method="multi", chunksize=50000)
    print("[OK] store_poi_seoul:", len(out))

# =========================
# 3) 파생 피처: 상권 ↔ (지하철/버스) 접근성
# =========================
#가까운 역, 반경 500m내 역이랑 버스정류장 개수, 버스정류장이랑 역의 활성도
def build_area_accessibility(engine):
    ensure_kdtree()

    area = pd.read_sql("SELECT area_cd, x, y, dong_cd, gu_nm, dong_nm FROM commercial_area", engine)
    st = pd.read_sql("SELECT line, station_nm, station_nm_n, x5181, y5181 FROM subway_station", engine)
    bs = pd.read_sql("SELECT stop_id, x5181, y5181 FROM bus_stop_seoul", engine)

    # 2025 전체 월 평균 승하차(가까운 역에 붙일 값)
    rid = pd.read_sql("""
        SELECT line, station_nm_n, AVG(total) AS total_avg_2025
        FROM subway_ridership_month
        WHERE yyyymm >= '202501' AND yyyymm <= '202512'
        GROUP BY line, station_nm_n
    """, engine)

    # KDTree 구축
    st_xy = st[["x5181","y5181"]].values
    st_tree = cKDTree(st_xy)

    area_xy = area[["x","y"]].values
    dist, idx = st_tree.query(area_xy, k=1)  # 최근접 역

    nearest = st.iloc[idx].reset_index(drop=True)
    out = pd.DataFrame({
        "area_cd": area["area_cd"].values,
        "nearest_line": nearest["line"].values,
        "nearest_station_nm": nearest["station_nm"].values,
        "nearest_station_dist_m": dist.astype(float),
    })

    # 500m 이내 역 개수
    within_st = st_tree.query_ball_point(area_xy, r=500.0)
    out["stations_within_500m"] = [len(lst) for lst in within_st]

    # 500m 이내 버스정류장 개수
    if len(bs) > 0:
        bs_xy = bs[["x5181","y5181"]].values
        bs_tree = cKDTree(bs_xy)
        within_bs = bs_tree.query_ball_point(area_xy, r=500.0)
        out["busstops_within_500m"] = [len(lst) for lst in within_bs]
    else:
        out["busstops_within_500m"] = 0

    # 최근접 역의 2025 월평균 승하차 붙이기(노선+역명 정규화로 매칭)
    out["station_nm_n"] = out["nearest_station_nm"].apply(normalize_station_name)
    out = out.merge(
        rid,
        left_on=["nearest_line","station_nm_n"],
        right_on=["line","station_nm_n"],
        how="left"
    )
    out = out.rename(columns={"total_avg_2025":"near_station_total_avg_2025"})
    out["near_station_total_avg_2025"] = out["near_station_total_avg_2025"].fillna(0)

    out = out[[
        "area_cd","nearest_line","nearest_station_nm","nearest_station_dist_m",
        "stations_within_500m","busstops_within_500m","near_station_total_avg_2025"
    ]]

    out.to_sql("area_accessibility", engine, if_exists="append", index=False, method="multi", chunksize=20000)
    print("[OK] area_accessibility:", len(out))

# =========================
# 4) 골드 뷰 생성 (추천/챗봇이 보는 조인 결과)
# =========================
CREATE_GOLD_VIEW = """
DROP VIEW IF EXISTS gold_area_service_quarter;

CREATE VIEW gold_area_service_quarter AS
SELECT
  s.quarter,
  s.area_cd,
  a.area_nm,
  a.gu_nm,
  a.dong_nm,
  s.service_cd,
  s.service_nm,

  -- 경쟁/생존
  s.store_cnt,
  s.similar_cnt,
  s.franchise_cnt,
  CASE WHEN s.store_cnt > 0 THEN (s.franchise_cnt::double precision / s.store_cnt) ELSE NULL END AS franchise_ratio,
  s.close_rate,
  s.close_cnt,
  s.open_rate,
  s.open_cnt,

  -- 매출(수요)
  sl.sales_amt,
  sl.sales_cnt,
  sl.wkday_amt,
  sl.wkend_amt,

  -- 생존개월(상권변화지표)
  c.change_idx,
  c.change_idx_nm,
  c.op_month_avg,
  c.close_month_avg,

  -- 행정동 유동(분기)
  f.total_flow,
  f.t_11_14_flow,
  f.t_17_21_flow,

  -- 1인가구(동별) : dong명으로 매핑(정규화)
  h.total_hh,
  h.one_hh,
  h.one_ratio,

  -- 역세권/대중교통
  acc.nearest_line,
  acc.nearest_station_nm,
  acc.nearest_station_dist_m,
  acc.stations_within_500m,
  acc.busstops_within_500m,
  acc.near_station_total_avg_2025

FROM store_quarterly s
JOIN commercial_area a
  ON s.area_cd = a.area_cd
LEFT JOIN sales_quarterly sl
  ON s.quarter = sl.quarter AND s.area_cd = sl.area_cd AND s.service_cd = sl.service_cd
LEFT JOIN change_index_quarterly c
  ON s.quarter = c.quarter AND s.area_cd = c.area_cd
LEFT JOIN flow_dong_quarterly f
  ON s.quarter = f.quarter AND a.dong_cd = f.dong_cd
LEFT JOIN households_dong h
  ON h.gu_nm = a.gu_nm AND h.dong_nm_n = REPLACE(a.dong_nm, ' ', '')
LEFT JOIN area_accessibility acc
  ON s.area_cd = acc.area_cd
;
"""

def main():
    if not DB_URL:
        raise RuntimeError("DB_URL이 비어있음. .env 설정을 확인하세요.")

    engine = create_engine(DB_URL)

    # 1) 스키마 생성
    with engine.begin() as conn:
        conn.execute(text(DDL))
    print("[OK] schema created")

    # 2) 먼저 상권영역 적재(기준 테이블)
    load_commercial_area(engine)

    # 3) store 먼저 읽어서 최신 4분기 뽑기
    #    (ONLY_LATEST_4Q=True면 나머지도 그 4분기에 맞춰 필터)
    tmp_store = []
    for p in STORE_FILES:
        if os.path.exists(p):
            d = read_csv_auto(p, usecols=["기준_년분기_코드"])
            tmp_store.append(d)
    if not tmp_store:
        raise FileNotFoundError("점포-상권 파일이 없습니다.")
    q_all = pd.concat(tmp_store, ignore_index=True)["기준_년분기_코드"].astype(str).unique()
    latest4 = pick_latest4_from_quarters(q_all)
    quarters_keep = latest4 if ONLY_LATEST_4Q else None
    print("[INFO] quarters_keep:", quarters_keep)

    # 4) 핵심 분기 테이블들 적재
    load_store_quarterly(engine, quarters_keep=quarters_keep)
    load_sales_quarterly(engine, quarters_keep=quarters_keep)
    load_change_index(engine, quarters_keep=quarters_keep)
    load_flow_dong_quarterly(engine, quarters_keep=quarters_keep)

    # 5) 생활인구(월 스냅샷)
    load_pop_snapshot_dong(engine)

    # 6) 1인가구(세대원수별)
    load_households(engine)

    # 7) 지하철/버스
    load_subway_station(engine)
    load_card_subway_month(engine)
    load_bus_stop_seoul(engine)

    # 8) 파생(역세권/대중교통 접근성)
    build_area_accessibility(engine)

    # 9) (옵션) 실제 상가 POI
    load_store_poi(engine)

    # 10) 골드 뷰 생성
    with engine.begin() as conn:
        conn.execute(text(CREATE_GOLD_VIEW))
    print("[OK] gold_area_service_quarter view created")

    print("\nDONE ✅")

if __name__ == "__main__":
    main()

#RAW CSV 파일들이 깔끔하게 정제된 상태로 DB에 적재