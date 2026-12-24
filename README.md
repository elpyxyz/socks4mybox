# SOCKS4MyBOX

A SOCKS5 proxy server with an optional web UI, written from scratch in Python on the
standard library alone.

- TCP and UDP, over IPv4 and IPv6, to addresses and host names
- Username/password logins, and Kerberos if you need it
- A web UI to add users, watch traffic and end connections
- Safe defaults: only programs on the same machine can connect, and they can reach
  the internet but not your own network

## Quick start

Get the code, then choose one of the two ways to run it:

```sh
git clone https://github.com/elpyxyz/socks4mybox.git
cd socks4mybox
```

| | With Docker | With plain Python |
| --- | --- | --- |
| Start it | `./deploy/run-docker.sh` | `./deploy/run-python.sh` |
| Needs | Docker 25 or newer, with Compose | Python 3.12 or newer |
| Web UI, saved traffic and activity | yes | no |
| Runs | in the background, also after a reboot | until you press Ctrl+C |

Either way you get a proxy at `127.0.0.1:1080` that programs on this machine can use
at once, without a login. Try it:

```sh
curl --proxy socks5h://127.0.0.1:1080 https://example.com
```

`socks5h` makes the proxy look up the host name. Plain `socks5` makes curl do it.

## With Docker

The first run of `run-docker.sh` creates `.env` with a random password for the web UI,
and shows it. Open <http://localhost:8088> and log in with it.

Once you add a user there, every program has to log in. If you remove the last user,
programs on this machine need no login again.

### Settings

Change them in `.env`, then run `./deploy/run-docker.sh` again. Those marked with *
can also be changed on the web UI's settings page, without a restart. The later
change counts.

| Setting | Default | |
| --- | --- | --- |
| `UI_PASSWORD` * | random | the web UI's password |
| `UI_DOMAIN` | none | a domain for the web UI, with HTTPS |
| `UI_BIND`, `UI_PORT` | `127.0.0.1`, `8088` | where the web UI listens |
| `SOCKS_BIND`, `SOCKS_PORT` | `127.0.0.1`, `1080` | where the proxy listens |
| `UDP_PORTS` | `20000-20099` | the ports for UDP; each program using it takes one per socket |
| `UDP_ADDRESS` * | same as `SOCKS_BIND` | the IP address programs should send UDP to |
| `PRIVATE_NETWORK` * | `block` | `allow` lets programs reach this machine and its network too |
| `BLOCK_NETWORKS` * | none | more addresses programs cannot reach, separated by commas |

If you forget a password you set in the web UI, put a different `UI_PASSWORD` in `.env`.

### Let other machines use the proxy

1. Add a user in the web UI. Without one, nobody can use a proxy that is open to
   other machines.
2. Set `SOCKS_BIND=0.0.0.0` in `.env` and run `./deploy/run-docker.sh` again.
3. Let `SOCKS_PORT` (TCP) and `UDP_PORTS` (UDP) through the firewall.
4. If the machine or its router has a public IP address, put it in `BLOCK_NETWORKS`.
   Docker hides it from the proxy, so programs could otherwise use it to get behind
   your firewall.

If TCP works from another machine but UDP does not, set `UDP_ADDRESS` to the IP
address it reaches this machine at. Read [Security](#security) first if you open the
proxy to the internet.

### Reach the web UI from elsewhere

Point a domain's DNS at the machine, let ports 80 and 443 through its firewall, set
`UI_DOMAIN=proxy.example.com` in `.env` and run `./deploy/run-docker.sh` again. The web
UI is then at `https://proxy.example.com`, with a certificate that renews itself.
Anyone can open its login page, so keep the password long. The domain is for the web
UI only, not for the proxy.

### Update, back up, remove

To update, run `git pull` and then `./deploy/run-docker.sh`. It keeps `.env` and all
data.

Users, settings, the latest 100 activities and one year of traffic per user are in one
SQLite file. To back it up while the proxy runs:

```sh
docker compose exec proxy python -c "import sqlite3; sqlite3.connect('/data/socks4mybox.db').execute(\"VACUUM INTO '/data/backup.db'\")"
docker compose cp proxy:/data/backup.db . && docker compose exec proxy rm /data/backup.db
```

`docker compose down` stops everything and keeps the data. `docker compose down -v`
deletes the data too.

## With plain Python

`run-python.sh` passes its options on to the proxy. `./deploy/run-python.sh --help`
lists them all.

To require logins, put one `username:password` per line in `users.txt`, next to this
README. The script uses that file if it is there. With it, you can also let other
machines in:

```sh
chmod 600 users.txt
./deploy/run-python.sh --host 0.0.0.0 --udp-ports 20000-20099
```

Without logins, the proxy refuses to listen beyond this machine. Behind a router, add
its public IP address with `--block-networks`, and with `--udp-address` if programs
connect from outside.

### Kerberos logins

For networks that already run Kerberos, such as Active Directory. This needs the MIT
Kerberos library and its headers (`libkrb5-dev` on Debian), one Python package, and a
keytab with the proxy's key, usually for `socks/<its host name>`:

```sh
pip install '.[gssapi]'
./deploy/run-python.sh --host 0.0.0.0 --gssapi-keytab socks.keytab
```

Anyone who can get a ticket for that service may log in. To name who may, add
`--gssapi-principal alice@EXAMPLE.COM`, once per person. Clients that neither sign nor
encrypt their traffic also need `--gssapi-allow-unprotected`. The Kerberos login of
curl itself is broken in at least 8.5.0 and 8.18.0, which Ubuntu 24.04 and 26.04 ship.

## Security

- **SOCKS5 encrypts nothing, not even the login.** Across a network you do not trust,
  use the proxy through a VPN or an SSH tunnel.
- **The web UI is plain HTTP without `UI_DOMAIN`.** Do not open `UI_BIND` on a network
  you do not trust.
- **Docker bypasses host firewalls** such as `ufw` for the ports it publishes. Before
  version 28, it also let other machines on the same local network reach ports that
  are only open on `127.0.0.1`. With an older one, add a user.
- **Use long random passwords,** such as those the web UI suggests. After 10 wrong
  passwords in a minute from one address, that user is blocked from there for up to a
  minute. With 16 or more characters it takes 100, so it is harder for others to lock
  you out.
- **UDP carries no login.** The proxy tells your program from others by its address,
  so do not open `UDP_PORTS` to people who share an address with you.

A user can have 500 connections open and all users together 750; the settings page can
change both. Each container may use up to 512 MB of memory.

## What it supports

| Feature | Status |
| --- | --- |
| `CONNECT` (TCP) | yes |
| `UDP ASSOCIATE` | yes, except fragments and after a signed or encrypted Kerberos login |
| `BIND` | no |
| IPv4, IPv6 and host name targets | yes |
| No login, username/password (RFC 1929) | yes |
| GSSAPI (RFC 1961) | optional, Kerberos only |

## Development

```sh
python3 -m unittest
```

The Kerberos tests are skipped unless the `gssapi` package and a Kerberos server
(`krb5-kdc`, `krb5-admin-server` and `krb5-user` on Debian) are installed.

The proxy is in `socks4mybox/` and the web UI in `webui/`. With Docker, Caddy takes the
web UI's visitors and passes them to nginx, which serves the page and passes `/api/` to
the proxy.

## License

[MIT](LICENSE)
