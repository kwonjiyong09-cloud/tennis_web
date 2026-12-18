"""Direct HTTP client for Yongin Public Sports Facilities (publicsports.yongin.go.kr).

Zero external dependencies (Python 3.9+ stdlib only).
Calls Yongin's official reservation endpoints directly without relying on ytcc.info:
- Court list auto-discovery (all pages, e.g. pageIndex=1..6):
  GET https://publicsports.yongin.go.kr/publicsports/sports/selectFcltyRceptResveListU.do
      ?key=4292&pageUnit=8&checkSearchMonthNow=false
      &searchResveType=GNRLRESVE&searchFcltyFieldNm=ITEM_01&pageIndex=<N>
- Court availability per (date, resveId):
  POST https://publicsports.yongin.go.kr/publicsports/sports/selectRegistTimeByChosenDateFcltyRceptResveApply.do
  Form body: dateVal=YYYYMMDD&resveId=<resveId>
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import dataclasses
import datetime
from html.parser import HTMLParser
import http.cookiejar
import json
import pathlib
import re
import threading
import time
from typing import Any, Callable, Sequence
from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request

YONGIN_BASE_URL = "https://publicsports.yongin.go.kr"
TIME_CHECK_URL = (
    f"{YONGIN_BASE_URL}/publicsports/sports/"
    "selectRegistTimeByChosenDateFcltyRceptResveApply.do"
)
APPLY_LIST_REFERER_TEMPLATE = (
    f"{YONGIN_BASE_URL}/publicsports/sports/"
    "selectFcltyRceptResveApplyListU.do?key=4292&searchResveId={resve_id}"
)
RESVE_VIEW_URL_TEMPLATE = (
    f"{YONGIN_BASE_URL}/publicsports/sports/"
    "selectFcltyRceptResveViewU.do?key=4292&resveId={resve_id}"
    "&pageUnit=8&pageIndex=1&checkSearchMonthNow={check_now}"
    "&searchResveType={resve_type}&searchFcltyGu={fclty_gu}"
    "&searchFcltyFieldNm=ITEM_01"
)
TENNIS_LIST_URL_TEMPLATE = (
    f"{YONGIN_BASE_URL}/publicsports/sports/"
    "selectFcltyRceptResveListU.do?key=4292&pageUnit=8"
    "&checkSearchMonthNow={check_now}&searchResveType={resve_type}"
    "&searchFcltyFieldNm=ITEM_01&pageIndex={page_index}"
)
EXTRA_FACILITY_LIST_URL_TEMPLATE = (
    f"{YONGIN_BASE_URL}/publicsports/sports/"
    "selectFcltyRceptResveListU.do?key={key_param}&pageUnit=8"
    "&checkSearchMonthNow={check_now}&searchResveType={resve_type}"
    "&searchFcltyGu={fclty_gu}&searchFcltyFieldNm={field_nm}"
    "&pageIndex={page_index}"
)
# Extra non-ITEM_01 lists to scan for tracked multipurpose tennis courts
# (e.g. 수지구 배수지공원 다목적구장, ITEM_09). RESIDENTRESVE is scanned before
# GNRLRESVE so if both exist for the same month, GNRLRESVE takes precedence.
_EXTRA_FACILITY_DISCOVERY_SPECS: tuple[tuple[str, str, str, str], ...] = (
    ("4290", "RESIDENTRESVE", "BALCGU", "ITEM_09"),
    ("4292", "GNRLRESVE", "BALCGU", "ITEM_09"),
)
NAVER_MAP_BASE_URL = "https://map.naver.com/p/search/"

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
)

KST = datetime.timezone(datetime.timedelta(hours=9))
EVEN_06_22_HOURS: tuple[int, ...] = (6, 8, 10, 12, 14, 16, 18, 20)
EVEN_08_22_HOURS: tuple[int, ...] = (8, 10, 12, 14, 16, 18, 20)
EVEN_08_20_HOURS: tuple[int, ...] = (8, 10, 12, 14, 16, 18)
EVEN_08_18_HOURS: tuple[int, ...] = (8, 10, 12, 14, 16)
ODD_07_21_HOURS: tuple[int, ...] = (7, 9, 11, 13, 15, 17, 19)

_TIME_RANGE_RE = re.compile(
    r"(?P<sh>\d{1,2}):(?P<sm>\d{2})\s*[~-]\s*(?P<eh>\d{1,2}):(?P<em>\d{2})"
)
_SINGLE_TIME_RE = re.compile(r"(?P<sh>\d{1,2}):(?P<sm>\d{2})")
_RESVE_ID_RE = re.compile(r"(?:resveId|searchResveId)\s*=\s*(\d+)")
_ONCLICK_ID_RE = re.compile(
    r"(?:View|Detail|Apply|Resve|selectFclty|fn_[A-Za-z0-9_]+|go[A-Z][A-Za-z0-9_]*)\s*\(\s*['\"]?(\d{4,7})['\"]?"
)
_FCLTY_GU_RE = re.compile(r"searchFcltyGu=([A-Z0-9_]+)")
_RESVE_TYPE_RE = re.compile(r"searchResveType=([A-Z0-9_]+)")
_KEY_PARAM_RE = re.compile(r"[?&]key=(\d+)")
_FIELD_NM_RE = re.compile(r"searchFcltyFieldNm=([A-Z0-9_]+)")
_TRAILING_LOCATION_RE = re.compile(
    r"\s*(?P<district>수지구|기흥구|처인구)\s*,\s*(?P<dong>\S+(?:\s+\S+)?)\s*$"
)
_TRAILING_DISTRICT_RE = re.compile(r"\s+(?P<district>수지구|기흥구|처인구)\s*$")
_LEADING_FEE_TAG_RE = re.compile(r"^(?:\[[^\]]+\]|\((?:유료|무료)\))\s*")
_TRAILING_MONTH_RE = re.compile(r"_(?P<month>\d{1,2})월$")
_USAGE_PERIOD_RE = re.compile(r"이용기간\s*:\s*(\d{4}-\d{2})-\d{2}")
_ZONE_PAREN_COURT_RE = re.compile(
    r"^(?P<venue>.+?)\s*(?P<zone>[A-Za-z0-9]+존)\s*\(\s*(?P<inner>[^)]+)\s*\)$"
)
_PAREN_COURT_RE = re.compile(
    r"^(?P<venue>.+?)\s*\(\s*(?P<court>(?:\d+\.?\s*번?\s*코트|[A-Za-z]\.?\s*코트|장애인\s*코트|다목적\s*구장|코트\s*\d+|\d+-\d+\s*코트))\s*\)$"
)
_TRAILING_COURT_RE = re.compile(
    r"^(?P<venue>.+?)\s*(?P<court>(?:\d+\.?\s*번?\s*코트|[A-Za-z]\.?\s*코트|장애인\s*코트|다목적\s*구장|코트\s*\d+|\d+-\d+\s*코트))$"
)
_NATURAL_SORT_RE = re.compile(r"(\d+)")
_SKIP_LINK_TEXTS = frozenset({
    "상세보기",
    "예약하기",
    "예약신청",
    "자세히보기",
    "신청하기",
    "접수하기",
    "바로가기",
    "보기",
    "일반예약",
    "우선예약",
    "접수중",
    "접수대기",
    "접수마감",
    "접수완료",
    "예약가능",
    "예약마감",
    "신청마감",
    "대기접수",
    "유료",
    "무료",
    "시설분야",
    "자치구",
    "예약구분",
    "검색",
    "전체",
    "구 전체",
})

DISTRICT_BY_GU_CODE: dict[str, str] = {
    "BALCGU": "수지구",
    "SUJIGU": "수지구",
    "GIHEGU": "기흥구",
    "GIHEUNGGU": "기흥구",
    "OFFPOP": "처인구",
    "CHEOINGU": "처인구",
}

GU_CODE_BY_DISTRICT: dict[str, str] = {
    "수지구": "BALCGU",
    "기흥구": "GIHEGU",
    "처인구": "OFFPOP",
}

DISTRICT_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("성복", "수지구"),
    ("수지", "수지구"),
    ("풍덕천", "수지구"),
    ("죽전", "수지구"),
    ("아르피아", "수지구"),
    ("신봉", "수지구"),
    ("상현", "수지구"),
    ("동천", "수지구"),
    ("기흥", "기흥구"),
    ("골드", "기흥구"),
    ("공세", "기흥구"),
    ("남산", "기흥구"),
    ("서농", "기흥구"),
    ("서천", "기흥구"),
    ("영덕", "기흥구"),
    ("신갈", "기흥구"),
    ("신역", "기흥구"),
    ("동백", "기흥구"),
    ("구성", "기흥구"),
    ("보정", "기흥구"),
    ("흥덕", "기흥구"),
    ("언남", "기흥구"),
    ("경찰대", "기흥구"),
    ("처인", "처인구"),
    ("모현", "처인구"),
    ("시립실외", "처인구"),
    ("남동", "처인구"),
    ("삼가", "처인구"),
    ("포곡", "처인구"),
    ("양지", "처인구"),
    ("남사", "처인구"),
    ("원삼", "처인구"),
    ("백암", "처인구"),
    ("이동", "처인구"),
    ("둔전", "처인구"),
)


def _natural_sort_key(text: str) -> tuple[tuple[int, int | str], ...]:
  parts = _NATURAL_SORT_RE.split(text)
  return tuple(
      (0, int(p)) if p.isdigit() else (1, p.lower()) for p in parts if p
  )


@dataclasses.dataclass(frozen=True)
class CourtEntry:
  """One reservable court (`resveId`) on publicsports.yongin.go.kr."""

  resve_id: str
  venue_name: str
  court_name: str
  district: str
  display_name: str = ""
  surface_label: str = "테니스 코트"
  fclty_gu: str = ""
  fclty_field_nm: str = "ITEM_01"
  resve_type: str = "GNRLRESVE"
  check_search_month_now: str = "false"
  slot_duration_hours: int = 2
  valid_start_hours: tuple[int, ...] = EVEN_06_22_HOURS
  schedule_label: str = "짝수시 · 2시간"
  fee_krw: int = 2000
  source: str = "seed"  # "seed" | "discovered" | "custom"
  usage_month: str = ""  # "YYYY-MM" (e.g. "2026-12", "2027-01") or ""
  key_param: str = "4292"

  @property
  def id(self) -> str:
    return self.resve_id

  @property
  def physical_key(self) -> tuple[str, str, str]:
    """Canonical physical court identity independent of monthly resveId."""
    return (self.district, self.venue_name, self.court_name)

  @property
  def resolved_display_name(self) -> str:
    if self.court_name in ("단일코트", "단독코트", ""):
      return self.venue_name
    if self.venue_name:
      return f"{self.venue_name} {self.court_name}"
    if self.display_name:
      return _TRAILING_MONTH_RE.sub("", self.display_name).strip()
    return self.resve_id

  @property
  def booking_url(self) -> str:
    gu_param = f"&searchFcltyGu={self.fclty_gu}" if self.fclty_gu else ""
    return (
        f"{YONGIN_BASE_URL}/publicsports/sports/"
        f"selectFcltyRceptResveViewU.do?key={self.key_param or '4292'}"
        f"&resveId={self.resve_id}"
        "&pageUnit=8&pageIndex=1"
        f"&checkSearchMonthNow={self.check_search_month_now or 'false'}"
        f"&searchResveType={self.resve_type or 'GNRLRESVE'}{gu_param}"
        f"&searchFcltyFieldNm={self.fclty_field_nm or 'ITEM_01'}"
    )

  @property
  def naver_map_url(self) -> str:
    verified = VENUE_NAVER_MAP_URLS.get(self.venue_name)
    if verified:
      return verified
    query = urllib_parse.quote(f"용인 {self.venue_name}")
    return f"{NAVER_MAP_BASE_URL}{query}"

  def to_dict(self) -> dict[str, Any]:
    return {
        "id": self.id,
        "resveId": self.resve_id,
        "displayName": self.resolved_display_name,
        "venueName": self.venue_name,
        "courtName": self.court_name,
        "district": self.district,
        "surfaceLabel": self.surface_label,
        "fcltyGu": self.fclty_gu,
        "resveType": self.resve_type,
        "slotDurationHours": self.slot_duration_hours,
        "validStartHours": list(self.valid_start_hours),
        "scheduleLabel": self.schedule_label,
        "feeKrw": self.fee_krw,
        "bookingUrl": self.booking_url,
        "naverMapUrl": self.naver_map_url,
        "source": self.source,
    }


@dataclasses.dataclass(frozen=True)
class TimeSlot:
  """Normalized reservation slot parsed from Yongin's JSON response."""

  date: str  # YYYY-MM-DD
  start_hour: int
  start_minute: int
  end_hour: int
  end_minute: int
  start_time_label: str
  end_time_label: str
  time_range: str
  resve_id: str
  venue_name: str
  court_name: str
  district: str
  status: str  # "AVAILABLE" | "BOOKED"
  fee_krw: int
  booking_url: str
  naver_map_url: str
  surface_label: str
  display_name: str = ""
  note: str = ""

  def to_dict(self) -> dict[str, Any]:
    return {
        "date": self.date,
        "startHour": self.start_hour,
        "startMinute": self.start_minute,
        "endHour": self.end_hour,
        "endMinute": self.end_minute,
        "startTimeLabel": self.start_time_label,
        "endTimeLabel": self.end_time_label,
        "timeRange": self.time_range,
        "resveId": self.resve_id,
        "displayName": self.display_name or f"{self.venue_name} {self.court_name}",
        "venueName": self.venue_name,
        "courtName": self.court_name,
        "district": self.district,
        "status": self.status,
        "feeKrw": self.fee_krw,
        "bookingUrl": self.booking_url,
        "naverMapUrl": self.naver_map_url,
        "surfaceLabel": self.surface_label,
        "note": self.note,
    }


def infer_district(title: str, fclty_gu: str = "") -> str:
  if fclty_gu in DISTRICT_BY_GU_CODE:
    return DISTRICT_BY_GU_CODE[fclty_gu]
  if "수지구" in title:
    return "수지구"
  if "기흥구" in title:
    return "기흥구"
  if "처인구" in title:
    return "처인구"
  for keyword, district in DISTRICT_KEYWORDS:
    if keyword in title:
      return district
  return "용인시"


def infer_schedule_hours(venue_name: str) -> tuple[tuple[int, ...], str]:
  if "아르피아" in venue_name or "남산" in venue_name:
    return ODD_07_21_HOURS, "홀수시 · 2시간"
  if "배수지공원" in venue_name:
    return EVEN_08_18_HOURS, "짝수시 · 2시간"
  if "모현레스피아" in venue_name:
    return EVEN_08_20_HOURS, "짝수시 · 2시간"
  if any(
      k in venue_name
      for k in ("시립실외", "남사", "둔전", "백암", "양지", "원삼", "포곡")
  ):
    return EVEN_08_22_HOURS, "짝수시 · 2시간"
  return EVEN_06_22_HOURS, "짝수시 · 2시간"


def infer_surface_label(
    venue_name: str, court_name: str = "", context: str = ""
) -> str:
  if "배수지공원" in venue_name:
    return "인조잔디 · 무료"
  if "포곡대교하부" in venue_name and court_name in ("B존(1코트)", "B존(2코트)"):
    return "하드코트"
  if (
      "수지체육공원" in venue_name
      or "시립실외" in venue_name
      or "아르피아" in venue_name
  ):
    return "하드코트"
  if "남산" in venue_name:
    return "인조잔디"
  if "클레이" in context:
    return "클레이"
  if "하드" in context:
    return "하드코트"
  return "인조잔디"


def clean_yongin_title(raw_title: str) -> tuple[str, str]:
  """Cleans Yongin court title and extracts its district.

  Example:
    '[유료]포곡대교하부 테니스장B존(1코트)_12월 처인구, 포곡읍'
      -> ('포곡대교하부 테니스장B존(1코트)_12월', '처인구')
    '(유료) 성복배수지 테니스장6코트_12월 수지구, 풍덕천1동'
      -> ('성복배수지 테니스장6코트_12월', '수지구')
  """
  text = re.sub(r"\s+", " ", raw_title).strip()
  extracted_district = ""

  loc_match = _TRAILING_LOCATION_RE.search(text)
  if loc_match:
    extracted_district = loc_match.group("district")
    text = text[: loc_match.start()].strip()
  else:
    dist_match = _TRAILING_DISTRICT_RE.search(text)
    if dist_match:
      extracted_district = dist_match.group("district")
      text = text[: dist_match.start()].strip()

  text = _LEADING_FEE_TAG_RE.sub("", text).strip()
  text = re.sub(
      r"\s*(?:일반예약|우선예약|접수중|예약가능|예약마감|접수마감)\s*$",
      "",
      text,
  ).strip()
  return text, extracted_district


def _normalize_court_label(raw_court: str) -> str:
  label = re.sub(r"\s+", "", raw_court).replace(".", "")
  # Uppercase single Latin letter prefixes like 'a코트' -> 'A코트'.
  m = re.fullmatch(r"([a-z])(코트)", label)
  if m:
    return f"{m.group(1).upper()}{m.group(2)}"
  return label


def split_venue_and_court(raw_title: str, resve_id: str) -> tuple[str, str]:
  """Splits cleaned Yongin title into grouped (venue_name, court_name)."""
  clean_display, _ = clean_yongin_title(raw_title)
  base = _TRAILING_MONTH_RE.sub("", clean_display).strip()

  # Normalize tracked multipurpose tennis venue so monthly discoveries match
  # the canonical seed court physical_key ("수지구", "배수지공원 다목적구장", "단독코트").
  if "배수지공원" in base and "다목적" in base:
    return "배수지공원 다목적구장", "단독코트"

  zone_match = _ZONE_PAREN_COURT_RE.match(base)
  if zone_match:
    venue = zone_match.group("venue").strip(" -·_")
    zone = zone_match.group("zone").upper()
    inner = _normalize_court_label(zone_match.group("inner"))
    court = f"{zone}({inner})"
  else:
    paren_match = _PAREN_COURT_RE.match(base)
    if paren_match:
      venue = paren_match.group("venue").strip(" -·_")
      court = _normalize_court_label(paren_match.group("court"))
    else:
      trailing_match = _TRAILING_COURT_RE.match(base)
      if trailing_match:
        venue = trailing_match.group("venue").strip(" -·_")
        court = _normalize_court_label(trailing_match.group("court"))
      else:
        venue = base or f"테니스장 {resve_id}"
        court = "단일코트"

  venue = re.sub(r"(?<!\s)테니스장$", " 테니스장", venue)
  return venue, court


def _build_seed_court(resve_id: str, raw_name: str) -> CourtEntry:
  display_name, extracted_district = clean_yongin_title(raw_name)
  venue_name, court_name = split_venue_and_court(raw_name, resve_id)
  district = extracted_district or infer_district(raw_name)
  valid_hours, schedule_label = infer_schedule_hours(venue_name)
  surface_label = infer_surface_label(venue_name, court_name, raw_name)
  fclty_gu = GU_CODE_BY_DISTRICT.get(district, "")
  return CourtEntry(
      resve_id=resve_id,
      venue_name=venue_name,
      court_name=court_name,
      district=district,
      display_name=display_name,
      surface_label=surface_label,
      fclty_gu=fclty_gu,
      valid_start_hours=valid_hours,
      schedule_label=schedule_label,
      source="seed",
      usage_month="2026-12",
  )


# All 48 verified Yongin public tennis courts across pages 1..6 (GNRLRESVE / ITEM_01).
_VERIFIED_YONGIN_COURT_SPECS: tuple[tuple[str, str], ...] = (
    # Page 1
    ("15157", "(유료) 성복배수지 테니스장6코트_12월 수지구, 풍덕천1동"),
    ("15158", "(유료) 성복배수지테니스장 7코트_12월 수지구, 풍덕천1동"),
    ("15138", "[유료]공세동 테니스장_12월 기흥구, 기흥동"),
    ("15137", "[유료]기흥 테니스장(A코트)_12월 기흥구, 영덕2동"),
    ("15136", "[유료]기흥 테니스장(B코트)_12월 기흥구, 영덕2동"),
    ("15135", "[유료]기흥 테니스장(D코트)_12월 기흥구, 영덕2동"),
    ("15331", "[유료]남사 테니스장_12월 처인구, 남사읍"),
    ("15134", "[유료]남산근린공원 테니스장(A코트)_12월 기흥구, 서농동"),
    # Page 2
    ("15133", "[유료]남산근린공원 테니스장(B코트)_12월 기흥구, 서농동"),
    ("15132", "[유료]동백산오름 테니스장(1코트)_12월 기흥구, 동백1동"),
    ("15131", "[유료]동백산오름 테니스장(2코트)_12월 기흥구, 동백1동"),
    ("15130", "[유료]동백산오름 테니스장(3코트)_12월 기흥구, 동백1동"),
    ("15330", "[유료]둔전 테니스장(A코트)_12월 처인구, 포곡읍"),
    ("15329", "[유료]둔전 테니스장(B코트)_12월 처인구, 포곡읍"),
    ("15328", "[유료]모현레스피아 테니스장_12월 처인구, 모현읍"),
    ("15327", "[유료]백암 테니스장(1코트)_12월 처인구, 백암면"),
    # Page 3
    ("15156", "[유료]성복배수지테니스장5코트_12월 수지구, 풍덕천1동"),
    ("15154", "[유료]수지체육공원테니스장B코트_12월 수지구, 풍덕천1동"),
    ("15326", "[유료]시립실외 테니스장(4코트)_12월 처인구, 남동"),
    ("15155", "[유료]신봉고가하부테니스장5코트_12월 수지구, 풍덕천1동"),
    ("15127", "[유료]신역동 테니스장(a.코트)_12월 기흥구, 신갈동"),
    ("15126", "[유료]신역동 테니스장(b코트)_12월 기흥구, 신갈동"),
    ("15125", "[유료]신역동 테니스장(c.코트)_12월 기흥구, 신갈동"),
    ("15124", "[유료]신역동 테니스장(d코트)_12월 기흥구, 신갈동"),
    # Page 4
    ("15150", "[유료]아르피아 테니스장(1코트)_12월 수지구, 죽전2동"),
    ("15151", "[유료]아르피아 테니스장(2코트)_12월 수지구, 죽전2동"),
    ("15152", "[유료]아르피아 테니스장(3코트)_12월 수지구, 죽전2동"),
    ("15153", "[유료]아르피아 테니스장(장애인코트)_12월 수지구, 죽전2동"),
    ("15325", "[유료]양지근린공원 테니스장(1코트)_12월 처인구, 양지면"),
    ("15324", "[유료]양지근린공원 테니스장(2코트)_12월 처인구, 양지면"),
    ("15323", "[유료]양지근린공원 테니스장(3코트)_12월 처인구, 양지면"),
    ("15123", "[유료]용인시립골드 테니스장(1코트)_12월 기흥구, 기흥동"),
    # Page 5
    ("15122", "[유료]용인시립골드 테니스장(2.코트)_12월 기흥구, 기흥동"),
    ("15121", "[유료]용인시립골드 테니스장(3.코트)_12월 기흥구, 기흥동"),
    ("15120", "[유료]용인시립골드 테니스장(4.코트)_12월 기흥구, 기흥동"),
    ("15119", "[유료]용인시립골드 테니스장(5.코트)_12월 기흥구, 기흥동"),
    ("15118", "[유료]용인시립골드 테니스장(6.코트)_12월 기흥구, 기흥동"),
    ("15322", "[유료]원삼 테니스장_12월 처인구, 원삼면"),
    ("15321", "[유료]원삼면 체육시설 테니스장(1코트)_12월 처인구, 원삼면"),
    ("15320", "[유료]원삼면 체육시설 테니스장(2코트)_12월 처인구, 원삼면"),
    # Page 6
    ("15319", "[유료]원삼면 체육시설 테니스장(3코트)_12월 처인구, 원삼면"),
    ("15318", "[유료]포곡 테니스장_12월 처인구, 포곡읍"),
    ("15317", "[유료]포곡대교하부 테니스장B존(1코트)_12월 처인구, 포곡읍"),
    ("15316", "[유료]포곡대교하부 테니스장B존(2코트)_12월 처인구, 포곡읍"),
    ("15313", "[유료]포곡대교하부 테니스장D존(5코트)_12월 처인구, 포곡읍"),
    ("15312", "[유료]포곡대교하부 테니스장D존(6코트)_12월 처인구, 포곡읍"),
    ("15315", "포곡대교하부 테니스장B존(3코트)_12월 처인구, 포곡읍"),
    ("15314", "포곡대교하부 테니스장B존(4코트)_12월 처인구, 포곡읍"),
)

VENUE_NAVER_MAP_URLS: dict[str, str] = {
    "성복배수지 테니스장": "https://map.naver.com/p/entry/place/1888703478",
    "아르피아 테니스장": "https://map.naver.com/p/entry/place/21000402",
    "수지체육공원 테니스장": "https://map.naver.com/p/entry/place/1384838856",
    "신봉고가하부 테니스장": "https://map.naver.com/p/entry/bus-station/55004551?c=18.00,0,0,0,dh",
    "배수지공원 다목적구장": "https://map.naver.com/p/entry/place/19300247",
    "기흥 테니스장": "https://naver.me/FiPngmnF",
    "용인시립골드 테니스장": "https://map.naver.com/p/entry/place/1444942973",
    "공세동 테니스장": "https://map.naver.com/p/entry/place/1623258321",
    "남산근린공원 테니스장": "https://map.naver.com/p/entry/place/21000377",
    "동백산오름 테니스장": "https://map.naver.com/p/entry/place/1144148032",
    "신역동 테니스장": "https://map.naver.com/p/entry/place/1842134880",
    "포곡대교하부 테니스장": "https://map.naver.com/p/search/%EA%B2%BD%EA%B8%B0%EB%8F%84%20%EC%9A%A9%EC%9D%B8%EC%8B%9C%20%EC%B2%98%EC%9D%B8%EA%B5%AC%20%ED%8F%AC%EA%B3%A1%EC%9D%8D%20%EB%91%94%EC%A0%84%EB%A6%AC%20358-5",
    "포곡 테니스장": "https://map.naver.com/p/search/%EA%B2%BD%EA%B8%B0%EB%8F%84%20%EC%9A%A9%EC%9D%B8%EC%8B%9C%20%EC%B2%98%EC%9D%B8%EA%B5%AC%20%ED%8F%AC%EA%B3%A1%EC%9D%8D%20%ED%8F%AC%EA%B3%A1%EB%A1%9C%20258",
    "둔전 테니스장": "https://map.naver.com/p/entry/place/19434876",
    "양지근린공원 테니스장": "https://map.naver.com/p/entry/place/1015634477",
    "원삼 테니스장": "https://map.naver.com/p/entry/place/1726800111",
    "원삼면 체육시설 테니스장": "https://map.naver.com/p/search/%EA%B2%BD%EA%B8%B0%EB%8F%84%20%EC%9A%A9%EC%9D%B8%EC%8B%9C%20%EC%B2%98%EC%9D%B8%EA%B5%AC%20%EC%9B%90%EC%82%BC%EB%A9%B4%20%EB%AA%A9%EC%8B%A0%EB%A6%AC%20910-8",
    "남사 테니스장": "https://map.naver.com/p/search/%EA%B2%BD%EA%B8%B0%EB%8F%84%20%EC%9A%A9%EC%9D%B8%EC%8B%9C%20%EC%B2%98%EC%9D%B8%EA%B5%AC%20%EB%82%A8%EC%82%AC%EC%9D%8D%20%EB%B0%A9%EC%95%84%EB%A1%9C106%EB%B2%88%EA%B8%B8%2038-52",
    "모현레스피아 테니스장": "https://map.naver.com/p/entry/place/20389242",
    "백암 테니스장": "https://map.naver.com/p/entry/place/1168587244",
    "시립실외 테니스장": "https://map.naver.com/p/entry/place/19283311",
}

SEED_COURTS: tuple[CourtEntry, ...] = (
    *(
        _build_seed_court(resve_id, raw_name)
        for resve_id, raw_name in _VERIFIED_YONGIN_COURT_SPECS
    ),
    CourtEntry(
        resve_id="15162",
        venue_name="배수지공원 다목적구장",
        court_name="단독코트",
        district="수지구",
        display_name="배수지공원 다목적구장",
        surface_label="인조잔디 · 무료",
        fclty_gu="",
        fclty_field_nm="ITEM_09",
        valid_start_hours=EVEN_08_18_HOURS,
        schedule_label="짝수시 · 2시간 (08:00~18:00)",
        fee_krw=0,
        source="seed",
        usage_month="2026-12",
    ),
)

# Month-specific entries for courts outside ITEM_01 discovery (e.g. ITEM_09).
SEED_MONTHLY_COURTS: tuple[CourtEntry, ...] = (
    CourtEntry(
        resve_id="15354",
        venue_name="배수지공원 다목적구장",
        court_name="단독코트",
        district="수지구",
        display_name="배수지공원 다목적구장",
        surface_label="인조잔디 · 무료",
        fclty_gu="BALCGU",
        fclty_field_nm="ITEM_09",
        resve_type="RESIDENTRESVE",
        valid_start_hours=EVEN_08_18_HOURS,
        schedule_label="짝수시 · 2시간 (08:00~18:00)",
        fee_krw=0,
        source="seed",
        usage_month="2027-01",
        key_param="4290",
    ),
)


def parse_time_range(
    raw_range: str,
    fallback_start: str = "",
    default_duration_hours: int = 2,
) -> tuple[int, int, int, int] | None:
  """Parses '6:00 ~ 8:00' or '16:00 ~ 18:00' into (sh, sm, eh, em)."""
  match = _TIME_RANGE_RE.search(raw_range or "")
  if match:
    return (
        int(match.group("sh")),
        int(match.group("sm")),
        int(match.group("eh")),
        int(match.group("em")),
    )
  single = _SINGLE_TIME_RE.search(fallback_start or raw_range or "")
  if single:
    sh = int(single.group("sh"))
    sm = int(single.group("sm"))
    return (sh, sm, min(24, sh + default_duration_hours), sm)
  return None


def parse_yongin_day_response(
    payload: dict[str, Any],
    *,
    date_iso: str,
    court: CourtEntry,
) -> list[TimeSlot]:
  """Parses selectRegistTimeByChosenDateFcltyRceptResveApply.do JSON payload.

  - `resveTmList` contains all currently AVAILABLE time blocks.
  - `fcltRceptRsvctmTime` contains BOOKED time blocks (`rsvctmStts == RESVECOMPT`).
  """
  slots_by_start: dict[tuple[int, int], TimeSlot] = {}
  valid_hours = set(court.valid_start_hours)

  # 1. Record booked slots from `fcltRceptRsvctmTime`.
  for item in payload.get("fcltRceptRsvctmTime") or []:
    if not isinstance(item, dict):
      continue
    status_raw = str(item.get("rsvctmStts") or "").upper()
    if "CNCL" in status_raw or "CANCEL" in status_raw:
      continue
    parsed = parse_time_range(
        str(item.get("useTm") or item.get("timeContent") or ""),
        fallback_start=str(item.get("usageBgnTm") or ""),
        default_duration_hours=court.slot_duration_hours,
    )
    if parsed is None:
      continue
    sh, sm, eh, em = parsed
    if valid_hours and sh not in valid_hours:
      continue
    start_lbl = f"{sh:02d}:{sm:02d}"
    end_lbl = f"{eh:02d}:{em:02d}"
    slots_by_start[(sh, sm)] = TimeSlot(
        date=date_iso,
        start_hour=sh,
        start_minute=sm,
        end_hour=eh,
        end_minute=em,
        start_time_label=start_lbl,
        end_time_label=end_lbl,
        time_range=f"{start_lbl} ~ {end_lbl}",
        resve_id=court.resve_id,
        venue_name=court.venue_name,
        court_name=court.court_name,
        district=court.district,
        status="BOOKED",
        fee_krw=court.fee_krw,
        booking_url=court.booking_url,
        naver_map_url=court.naver_map_url,
        surface_label=court.surface_label,
        display_name=court.resolved_display_name,
    )

  # 2. Record available slots from `resveTmList` (takes precedence if present).
  for item in payload.get("resveTmList") or []:
    if not isinstance(item, dict):
      continue
    parsed = parse_time_range(
        str(item.get("timeContent") or ""),
        fallback_start=str(item.get("usageBgnTm") or ""),
        default_duration_hours=court.slot_duration_hours,
    )
    if parsed is None:
      continue
    sh, sm, eh, em = parsed
    start_lbl = f"{sh:02d}:{sm:02d}"
    end_lbl = f"{eh:02d}:{em:02d}"
    slots_by_start[(sh, sm)] = TimeSlot(
        date=date_iso,
        start_hour=sh,
        start_minute=sm,
        end_hour=eh,
        end_minute=em,
        start_time_label=start_lbl,
        end_time_label=end_lbl,
        time_range=f"{start_lbl} ~ {end_lbl}",
        resve_id=court.resve_id,
        venue_name=court.venue_name,
        court_name=court.court_name,
        district=court.district,
        status="AVAILABLE",
        fee_krw=court.fee_krw,
        booking_url=court.booking_url,
        naver_map_url=court.naver_map_url,
        surface_label=court.surface_label,
        display_name=court.resolved_display_name,
        note="야간조명" if sh >= 18 else "",
    )

  return [slots_by_start[k] for k in sorted(slots_by_start)]


def extract_usage_month(raw_title: str, context: str = "") -> str:
  """Extracts 'YYYY-MM' usage month from card context or '_MM월' title suffix."""
  m = _USAGE_PERIOD_RE.search(context or "")
  if m:
    return m.group(1)
  cleaned, _ = clean_yongin_title(raw_title)
  tm = _TRAILING_MONTH_RE.search(cleaned)
  if tm:
    month_num = int(tm.group("month"))
    if 1 <= month_num <= 12:
      today = datetime.datetime.now(tz=KST).date()
      # Handle year rollover cleanly (e.g., Dec -> Jan next year).
      year = today.year
      if month_num < today.month - 6:
        year += 1
      elif month_num > today.month + 6:
        year -= 1
      return f"{year:04d}-{month_num:02d}"
  return ""


class _CardHtmlParser(HTMLParser):
  """Extracts tennis court cards (`resveId` + title + district) from list HTML.

  Handles Yongin's live `<li class="reserve_box_item">` cards (where the title
  lives in `<div class="reserve_title">` and district in `<div class="reserve_position">`)
  as well as direct `<a href="...resveId=15156...">` and `onclick` cards.
  """

  def __init__(self) -> None:
    super().__init__()
    self.entries: list[tuple[str, str, str, str, str, str, str]] = []
    # Track link-level capture.
    self._link_resve_id: str | None = None
    self._link_gu: str = ""
    self._link_type: str = ""
    self._link_key: str = ""
    self._link_field: str = ""
    self._link_title_attr: str = ""
    self._link_texts: list[str] = []
    # Track container (`li`/`tr`/`article`) fallback when link text is generic
    # (e.g. "상세보기" or "예약하기" inside a card whose title is in a sibling element).
    self._container_depth: int = 0
    self._container_tag: str = ""
    self._container_texts: list[str] = []
    self._container_headings: list[str] = []
    self._container_reserve_titles: list[str] = []
    self._container_positions: list[str] = []
    self._container_ids: list[tuple[str, str, str, str, str]] = []
    self._in_heading: bool = False
    self._reserve_title_depth: int = 0
    self._reserve_position_depth: int = 0

  def _reset_container(self, tag: str) -> None:
    self._container_depth = 1
    self._container_tag = tag
    self._container_texts = []
    self._container_headings = []
    self._container_reserve_titles = []
    self._container_positions = []
    self._container_ids = []
    self._reserve_title_depth = 0
    self._reserve_position_depth = 0

  def _extract_id(
      self, attrs: dict[str, str | None]
  ) -> tuple[str | None, str, str, str, str]:
    href = attrs.get("href") or ""
    onclick = attrs.get("onclick") or ""
    data_id = attrs.get("data-resve-id") or attrs.get("data-id") or ""
    combined = f"{href} {onclick}"
    m = _RESVE_ID_RE.search(combined)
    if not m:
      m = _ONCLICK_ID_RE.search(combined)
    resve_id = m.group(1) if m else (data_id if data_id.isdigit() else None)
    if not resve_id:
      return None, "", "", "", ""
    gu_m = _FCLTY_GU_RE.search(combined)
    type_m = _RESVE_TYPE_RE.search(combined)
    key_m = _KEY_PARAM_RE.search(combined)
    field_m = _FIELD_NM_RE.search(combined)
    return (
        resve_id,
        gu_m.group(1) if gu_m else "",
        type_m.group(1) if type_m else "",
        key_m.group(1) if key_m else "",
        field_m.group(1) if field_m else "",
    )

  def handle_starttag(
      self, tag: str, attrs: list[tuple[str, str | None]]
  ) -> None:
    attr_map = dict(attrs)
    cls_lower = (attr_map.get("class") or "").lower()
    cls_tokens = set(cls_lower.split())

    # Always start a clean card scope on Yongin's `<li class="reserve_box_item">`
    # so text from any outer layout/filter <li> can never leak into a card.
    if tag == "li" and "reserve_box_item" in cls_tokens:
      self._reset_container(tag)
      rid, gu, rtype, key_param, field_nm = self._extract_id(attr_map)
      if rid:
        self._container_ids.append((rid, gu, rtype, key_param, field_nm))
    elif self._container_depth == 0 and tag in ("li", "tr", "article"):
      self._reset_container(tag)
      rid, gu, rtype, key_param, field_nm = self._extract_id(attr_map)
      if rid:
        self._container_ids.append((rid, gu, rtype, key_param, field_nm))
    elif self._container_depth > 0 and tag == self._container_tag:
      self._container_depth += 1

    if self._container_depth > 0 and tag == "div":
      if self._reserve_title_depth > 0:
        self._reserve_title_depth += 1
      elif "reserve_title" in cls_tokens:
        self._reserve_title_depth = 1

      if self._reserve_position_depth > 0:
        self._reserve_position_depth += 1
      elif "reserve_position" in cls_tokens:
        self._reserve_position_depth = 1

    if tag in ("h1", "h2", "h3", "h4", "h5", "strong", "dt"):
      self._in_heading = True
    elif tag in ("p", "span", "div") and any(
        k in cls_lower for k in ("tit", "title", "name", "subject")
    ):
      self._in_heading = True

    if tag in ("a", "button"):
      rid, gu, rtype, key_param, field_nm = self._extract_id(attr_map)
      if rid:
        self._link_resve_id = rid
        self._link_gu = gu
        self._link_type = rtype
        self._link_key = key_param
        self._link_field = field_nm
        self._link_title_attr = (attr_map.get("title") or "").strip()
        self._link_texts = []
        if self._container_depth > 0:
          self._container_ids.append((rid, gu, rtype, key_param, field_nm))
    elif tag == "div" and self._container_depth > 0:
      rid, gu, rtype, key_param, field_nm = self._extract_id(attr_map)
      if rid:
        self._container_ids.append((rid, gu, rtype, key_param, field_nm))
    elif tag == "img" and self._link_resve_id:
      alt = (attr_map.get("alt") or "").strip()
      if alt:
        self._link_texts.append(alt)

  def handle_data(self, data: str) -> None:
    text = re.sub(r"\s+", " ", data).strip()
    if not text:
      return
    if self._link_resve_id:
      self._link_texts.append(text)
    if self._container_depth > 0:
      self._container_texts.append(text)
      if self._reserve_position_depth > 0:
        self._container_positions.append(text)
      elif self._reserve_title_depth > 0:
        self._container_reserve_titles.append(text)
      elif self._in_heading:
        self._container_headings.append(text)

  def handle_endtag(self, tag: str) -> None:
    if tag == "div":
      if self._reserve_position_depth > 0:
        self._reserve_position_depth -= 1
      if self._reserve_title_depth > 0:
        self._reserve_title_depth -= 1

    if tag in ("h1", "h2", "h3", "h4", "h5", "strong", "dt", "p", "span", "div"):
      self._in_heading = False

    if tag in ("a", "button") and self._link_resve_id:
      joined = " ".join(self._link_texts).strip() or self._link_title_attr
      context = " ".join(self._container_texts) if self._container_depth > 0 else joined
      cleaned_joined, _ = clean_yongin_title(joined)
      if cleaned_joined and joined not in _SKIP_LINK_TEXTS:
        self.entries.append((
            self._link_resve_id,
            self._link_gu,
            self._link_type,
            self._link_key,
            self._link_field,
            joined,
            context,
        ))
      self._link_resve_id = None
      self._link_texts = []
      self._link_title_attr = ""

    if self._container_depth > 0 and tag == self._container_tag:
      self._container_depth -= 1
      if self._container_depth == 0 and self._container_ids:
        context = " ".join(self._container_texts)
        reserve_title = " ".join(self._container_reserve_titles).strip()
        position_text = " ".join(self._container_positions).strip()
        if reserve_title:
          best_heading = (
              f"{reserve_title} {position_text}".strip()
              if position_text
              else reserve_title
          )
        else:
          candidates = [
              h
              for h in self._container_headings
              if h not in _SKIP_LINK_TEXTS
              and len(clean_yongin_title(h)[0]) >= 3
          ]
          best_heading = ""
          for cand in candidates:
            best_heading = (
                cand if not best_heading else _choose_best_title(best_heading, cand)
            )
        if best_heading:
          for rid, gu, rtype, key_param, field_nm in self._container_ids:
            self.entries.append(
                (rid, gu, rtype, key_param, field_nm, best_heading, context)
            )
        self._container_ids = []
        self._container_texts = []
        self._container_headings = []
        self._container_reserve_titles = []
        self._container_positions = []


def _choose_best_title(existing: str, candidate: str) -> str:
  # Prefer concise court/venue titles containing "테니스" or "코트".
  def score(text: str) -> tuple[int, int, int]:
    cleaned, _ = clean_yongin_title(text)
    if not cleaned or cleaned in _SKIP_LINK_TEXTS:
      return (-1, 0, -999)
    has_tennis = 1 if ("테니스" in cleaned or "코트" in cleaned or "구장" in cleaned) else 0
    reasonable_len = 1 if 3 <= len(cleaned) <= 48 else 0
    return (1, has_tennis + reasonable_len, -abs(len(cleaned) - 18))

  return candidate if score(candidate) > score(existing) else existing


def _is_placeholder_court(entry: CourtEntry) -> bool:
  cleaned = entry.venue_name.strip()
  return (
      not cleaned
      or cleaned in _SKIP_LINK_TEXTS
      or cleaned == f"테니스장 {entry.resve_id}"
  )


def parse_tennis_list_html(
    html: str,
    *,
    check_search_month_now: str = "false",
    default_fclty_field_nm: str = "ITEM_01",
    default_resve_type: str = "GNRLRESVE",
    default_key_param: str = "4292",
    default_fclty_gu: str = "",
) -> list[CourtEntry]:
  """Parses publicsports.yongin.go.kr tennis list HTML into CourtEntry objects."""
  parser = _CardHtmlParser()
  parser.feed(html)

  best_by_id: dict[str, tuple[str, str, str, str, str, str]] = {}
  for (
      resve_id,
      fclty_gu,
      resve_type,
      key_param,
      field_nm,
      raw_title,
      context,
  ) in parser.entries:
    if raw_title in _SKIP_LINK_TEXTS:
      continue
    prev = best_by_id.get(resve_id)
    if prev is None:
      best_by_id[resve_id] = (
          fclty_gu,
          resve_type,
          key_param,
          field_nm,
          raw_title,
          context,
      )
    else:
      best_title = _choose_best_title(prev[4], raw_title)
      best_by_id[resve_id] = (
          prev[0] or fclty_gu,
          prev[1] or resve_type,
          prev[2] or key_param,
          prev[3] or field_nm,
          best_title,
          prev[5] if len(prev[5]) >= len(context) else context,
      )

  courts: list[CourtEntry] = []
  for resve_id, (
      fclty_gu,
      resve_type,
      key_param,
      field_nm,
      raw_title,
      context,
  ) in best_by_id.items():
    display_name, extracted_district = clean_yongin_title(raw_title)
    venue_name, court_name = split_venue_and_court(raw_title, resve_id)
    district = extracted_district or infer_district(
        f"{raw_title} {context}", fclty_gu or default_fclty_gu
    )
    resolved_gu = (
        fclty_gu or default_fclty_gu or GU_CODE_BY_DISTRICT.get(district, "")
    )
    resolved_type = resve_type or default_resve_type
    resolved_key = key_param or default_key_param
    resolved_field = field_nm or default_fclty_field_nm
    valid_hours, schedule_label = infer_schedule_hours(venue_name)
    surface_label = infer_surface_label(venue_name, court_name, context)
    usage_month = extract_usage_month(raw_title, context)
    courts.append(
        CourtEntry(
            resve_id=resve_id,
            venue_name=venue_name,
            court_name=court_name,
            district=district,
            display_name=display_name,
            surface_label=surface_label,
            fclty_gu=resolved_gu,
            fclty_field_nm=resolved_field,
            resve_type=resolved_type,
            check_search_month_now=check_search_month_now,
            valid_start_hours=valid_hours,
            schedule_label=schedule_label,
            source="discovered",
            usage_month=usage_month,
            key_param=resolved_key,
        )
    )
  return courts


def parse_yongin_url_to_court(
    url_or_id: str,
    *,
    venue_name: str = "",
    court_name: str = "",
    district: str = "",
) -> CourtEntry:
  """Builds a CourtEntry from a pasted publicsports.yongin.go.kr URL or resveId."""
  text = url_or_id.strip()
  if text.isdigit():
    resve_id = text
    fclty_gu = ""
    resve_type = "GNRLRESVE"
  else:
    resve_match = _RESVE_ID_RE.search(text)
    if not resve_match:
      raise ValueError(
          "URL에서 resveId를 찾을 수 없습니다. 예: resveId=15156 또는 숫자 ID를 입력하세요."
      )
    resve_id = resve_match.group(1)
    gu_match = _FCLTY_GU_RE.search(text)
    type_match = _RESVE_TYPE_RE.search(text)
    fclty_gu = gu_match.group(1) if gu_match else ""
    resve_type = type_match.group(1) if type_match else "GNRLRESVE"

  final_venue = venue_name.strip() or f"사용자 추가 테니스장 ({resve_id})"
  final_court = court_name.strip() or f"코트 {resve_id}"
  final_district = district.strip() or infer_district(final_venue, fclty_gu)
  valid_hours, schedule_label = infer_schedule_hours(final_venue)
  return CourtEntry(
      resve_id=resve_id,
      venue_name=final_venue,
      court_name=final_court,
      district=final_district,
      fclty_gu=fclty_gu,
      resve_type=resve_type,
      valid_start_hours=valid_hours,
      schedule_label=schedule_label,
      source="custom",
  )


class YonginDirectClient:
  """Thread-safe direct client for publicsports.yongin.go.kr with TTL cache."""

  def __init__(
      self,
      *,
      cache_ttl_seconds: float = 45.0,
      timeout_seconds: float = 12.0,
      max_workers: int = 4,
      custom_courts_path: pathlib.Path | None = None,
      clock: Callable[[], float] = time.monotonic,
  ) -> None:
    self._cache_ttl = cache_ttl_seconds
    self._timeout = timeout_seconds
    self._max_workers = max(1, min(6, max_workers))
    self._clock = clock
    self._custom_courts_path = custom_courts_path

    self._cookie_jar = http.cookiejar.CookieJar()
    self._opener = urllib_request.build_opener(
        urllib_request.HTTPCookieProcessor(self._cookie_jar)
    )
    self._session_lock = threading.Lock()
    self._session_warmed = False

    self._cache_lock = threading.Lock()
    self._slot_cache: dict[tuple[str, str], tuple[float, list[TimeSlot]]] = {}
    self._learned_hours: dict[str, tuple[int, ...]] = {}

    self._courts_lock = threading.Lock()
    self._courts: dict[str, CourtEntry] = {c.resve_id: c for c in SEED_COURTS}
    self._monthly_courts: dict[tuple[str, str, str], dict[str, CourtEntry]] = {}
    for c in (*SEED_COURTS, *SEED_MONTHLY_COURTS):
      if c.usage_month:
        self._monthly_courts.setdefault(c.physical_key, {})[c.usage_month] = c
    self._is_discovering: bool = False
    self._last_discovery_iso: str = ""
    self._last_discovery_error: str = ""
    self._last_discovery_pages: int = 0
    self._last_check_search_month_now: str = "false"
    self._load_custom_courts()

  def _load_custom_courts(self) -> None:
    if not self._custom_courts_path or not self._custom_courts_path.exists():
      return
    try:
      raw = json.loads(self._custom_courts_path.read_text(encoding="utf-8"))
      if not isinstance(raw, list):
        return
      with self._courts_lock:
        for item in raw:
          if not isinstance(item, dict) or not item.get("resveId"):
            continue
          hours = tuple(item.get("validStartHours") or EVEN_06_22_HOURS)
          entry = CourtEntry(
              resve_id=str(item["resveId"]),
              venue_name=str(item.get("venueName") or f"코트 {item['resveId']}"),
              court_name=str(item.get("courtName") or f"코트 {item['resveId']}"),
              district=str(item.get("district") or "용인시"),
              surface_label=str(item.get("surfaceLabel") or "테니스 코트"),
              fclty_gu=str(item.get("fcltyGu") or ""),
              resve_type=str(item.get("resveType") or "GNRLRESVE"),
              slot_duration_hours=int(item.get("slotDurationHours") or 2),
              valid_start_hours=hours,
              schedule_label=str(item.get("scheduleLabel") or "2시간 단위"),
              source="custom",
          )
          self._courts[entry.resve_id] = entry
    except (OSError, ValueError, KeyError):
      pass

  def _save_custom_courts(self) -> None:
    if not self._custom_courts_path:
      return
    with self._courts_lock:
      custom = [
          c.to_dict() for c in self._courts.values() if c.source == "custom"
      ]
    self._custom_courts_path.parent.mkdir(parents=True, exist_ok=True)
    self._custom_courts_path.write_text(
        json.dumps(custom, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

  def add_custom_court(
      self,
      url_or_id: str,
      *,
      venue_name: str = "",
      court_name: str = "",
      district: str = "",
  ) -> CourtEntry:
    entry = parse_yongin_url_to_court(
        url_or_id,
        venue_name=venue_name,
        court_name=court_name,
        district=district,
    )
    with self._courts_lock:
      self._courts[entry.resve_id] = entry
    self._save_custom_courts()
    return entry

  def remove_custom_court(self, resve_id: str) -> bool:
    with self._courts_lock:
      existing = self._courts.get(resve_id)
      if not existing or existing.source != "custom":
        return False
      del self._courts[resve_id]
    self._save_custom_courts()
    return True

  def get_discovery_status(self) -> dict[str, Any]:
    return {
        "isDiscovering": self._is_discovering,
        "lastDiscoveryIso": self._last_discovery_iso,
        "lastDiscoveryError": self._last_discovery_error,
        "pagesScanned": self._last_discovery_pages,
        "checkSearchMonthNow": self._last_check_search_month_now,
        "totalCourts": len(self._courts),
    }

  def list_courts(self) -> list[CourtEntry]:
    with self._courts_lock:
      courts = []
      for c in self._courts.values():
        learned = self._learned_hours.get(c.resve_id)
        if learned:
          is_even = all(h % 2 == 0 for h in learned)
          is_odd = all(h % 2 == 1 for h in learned)
          label = (
              "짝수시 · 2시간"
              if is_even
              else ("홀수시 · 2시간" if is_odd else "2시간 단위")
          )
          courts.append(
              dataclasses.replace(
                  c,
                  valid_start_hours=learned,
                  schedule_label=label,
              )
          )
        else:
          courts.append(c)
    district_rank = {"수지구": 0, "기흥구": 1, "처인구": 2}
    courts.sort(
        key=lambda c: (
            district_rank.get(c.district, 9),
            1 if c.venue_name == "배수지공원 다목적구장" else 0,
            c.venue_name,
            _natural_sort_key(c.court_name),
            int(c.resve_id) if c.resve_id.isdigit() else 999999,
        )
    )
    return courts

  def resolve_court_for_date(
      self, court: CourtEntry, date_iso: str
  ) -> CourtEntry:
    """Returns the month-specific CourtEntry (`resveId`) for `date_iso` if discovered."""
    month_key = date_iso[:7]  # "YYYY-MM"
    with self._courts_lock:
      by_month = self._monthly_courts.get(court.physical_key)
      if not by_month:
        return court
      exact = by_month.get(month_key)
      if exact is not None:
        return exact
    return court

  def discover_courts(
      self,
      *,
      max_pages: int = 16,
      check_search_month_now: str = "false",
      replace_discovered: bool = True,
      include_extra_facilities: bool = True,
  ) -> dict[str, Any]:
    """Auto-discovers all active Yongin tennis courts across pageIndex=1..N.

    Scans both:
    - ITEM_01 (paid tennis courts):
      selectFcltyRceptResveListU.do?key=4292&pageUnit=8&checkSearchMonthNow=false
      &searchResveType=GNRLRESVE&searchFcltyFieldNm=ITEM_01&pageIndex=1..13+
    - Tracked ITEM_09 multipurpose courts (e.g. 수지구 배수지공원 다목적구장)
      under RESIDENTRESVE (key=4290) and GNRLRESVE (key=4292), filtered strictly
      to tracked non-ITEM_01 seed physical keys so unrelated sports courts are
      never added.

    When multiple months (e.g. `_12월`, `_01월`, `_02월`) exist for the same
    physical court, stores each month's `resveId` in `_monthly_courts` so the UI
    shows each physical court once while date queries automatically route to the
    exact month's `resveId` and booking URL.
    """
    check_now = "true" if str(check_search_month_now).lower() == "true" else "false"
    self._is_discovering = True
    discovered_entries: dict[str, CourtEntry] = {}
    pages_scanned = 0
    errors: list[str] = []
    list_headers = {
        "User-Agent": USER_AGENT,
        "Accept": (
            "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
        ),
        "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
    }

    try:
      for page_index in range(1, max_pages + 1):
        url = TENNIS_LIST_URL_TEMPLATE.format(
            page_index=page_index,
            resve_type="GNRLRESVE",
            check_now=check_now,
        )
        req = urllib_request.Request(url, headers=list_headers)
        try:
          with self._opener.open(req, timeout=self._timeout) as resp:
            html = resp.read().decode("utf-8", errors="replace")
        except (urllib_error.URLError, TimeoutError, OSError) as exc:
          errors.append(f"page {page_index}: {exc}")
          break

        pages_scanned += 1
        entries = parse_tennis_list_html(
            html, check_search_month_now=check_now
        )
        new_on_page = [
            e for e in entries if e.resve_id not in discovered_entries
        ]
        if not new_on_page:
          break

        for entry in new_on_page:
          discovered_entries[entry.resve_id] = entry

      # Auto-discover monthly resveIds for tracked non-ITEM_01 facilities
      # (e.g. 배수지공원 다목적구장, ITEM_09) so future months work automatically.
      if include_extra_facilities:
        tracked_extra_keys = {
            c.physical_key for c in SEED_COURTS if c.fclty_field_nm != "ITEM_01"
        }
        extra_max_pages = min(max_pages, 4)
        for key_param, resve_type, fclty_gu, field_nm in _EXTRA_FACILITY_DISCOVERY_SPECS:
          seen_in_spec: set[str] = set()
          for page_index in range(1, extra_max_pages + 1):
            extra_url = EXTRA_FACILITY_LIST_URL_TEMPLATE.format(
                key_param=key_param,
                check_now=check_now,
                resve_type=resve_type,
                fclty_gu=fclty_gu,
                field_nm=field_nm,
                page_index=page_index,
            )
            req = urllib_request.Request(extra_url, headers=list_headers)
            try:
              with self._opener.open(req, timeout=self._timeout) as resp:
                html = resp.read().decode("utf-8", errors="replace")
            except (urllib_error.URLError, TimeoutError, OSError):
              break

            parsed_extra = parse_tennis_list_html(
                html,
                check_search_month_now=check_now,
                default_fclty_field_nm=field_nm,
                default_resve_type=resve_type,
                default_key_param=key_param,
                default_fclty_gu=fclty_gu,
            )
            new_spec_entries = [
                e for e in parsed_extra if e.resve_id not in seen_in_spec
            ]
            if not new_spec_entries:
              break
            for entry in new_spec_entries:
              seen_in_spec.add(entry.resve_id)
              if entry.physical_key in tracked_extra_keys:
                discovered_entries[entry.resve_id] = entry

      if discovered_entries:
        with self._courts_lock:
          if replace_discovered:
            stale_ids = [
                rid
                for rid, c in self._courts.items()
                if c.source == "discovered" and rid not in discovered_entries
            ]
            for rid in stale_ids:
              del self._courts[rid]

          # Map existing physical courts so multi-month resveIds (e.g. Dec & Jan)
          # attach cleanly to their canonical physical court without duplicating rows.
          canonical_by_key: dict[tuple[str, str, str], CourtEntry] = {
              c.physical_key: c for c in self._courts.values()
          }

          for rid, entry in discovered_entries.items():
            if _is_placeholder_court(entry):
              continue

            existing = self._courts.get(rid)
            if existing is not None and existing.source == "seed":
              if not existing.fclty_gu and entry.fclty_gu:
                existing = dataclasses.replace(existing, fclty_gu=entry.fclty_gu)
                self._courts[rid] = existing
              month_key = entry.usage_month or existing.usage_month
              if month_key:
                self._monthly_courts.setdefault(existing.physical_key, {})[
                    month_key
                ] = existing
              continue

            canonical = canonical_by_key.get(entry.physical_key)
            if canonical is not None and canonical.resve_id != rid:
              # Same physical court in another month (e.g., January 01월 resveId).
              enriched = dataclasses.replace(
                  entry,
                  surface_label=canonical.surface_label,
                  valid_start_hours=canonical.valid_start_hours,
                  schedule_label=canonical.schedule_label,
                  fee_krw=canonical.fee_krw,
                  fclty_gu=entry.fclty_gu or canonical.fclty_gu,
              )
              if enriched.usage_month:
                self._monthly_courts.setdefault(canonical.physical_key, {})[
                    enriched.usage_month
                ] = enriched
              continue

            if existing is None or existing.source == "discovered":
              if (
                  existing is not None
                  and _is_placeholder_court(entry)
                  and not _is_placeholder_court(existing)
              ):
                continue
              if existing is not None and not entry.fclty_gu and existing.fclty_gu:
                entry = dataclasses.replace(entry, fclty_gu=existing.fclty_gu)
              self._courts[rid] = entry
              canonical_by_key[entry.physical_key] = entry
              if entry.usage_month:
                self._monthly_courts.setdefault(entry.physical_key, {})[
                    entry.usage_month
                ] = entry

      now_iso = datetime.datetime.now(tz=KST).isoformat(timespec="seconds")
      self._last_discovery_iso = now_iso
      self._last_discovery_error = "; ".join(errors)
      self._last_discovery_pages = pages_scanned
      self._last_check_search_month_now = check_now
      return {
          "discoveredCount": len(discovered_entries),
          "pagesScanned": pages_scanned,
          "checkSearchMonthNow": check_now,
          "totalCourts": len(self._courts),
          "lastDiscoveryIso": now_iso,
          "error": self._last_discovery_error,
      }
    finally:
      self._is_discovering = False

  def _ensure_session_warmed(self, resve_id: str, *, force: bool = False) -> None:
    if self._session_warmed and not force:
      return
    with self._session_lock:
      if self._session_warmed and not force:
        return
      warmup_url = APPLY_LIST_REFERER_TEMPLATE.format(resve_id=resve_id)
      req = urllib_request.Request(
          warmup_url,
          headers={
              "User-Agent": USER_AGENT,
              "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
              "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
          },
      )
      try:
        with self._opener.open(req, timeout=self._timeout) as resp:
          resp.read(4096)
      except (urllib_error.URLError, TimeoutError, OSError):
        pass
      self._session_warmed = True

  def _post_time_check(self, date_iso: str, court: CourtEntry) -> dict[str, Any]:
    date_compact = date_iso.replace("-", "")
    form_body = urllib_parse.urlencode({
        "dateVal": date_compact,
        "resveId": court.resve_id,
    }).encode("utf-8")

    req = urllib_request.Request(
        TIME_CHECK_URL,
        data=form_body,
        method="POST",
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "Origin": YONGIN_BASE_URL,
            "Referer": APPLY_LIST_REFERER_TEMPLATE.format(
                resve_id=court.resve_id
            ),
            "X-Requested-With": "XMLHttpRequest",
        },
    )

    with self._opener.open(req, timeout=self._timeout) as resp:
      raw_bytes = resp.read()
    text = raw_bytes.decode("utf-8", errors="replace")
    payload = json.loads(text)
    if not isinstance(payload, dict):
      raise ValueError(f"Unexpected JSON response for resveId={court.resve_id}")
    return payload

  def _fetch_one_raw(self, date_iso: str, court: CourtEntry) -> list[TimeSlot]:
    self._ensure_session_warmed(court.resve_id)
    try:
      payload = self._post_time_check(date_iso, court)
    except json.JSONDecodeError:
      # Re-warm JSESSIONID once in case Tomcat expired the session.
      self._ensure_session_warmed(court.resve_id, force=True)
      try:
        payload = self._post_time_check(date_iso, court)
      except json.JSONDecodeError as exc:
        raise ValueError(
            "용인시 서버가 JSON 대신 HTML을 반환했습니다 (접속 대기열 또는 세션 오류 가능)"
        ) from exc

    slots = parse_yongin_day_response(payload, date_iso=date_iso, court=court)
    return slots

  def fetch_day(
      self,
      date_iso: str,
      court: CourtEntry,
      *,
      force_refresh: bool = False,
  ) -> list[TimeSlot]:
    key = (date_iso, court.resve_id)
    now = self._clock()
    if not force_refresh:
      with self._cache_lock:
        cached = self._slot_cache.get(key)
        if cached is not None and (now - cached[0]) < self._cache_ttl:
          return list(cached[1])

    slots = self._fetch_one_raw(date_iso, court)
    with self._cache_lock:
      self._slot_cache[key] = (self._clock(), list(slots))
    return slots

  def query_availability(
      self,
      *,
      dates: Sequence[str],
      resve_ids: Sequence[str],
      start_hours: Sequence[int] | None = None,
      only_available: bool = False,
      force_refresh: bool = False,
  ) -> dict[str, Any]:
    """Fetches real-time availability across multiple dates & courts in parallel."""
    normalized_dates = sorted({d.strip() for d in dates if d.strip()})
    for d in normalized_dates:
      datetime.date.fromisoformat(d)

    all_courts = {c.resve_id: c for c in self.list_courts()}
    target_courts = [all_courts[rid] for rid in resve_ids if rid in all_courts]
    if not target_courts and not resve_ids:
      target_courts = list(all_courts.values())

    hour_filter = set(start_hours) if start_hours else None

    tasks: list[tuple[str, CourtEntry, CourtEntry]] = [
        (date_iso, court, self.resolve_court_for_date(court, date_iso))
        for date_iso in normalized_dates
        for court in target_courts
    ]

    all_slots: list[TimeSlot] = []
    errors: list[dict[str, str]] = []

    if tasks:
      with ThreadPoolExecutor(max_workers=self._max_workers) as pool:
        future_map = {
            pool.submit(
                self.fetch_day,
                date_iso,
                resolved_court,
                force_refresh=force_refresh,
            ): (date_iso, canonical_court, resolved_court)
            for date_iso, canonical_court, resolved_court in tasks
        }
        for future in as_completed(future_map):
          date_iso, canonical_court, resolved_court = future_map[future]
          try:
            fetched_slots = future.result()
            if resolved_court.resve_id != canonical_court.resve_id:
              # Keep the month-specific booking_url while aligning resve_id
              # with the canonical court selected in the UI.
              fetched_slots = [
                  dataclasses.replace(s, resve_id=canonical_court.resve_id)
                  for s in fetched_slots
              ]
            all_slots.extend(fetched_slots)
          except Exception as exc:  # pylint: disable=broad-exception-caught
            errors.append({
                "date": date_iso,
                "resveId": resolved_court.resve_id,
                "courtLabel": (
                    f"{canonical_court.venue_name} {canonical_court.court_name}"
                ),
                "error": str(exc),
            })

    observed_hours: set[int] = set()
    filtered_slots: list[TimeSlot] = []
    available_count = 0

    for slot in all_slots:
      if hour_filter is not None and slot.start_hour not in hour_filter:
        continue
      observed_hours.add(slot.start_hour)
      if slot.status == "AVAILABLE":
        available_count += 1
      elif only_available:
        continue
      filtered_slots.append(slot)

    court_order = {c.resve_id: idx for idx, c in enumerate(target_courts)}
    filtered_slots.sort(
        key=lambda s: (
            s.date,
            court_order.get(s.resve_id, 9999),
            s.start_hour,
            s.start_minute,
        )
    )

    return {
        "slots": [s.to_dict() for s in filtered_slots],
        "totalSlotCount": len(filtered_slots),
        "availableSlotCount": available_count,
        "queriedDates": normalized_dates,
        "queriedHours": sorted(observed_hours),
        "fetchedAtIso": datetime.datetime.now(tz=KST).isoformat(
            timespec="seconds"
        ),
        "source": "publicsports.yongin.go.kr",
        "errors": errors,
    }
