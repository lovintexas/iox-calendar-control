"""STOP must exit, even when an SDK thread remains alive."""
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path


class LifecycleTests(unittest.TestCase):
    def test_stop_callback_exits_process_without_sdk_reconnect(self):
        script = textwrap.dedent("""
            import logging, os, signal, sys, threading, types
            sdk = types.ModuleType("udi_interface")
            sdk.LOGGER = logging.getLogger("test")
            sdk.Node = object
            sdk.OAuth = object
            class Interface:
                CUSTOMNS, OAUTH, CONFIGDONE, STOP = range(4)
                def __init__(self, args): self.callbacks = {}
                def start(self, version): pass
                def subscribe(self, event, callback): self.callbacks[event] = callback
                def ready(self): pass
                def stop(self): raise AssertionError("SDK stop must not reconnect MQTT")
                def runForever(self):
                    worker = threading.Thread(target=self.callbacks[self.STOP])
                    worker.start()
                    worker.join(timeout=2)
                    assert not worker.is_alive()
                    print('STOP callback returned', flush=True)
                    if sys.argv[1] == 'signal':
                        threading.Event().wait(0.25)
                        print('Sending SIGTERM', flush=True)
                        os.kill(os.getpid(), signal.SIGTERM)
                    threading.Event().wait(60)
            sdk.Interface = Interface
            sys.modules["udi_interface"] = sdk
            import main
            class Runtime:
                def __init__(self,*a,**k):
                    self.stopping = threading.Event()
                    self.refresh_request = threading.Event()
                def start(self): pass
                def stop(self): print("runtime stopped",flush=True)
            class OAuth:
                def __init__(self,*a): pass
                def getAccessToken(self): return "fake"
                def shutdown(self): print("oauth stopped",flush=True)
            class Server:
                def shutdown(self): print("web stopped",flush=True)
                def server_close(self): pass
            main.Runtime=Runtime
            main.CalendarOAuth=OAuth
            main.WebAuth=lambda *a: object()
            main.start_web=lambda *a,**k:(Server(),None)
            main.main()
        """)
        for mode in ("signal", "fallback"):
            with self.subTest(mode=mode):
                result = subprocess.run(
                    [sys.executable, "-c", script, mode],
                    cwd=Path(__file__).resolve().parent.parent,
                    text=True, capture_output=True, timeout=24
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("STOP callback returned", result.stdout)
                if mode == "signal":
                    self.assertIn("Sending SIGTERM", result.stdout)
                self.assertIn("runtime stopped", result.stdout)
                self.assertIn("oauth stopped", result.stdout)
                self.assertIn("web stopped", result.stdout)
