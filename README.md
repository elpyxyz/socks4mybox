# socks4mybox

Implementation of SOCKS5 proxy server to be used by various clients.

It is written from scratch in Python, on the standard library alone, and needs
Python 3.12 or newer. Only the optional Kerberos login needs another package.

## Run it with Docker Compose

This starts the proxy and a web UI where you add users, watch traffic and end
connections.

```sh
./deploy/install-docker.sh
```

It needs Docker with Compose. The first run creates `.env` with a random password
for the web UI and shows it. Run it again after an update: it keeps `.env` and all
data, and rebuilds and restarts what has changed. To do the same by hand, copy
`.env.example` to `.env`, set `UI_PASSWORD` in it and run
`docker compose up -d --build`.

Open <http://localhost:8088>, log in with that password and add a user. Until
there is one, nobody can use the proxy. The page then shows how to connect.

Both ports are open to this machine only. `.env` can change that, and the ports.
Those marked with * can also be changed on the web UI's settings page:

| Setting | Default | |
| --- | --- | --- |
| `UI_PASSWORD` * | none, required | the web UI's password |
| `UI_DOMAIN` | none | a domain for the web UI, with HTTPS (below) |
| `SOCKS_BIND`, `SOCKS_PORT` | `127.0.0.1`, `1080` | where the proxy listens |
| `UDP_PORTS` | `20000-20099` | where it takes UDP (below) |
| `UDP_ADDRESS` * | same as `SOCKS_BIND` | where programs should send UDP (below) |
| `PRIVATE_NETWORK` * | `block` | `allow` lets programs reach your own network too |
| `BLOCK_NETWORKS` * | none | more addresses programs cannot reach, such as your own public one (below) |
| `UI_BIND`, `UI_PORT` | `127.0.0.1`, `8088` | where the web UI listens |

### Change settings in the web UI

The settings page changes the ones marked above, and how many connections users can
have, without a restart. It keeps them in the database and never writes to `.env`.

- The later change counts. A setting made in the web UI replaces the one in `.env`,
  also after a restart, until you change that same setting in `.env` and run
  `docker compose up -d`.
- That is also the way back in if you forget a password set in the web UI: put a
  different `UI_PASSWORD` in `.env`.
- Open connections stay open. End them on the dashboard if they should not.
- The page only shows the addresses, ports and domain. Docker sets those up when it
  starts the containers, and the proxy has no access to Docker, on purpose: whoever
  controls Docker controls the machine.

### Use the web UI from elsewhere

Point a domain's DNS at the machine, let ports 80 and 443 through its firewall,
and set the domain in `.env`:

```sh
UI_DOMAIN=proxy.example.com
```

Run `docker compose up -d` again. Caddy gets an HTTPS certificate by itself, and
the web UI is at `https://proxy.example.com`. Anyone can then open the login
page, so use a long `UI_PASSWORD`. <http://localhost:8088> keeps working on the
machine itself.

This covers the web UI only. SOCKS5 is not HTTP, so Caddy does not carry it: the
proxy stays on its own ports, unencrypted, and open to this machine only until
you change `SOCKS_BIND`.

### UDP, for games, calls and streaming

Programs that support UDP over SOCKS5 can use it without extra settings on this
machine. Many programs with a SOCKS5 setting only send TCP through it; for those,
a tool that sends all of a machine's traffic through a SOCKS5 proxy can help.

- A program takes one port of `UDP_PORTS` for each UDP socket it opens through
  the proxy. When all are taken, further requests fail. Docker starts a small
  process per published port, so make the range larger only if you need to.
- To use it from other machines, set `SOCKS_BIND` and open both `SOCKS_PORT`
  (TCP) and `UDP_PORTS` (UDP) in the firewall.
- With `SOCKS_BIND=0.0.0.0` the proxy tells programs to send UDP to `0.0.0.0`,
  which most take to mean the proxy's address. If one connects but gets no UDP
  through, set `UDP_ADDRESS` to the IP address it reaches this machine at.
- The proxy handles about 10,000 datagrams a second, or 100 Mbit/s, before it
  starts to lose some. That is far more than a game or a call needs.

### Good to know

- Without a domain the web UI speaks plain HTTP, so do not open `UI_BIND` on a
  network you do not trust.
- Ports that Docker publishes usually bypass host firewalls such as `ufw`.
- A restart logs you out of the web UI and starts the numbers at its top over.
- Docker may show its own gateway address instead of a client's real one.
- Programs can reach the internet through the proxy, but not this machine or other
  devices on your network. `PRIVATE_NETWORK=allow` changes that. Even then
  `localhost` is the container: for a service on the host, use the host's own
  address.
- If the machine or your router has a public IP address, set `BLOCK_NETWORKS` to
  it, such as `203.0.113.7` or `203.0.113.7,2001:db8:1::/48`. Otherwise programs
  can use it to get behind your firewall, because Docker hides that address from
  the proxy. If you have set it as `UDP_ADDRESS`, that is enough.

### What it remembers

The proxy keeps its data in one SQLite database file, `socks4mybox.db` in the
`data` volume. SQLite is part of Python, so there is no database server to run.

| What | How long |
| --- | --- |
| Users | until you remove them |
| Settings changed in the web UI | until you change them back, or in `.env` |
| Recent activity, with who connected where | the latest 100 entries |
| Traffic per user and day | one year, also for removed users |

- Passwords are stored as scrypt hashes, so the file does not reveal them. If
  someone forgets theirs, set a new one.
- Traffic and activity are saved every 10 seconds and when the proxy stops, so a
  crash or power cut can lose the last 10 seconds. Users are saved at once.
- `docker compose down -v` deletes everything, `docker compose down` does not.

To make a backup while the proxy runs:

```sh
docker compose exec proxy python -c "import sqlite3; sqlite3.connect('/data/socks4mybox.db').execute(\"VACUUM INTO '/data/backup.db'\")"
docker compose cp proxy:/data/backup.db . && docker compose exec proxy rm /data/backup.db
```

**If you used a version without the database**, your users move over by themselves
at the first start, with the same passwords. The old file stays, with the passwords
in plain text. Once your logins work, delete it:

```sh
docker compose exec proxy rm /data/users.txt
```

The colors are all in `webui/public/palette.css`, except the two in the logo,
`webui/public/icon.svg`.

### Limits

| What | Limit |
| --- | --- |
| Wrong passwords for one user from one address | 10 a minute, or 100 for long ones (below), then that user is blocked from there for up to a minute |
| Wrong passwords for the web UI from one visitor | the same, and ten times as many from all visitors together; a browser that has logged in before is counted separately until the proxy restarts |
| Connections per user, and of all users together | 500 and 750; the settings page can change both, up to 750 |
| Time a finished connection waits for a program that stopped reading | 1 minute |
| UDP ports per user | half of `UDP_PORTS` |
| Clients that have not logged in yet | 200 from one address, 1,000 in total; beyond that the oldest is dropped |
| Addresses tried for one host name | 8, of which 3 at once |
| Memory and logs per container | 512 MB and 30 MB |

Someone at your address can lock you out on purpose by trying wrong passwords. Long
ones, with 16 or more characters and at least 10 different ones, are counted
separately and may be tried ten times as often, which makes that harder. So use long
random passwords, such as those the web UI suggests, also for `UI_PASSWORD`.

UDP itself carries no login, so someone at the same address as your program could
pose as it. If the program announces the port it sends from, that port gets the
session. Otherwise the first sender does, except anyone who has just tried UDP ports
that were not given out: the proxy ignores those for a minute. If it still cannot
tell the program from someone else, it ends the session. A program that was quiet for
long may have to reconnect.

This makes such attacks hard, not impossible. If other people share your address, as
behind some routers, do not open `UDP_PORTS` to them.

### How it fits together

`caddy` takes the visitors and handles HTTPS. Behind it, `webui` is nginx: it
serves the page and passes `/api/` to `proxy`. Both steps go over a Unix socket in
a shared volume rather than a port, because clients of the proxy can reach any port
the proxy can, and others on the machine could connect to one as well.

## Run it without Docker

```sh
./deploy/run-python.sh
```

This needs only Python 3.12 or newer, and runs the proxy until you press Ctrl+C. It
has no web UI and remembers nothing. It listens on `127.0.0.1:1080`, for programs on
the same machine only. Try it:

```sh
curl --proxy socks5h://127.0.0.1:1080 https://example.com
```

`socks5h` makes the proxy look up the host name. Plain `socks5` makes curl do it.

### Serve other machines

Put one `username:password` per line in `users.txt` next to this README, and keep
that file private. The script uses it if it is there:

```sh
chmod 600 users.txt
./deploy/run-python.sh --host 0.0.0.0
```

Without a users file the proxy refuses to listen beyond the local machine,
because anyone who found it could use it. `--allow-anonymous` overrides that.

Two things to know before you expose it:

- SOCKS5 does not encrypt anything, including the login. Across a network you do
  not trust, run it through a VPN or an SSH tunnel.
- Clients can reach the internet only. With `--private-network allow` they can
  also reach services on the machine's own `localhost` and private network.
- Public addresses of the machine are blocked too, and on Linux those of the
  networks it is in. Behind a router, add the router's public address and any other
  networks of yours with `--block-networks 203.0.113.7,2001:db8:1::/48`.

For UDP the proxy also listens on a free port for each program that asks for it.
Behind a firewall or NAT, fix them with `--udp-ports 20000-20099`, and behind a
NAT add `--udp-address` with the public IP address. A fixed range also lets the proxy
notice who tries ports they were not given.

The database belongs to the web UI: without `--control-socket` the proxy uses the
users file as it is, and remembers nothing.

The script passes its options on to `python3 -m socks4mybox`, which you can also run
yourself. Add `--help` to see them all.

### Kerberos logins (GSSAPI)

This is for networks that already run Kerberos, such as Active Directory. It is
off unless you give the proxy a keytab, and it is not in the Docker image. It
needs the MIT Kerberos library and its headers (`libkrb5-dev` on Debian) and one
Python package:

```sh
pip install '.[gssapi]'
python3 -m socks4mybox --host 0.0.0.0 --gssapi-keytab socks.keytab
```

The keytab holds the proxy's own key, usually for `socks/<its host name>`. Anyone
who can get a ticket for that service may log in, which includes users of realms
yours trusts. To name who may, add `--gssapi-principal alice@EXAMPLE.COM`, once
per person. With `--users-file` as well, clients can use either kind of login.

After the login everything between client and proxy is signed, and also encrypted
if the client asks for it. Some clients ask for neither, which RFC 1961 does not
provide for, and are refused. curl is one, and needs
`--gssapi-allow-unprotected`:

```sh
curl --socks5-gssapi --socks5-gssapi-service socks \
  --proxy socks5h://proxy.example.com:1080 https://example.com
```

curl 8.5.0, which Ubuntu 24.04 ships, has a bug that makes this fail on its side.

## What it supports

| Feature | Status |
| --- | --- |
| `CONNECT` (TCP) | yes |
| `UDP ASSOCIATE` | yes, except fragments, which RFC 1928 makes optional |
| `UDP ASSOCIATE` after a signed or encrypted GSSAPI login | no, answered with "command not supported" |
| IPv4, IPv6 and host name targets | yes |
| No authentication, username/password (RFC 1929) | yes |
| `BIND` | no, answered with "command not supported" |
| GSSAPI authentication (RFC 1961) | optional, Kerberos only |

RFC 1928 requires servers to support GSSAPI, so the proxy meets that point only
with Kerberos logins set up.

## Run the tests

```sh
python3 -m unittest
```

The Kerberos tests start a throwaway Kerberos server. They are skipped unless the
`gssapi` package and that server (`krb5-kdc`, `krb5-admin-server` and `krb5-user`
on Debian) are installed.
