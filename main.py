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

VERSION = "0.1.2"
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
    web_server = None
    stopped = False
    exiting = threading.Event()

    def custom_namespace(*args):
        oauth.customNsHandler(*args)
        runtime.request_refresh()

    def authorization(*args):
        oauth.oauthHandler(*args)
        runtime.request_refresh()

    def publish_config_doc():
        with lifecycle_lock:
            if stopped:
                return
            code = auth.issue_setup_code()
            setup = (
                "<p>First-time web setup: open the dashboard and enter this one-time code "
                "(expires after 15 minutes). Restart the plugin for a fresh code if needed.</p>"
                "<p><strong><code>" + code + "</code></strong></p>"
                if code else "<p>Web password is configured. Sign in as admin on the dashboard.</p>"
            )
            poly.setCustomParamsDoc(
                "<h2>IoX Calendar Control</h2>"
                "<p>Authorize Google Calendar using Authenticate on this Configuration page.</p>"
                "<p>Open <strong>https://YOUR-EISY-IP:8780/</strong> to select calendars and create rules.</p>"
                + setup +
                "<p>No unrestricted IoX access is required. Use a trusted local network. "
                "For password recovery, run <code>python3.12 calendar_web.py set-password</code> as the plugin owner.</p>"
            )

    def config_done(*args):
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
            try:
                publish_config_doc()
            except Exception as exc:
                LOGGER.warning("Configuration help publication failed (%s)", type(exc).__name__)
            runtime.request_refresh()

    def shutdown(*args):
        nonlocal stopped
        with lifecycle_lock:
            if stopped:
                return
            stopped = True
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
    poly.subscribe(poly.STOP, exit_requested)
    signal.signal(signal.SIGTERM, exit_requested)
    signal.signal(signal.SIGINT, exit_requested)
    try:
        web_server, _ = start_web(runtime, logger=LOGGER, auth=auth, on_setup_complete=publish_config_doc)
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
