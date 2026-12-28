"""What the control center learns about the machine that the proxy runs on: its operating
system, its architecture and when it started. Nothing in here says which machine it is.
"""

import os
import platform
import shlex
import time
from pathlib import Path

# See https://www.freedesktop.org/software/systemd/man/latest/os-release.html
OS_RELEASE = "/etc/os-release"
MOST_BYTES = 64 * 1024
# The control center takes no longer texts.
LONGEST_TEXT = 100


class System:
    """``os_release`` is the machine's own file of that name. In Docker it has to be a copy,
    as /etc/os-release there describes the image; see tell_system in deploy/project.sh."""

    def __init__(self, os_release: str | os.PathLike = OS_RELEASE) -> None:
        self._os_release = Path(os_release)

    def to_json(self) -> dict:
        """None stands for what is not known."""
        names = _read(self._os_release) or _mac()
        return {
            "os": _text(names.get("PRETTY_NAME")),
            "os_id": _text(names.get("ID")),
            "os_like": _text(names.get("ID_LIKE", "")) if names else None,
            "arch": _text(platform.machine()) or None,
            "booted": _booted(),
        }


def _read(os_release: Path) -> dict[str, str]:
    """The names and values in it, which are written as in a shell. {} if there are none."""
    try:
        with os_release.open("rb") as file:
            lines = file.read(MOST_BYTES).decode().splitlines()
    except (OSError, UnicodeDecodeError):
        return {}
    found = {}
    for line in lines:
        name, _, value = line.partition("=")
        try:
            found[name] = "".join(shlex.split(value))
        except ValueError:  # a quote that does not end
            continue
    return {name: found[name] for name in ("PRETTY_NAME", "ID", "ID_LIKE") if name in found}


def _mac() -> dict[str, str]:
    version = platform.mac_ver()[0]
    return {"PRETTY_NAME": f"macOS {version}", "ID": "macos"} if version else {}


def _text(value: str | None) -> str | None:
    fits = value is not None and len(value) <= LONGEST_TEXT and value.isprintable()
    return value if fits else None


def _booted() -> int | None:
    """In Docker too, this is about the machine and not about the container."""
    # On Linux, the other clock stands still while the machine sleeps.
    clock = getattr(time, "CLOCK_BOOTTIME", getattr(time, "CLOCK_MONOTONIC", None))
    if clock is None:  # Windows
        return None
    return round(time.time() - time.clock_gettime(clock))
