#!/usr/bin/env python3
"""IoX Calendar Control plugin entry point."""
import os
import signal
import threading
from pathlib import Path
import udi_interface
from calendar_core import GoogleCalendar
from calendar_runtime import Runtime
from calendar_nodes import NodePublisher
from calendar_web import start_web, PORT
from google_oauth import CalendarOAuth, install_oauth_log_filter
from web_security import WebAuth
from setup_notices import SetupNotices, local_dashboard_url

VERSION = "0.1.10"
BASE = Path(__file__).resolve().parent
LOGGER = udi_interface.LOGGER

def main():
    poly = udi_interface.Interface([])
    install_oauth_log_filter()
    poly.start(VERSION)
    oauth = CalendarOAuth(poly)
    runtime = Runtime(BASE / "persist", GoogleCalendar(oauth.getAccessToken), logger=LOGGER)
    auth = WebAuth(BASE / "persist")
    lifecycle_lock = threading.RLock()
    notices = SetupNotices(poly, auth, LOGGER, dashboard_url=local_dashboard_url(PORT), port=PORT)
    notice_stop = threading.Event()
    notice_thread = None
    web_server = None
    stopped = False
    exiting = threading.Event()

    def custom_namespace(*args):
        oauth.customNsHandler(*args)
        runtime.request_refresh()

    def authorization(*args):
        oauth.oauthHandler(*args)
        runtime.request_refresh()

    def publish_setup_notices():
        with lifecycle_lock:
            if stopped or notice_thread is None:
                return
            with runtime.lock:
                authorization_required = runtime.authorization_required
            install_oauth_log_filter()
            notices.sync(authorization_required, dashboard_running=web_server is not None)

    def notice_loop():
        while not notice_stop.wait(3):
            try:
                publish_setup_notices()
            except Exception as exc:
                LOGGER.warning("Setup status check failed (%s)", type(exc).__name__)

    def config_done(*args):
        nonlocal notice_thread
        with lifecycle_lock:
            if stopped:
                return
            install_oauth_log_filter()
            if runtime.publisher is None:
                try:
                    poly.updateProfile()
                    with runtime.lock:
                        runtime.publisher = NodePublisher(poly, runtime)
                    LOGGER.info("Calendar Control controller initialized")
                except Exception as exc:
                    LOGGER.warning("Controller initialization failed (%s)", type(exc).__name__)
            if notice_thread is None:
                notice_thread = threading.Thread(target=notice_loop, name="CalendarSetupNotices", daemon=True)
                notice_thread.start()
            try:
                publish_setup_notices()
            except Exception as exc:
                LOGGER.warning("Setup notices publication failed (%s)", type(exc).__name__)
            runtime.request_refresh()

    def shutdown(*args):
        nonlocal stopped
        with lifecycle_lock:
            if stopped:
                return
            stopped = True
            notice_stop.set()
            try:
                notices.close()
            except Exception as exc:
                LOGGER.warning("Setup notice cleanup failed (%s)", type(exc).__name__)
        runtime.stop()
        oauth.shutdown()
        if web_server:
            web_server.shutdown()
            web_server.server_close()
        # The SDK's stop/disconnect path can reconnect MQTT and leave orphan
        # processes on current eisy UI. The process exits after local cleanup.

    def exit_requested(*args):
        if exiting.is_set():
            return
        exiting.set()
        watchdog = threading.Timer(8, os._exit, args=(0,))
        watchdog.daemon = True
        watchdog.start()
        try:
            shutdown()
        finally:
            os._exit(0)

    poly.subscribe(poly.CUSTOMNS, custom_namespace)
    poly.subscribe(poly.OAUTH, authorization)
    poly.subscribe(poly.CONFIGDONE, config_done)
    manager_stop_pending = threading.Event()

    def manager_stop(*args):
        if manager_stop_pending.is_set():
            return
        manager_stop_pending.set()
        notice_stop.set()
        runtime.stopping.set()
        runtime.refresh_request.set()

        # Allow the service manager to terminate the process.
        # Fall back to local shutdown if no signal arrives.
        fallback = threading.Timer(12, exit_requested)
        fallback.daemon = True
        fallback.start()

    poly.subscribe(poly.STOP, manager_stop)
    signal.signal(signal.SIGTERM, exit_requested)
    signal.signal(signal.SIGINT, exit_requested)
    try:
        web_server, _ = start_web(runtime, logger=LOGGER, auth=auth, on_setup_complete=publish_setup_notices)
        LOGGER.info("Calendar Control HTTPS listening on port %d", PORT)
    except Exception as exc:
        LOGGER.error("Unable to start HTTPS dashboard (%s); verify port and TLS files", type(exc).__name__)
    runtime.start()
    poly.ready()
    try:
        poly.runForever()
    finally:
        shutdown()

if __name__ == "__main__":
    main()
