"""First-run setup guidance in the authenticated plugin manager.

Only the short-lived, single-use setup code is published. Permanent web
passwords and Google OAuth credentials never belong in platform notices.
"""
import html
import ipaddress
import logging
import re
import socket

DASHBOARD_NOTICE = "ioxcalendar_dashboard"
WEB_NOTICE = "ioxcalendar_web_setup"
AUTH_NOTICE = "ioxcalendar_google_auth"
_UNSET = object()
_LAN_NETWORKS = tuple(ipaddress.ip_network(n) for n in
                      ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def local_dashboard_url(port):
    """Choose the local route's private IPv4 address, then a safe hostname.

    UDP connect selects a local route without sending a packet. Never
    advertise a detected public WAN address or localhost to a remote browser.
    """
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Invalid dashboard port")
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 9))
            address = ipaddress.ip_address(sock.getsockname()[0])
        if any(address in network for network in _LAN_NETWORKS):
            return f"https://{address}:{port}/"
    except (OSError, ValueError):
        pass
    try:
        hostname = socket.gethostname().rstrip(".")
    except OSError:
        return None
    if (hostname and hostname.casefold() != "localhost" and
            not hostname.casefold().endswith(".localhost") and len(hostname) <= 253 and
            all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                for label in hostname.split("."))):
        # Reject numeric IP-like hostnames that aren't known private addresses.
        if re.fullmatch(r"[0-9.]+", hostname):
            return None
        return f"https://{hostname}:{port}/"
    return None


class SetupNotices:
    """Synchronize dashboard access, our setup notices and Configuration Help."""

    def __init__(self, poly, auth, logger=None, *, dashboard_url=None, port=8780):
        self.poly = poly
        self.auth = auth
        self.logger = logger or logging.getLogger(__name__)
        self.dashboard_url = dashboard_url
        self.port = port
        self._notices = {DASHBOARD_NOTICE: _UNSET, WEB_NOTICE: _UNSET, AUTH_NOTICE: _UNSET}
        self._document = _UNSET
        self._started = False

    def _notice(self, key, message):
        # Do not repost a dismissed notice on every refresh. A changed setup
        # state or a new plugin process publishes the appropriate next state.
        if self._notices[key] == message:
            return
        try:
            notices = self.poly.Notices
            if message is not None:
                notices[key] = message
            elif key in notices.keys():
                notices.delete(key)
        except Exception as exc:
            self.logger.warning("Setup notice update failed (%s)", type(exc).__name__)
            return
        self._notices[key] = message

    def _dashboard_link(self):
        if not self.dashboard_url:
            return f"the device's HTTPS port {self.port}"
        # The URL originates from local_dashboard_url, not from a user-supplied
        # HTML field. Escape both href and text for the platform's HTML notices.
        url = html.escape(self.dashboard_url, quote=True)
        return '<a href="' + url + '" target="_blank" rel="noopener noreferrer">' + url + '</a>'

    def _help(self, state, code, dashboard_running=True):
        if state == "configured":
            setup = "<p>Web password is configured. Sign in as admin on the dashboard.</p>"
        elif state == "active":
            setup = (
                "<p>First-time web setup: open the dashboard and enter the one-time code "
                "(also shown on the plugin Overview). This code expires after 15 minutes.</p>"
                "<p><strong><code>" + code + "</code></strong></p>"
            )
        else:
            setup = "<p>Web setup code unavailable or expired. Restart the plugin for a fresh code.</p>"
        if not dashboard_running:
            access = "<p>Web dashboard is not running. Start the plugin and check its logs if necessary.</p>"
        elif self.dashboard_url:
            access = "<p>Open IoX Calendar Control dashboard: " + self._dashboard_link() + "</p>"
        else:
            access = f"<p>Open HTTPS port {self.port} on the same device address you use for the plugin manager.</p>"
        document = (
            "<h2>IoX Calendar Control</h2>"
            "<p>Authorize Google Calendar using Authenticate on the plugin Overview page.</p>"
            + access +
            "<p>If the detected address is unreachable, use the same device address as the plugin manager "
            f"with HTTPS port {self.port}.</p>"
            + setup +
            "<p>No unrestricted IoX access is required. Use a trusted local network. "
            "For password recovery, run <code>python3.12 calendar_web.py set-password</code> as the plugin owner.</p>"
        )
        if document == self._document:
            return
        try:
            self.poly.setCustomParamsDoc(document)
        except Exception as exc:
            self.logger.warning("Configuration help publication failed (%s)", type(exc).__name__)
            return
        self._document = document

    def sync(self, authorization_required, dashboard_running=True):
        if not self._started:
            # Issue once per plugin start, not on subsequent config callbacks
            # or background polls. Expiry requires an explicit restart.
            if dashboard_running:
                self.auth.issue_setup_code()
            self._started = True
        # Remove the separate dashboard notice used by v0.1.6. The setup
        # link and short-lived code now appear in one notice until completion.
        self._notice(DASHBOARD_NOTICE, None)
        if not dashboard_running:
            self.auth.invalidate_setup_code()
        state, code = self.auth.setup_status()
        if not dashboard_running:
            message = "Web dashboard failed to start. Check the plugin log and HTTPS port configuration."
        elif state == "active":
            message = (
                "Create your web password at " + self._dashboard_link() +
                ". One-time setup code: " + html.escape(code) +
                ". Expires 15 minutes after generation. Use a trusted local network."
            )
        elif state == "expired":
            message = (
                "Web setup code expired. Restart this plugin to obtain a fresh one-time code, "
                "then create your web password at " + self._dashboard_link() + "."
            )
        else:
            message = None
        self._notice(WEB_NOTICE, message)
        if authorization_required is not None:
            self._notice(AUTH_NOTICE, (
                "Google Calendar authorization required. Click Authenticate on this plugin's "
                "Overview page and sign in to the Google account containing your calendars."
                if authorization_required else None
            ))
        self._help(state, code, dashboard_running)

    def close(self):
        if not self._started:
            return
        # Remove active setup secrets from both authenticated views on stop.
        self.auth.invalidate_setup_code()
        self._notice(DASHBOARD_NOTICE, None)
        self._notice(WEB_NOTICE, None)
        self._notice(AUTH_NOTICE, None)
        state, code = self.auth.setup_status()
        self._help(state, code, False)
