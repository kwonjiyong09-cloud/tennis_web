"""Zero-dependency court availability alert monitor for serverless Cloud Run.

Designed to be triggered externally (e.g., Cloud Scheduler calling
`POST /check-alerts` every 5 minutes) with `min-instances=0`, without running
an internal background sleep/polling thread. Emits AlertEvent records ONLY when
a slot newly transitions from BOOKED -> AVAILABLE (preventing repeat alerts for
already-open slots).
"""

from __future__ import annotations

import collections
import dataclasses
import datetime
import json
import pathlib
import re
import threading
import time
from typing import Any, Callable, Sequence
import uuid

from yongin_client import KST, YonginDirectClient

DEFAULT_POLL_INTERVAL_SECONDS = 300
QUIET_START_MINUTE_KST = 10  # 00:10 KST (inclusive)
QUIET_END_MINUTE_KST = 6 * 60  # 06:00 KST (exclusive; resumes at 06:00)
QUIET_WINDOW_LABEL_KST = "00:10~06:00"
MAX_WATCHES = 20
MAX_TOTAL_WATCHES = 200
MAX_PAIRS_PER_WATCH = 60
MAX_EVENTS = 250
MAX_EVENTS_PER_CLIENT = 50
_CLIENT_ID_CLEAN_RE = re.compile(r"[^A-Za-z0-9_-]")


def normalize_client_id(raw: str | None) -> str:
  """Sanitizes an anonymous per-browser client ID (alphanumeric, -, _)."""
  if not raw:
    return ""
  return _CLIENT_ID_CLEAN_RE.sub("", str(raw).strip())[:64]


def _now_kst(clock: Callable[[], float]) -> datetime.datetime:
  return datetime.datetime.fromtimestamp(clock(), tz=KST)


def is_quiet_hours_kst(dt: datetime.datetime) -> bool:
  """Returns True during 00:10~05:59 KST when alert checks are disabled."""
  kst_dt = dt.astimezone(KST) if dt.tzinfo else dt.replace(tzinfo=KST)
  minute_of_day = kst_dt.hour * 60 + kst_dt.minute
  return QUIET_START_MINUTE_KST <= minute_of_day < QUIET_END_MINUTE_KST


@dataclasses.dataclass
class WatchEntry:
  """One active user watch monitored on the backend."""

  id: str
  label: str
  dates: list[str]
  resve_ids: list[str]
  start_hours: list[int]
  created_at_iso: str
  client_id: str = ""
  last_checked_at_iso: str = ""
  last_triggered_at_iso: str = ""
  triggered_count: int = 0
  known_available_keys: set[tuple[str, str, int]] = dataclasses.field(
      default_factory=set
  )

  def to_dict(self) -> dict[str, Any]:
    return {
        "id": self.id,
        "clientId": self.client_id,
        "label": self.label,
        "dates": list(self.dates),
        "resveIds": list(self.resve_ids),
        "startHours": list(self.start_hours),
        "createdAtIso": self.created_at_iso,
        "lastCheckedAtIso": self.last_checked_at_iso,
        "lastTriggeredAtIso": self.last_triggered_at_iso,
        "triggeredCount": self.triggered_count,
        "knownOpenCount": len(self.known_available_keys),
    }


class StandaloneAlertMonitor:
  """On-demand alert checker detecting newly opened slots (Cloud Scheduler driven)."""

  def __init__(
      self,
      client: YonginDirectClient,
      *,
      poll_interval_seconds: int = DEFAULT_POLL_INTERVAL_SECONDS,
      state_path: pathlib.Path | None = None,
      clock: Callable[[], float] | None = None,
  ) -> None:
    self._client = client
    self._poll_interval_seconds = max(60, int(poll_interval_seconds))
    self._state_path = state_path
    self._clock = clock or time.time

    self._lock = threading.Lock()
    self._watches: dict[str, WatchEntry] = {}
    self._events: collections.deque[dict[str, Any]] = collections.deque(
        maxlen=MAX_EVENTS
    )
    self._last_check_run_iso: str = ""

    self._load_state()

  @property
  def poll_interval_seconds(self) -> int:
    return self._poll_interval_seconds

  def _load_state(self) -> None:
    if not self._state_path or not self._state_path.is_file():
      return
    try:
      raw = json.loads(self._state_path.read_text(encoding="utf-8"))
      for item in raw.get("watches") or []:
        known = {
            (str(k[0]), str(k[1]), int(k[2]))
            for k in (item.get("knownOpenKeys") or [])
            if isinstance(k, list) and len(k) == 3
        }
        watch = WatchEntry(
            id=str(item["id"]),
            client_id=normalize_client_id(item.get("clientId")),
            label=str(item.get("label") or ""),
            dates=[str(d) for d in item.get("dates") or []],
            resve_ids=[str(r) for r in item.get("resveIds") or []],
            start_hours=[int(h) for h in item.get("startHours") or []],
            created_at_iso=str(item.get("createdAtIso") or ""),
            last_checked_at_iso=str(item.get("lastCheckedAtIso") or ""),
            last_triggered_at_iso=str(item.get("lastTriggeredAtIso") or ""),
            triggered_count=int(item.get("triggeredCount") or 0),
            known_available_keys=known,
        )
        self._watches[watch.id] = watch
      for ev in raw.get("events") or []:
        if isinstance(ev, dict) and ev.get("id"):
          self._events.append(ev)
    except (OSError, ValueError, KeyError, TypeError):
      pass

  def _save_state_locked(self) -> None:
    if not self._state_path:
      return
    payload = {
        "watches": [
            {
                **w.to_dict(),
                "knownOpenKeys": [
                    [d, r, h] for (d, r, h) in sorted(w.known_available_keys)
                ],
            }
            for w in self._watches.values()
        ],
        "events": list(self._events),
    }
    try:
      tmp = self._state_path.with_suffix(".tmp")
      tmp.write_text(
          json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
      )
      tmp.replace(self._state_path)
    except OSError:
      pass

  def _build_default_label(
      self, dates: Sequence[str], resve_ids: Sequence[str]
  ) -> str:
    courts_by_id = {c.resve_id: c for c in self._client.list_courts()}
    venues = list(
        dict.fromkeys(
            courts_by_id[rid].venue_name.replace(" 테니스장", "")
            for rid in resve_ids
            if rid in courts_by_id
        )
    )
    if len(venues) == 1:
      court_part = f"{venues[0]} {len(resve_ids)}면"
    elif venues:
      court_part = f"{venues[0]} 외 {len(venues) - 1}곳 ({len(resve_ids)}면)"
    else:
      court_part = f"{len(resve_ids)}면"

    if len(dates) == 1:
      d0 = datetime.date.fromisoformat(dates[0])
      date_part = f"{d0.month}/{d0.day}"
    else:
      d0 = datetime.date.fromisoformat(dates[0])
      d1 = datetime.date.fromisoformat(dates[-1])
      date_part = f"{d0.month}/{d0.day}~{d1.month}/{d1.day} ({len(dates)}일)"
    return f"{court_part} · {date_part}"

  def get_state(self, *, client_id: str = "") -> dict[str, Any]:
    now_dt = _now_kst(self._clock)
    cid = normalize_client_id(client_id)
    with self._lock:
      watches = sorted(
          (w.to_dict() for w in self._watches.values() if w.client_id == cid),
          key=lambda item: item["createdAtIso"],
          reverse=True,
      )
      events = [
          ev
          for ev in self._events
          if normalize_client_id(ev.get("clientId")) == cid
      ][:MAX_EVENTS_PER_CLIENT]
      last_check_run_iso = self._last_check_run_iso
    return {
        "watches": watches,
        "events": events,
        "pollIntervalSeconds": self._poll_interval_seconds,
        "triggerMode": "scheduler",
        "quietWindowKst": QUIET_WINDOW_LABEL_KST,
        "isQuietHours": is_quiet_hours_kst(now_dt),
        "lastCheckRunIso": last_check_run_iso,
        "serverTimeIso": now_dt.isoformat(timespec="seconds"),
    }

  def create_watch(
      self,
      *,
      dates: Sequence[str],
      resve_ids: Sequence[str],
      start_hours: Sequence[int] | None = None,
      label: str = "",
      client_id: str = "",
  ) -> dict[str, Any]:
    cid = normalize_client_id(client_id)
    clean_dates = sorted({
        datetime.date.fromisoformat(str(d).strip()).isoformat()
        for d in dates
        if str(d).strip()
    })
    if not clean_dates:
      raise ValueError("알림 받을 날짜를 1개 이상 선택해 주세요.")

    courts_by_id = {c.resve_id: c for c in self._client.list_courts()}
    clean_ids = list(
        dict.fromkeys(
            str(r).strip() for r in resve_ids if str(r).strip() in courts_by_id
        )
    )
    if not clean_ids:
      raise ValueError("알림 받을 코트를 1개 이상 선택해 주세요.")

    pair_count = len(clean_dates) * len(clean_ids)
    if pair_count > MAX_PAIRS_PER_WATCH:
      raise ValueError(
          f"한 알림당 최대 {MAX_PAIRS_PER_WATCH}개(날짜×코트) 조합까지 감시할 수"
          f" 있습니다 (현재 {pair_count}개)."
      )

    valid_hours = {
        h for rid in clean_ids for h in courts_by_id[rid].valid_start_hours
    }
    if start_hours:
      clean_hours = sorted({int(h) for h in start_hours if int(h) in valid_hours})
    else:
      clean_hours = sorted(valid_hours)
    if not clean_hours:
      clean_hours = sorted(valid_hours)

    with self._lock:
      client_count = sum(1 for w in self._watches.values() if w.client_id == cid)
      if client_count >= MAX_WATCHES:
        raise ValueError(f"최대 {MAX_WATCHES}개의 알림까지 등록할 수 있습니다.")
      if len(self._watches) >= MAX_TOTAL_WATCHES:
        raise ValueError("서버 감시 한도에 도달했습니다. 잠시 후 다시 시도해 주세요.")

    # Capture current open slots as baseline without firing an immediate alert.
    baseline = self._client.query_availability(
        dates=clean_dates,
        resve_ids=clean_ids,
        start_hours=clean_hours,
        only_available=False,
        force_refresh=False,
    )
    known_open: set[tuple[str, str, int]] = {
        (str(s["date"]), str(s["resveId"]), int(s["startHour"]))
        for s in (baseline.get("slots") or [])
        if s.get("status") == "AVAILABLE"
    }

    now_iso = _now_kst(self._clock).isoformat(timespec="seconds")
    watch = WatchEntry(
        id=uuid.uuid4().hex[:10],
        client_id=cid,
        label=(label or "").strip() or self._build_default_label(clean_dates, clean_ids),
        dates=clean_dates,
        resve_ids=clean_ids,
        start_hours=clean_hours,
        created_at_iso=now_iso,
        last_checked_at_iso=now_iso,
        known_available_keys=known_open,
    )
    with self._lock:
      self._watches[watch.id] = watch
      self._save_state_locked()
    return watch.to_dict()

  def delete_watch(self, watch_id: str, *, client_id: str = "") -> bool:
    cid = normalize_client_id(client_id)
    with self._lock:
      existing = self._watches.get(watch_id)
      if existing is None or existing.client_id != cid:
        return False
      del self._watches[watch_id]
      self._save_state_locked()
      return True

  def delete_event(self, event_id: str, *, client_id: str = "") -> bool:
    cid = normalize_client_id(client_id)
    with self._lock:
      before = len(self._events)
      kept = [
          ev
          for ev in self._events
          if not (
              str(ev.get("id") or "") == event_id
              and normalize_client_id(ev.get("clientId")) == cid
          )
      ]
      if len(kept) == before:
        return False
      self._events = collections.deque(kept, maxlen=MAX_EVENTS)
      self._save_state_locked()
      return True

  def clear_events(self, *, client_id: str = "") -> int:
    cid = normalize_client_id(client_id)
    with self._lock:
      before = len(self._events)
      kept = [
          ev
          for ev in self._events
          if normalize_client_id(ev.get("clientId")) != cid
      ]
      removed = before - len(kept)
      if removed > 0:
        self._events = collections.deque(kept, maxlen=MAX_EVENTS)
        self._save_state_locked()
      return removed

  def check_once(
      self,
      *,
      respect_quiet_hours: bool = True,
      client_id: str | None = None,
  ) -> dict[str, Any]:
    now_dt = _now_kst(self._clock)
    today_iso = now_dt.date().isoformat()
    now_iso = now_dt.isoformat(timespec="seconds")
    filter_cid = normalize_client_id(client_id) if client_id is not None else None

    if respect_quiet_hours and is_quiet_hours_kst(now_dt):
      return {
          "checkedWatchCount": 0,
          "newEventCount": 0,
          "newEvents": [],
          "skipped": True,
          "reason": "quiet_hours",
          "quietWindowKst": QUIET_WINDOW_LABEL_KST,
          "checkedAtIso": now_iso,
      }

    with self._lock:
      self._last_check_run_iso = now_iso
      active = [
          dataclasses.replace(
              w, known_available_keys=set(w.known_available_keys)
          )
          for w in self._watches.values()
          if any(d >= today_iso for d in w.dates)
          and (filter_cid is None or w.client_id == filter_cid)
      ]

    if not active:
      return {
          "checkedWatchCount": 0,
          "newEventCount": 0,
          "newEvents": [],
          "skipped": False,
          "checkedAtIso": now_iso,
      }

    courts_by_id = {c.resve_id: c for c in self._client.list_courts()}
    ids_by_date: dict[str, set[str]] = collections.defaultdict(set)
    for w in active:
      for d in w.dates:
        if d < today_iso:
          continue
        for rid in w.resve_ids:
          if rid in courts_by_id:
            ids_by_date[d].add(rid)

    slots_by_pair: dict[tuple[str, str], list[dict[str, Any]]] = (
        collections.defaultdict(list)
    )
    for d, rids in sorted(ids_by_date.items()):
      res = self._client.query_availability(
          dates=[d],
          resve_ids=sorted(rids),
          start_hours=None,
          only_available=False,
          force_refresh=True,
      )
      for s in res.get("slots") or []:
        slots_by_pair[(str(s["date"]), str(s["resveId"]))].append(s)

    new_events: list[dict[str, Any]] = []
    with self._lock:
      for snapshot in active:
        live = self._watches.get(snapshot.id)
        if live is None:
          continue
        hour_set = set(live.start_hours)
        updated_known = set(live.known_available_keys)
        newly_opened: list[dict[str, Any]] = []

        for d in live.dates:
          if d < today_iso:
            continue
          for rid in live.resve_ids:
            pair_slots = slots_by_pair.get((d, rid))
            if not pair_slots:
              continue

            current_open: set[tuple[str, str, int]] = set()
            slot_map: dict[tuple[str, str, int], dict[str, Any]] = {}
            for s in pair_slots:
              sh = int(s["startHour"])
              if sh not in hour_set:
                continue
              key = (d, rid, sh)
              if s.get("status") == "AVAILABLE":
                current_open.add(key)
                slot_map[key] = s

            prev_open = {k for k in updated_known if k[0] == d and k[1] == rid}
            opened_keys = sorted(current_open - prev_open)
            updated_known -= prev_open
            updated_known |= current_open

            for key in opened_keys:
              s = slot_map[key]
              newly_opened.append({
                  "date": s["date"],
                  "startHour": s["startHour"],
                  "endHour": s["endHour"],
                  "endTimeLabel": s["endTimeLabel"],
                  "timeRange": s["timeRange"],
                  "resveId": s["resveId"],
                  "venueName": s["venueName"],
                  "courtName": s["courtName"],
                  "district": s["district"],
                  "surfaceLabel": s["surfaceLabel"],
                  "feeKrw": s["feeKrw"],
                  "bookingUrl": s["bookingUrl"],
              })

        live.known_available_keys = {k for k in updated_known if k[0] >= today_iso}
        live.last_checked_at_iso = now_iso

        if newly_opened:
          newly_opened.sort(
              key=lambda item: (
                  item["date"],
                  item["startHour"],
                  item["venueName"],
                  item["courtName"],
              )
          )
          live.last_triggered_at_iso = now_iso
          live.triggered_count += 1
          event = {
              "id": uuid.uuid4().hex[:12],
              "clientId": live.client_id,
              "watchId": live.id,
              "watchLabel": live.label,
              "detectedAtIso": now_iso,
              "slots": newly_opened,
          }
          self._events.appendleft(event)
          new_events.append(event)

      self._save_state_locked()

    return {
        "checkedWatchCount": len(active),
        "newEventCount": len(new_events),
        "newEvents": new_events,
        "skipped": False,
        "checkedAtIso": now_iso,
    }
