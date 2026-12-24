#!/usr/bin/env python3
"""Google Calendar Control plugin entry point."""
import atexit
import signal
import threading
from pathlib import Path
import udi_interface
from calendar_core import GoogleCalendar
from calendar_runtime import Runtime
from calendar_nodes import NodePublisher
from calendar_web import start_web, PORT
from google_oauth import CalendarOAuth, install_oauth_log_filter

VERSION = "0.1.0"
BASE = Path(__file__).resolve().parent
LOGGER = udi_interface.LOGGER

def main():
    poly = udi_interface.Interface([])
    install_oauth_log_filter()
    poly.start(VERSION)
    oauth = CalendarOAuth(poly)
    runtime = Runtime(BASE / "persist", GoogleCalendar(oauth.getAccessToken), logger=LOGGER)
    lifecycle_lock = threading.RLock()
    web_server = None
    stopped = False

    def custom_namespace(*args):
        oauth.customNsHandler(*args)
        runtime.request_refresh()

    def authorization(*args):
        oauth.oauthHandler(*args)
        runtime.request_refresh()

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
                    poly.setCustomParamsDoc(
                        "<h2>Google Calendar Control</h2>"
                        "<p>Authorize Google Calendar using Authenticate on this Configuration page.</p>"
                        "<p>Open <strong>https://YOUR-EISY-IP:8780/</strong> to select calendars and create rules.</p>"
                        "<p>First-time setup: run <code>python3.12 calendar_web.py set-password</code> "
                        "as the plugin owner in the installed plugin directory. No unrestricted IoX access is required.</p>"
                    )
                    LOGGER.info("Calendar Control controller initialized")
                except Exception as exc:
                    LOGGER.warning("Controller initialization failed (%s)", type(exc).__name__)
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
        try:
            poly.stop()
        except Exception:
            pass

    poly.subscribe(poly.CUSTOMNS, custom_namespace)
    poly.subscribe(poly.OAUTH, authorization)
    poly.subscribe(poly.CONFIGDONE, config_done)
    poly.subscribe(poly.STOP, shutdown)
    atexit.register(shutdown)
    signal.signal(signal.SIGTERM, lambda *_: (shutdown(), exit(0)))
    signal.signal(signal.SIGINT, lambda *_: (shutdown(), exit(0)))
    try:
        web_server, _ = start_web(runtime, logger=LOGGER)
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
