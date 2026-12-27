"""A control center just big enough to test the box's side against.

It follows docs/control-center.md, but forgets everything when it ends and has no
website. To try it by hand, which prints a join code and then every report:

    python3 -m tests.control_center 127.0.0.1 8443

It can also give the box a place in a WireGuard network, whose interface here is wg0. For
that, add the public key of that and where the box finds it, such as 192.0.2.1:51820.

Each line that you type is an order, such as {"action": "run_command", "command": "id"}.
"""

import asyncio
import contextlib
import hashlib
import hmac
import ipaddress
import json
import secrets
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

DAY = 24 * 60 * 60
# How long it holds back the answer to a box that asks for orders, if there are none.
HOLD_SECONDS = 25
# How long a second request of the same box waits for the first, before it is refused.
BUSY_SECONDS = 2
# The one box in the WireGuard network, and the control center there.
WAY = {"address": "10.77.0.16", "center_address": "10.77.0.1", "center_port": 7443}


def openssl(*arguments, given=""):
    done = subprocess.run(
        ["openssl", *map(str, arguments)], input=given, capture_output=True, text=True
    )
    if done.returncode:
        raise ValueError(done.stderr)
    return done.stdout


def new_key(name, *more):
    return openssl(
        *("req", "-new", "-nodes", "-subj", f"/CN={name}", *more),
        *("-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1"),
    )


class Authority:
    """The control center's own certificate authority."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(exist_ok=True)
        self._key, self._pem = self.folder / "ca.key", self.folder / "ca.pem"
        new_key("control center", "-x509", "-keyout", self._key, "-out", self._pem)
        self.pem = self._pem.read_text()
        self.fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(self.pem)).hexdigest()

    def sign(self, request, name, extensions, begins=-60, ends=DAY):
        """``begins`` and ``ends`` are in seconds from now."""
        files = {
            "index.txt": "",
            "request.pem": request,
            "extensions": extensions,
            "ca.cnf": "[ca]\ndefault_ca=c\n[c]\npolicy=p\ndefault_md=sha256\nrand_serial=yes\n"
            f"database={self.folder}/index.txt\nnew_certs_dir={self.folder}\n"
            "[p]\ncommonName=supplied\n",
        }
        for file, text in files.items():
            (self.folder / file).write_text(text)
        start, end = (
            time.strftime("%y%m%d%H%M%SZ", time.gmtime(time.time() + seconds))
            for seconds in (begins, ends)
        )
        return openssl(
            *("ca", "-batch", "-notext", "-config", self.folder / "ca.cnf"),
            *("-cert", self._pem, "-keyfile", self._key, "-subj", f"/CN={name}"),
            *("-extfile", self.folder / "extensions", "-startdate", start, "-enddate", end),
            *("-in", self.folder / "request.pem"),
        )

    def server_certificate(self, *hosts):
        """Write a certificate for a server at ``hosts``, with its key; return the path."""

        def kind(host):
            try:
                return f"IP:{ipaddress.ip_address(host)}"
            except ValueError:
                return f"DNS:{host}"

        names = ",".join(map(kind, hosts))
        path = self.folder / "server.pem"
        request = new_key("server", "-keyout", path)
        extensions = f"extendedKeyUsage=serverAuth\nsubjectAltName={names}\n"
        certificate = self.sign(request, "server", extensions)
        path.write_text(path.read_text() + certificate)
        return path

    def check(self, signed):
        """Which box signed this, and what it says."""
        path = self.folder / "signer.pem"
        said = openssl(
            *("cms", "-verify", "-inform", "PEM", "-binary", "-purpose", "sslclient"),
            *("-CAfile", self._pem, "-no-CApath", "-no-CAstore", "-signer", path),
            given=signed,
        )
        name = openssl("x509", "-noout", "-subject", "-nameopt", "RFC2253", "-in", path)
        return name.strip().removeprefix("subject=CN=").rpartition("-")[0], said

    def sign_order(self, box, order, usage="emailProtection", **more):
        """``more`` replaces what is signed, such as the time."""
        path = self.folder / "orders.pem"
        request = new_key("orders", "-keyout", path)
        certificate = self.sign(request, "orders", f"extendedKeyUsage={usage}\n")
        path.write_text(path.read_text() + certificate)
        return sign(path, {"box": box, "time": time.time()} | order | more)


def sign(path, order):
    """Sign with the key and the certificate in this file."""
    return openssl(
        *("cms", "-sign", "-binary", "-nodetach", "-md", "sha256", "-nosmimecap"),
        *("-signer", path, "-outform", "PEM"),
        given=json.dumps(order),
    )


async def holds(condition, seconds):
    """Wait until it does, but not longer than that. Return whether it does."""
    until = time.monotonic() + seconds
    while not condition() and time.monotonic() < until:
        await asyncio.sleep(0.02)
    return bool(condition())


class ControlCenter:
    def __init__(self, folder, host="127.0.0.1"):
        self.authority = Authority(folder)
        self.certificate = self.authority.server_certificate(host, WAY["center_address"])
        self.codes = {}  # by box: its secret, and the request that was used with it
        self.removed = set()
        self.reports = []  # (box, report)
        self.asked = []  # every path
        self.orders = []  # for the next box that asks
        self.hold_seconds = 0
        self._busy = set()  # boxes with a request that has no answer yet
        # Into the WireGuard network: the values that depend on the server, or None if there
        # is no such network, or {} if the box is in it already.
        self.way = None
        self.wireguard_keys = {}  # by box
        self.moved = set()  # boxes that have reported from their address in there
        self.lifetime = {}  # of new certificates, see Authority.sign
        self.port = 0

    def add_box(self, name):
        """Return a new join code. ``name`` has to be like "box-1"."""
        secret = f"{name}-{secrets.token_urlsafe(32)}"
        self.codes[name] = (secret, None)
        return f"s4mb2-{self.authority.fingerprint}-{secret}"

    async def start(self, host="127.0.0.1", port=0):
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_3
        tls.load_cert_chain(self.certificate)
        tls.load_verify_locations(cadata=self.authority.pem)
        # A box that is still joining has no certificate; see _answer for the others.
        tls.verify_mode = ssl.CERT_OPTIONAL
        self._server = await asyncio.start_server(self._serve, host, port, ssl=tls)
        self.port = self._server.sockets[0].getsockname()[1]

    def stop(self):
        self._server.close()

    async def _serve(self, reader, writer):
        with contextlib.suppress(OSError, asyncio.IncompleteReadError):
            head = (await reader.readuntil(b"\r\n\r\n")).decode()
            method, path, _ = head.split("\r\n")[0].split(" ")
            length = int(head.lower().split("content-length: ")[1].split("\r\n")[0])
            body = await reader.readexactly(length)
            certificate = writer.get_extra_info("peercert")
            subject = certificate["subject"] if certificate else ()
            # Certificates are called "box-1-1": the box, and which of its certificates.
            box = dict(part[0] for part in subject).get("commonName", "").rpartition("-")[0]
            self.asked.append(path)
            inside = writer.get_extra_info("peername")[0] == WAY["address"]
            if inside and path == "/v1/report":
                self.moved.add(box)
            if box in self.moved and not inside:
                box = "elsewhere"
            status, answer = await self._answer_in_turn(method, path, box, body, reader)
            writer.write(f"HTTP/1.0 {status} -\r\n\r\n{answer}".encode())
            await writer.drain()
        writer.close()

    async def _answer_in_turn(self, method, path, box, body, reader):
        """One request of a box at a time, like the real one."""
        if not box:
            return self._answer(method, path, box, body)
        if not await holds(lambda: box not in self._busy, BUSY_SECONDS):
            return 429, ""
        self._busy.add(box)
        try:
            if path == "/v1/orders":
                await holds(lambda: self.orders or reader.at_eof(), self.hold_seconds)
            if reader.at_eof():
                raise ConnectionResetError  # so it takes no orders that would be lost
            return self._answer(method, path, box, body)
        finally:
            self._busy.discard(box)

    def _answer(self, method, path, box, body):
        data = json.loads(body or b"{}")
        if (method, path) == ("GET", "/v1/ca"):
            return 200, self.authority.pem
        if (method, path) == ("POST", "/v1/join"):
            name, request = data["box"], data["request"]
            secret, used_with = self.codes.get(name, ("", None))
            key = hashlib.sha256(secret.encode()).hexdigest().encode()
            proof = hmac.new(key, request.encode(), hashlib.sha256).hexdigest()
            if data["proof"] != proof or used_with not in (None, request):
                return 403, ""
            self.codes[name] = secret, request
            return 200, self._sign(request, name)
        if not box:
            return 401, ""
        if box in self.removed or box == "elsewhere":
            return 403, ""
        if (method, path) == ("POST", "/v1/report"):
            self.reports.append((box, data))
            return 200, "{}"
        if (method, path) == ("POST", "/v1/orders"):
            orders, self.orders = self.orders, []
            return 200, json.dumps({"orders": orders})
        if (method, path) == ("POST", "/v1/renew"):
            signer, request = self.authority.check(data["signed"])
            return (200, self._sign(request, box)) if signer == box else (403, "")
        if (method, path) == ("POST", "/v1/wireguard") and self.way is not None:
            if not self.way:
                return 200, "{}"
            signer, said = self.authority.check(data["signed"])
            if signer != box:
                return 403, ""
            self.wireguard_keys[box] = json.loads(said)["wireguard_key"]
            self.let_in(self.wireguard_keys[box])
            told = WAY | {"action": "wireguard"} | self.way
            return 200, json.dumps({"signed": self.authority.sign_order(box, told)})
        return 404, ""

    def let_in(self, key):
        """Into the WireGuard network, if there is a real one."""

    def _sign(self, request, name):
        extensions = "extendedKeyUsage=clientAuth\n"
        return json.dumps(
            {
                "certificate": self.authority.sign(
                    request, f"{name}-1", extensions, **self.lifetime
                )
            }
        )

    def order(self, number, box="box-1", **order):
        """One for ``self.orders``."""
        return {"id": number, "signed": self.authority.sign_order(box, order)}


class WireGuardCenter(ControlCenter):
    def let_in(self, key):
        command = ("wg", "set", "wg0", "peer", key, "allowed-ips", WAY["address"])
        subprocess.run(command, check=True)


def read_orders(center):
    for number, line in enumerate(sys.stdin, 1):
        center.orders.append(center.order(number, **json.loads(line)))


async def main(host, port, key=None, endpoint=None):
    with tempfile.TemporaryDirectory() as folder:
        center = (WireGuardCenter if key else ControlCenter)(folder, host)
        if key:
            center.way = {"center_key": key, "center_endpoint": endpoint}
            center.way["center_port"] = int(port)
        center.hold_seconds = HOLD_SECONDS
        await center.start("0.0.0.0" if key else host, int(port))
        print(center.add_box("box-1"), flush=True)
        # A thread, as it cannot be interrupted while it waits for a line.
        threading.Thread(target=read_orders, args=(center,), daemon=True).start()
        shown = 0
        while True:
            await asyncio.sleep(0.2)
            for box, report in center.reports[shown:]:
                print(box, json.dumps(report), flush=True)
            shown = len(center.reports)


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main(*sys.argv[1:]))
