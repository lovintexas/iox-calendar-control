"""Use the platform's per-plugin OAuth credentials, never export them."""
import logging
from udi_interface import OAuth, LOGGER

class OAuthSecretFilter(logging.Filter):
    def filter(self, record):
        if "ioxsetup-" in record.getMessage().casefold():
            return False
        # SDK OAuth logs can contain credentials; do not persist SDK OAuth messages.
        if record.module == "oauth" or record.name.endswith(".oauth"):
            return False
        if record.module in ("interface", "custom") and record.name.startswith("udi_interface"):
            if record.levelno < logging.INFO:
                return False
            message = record.getMessage().casefold()
            if any(word in message for word in ("access_token", "refresh_token", "accesstoken",
                                                "refreshtoken", "authorization", "oauth", "customns")):
                return False
        return True

def install_oauth_log_filter():
    for handler in LOGGER.handlers:
        if not any(isinstance(f, OAuthSecretFilter) for f in handler.filters):
            handler.addFilter(OAuthSecretFilter())
    LOGGER.addFilter(OAuthSecretFilter())

class CalendarOAuth(OAuth):
    def shutdown(self):
        timer = getattr(self, "_refreshTimer", None)
        if timer is not None:
            timer.cancel()
            self._refreshTimer = None
