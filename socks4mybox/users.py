"""The users file: one ``username:password`` per line."""

import os
import tempfile
from collections.abc import Mapping

MAX_CREDENTIAL_BYTES = 255


def read_users(path: str, *, missing_ok: bool = False) -> dict[str, str]:
    """Read ``username:password`` lines; blank lines and # comments are skipped."""
    users: dict[str, str] = {}
    try:
        file = open(path, encoding="utf-8")
    except FileNotFoundError:
        if missing_ok:
            return users
        raise
    with file:
        for number, line in enumerate(file, 1):
            line = line.rstrip("\n")
            if not line.strip() or line.startswith("#"):
                continue
            name, _, password = line.partition(":")
            if not name or not password:
                raise ValueError(f"line {number}: expected username:password")
            if max(len(name.encode()), len(password.encode())) > MAX_CREDENTIAL_BYTES:
                raise ValueError(f"line {number}: longer than SOCKS5 allows")
            if name in users:
                raise ValueError(f"line {number}: duplicate username")
            users[name] = password
    return users


def load_users(path: str) -> dict[str, str]:
    """Like read_users, but an empty file is an error."""
    users = read_users(path)
    if not users:
        raise ValueError("no users defined")
    return users


def check_user(name: str, password: str) -> None:
    """Raise ValueError, worded for the web UI, for what the file cannot hold."""
    if not name or not password:
        raise ValueError("Enter both a username and a password.")
    if name != name.strip() or name.startswith("#") or ":" in name:
        raise ValueError(
            "A username cannot contain “:”, start with “#”, or start or end with a space."
        )
    # Covers line breaks, which would let one entry smuggle in another.
    if not (name.isprintable() and password.isprintable()):
        raise ValueError("Usernames and passwords cannot contain control characters.")
    if max(len(name.encode()), len(password.encode())) > MAX_CREDENTIAL_BYTES:
        raise ValueError("Usernames and passwords can be at most 255 bytes long.")


def save_users(path: str, users: Mapping[str, str]) -> None:
    """Replace the file in one step, readable by its owner only."""
    folder = os.path.dirname(os.path.abspath(path))
    handle, temporary = tempfile.mkstemp(dir=folder, prefix=".users-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write("# Managed by the web UI\n")
            file.writelines(f"{name}:{password}\n" for name, password in users.items())
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise
