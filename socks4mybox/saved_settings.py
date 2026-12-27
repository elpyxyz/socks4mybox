"""The settings and the password changed in the web UI, kept across restarts."""

import asyncio
import dataclasses
import json
import logging

from .database import Database, store
from .passwords import Secret, hash_password
from .server import Socks5Server
from .sessions import Sessions
from .settings import Settings

log = logging.getLogger(__name__)
SETTINGS_CHANGED = {"event": "Settings changed"}  # on the logs page; see logs.py

# Its name in the database, next to those of the proxy's settings.
PASSWORD_SETTING = "ui_password"


class SavedSettings:
    """They replace those the proxy was started with, including ``password``.

    If one it is started with is another one than when it was changed, that is the
    later change, and counts. ``most_connections`` is what there is memory for.
    """

    def __init__(
        self,
        proxy: Socks5Server,
        database: Database,
        sessions: Sessions,
        password: str,
        most_connections: int,
    ) -> None:
        self._proxy = proxy
        self._database = database
        self._sessions = sessions
        self._default_password = password
        self.most_connections = most_connections
        self._started_with = proxy.settings
        self.defaults = self._fitting(proxy.settings)
        self._restore()

    def _fitting(self, settings: Settings) -> Settings:
        """With no more connections than there is memory for."""
        most = min(settings.connections_in_total, self.most_connections)
        return dataclasses.replace(
            settings,
            connections_in_total=most,
            connections_per_user=min(settings.connections_per_user, most),
        )

    def _configure(self, settings: Settings) -> None:
        self._proxy.configure(settings)
        self._sessions.configure(settings.wrong_passwords)

    def _restore(self) -> None:
        saved = self._database.settings()
        outdated = []
        if change := saved.pop(PASSWORD_SETTING, None):
            hashed, instead_of = change
            if Secret(hashed=instead_of).matches(self._default_password.encode()):
                self._sessions.password = Secret(hashed=hashed)
                log.info("using the web UI password set in the web UI", extra=SETTINGS_CHANGED)
            else:
                outdated.append(PASSWORD_SETTING)
        # Not the defaults that fit in the memory: another memory limit is no change
        # of these settings.
        started_with = self._started_with.to_json()
        fitting = self.defaults.to_json()
        changes = {}
        for name, (value, instead_of) in saved.items():
            # Older versions did save the fitting ones.
            if name in fitting and json.loads(instead_of) in (
                started_with[name],
                fitting[name],
            ):
                changes[name] = json.loads(value)
                if name.startswith("connections_"):
                    # There may have been more memory then.
                    changes[name] = min(changes[name], self.most_connections)
            else:
                outdated.append(name)
        try:
            self._configure(self.defaults.changed(changes, self.most_connections))
        except ValueError as error:
            # Such as two limits that no longer go together.
            log.warning(
                "not using the settings made in the web UI: %s", error, extra=SETTINGS_CHANGED
            )
            self._configure(self.defaults)
            outdated += changes
        else:
            if changes:
                log.info(
                    "using settings made in the web UI: %s",
                    ", ".join(changes),
                    extra=SETTINGS_CHANGED,
                )
        if outdated:
            log.info(
                "changed outside the web UI since: %s",
                ", ".join(outdated),
                extra=SETTINGS_CHANGED,
            )
            self._database.save_settings(dict.fromkeys(outdated))

    async def change(self, data: dict) -> None:
        """Change the settings in ``data`` and leave the others.

        Raises ValueError if one is wrong, or NotSavedError.
        """
        if data.get("udp_address") == "":
            # In Docker, the proxy's own guess would be wrong.
            data = {**data, "udp_address": self.defaults.udp_address or ""}
        settings = self._proxy.settings.changed(data, self.most_connections)
        before = self._proxy.settings.to_json()
        defaults = self.defaults.to_json()
        started_with = self._started_with.to_json()
        await store(
            self._database.save_settings,
            {
                name: None
                if value == defaults[name]
                else (json.dumps(value), json.dumps(started_with[name]))
                for name, value in settings.to_json().items()
                # What is saved can be more than there is memory for now.
                if value != before[name]
            },
        )
        self._configure(settings)
        for name, value in settings.to_json().items():
            if value != before[name]:
                log.info(
                    "web UI: changed %s from %r to %r",
                    *(name, before[name], value),
                    extra=SETTINGS_CHANGED,
                )

    async def change_password(self, new: str) -> None:
        """Takes a checked one. Raises NotSavedError."""
        hashed, instead_of = await asyncio.gather(
            asyncio.to_thread(hash_password, new),
            asyncio.to_thread(hash_password, self._default_password),
        )
        await store(
            self._database.save_settings, {PASSWORD_SETTING: (hashed, instead_of)}
        )
        self._sessions.password = Secret(password=new)
        log.info("web UI: password changed", extra=SETTINGS_CHANGED)
