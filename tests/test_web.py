import tempfile
import unittest
import requests
import urllib3
from web_security import WebAuth
from calendar_web import start_web
from calendar_runtime import Runtime

class WebTests(unittest.TestCase):
    def test_https_login_csrf_and_save(self):
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        with tempfile.TemporaryDirectory() as td:
            rt=Runtime(td,None)
            WebAuth(td).set_password("test-long-password")
            srv, thread=start_web(rt,host="127.0.0.1",port=0,directory=td)
            base="https://127.0.0.1:"+str(srv.server_port)
            sess=requests.Session();sess.verify=False;sess.trust_env=False
            try:
                self.assertIn("Sign in",sess.get(base+"/",timeout=5).text)
                self.assertEqual(sess.get(base+"/api/status",timeout=5).status_code,401)
                self.assertEqual(sess.post(base+"/api/login",json={"username":"admin","password":"wrong"},timeout=5).status_code,401)
                r=sess.post(base+"/api/login",json={"username":"admin","password":"test-long-password"},timeout=5)
                self.assertEqual(r.status_code,200)
                self.assertIn("Rules &amp; IoX nodes",sess.get(base+"/",timeout=5).text)
                state=sess.get(base+"/api/status",timeout=5).json()
                self.assertEqual(sess.post(base+"/api/config",json=state["config"],timeout=5).status_code,403)
                headers={"X-CSRF-Token":state["csrf"]}
                self.assertEqual(sess.post(base+"/api/config",json=state["config"],headers=headers,timeout=5).status_code,200)
                self.assertEqual(sess.post(base+"/api/logout",json={},headers=headers,timeout=5).status_code,200)
                self.assertEqual(sess.get(base+"/api/status",timeout=5).status_code,401)
            finally:
                sess.close();srv.shutdown();srv.server_close();thread.join(timeout=2)
