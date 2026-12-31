#!/usr/bin/env python3
"""Talk to a wallbox with Kinetos OpenEVSE V5 firmware (rev 26 or newer) with your SSH key.

The wallbox knows your public key, like a server knows it from authorized_keys. Add it once:
paste ~/.ssh/id_ed25519.pub in the browser (Settings > Web server > SSH keys), or use copy-id.
No key yet? ssh-keygen -t ed25519

  kinetos_box.py 192.168.1.50 copy-id               add your public key, asks for the web password
  kinetos_box.py 192.168.1.50 status                state of the wallbox
  kinetos_box.py 192.168.1.50 get /config           any URL of the API
  kinetos_box.py 192.168.1.50 post /config '{"max_current_soft":16}'
  kinetos_box.py 192.168.1.50 delete /override
  kinetos_box.py 192.168.1.50 update firmware.bin   install a firmware (refuses while charging)
  kinetos_box.py 192.168.1.50 restart evse|gateway  charge controller or network module
  kinetos_box.py 192.168.1.50 passwd                forgot the web password? set a new one

Needs Python 3.8+ and ssh-keygen of OpenSSH 8.1+ (part of macOS, Linux and Windows 10/11).
Keys: ssh-ed25519 or ecdsa-sha2-nistp256, also from ssh-agent. Other key file: -i, like ssh.
"""
import argparse, base64, getpass, hashlib, json, os, shutil, subprocess, sys, time
import urllib.error, urllib.request

HOME = os.path.expanduser("~")
DIR = os.path.join(HOME, ".config", "kinetos-box")
KNOWN = os.path.join(DIR, "known_boxes.json")
IDLE = (1, 2, 254, 255)  # ready, connected, sleeping, disabled


def die(text):
    sys.exit("kinetos_box: " + text)


def find_key(path):
    """Path without .pub, like ssh does it"""
    if path:
        path = os.path.expanduser(path)
        path = path[:-4] if path.endswith(".pub") else path
        if os.path.exists(path) or os.path.exists(path + ".pub"):
            return path
        die("no such key: " + path)
    for name in ("id_ed25519", "id_ecdsa"):
        path = os.path.join(HOME, ".ssh", name)
        if os.path.exists(path) or os.path.exists(path + ".pub"):
            return path
    die("no SSH key in ~/.ssh, create one: ssh-keygen -t ed25519")


class Box:
    def __init__(self, host, key):
        self.user, _, host = host.rpartition("@")
        self.url = (host if "://" in host else "http://" + host).rstrip("/")
        self.key = key
        self.exe = shutil.which("ssh-keygen") or die("ssh-keygen is missing, install OpenSSH")
        self.env = dict(os.environ)
        self.file = key
        if not os.path.exists(key):
            self.file = key + ".pub"  # the private key is in ssh-agent
        elif 0 == subprocess.run([self.exe, "-y", "-P", "", "-f", key], stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL).returncode:
            self.env.pop("SSH_AUTH_SOCK", None)  # no passphrase: no need to ask an agent

    def _open(self, request, timeout):
        # The wallbox is in the local network: no proxy
        return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout)

    def _sign(self, message):
        run = subprocess.run([self.exe, "-Y", "sign", "-q", "-n", "kinetos", "-f", self.file], env=self.env,
                             input=message.encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        lines = run.stdout.decode(errors="replace").split()
        if run.returncode or "SIGNATURE-----" not in lines:
            die("ssh-keygen could not sign: " + run.stderr.decode(errors="replace").strip())
        return "".join(x for x in lines if x not in ("-----BEGIN", "SSH", "SIGNATURE-----", "-----END"))

    def _challenge(self):
        try:
            with self._open(self.url + "/kinetos/challenge", 10) as r:
                c = json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (401, 404):
                die("the wallbox knows no SSH key yet (use copy-id), or its firmware is older than kinetos.26")
            raise
        # Remember the device, like known_hosts
        known = {}
        if os.path.exists(KNOWN):
            with open(KNOWN) as f:
                known = json.load(f)
        if self.url not in known:
            known[self.url] = c["id"]
            os.makedirs(DIR, mode=0o700, exist_ok=True)
            with open(KNOWN, "w") as f:
                json.dump(known, f, indent=1)
        elif known[self.url] != c["id"]:
            die("another device answers at %s (id %s, expected %s). If that is right, remove the entry from %s"
                % (self.url, c["id"], known[self.url], KNOWN))
        return c

    def request(self, method, path, body=b"", content_type="application/json", signed=None, timeout=20):
        c = self._challenge()
        digest = hashlib.sha256(body if signed is None else signed).hexdigest()
        signature = self._sign("kinetos-key-v1\n%s\n%s\n%s\n%s\n%s\n" % (c["id"], c["nonce"], method, path, digest))
        headers = {"X-Kinetos-Auth": "%s:%s:%s" % (c["nonce"], digest, signature)}
        if body:
            headers["Content-Type"] = content_type
        request = urllib.request.Request(self.url + path, method=method, headers=headers,
                                         data=body if body or method != "GET" else None)
        try:
            with self._open(request, timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 401:
                die("the wallbox does not accept the key %s. Is it stored there? (copy-id)" % self.key)
            die("%s %s: HTTP %d %s" % (method, path, e.code, e.read(200).decode(errors="replace")))

    def json(self, path):
        return json.loads(self.request("GET", path))

    def _terminal(self, command):
        if not sys.stdin.isatty():
            die("%s asks for a password: the owner of the wallbox has to run it in a terminal" % command)

    def passwd(self):
        self._terminal("passwd")
        config = self.json("/config")
        user = input("User [%s]: " % (config.get("www_username") or "admin")).strip()
        user = user or config.get("www_username") or "admin"
        password = getpass.getpass("New web password: ")
        if not 8 <= len(password.encode()) <= 63 or len(user.encode()) > 63 or ":" in user:
            die("8 to 63 characters, and no colon in the user name. Nothing changed")
        if getpass.getpass("Once more: ") != password:
            die("not the same, nothing changed")
        self.request("POST", "/config", json.dumps({"www_username": user, "www_password": password}).encode())
        print("New password set for %s. Enter it, too, where the wallbox is used, for example in evcc." % user)

    def copy_id(self):
        if not os.path.exists(self.key + ".pub"):
            die("missing: %s.pub" % self.key)
        with open(self.key + ".pub") as f:
            line = f.read().strip()
        self._terminal("copy-id")
        user = self.user or "admin"
        password = getpass.getpass("Web password of %s for %s: " % (self.url, user))
        login = base64.b64encode(("%s:%s" % (user, password)).encode()).decode()
        request = urllib.request.Request(self.url + "/kinetos/keys", method="POST",
                                         data=json.dumps({"key": line}).encode(),
                                         headers={"Authorization": "Basic " + login, "Content-Type": "application/json"})
        try:
            self._open(request, 20).close()
        except urllib.error.HTTPError as e:
            die({401: "wrong password", 404: "this firmware is older than kinetos.26"}.get(
                e.code, "HTTP %d %s" % (e.code, e.read(200).decode(errors="replace"))))
        self.json("/status")
        print("Key added and checked: %s.pub" % self.key)

    def update(self, path):
        with open(path, "rb") as f:
            image = f.read()
        if len(image) < 100000 or image[0] != 0xE9:
            die("not a firmware image: " + path)
        state = self.json("/status").get("state")
        if state not in IDLE:
            die("the wallbox is charging or reports an error (state %s), nothing changed" % state)
        before = self.json("/config").get("version")
        print("Installed: %s\nUploading %s, keep the power on ..." % (before, os.path.basename(path)), flush=True)
        boundary = "kinetos" + os.urandom(12).hex()
        body = (("--%s\r\nContent-Disposition: form-data; name=\"firmware\"; filename=\"firmware.bin\"\r\n"
                 "Content-Type: application/octet-stream\r\n\r\n") % boundary).encode() + image + \
               ("\r\n--%s--\r\n" % boundary).encode()
        self.request("POST", "/update", body, "multipart/form-data; boundary=" + boundary, signed=image, timeout=240)
        for _ in range(30):
            time.sleep(5)
            try:
                print("Running now: %s" % self.json("/config").get("version"))
                return
            except (OSError, ValueError):
                continue
        die("the wallbox does not answer yet, please check it")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-i", metavar="KEY", help="SSH key file (default: ~/.ssh/id_ed25519, ~/.ssh/id_ecdsa)")
    p.add_argument("host", help="address of the wallbox, for copy-id also user@address")
    s = p.add_subparsers(dest="cmd", required=True)
    s.add_parser("copy-id")
    s.add_parser("passwd")
    s.add_parser("status")
    for method in ("get", "post", "delete"):
        c = s.add_parser(method)
        c.add_argument("path")
        if method != "get":
            c.add_argument("json", nargs="?", default="")
    s.add_parser("update").add_argument("image")
    s.add_parser("restart").add_argument("device", choices=["evse", "gateway"])
    a = p.parse_args()
    box = Box(a.host, find_key(a.i))
    try:
        if a.cmd == "copy-id":
            box.copy_id()
        elif a.cmd == "passwd":
            box.passwd()
        elif a.cmd == "status":
            print(json.dumps(box.json("/status"), indent=1, ensure_ascii=False))
        elif a.cmd == "update":
            box.update(a.image)
        elif a.cmd == "restart":
            print(box.request("POST", "/restart", json.dumps({"device": a.device}).encode()).decode(errors="replace"))
        else:
            body = getattr(a, "json", "").encode()
            sys.stdout.write(box.request(a.cmd.upper(), a.path, body).decode(errors="replace") + "\n")
    except OSError as e:
        die("no connection to %s: %s" % (box.url, e))


if __name__ == "__main__":
    main()
