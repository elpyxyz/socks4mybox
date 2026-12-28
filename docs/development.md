# Development

## How the parts fit together

```mermaid
flowchart LR
    P[Programs] -->|SOCKS5| S
    B[Browser] -->|HTTP or HTTPS| C
    subgraph Docker
        C[caddy<br>serves the web UI] -->|Unix socket| S[proxy<br>Python]
        S --- D[(volume data<br>users, traffic, key)]
        T[tunnel<br>its own network]
        H[helper<br>no network] -->|asks for changes| S
    end
    H -->|Docker's socket| E[Docker and .env]
    S -->|TCP and UDP| I[Internet]
    S -->|Unix socket| T
    T -.->|reports, mutual TLS in WireGuard, if set up| M[Control center]
```

With plain Python there is only the proxy, which then reports to the control center itself. With
Docker it does so only to join.

| In `socks4mybox/` | |
| --- | --- |
| `__main__.py`, `options.py` | starting and stopping, and the command line's options |
| `server.py`, `protocol.py` | the SOCKS5 server and its messages |
| `streams.py`, `records.py` | connecting and copying, and what is counted on the way |
| `udp.py`, `udp_ports.py` | UDP |
| `resolver.py`, `local.py` | looking up names, and keeping programs out of your network |
| `logins.py`, `users.py`, `passwords.py`, `gssapi_login.py` | logins |
| `limits.py`, `settings.py` | limits, and the settings that need no restart |
| `control.py`, `web.py`, `sessions.py` | the web UI's API, reading its requests, and its login |
| `accounts.py`, `saved_settings.py` | changing users and settings |
| `recorder.py`, `database.py` | saving them, the traffic and the logs |
| `export.py`, `public_address.py` | what else the web UI needs |
| `logs.py` | what the logs page shows |
| `restart.py` | changes that need a restart, which `deploy/apply-settings.sh` makes in the helper |
| `agent.py`, `report.py`, `center.py`, `identity.py`, `orders.py` | the [control center](control-center.md): talking to it, what a report says, requests, keys, and what it may change |
| `system.py` | what the control center learns about the machine: operating system, architecture, start |
| `machine.py` | passing commands on to the machine, where `deploy/machine.py` checks and runs them |
| `wireguard.py`, `tunnel.py` | the way there once the box has joined; the second one runs in the tunnel's container |

## Tests

```sh
python3 -m unittest
```

Tests whose tools are missing are skipped:

| Tests | Need |
| --- | --- |
| Kerberos | the `gssapi` package and a Kerberos server (`krb5-kdc`, `krb5-admin-server` and `krb5-user` on Debian) |
| Control center | the `openssl` command |
| Install script and automatic updates | `git` |

Three more need Docker:

- `./tests/fresh.sh debian:13` has `deploy/install.sh` install what a fresh system is missing, in a
  container. Name any other image to try that.
- `./tests/update.sh` updates and rolls back real installations, next to one that you
  already have.
- `sudo ./tests/wireguard.sh` has a box join a control center, move into WireGuard, and run commands
  from there. It also needs systemd. **Run it
  only on a machine to spare:** it changes `.env` and the running proxy, and at the end
  removes the machine's own tunnel to a control center.

GitHub runs all of these for every pull request. It also checks the types with `mypy`,
looks for mistakes with `ruff check` and, in the shell scripts, with `shellcheck`, builds
the web UI, and opens a real website through the proxy.

**To release a version,** set it in `socks4mybox/__init__.py`, wait until the tests on the main
branch have passed, and publish a release on GitHub with a new tag such as `v0.5.0-alpha`. Machines
with [automatic updates](docker.md#update-by-itself) install it in the next night. Never move a
tag that is out: they would stop updating.

**The scripts in `deploy/`** that install, start, stop and update are the same files here and in
[socks4myboxes](https://github.com/elpyxyz/socks4myboxes). What differs is in `deploy/project.sh`,
which each has its own of. Change the others in both: GitHub's checks warn if they differ.

To try a control center by hand, run `python3 -m tests.control_center 127.0.0.1 8443`. It
prints a join code, then every report. Each line that you type is an order, such as
`{"action": "disconnect", "connection": 1, "started": 1798223162}`.

## The web UI

It is written in React and TypeScript, styled with Tailwind, and built with Vite. Docker
builds it for you. To work on it you need Node 26 and a running proxy with its web UI:

```sh
cd webui
npm ci
npm run dev      # the web UI, updated as you type; it uses the proxy behind localhost:8088
npm test
npm run build    # checks the types, then builds into dist/
```

| In `webui/src/` | |
| --- | --- |
| `pages/` | one file for each page |
| `overview/`, `connections/`, `settings/`, `user/`, `logs/` | the parts of those five pages |
| `components/` | what several pages use, such as buttons, tables and charts |
| `useProxy.ts`, `api.ts` | the calls to the proxy, whose side is `socks4mybox/control.py` |
| `styles/` | the colors and sizes |

Whatever Python code logs also shows on the logs page. Name the kind of event with
`extra={"event": "Login refused", "user": "alice"}`; leave out the user if it is about none.
Add `"private": True` if the text or the user may hold something that the control center must
not get.

If you change what is on a page, change `webui/public/sitemap.xml` too. The web UI's site
map is drawn from it.

Only React itself reaches the browser; the other packages are for building and testing.
Their versions are exact and checked by hash. No package may run its own code while it is
installed, and versions younger than a week are left out (see `webui/.npmrc`).
