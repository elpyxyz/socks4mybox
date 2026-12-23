# socks4mybox

Implementation of SOCKS5 proxy server to be used by various clients.

It is written from scratch in Python, on the standard library alone, and needs
Python 3.12 or newer.

## Run it with Docker Compose

This starts the proxy and a web UI where you add users, watch traffic and end
connections.

```sh
cp .env.example .env    # then set UI_PASSWORD in it
docker compose up -d --build
```

Open <http://localhost:8088>, log in with that password and add a user. Until
there is one, nobody can use the proxy. The page then shows how to connect.

Both ports are open to this machine only. `.env` can change that, and the ports:

| Setting | Default | |
| --- | --- | --- |
| `UI_PASSWORD` | none, required | the web UI's password |
| `SOCKS_BIND`, `SOCKS_PORT` | `127.0.0.1`, `1080` | where the proxy listens |
| `UI_BIND`, `UI_PORT` | `127.0.0.1`, `8088` | where the web UI listens |

Good to know:

- The web UI speaks plain HTTP. To use it from elsewhere, put a reverse proxy
  with HTTPS or a tunnel in front instead of opening `UI_BIND`.
- Ports that Docker publishes usually bypass host firewalls such as `ufw`.
- Users are kept in the `data` volume, passwords in plain text, in a file only
  the proxy can read. `docker compose down -v` deletes them.
- Traffic numbers and recent activity are kept in memory, so a restart clears
  them and logs you out of the web UI.
- Docker may show its own gateway address instead of a client's real one.
- Inside a container, `localhost` is the container. To reach a service on the
  host through the proxy, use the host's own address.

The colors are all in `webui/public/palette.css`, except the two in the logo,
`webui/public/icon.svg`.

### How it fits together

`webui` is nginx: it serves the page and passes `/api/` to `proxy` over a Unix
socket in a shared volume. A socket rather than a port, and a network of its
own, because clients of the proxy can reach any port the proxy can.

## Run it without Docker

```sh
python3 -m socks4mybox
```

This listens on `127.0.0.1:1080`, for programs on the same machine only. Try it:

```sh
curl --proxy socks5h://127.0.0.1:1080 https://example.com
```

`socks5h` makes the proxy look up the host name. Plain `socks5` makes curl do it.

### Serve other machines

Put one `username:password` per line in a file, keep that file private, and point
the proxy at it:

```sh
chmod 600 users.txt
python3 -m socks4mybox --host 0.0.0.0 --users-file users.txt
```

Without a users file the proxy refuses to listen beyond the local machine,
because anyone who found it could use it. `--allow-anonymous` overrides that.

Two things to know before you expose it:

- SOCKS5 does not encrypt anything, including the login. Across a network you do
  not trust, run it through a VPN or an SSH tunnel.
- Clients can reach whatever the proxy's machine can reach, including services on
  its own `localhost` and private network.

Run `python3 -m socks4mybox --help` for all options.

## What it supports

| Feature | Status |
| --- | --- |
| `CONNECT` (TCP) | yes |
| IPv4, IPv6 and host name targets | yes |
| No authentication, username/password (RFC 1929) | yes |
| `BIND`, `UDP ASSOCIATE` | no, answered with "command not supported" |
| GSSAPI authentication | no |

RFC 1928 lists GSSAPI as mandatory, so this is not a fully conforming server.

## Run the tests

```sh
python3 -m unittest
```
