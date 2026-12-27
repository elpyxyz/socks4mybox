"""Runs commands from the control center on this machine, as root.

machine-control.sh installs a copy of this file, which nobody but root can change, and has
systemd run it. It needs nothing but Python 3.9, openssl, Docker and systemd.

The proxy brings the orders but is not trusted: somebody could have taken it over. So this
checks by itself that an order is signed by the control center, for this box, just now, and
that it is new. What it needs for that is in a folder that only root can read:

    box.json        which box this is, and since which join code
    authority.pem   the control center's certificate authority
    last            when the last order was given, so that none runs twice
    running         the number of the order that is running
    command         its text
    results/        what came of orders, until the proxy has it
"""

import hashlib
import json
import os
import re
import select
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

STATE = Path("/var/lib/socks4mybox-machine")
UNIT = "socks4mybox-command"

# The same as in socks4mybox/identity.py.
ORDER_SECONDS = 5 * 60
OPENSSL_TIMEOUT = 10

LONGEST_COMMAND = 4000  # bytes
MOST_SECONDS = 30 * 60
MOST_OUTPUT = 64 * 1024  # bytes
# systemd kills what has not ended 10 seconds after it was asked to.
MOST_STOPPING_SECONDS = 30
# The proxy answers after at most 50 seconds, with an order of at most a few KB.
PROXY_TIMEOUT = 90
MOST_FROM_PROXY = 128 * 1024
TRY_AGAIN_SECONDS = 5

_NOT_ALLOWED = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]")
_INTERRUPTED = "The machine or its service was restarted while this ran."


class Refused(Exception):
    """Why an order is not carried out, worded for the control center's website."""


def say(message):
    print(message, flush=True)


def write(path, text):
    """In one step, and on the disk when this returns."""
    new = path.with_suffix(".new")
    with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())
    os.replace(new, path)


# Talking to the proxy


def ask_proxy(action, given=None):
    """Return what socks4mybox/machine.py answers in the container, or None if it cannot."""
    labels = ("project=socks4mybox", "service=proxy", "oneoff=False")
    filters = [f"--filter=label=com.docker.compose.{label}" for label in labels]
    try:
        found = subprocess.run(
            ["docker", "ps", "-q", *filters], capture_output=True, text=True, timeout=30
        )
        if not found.stdout.strip():
            return None
        inside = ("python", "-m", "socks4mybox.machine", "/data", action)
        asking = subprocess.Popen(
            ["docker", "exec", "-i", found.stdout.split()[0], *inside],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    timer = threading.Timer(PROXY_TIMEOUT, asking.kill)
    timer.start()
    try:
        # The input stays open, which tells the other side that this one is still there.
        asking.stdin.write(json.dumps(given).encode() + b"\n")
        asking.stdin.flush()
        # Not all of it, as a proxy that was taken over could send without end.
        answer = asking.stdout.read(MOST_FROM_PROXY)
        if len(answer) == MOST_FROM_PROXY:
            asking.kill()
        return answer.decode() if asking.wait() == 0 else None
    except (OSError, ValueError):
        return None
    finally:
        timer.cancel()
        asking.kill()
        asking.wait()
        asking.stdout.close()
        try:
            asking.stdin.close()
        except OSError:
            pass


# Checking orders


def open_order(signed, box):
    """Return what the order says if it is from the control center, for this box and new."""
    now = time.time()
    try:
        # As in socks4mybox/identity.py: only the key for orders is certified for this
        # purpose, and no other authority counts, such as the system's.
        done = subprocess.run(
            [
                *("openssl", "cms", "-verify", "-inform", "PEM", "-binary"),
                *("-CAfile", str(STATE / "authority.pem"), "-no-CApath", "-no-CAstore"),
                *("-purpose", "smimesign", "-attime", str(int(now + ORDER_SECONDS))),
            ],
            input=signed.encode(),
            capture_output=True,
            timeout=OPENSSL_TIMEOUT,
        )
        order = json.loads(done.stdout) if done.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        raise Refused("The machine could not check the signature.") from None
    except (ValueError, RecursionError):
        order = None
    if not isinstance(order, dict):
        raise Refused("The machine did not accept the signature of this order.")
    if order.get("box") != box:
        raise Refused("This order is for another box.")
    given = order.get("time")
    if type(given) not in (int, float) or not abs(now - given) <= ORDER_SECONDS:
        raise Refused(
            "This order is too old, or the clocks of the box and of the control center are "
            "more than 5 minutes apart."
        )
    last = STATE / "last"
    try:
        if last.exists() and given <= float(last.read_text()):
            raise Refused("This order came twice, or after a newer one.")
        # Before it is carried out: better never than twice.
        write(last, repr(given))
    except (OSError, ValueError):
        raise Refused("The machine cannot store when the last order came.") from None
    return order


def check_command(command):
    if not isinstance(command, str) or not command.strip():
        raise Refused("There is no command in this order.")
    if _NOT_ALLOWED.search(command):
        raise Refused("A command cannot contain control characters.")
    if len(command.encode()) > LONGEST_COMMAND:
        raise Refused(f"A command can have at most {LONGEST_COMMAND} bytes.")
    return command


# Running commands


class Runner:
    """Runs one command at a time, each as a systemd service of its own.

    So systemd can end it with everything that it started, and it is not in the way of
    this service, Docker or the proxy.
    """

    def __init__(self, joined):
        self._joined = joined  # since which join code; results are for nobody else
        self._results = []  # those that the proxy does not have yet
        self._lock = threading.Lock()  # for the next one
        self._running = None  # the number of the order
        self._stopped = False
        self._ended = threading.Event()
        self._delivering = threading.Lock()

    def clean_up(self):
        """After a restart: end what an earlier run of this left, and say so."""
        end_command()
        for path in (STATE / "results").iterdir():
            if not path.suffix:
                self._results.append(json.loads(path.read_text()))
        running = STATE / "running"
        if running.exists():
            number = int(running.read_text())
            if number not in (came["id"] for came in self._results):
                self.keep({"id": number, **result(_INTERRUPTED)})
            running.unlink()

    def start(self, number, command):
        with self._lock:
            if self._running is not None:
                raise Refused("Another command is still running on this box.")
            self._running, self._stopped = number, False
            self._ended.clear()
        try:
            write(STATE / "running", str(number))
            write(STATE / "command", command + "\n")
        except OSError:
            self._running = None
            raise Refused("The machine cannot store the command.") from None
        # The record that does not depend on the control center. repr keeps it on one line.
        say(f"order {number} runs: {command!r}")
        threading.Thread(target=self._run, args=(number,), daemon=True).start()

    def stop(self):
        with self._lock:
            if self._running is None or self._ended.is_set():
                raise Refused("No command is running on this box.")
        self._stopped = True
        end = time.monotonic() + MOST_STOPPING_SECONDS
        # More than once, as systemd may only just be starting it.
        while not self._ended.wait(0.2):
            if time.monotonic() > end:
                raise Refused("The machine could not stop the command.")
            end_command()

    def _run(self, number):
        try:
            came = self._run_command()
        except Exception as error:  # so that the box can take the next one
            say(f"order {number} failed: {error!r}")
            came = result("The machine could not run this command. See its log.")
        self._ended.set()
        say(f"order {number} ended, exit status {came['exit']}. {came['error']}".rstrip())
        self.keep({"id": number, **came})
        with self._lock:
            for name in ("running", "command"):
                (STATE / name).unlink(missing_ok=True)
            self._running = None
        self.deliver()

    def _run_command(self):
        started = time.monotonic()
        # The text is in a file, as systemd would replace parts such as $HOME in it.
        process = subprocess.Popen(
            [
                *("systemd-run", f"--unit={UNIT}", "--quiet", "--collect", "--wait", "--pipe"),
                *("--service-type=exec", f"--property=RuntimeMaxSec={MOST_SECONDS}"),
                *("--property=TimeoutStopSec=10", "--property=WorkingDirectory=/root"),
                *("--setenv=HOME=/root", "/bin/sh", str(STATE / "command")),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        output, cut = last_of(process)
        status = process.wait()
        if self._stopped:
            return result("It was stopped.", None, output, cut)
        if status and time.monotonic() - started >= MOST_SECONDS:
            minutes = MOST_SECONDS // 60
            return result(f"It was ended after {minutes} minutes.", None, output, cut)
        return result("", status if 0 <= status <= 255 else None, output, cut)

    def keep(self, came):
        came = {"joined": self._joined, **came}
        try:
            write(STATE / "results" / str(came["id"]), json.dumps(came))
        except OSError as error:  # the command may have filled the disk
            say(f"cannot store what came of order {came['id']}: {error}")
        self._results.append(came)

    def deliver(self):
        """Bring the proxy all results. Return whether it has them now."""
        with self._delivering:
            while self._results:
                if ask_proxy("finish", self._results[0]) is None:
                    return False
                came = self._results.pop(0)
                (STATE / "results" / str(came["id"])).unlink(missing_ok=True)
        return True


def result(error, status=None, output="", cut=False):
    return {"error": error, "exit": status, "output": output, "cut": cut}


def end_command():
    subprocess.run(["systemctl", "stop", f"{UNIT}.service"], stderr=subprocess.DEVNULL)


def last_of(process):
    """The last of what it prints until it ends, as text, and whether there was more."""
    kept, cut, ended = b"", False, None
    while True:
        if ended is None and process.poll() is not None:
            ended = time.monotonic()
        # What the command started elsewhere, such as with systemd-run, can still hold the
        # other end, so do not wait for that.
        if not select.select([process.stdout], [], [], 0.2)[0]:
            if ended is not None:
                break
            continue
        more = os.read(process.stdout.fileno(), MOST_OUTPUT)
        if not more or (ended is not None and time.monotonic() - ended > 5):
            break
        kept += more
        cut = cut or len(kept) > MOST_OUTPUT
        kept = kept[-MOST_OUTPUT:]
    process.stdout.close()
    # What is no text gets longer when it is replaced.
    text = kept.decode(errors="replace").encode()
    cut = cut or len(text) > MOST_OUTPUT
    return text[-MOST_OUTPUT:].decode(errors="ignore"), cut


def carry_out(runner, number, signed, box):
    """Return what goes into the report at once, or None if a command runs now."""
    try:
        order = open_order(signed, box)
        action = order.get("action")
        if action == "run_command":
            runner.start(number, check_command(order.get("command")))
            return None
        if action != "stop_command":
            raise Refused("The machine does not know that action.")
        runner.stop()
    except Refused as error:
        say(f"order {number} refused: {error}")
        return {"id": number, "error": str(error)}
    say(f"order {number}: stopped the command")
    return {"id": number, "error": ""}


def serve():
    service = json.loads((STATE / "box.json").read_text())
    runner = Runner(service["joined"])
    runner.clean_up()
    say(f"taking commands for {service['box']}")
    while True:
        # First, so that results cannot pile up while the proxy is away.
        answer = ask_proxy("wait", service) if runner.deliver() else None
        if answer is None:
            time.sleep(TRY_AGAIN_SECONDS)
        elif answer:
            try:
                order = json.loads(answer)
                number, signed = order["id"], str(order["signed"])
                if type(number) is not int or not 0 <= number < 2**53:
                    raise ValueError
            except (ValueError, TypeError, KeyError, RecursionError):
                say("the proxy brought something that is no order")
                time.sleep(TRY_AGAIN_SECONDS)
                continue
            if came := carry_out(runner, number, signed, service["box"]):
                runner.keep(came)


def pin(box, fingerprint):
    """Store which control center to believe. The proxy says it, the fingerprint proves it."""
    answer = ask_proxy("who")
    if not answer:
        sys.exit("The proxy is not running, needs an update, or has not joined a control center.")
    told = json.loads(answer)
    der = ssl.PEM_cert_to_DER_cert(told["authority"])
    if hashlib.sha256(der).hexdigest() != fingerprint:
        sys.exit("The fingerprint is not that of the control center this box has joined.")
    if told["box"] != box:
        sys.exit(f"This is not {box}. Copy the command from the page of this box.")
    for folder in (STATE, STATE / "results"):
        folder.mkdir(mode=0o700, exist_ok=True)
    write(STATE / "authority.pem", ssl.DER_cert_to_PEM_cert(der))
    write(STATE / "box.json", json.dumps({"box": box, "joined": str(told["joined"])}))


if __name__ == "__main__":
    if sys.argv[1:2] == ["pin"]:
        pin(*sys.argv[2:])
    else:
        serve()
