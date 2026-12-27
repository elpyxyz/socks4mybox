"""Commands for the whole machine, on their way between the control center and the machine.

What runs them is not in this container: deploy/machine.py, a service that root switches on
with deploy/machine-control.sh. The proxy cannot run anything itself. It leaves a signed
order in a folder, still signed. The service picks that up through this module's command
line, checks the signature itself, and brings back what came of it in the same way:

    service        which box the service takes commands for; touched while it is there
    orders/<id>    signed orders that it has not picked up yet
    results/<id>   what came of them, until the control center has it
"""

import argparse
import json
import os
import select
import sys
import time
from pathlib import Path

from .identity import Identity, KeyFolder, replace_file

ACTIONS = ("run_command", "stop_command")
# How long the service waits for an order before it asks anew.
WAIT_SECONDS = 50
# It says every second that it is there, but not while it stops a command, which can take
# half a minute.
THERE_SECONDS = 45


class Machine:
    def __init__(self, folder: str | os.PathLike) -> None:
        self._folder = Path(folder)
        self._service = self._folder / "service"
        self._orders = self._folder / "orders"
        self._results = self._folder / "results"

    # For the agent

    def takes_commands_for(self, identity: Identity) -> bool:
        """Whether the service is there, and was switched on since this box last joined."""
        try:
            there = abs(time.time() - self._service.stat().st_mtime) < THERE_SECONDS
            return there and json.loads(self._service.read_text()) == who(identity)
        except FileNotFoundError:
            return False

    def pass_on(self, number: int, signed: str) -> None:
        self._orders.mkdir(mode=0o700, parents=True, exist_ok=True)
        replace_file(self._orders / str(number), signed)

    def results(self, identity: Identity) -> list[dict]:
        """Not those from before this box joined anew, maybe another control center."""
        results = []
        for path in _files(self._results):
            result = json.loads(path.read_text())
            if result.pop("joined") == identity.folder.name:
                results.append(result)
            else:
                path.unlink()
        return results

    def forget(self, results: list[dict]) -> None:
        for result in results:
            (self._results / str(result["id"])).unlink(missing_ok=True)

    # For the service

    def wait(self, service: dict) -> str:
        """The next order as JSON, or "" if there is none for a while."""
        self._folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        replace_file(self._service, json.dumps(service))
        end = time.monotonic() + WAIT_SECONDS
        # The input ends when the service does. Then an order would get lost here.
        while time.monotonic() < end and not select.select([sys.stdin], [], [], 1)[0]:
            self._service.touch()
            for path in _files(self._orders):
                order = {"id": int(path.name), "signed": path.read_text()}
                path.unlink()
                return json.dumps(order)
        return ""

    def finish(self, result: dict) -> None:
        self._results.mkdir(mode=0o700, parents=True, exist_ok=True)
        replace_file(self._results / str(int(result["id"])), json.dumps(result))


def who(identity: Identity) -> dict:
    """Which box this is, and since which join code."""
    return {"box": identity.box, "joined": identity.folder.name}


def _files(folder: Path) -> list[Path]:
    """Those that are complete, in the order of their numbers."""
    try:
        return sorted(
            (path for path in folder.iterdir() if path.name.isdecimal()),
            key=lambda path: int(path.name),
        )
    except FileNotFoundError:
        return []


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="socks4mybox.machine", description="Used by deploy/machine.py."
    )
    parser.add_argument("data", type=Path, help="the folder of the database")
    parser.add_argument("action", choices=("who", "wait", "finish"))
    args = parser.parse_args()
    machine = Machine(args.data / "machine")
    if args.action == "who":
        identity = KeyFolder(args.data / "control-center").load(None)
        if not identity:
            sys.exit("this box has not joined a control center yet")
        authority = (identity.folder / "ca.pem").read_text()
        print(json.dumps(who(identity) | {"authority": authority}))
    elif args.action == "wait":
        print(machine.wait(json.loads(sys.stdin.readline())), end="")
    else:
        machine.finish(json.loads(sys.stdin.readline()))


if __name__ == "__main__":
    main()
