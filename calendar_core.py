"""Google calendar retrieval and pure rule evaluation. No IoX or web dependencies."""
from __future__ import annotations

import json
import math
import os
import re
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone, date
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests

UTC = timezone.utc
MAX_RULES = 100
MAX_EVENTS = 20000
MAX_CALENDARS = 250
ADDRESS = re.compile(r"r[0-9a-f]{12}\Z")
RGB_COLOR = re.compile(r"#[0-9a-fA-F]{6}\Z")
EVENT_COLOR_IDS = frozenset(str(i) for i in range(1, 12))
DEFAULT_EVENT_COLOR = "default"
# Canonical Google UI colors for backward-compatible legacy rules.
LEGACY_EVENT_RGB = dict(zip(
    map(str, range(1, 12)),
    ("#7986cb", "#33b679", "#8e24aa", "#e67c73", "#f6bf26",
     "#f4511e", "#039be5", "#616161", "#3f51b5", "#0b8043", "#d50000")
))
GOOGLE_ROOT = "https://www.googleapis.com/calendar/v3"
DEFAULT_CONFIG = {"revision": 0, "poll_seconds": 60, "lookahead_days": 30,
                  "calendar_ids": [], "rules": [], "retired": []}

class CalendarError(Exception):
    pass

class CalendarAuthorizationError(CalendarError):
    """An absent or rejected Google token, distinct from service errors."""
    pass

def utcnow():
    return datetime.now(UTC)

def stamp(value):
    return value.astimezone(UTC).isoformat(timespec="seconds")

def parse_stamp(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Timestamp has no timezone")
    return dt.astimezone(UTC)

def atomic_json(path, value, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)

def read_json(path, default):
    try:
        with Path(path).open(encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default

def integer(value, low, high, label):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{label} must be an integer from {low} to {high}")
    return value

def string(value, limit, label, empty=False):
    if not isinstance(value, str) or len(value) > limit or (not empty and not value.strip()):
        raise ValueError(f"Invalid {label}")
    return value.strip()

def normalize_config(raw, previous=None):
    if not isinstance(raw, dict):
        raise ValueError("Configuration must be an object")
    config = {
        "revision": integer(raw.get("revision", 0), 0, 2**53-1, "Revision"),
        "poll_seconds": integer(raw.get("poll_seconds", 60), 30, 1800, "Poll interval"),
        "lookahead_days": integer(raw.get("lookahead_days", 30), 1, 365, "Lookahead days"),
    }
    ids = raw.get("calendar_ids", [])
    if not isinstance(ids, list) or len(ids) > MAX_CALENDARS:
        raise ValueError("Invalid calendar selection")
    config["calendar_ids"] = list(dict.fromkeys(string(x, 1024, "calendar ID") for x in ids))
    rules = raw.get("rules", [])
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise ValueError(f"At most {MAX_RULES} rules are supported")
    old_ids = {r["id"] for r in previous["rules"]} if previous is not None else None
    retired = set(previous["retired"]) if previous is not None else set(raw.get("retired", []))
    if any(not isinstance(x, str) or not ADDRESS.fullmatch(x) for x in retired):
        raise ValueError("Invalid retired node address")
    used = set()
    normalized = []
    for rule in rules:
        if not isinstance(rule, dict):
            raise ValueError("Invalid rule")
        addr = rule.get("id", "")
        if addr == "":
            addr = "r" + uuid.uuid4().hex[:12]
            while addr in used or addr in retired or (old_ids is not None and addr in old_ids):
                addr = "r" + uuid.uuid4().hex[:12]
        elif not isinstance(addr, str) or not ADDRESS.fullmatch(addr) or (
            old_ids is not None and addr not in old_ids
        ):
            raise ValueError("Invalid or unknown rule address")
        if addr in used or addr in retired:
            raise ValueError("Duplicate or retired rule address")
        used.add(addr)
        name = string(rule.get("name"), 64, "rule name")
        calendar_id = string(rule.get("calendar_id", ""), 1024, "rule calendar", empty=True)
        enabled = rule.get("enabled", False)
        field = rule.get("field", "title")
        match = rule.get("match", "contains")
        if field not in ("title", "location", "description", "any", "color"):
            raise ValueError("Invalid match field")
        if match not in ("contains", "exact"):
            raise ValueError("Invalid match method")
        query = string(rule.get("query"), 512, "match text")
        if field == "color":
            if query.startswith("rgb:") and rgb_color(query[4:]):
                query = "rgb:" + rgb_color(query[4:])
            elif query not in EVENT_COLOR_IDS | {DEFAULT_EVENT_COLOR}:
                raise ValueError("Select a valid Google event color (exact match)")
            if match != "exact":
                raise ValueError("Select a valid Google event color (exact match)")
        if type(enabled) is not bool:
            raise ValueError("Invalid enabled value")
        if enabled and calendar_id and calendar_id not in config["calendar_ids"]:
            raise ValueError(f"Select the calendar used by rule {name}, or disable the rule")
        normalized.append({"id": addr, "name": name, "calendar_id": calendar_id,
                           "field": field, "match": match, "query": query,
                           "enabled": enabled})
    if old_ids is not None:
        retired.update(old_ids - used)
    config["rules"] = normalized
    config["retired"] = sorted(retired)
    return config

def endpoint_time(raw, calendar_tz):
    if not isinstance(raw, dict):
        raise ValueError("Missing event time")
    if "dateTime" in raw:
        dt = datetime.fromisoformat(raw["dateTime"].replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo(raw.get("timeZone") or calendar_tz))
        return dt.astimezone(UTC)
    if "date" in raw:
        day = date.fromisoformat(raw["date"])
        return datetime.combine(day, datetime.min.time(), ZoneInfo(calendar_tz)).astimezone(UTC)
    raise ValueError("Missing event date")

def clean_event(raw, calendar):
    if raw.get("status") == "cancelled":
        return None
    start = endpoint_time(raw.get("start"), calendar["timezone"])
    end = endpoint_time(raw.get("end"), calendar["timezone"])
    if end < start:
        raise ValueError("Event end precedes start")
    # Zero-length events can still appear in countdowns.
    event_id = raw.get("id")
    if not isinstance(event_id, str) or not event_id:
        raise ValueError("Missing event ID")
    values = {key: str(raw.get(source) or "") for key, source in
              (("title", "summary"), ("location", "location"), ("description", "description"))}
    color_id = raw.get("colorId")
    if color_id is not None and not isinstance(color_id, str):
        raise ValueError("Invalid event color ID")
    label_id = raw.get("eventLabelId")
    if label_id is not None and not isinstance(label_id, str):
        raise ValueError("Invalid event label ID")
    return {"id": event_id, "calendar_id": calendar["id"], "calendar": calendar["name"],
            "start": stamp(start), "end": stamp(end),
            "all_day": "date" in raw["start"],
            "color_id": color_id or None,
            "label_id": label_id or None,
            "assigned_color": LEGACY_EVENT_RGB.get(color_id) if not label_id else None,
            "label_name": None,
            "color": rgb_color(calendar.get("color")), **values}

def rgb_color(value):
    return value.lower() if isinstance(value, str) and RGB_COLOR.fullmatch(value) else None

class GoogleCalendar:
    """Read-only REST API. An incomplete response is not a successful snapshot."""
    def __init__(self, token_provider, session=None):
        self.token_provider = token_provider
        self.session = session or requests.Session()
        if session is None:
            self.session.trust_env = False
        self._event_colors = {}
        self._color_retry_at = 0

    def event_colors(self, token, deadline):
        """Optional presentation metadata must never invalidate event state."""
        now = time.monotonic()
        remaining = deadline - now
        if now < self._color_retry_at or remaining < 1:
            return self._event_colors
        self._color_retry_at = now + 300
        try:
            response = self.session.get(GOOGLE_ROOT + "/colors",
                headers={"Authorization": "Bearer " + token, "Accept": "application/json"},
                timeout=(min(3, remaining), min(3, remaining)), allow_redirects=False)
            try:
                if response.status_code != 200:
                    return self._event_colors
                data = response.json()
                if not isinstance(data, dict) or data.get("kind") != "calendar#colors" or not isinstance(data.get("event"), dict):
                    return self._event_colors
                colors = {key: rgb_color(value.get("background"))
                          for key, value in data["event"].items() if isinstance(value, dict)}
                self._event_colors = {key: value for key, value in colors.items() if value}
                self._color_retry_at = now + 86400
            finally:
                response.close()
        except (requests.RequestException, ValueError, TypeError):
            pass
        return self._event_colors

    def get_json(self, path, params, token, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise CalendarError("Google refresh exceeded its time limit")
        try:
            response = self.session.get(GOOGLE_ROOT + path,
                params=params, headers={"Authorization": "Bearer " + token,
                                         "Accept": "application/json"},
                timeout=(min(5, remaining), min(15, remaining)),
                allow_redirects=False)
        except requests.RequestException as exc:
            raise CalendarError(f"Google connection failed ({type(exc).__name__})") from None
        try:
            if response.status_code != 200:
                code = response.status_code
                if code == 401:
                    raise CalendarAuthorizationError("Google HTTP 401: Authenticate again")
                hint = {403: "Check Calendar API permission and read-only scope",
                        429: "Google rate limit"}.get(code, "Try again later")
                raise CalendarError(f"Google HTTP {code}: {hint}")
            data = response.json()
        except ValueError:
            raise CalendarError("Google returned invalid JSON") from None
        finally:
            response.close()
        return data

    def calendar_labels(self, path, token, deadline):
        data = self.get_json(path, {"eventLabelVersion": 1}, token, deadline)
        if not isinstance(data, dict) or data.get("kind") != "calendar#calendar":
            raise CalendarError("Google returned invalid calendar label metadata")
        props = data.get("labelProperties", {})
        items = props.get("eventLabels", []) if isinstance(props, dict) else None
        if not isinstance(items, list) or len(items) > 200:
            raise CalendarError("Google returned invalid calendar label metadata")
        labels = {}
        for item in items:
            if not isinstance(item, dict):
                raise CalendarError("Google returned an invalid event label")
            lid = item.get("id")
            color = rgb_color(item.get("backgroundColor"))
            name = item.get("name") or ""
            if not isinstance(lid, str) or not lid or lid in labels or not color or not isinstance(name, str):
                raise CalendarError("Google returned an invalid event label")
            labels[lid] = {"id": lid, "color": color, "name": name[:50]}
        return labels

    def pages(self, path, params, token, deadline, limit):
        result = []
        seen = set()
        pages = 0
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or pages >= 200:
                raise CalendarError("Google refresh exceeded its time or page limit")
            data = self.get_json(path, params, token, deadline)
            expected_kind = "calendar#calendarList" if path == "/users/me/calendarList" else "calendar#events"
            if not isinstance(data, dict) or data.get("kind") != expected_kind or not isinstance(data.get("items", []), list):
                raise CalendarError("Google returned an invalid list")
            if not all(isinstance(item, dict) for item in data.get("items", [])):
                raise CalendarError("Google returned a malformed list item")
            result.extend(data.get("items", []))
            pages += 1
            if len(result) > limit:
                raise CalendarError("Google response exceeded the configured safety limit")
            nxt = data.get("nextPageToken")
            if not nxt:
                return result, pages
            if not isinstance(nxt, str) or nxt in seen:
                raise CalendarError("Invalid or repeated Google pagination token")
            seen.add(nxt)
            params = {**params, "pageToken": nxt}

    def fetch(self, config, now=None, on_discovery=None):
        now = now or utcnow()
        try:
            token = self.token_provider()
        except ValueError as exc:
            raise CalendarAuthorizationError(f"Google authorization unavailable ({type(exc).__name__})") from None
        except Exception as exc:
            raise CalendarError(f"Google authorization unavailable ({type(exc).__name__})") from None
        if not isinstance(token, str) or not token.strip():
            raise CalendarAuthorizationError("Google is not authorized. Use Authenticate on the plugin Overview page.")
        deadline = time.monotonic() + 100
        raw_calendars, discovery_pages = self.pages("/users/me/calendarList",
            {"maxResults": 250, "showHidden": "true", "showDeleted": "false"},
            token, deadline, MAX_CALENDARS)
        calendars = []
        for raw in raw_calendars:
            cid = raw.get("id")
            if not isinstance(cid, str) or not cid:
                raise CalendarError("Google returned a calendar without an ID")
            if raw.get("deleted"):
                continue
            access = raw.get("accessRole", "")
            calendars.append({"id": cid, "name": raw.get("summaryOverride") or raw.get("summary") or cid,
                              "timezone": raw.get("timeZone") or "UTC", "access": access,
                              "color": rgb_color(raw.get("backgroundColor")),
                              "readable": access in ("reader", "writer", "owner"),
                              "primary": bool(raw.get("primary")), "hidden": bool(raw.get("hidden"))})
        calendars.sort(key=lambda cal: (not cal["primary"], cal["name"].casefold()))
        if on_discovery:
            on_discovery(calendars)
        by_id = {c["id"]: c for c in calendars}
        selected = config["calendar_ids"]
        # Google timeMin filters by event END, so currently ongoing events are included.
        lower = now - timedelta(days=1)
        upper = now + timedelta(days=config["lookahead_days"])
        events = []
        counts = []
        event_labels = []
        for cid in selected:
            cal = by_id.get(cid)
            if not cal or not cal["readable"]:
                raise CalendarError("A selected calendar is missing or unreadable. Review the calendar selection.")
            try:
                path = "/calendars/" + quote(cid, safe="")
                raw_events, pages = self.pages(path + "/events",
                    {"timeMin": stamp(lower), "timeMax": stamp(upper), "singleEvents": "true",
                     "showDeleted": "false", "orderBy": "startTime", "maxResults": 2500,
                     "eventLabelVersion": 1},
                    token, deadline, MAX_EVENTS - len(events))
                color_rules = any(r["enabled"] and r["field"] == "color" and
                                  (not r["calendar_id"] or r["calendar_id"] == cid)
                                  for r in config["rules"])
                try:
                    labels = self.calendar_labels(path, token, deadline)
                    labels_available = True
                except CalendarAuthorizationError:
                    raise
                except CalendarError:
                    if color_rules:
                        raise CalendarError("Event color palette unavailable; previous rule state retained") from None
                    labels = {}
                    labels_available = False
                event_labels.append({"calendar_id": cid, "labels": list(labels.values()),
                                     "available": labels_available})
                unique = {}
                for raw in raw_events:
                    item = clean_event(raw, cal)
                    if item is not None:
                        if item["label_id"]:
                            label = labels.get(item["label_id"])
                            if label:
                                item.update(assigned_color=label["color"], color=label["color"],
                                            label_name=label["name"] or None)
                            elif color_rules:
                                raise CalendarError("Unknown assigned event color; previous rule state retained")
                            else:
                                item["color"] = None
                        unique[item["id"]] = item
                cleaned = list(unique.values())
            except (ValueError, TypeError, KeyError) as exc:
                raise CalendarError("Google returned a malformed event; previous snapshot retained") from None
            except CalendarAuthorizationError:
                raise
            except CalendarError as exc:
                # Calendar names are intentionally kept out of error logs.
                raise CalendarError(f"Selected calendar {selected.index(cid)+1} of {len(selected)}: {exc}") from None
            counts.append({"id": cid, "count": len(cleaned), "pages": pages, "raw_count": len(raw_events)})
            events.extend(cleaned)
            if len(events) > MAX_EVENTS:
                raise CalendarError("Too many events; reduce calendar selection or lookahead")
        if any(e["color_id"] and not e["label_id"] for e in events):
            palette = self.event_colors(token, deadline)
            for event in events:
                if not event["label_id"]:
                    event["color"] = palette.get(event["color_id"], event["color"])
        events.sort(key=lambda x: (x["start"], x["calendar_id"], x["id"]))
        return {"revision": config["revision"], "fetched_at": stamp(utcnow()),
                "window_start": stamp(lower), "window_end": stamp(upper), "calendar_pages": discovery_pages,
                "calendars": calendars, "counts": counts, "events": events,
                "event_colors": dict(self._event_colors), "event_labels": event_labels}

def matches(rule, event):
    if rule["calendar_id"] and rule["calendar_id"] != event["calendar_id"]:
        return False
    if rule["field"] == "color":
        # A pre-color cached snapshot is not evidence that an event has the
        # default color. Explicit color IDs do not depend on palette retrieval.
        if "color_id" not in event:
            return False
        color = event["color_id"]
        label = event.get("label_id")
        query = rule["query"]
        if query == DEFAULT_EVENT_COLOR:
            return color is None and not label
        # A label supersedes legacy colorId when both are supplied.
        # RGB rules match explicit assignments only, never the calendar default.
        assigned = event.get("assigned_color") if label else LEGACY_EVENT_RGB.get(color)
        if query.startswith("rgb:"):
            return assigned == query[4:]
        if label:
            return assigned == LEGACY_EVENT_RGB.get(query)
        return color == query
    keys = ("title", "location", "description") if rule["field"] == "any" else (rule["field"],)
    needle = rule["query"].casefold()
    for key in keys:
        value = event[key].casefold()
        if (needle == value if rule["match"] == "exact" else needle in value):
            return True
    return False

def evaluate(config, events, now=None):
    now = now or utcnow()
    results = []
    matched = set()
    parsed = [(e, parse_stamp(e["start"]), parse_stamp(e["end"])) for e in events]
    for r in config["rules"]:
        found = []
        active = []
        upcoming = []
        for event, start, end in parsed:
            if not matches(r, event):
                continue
            found.append(event)
            if r["enabled"]:
                matched.add((event["calendar_id"], event["id"]))
            if start <= now < end:
                active.append(event)
            if start > now:
                upcoming.append((start, event))
        upcoming.sort(key=lambda x: x[0])
        next_event = upcoming[0][1] if upcoming else None
        # Round down to whole minutes; 0 means the last minute before the event.
        countdown = max(0, math.floor((upcoming[0][0] - now).total_seconds() / 60)) if upcoming else -1
        results.append({"id": r["id"], "enabled": r["enabled"],
            "count": len(found), "active": bool(active), "active_events": active,
            "next_event": next_event, "minutes": countdown,
            "matches": [{"calendar_id": e["calendar_id"], "id": e["id"]} for e in found]})
    return results, len(matched)
