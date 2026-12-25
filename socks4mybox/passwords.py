"""Checking passwords without keeping them."""

import hashlib
import hmac
import re
import secrets

# About 50 ms and 16 MB per password, so that whoever gets hold of the hashes
# cannot try billions of them.
_COST = {"n": 2**14, "r": 8, "p": 1}

SHORTEST_PASSWORD = 12
LONGEST_PASSWORD = 1000

# Known to this process only, so digests made with it are worth nothing outside.
_KEY = secrets.token_bytes(32)


def hash_password(password: str) -> str:
    """Return ``scrypt$n$r$p$salt$hash``, slow to compute and to guess from."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_COST)
    return "$".join(["scrypt", *map(str, _COST.values()), salt.hex(), digest.hex()])


def check_hash(hashed: str) -> None:
    """Raise ValueError unless it is like one from ``hash_password``, as slow to check too."""
    start = re.escape("$".join(["scrypt", *map(str, _COST.values())]))
    if not re.fullmatch(rf"{start}\$[0-9a-f]{{32}}\$[0-9a-f]{{128}}", hashed):
        raise ValueError("That is not the hash of a password.")


def check_new_password(password: str) -> None:
    """Raise ValueError, worded for the web UI, for what its own password cannot be."""
    if len(password) < SHORTEST_PASSWORD:
        raise ValueError(
            f"The new password needs at least {SHORTEST_PASSWORD} characters."
        )
    if len(password) > LONGEST_PASSWORD or not password.isprintable():
        raise ValueError(
            f"A password can have at most {LONGEST_PASSWORD} characters, "
            "and no control characters."
        )


def _digest(password: bytes) -> bytes:
    return hmac.digest(_KEY, password, "sha256")


class Secret:
    """What a user's password is checked against: a hash, or the password itself.

    Clients log in for every connection, too often for a slow hash. So once a
    password has proved right, or was given, a fast digest recognizes it.
    """

    def __init__(self, *, password: str | None = None, hashed: str | None = None) -> None:
        self._digest = None if password is None else _digest(password.encode())
        self._hashed = hashed

    def matches_known(self, password: bytes) -> bool:
        """Fast, but False can also mean that the password has yet to prove right."""
        return self._digest is not None and hmac.compare_digest(
            self._digest, _digest(password)
        )

    @property
    def known(self) -> bool:
        """Whether ``matches_known`` is right about every password."""
        return self._digest is not None

    def matches(self, password: bytes) -> bool:
        """For what is not known: slow, whatever the answer, so use a thread."""
        _, n, r, p, salt, expected = (self._hashed or _NOBODY).split("$")
        digest = hashlib.scrypt(
            password, salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p)
        )
        if self._hashed is None or not hmac.compare_digest(digest, bytes.fromhex(expected)):
            return False
        self._digest = _digest(password)
        return True


# Stands in for users who do not exist, so that timing does not tell them apart. As
# slow to check as a real hash, but not computed, which would slow down every start.
_NOBODY = "$".join(["scrypt", *map(str, _COST.values()), "00" * 16, "00" * 64])
NOBODY = Secret()
