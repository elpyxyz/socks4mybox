# SOCKS4MyBOX

**A SOCKS5 proxy with a web UI.** Other programs send their internet traffic through the machine that it
runs on, and you see who uses it and how much.

- **TCP and UDP,** over IPv4 and IPv6, with a username and password or Kerberos
- **A web UI** to add users, watch traffic, end connections and change settings
- **Safe defaults:** only this machine can use the proxy, and programs that use it cannot reach your own
  network
- **Many proxies?** [SOCKS4MyBOXES](https://github.com/elpyxyz/socks4myboxes) shows all of them on one
  page. A proxy reports to it only if you join it.

This is an alpha version: it works and is tested, but settings and formats may still change.

## Install

On a Linux machine:

```sh
git clone https://github.com/elpyxyz/socks4mybox.git
cd socks4mybox
sudo ./deploy/install.sh
```

This installs Docker too, if it is missing, and shows the web UI's password. It is also in `.env`. If
your user may use Docker already, leave out `sudo`.

The proxy is now at `127.0.0.1:1080`, with no login, and the web UI at <http://localhost:8088>. Try the
proxy:

```sh
curl --proxy socks5h://127.0.0.1:1080 https://example.com
```

**Without Docker,** `./deploy/run-python.sh` starts only the proxy, with no web UI, until you press Ctrl+C.
It needs Python 3.12 or later and [nothing else](docs/python.md).

**Before you let other machines in,** read [Security](docs/security.md): SOCKS5 encrypts nothing, not even
the login. Then [open it to them](docs/docker.md#let-other-machines-use-the-proxy).

## Look after it

Run these in the folder `socks4mybox`, with `sudo` in front if you installed it that way:

| To | Run |
| --- | --- |
| update it | `./deploy/update.sh` |
| go back to the version before | `./deploy/rollback.sh` |
| stop it, and start it again | `./deploy/stop.sh` and `./deploy/run.sh` |

It also installs new releases by itself, every night. To
[switch that off](docs/docker.md#update-by-itself), run `sudo ./deploy/auto-update.sh off`.

## Guides

| Guide | What is in it |
| --- | --- |
| [Docker](docs/docker.md) | the web UI, all settings, access from other machines, HTTPS, updates and backups |
| [Plain Python](docs/python.md) | options, users and Kerberos |
| [Control center](docs/control-center.md) | have many proxies report to one website, and what they send |
| [Security](docs/security.md) | what is protected, what is not, and what to watch out for |
| [Development](docs/development.md) | how the parts fit together, and how to work on them |

## What it supports

| Feature | Supported |
| --- | --- |
| TCP (`CONNECT`) | yes |
| UDP (`UDP ASSOCIATE`) | yes, except fragments and after a signed or encrypted Kerberos login |
| Incoming connections (`BIND`) | no |
| Username and password (RFC 1929) | yes |
| GSSAPI (RFC 1961) | Kerberos only, with plain Python |

## License

[MIT](LICENSE)
