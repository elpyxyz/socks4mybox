# SOCKS4MyBOX

A SOCKS5 proxy server with an optional web UI. The proxy is written in Python with no other
packages needed, the web UI in React.

- TCP and UDP, over IPv4 and IPv6
- Logins with a username and password, or Kerberos
- A web UI to add users, watch traffic, end connections and change settings
- Scripts to install, update and go back to the version before
- Can report to a control center, a separate website for many proxies; off by default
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

On a fresh Linux machine, `sudo ./deploy/setup.sh` first installs Docker and
[what else is missing](docs/docker.md#a-fresh-machine).

The proxy is now at `127.0.0.1:1080`, with no login. Try it:

```sh
curl --proxy socks5h://127.0.0.1:1080 https://example.com
```

With Docker, the web UI is at <http://localhost:8088>. The first start shows its
password and saves it in `.env`. It also has the machine install new releases by itself, every
night, unless you add `--without-auto-update`. `./deploy/update.sh` gets the newest version now,
and `./deploy/rollback.sh` goes back if you do not like it.

## Guides

- [Docker](docs/docker.md): the web UI, settings, access from other machines, HTTPS,
  updates and backups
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

The proxy is in `socks4mybox/`, the web UI in `webui/` and the scripts in `deploy/`. Run
the tests with `python3 -m unittest`. [Development](docs/development.md) shows how the parts
fit together, and how to work on the web UI.

## License

[MIT](LICENSE)
