"""Single Google refresh worker plus independent rule evaluation clock."""
from __future__ import annotations
import copy
import logging
import threading
import time
from pathlib import Path

from calendar_core import (
    CalendarError, CalendarAuthorizationError, DEFAULT_CONFIG, atomic_json, evaluate, normalize_config,
    parse_stamp, read_json, stamp, utcnow,
)

class Runtime:
    def __init__(self, directory, google, publisher=None, logger=None):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.google = google
        self.publisher = publisher
        self.logger = logger or logging.getLogger(__name__)
        self.lock = threading.RLock()
        self.refresh_request = threading.Event()
        self.stopping = threading.Event()
        self.config_path = self.directory / "calendar_config.json"
        self.snapshot_path = self.directory / "calendar_snapshot.json"
        # Do not silently reset corrupt configuration (would orphan rules).
        self.config = normalize_config(read_json(self.config_path, copy.deepcopy(DEFAULT_CONFIG)))
        self.snapshot = None
        self.calendars = []
        self.last_success = None
        self.last_attempt = None
        self.last_error = None
        self.cache_error = None
        self.fresh_at = None
        self.refreshing = False
        self.google_connected = False
        self.authorization_required = None
        self.node_error = None
        self.node_status = {}
        self.results = []
        self.matched_count = 0
        self.valid = False
        self.history = []
        self.threads = []
        try:
            saved = read_json(self.snapshot_path, None)
            if saved is not None:
                # Cached content is informative only; never a trusted startup state.
                evaluate(self.config, saved["events"])
                self.snapshot = saved
                self.calendars = saved["calendars"]
                self.last_success = saved["fetched_at"]
        except Exception:
            self.cache_error = "Stored calendar snapshot could not be loaded"

    def _note(self, message):
        self.history.insert(0, {"time": stamp(utcnow()), "message": message})
        del self.history[100:]

    def start(self):
        if self.threads:
            return
        self.threads = [
            threading.Thread(target=self._poll_loop, name="GoogleCalendarPoll", daemon=True),
            threading.Thread(target=self._tick_loop, name="CalendarRuleClock", daemon=True),
        ]
        for thread in self.threads:
            thread.start()

    def stop(self):
        self.stopping.set()
        self.refresh_request.set()
        with self.lock:
            self.fresh_at = None
            self.valid = False
            self._evaluate_locked()
        for thread in self.threads:
            if thread != threading.current_thread():
                thread.join(timeout=2)

    def request_refresh(self):
        if not self.stopping.is_set():
            self.refresh_request.set()

    def save(self, raw):
        with self.lock:
            if not isinstance(raw, dict) or raw.get("revision") != self.config["revision"]:
                raise ValueError("Configuration changed in another browser. Reload before saving.")
            config = normalize_config(raw, self.config)
            if not config["calendar_ids"] and any(r["enabled"] for r in config["rules"]):
                raise ValueError("Select at least one calendar before enabling rules")
            config["revision"] += 1
            atomic_json(self.config_path, config)
            self.config = config
            self.fresh_at = None
            self.valid = False
            self._note("Configuration saved; awaiting a fresh Google snapshot")
            self._evaluate_locked()
            self.request_refresh()
            return copy.deepcopy(config)

    def _poll_loop(self):
        while not self.stopping.is_set():
            self.refresh_request.clear()
            self.refresh()
            with self.lock:
                interval = self.config["poll_seconds"]
            self.refresh_request.wait(interval)

    def refresh(self):
        with self.lock:
            config = copy.deepcopy(self.config)
            self.last_attempt = stamp(utcnow())
            started = time.monotonic()
            self.refreshing = True
        def discovery(calendars):
            with self.lock:
                if self.config["revision"] == config["revision"] and not self.stopping.is_set():
                    self.calendars = calendars
                    self.authorization_required = False
        try:
            snapshot = self.google.fetch(config, on_discovery=discovery)
        except Exception as exc:
            error = str(exc) if isinstance(exc, CalendarError) else f"Refresh failed ({type(exc).__name__})"
            with self.lock:
                self.refreshing = False
                if self.config["revision"] != config["revision"] or self.stopping.is_set():
                    return
                if error != self.last_error:
                    self.logger.warning("Calendar refresh failed: %s", error)
                    self._note(error)
                self.last_error = error
                if isinstance(exc, CalendarAuthorizationError):
                    self.authorization_required = True
                self.google_connected = False
                self.fresh_at = None
                self._evaluate_locked()
            return
        with self.lock:
            self.refreshing = False
            if self.config["revision"] != config["revision"] or self.stopping.is_set():
                return
            recovered = bool(self.last_error) or self.fresh_at is None
            self.snapshot = snapshot
            self.calendars = snapshot["calendars"]
            self.last_success = snapshot["fetched_at"]
            self.last_error = None
            self.google_connected = True
            self.authorization_required = False
            self.fresh_at = started
            self.cache_error = None
            try:
                atomic_json(self.snapshot_path, snapshot, mode=0o660)
            except OSError:
                self.cache_error = "Calendar cache could not be saved; live data remains available"
            if recovered:
                self._note(f"Google refreshed: {len(snapshot['events'])} events across {len(snapshot['counts'])} selected calendars")
                self.logger.info("Calendar refresh successful: %d selected calendars, %d events",
                                 len(snapshot["counts"]), len(snapshot["events"]))
            self._evaluate_locked()

    def _tick_loop(self):
        while not self.stopping.is_set():
            with self.lock:
                self._evaluate_locked()
            self.stopping.wait(2)

    def _evaluate_locked(self):
        now = utcnow()
        snapshot = self.snapshot
        self.valid = bool(
            snapshot and self.fresh_at is not None and not self.stopping.is_set()
            and snapshot["revision"] == self.config["revision"]
            and self.config["calendar_ids"]
            and time.monotonic() - self.fresh_at <= max(120, self.config["poll_seconds"] * 2 + 30)
            and parse_stamp(snapshot["window_start"]) <= now < parse_stamp(snapshot["window_end"])
        )
        try:
            self.results, self.matched_count = evaluate(self.config, snapshot["events"] if snapshot else [], now)
        except Exception:
            self.results, self.matched_count = evaluate(self.config, [], now)
            self.valid = False
            self.last_error = "Calendar snapshot evaluation failed"
        if self.publisher:
            try:
                self.node_status = self.publisher.publish(
                    self.config, self.results, valid=self.valid,
                    google_connected=self.google_connected and self.last_error is None,
                    event_count=len(snapshot["events"]) if snapshot else 0,
                    matched_count=self.matched_count,
                    calendar_count=len(self.calendars),
                )
                self.node_error = None
            except Exception as exc:
                error = f"Node publication failed ({type(exc).__name__})"
                if error != self.node_error:
                    self.logger.warning(error)
                    self._note(error)
                self.node_error = error

    def status(self):
        with self.lock:
            return copy.deepcopy({
                "version": "0.1.11", "server_time": stamp(utcnow()), "config": self.config,
                "calendars": self.calendars, "snapshot": self.snapshot, "rules": self.results,
                "matched_count": self.matched_count, "valid": self.valid, "refreshing": self.refreshing,
                "google_connected": self.google_connected, "last_success": self.last_success,
                "last_attempt": self.last_attempt, "error": self.last_error, "cache_error": self.cache_error,
                "node_error": self.node_error, "node_status": self.node_status, "history": self.history,
            })
