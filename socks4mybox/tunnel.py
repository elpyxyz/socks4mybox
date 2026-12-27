"""The container with this box's end of the WireGuard network. See wireguard.py.

It runs as root, but only with the right to change its own network, which nothing else is
in. Nobody can connect to it but the proxy, through a Unix socket, and all it does is pass
on what comes from there to the control center. That is encrypted already.
"""

import asyncio
import contextlib
import json
import logging
import os
import subprocess
from pathlib import Path

from .identity import replace_file
from .wireguard import PUBLIC_KEY, READABLE, SOCKET, WAY, Way

log = logging.getLogger(__name__)

INTERFACE = "wg0"
COMMAND_SECONDS = 10
CONNECT_SECONDS = 20
CHUNK = 64 * 1024


class Tunnel:
    def __init__(self, keys: str | os.PathLike, shared: str | os.PathLike) -> None:
        """``keys`` is for the private key, and ``shared`` is the folder with the proxy."""
        self._key_file = Path(keys) / "private.key"
        self._shared = Path(shared)
        self._way: Way | None = None  # the one that is set up
        self._setting_up = asyncio.Lock()

    async def start(self) -> asyncio.Server:
        if not self._key_file.exists():
            replace_file(self._key_file, _run("wg", "genkey"))
        public_key = _run("wg", "pubkey", given=self._key_file.read_text())
        # The proxy runs as another user. The folder keeps everybody else out.
        before = os.umask(0)
        try:
            server = await asyncio.start_unix_server(self._pass_on, self._shared / SOCKET)
        finally:
            os.umask(before)
        # Last, as the proxy waits for this.
        replace_file(self._shared / PUBLIC_KEY, public_key, READABLE)
        return server

    async def _pass_on(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        with contextlib.closing(writer):
            try:
                way = Way.parse(json.loads((self._shared / WAY).read_text()))
                async with self._setting_up:
                    await asyncio.to_thread(self._set_up, way)
                center_reader, center_writer = await self._connect(way)
            except TimeoutError:
                log.warning("the control center does not answer through WireGuard")
                return
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                log.warning("no way to the control center: %s", error)
                return
            with contextlib.closing(center_writer):
                copying = {
                    asyncio.create_task(_copy(reader, center_writer)),
                    asyncio.create_task(_copy(center_reader, writer)),
                }
                # The proxy hangs up once it has its answer, and the control center once it
                # has sent it.
                _, rest = await asyncio.wait(
                    copying, return_when=asyncio.FIRST_COMPLETED
                )
                for task in rest:
                    task.cancel()

    async def _connect(
        self, way: Way
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        async with asyncio.timeout(CONNECT_SECONDS):
            # From this address, which only the tunnel has, so never past it.
            return await asyncio.open_connection(
                way.center_address, way.center_port, local_addr=(way.address, 0)
            )

    def _set_up(self, way: Way) -> None:
        """Lead to this control center, and to nothing else."""
        if way == self._way:
            # Its name can have another address by now. A connection that works stays.
            try:
                self._set_peer(way)
            except (ValueError, subprocess.SubprocessError) as error:
                log.warning("still using the last address of the control center: %s", error)
            return
        self._way = None
        if os.path.exists(f"/sys/class/net/{INTERFACE}"):
            _run("ip", "link", "delete", INTERFACE)
        _run("ip", "link", "add", INTERFACE, "type", "wireguard")
        self._set_peer(way)
        _run("ip", "address", "add", f"{way.address}/32", "dev", INTERFACE)
        _run("ip", "link", "set", INTERFACE, "up")
        _run("ip", "route", "add", f"{way.center_address}/32", "dev", INTERFACE)
        self._way = way
        log.info("leading to %s through WireGuard", way.center_endpoint)

    def _set_peer(self, way: Way) -> None:
        given = (
            f"[Interface]\nPrivateKey = {self._key_file.read_text().strip()}\n"
            f"[Peer]\nPublicKey = {way.center_key}\nEndpoint = {way.center_endpoint}\n"
            f"AllowedIPs = {way.center_address}/32\n"
        )
        _run("wg", "syncconf", INTERFACE, "/dev/stdin", given=given)


async def _copy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    with contextlib.suppress(OSError):
        while chunk := await reader.read(CHUNK):
            writer.write(chunk)
            await writer.drain()


def _run(*command: str, given: str = "") -> str:
    """Return what it prints, or raise ValueError with what it complains about."""
    done = subprocess.run(
        command,
        input=given,
        capture_output=True,
        text=True,
        timeout=COMMAND_SECONDS,
        # It would try for longer than that to find the address of a name.
        env=os.environ | {"WG_ENDPOINT_RESOLUTION_RETRIES": "1"},
    )
    if done.returncode:
        raise ValueError(f"{' '.join(command)}: {done.stderr.strip()}")
    return done.stdout


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    async with await Tunnel("/tunnel", "/run/tunnel").start() as server:
        log.info("ready, for when this box joins a control center")
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
