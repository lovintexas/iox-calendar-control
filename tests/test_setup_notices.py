import logging
import tempfile
import unittest
from unittest.mock import patch

from setup_notices import SetupNotices, WEB_NOTICE, AUTH_NOTICE, DASHBOARD_NOTICE, local_dashboard_url
from web_security import WebAuth


class Notices(dict):
    """Emulate the documented udi_interface.Custom notice methods."""
    def __init__(self):
        super().__init__(unrelated="Keep me")
        self.writes = []

    def __setitem__(self, key, value):
        self.writes.append(("set", key, value))
        super().__setitem__(key, value)

    def delete(self, key):
        self.writes.append(("delete", key))
        del self[key]


class Platform:
    def __init__(self):
        self.Notices = Notices()
        self.doc = ""
        self.doc_calls = 0

    def setCustomParamsDoc(self, document):
        self.doc = document
        self.doc_calls += 1


class SetupNoticeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.auth = WebAuth(self.temp.name)
        self.poly = Platform()
        self.url = "https://192.168.1.50:8780/"
        self.notices = SetupNotices(self.poly, self.auth, logging.getLogger("test"), dashboard_url=self.url)

    def test_initial_notices_and_completion(self):
        self.notices.sync(True)
        code = self.auth.setup_code
        self.assertIsNotNone(code)
        self.assertIn(code, self.poly.Notices[WEB_NOTICE])
        self.assertIn(code, self.poly.doc)
        self.assertIn("Authenticate", self.poly.Notices[AUTH_NOTICE])
        self.assertNotIn(DASHBOARD_NOTICE, self.poly.Notices)
        self.assertIn('href="' + self.url + '"', self.poly.Notices[WEB_NOTICE])
        self.assertIn('href="' + self.url + '"', self.poly.doc)
        writes = len(self.poly.Notices.writes)
        self.notices.sync(True)
        self.assertEqual(len(self.poly.Notices.writes), writes)
        self.assertEqual(self.poly.doc_calls, 1)
        self.auth.complete_setup("127.0.0.1", code, "test secure password", "test secure password")
        self.notices.sync(True)
        self.assertNotIn(WEB_NOTICE, self.poly.Notices)
        self.assertNotIn(code, self.poly.doc)
        self.assertIn(AUTH_NOTICE, self.poly.Notices)
        self.notices.sync(False)
        self.assertNotIn(AUTH_NOTICE, self.poly.Notices)
        self.assertNotIn(DASHBOARD_NOTICE, self.poly.Notices)
        self.assertIn('href="' + self.url + '"', self.poly.doc)
        self.assertEqual(self.poly.Notices["unrelated"], "Keep me")

    def test_expiry_scrubs_code_and_requires_restart(self):
        with patch("web_security.time.monotonic", return_value=100):
            self.notices.sync(None)
        code = self.auth.setup_code
        self.assertIn(code, self.poly.Notices[WEB_NOTICE])
        with patch("web_security.time.monotonic", return_value=1000):
            self.notices.sync(None)
            self.notices.sync(None)
            self.assertIsNone(self.auth.setup_code)
            self.assertNotIn(code, self.poly.Notices[WEB_NOTICE])
            self.assertIn("expired", self.poly.Notices[WEB_NOTICE])
            self.assertNotIn(code, self.poly.doc)
            with self.assertRaisesRegex(ValueError, "expired"):
                self.auth.complete_setup("127.0.0.1", code, "test secure password", "test secure password")
            restarted = SetupNotices(self.poly, self.auth)
            restarted.sync(None)
            self.assertNotEqual(self.auth.setup_code, code)
            self.assertIn(self.auth.setup_code, self.poly.Notices[WEB_NOTICE])

    def test_existing_credentials_and_authorization_do_not_post_setup(self):
        self.auth.set_password("existing secure password")
        self.poly.Notices[DASHBOARD_NOTICE] = "stale dashboard link"
        self.poly.Notices[WEB_NOTICE] = "stale setup"
        self.poly.Notices[AUTH_NOTICE] = "stale auth"
        self.notices.sync(False)
        self.assertIsNone(self.auth.setup_code)
        self.assertNotIn(WEB_NOTICE, self.poly.Notices)
        self.assertNotIn(AUTH_NOTICE, self.poly.Notices)
        self.assertIn("Web password is configured", self.poly.doc)
        self.assertNotIn(DASHBOARD_NOTICE, self.poly.Notices)
        self.assertIn('href="' + self.url + '"', self.poly.doc)

    def test_stop_revokes_code_and_cleans_only_own_notices(self):
        self.notices.sync(True)
        code = self.auth.setup_code
        self.notices.close()
        self.assertIsNone(self.auth.setup_code)
        self.assertNotIn(WEB_NOTICE, self.poly.Notices)
        self.assertNotIn(AUTH_NOTICE, self.poly.Notices)
        self.assertNotIn(code, self.poly.doc)
        self.assertNotIn(DASHBOARD_NOTICE, self.poly.Notices)
        self.assertNotIn('href="' + self.url + '"', self.poly.doc)
        self.assertEqual(self.poly.Notices["unrelated"], "Keep me")

    def test_dashboard_start_failure_does_not_issue_setup_code(self):
        self.notices.sync(True, dashboard_running=False)
        self.assertNotIn(DASHBOARD_NOTICE, self.poly.Notices)
        self.assertIsNone(self.auth.setup_code)
        self.assertIn("failed to start", self.poly.Notices[WEB_NOTICE])
        self.assertNotIn("ioxsetup-", self.poly.Notices[WEB_NOTICE])
        self.assertNotIn(self.url, self.poly.doc)
        self.assertIn(AUTH_NOTICE, self.poly.Notices)

    def test_one_combined_setup_notice_when_google_already_authorized(self):
        self.notices.sync(False)
        self.assertEqual(set(self.poly.Notices), {"unrelated", WEB_NOTICE})
        self.assertIn(self.auth.setup_code, self.poly.Notices[WEB_NOTICE])
        self.assertIn('href="' + self.url + '"', self.poly.Notices[WEB_NOTICE])
        self.auth.set_password("existing secure password")
        self.notices.sync(False)
        self.assertEqual(set(self.poly.Notices), {"unrelated"})
        self.assertIn('href="' + self.url + '"', self.poly.doc)

    def test_dashboard_url_uses_private_ip_and_configured_port(self):
        with patch("setup_notices.socket.socket") as sock:
            sock.return_value.__enter__.return_value.getsockname.return_value = ("192.168.99.5", 1234)
            self.assertEqual(local_dashboard_url(8780), "https://192.168.99.5:8780/")
            self.assertEqual(local_dashboard_url(8766), "https://192.168.99.5:8766/")

    def test_dashboard_url_falls_back_to_safe_hostname(self):
        with patch("setup_notices.socket.socket") as sock:
            sock.return_value.__enter__.return_value.getsockname.return_value = ("8.8.8.8", 1234)
            with patch("setup_notices.socket.gethostname", return_value="polisy"):
                self.assertEqual(local_dashboard_url(8780), "https://polisy:8780/")
            with patch("setup_notices.socket.gethostname", return_value="localhost"):
                self.assertIsNone(local_dashboard_url(8780))
            with patch("setup_notices.socket.gethostname", return_value='bad"name'):
                self.assertIsNone(local_dashboard_url(8780))

    def test_dismissed_notice_is_not_reposted_each_poll(self):
        self.notices.sync(True)
        self.poly.Notices.delete(AUTH_NOTICE)
        self.notices.sync(True)
        self.assertNotIn(AUTH_NOTICE, self.poly.Notices)
        self.notices.sync(False)
        self.notices.sync(True)
        self.assertIn(AUTH_NOTICE, self.poly.Notices)


if __name__ == "__main__":
    unittest.main()
