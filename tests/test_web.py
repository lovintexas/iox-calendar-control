import tempfile
import unittest
import requests
import urllib3
from web_security import WebAuth
from calendar_web import start_web
from calendar_runtime import Runtime

class WebTests(unittest.TestCase):
    def test_first_time_setup_requires_private_code_and_cannot_reset_password(self):
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        with tempfile.TemporaryDirectory() as td:
            rt=Runtime(td,None)
            auth=WebAuth(td)
            code=auth.issue_setup_code()
            complete=[]
            srv, thread=start_web(rt,host="127.0.0.1",port=0,directory=td,auth=auth,
                                  on_setup_complete=lambda:complete.append(True))
            base="https://127.0.0.1:"+str(srv.server_port)
            sess=requests.Session();sess.verify=False;sess.trust_env=False
            def setup(c, p="long-test-password", confirm="long-test-password", headers=None):
                return sess.post(base+"/api/setup",json={"code":c,"password":p,"confirm":confirm},headers=headers,timeout=5)
            try:
                root=sess.get(base+"/",timeout=5).text
                self.assertIn("Create web password",root)
                self.assertNotIn(code,root)
                self.assertEqual(setup(code,headers={"Origin":"https://not-eisy.example"}).status_code,403)
                self.assertEqual(setup("incorrect").status_code,400)
                self.assertEqual(setup(code,confirm="mismatch").status_code,400)
                self.assertIsNone(auth.credentials())
                self.assertEqual(setup(code).status_code,200)
                self.assertEqual(complete,[True])
                self.assertIsNone(auth.issue_setup_code())
                self.assertEqual(setup(code,p="new-password-value",confirm="new-password-value").status_code,400)
                self.assertIn("Sign in",sess.get(base+"/",timeout=5).text)
                self.assertEqual(sess.post(base+"/api/login",json={"username":"admin","password":"long-test-password"},timeout=5).status_code,200)
            finally:
                sess.close();srv.shutdown();srv.server_close();thread.join(timeout=2)

    def test_setup_expiry_and_rate_limit(self):
        with tempfile.TemporaryDirectory() as td:
            auth=WebAuth(td)
            code=auth.issue_setup_code()
            auth.setup_expires=0
            with self.assertRaisesRegex(ValueError,"expired"):
                auth.complete_setup("127.0.0.1",code,"long-test-password","long-test-password")
            new=auth.issue_setup_code()
            self.assertNotEqual(code,new)
            for _ in range(5):
                with self.assertRaisesRegex(ValueError,"Incorrect"):
                    auth.complete_setup("127.0.0.1","bad","long-test-password","long-test-password")
            with self.assertRaisesRegex(ValueError,"Too many"):
                auth.complete_setup("127.0.0.1",new,"long-test-password","long-test-password")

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
