"""What tells a box and the control center that the other is the real one.

A box is a machine that runs this proxy. It makes its own private key, which never
leaves it, and the control center signs a certificate for that key. To get the first
certificate a box needs a join code, which the control center shows once for each box.
The code also has the fingerprint of the control center's own certificate authority, so
that the box can tell it from somebody posing as it. See docs/control-center.md.

The files are in a folder named after the join code they came from:

    <keys>/<part of the code's hash>/ca.pem    the control center's authority
    <keys>/<part of the code's hash>/box.pem   the private key, then its certificate
    <keys>/<part of the code's hash>/order     when the last order was given
"""

import hashlib
import hmac
import json
import logging
import os
import re
import shutil
import ssl
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

OPENSSL_TIMEOUT = 10
# How old an order can be, and how far the control center's clock can be from this one.
ORDER_SECONDS = 5 * 60

_JOIN_CODE = re.compile(r"s4mb([12])-([0-9a-f]{64})-([A-Za-z0-9_-]{22,128})")
_BOX = re.compile(r"(box-[0-9]+)-")
_CLOCKS = (
    "This order is too old, or the clocks of the box and of the control center are more "
    "than 5 minutes apart."
)


class IdentityError(Exception):
    """Something is wrong with a code, key or certificate."""


class NoOpenssl(IdentityError):
    """It is missing, or did not finish. That says nothing about what it was asked."""


@dataclass(frozen=True, repr=False)  # no repr, so that no log shows the secret
class JoinCode:
    version: str  # "1" is only for boxes that have joined already
    fingerprint: str  # SHA-256 of the control center's CA certificate
    secret: str  # proves that this box was invited; works once, and is never sent

    @classmethod
    def parse(cls, text: str) -> "JoinCode":
        match = _JOIN_CODE.fullmatch(text.strip())
        if not match:
            raise IdentityError("that is not a join code; copy all of it, from “s4mb2-” on")
        return cls(*match.groups())

    @property
    def box(self) -> str:
        """Which box it is for."""
        match = _BOX.match(self.secret)
        if self.version == "1" or not match:
            raise IdentityError(
                "this join code is from an older control center; update that first"
            )
        return match[1]

    def prove(self, request: str) -> str:
        """Show that this box has the code, and wants this certificate and no other.

        Whoever is in between can only pass that on. With the code itself, they could get a
        certificate for a key of their own.
        """
        key = hashlib.sha256(self.secret.encode()).hexdigest()  # what the other side has
        return hmac.new(key.encode(), request.encode(), hashlib.sha256).hexdigest()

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
    box: str  # what the control center calls this box, such as "box-12"

    @property
    def renew_from(self) -> float:
        """When two thirds of the certificate's time are over."""
        return self.begins + (self.ends - self.begins) * 2 / 3

    def tls(self) -> ssl.SSLContext:
        """For connections in which both sides show their certificate."""
        context = trusting((self.folder / "ca.pem").read_text())
        context.load_cert_chain(self.folder / "box.pem")
        return context

    def sign(self, request: str) -> str:
        """For a new certificate: only this box can ask for one, as it has the old key."""
        return _openssl(
            *("cms", "-sign", "-binary", "-nodetach", "-md", "sha256", "-nosmimecap"),
            *("-signer", str(self.folder / "box.pem"), "-outform", "PEM"),
            given=request,
        )

    def open_order(self, signed: object) -> dict:
        """Return what an order says, or raise IdentityError, worded for the website.

        This box takes an order only if it is also newer than the last.
        """
        if not isinstance(signed, str):
            raise IdentityError("This box takes only signed orders. Update the control center.")
        order = self.open_signed(signed)
        given = order["time"]
        last = self.folder / "order"
        try:
            if last.exists() and given <= float(last.read_text()):
                raise IdentityError("This order came twice, or after a newer one.")
            # Before it is carried out: better never than twice.
            replace_file(last, repr(given))
        except (OSError, ValueError) as error:
            log.error("control center: %s: %s", last, error)
            raise IdentityError(
                "The box cannot store when the last order came. See its log."
            ) from None
        return order

    def open_signed(self, signed: str) -> dict:
        """Return what the control center signed for this box in the last few minutes.

        The part of the control center that sends it is open to the internet, and could be
        taken over. So only the signature counts, which is made in another part. Raises
        IdentityError, worded for the website, as most of it is orders.
        """
        now = time.time()
        try:
            # The authority certifies only the key for orders for this purpose, and not those
            # of boxes or of the server. No other authority counts, such as the system's.
            order = json.loads(
                _openssl(
                    *("cms", "-verify", "-inform", "PEM", "-binary"),
                    *("-CAfile", str(self.folder / "ca.pem"), "-no-CApath", "-no-CAstore"),
                    *("-purpose", "smimesign", "-attime", str(int(now + ORDER_SECONDS))),
                    given=signed,
                )
            )
        except NoOpenssl:
            raise
        except (IdentityError, ValueError, RecursionError) as error:
            # The key is certified for a day from the moment of the order.
            if "certificate is not yet valid" in str(error) or "has expired" in str(error):
                raise IdentityError(_CLOCKS) from None
            log.warning("control center: an order with a wrong signature: %s", error)
            raise IdentityError("The signature of this order is wrong.") from None
        match order:
            case {"box": str(box), "time": float(given) | int(given)}:
                pass
            case _:
                raise IdentityError("This order does not say which box it is for, and when.")
        if box != self.box:
            raise IdentityError("This order is for another box.")
        if not abs(now - given) <= ORDER_SECONDS:
            raise IdentityError(_CLOCKS)
        return order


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
                return Identity(folder, *_read(folder / "box.pem"))
        return None

    def save(self, code: JoinCode, authority: str, key: NewKey, certificate: str) -> Identity:
        """Keep what joining led to, and forget who this box was before.

        Raises IdentityError if the certificate is for another box than the code: it would
        take the orders for that one.
        """
        folder = self._path / _name(code)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        _write(folder / "ca.pem", authority)
        identity = self._save_key(folder, key, certificate, code.box)
        for other in self._path.glob("*/"):
            if other != folder:
                # Or it would take the last order again.
                if (other / "order").exists():
                    os.replace(other / "order", folder / "order")
                shutil.rmtree(other)
        return identity

    def renew(self, identity: Identity, key: NewKey, certificate: str) -> Identity:
        """Raises IdentityError if it is for another box, whose orders this one would take."""
        return self._save_key(identity.folder, key, certificate, identity.box)

    def _save_key(self, folder: Path, key: NewKey, certificate: str, box: str) -> Identity:
        """Key and certificate share a file, so that they always change together.

        ``box`` is which one it has to be for.
        """
        new = folder / "box.pem.new"
        _write(new, key.private + _block(certificate, "CERTIFICATE"))
        try:
            # Fails if the certificate is for another key.
            ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).load_cert_chain(new)
            # From this authority, and for a box. Not its dates, as the clocks can differ.
            _openssl(
                *("verify", "-no-CApath", "-no-CAstore", "-no_check_time"),
                *("-CAfile", str(folder / "ca.pem"), "-purpose", "sslclient", str(new)),
            )
            read = _read(new)
            if read[2] != box:
                raise IdentityError("it is for another box")
        except (ssl.SSLError, IdentityError) as error:
            new.unlink()
            raise IdentityError(
                f"the control center sent a certificate that does not work: {error}"
            ) from error
        os.replace(new, folder / "box.pem")
        return Identity(folder, *read)


def _name(code: JoinCode) -> str:
    return hashlib.sha256(f"{code.fingerprint}-{code.secret}".encode()).hexdigest()[:16]


def _read(path: Path) -> tuple[float, float, str]:
    """From when until when the certificate in this file is valid, and for which box."""
    lines = _openssl(
        *("x509", "-noout", "-dates", "-subject", "-nameopt", "RFC2253", "-in", str(path))
    ).splitlines()
    says = dict(line.partition("=")[::2] for line in lines)
    # Such as "CN=box-12-3" for the third certificate of box 12.
    box = says.get("subject", "").strip().removeprefix("CN=").rpartition("-")[0]
    try:
        begins, ends = (
            float(ssl.cert_time_to_seconds(says[name])) for name in ("notBefore", "notAfter")
        )
        return begins, ends, box
    except (KeyError, ValueError):
        raise IdentityError("the certificate has no dates") from None


def _write(path: Path, text: str, mode: int = 0o600) -> None:
    """Replace the file. By default nobody else can read it, not even briefly."""
    path.unlink(missing_ok=True)
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode), "w") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())


def replace_file(path: Path, text: str, mode: int = 0o600) -> None:
    """In one step, so that there is always the old or the new one."""
    new = path.with_suffix(".new")
    _write(new, text, mode)
    os.replace(new, path)


def _block(text: str, label: str) -> str:
    """The first PEM block of this kind."""
    match = re.search(
        rf"-----BEGIN {label}-----\n[A-Za-z0-9+/=\n]+-----END {label}-----",
        text.replace("\r\n", "\n"),
    )
    if not match:
        raise IdentityError(f"there is no {label.lower()} in the answer")
    return match[0] + "\n"


def _openssl(*arguments: str, given: str = "") -> str:
    """Python can use keys and certificates but not make or read them."""
    try:
        done = subprocess.run(
            ["openssl", *arguments],
            input=given,
            capture_output=True,
            text=True,
            timeout=OPENSSL_TIMEOUT,
        )
    except FileNotFoundError:
        raise NoOpenssl("the “openssl” command is needed, but not installed") from None
    except subprocess.TimeoutExpired:
        raise NoOpenssl("the “openssl” command did not finish") from None
    if done.returncode:
        raise IdentityError(f"openssl {arguments[0]} failed: {done.stderr.strip()}")
    return done.stdout
