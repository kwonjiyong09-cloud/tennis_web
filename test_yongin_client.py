"""Unit tests for the zero-dependency Yongin direct client and HTTP server."""

from __future__ import annotations

import datetime
import io
import json
import os
import pathlib
import tempfile
import threading
import unittest
from urllib import error as urllib_error
from urllib import request as urllib_request

import alert_manager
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

    res = client.discover_courts(max_pages=12, check_search_month_now="false")
    self.assertEqual(res["discoveredCount"], 48)
    self.assertEqual(res["pagesScanned"], 7)  # Scanned 1..6 + detected repeat on 7
    self.assertEqual(res["error"], "")
    # 48 discovered + 48 seed courts (disjoint IDs here)
    self.assertEqual(len(client.list_courts()), 48 + len(yongin_client.SEED_COURTS))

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
    # Use a deterministic KST daytime clock (2026-12-03 10:00:00 KST) so tests
    # never flake if executed during the 00:10~06:00 KST quiet window.
    self._clock_ts = [
        datetime.datetime(
            2026, 12, 3, 10, 0, 0, tzinfo=yongin_client.KST
        ).timestamp()
    ]
    self._alert_monitor = alert_manager.StandaloneAlertMonitor(
        self._client,
        clock=lambda: self._clock_ts[0],
    )
    self._feedback_log_path = pathlib.Path(self._tmpdir.name) / "feedback.jsonl"
    self._webhook_calls: list[tuple[str, dict]] = []
    self._httpd = server.create_server(
        self._client,
        host="127.0.0.1",
        port=0,
        alert_monitor=self._alert_monitor,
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
    self.assertIn("calendarMonthTitle", html)
    self.assertNotIn("customCourtForm", html)
    self.assertNotIn("customDateInput", html)
    self.assertNotIn("btnModeVenue", html)
    self.assertNotIn("테니스장 요약", html)
    self.assertIn("data-open-feedback", html)
    self.assertIn("/static/feedback_widget.js", html)

    status, mobile_html = self._req("/m")
    self.assertEqual(status, 200)
    self.assertIn("용인 테니스장 빈자리 (모바일)", mobile_html)
    self.assertIn(
        '<span class="sun">일</span><span>월</span><span>화</span><span>수</span><span>목</span><span>금</span><span class="sat">토</span>',
        mobile_html,
    )
    self.assertIn("data-open-feedback", mobile_html)
    self.assertIn("/static/feedback_widget.js", mobile_html)

    status, alerts_js = self._req("/static/alerts_widget.js")
    self.assertEqual(status, 200)
    self.assertNotIn("window.Notification", alerts_js)
    self.assertIn("yonginRefreshAvailability", alerts_js)
    self.assertIn("X-Client-Id", alerts_js)
    self.assertIn("data-aw-del-ev", alerts_js)
    self.assertIn("clear-events", alerts_js)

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

  def test_courts_discover_custom_and_availability_api(self):
    status, body = self._req("/api/courts")
    self.assertEqual(status, 200)
    data = json.loads(body)
    self.assertGreaterEqual(len(data["courts"]), 4)
    self.assertGreaterEqual(len(data["venues"]), 2)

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

  def test_alert_watch_transition_detection_api(self):
    # No internal background polling thread exists on StandaloneAlertMonitor.
    self.assertFalse(hasattr(self._alert_monitor, "start"))
    self.assertFalse(hasattr(self._alert_monitor, "_thread"))

    # Initial state has 0 watches and 0 events with 5-minute scheduler cadence.
    status, body = self._req("/api/alerts")
    self.assertEqual(status, 200)
    data = json.loads(body)
    self.assertEqual(data["watches"], [])
    self.assertEqual(data["pollIntervalSeconds"], 300)
    self.assertEqual(data["triggerMode"], "scheduler")
    self.assertEqual(data["quietWindowKst"], "00:10~06:00")
    self.assertFalse(data["isQuietHours"])

    # Register watch for 16:00 (currently AVAILABLE) and 18:00 (currently BOOKED).
    status, body = self._req(
        "/api/alerts/watches",
        method="POST",
        payload={
            "dates": ["2026-12-04"],
            "resveIds": ["15156"],
            "startHours": [16, 18],
        },
    )
    self.assertEqual(status, 201)
    created = json.loads(body)["watch"]
    watch_id = created["id"]
    self.assertEqual(created["knownOpenCount"], 1)

    # GET /check-alerts is rejected with 405 Method Not Allowed.
    status, _ = self._req("/check-alerts", method="GET")
    self.assertEqual(status, 405)

    # POST /check-alerts with unchanged data -> 0 new events.
    status, body = self._req("/check-alerts", method="POST", payload={})
    self.assertEqual(status, 200)
    resp = json.loads(body)
    self.assertEqual(resp["status"], "ok")
    self.assertFalse(resp["skipped"])
    self.assertEqual(resp["newEventCount"], 0)

    # Flip 18:00 from BOOKED -> AVAILABLE -> POST /check-alerts triggers 1 new event!
    opened_payload = {
        **REAL_SEONGBOK_5_20261204_PAYLOAD,
        "resveTmList": [
            {
                "usageBgnTm": "16:00",
                "timeContent": "16:00 ~ 18:00",
                "timeType": "T",
            },
            {
                "usageBgnTm": "18:00",
                "timeContent": "18:00 ~ 20:00",
                "timeType": "T",
            },
        ],
    }
    self._client._opener = _FakeOpener(
        lambda req: json.dumps(opened_payload)
        if req.get_method() == "POST"
        else "<html>ok</html>"
    )
    status, body = self._req("/check-alerts", method="POST", payload={})
    self.assertEqual(status, 200)
    resp = json.loads(body)
    self.assertEqual(resp["status"], "ok")
    self.assertEqual(resp["newEventCount"], 1)
    self.assertEqual(resp["newEvents"][0]["slots"][0]["startHour"], 18)

    # Delete watch cleanly.
    status, body = self._req(f"/api/alerts/watches/{watch_id}", method="DELETE")
    self.assertEqual(status, 200)
    self.assertEqual(json.loads(body)["watches"], [])

  def test_per_browser_client_isolation_and_event_deletion(self):
    hdr_a = {"X-Client-Id": "desktop_browser_aaa"}
    hdr_b = {"X-Client-Id": "mobile_browser_bbb"}

    # Browser A registers a watch.
    status, body = self._req(
        "/api/alerts/watches",
        method="POST",
        payload={
            "dates": ["2026-12-04"],
            "resveIds": ["15156"],
            "startHours": [16, 18],
        },
        extra_headers=hdr_a,
    )
    self.assertEqual(status, 201)
    watch_a_id = json.loads(body)["watch"]["id"]

    # Browser B sees 0 watches and cannot delete Browser A's watch.
    status, body = self._req("/api/alerts", extra_headers=hdr_b)
    self.assertEqual(status, 200)
    self.assertEqual(json.loads(body)["watches"], [])

    status, _ = self._req(
        f"/api/alerts/watches/{watch_a_id}",
        method="DELETE",
        extra_headers=hdr_b,
    )
    self.assertEqual(status, 404)

    # Open 18:00 and trigger global Cloud Scheduler check -> event goes ONLY to Browser A.
    opened_payload = {
        **REAL_SEONGBOK_5_20261204_PAYLOAD,
        "resveTmList": [
            {
                "usageBgnTm": "16:00",
                "timeContent": "16:00 ~ 18:00",
                "timeType": "T",
            },
            {
                "usageBgnTm": "18:00",
                "timeContent": "18:00 ~ 20:00",
                "timeType": "T",
            },
        ],
    }
    self._client._opener = _FakeOpener(
        lambda req: json.dumps(opened_payload)
        if req.get_method() == "POST"
        else "<html>ok</html>"
    )
    status, body = self._req("/check-alerts", method="POST", payload={})
    self.assertEqual(status, 200)
    self.assertEqual(json.loads(body)["newEventCount"], 1)

    status, body_a = self._req("/api/alerts", extra_headers=hdr_a)
    events_a = json.loads(body_a)["events"]
    self.assertEqual(len(events_a), 1)
    event_id = events_a[0]["id"]

    status, body_b = self._req("/api/alerts", extra_headers=hdr_b)
    self.assertEqual(json.loads(body_b)["events"], [])

    # Browser B cannot delete Browser A's detected event.
    status, _ = self._req(
        f"/api/alerts/events/{event_id}",
        method="DELETE",
        extra_headers=hdr_b,
    )
    self.assertEqual(status, 404)

    # Browser A deletes its detected event cleanly.
    status, body = self._req(
        f"/api/alerts/events/{event_id}",
        method="DELETE",
        extra_headers=hdr_a,
    )
    self.assertEqual(status, 200)
    self.assertEqual(json.loads(body)["events"], [])

    # Clear all events endpoint succeeds cleanly for Browser A.
    status, body = self._req(
        "/api/alerts/events", method="DELETE", extra_headers=hdr_a
    )
    self.assertEqual(status, 200)
    self.assertEqual(json.loads(body)["clearedEventCount"], 0)

  def test_quiet_hours_0010_to_0600_kst_and_scheduler_token(self):
    # Verify exact KST boundary behavior: 00:10 <= t < 06:00 is disabled.
    cases = [
        ((0, 0), False),
        ((0, 9), False),
        ((0, 10), True),
        ((3, 30), True),
        ((5, 59), True),
        ((6, 0), False),
        ((23, 50), False),
    ]
    for (hh, mm), expected_quiet in cases:
      dt = datetime.datetime(
          2026, 12, 4, hh, mm, 0, tzinfo=yongin_client.KST
      )
      self.assertEqual(
          alert_manager.is_quiet_hours_kst(dt),
          expected_quiet,
          f"Failed for {hh:02d}:{mm:02d} KST",
      )

    # Register a watch during active hours.
    status, _ = self._req(
        "/api/alerts/watches",
        method="POST",
        payload={
            "dates": ["2026-12-04"],
            "resveIds": ["15156"],
            "startHours": [16, 18],
        },
    )
    self.assertEqual(status, 201)

    # Move clock into 02:30 KST quiet hours and verify zero outbound HTTP calls.
    post_calls = [0]

    def counting_handler(req: urllib_request.Request) -> str:
      if req.get_method() == "POST":
        post_calls[0] += 1
        return json.dumps(REAL_SEONGBOK_5_20261204_PAYLOAD)
      return "<html>ok</html>"

    self._client._opener = _FakeOpener(counting_handler)
    self._clock_ts[0] = datetime.datetime(
        2026, 12, 4, 2, 30, 0, tzinfo=yongin_client.KST
    ).timestamp()

    status, body = self._req("/check-alerts", method="POST", payload={})
    self.assertEqual(status, 200)
    resp = json.loads(body)
    self.assertEqual(resp["status"], "skipped")
    self.assertTrue(resp["skipped"])
    self.assertEqual(resp["reason"], "quiet_hours")
    self.assertEqual(resp["quietWindowKst"], "00:10~06:00")
    self.assertEqual(post_calls[0], 0)

    # Move clock to 06:00 KST -> active again, outbound check executes.
    self._clock_ts[0] = datetime.datetime(
        2026, 12, 4, 6, 0, 0, tzinfo=yongin_client.KST
    ).timestamp()
    status, body = self._req("/check-alerts", method="POST", payload={})
    self.assertEqual(status, 200)
    resp = json.loads(body)
    self.assertEqual(resp["status"], "ok")
    self.assertFalse(resp["skipped"])
    self.assertEqual(post_calls[0], 1)

    # Enable scheduler token and verify 401 without token, 200 with header/Bearer.
    self._httpd.scheduler_token = "secret-cron-token"
    status, _ = self._req("/check-alerts", method="POST", payload={})
    self.assertEqual(status, 401)
    status, _ = self._req(
        "/check-alerts",
        method="POST",
        payload={},
        extra_headers={"X-Scheduler-Token": "wrong"},
    )
    self.assertEqual(status, 401)
    status, _ = self._req(
        "/check-alerts",
        method="POST",
        payload={},
        extra_headers={"X-Scheduler-Token": "secret-cron-token"},
    )
    self.assertEqual(status, 200)
    status, _ = self._req(
        "/check-alerts",
        method="POST",
        payload={},
        extra_headers={"Authorization": "Bearer secret-cron-token"},
    )
    self.assertEqual(status, 200)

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


if __name__ == "__main__":
  unittest.main()
