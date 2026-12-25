"""First-run setup guidance in the authenticated plugin manager.

Only the short-lived, single-use setup code is published. Permanent web
passwords and Google OAuth credentials never belong in platform notices.
"""
import logging

WEB_NOTICE = "ioxcalendar_web_setup"
AUTH_NOTICE = "ioxcalendar_google_auth"
_UNSET = object()


class SetupNotices:
    """Synchronize just our two notices and the existing Configuration Help."""

    def __init__(self, poly, auth, logger=None):
        self.poly = poly
        self.auth = auth
        self.logger = logger or logging.getLogger(__name__)
        self._notices = {WEB_NOTICE: _UNSET, AUTH_NOTICE: _UNSET}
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

    def _help(self, state, code):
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
        document = (
            "<h2>IoX Calendar Control</h2>"
            "<p>Authorize Google Calendar using Authenticate on the plugin Overview page.</p>"
            "<p>Open <strong>https://YOUR-DEVICE-IP:8780/</strong> to select calendars and create rules.</p>"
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

    def sync(self, authorization_required):
        if not self._started:
            # Issue once per plugin start, not on subsequent config callbacks
            # or background polls. Expiry requires an explicit restart.
            self.auth.issue_setup_code()
            self._started = True
        state, code = self.auth.setup_status()
        if state == "active":
            message = (
                "Create your web password: open the dashboard on HTTPS port 8780 and enter "
                "this one-time setup code: " + code + ". Expires 15 minutes after generation. "
                "Use a trusted local network."
            )
        elif state == "expired":
            message = "Web setup code expired. Restart this plugin to obtain a fresh one-time code."
        else:
            message = None
        self._notice(WEB_NOTICE, message)
        if authorization_required is not None:
            self._notice(AUTH_NOTICE, (
                "Google Calendar authorization required. Click Authenticate on this plugin's "
                "Overview page and sign in to the Google account containing your calendars."
                if authorization_required else None
            ))
        self._help(state, code)

    def close(self):
        if not self._started:
            return
        # Remove active setup secrets from both authenticated views on stop.
        self.auth.invalidate_setup_code()
        self._notice(WEB_NOTICE, None)
        self._notice(AUTH_NOTICE, None)
        state, code = self.auth.setup_status()
        self._help(state, code)
