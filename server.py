#!/usr/bin/env python3
"""Zero-dependency standalone web server for Yongin public tennis court availability.

Directly queries https://publicsports.yongin.go.kr (no ytcc.info dependency)
and serves a multi-date, multi-venue, multi-time Korean dashboard.

Usage:
  python3 server.py
  python3 server.py --port 8080 --workers 4
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import datetime
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
import pathlib
import signal
import sys
import threading
import time
from typing import Any, Callable
from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request
import uuid

from alert_manager import DEFAULT_POLL_INTERVAL_SECONDS, StandaloneAlertMonitor
from yongin_client import CourtEntry, KST, YonginDirectClient

APP_DIR = pathlib.Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"
MAX_QUERY_PAIRS = 180
FEEDBACK_CATEGORIES: dict[str, str] = {
    "bug": "버그 제보",
    "court": "코트 추가/수정",
    "feature": "기능 제안",
    "other": "기타",
}
FEEDBACK_MIN_LENGTH = 3
FEEDBACK_MAX_LENGTH = 1000
FEEDBACK_RATE_LIMIT_MAX = 5
FEEDBACK_RATE_LIMIT_WINDOW_SECONDS = 600.0


def build_feedback_webhook_payload(
    webhook_url: str, entry: dict[str, Any]
) -> dict[str, str]:
  """Builds a Discord- or Slack-compatible JSON payload for feedback alerts."""
  contact = entry.get("contact") or "미입력"
  page = entry.get("page") or "/"
  text = (
      f"🎾 [용인 테니스장 피드백] {entry['categoryLabel']}\n"
      f"• 내용: {entry['message']}\n"
      f"• 연락처: {contact}\n"
      f"• 경로: {page} | ID: {entry['feedbackId']} | {entry['submittedAtIso']}"
  )
  lower_url = webhook_url.lower()
  if "discord.com/api/webhooks" in lower_url or "discordapp.com/api/webhooks" in lower_url:
    return {"content": text[:1950]}
  return {"text": text[:3900]}


def send_feedback_webhook(
    webhook_url: str,
    entry: dict[str, Any],
    *,
    timeout: float = 4.0,
) -> bool:
  """Forwards feedback to an optional Discord/Slack webhook (best-effort)."""
  payload = build_feedback_webhook_payload(webhook_url, entry)
  body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
  req = urllib_request.Request(
      webhook_url,
      data=body,
      method="POST",
      headers={
          "Content-Type": "application/json; charset=utf-8",
          "User-Agent": "yongin-tennis-feedback/1.0",
      },
  )
  try:
    with urllib_request.urlopen(req, timeout=timeout) as resp:
      return 200 <= getattr(resp, "status", 200) < 300
  except (urllib_error.URLError, TimeoutError, OSError) as exc:
    warn_log = {
        "severity": "WARNING",
        "type": "user_feedback_webhook_error",
        "feedbackId": entry.get("feedbackId", ""),
        "error": str(exc),
    }
    print(json.dumps(warn_log, ensure_ascii=False), flush=True)
    return False


def group_courts_by_venue(courts: list[CourtEntry]) -> list[dict[str, Any]]:
  """Groups flat CourtEntry list into venue buckets for the filter sidebar."""
  grouped: dict[tuple[str, str], list[CourtEntry]] = defaultdict(list)
  order: list[tuple[str, str]] = []
  for court in courts:
    key = (court.district, court.venue_name)
    if key not in grouped:
      order.append(key)
    grouped[key].append(court)

  venues: list[dict[str, Any]] = []
  for district, venue_name in order:
    members = grouped[(district, venue_name)]
    all_hours = sorted({h for c in members for h in c.valid_start_hours})
    schedule_labels = sorted({c.schedule_label for c in members})
    surface_labels = list(dict.fromkeys(c.surface_label for c in members))
    venues.append({
        "venueKey": f"{district}::{venue_name}",
        "venueName": venue_name,
        "district": district,
        "surfaceLabel": " · ".join(surface_labels),
        "scheduleLabel": " / ".join(schedule_labels),
        "validStartHours": all_hours,
        "naverMapUrl": members[0].naver_map_url,
        "courts": [c.to_dict() for c in members],
    })
  return venues


def build_courts_payload(client: YonginDirectClient) -> dict[str, Any]:
  courts = client.list_courts()
  districts = list(dict.fromkeys(c.district for c in courts))
  return {
      "courts": [c.to_dict() for c in courts],
      "venues": group_courts_by_venue(courts),
      "districts": districts,
      "discovery": client.get_discovery_status(),
      "todayKst": datetime.datetime.now(tz=KST).date().isoformat(),
  }


class YonginHTTPServer(ThreadingHTTPServer):
  """ThreadingHTTPServer carrying a shared YonginDirectClient instance."""

  allow_reuse_address = True
  daemon_threads = True

  def __init__(
      self,
      server_address: tuple[str, int],
      client: YonginDirectClient,
      static_dir: pathlib.Path = STATIC_DIR,
      alert_monitor: StandaloneAlertMonitor | None = None,
      scheduler_token: str = "",
      feedback_webhook_url: str = "",
      feedback_log_path: pathlib.Path | None = None,
      feedback_sender: Callable[[str, dict[str, Any]], bool] | None = None,
  ) -> None:
    self.client = client
    self.alert_monitor = alert_monitor or StandaloneAlertMonitor(client)
    self.static_dir = static_dir.resolve()
    self.scheduler_token = scheduler_token.strip()
    self.feedback_webhook_url = feedback_webhook_url.strip()
    self.feedback_log_path = feedback_log_path
    self.feedback_sender = feedback_sender or send_feedback_webhook
    self._feedback_lock = threading.Lock()
    self._feedback_hits: dict[str, list[float]] = defaultdict(list)
    super().__init__(server_address, YonginRequestHandler)

  def allow_feedback_from(self, client_ip: str) -> bool:
    now = time.monotonic()
    cutoff = now - FEEDBACK_RATE_LIMIT_WINDOW_SECONDS
    with self._feedback_lock:
      recent = [ts for ts in self._feedback_hits.get(client_ip, []) if ts > cutoff]
      if len(recent) >= FEEDBACK_RATE_LIMIT_MAX:
        self._feedback_hits[client_ip] = recent
        return False
      recent.append(now)
      self._feedback_hits[client_ip] = recent
      return True

  def record_feedback(self, entry: dict[str, Any]) -> bool:
    # Structured JSON log on stdout is automatically parsed by Google Cloud Logging
    # into jsonPayload (filter: jsonPayload.type="user_feedback").
    print(json.dumps(entry, ensure_ascii=False), flush=True)
    if self.feedback_log_path is not None:
      try:
        self.feedback_log_path.parent.mkdir(parents=True, exist_ok=True)
        with self._feedback_lock:
          with self.feedback_log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
      except OSError:
        pass
    if self.feedback_webhook_url:
      return bool(self.feedback_sender(self.feedback_webhook_url, entry))
    return False


class YonginRequestHandler(BaseHTTPRequestHandler):
  """Serves static assets and JSON API routes for the Yongin tennis dashboard."""

  server: YonginHTTPServer  # type: ignore[assignment]

  def log_message(self, format: str, *args: Any) -> None:  # pylint: disable=redefined-builtin
    if os.environ.get("YONGIN_QUIET_LOGS") == "1":
      return
    super().log_message(format, *args)

  def _send_common_headers(self) -> None:
    self.send_header("X-Content-Type-Options", "nosniff")
    self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")

  def _send_json(
      self,
      data: dict[str, Any],
      status: int = HTTPStatus.OK,
      *,
      head_only: bool = False,
  ) -> None:
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    self.send_response(status)
    self.send_header("Content-Type", "application/json; charset=utf-8")
    self.send_header("Content-Length", str(len(body)))
    self.send_header("Cache-Control", "no-store")
    self._send_common_headers()
    self.end_headers()
    if not head_only:
      self.wfile.write(body)

  def _send_text(
      self,
      text: str,
      *,
      content_type: str = "text/plain; charset=utf-8",
      status: int = HTTPStatus.OK,
      cache_control: str = "public, max-age=3600",
      head_only: bool = False,
  ) -> None:
    body = text.encode("utf-8")
    self.send_response(status)
    self.send_header("Content-Type", content_type)
    self.send_header("Content-Length", str(len(body)))
    self.send_header("Cache-Control", cache_control)
    self._send_common_headers()
    self.end_headers()
    if not head_only:
      self.wfile.write(body)

  def _send_error_json(self, message: str, status: int) -> None:
    self._send_json({"error": message}, status=status)

  def _read_json_body(self) -> dict[str, Any]:
    raw_len = self.headers.get("Content-Length") or "0"
    try:
      length = int(raw_len)
    except ValueError as exc:
      raise ValueError("Invalid Content-Length header") from exc
    if length <= 0:
      return {}
    if length > 1_000_000:
      raise ValueError("Request body too large")
    raw = self.rfile.read(length)
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
      raise ValueError("JSON body must be an object")
    return data

  def _serve_static(self, rel_path: str, *, head_only: bool = False) -> None:
    clean = rel_path.lstrip("/") or "index.html"
    if clean.startswith("static/"):
      clean = clean[len("static/") :]
    target = (self.server.static_dir / clean).resolve()
    try:
      target.relative_to(self.server.static_dir)
    except ValueError:
      self._send_error_json("Forbidden", HTTPStatus.FORBIDDEN)
      return

    if not target.is_file():
      self._send_error_json("Not found", HTTPStatus.NOT_FOUND)
      return

    content_type, _ = mimetypes.guess_type(str(target))
    if not content_type:
      content_type = "application/octet-stream"
    if content_type.startswith("text/") or content_type in (
        "application/javascript",
        "application/json",
    ):
      content_type = f"{content_type}; charset=utf-8"

    data = target.read_bytes()
    self.send_response(HTTPStatus.OK)
    self.send_header("Content-Type", content_type)
    self.send_header("Content-Length", str(len(data)))
    self.send_header("Cache-Control", "no-cache")
    self._send_common_headers()
    self.end_headers()
    if not head_only:
      self.wfile.write(data)

  def _get_client_id(self) -> str:
    return (self.headers.get("X-Client-Id") or "").strip()

  def _verify_scheduler_token(self) -> bool:
    expected = self.server.scheduler_token
    if not expected:
      return True
    provided = (self.headers.get("X-Scheduler-Token") or "").strip()
    if not provided:
      auth = (self.headers.get("Authorization") or "").strip()
      if auth.lower().startswith("bearer "):
        provided = auth[7:].strip()
    return bool(provided) and hmac.compare_digest(provided, expected)

  def _handle_read_request(self, *, head_only: bool = False) -> None:
    parsed = urllib_parse.urlsplit(self.path)
    path = parsed.path

    if path == "/check-alerts":
      self._send_json(
          {"error": "Method not allowed. Use POST /check-alerts."},
          status=HTTPStatus.METHOD_NOT_ALLOWED,
          head_only=head_only,
      )
      return

    if path == "/api/health":
      self._send_json(
          {
              "status": "ok",
              "source": "publicsports.yongin.go.kr",
              "discovery": self.server.client.get_discovery_status(),
          },
          head_only=head_only,
      )
      return

    if path == "/api/courts":
      self._send_json(
          build_courts_payload(self.server.client), head_only=head_only
      )
      return

    if path == "/api/alerts":
      self._send_json(
          self.server.alert_monitor.get_state(client_id=self._get_client_id()),
          head_only=head_only,
      )
      return

    if path == "/favicon.ico":
      self._serve_static("favicon.svg", head_only=head_only)
      return

    if path == "/robots.txt":
      self._send_text(
          "User-agent: *\nAllow: /\n",
          head_only=head_only,
      )
      return

    if path in ("/m", "/m/", "/mobile", "/mobile.html"):
      self._serve_static("mobile.html", head_only=head_only)
      return

    if path == "/" or path.startswith("/static/") or path in (
        "/index.html",
        "/styles.css",
        "/app.js",
        "/mobile.css",
        "/mobile.js",
        "/alerts_widget.css",
        "/alerts_widget.js",
        "/feedback_widget.css",
        "/feedback_widget.js",
    ):
      self._serve_static(
          "index.html" if path == "/" else path, head_only=head_only
      )
      return

    self._send_error_json("Not found", HTTPStatus.NOT_FOUND)

  def do_GET(self) -> None:  # pylint: disable=invalid-name
    self._handle_read_request(head_only=False)

  def do_HEAD(self) -> None:  # pylint: disable=invalid-name
    self._handle_read_request(head_only=True)

  def do_POST(self) -> None:  # pylint: disable=invalid-name
    parsed = urllib_parse.urlsplit(self.path)
    path = parsed.path

    try:
      body = self._read_json_body()
    except (ValueError, json.JSONDecodeError) as exc:
      self._send_error_json(f"잘못된 요청 본문: {exc}", HTTPStatus.BAD_REQUEST)
      return

    if path == "/api/courts/discover":
      max_pages_raw = body.get("maxPages", 12)
      try:
        max_pages = max(1, min(20, int(max_pages_raw)))
      except (TypeError, ValueError):
        max_pages = 12
      check_month_now = (
          "true"
          if str(body.get("checkSearchMonthNow", "false")).lower() == "true"
          else "false"
      )
      result = self.server.client.discover_courts(
          max_pages=max_pages,
          check_search_month_now=check_month_now,
      )
      payload = build_courts_payload(self.server.client)
      payload["result"] = result
      self._send_json(payload)
      return

    if path == "/api/availability":
      dates = body.get("dates") or []
      resve_ids = body.get("resveIds") or []
      start_hours_raw = body.get("startHours") or []
      only_available = bool(body.get("onlyAvailable", False))
      force_refresh = bool(body.get("forceRefresh", False))

      if not isinstance(dates, list) or not dates:
        self._send_error_json(
            "날짜를 1개 이상 선택해 주세요.", HTTPStatus.BAD_REQUEST
        )
        return
      if not isinstance(resve_ids, list) or not resve_ids:
        self._send_error_json(
            "테니스장 코트를 1개 이상 선택해 주세요.", HTTPStatus.BAD_REQUEST
        )
        return

      unique_dates = [str(d).strip() for d in dates if str(d).strip()]
      unique_ids = [str(r).strip() for r in resve_ids if str(r).strip()]
      pair_count = len(set(unique_dates)) * len(set(unique_ids))
      if pair_count > MAX_QUERY_PAIRS:
        self._send_error_json(
            f"한 번에 조회 가능한 최대 조합(날짜×코트)은 {MAX_QUERY_PAIRS}건입니다 "
            f"(현재 {pair_count}건). 날짜나 코트 선택을 줄여 주세요.",
            HTTPStatus.BAD_REQUEST,
        )
        return

      start_hours: list[int] = []
      if isinstance(start_hours_raw, list):
        for h in start_hours_raw:
          try:
            start_hours.append(int(h))
          except (TypeError, ValueError):
            pass

      try:
        result = self.server.client.query_availability(
            dates=unique_dates,
            resve_ids=unique_ids,
            start_hours=start_hours or None,
            only_available=only_available,
            force_refresh=force_refresh,
        )
      except ValueError as exc:
        self._send_error_json(f"잘못된 날짜 형식: {exc}", HTTPStatus.BAD_REQUEST)
        return

      # Include refreshed court metadata (e.g. newly learned validStartHours).
      result["courts"] = [c.to_dict() for c in self.server.client.list_courts()]
      self._send_json(result)
      return

    if path == "/api/alerts/watches":
      client_id = self._get_client_id()
      try:
        watch = self.server.alert_monitor.create_watch(
            dates=body.get("dates") or [],
            resve_ids=body.get("resveIds") or [],
            start_hours=body.get("startHours") or [],
            label=str(body.get("label") or ""),
            client_id=client_id,
        )
      except ValueError as exc:
        self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
        return
      payload = self.server.alert_monitor.get_state(client_id=client_id)
      payload["watch"] = watch
      self._send_json(payload, status=HTTPStatus.CREATED)
      return

    if path == "/check-alerts":
      if not self._verify_scheduler_token():
        self._send_error_json(
            "유효한 스케줄러 인증 토큰이 필요합니다.",
            HTTPStatus.UNAUTHORIZED,
        )
        return
      result = self.server.alert_monitor.check_once(respect_quiet_hours=True)
      self._send_json({
          "status": "skipped" if result.get("skipped") else "ok",
          **result,
      })
      return

    if path == "/api/alerts/check":
      client_id = self._get_client_id()
      result = self.server.alert_monitor.check_once(
          respect_quiet_hours=not bool(body.get("force", False)),
          client_id=client_id,
      )
      payload = self.server.alert_monitor.get_state(client_id=client_id)
      payload["checkResult"] = result
      self._send_json(payload)
      return

    if path == "/api/feedback":
      # Honeypot field for simple spam-bot filtering.
      if str(body.get("website") or "").strip():
        self._send_json(
            {"status": "ok", "feedbackId": uuid.uuid4().hex[:10]},
            status=HTTPStatus.CREATED,
        )
        return

      raw_message = str(body.get("message") or "").strip()
      if len(raw_message) < FEEDBACK_MIN_LENGTH:
        self._send_error_json(
            f"의견 내용을 {FEEDBACK_MIN_LENGTH}자 이상 입력해 주세요.",
            HTTPStatus.BAD_REQUEST,
        )
        return
      if len(raw_message) > FEEDBACK_MAX_LENGTH:
        self._send_error_json(
            f"의견 내용은 최대 {FEEDBACK_MAX_LENGTH}자까지 입력할 수 있습니다.",
            HTTPStatus.BAD_REQUEST,
        )
        return

      raw_category = str(body.get("category") or "other").strip().lower()
      category = raw_category if raw_category in FEEDBACK_CATEGORIES else "other"
      contact = str(body.get("contact") or "").strip()[:120]
      page = str(body.get("page") or "/").strip()[:64] or "/"

      forwarded_for = (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
      client_ip = forwarded_for or (self.client_address[0] if self.client_address else "unknown")
      if not self.server.allow_feedback_from(client_ip):
        self._send_error_json(
            "짧은 시간에 너무 많은 의견이 접수되었습니다. 잠시 후 다시 시도해 주세요.",
            HTTPStatus.TOO_MANY_REQUESTS,
        )
        return

      feedback_id = uuid.uuid4().hex[:10]
      submitted_at_iso = datetime.datetime.now(tz=KST).isoformat(timespec="seconds")
      log_entry = {
          "severity": "INFO",
          "type": "user_feedback",
          "feedbackId": feedback_id,
          "category": category,
          "categoryLabel": FEEDBACK_CATEGORIES[category],
          "message": raw_message,
          "contact": contact,
          "page": page,
          "submittedAtIso": submitted_at_iso,
          "userAgent": (self.headers.get("User-Agent") or "")[:200],
      }
      self.server.record_feedback(log_entry)
      self._send_json(
          {
              "status": "ok",
              "feedbackId": feedback_id,
              "submittedAtIso": submitted_at_iso,
          },
          status=HTTPStatus.CREATED,
      )
      return

    self._send_error_json("Not found", HTTPStatus.NOT_FOUND)

  def do_DELETE(self) -> None:  # pylint: disable=invalid-name
    parsed = urllib_parse.urlsplit(self.path)
    client_id = self._get_client_id()

    alert_prefix = "/api/alerts/watches/"
    if parsed.path.startswith(alert_prefix):
      watch_id = urllib_parse.unquote(parsed.path[len(alert_prefix) :]).strip()
      if not watch_id:
        self._send_error_json("watchId가 필요합니다.", HTTPStatus.BAD_REQUEST)
        return
      removed = self.server.alert_monitor.delete_watch(
          watch_id, client_id=client_id
      )
      if not removed:
        self._send_error_json("알림을 찾을 수 없습니다.", HTTPStatus.NOT_FOUND)
        return
      payload = self.server.alert_monitor.get_state(client_id=client_id)
      payload["deletedWatchId"] = watch_id
      self._send_json(payload)
      return

    if parsed.path == "/api/alerts/events":
      removed_count = self.server.alert_monitor.clear_events(
          client_id=client_id
      )
      payload = self.server.alert_monitor.get_state(client_id=client_id)
      payload["clearedEventCount"] = removed_count
      self._send_json(payload)
      return

    event_prefix = "/api/alerts/events/"
    if parsed.path.startswith(event_prefix):
      event_id = urllib_parse.unquote(parsed.path[len(event_prefix) :]).strip()
      if not event_id:
        self._send_error_json("eventId가 필요합니다.", HTTPStatus.BAD_REQUEST)
        return
      removed = self.server.alert_monitor.delete_event(
          event_id, client_id=client_id
      )
      if not removed:
        self._send_error_json(
            "감지 내역을 찾을 수 없습니다.", HTTPStatus.NOT_FOUND
        )
        return
      payload = self.server.alert_monitor.get_state(client_id=client_id)
      payload["deletedEventId"] = event_id
      self._send_json(payload)
      return

    self._send_error_json("Not found", HTTPStatus.NOT_FOUND)


def create_server(
    client: YonginDirectClient,
    host: str = "0.0.0.0",
    port: int = 8080,
    alert_monitor: StandaloneAlertMonitor | None = None,
    scheduler_token: str = "",
    feedback_webhook_url: str = "",
    feedback_log_path: pathlib.Path | None = None,
    feedback_sender: Callable[[str, dict[str, Any]], bool] | None = None,
) -> YonginHTTPServer:
  return YonginHTTPServer(
      (host, port),
      client,
      alert_monitor=alert_monitor,
      scheduler_token=scheduler_token,
      feedback_webhook_url=feedback_webhook_url,
      feedback_log_path=feedback_log_path,
      feedback_sender=feedback_sender,
  )


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(
      description="용인 테니스장 빈자리 모아보기 (publicsports.yongin.go.kr 직접 연동)"
  )
  parser.add_argument("--host", default="0.0.0.0", help="Bind host (default: 0.0.0.0)")
  parser.add_argument(
      "--port",
      type=int,
      default=int(os.environ.get("PORT", "8080")),
      help="Bind port (default: $PORT or 8080)",
  )
  parser.add_argument(
      "--cache-ttl",
      type=float,
      default=float(os.environ.get("YONGIN_CACHE_TTL", "45.0")),
      help="Per-(date, court) cache TTL in seconds (default: $YONGIN_CACHE_TTL or 45)",
  )
  parser.add_argument(
      "--workers",
      type=int,
      default=int(os.environ.get("YONGIN_WORKERS", "4")),
      help="Concurrent HTTP worker count (1..6, default: $YONGIN_WORKERS or 4)",
  )
  parser.add_argument(
      "--max-pages",
      type=int,
      default=12,
      help="Max pagination pages to scan during court discovery (default: 12)",
  )
  parser.add_argument(
      "--check-month-now",
      choices=("false", "true"),
      default="false",
      help="Initial checkSearchMonthNow query param for court list discovery",
  )
  parser.add_argument(
      "--alert-poll-interval",
      type=int,
      default=int(
          os.environ.get(
              "YONGIN_ALERT_POLL_INTERVAL", str(DEFAULT_POLL_INTERVAL_SECONDS)
          )
      ),
      help=(
          "Expected external Cloud Scheduler check interval in seconds "
          "(display metadata, default: $YONGIN_ALERT_POLL_INTERVAL or 300)"
      ),
  )
  parser.add_argument(
      "--scheduler-token",
      default=os.environ.get("YONGIN_SCHEDULER_TOKEN", ""),
      help=(
          "Optional shared secret required by POST /check-alerts "
          "(via X-Scheduler-Token or Authorization: Bearer)"
      ),
  )
  parser.add_argument(
      "--feedback-webhook-url",
      default=os.environ.get("YONGIN_FEEDBACK_WEBHOOK_URL", ""),
      help=(
          "Optional Discord or Slack webhook URL to forward user feedback "
          "(default: $YONGIN_FEEDBACK_WEBHOOK_URL)"
      ),
  )
  parser.add_argument(
      "--data-dir",
      default=os.environ.get("YONGIN_DATA_DIR", str(APP_DIR)),
      help="Directory for runtime state files (default: $YONGIN_DATA_DIR or app dir)",
  )
  parser.add_argument(
      "--no-auto-discover",
      action="store_true",
      default=os.environ.get("YONGIN_NO_AUTO_DISCOVER", "").lower()
      in ("1", "true", "yes"),
      help="Skip automatic 6+ page court discovery on startup",
  )
  args = parser.parse_args(argv)

  data_dir = pathlib.Path(args.data_dir)
  try:
    data_dir.mkdir(parents=True, exist_ok=True)
  except OSError:
    data_dir = pathlib.Path("/tmp/yongin_tennis_data")
    data_dir.mkdir(parents=True, exist_ok=True)

  client = YonginDirectClient(
      cache_ttl_seconds=args.cache_ttl,
      max_workers=args.workers,
      custom_courts_path=data_dir / "courts_custom.json",
  )
  alert_monitor = StandaloneAlertMonitor(
      client,
      poll_interval_seconds=args.alert_poll_interval,
      state_path=data_dir / "alerts_state.json",
  )

  if not args.no_auto_discover:
    def _bg_discover() -> None:
      print(
          f"[yongin-tennis] 용인시 전체 테니스장 목록 자동 수집 시작 "
          f"(checkSearchMonthNow={args.check_month_now}, max_pages={args.max_pages})...",
          flush=True,
      )
      res = client.discover_courts(
          max_pages=args.max_pages,
          check_search_month_now=args.check_month_now,
      )
      if res.get("error"):
        print(
            f"[yongin-tennis] 코트 수집 완료(일부 오류): "
            f"{res['discoveredCount']}개 발견 / {res['pagesScanned']}페이지 / 오류: {res['error']}",
            flush=True,
        )
      else:
        print(
            f"[yongin-tennis] 코트 수집 완료: "
            f"{res['discoveredCount']}개 발견 ({res['pagesScanned']}페이지, 총 {res['totalCourts']}개 코트)",
            flush=True,
        )

    threading.Thread(target=_bg_discover, daemon=True).start()

  httpd = create_server(
      client,
      host=args.host,
      port=args.port,
      alert_monitor=alert_monitor,
      scheduler_token=args.scheduler_token,
      feedback_webhook_url=args.feedback_webhook_url,
      feedback_log_path=data_dir / "feedback_log.jsonl",
  )

  shutdown_started = threading.Event()

  def _handle_sigterm(signum: int, _frame: Any) -> None:
    if shutdown_started.is_set():
      return
    shutdown_started.set()
    print(
        f"\n[yongin-tennis] 종료 시그널({signum}) 수신 — 서버를 정상 종료합니다.",
        flush=True,
    )
    threading.Thread(target=httpd.shutdown, daemon=True).start()

  if hasattr(signal, "SIGTERM"):
    signal.signal(signal.SIGTERM, _handle_sigterm)

  display_host = "localhost" if args.host in ("0.0.0.0", "") else args.host
  print(
      f"[yongin-tennis] 서버 실행 중: http://{display_host}:{args.port} "
      f"(모바일: /m, 알림 체크: POST /check-alerts · 야간 중단 00:10~06:00 KST)",
      flush=True,
  )
  try:
    httpd.serve_forever()
  except KeyboardInterrupt:
    print("\n[yongin-tennis] 서버를 종료합니다.", flush=True)
  finally:
    httpd.server_close()
  return 0


if __name__ == "__main__":
  sys.exit(main())
