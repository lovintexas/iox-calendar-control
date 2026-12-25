"""Local web credentials, session and TLS management."""
import getpass
import hashlib
import hmac
import ipaddress
import os
from pathlib import Path
import secrets
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from calendar_core import atomic_json, read_json

ITERATIONS = 600_000
SESSION_SECONDS = 8 * 3600
IDLE_SECONDS = 3600
SETUP_SECONDS = 900

class WebAuth:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.directory / "web_credentials.json"
        self.lock = threading.RLock()
        self.sessions = {}
        self.failures = {}
        self.setup_failures = {}
        self.setup_code = None
        self.setup_expires = 0

    def credentials(self):
        return read_json(self.path, None)

    def set_password(self, password):
        if not isinstance(password, str) or not 12 <= len(password) <= 256:
            raise ValueError("Password must contain 12–256 characters.")
        salt = secrets.token_bytes(32)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
        with self.lock:
            atomic_json(self.path, {"salt": salt.hex(), "hash": digest.hex(),
                                    "iterations": ITERATIONS, "generation": secrets.token_hex(16)})
            self.sessions.clear()
            self.setup_code = None
            self.setup_expires = 0

    def issue_setup_code(self):
        """Only authenticated plugin manager setup views receive this code."""
        with self.lock:
            if self.credentials():
                return None
            now = time.monotonic()
            if self.setup_code is None or now >= self.setup_expires:
                self.setup_code = "ioxsetup-" + secrets.token_urlsafe(18)
                self.setup_expires = now + SETUP_SECONDS
                self.setup_failures.clear()
            return self.setup_code

    def setup_status(self):
        """Return state and only a currently valid one-time code."""
        with self.lock:
            if self.credentials():
                return "configured", None
            if self.setup_code and time.monotonic() < self.setup_expires:
                return "active", self.setup_code
            self.setup_code = None
            self.setup_expires = 0
            return "expired", None

    def invalidate_setup_code(self):
        with self.lock:
            self.setup_code = None
            self.setup_expires = 0

    def complete_setup(self, ip, code, password, confirm):
        with self.lock:
            if self.credentials():
                raise ValueError("A web password already exists. Sign in instead.")
            now = time.monotonic()
            self.setup_failures = {k: v for k, v in self.setup_failures.items() if now-v[0] < 300}
            if self.setup_failures.get(ip, (now, 0))[1] >= 5 or sum(v[1] for v in self.setup_failures.values()) >= 40:
                raise ValueError("Too many attempts; try again in five minutes.")
            if not self.setup_code or now >= self.setup_expires:
                raise ValueError("Setup code expired. Restart the plugin to obtain a new code.")
            if not isinstance(code, str) or len(code) > 128 or not hmac.compare_digest(code.encode(), self.setup_code.encode()):
                at, count = self.setup_failures.get(ip, (now, 0))
                self.setup_failures[ip] = (at, count+1)
                raise ValueError("Incorrect setup code.")
            if password != confirm:
                raise ValueError("Passwords do not match.")
            self.set_password(password)
            self.setup_failures.clear()

    def check_password(self, password, creds):
        if not creds or not isinstance(password, str) or len(password) > 256:
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(),
                                     bytes.fromhex(creds["salt"]), creds["iterations"])
        return hmac.compare_digest(digest.hex(), creds["hash"])

    def login(self, ip, username, password):
        with self.lock:
            now = time.monotonic()
            self.failures = {k: v for k, v in self.failures.items() if now - v[0] < 300}
            if self.failures.get(ip, (now, 0))[1] >= 5 or sum(v[1] for v in self.failures.values()) >= 40:
                return None, "Too many attempts; try again in five minutes."
            creds = self.credentials()
            if not creds:
                return None, "Create your web password on the setup page first."
            if username != "admin" or not self.check_password(password, creds):
                at, count = self.failures.get(ip, (now, 0))
                self.failures[ip] = (at, count + 1)
                return None, "Incorrect username or password."
            self.failures.pop(ip, None)
            self._prune(now, creds["generation"])
            if len(self.sessions) >= 64:
                self.sessions.pop(min(self.sessions, key=lambda k: self.sessions[k]["last"]))
            session = secrets.token_urlsafe(32)
            self.sessions[session] = {"created": now, "last": now,
                                      "generation": creds["generation"],
                                      "csrf": secrets.token_urlsafe(32)}
            return session, None

    def _prune(self, now, generation):
        self.sessions = {k: v for k, v in self.sessions.items()
                         if v["generation"] == generation
                         and now - v["created"] < SESSION_SECONDS
                         and now - v["last"] < IDLE_SECONDS}

    def validate(self, token):
        with self.lock:
            creds = self.credentials()
            if not creds:
                self.sessions.clear()
                return None
            now = time.monotonic()
            self._prune(now, creds["generation"])
            item = self.sessions.get(token)
            if item is not None:
                item["last"] = now
                return item["csrf"]
            return None

    def logout(self, token):
        with self.lock:
            self.sessions.pop(token, None)

def init_password(directory):
    auth = WebAuth(directory)
    p1 = getpass.getpass("New Calendar Control web password: ")
    p2 = getpass.getpass("Confirm password: ")
    if p1 != p2:
        raise SystemExit("Passwords do not match.")
    auth.set_password(p1)
    print("Web password saved. Log in as admin. Existing sessions are invalidated.")

def tls_context(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    cert, key = directory / "web.crt", directory / "web.key"
    if cert.exists() != key.exists():
        raise RuntimeError("TLS certificate and key must both exist")
    if not cert.exists():
        names = {"localhost"}
        for candidate in (socket.gethostname(), socket.getfqdn()):
            if all(c.isalnum() or c in ".-" for c in candidate) and candidate:
                names.add(candidate)
                if "." not in candidate:
                    names.add(candidate + ".local")
        ips = {"127.0.0.1"}
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("192.0.2.1", 9))
                ips.add(str(ipaddress.ip_address(s.getsockname()[0])))
        except OSError:
            pass
        san = ",".join(["DNS:" + n for n in sorted(names)] + ["IP:" + i for i in sorted(ips)])
        with tempfile.TemporaryDirectory(dir=directory) as work:
            work = Path(work)
            cfg = work / "openssl.cnf"
            cfg.write_text("[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=ext\n"
                           "[dn]\nCN=IoX Calendar Control\n[ext]\n"
                           "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
                           "extendedKeyUsage=serverAuth\nsubjectAltName=" + san + "\n")
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-sha256",
                            "-nodes", "-days", "825", "-config", str(cfg),
                            "-keyout", str(work / "key"), "-out", str(work / "cert")],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45)
            (work / "key").chmod(0o600)
            (work / "cert").chmod(0o600)
            os.replace(work / "key", key)
            os.replace(work / "cert", cert)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(str(cert), str(key))
    return context
