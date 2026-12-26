"""The users file: one ``username:password`` per line."""

from .passwords import SHORTEST_PASSWORD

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
    """Raise ValueError, worded for the web UI, for what a new login cannot have."""
    if not name or not password:
        raise ValueError("Enter both a username and a password.")
    check_name(name)
    if len(password) < SHORTEST_PASSWORD:
        raise ValueError(f"The password needs at least {SHORTEST_PASSWORD} characters.")
    if not password.isprintable():
        raise ValueError("Usernames and passwords cannot contain control characters.")
    if len(password.encode()) > MAX_CREDENTIAL_BYTES:
        raise ValueError("Usernames and passwords can be at most 255 bytes long.")


def check_name(name: str) -> None:
    """Like ``check_user``, if only the hash of the password is known."""
    if not name:
        raise ValueError("Enter a username.")
    if name != name.strip() or name.startswith("#") or ":" in name:
        raise ValueError(
            "A username cannot contain “:”, start with “#”, or start or end with a space."
        )
    if not name.isprintable():
        raise ValueError("Usernames and passwords cannot contain control characters.")
    if len(name.encode()) > MAX_CREDENTIAL_BYTES:
        raise ValueError("Usernames and passwords can be at most 255 bytes long.")
