# SOCKS4MyBOX

A SOCKS5 proxy server with an optional web UI. The proxy is written in Python with no other
packages needed, the web UI in React.

- TCP and UDP, over IPv4 and IPv6
- Logins with a username and password, or Kerberos
- A web UI to add users, watch traffic and end connections
- Safe defaults: only this machine can use the proxy, and programs using it cannot
  reach your own network

## Quick start

```sh
git clone https://github.com/elpyxyz/socks4mybox.git
cd socks4mybox
```

Then start it in one of two ways:

| | Docker | Plain Python |
| --- | --- | --- |
| **Command** | `./deploy/install.sh` | `./deploy/run-python.sh` |
| **Needs** | Docker 25+ with Compose | Python 3.12+ |
| **Web UI** | yes | no |
| **Runs** | in the background | until you press Ctrl+C |

The proxy is now at `127.0.0.1:1080`, with no login. Try it:

```sh
curl --proxy socks5h://127.0.0.1:1080 https://example.com
```

With Docker, the web UI is at <http://localhost:8088>. The first start shows its
password and saves it in `.env`.

## Guides

- [Docker](docs/docker.md): settings, access from other machines, HTTPS, updates and
  backups
- [Plain Python](docs/python.md): options, users and Kerberos
- [Control center](docs/control-center.md): have many proxies report to one website
- [Security](docs/security.md): **read this before you let other machines in.** SOCKS5
  encrypts nothing, not even the login.

## What it supports

| Feature | Supported |
| --- | --- |
| TCP (`CONNECT`) | yes |
| UDP (`UDP ASSOCIATE`) | yes, except fragments and after a signed or encrypted Kerberos login |
| Incoming connections (`BIND`) | no |
| Username and password (RFC 1929) | yes |
| GSSAPI (RFC 1961) | Kerberos only, with plain Python |

## Development

Run the tests with `python3 -m unittest`. The Kerberos tests are skipped unless the
`gssapi` package and a Kerberos server are installed (`krb5-kdc`, `krb5-admin-server`
and `krb5-user` on Debian).

The proxy is in `socks4mybox/` and the web UI in `webui/`.

### The web UI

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
| `dashboard/`, `settings/` | the parts of those two pages |
| `components/` | what several pages use, such as buttons, tables and charts |
| `useProxy.ts`, `api.ts` | the calls to the proxy, whose side is `socks4mybox/control.py` |
| `styles/` | the colors and sizes |

Only React itself reaches the browser; the other packages are for building and testing.
Their versions are exact and checked by hash. No package may run its own code while it is
installed, and versions younger than a week are left out (see `webui/.npmrc`).

## License

[MIT](LICENSE)
