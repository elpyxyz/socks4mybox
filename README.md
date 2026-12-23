# socks4mybox

Implementation of SOCKS5 proxy server to be used by various clients.

It is written from scratch in Python, on the standard library alone, and needs
Python 3.12 or newer.

## Run it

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
