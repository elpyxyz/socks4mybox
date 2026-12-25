"""What tells a box and the control center that the other is the real one.

A box is a machine that runs this proxy. It makes its own private key, which never
leaves it, and the control center signs a certificate for that key. To get the first
certificate a box needs a join code, which the control center shows once for each box.
The code also has the fingerprint of the control center's own certificate authority, so
that the box can tell it from somebody posing as it. See docs/control-center.md.

The files are in a folder named after the join code they came from:

    <keys>/<part of the code's hash>/ca.pem    the control center's authority
    <keys>/<part of the code's hash>/box.pem   the private key, then its certificate
"""

import hashlib
import logging
import os
import re
import shutil
import ssl
import subprocess
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

OPENSSL_TIMEOUT = 10

_JOIN_CODE = re.compile(r"s4mb1-([0-9a-f]{64})-([A-Za-z0-9_-]{22,128})")


class IdentityError(Exception):
    """Something is wrong with a code, key or certificate."""


@dataclass(frozen=True, repr=False)  # no repr, so that no log shows the secret
class JoinCode:
    fingerprint: str  # SHA-256 of the control center's CA certificate
    secret: str  # proves that this box was invited; works once

    @classmethod
    def parse(cls, text: str) -> "JoinCode":
        match = _JOIN_CODE.fullmatch(text.strip())
        if not match:
            raise IdentityError("that is not a join code; copy all of it, from “s4mb1-” on")
        return cls(*match.groups())

    def check_authority(self, pem: str) -> str:
        """Return the CA certificate if it is the one the code is for."""
        try:
            der = ssl.PEM_cert_to_DER_cert(pem)
        except ValueError:
            raise IdentityError("the control center did not send a certificate") from None
        if hashlib.sha256(der).hexdigest() != self.fingerprint:
            raise IdentityError(
                "this is not the control center the join code is from, or somebody is "
                "in between; nothing was sent to it"
            )
        # Without anything else that was in the text.
        return ssl.DER_cert_to_PEM_cert(der)


@dataclass(frozen=True, repr=False)
class NewKey:
    """A private key, and the request to sign a certificate for it. Both are PEM."""

    private: str
    request: str

    @classmethod
    def make(cls) -> "NewKey":
        # Which box this is, is up to the control center, so the name here says nothing.
        made = _openssl(
            "req", "-new", "-batch", "-subj", "/CN=box", "-nodes", "-keyout", "-",
            "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
        )  # fmt: skip
        return cls(_block(made, "PRIVATE KEY"), _block(made, "CERTIFICATE REQUEST"))


@dataclass(frozen=True)
class Identity:
    """A box's key and certificate, once it has joined."""

    folder: Path
    begins: float
    ends: float

    @property
    def renew_from(self) -> float:
        """When two thirds of the certificate's time are over."""
        return self.begins + (self.ends - self.begins) * 2 / 3

    def tls(self) -> ssl.SSLContext:
        """For connections in which both sides show their certificate."""
        context = trusting((self.folder / "ca.pem").read_text())
        context.load_cert_chain(self.folder / "box.pem")
        return context


def trusting(authority: str) -> ssl.SSLContext:
    """For connections to a server with a certificate from this authority only.

    Not from those that browsers trust: any of them could vouch for somebody else.
    """
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.load_verify_locations(cadata=authority)
    return context


def trusting_nobody_yet() -> ssl.SSLContext:
    """Accepts any server. Only for fetching what ``check_authority`` then checks."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


class KeyFolder:
    """Where the identity is kept across restarts."""

    def __init__(self, path: str | os.PathLike) -> None:
        self._path = Path(path)

    def load(self, code: JoinCode | None) -> Identity | None:
        """The identity from this code, or without a code the one there is, if any."""
        if code:
            folders = [self._path / _name(code)]
        else:
            folders = sorted(self._path.glob("*/"))
        for folder in folders:
            if (folder / "box.pem").exists():
                return _load(folder)
        return None

    def save(self, code: JoinCode, authority: str, key: NewKey, certificate: str) -> Identity:
        """Keep what joining led to, and forget who this box was before."""
        folder = self._path / _name(code)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        _write(folder / "ca.pem", authority)
        identity = self._save_key(folder, key, certificate)
        for other in self._path.glob("*/"):
            if other != folder:
                shutil.rmtree(other)
        return identity

    def renew(self, identity: Identity, key: NewKey, certificate: str) -> Identity:
        return self._save_key(identity.folder, key, certificate)

    def _save_key(self, folder: Path, key: NewKey, certificate: str) -> Identity:
        """Key and certificate share a file, so that they always change together."""
        new = folder / "box.pem.new"
        _write(new, key.private + _block(certificate, "CERTIFICATE"))
        try:
            # Fails if the certificate is for another key.
            ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).load_cert_chain(new)
            _dates(new)
        except (ssl.SSLError, IdentityError) as error:
            new.unlink()
            raise IdentityError(
                f"the control center sent a certificate that does not work: {error}"
            ) from error
        os.replace(new, folder / "box.pem")
        return _load(folder)


def _name(code: JoinCode) -> str:
    return hashlib.sha256(f"{code.fingerprint}-{code.secret}".encode()).hexdigest()[:16]


def _load(folder: Path) -> Identity:
    return Identity(folder, *_dates(folder / "box.pem"))


def _dates(path: Path) -> tuple[float, float]:
    """From when until when the certificate in this file is valid."""
    lines = _openssl("x509", "-noout", "-dates", "-in", str(path)).splitlines()
    dates = dict(line.partition("=")[::2] for line in lines)
    try:
        return tuple(
            float(ssl.cert_time_to_seconds(dates[name])) for name in ("notBefore", "notAfter")
        )
    except (KeyError, ValueError):
        raise IdentityError("the certificate has no dates") from None


def _write(path: Path, text: str) -> None:
    """Replace the file, readable by nobody else, not even briefly."""
    path.unlink(missing_ok=True)
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())


def _block(text: str, label: str) -> str:
    """The first PEM block of this kind."""
    match = re.search(
        rf"-----BEGIN {label}-----\n[A-Za-z0-9+/=\n]+-----END {label}-----",
        text.replace("\r\n", "\n"),
    )
    if not match:
        raise IdentityError(f"there is no {label.lower()} in the answer")
    return match[0] + "\n"


def _openssl(*arguments: str) -> str:
    """Python can use keys and certificates but not make or read them."""
    try:
        done = subprocess.run(
            ["openssl", *arguments],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=OPENSSL_TIMEOUT,
        )
    except FileNotFoundError:
        raise IdentityError("the “openssl” command is needed, but not installed") from None
    except subprocess.TimeoutExpired:
        raise IdentityError("the “openssl” command did not finish") from None
    if done.returncode:
        raise IdentityError(f"openssl {arguments[0]} failed: {done.stderr.strip()}")
    return done.stdout
