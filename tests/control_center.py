"""A control center just big enough to test the box's side against.

It follows docs/control-center.md, but forgets everything when it ends and has no
website. To try it by hand, which prints a join code and then every report:

    python3 -m tests.control_center 127.0.0.1 8443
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
import time
from pathlib import Path

DAY = 24 * 60 * 60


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

    def server_certificate(self, host):
        """Write a certificate for a server at ``host``, with its key; return the path."""
        try:
            kind = f"IP:{ipaddress.ip_address(host)}"
        except ValueError:
            kind = f"DNS:{host}"
        path = self.folder / "server.pem"
        request = new_key("server", "-keyout", path)
        extensions = f"extendedKeyUsage=serverAuth\nsubjectAltName={kind}\n"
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


class ControlCenter:
    def __init__(self, folder, host="127.0.0.1"):
        self.authority = Authority(folder)
        self.certificate = self.authority.server_certificate(host)
        self.codes = {}  # by box: its secret, and the request that was used with it
        self.removed = set()
        self.reports = []  # (box, report)
        self.asked = []  # every path
        self.orders = []  # for the next box that asks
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
            status, answer = self._answer(method, path, box, body)
            writer.write(f"HTTP/1.0 {status} -\r\n\r\n{answer}".encode())
            await writer.drain()
        writer.close()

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
        if box in self.removed:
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
        return 404, ""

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


async def main(host, port):
    with tempfile.TemporaryDirectory() as folder:
        center = ControlCenter(folder, host)
        await center.start(host, int(port))
        print(center.add_box("box-1"), flush=True)
        shown = 0
        while True:
            await asyncio.sleep(0.2)
            for box, report in center.reports[shown:]:
                print(box, json.dumps(report), flush=True)
            shown = len(center.reports)


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main(*sys.argv[1:]))
