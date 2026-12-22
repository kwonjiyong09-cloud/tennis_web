"""Unit tests for the zero-dependency Yongin direct client and HTTP server."""

from __future__ import annotations

import io
import json
import os
import pathlib
import tempfile
import threading
import unittest
from urllib import error as urllib_error
from urllib import request as urllib_request

import server
import yongin_client

# Exact real JSON payload captured from publicsports.yongin.go.kr
# POST /publicsports/sports/selectRegistTimeByChosenDateFcltyRceptResveApply.do
# Body: dateVal=20261204&resveId=15156
REAL_SEONGBOK_5_20261204_PAYLOAD = {
    "resveTmList": [
        {
            "usageBgnTm": "16:00",
            "timeContent": "16:00 ~ 18:00",
            "timeType": "T",
        }
    ],
    "formatedDate": "2026-12-04",
    "lmttApp": 1,
    "formatedDay": "금요일",
    "fcltRceptRsvctmTime": [
        {
            "timeId": 392273,
            "rsvctmId": 391030,
            "useDe": "20261204",
            "useTm": "18:00 ~ 20:00",
            "rsvctmStts": "RESVECOMPT",
            "frstRegisterNmApply": "",
            "frstRegisterPnttm": "20261117090013",
            "doneEncrypt": False,
            "doneDecrypt": False,
            "toListIndex": 1,
        },
        {
            "timeId": 392475,
            "rsvctmId": 391232,
            "useDe": "20261204",
            "useTm": "12:00 ~ 14:00",
            "rsvctmStts": "RESVECOMPT",
            "frstRegisterNmApply": "",
            "frstRegisterPnttm": "20261117090104",
            "doneEncrypt": False,
            "doneDecrypt": False,
            "toListIndex": 1,
        },
        {
            "timeId": 392588,
            "rsvctmId": 391345,
            "useDe": "20261204",
            "useTm": "10:00 ~ 12:00",
            "rsvctmStts": "RESVECOMPT",
            "frstRegisterNmApply": "",
            "frstRegisterPnttm": "20261117090131",
            "doneEncrypt": False,
            "doneDecrypt": False,
            "toListIndex": 1,
        },
        {
            "timeId": 393375,
            "rsvctmId": 392132,
            "useDe": "20261204",
            "useTm": "14:00 ~ 16:00",
            "rsvctmStts": "RESVECOMPT",
            "frstRegisterNmApply": "",
            "frstRegisterPnttm": "20261117090200",
            "doneEncrypt": False,
            "doneDecrypt": False,
            "toListIndex": 1,
        },
        {
            "timeId": 393401,
            "rsvctmId": 392158,
            "useDe": "20261204",
            "useTm": "6:00 ~ 8:00",
            "rsvctmStts": "RESVECOMPT",
            "frstRegisterNmApply": "",
            "frstRegisterPnttm": "20261117090211",
            "doneEncrypt": False,
            "doneDecrypt": False,
            "toListIndex": 1,
        },
        {
            "timeId": 393402,
            "rsvctmId": 392159,
            "useDe": "20261204",
            "useTm": "8:00 ~ 10:00",
            "rsvctmStts": "RESVECOMPT",
            "frstRegisterNmApply": "",
            "frstRegisterPnttm": "20261117090222",
            "doneEncrypt": False,
            "doneDecrypt": False,
            "toListIndex": 1,
        },
        {
            "timeId": 393403,
            "rsvctmId": 392160,
            "useDe": "20261204",
            "useTm": "20:00 ~ 22:00",
            "rsvctmStts": "RESVECOMPT",
            "frstRegisterNmApply": "",
            "frstRegisterPnttm": "20261117090233",
            "doneEncrypt": False,
            "doneDecrypt": False,
            "toListIndex": 1,
        },
    ],
}


class _FakeHTTPResponse(io.BytesIO):
  """Minimal context-manager HTTP response for fake urllib opener."""

  def __enter__(self) -> "_FakeHTTPResponse":
    return self

  def __exit__(self, *args) -> None:
    self.close()


class _FakeOpener:
  """Programmable fake urllib opener capturing every outbound request."""

  def __init__(self, handler) -> None:
    self._handler = handler
    self.requests: list[urllib_request.Request] = []

  def open(self, req: urllib_request.Request, timeout: float = 12.0):
    self.requests.append(req)
    body = self._handler(req)
    if isinstance(body, str):
      body = body.encode("utf-8")
    return _FakeHTTPResponse(body)


class ParseYonginPayloadTest(unittest.TestCase):

  def test_exact_real_seongbok_5_payload(self):
    court = next(c for c in yongin_client.SEED_COURTS if c.resve_id == "15156")
    self.assertEqual(court.venue_name, "성복배수지 테니스장")
    self.assertEqual(court.court_name, "5코트")

    slots = yongin_client.parse_yongin_day_response(
        REAL_SEONGBOK_5_20261204_PAYLOAD,
        date_iso="2026-12-04",
        court=court,
    )

    self.assertEqual(len(slots), 8)
    self.assertEqual(
        [s.start_hour for s in slots], [6, 8, 10, 12, 14, 16, 18, 20]
    )
    self.assertEqual(slots[0].time_range, "06:00 ~ 08:00")
    self.assertEqual(slots[-1].time_range, "20:00 ~ 22:00")

    available = [s for s in slots if s.status == "AVAILABLE"]
    booked = [s for s in slots if s.status == "BOOKED"]
    self.assertEqual(len(available), 1)
    self.assertEqual(len(booked), 7)
    self.assertEqual(available[0].time_range, "16:00 ~ 18:00")
    self.assertEqual(available[0].resve_id, "15156")
    self.assertIn("resveId=15156", available[0].booking_url)

  def test_all_48_seed_courts_cleaned_and_categorized(self):
    courts = yongin_client.SEED_COURTS
    self.assertEqual(len(courts), 49)
    by_id = {c.resve_id: c for c in courts}
    self.assertEqual(len(by_id), 49)

    # Every court belongs strictly to 수지구 / 기흥구 / 처인구 and has no trailing
    # location suffix or fee tag in display_name / venue_name / court_name.
    district_counts = {"수지구": 0, "기흥구": 0, "처인구": 0}
    for c in courts:
      self.assertIn(c.district, district_counts)
      district_counts[c.district] += 1
      for field in (c.display_name, c.venue_name, c.court_name):
        self.assertNotIn("[유료]", field)
        self.assertNotIn("(유료)", field)
        self.assertNotIn("처인구,", field)
        self.assertNotIn("수지구,", field)
        self.assertNotIn("기흥구,", field)
        self.assertNotIn("풍덕천1동", field)
        self.assertNotIn("포곡읍", field)

    self.assertEqual(district_counts, {"수지구": 10, "기흥구": 19, "처인구": 20})

    # Verify 배수지공원 다목적구장 (수지구, 무료, ITEM_09)
    c_15162 = by_id["15162"]
    self.assertEqual(c_15162.venue_name, "배수지공원 다목적구장")
    self.assertEqual(c_15162.court_name, "단독코트")
    self.assertEqual(c_15162.district, "수지구")
    self.assertEqual(c_15162.surface_label, "인조잔디 · 무료")
    self.assertEqual(c_15162.fee_krw, 0)
    self.assertEqual(
        c_15162.booking_url,
        "https://publicsports.yongin.go.kr/publicsports/sports/"
        "selectFcltyRceptResveViewU.do?key=4292&resveId=15162"
        "&pageUnit=8&pageIndex=1&checkSearchMonthNow=false"
        "&searchResveType=GNRLRESVE&searchFcltyFieldNm=ITEM_09",
    )

    # Verify exact requested example: 포곡대교하부 테니스장B존(4코트)_12월 -> 처인구
    c_15314 = by_id["15314"]
    self.assertEqual(c_15314.display_name, "포곡대교하부 테니스장B존(4코트)_12월")
    self.assertEqual(c_15314.venue_name, "포곡대교하부 테니스장")
    self.assertEqual(c_15314.court_name, "B존(4코트)")
    self.assertEqual(c_15314.district, "처인구")

    # Verify tricky real-world patterns: B코트, a.코트, 2.코트, 장애인코트, 단일코트
    self.assertEqual(by_id["15154"].venue_name, "수지체육공원 테니스장")
    self.assertEqual(by_id["15154"].court_name, "B코트")
    self.assertEqual(by_id["15154"].district, "수지구")
    self.assertEqual(by_id["15154"].surface_label, "하드코트")

    self.assertEqual(by_id["15326"].venue_name, "시립실외 테니스장")
    self.assertEqual(by_id["15326"].court_name, "4코트")
    self.assertEqual(by_id["15326"].surface_label, "하드코트")

    self.assertEqual(by_id["15155"].venue_name, "신봉고가하부 테니스장")
    self.assertEqual(by_id["15155"].court_name, "5코트")

    self.assertEqual(by_id["15127"].venue_name, "신역동 테니스장")
    self.assertEqual(by_id["15127"].court_name, "A코트")
    self.assertEqual(by_id["15127"].district, "기흥구")

    self.assertEqual(by_id["15122"].venue_name, "용인시립골드 테니스장")
    self.assertEqual(by_id["15122"].court_name, "2코트")

    self.assertEqual(by_id["15153"].venue_name, "아르피아 테니스장")
    self.assertEqual(by_id["15153"].court_name, "장애인코트")
    self.assertEqual(
        by_id["15153"].valid_start_hours, yongin_client.ODD_07_21_HOURS
    )

    self.assertEqual(by_id["15138"].venue_name, "공세동 테니스장")
    self.assertEqual(by_id["15138"].court_name, "단일코트")
    self.assertEqual(by_id["15138"].surface_label, "인조잔디")

    self.assertEqual(by_id["15119"].surface_label, "인조잔디")
    self.assertEqual(by_id["15118"].surface_label, "인조잔디")
    self.assertEqual(by_id["15317"].surface_label, "하드코트")
    self.assertEqual(by_id["15316"].surface_label, "하드코트")
    self.assertEqual(by_id["15315"].surface_label, "인조잔디")
    self.assertEqual(by_id["15314"].surface_label, "인조잔디")
    self.assertEqual(
        by_id["15134"].valid_start_hours, yongin_client.ODD_07_21_HOURS
    )
    self.assertEqual(by_id["15134"].surface_label, "인조잔디")
    self.assertEqual(by_id["15133"].surface_label, "인조잔디")

    # Verify all 3 Seongbok courts group under the exact same venue_name
    seongbok_venues = {
        by_id[rid].venue_name for rid in ("15156", "15157", "15158")
    }
    self.assertEqual(seongbok_venues, {"성복배수지 테니스장"})


class ParseHtmlDiscoveryTest(unittest.TestCase):

  def test_parses_href_onclick_and_card_heading_patterns(self):
    html = """
    <ul class="facility-list">
      <li>
        <a href="/publicsports/sports/selectFcltyRceptResveViewU.do?key=4292&amp;resveId=15156&amp;searchFcltyGu=BALCGU&amp;searchResveType=GNRLRESVE">
          성복배수지테니스장 5코트
        </a>
      </li>
      <li>
        <h4 class="tit">수지체육공원 테니스장 1코트</h4>
        <span class="meta">수지구 인조잔디</span>
        <button onclick="fn_selectFcltyView('15154')">예약하기</button>
      </li>
      <li onclick="goView('15201')">
        <strong class="title">아르피아 테니스장 2코트</strong>
        <span>수지구 하드코트</span>
      </li>
    </ul>
    """
    courts = yongin_client.parse_tennis_list_html(html)
    by_id = {c.resve_id: c for c in courts}

    self.assertEqual(set(by_id.keys()), {"15156", "15154", "15201"})
    self.assertEqual(by_id["15156"].venue_name, "성복배수지 테니스장")
    self.assertEqual(by_id["15156"].court_name, "5코트")
    self.assertEqual(by_id["15156"].district, "수지구")
    self.assertEqual(by_id["15156"].fclty_gu, "BALCGU")
    self.assertEqual(
        by_id["15156"].valid_start_hours, yongin_client.EVEN_06_22_HOURS
    )

    self.assertEqual(by_id["15154"].venue_name, "수지체육공원 테니스장")
    self.assertEqual(by_id["15154"].court_name, "1코트")
    self.assertEqual(by_id["15154"].district, "수지구")

    self.assertEqual(by_id["15201"].venue_name, "아르피아 테니스장")
    self.assertEqual(by_id["15201"].court_name, "2코트")
    self.assertEqual(by_id["15201"].surface_label, "하드코트")
    self.assertEqual(
        by_id["15201"].valid_start_hours, yongin_client.ODD_07_21_HOURS
    )

  def test_skips_status_badge_links_and_preserves_seed_court_names(self):
    # Live Yongin HTML may put status text ("접수중", "일반예약") inside links.
    html = """
    <ul class="facility-list">
      <li>
        <a href="selectFcltyRceptResveViewU.do?key=4292&amp;resveId=15157">접수중</a>
      </li>
      <li>
        <a href="selectFcltyRceptResveViewU.do?key=4292&amp;resveId=15314">일반예약</a>
      </li>
      <li>
        <h4 class="tit">[유료]신갈 신규 테니스장(1코트)_1월 기흥구, 신갈동</h4>
        <a href="selectFcltyRceptResveViewU.do?key=4292&amp;resveId=29999">접수중</a>
      </li>
    </ul>
    """
    parsed = yongin_client.parse_tennis_list_html(html)
    parsed_by_id = {c.resve_id: c for c in parsed}
    self.assertIn("29999", parsed_by_id)
    self.assertEqual(parsed_by_id["29999"].venue_name, "신갈 신규 테니스장")
    self.assertEqual(parsed_by_id["29999"].court_name, "1코트")
    self.assertEqual(parsed_by_id["29999"].district, "기흥구")

    # Even if discovery yields degraded HTML for a seed court, seed names stay intact.
    degraded_html = """
    <ul>
      <li><a href="selectFcltyRceptResveViewU.do?key=4292&amp;resveId=15157">[유료] 접수중</a></li>
      <li><a href="selectFcltyRceptResveViewU.do?key=4292&amp;resveId=15314">포곡대교하부</a></li>
      <li><a href="selectFcltyRceptResveViewU.do?key=4292&amp;resveId=15150">아르피아</a></li>
    </ul>
    """
    client = yongin_client.YonginDirectClient()
    client._opener = _FakeOpener(lambda _req: degraded_html)
    client.discover_courts(max_pages=2)
    courts_by_id = {c.resve_id: c for c in client.list_courts()}

    self.assertEqual(courts_by_id["15157"].venue_name, "성복배수지 테니스장")
    self.assertEqual(courts_by_id["15157"].court_name, "6코트")
    self.assertEqual(courts_by_id["15157"].district, "수지구")

    self.assertEqual(courts_by_id["15314"].venue_name, "포곡대교하부 테니스장")
    self.assertEqual(courts_by_id["15314"].court_name, "B존(4코트)")
    self.assertEqual(courts_by_id["15314"].district, "처인구")

    self.assertEqual(courts_by_id["15150"].venue_name, "아르피아 테니스장")
    self.assertEqual(courts_by_id["15150"].court_name, "1코트")
    self.assertEqual(
        courts_by_id["15150"].valid_start_hours, yongin_client.ODD_07_21_HOURS
    )

  def test_live_yongin_reserve_box_item_and_january_multi_month_routing(self):
    # Exact live HTML pattern observed on publicsports.yongin.go.kr (Dec + Jan).
    live_html = """
    <ul class="search_filter">
      <li><span class="tit">시설분야</span></li>
    </ul>
    <ul class="reserve_box_list">
      <li class="reserve_box_item">
        <div class="reserve_img">
          <span class="facility_item">테니스</span>
          <span class="above_item">일반예약</span>
        </div>
        <div class="reserve_con">
          <button class="reserve_state type2 popup_btn">접수중</button>
          <div class="reserve_title">
            [유료]용인시립골드 테니스장(4.코트)_12월
            <div class="reserve_position">기흥구, 기흥동</div>
          </div>
          <ul class="bu">
            <li>접수기간 : 2026-11-20 ~ 2026-12-31</li>
            <li>이용기간 : 2026-12-01 ~ 2026-12-31</li>
          </ul>
          <div class="btn_wrap">
            <a href="./selectFcltyRceptResveViewU.do?key=4292&amp;resveId=15120&amp;searchFcltyGu=GIHEGU&amp;searchFcltyFieldNm=ITEM_01" class="btn small">상세보기</a>
          </div>
        </div>
      </li>
      <li class="reserve_box_item">
        <div class="reserve_con">
          <button class="reserve_state type2 popup_btn">접수대기</button>
          <div class="reserve_title">
            [유료]공세동 테니스장_01월
            <div class="reserve_position">기흥구, 기흥동</div>
          </div>
          <ul class="bu">
            <li>접수기간 : 2026-12-20 ~ 2027-01-31</li>
            <li>이용기간 : 2027-01-01 ~ 2027-01-31</li>
          </ul>
          <div class="btn_wrap">
            <a href="./selectFcltyRceptResveViewU.do?key=4292&amp;resveId=15488&amp;searchFcltyGu=GIHEGU&amp;searchFcltyFieldNm=ITEM_01" class="btn small">상세보기</a>
          </div>
        </div>
      </li>
    </ul>
    """
    parsed = yongin_client.parse_tennis_list_html(live_html)
    by_id = {c.resve_id: c for c in parsed}
    self.assertEqual(set(by_id.keys()), {"15120", "15488"})
    self.assertEqual(by_id["15120"].venue_name, "용인시립골드 테니스장")
    self.assertEqual(by_id["15120"].court_name, "4코트")
    self.assertEqual(by_id["15120"].district, "기흥구")
    self.assertEqual(by_id["15120"].usage_month, "2026-12")

    self.assertEqual(by_id["15488"].venue_name, "공세동 테니스장")
    self.assertEqual(by_id["15488"].court_name, "단일코트")
    self.assertEqual(by_id["15488"].district, "기흥구")
    self.assertEqual(by_id["15488"].fclty_gu, "GIHEGU")
    self.assertEqual(by_id["15488"].usage_month, "2027-01")

    # Discovery attaches January resveId=15488 to canonical 공세동 (15138)
    # without creating duplicate sidebar rows or "시설분야".
    seen_post_bodies: list[str] = []

    def handler(req: urllib_request.Request) -> str:
      if req.get_method() == "POST":
        body = (req.data or b"").decode("utf-8")
        seen_post_bodies.append(body)
        return json.dumps(REAL_SEONGBOK_5_20261204_PAYLOAD)
      if "selectFcltyRceptResveListU.do" in req.full_url:
        return live_html
      return "<html>ok</html>"

    client = yongin_client.YonginDirectClient()
    client._opener = _FakeOpener(handler)
    client.discover_courts(max_pages=2)

    all_courts = client.list_courts()
    self.assertEqual(len(all_courts), len(yongin_client.SEED_COURTS))
    self.assertFalse(any(c.venue_name == "시설분야" for c in all_courts))

    # Query Dec + Jan dates for canonical 공세동 (15138) -> routes Dec->15138, Jan->15488!
    avail = client.query_availability(
        dates=["2026-12-20", "2027-01-05"],
        resve_ids=["15138"],
        only_available=True,
    )
    self.assertTrue(any("dateVal=20261220&resveId=15138" in b for b in seen_post_bodies))
    self.assertTrue(any("dateVal=20270105&resveId=15488" in b for b in seen_post_bodies))

    slots_by_date = {s["date"]: s for s in avail["slots"]}
    self.assertEqual(slots_by_date["2026-12-20"]["resveId"], "15138")
    self.assertIn("resveId=15138", slots_by_date["2026-12-20"]["bookingUrl"])
    self.assertEqual(slots_by_date["2027-01-05"]["resveId"], "15138")
    self.assertIn("resveId=15488", slots_by_date["2027-01-05"]["bookingUrl"])

    # Verify 배수지공원 다목적구장 (15162 Dec -> 15354 Jan, key=4290, RESIDENTRESVE).
    baesuji_avail = client.query_availability(
        dates=["2026-12-20", "2027-01-05"],
        resve_ids=["15162"],
        only_available=True,
    )
    b_by_date = {s["date"]: s for s in baesuji_avail["slots"]}
    self.assertIn("resveId=15162", b_by_date["2026-12-20"]["bookingUrl"])
    self.assertIn("resveId=15354", b_by_date["2027-01-05"]["bookingUrl"])
    self.assertIn("key=4290", b_by_date["2027-01-05"]["bookingUrl"])
    self.assertIn("searchResveType=RESIDENTRESVE", b_by_date["2027-01-05"]["bookingUrl"])


class DirectClientTest(unittest.TestCase):

  def test_six_page_discovery_stops_when_no_new_ids(self):
    def fake_handler(req: urllib_request.Request) -> str:
      url = req.full_url
      self.assertIn("searchFcltyFieldNm=ITEM_01", url)
      self.assertIn("searchResveType=GNRLRESVE", url)
      page = int(url.split("pageIndex=")[1].split("&")[0])
      if page <= 6:
        # 8 courts per page across 6 pages = 48 courts
        base_id = 20100 + (page - 1) * 8
        items = []
        for idx in range(8):
          rid = base_id + idx
          items.append(
              f'<li><a href="selectFcltyRceptResveViewU.do?key=4292&resveId={rid}">'
              f"[유료]기흥레스피아 테니스장({page}-{idx + 1}코트)_12월 기흥구, 영덕2동</a></li>"
          )
        return "<ul>" + "".join(items) + "</ul>"
      # Page 7 repeats page 6 (common eGovFrame pagination behavior)
      return (
          '<ul><li><a href="selectFcltyRceptResveViewU.do?key=4292&resveId=20140">'
          "[유료]기흥레스피아 테니스장(6-1코트)_12월 기흥구, 영덕2동</a></li></ul>"
      )

    client = yongin_client.YonginDirectClient()
    client._opener = _FakeOpener(fake_handler)

    res = client.discover_courts(
        max_pages=12,
        check_search_month_now="false",
        include_extra_facilities=False,
    )
    self.assertEqual(res["discoveredCount"], 48)
    self.assertEqual(res["pagesScanned"], 7)  # Scanned 1..6 + detected repeat on 7
    self.assertEqual(res["error"], "")
    # 48 discovered + 48 seed courts (disjoint IDs here)
    self.assertEqual(len(client.list_courts()), 48 + len(yongin_client.SEED_COURTS))

  def test_item09_baesuji_monthly_auto_discovery_and_filtering(self):
    seen_post_bodies: list[str] = []

    def fake_handler(req: urllib_request.Request) -> str:
      if req.get_method() == "POST":
        seen_post_bodies.append((req.data or b"").decode("utf-8"))
        return json.dumps(REAL_SEONGBOK_5_20261204_PAYLOAD)
      url = req.full_url
      if "searchFcltyFieldNm=ITEM_01" in url:
        return "<ul></ul>"
      if "searchFcltyFieldNm=ITEM_09" in url and "RESIDENTRESVE" in url:
        return """
        <ul class="reserve_box_list">
          <li class="reserve_box_item">
            <div class="reserve_con">
              <div class="reserve_title">
                [무료]배수지공원 다목적구장_02월
                <div class="reserve_position">수지구, 성복동</div>
              </div>
              <ul class="bu"><li>이용기간 : 2027-02-01 ~ 2027-02-28</li></ul>
              <a href="./selectFcltyRceptResveViewU.do?key=4290&amp;resveId=15901&amp;searchResveType=RESIDENTRESVE&amp;searchFcltyGu=BALCGU&amp;searchFcltyFieldNm=ITEM_09">상세보기</a>
            </div>
          </li>
          <li class="reserve_box_item">
            <div class="reserve_con">
              <div class="reserve_title">
                [무료]상현 족구 다목적구장_02월
                <div class="reserve_position">수지구, 상현동</div>
              </div>
              <ul class="bu"><li>이용기간 : 2027-02-01 ~ 2027-02-28</li></ul>
              <a href="./selectFcltyRceptResveViewU.do?key=4290&amp;resveId=15999&amp;searchResveType=RESIDENTRESVE&amp;searchFcltyGu=BALCGU&amp;searchFcltyFieldNm=ITEM_09">상세보기</a>
            </div>
          </li>
        </ul>
        """
      if "searchFcltyFieldNm=ITEM_09" in url and "GNRLRESVE" in url:
        return """
        <ul class="reserve_box_list">
          <li class="reserve_box_item">
            <div class="reserve_con">
              <div class="reserve_title">
                [무료]배수지공원 다목적구장_03월
                <div class="reserve_position">수지구, 성복동</div>
              </div>
              <ul class="bu"><li>이용기간 : 2027-03-01 ~ 2027-03-31</li></ul>
              <a href="./selectFcltyRceptResveViewU.do?key=4292&amp;resveId=16102&amp;searchResveType=GNRLRESVE&amp;searchFcltyGu=BALCGU&amp;searchFcltyFieldNm=ITEM_09">상세보기</a>
            </div>
          </li>
        </ul>
        """
      return "<html>ok</html>"

    client = yongin_client.YonginDirectClient()
    client._opener = _FakeOpener(fake_handler)
    client.discover_courts(max_pages=2)

    # Unrelated ITEM_09 facility (15999) is ignored; sidebar court count stays 49.
    all_courts = client.list_courts()
    self.assertEqual(len(all_courts), len(yongin_client.SEED_COURTS))
    self.assertFalse(any(c.resve_id == "15999" for c in all_courts))

    # Query Feb & Mar for canonical 배수지공원 다목적구장 (15162) -> routes automatically!
    avail = client.query_availability(
        dates=["2027-02-10", "2027-03-10"],
        resve_ids=["15162"],
        only_available=True,
    )
    self.assertTrue(any("dateVal=20270210&resveId=15901" in b for b in seen_post_bodies))
    self.assertTrue(any("dateVal=20270310&resveId=16102" in b for b in seen_post_bodies))

    by_date = {s["date"]: s for s in avail["slots"]}
    self.assertIn("resveId=15901", by_date["2027-02-10"]["bookingUrl"])
    self.assertIn("key=4290", by_date["2027-02-10"]["bookingUrl"])
    self.assertIn("searchResveType=RESIDENTRESVE", by_date["2027-02-10"]["bookingUrl"])
    self.assertIn("searchFcltyFieldNm=ITEM_09", by_date["2027-02-10"]["bookingUrl"])

    self.assertIn("resveId=16102", by_date["2027-03-10"]["bookingUrl"])
    self.assertIn("key=4292", by_date["2027-03-10"]["bookingUrl"])
    self.assertIn("searchResveType=GNRLRESVE", by_date["2027-03-10"]["bookingUrl"])
    self.assertIn("searchFcltyFieldNm=ITEM_09", by_date["2027-03-10"]["bookingUrl"])

  def test_ttl_cache_force_refresh_and_session_retry(self):
    now = [100.0]
    post_calls = [0]

    def fake_handler(req: urllib_request.Request) -> str:
      if req.get_method() == "POST":
        post_calls[0] += 1
        body = (req.data or b"").decode("utf-8")
        self.assertIn("dateVal=20261204", body)
        self.assertIn("resveId=15156", body)
        if post_calls[0] == 1:
          # Simulate expired Tomcat session returning HTML once
          return "<html><body>Session expired</body></html>"
        return json.dumps(REAL_SEONGBOK_5_20261204_PAYLOAD)
      return "<html>warmup ok</html>"

    client = yongin_client.YonginDirectClient(
        cache_ttl_seconds=45.0, clock=lambda: now[0]
    )
    client._opener = _FakeOpener(fake_handler)

    # First query triggers 1 failed HTML POST + 1 re-warmed JSON POST = 2 POSTs
    r1 = client.query_availability(dates=["2026-12-04"], resve_ids=["15156"])
    self.assertEqual(post_calls[0], 2)
    self.assertEqual(r1["availableSlotCount"], 1)
    self.assertEqual(r1["errors"], [])

    # Cached within 45s -> 0 extra POSTs
    now[0] = 120.0
    r2 = client.query_availability(dates=["2026-12-04"], resve_ids=["15156"])
    self.assertEqual(post_calls[0], 2)
    self.assertEqual(r2["availableSlotCount"], 1)

    # Force refresh -> +1 POST
    r3 = client.query_availability(
        dates=["2026-12-04"], resve_ids=["15156"], force_refresh=True
    )
    self.assertEqual(post_calls[0], 3)
    self.assertEqual(r3["availableSlotCount"], 1)

  def test_custom_court_persistence(self):
    with tempfile.TemporaryDirectory() as tmpdir:
      path = pathlib.Path(tmpdir) / "courts_custom.json"
      c1 = yongin_client.YonginDirectClient(custom_courts_path=path)
      added = c1.add_custom_court(
          "https://publicsports.yongin.go.kr/publicsports/sports/"
          "selectFcltyRceptResveViewU.do?key=4292&resveId=19999&searchFcltyGu=BALCGU",
          venue_name="신봉배수지 테니스장",
          court_name="1코트",
      )
      self.assertEqual(added.resve_id, "19999")
      self.assertEqual(added.district, "수지구")

      # Reload into a new client instance
      c2 = yongin_client.YonginDirectClient(custom_courts_path=path)
      ids = {c.resve_id for c in c2.list_courts()}
      self.assertIn("19999", ids)

      self.assertTrue(c2.remove_custom_court("19999"))
      self.assertFalse(c2.remove_custom_court("15156"))  # seed cannot be deleted


class StandaloneServerTest(unittest.TestCase):

  def setUp(self) -> None:
    os.environ["YONGIN_QUIET_LOGS"] = "1"
    self._tmpdir = tempfile.TemporaryDirectory()
    self._client = yongin_client.YonginDirectClient(
        custom_courts_path=pathlib.Path(self._tmpdir.name) / "custom.json"
    )

    def fake_handler(req: urllib_request.Request) -> str:
      if req.get_method() == "POST":
        return json.dumps(REAL_SEONGBOK_5_20261204_PAYLOAD)
      if "selectFcltyRceptResveListU.do" in req.full_url:
        return (
            '<ul><li><a href="selectFcltyRceptResveViewU.do?key=4292&resveId=15156'
            '&searchFcltyGu=BALCGU">성복배수지테니스장 5코트</a></li></ul>'
        )
      return "<html>ok</html>"

    self._client._opener = _FakeOpener(fake_handler)
    self._feedback_log_path = pathlib.Path(self._tmpdir.name) / "feedback.jsonl"
    self._webhook_calls: list[tuple[str, dict]] = []
    self._httpd = server.create_server(
        self._client,
        host="127.0.0.1",
        port=0,
        feedback_log_path=self._feedback_log_path,
        feedback_sender=lambda url, entry: (
            self._webhook_calls.append((url, entry)) or True
        ),
    )
    self._port = self._httpd.server_address[1]
    self._thread = threading.Thread(
        target=self._httpd.serve_forever, daemon=True
    )
    self._thread.start()

  def tearDown(self) -> None:
    self._httpd.shutdown()
    self._httpd.server_close()
    self._tmpdir.cleanup()

  def _req(
      self,
      path: str,
      method: str = "GET",
      payload: dict | None = None,
      extra_headers: dict[str, str] | None = None,
  ):
    url = f"http://127.0.0.1:{self._port}{path}"
    data = None
    headers = dict(extra_headers or {})
    if payload is not None:
      data = json.dumps(payload).encode("utf-8")
      headers["Content-Type"] = "application/json"
    req = urllib_request.Request(url, data=data, method=method, headers=headers)
    try:
      with urllib_request.urlopen(req, timeout=5) as resp:
        return resp.status, resp.read().decode("utf-8")
    except urllib_error.HTTPError as err:
      return err.code, err.read().decode("utf-8")

  def test_static_and_health_endpoints(self):
    status, html = self._req("/")
    self.assertEqual(status, 200)
    self.assertIn("용인 테니스장 빈자리 모아보기", html)
    self.assertIn(
        'content="gnl5Lbdf0RQuXdFSVI0dOIR7CONCpW8j7825eznTGIc"', html
    )
    self.assertIn(
        'content="3f99d4af4fd42fd0781d36c61d46d92bd98e8490"', html
    )
    self.assertIn('name="description"', html)
    self.assertIn('property="og:title"', html)
    self.assertIn('href="https://yongintennis.com/"', html)
    self.assertNotIn("yongin-tennis-975243734374.asia-northeast3.run.app", html)
    self.assertIn("calendarMonthTitle", html)
    self.assertNotIn("customCourtForm", html)
    self.assertNotIn("customDateInput", html)
    self.assertNotIn("btnModeVenue", html)
    self.assertNotIn("테니스장 요약", html)
    self.assertNotIn("alertWidgetRoot", html)
    self.assertNotIn("alerts_widget.js", html)
    self.assertNotIn("btnMonthDefault", html)
    self.assertNotIn("btnMonthCurrent", html)
    self.assertNotIn('data-hour-preset="even"', html)
    self.assertNotIn('data-hour-preset="odd"', html)
    self.assertIn("data-open-feedback", html)
    self.assertIn("/static/feedback_widget.js", html)
    self.assertIn("https://naver.me/FiPngmnF", html)
    self.assertIn("https://map.naver.com/p/entry/bus-station/55004551?c=18.00,0,0,0,dh", html)
    self.assertIn("정확하지 않으니", html)
    self.assertIn("nmap://search?query=", html)
    self.assertIn("https://weather.naver.com/compare/02465106", html)
    self.assertNotIn("vd-resve-link", html)
    self.assertIn('id="btnCopyAvailable"', html)
    self.assertIn('id="presetSaveForm"', html)
    self.assertIn('id="presetChips"', html)
    self.assertIn('rel="manifest" href="/manifest.webmanifest"', html)
    self.assertIn('href="/m?view=mobile"', html)

    status, mobile_html = self._req("/m")
    self.assertEqual(status, 200)
    self.assertIn("용인 테니스장 빈자리 (모바일)", mobile_html)
    self.assertIn(
        '<span class="sun">일</span><span>월</span><span>화</span><span>수</span><span>목</span><span>금</span><span class="sat">토</span>',
        mobile_html,
    )
    self.assertNotIn("alertWidgetRoot", mobile_html)
    self.assertNotIn("alerts_widget.js", mobile_html)
    self.assertNotIn("mResetCourts", mobile_html)
    self.assertNotIn("기본(성복)", mobile_html)
    self.assertIn("https://naver.me/FiPngmnF", mobile_html)
    self.assertIn("https://map.naver.com/p/entry/bus-station/55004551?c=18.00,0,0,0,dh", mobile_html)
    self.assertIn("부정확", mobile_html)
    self.assertIn("nmap://search?query=", mobile_html)
    self.assertIn("https://weather.naver.com/compare/02465106", mobile_html)
    self.assertNotIn("m-vg-resve", mobile_html)
    self.assertIn("data-open-feedback", mobile_html)
    self.assertIn("/static/feedback_widget.js", mobile_html)
    self.assertIn('id="mCopyBtn"', mobile_html)
    self.assertIn('id="mQuickPresets"', mobile_html)
    self.assertIn('id="mPresetForm"', mobile_html)
    self.assertIn('id="mPresetList"', mobile_html)
    self.assertIn('rel="manifest" href="/manifest.webmanifest"', mobile_html)
    self.assertIn('href="/?view=pc"', mobile_html)

    # PWA assets (manifest, service worker, PNG icons)
    status, manifest_body = self._req("/manifest.webmanifest")
    self.assertEqual(status, 200)
    manifest = json.loads(manifest_body)
    self.assertEqual(manifest["start_url"], "/m")
    self.assertEqual(manifest["display"], "standalone")
    self.assertTrue(any(i["sizes"] == "192x192" for i in manifest["icons"]))

    status, sw_body = self._req("/sw.js")
    self.assertEqual(status, 200)
    self.assertIn("yongin-tennis-shell", sw_body)

    for icon_name in ("icon-180.png", "icon-192.png", "icon-512.png"):
      with urllib_request.urlopen(
          f"http://127.0.0.1:{self._port}/static/{icon_name}", timeout=5
      ) as resp:
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.headers.get("Content-Type"), "image/png")
        self.assertTrue(resp.read().startswith(b"\x89PNG\r\n\x1a\n"))

    # Copy-open-slots & saved court presets JS helpers exist on both PC and Mobile
    status, app_js = self._req("/static/app.js")
    self.assertEqual(status, 200)
    self.assertIn("buildKakaoAvailableText", app_js)
    self.assertIn("yongin_tennis_court_presets_v1", app_js)
    self.assertIn("saveCurrentAsPreset", app_js)
    self.assertIn("serviceWorker", app_js)

    # Alert routes and assets are removed (404).
    status, _ = self._req("/api/alerts")
    self.assertEqual(status, 404)
    status, _ = self._req("/check-alerts", method="POST", payload={})
    self.assertEqual(status, 404)
    status, _ = self._req("/static/alerts_widget.js")
    self.assertEqual(status, 404)

    status, fb_js = self._req("/static/feedback_widget.js")
    self.assertEqual(status, 200)
    self.assertIn("/api/feedback", fb_js)

    status, fb_css = self._req("/static/feedback_widget.css")
    self.assertEqual(status, 200)
    self.assertIn(".fb-modal", fb_css)

    status, mobile_css = self._req("/static/mobile.css")
    self.assertEqual(status, 200)
    self.assertIn(".m-shell", mobile_css)

    status, mobile_js = self._req("/static/mobile.js")
    self.assertEqual(status, 200)
    self.assertIn("/api/availability", mobile_js)
    self.assertIn("yongin_tennis_court_presets_v1", mobile_js)
    self.assertIn("saveCurrentAsPreset", mobile_js)

    status, css = self._req("/static/styles.css")
    self.assertEqual(status, 200)
    self.assertIn("--primary:", css)

    status, _ = self._req("/static/../server.py")
    self.assertIn(status, (403, 404))

    status, body = self._req("/api/health")
    self.assertEqual(status, 200)
    self.assertEqual(json.loads(body)["status"], "ok")

    # Cloud Run health/probe compatibility: HEAD, favicon, robots, security headers
    head_req = urllib_request.Request(
        f"http://127.0.0.1:{self._port}/api/health", method="HEAD"
    )
    with urllib_request.urlopen(head_req, timeout=5) as resp:
      self.assertEqual(resp.status, 200)
      self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
      self.assertEqual(resp.read(), b"")

    status, favicon = self._req("/favicon.ico")
    self.assertEqual(status, 200)
    self.assertIn("<svg", favicon)

    status, robots = self._req("/robots.txt")
    self.assertEqual(status, 200)
    self.assertIn("User-agent:", robots)
    self.assertIn("Sitemap:", robots)

    status, sitemap = self._req("/sitemap.xml")
    self.assertEqual(status, 200)
    self.assertIn("<urlset", sitemap)
    self.assertIn("/m</loc>", sitemap)

  def test_courts_discover_custom_and_availability_api(self):
    status, body = self._req("/api/courts")
    self.assertEqual(status, 200)
    data = json.loads(body)
    self.assertGreaterEqual(len(data["courts"]), 4)
    self.assertGreaterEqual(len(data["venues"]), 2)
    suji_venues = [v["venueName"] for v in data["venues"] if v["district"] == "수지구"]
    self.assertEqual(suji_venues[-1], "배수지공원 다목적구장")
    shinbong = next(
        v for v in data["venues"] if v["venueName"] == "신봉고가하부 테니스장"
    )
    self.assertEqual(
        shinbong["naverMapUrl"],
        "https://map.naver.com/p/entry/bus-station/55004551?c=18.00,0,0,0,dh",
    )

    # Trigger discovery
    status, body = self._req(
        "/api/courts/discover",
        method="POST",
        payload={"maxPages": 2, "checkSearchMonthNow": "false"},
    )
    self.assertEqual(status, 200)
    self.assertEqual(json.loads(body)["result"]["discoveredCount"], 1)

    # Custom court endpoints are disabled for public users (404)
    status, _ = self._req(
        "/api/courts/custom",
        method="POST",
        payload={
            "urlOrId": "15999",
            "venueName": "동백 테니스장",
            "courtName": "1코트",
        },
    )
    self.assertEqual(status, 404)

    status, _ = self._req("/api/courts/custom/15999", method="DELETE")
    self.assertEqual(status, 404)

    # Availability query on real 2026-12-04 payload
    status, body = self._req(
        "/api/availability",
        method="POST",
        payload={
            "dates": ["2026-12-04"],
            "resveIds": ["15156"],
            "startHours": [16, 18],
            "onlyAvailable": False,
        },
    )
    self.assertEqual(status, 200)
    avail = json.loads(body)
    self.assertEqual(avail["availableSlotCount"], 1)
    self.assertEqual(len(avail["slots"]), 2)
    self.assertEqual(avail["slots"][0]["timeRange"], "16:00 ~ 18:00")
    self.assertEqual(avail["slots"][0]["status"], "AVAILABLE")
    self.assertEqual(avail["slots"][1]["timeRange"], "18:00 ~ 20:00")
    self.assertEqual(avail["slots"][1]["status"], "BOOKED")

    # Validation: empty dates rejected with 400
    status, _ = self._req(
        "/api/availability",
        method="POST",
        payload={"dates": [], "resveIds": ["15156"]},
    )
    self.assertEqual(status, 400)

  def test_feedback_endpoint_logging_webhook_honeypot_and_rate_limit(self):
    # Validation: too short / too long rejected with 400.
    status, _ = self._req(
        "/api/feedback",
        method="POST",
        payload={"category": "bug", "message": "hi"},
    )
    self.assertEqual(status, 400)
    status, _ = self._req(
        "/api/feedback",
        method="POST",
        payload={"category": "bug", "message": "x" * 1001},
    )
    self.assertEqual(status, 400)

    # Honeypot silently accepts without logging or triggering webhook.
    self._httpd.feedback_webhook_url = "https://discord.com/api/webhooks/123/abc"
    status, _ = self._req(
        "/api/feedback",
        method="POST",
        payload={
            "category": "bug",
            "message": "spam bot message",
            "website": "https://spam.example",
        },
    )
    self.assertEqual(status, 201)
    self.assertFalse(self._feedback_log_path.exists())
    self.assertEqual(self._webhook_calls, [])

    # Valid feedback logs structured Cloud Logging JSON and forwards webhook.
    status, body = self._req(
        "/api/feedback",
        method="POST",
        payload={
            "category": "court",
            "message": "성복배수지 코트 정보 잘 보고 있습니다!",
            "contact": "player@example.com",
            "page": "/m",
        },
        extra_headers={"X-Forwarded-For": "203.0.113.10"},
    )
    self.assertEqual(status, 201)
    created = json.loads(body)
    self.assertEqual(created["status"], "ok")
    self.assertTrue(created["feedbackId"])

    lines = self._feedback_log_path.read_text(encoding="utf-8").strip().splitlines()
    self.assertEqual(len(lines), 1)
    logged = json.loads(lines[0])
    self.assertEqual(logged["severity"], "INFO")
    self.assertEqual(logged["type"], "user_feedback")
    self.assertEqual(logged["category"], "court")
    self.assertEqual(logged["categoryLabel"], "코트 추가/수정")
    self.assertEqual(logged["contact"], "player@example.com")
    self.assertEqual(logged["page"], "/m")

    self.assertEqual(len(self._webhook_calls), 1)
    self.assertEqual(
        self._webhook_calls[0][0], "https://discord.com/api/webhooks/123/abc"
    )

    # Verify Discord vs Slack payload formatting.
    discord_payload = server.build_feedback_webhook_payload(
        "https://discord.com/api/webhooks/123/abc", logged
    )
    self.assertIn("content", discord_payload)
    slack_payload = server.build_feedback_webhook_payload(
        "https://hooks.slack.com/services/T00/B00/XXX", logged
    )
    self.assertIn("text", slack_payload)

    # Rate limit: 5 total allowed per IP in window, 6th returns 429.
    for idx in range(4):
      status, _ = self._req(
          "/api/feedback",
          method="POST",
          payload={"category": "feature", "message": f"의견 테스트 {idx + 2}"},
          extra_headers={"X-Forwarded-For": "203.0.113.10"},
      )
      self.assertEqual(status, 201)

    status, _ = self._req(
        "/api/feedback",
        method="POST",
        payload={"category": "feature", "message": "6번째 요청은 제한되어야 함"},
        extra_headers={"X-Forwarded-For": "203.0.113.10"},
    )
    self.assertEqual(status, 429)

  def test_mobile_auto_redirect_and_view_override(self):
    class _NoRedirect(urllib_request.HTTPRedirectHandler):

      def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

    no_redirect_opener = urllib_request.build_opener(_NoRedirect())

    def raw_get(path: str, headers: dict[str, str]):
      req = urllib_request.Request(
          f"http://127.0.0.1:{self._port}{path}", headers=headers
      )
      try:
        with no_redirect_opener.open(req, timeout=5) as resp:
          return resp.status, dict(resp.headers.items())
      except urllib_error.HTTPError as err:
        return err.code, dict(err.headers.items())

    iphone_ua = (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
    )
    android_phone_ua = (
        "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36"
    )
    googlebot_mobile_ua = (
        "Mozilla/5.0 (Linux; Android 6.0.1; Nexus 5X Build/MMB29P) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36 "
        "(compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
    )
    ipad_ua = (
        "Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
        "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
    )

    # Real phone browsers on "/" -> 302 to "/m"
    for ua in (iphone_ua, android_phone_ua):
      status, hdrs = raw_get("/", {"User-Agent": ua})
      self.assertEqual(status, 302)
      self.assertEqual(hdrs.get("Location"), "/m")
      self.assertEqual(hdrs.get("Vary"), "User-Agent")

    # Mobile user clicking "PC 보기" (/?view=pc) gets 200 + yongin_view=pc cookie
    status, hdrs = raw_get("/?view=pc", {"User-Agent": iphone_ua})
    self.assertEqual(status, 200)
    self.assertIn("yongin_view=pc", hdrs.get("Set-Cookie", ""))

    # Mobile user returning to "/" with yongin_view=pc cookie stays on PC (200)
    status, _ = raw_get(
        "/", {"User-Agent": iphone_ua, "Cookie": "yongin_view=pc"}
    )
    self.assertEqual(status, 200)

    # Mobile user clicking "모바일" (/m?view=mobile) flips cookie back to mobile
    status, hdrs = raw_get("/m?view=mobile", {"User-Agent": iphone_ua})
    self.assertEqual(status, 200)
    self.assertIn("yongin_view=mobile", hdrs.get("Set-Cookie", ""))

    # Googlebot Smartphone & iPad are never redirected away from "/"
    for ua in (googlebot_mobile_ua, ipad_ua):
      status, _ = raw_get("/", {"User-Agent": ua})
      self.assertEqual(status, 200)

    # Direct visits to legacy *.run.app host permanently redirect (301) to yongintennis.com
    run_app_host = "yongin-tennis-975243734374.asia-northeast3.run.app"
    status, hdrs = raw_get("/", {"Host": run_app_host})
    self.assertEqual(status, 301)
    self.assertEqual(hdrs.get("Location"), "https://yongintennis.com/")

    status, hdrs = raw_get("/m?view=mobile", {"Host": run_app_host})
    self.assertEqual(status, 301)
    self.assertEqual(
        hdrs.get("Location"), "https://yongintennis.com/m?view=mobile"
    )

    # Proxied traffic via Cloudflare Worker (X-Forwarded-Host: yongintennis.com) is NOT redirected
    status, _ = raw_get(
        "/",
        {"Host": run_app_host, "X-Forwarded-Host": "yongintennis.com"},
    )
    self.assertEqual(status, 200)

    # Cloud Run /api/health probe on *.run.app always returns 200
    status, _ = raw_get("/api/health", {"Host": run_app_host})
    self.assertEqual(status, 200)


if __name__ == "__main__":
  unittest.main()
