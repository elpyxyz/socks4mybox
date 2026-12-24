"""A throwaway Kerberos realm on loopback, for the GSSAPI tests."""

import os
import shutil
import socket
import subprocess
import tempfile
import time

REALM = "SOCKS.TEST"
SERVICE = f"socks/localhost@{REALM}"
PASSWORD = "s3cret"

# Debian and Ubuntu keep the server's tools in sbin, off most users' PATH.
_PATH = os.pathsep.join([os.environ.get("PATH", ""), "/usr/sbin", "/usr/local/sbin"])
_TOOLS = ("krb5kdc", "kdb5_util", "kadmin.local", "kinit")
AVAILABLE = all(shutil.which(tool, path=_PATH) for tool in _TOOLS)


class Realm:
    """A running KDC, a keytab for SERVICE, and a ticket cache per user."""

    def __init__(self, *users):
        self.folder = tempfile.mkdtemp(prefix="socks4mybox-krb5-")
        self._kdc = None
        try:
            self._start(users)
        except BaseException:
            self.close()
            raise

    def path(self, name):
        return os.path.join(self.folder, name)

    @property
    def keytab(self):
        return self.path("socks.keytab")

    def cache(self, user):
        return "FILE:" + self.path(f"{user}.ccache")

    def _start(self, users):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        with open(self.path("krb5.conf"), "w") as file:
            file.write(
                f"[libdefaults]\n default_realm = {REALM}\n dns_lookup_kdc = false\n"
                " dns_lookup_realm = false\n rdns = false\n"
                " dns_canonicalize_hostname = false\n"
                # Or "localhost" gets the DNS search domain of the machine appended.
                ' qualify_shortname = ""\n'
                f"[realms]\n {REALM} = {{\n  kdc = 127.0.0.1:{port}\n }}\n"
                f"[domain_realm]\n localhost = {REALM}\n"
            )
        with open(self.path("kdc.conf"), "w") as file:
            file.write(
                f"[realms]\n {REALM} = {{\n  database_name = {self.path('db')}\n"
                f"  key_stash_file = {self.path('stash')}\n"
                f"  kdc_listen = 127.0.0.1:{port}\n"
                f"  kdc_tcp_listen = 127.0.0.1:{port}\n }}\n"
                f"[logging]\n kdc = FILE:{self.path('kdc.log')}\n"
            )
        self.environment = {
            "KRB5_CONFIG": self.path("krb5.conf"),
            "KRB5_KDC_PROFILE": self.path("kdc.conf"),
            "KRB5RCACHENAME": "dfl:" + self.path("rcache"),
        }
        self._run("kdb5_util", "create", "-s", "-W", "-P", "master", "-r", REALM)
        self._run("kadmin.local", "addprinc", "-randkey", SERVICE)
        self._run("kadmin.local", "ktadd", "-k", self.keytab, SERVICE)
        for user in users:
            self._run("kadmin.local", "addprinc", "-pw", PASSWORD, user)
        self._kdc = subprocess.Popen(
            [shutil.which("krb5kdc", path=_PATH), "-n"],
            env=os.environ | self.environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._wait_for(port)
        for user in users:
            self._run("kinit", "-c", self.cache(user), user, input=PASSWORD + "\n")

    def _run(self, tool, *arguments, input=None):
        subprocess.run(
            [shutil.which(tool, path=_PATH), *arguments],
            env=os.environ | self.environment,
            input=input,
            text=True,
            check=True,
            capture_output=True,
            timeout=30,
        )

    def _wait_for(self, port):
        deadline = time.monotonic() + 10
        while True:
            try:
                socket.create_connection(("127.0.0.1", port), 1).close()
                return
            except OSError:
                if time.monotonic() > deadline or self._kdc.poll() is not None:
                    raise
                time.sleep(0.02)

    def close(self):
        if self._kdc:
            self._kdc.terminate()
            self._kdc.wait()
        shutil.rmtree(self.folder)
