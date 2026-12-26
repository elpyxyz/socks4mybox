# Run it with plain Python

```sh
./deploy/run-python.sh
```

Options go to the proxy, such as `--port 1081`. To list them all, run
`./deploy/run-python.sh --help`.

To update, press Ctrl+C, run `git pull` and start it again.

## Users

To require a login, make a file called `users.txt` in the main folder of the code, with
one `username:password` per line, and let only yourself read it. The proxy warns you of
passwords with fewer than 12 characters:

```sh
chmod 600 users.txt
```

The script uses the file if it is there. Every program then needs a login. While the
proxy listens on this machine only, `--anonymous local` lets programs in without one too.
After changing the file, start the proxy again.

## Let other machines use the proxy

Read [Security](security.md) first. Then add users as above, let the ports through the
firewall (1080 for TCP, the others for UDP), and run:

```sh
./deploy/run-python.sh --host 0.0.0.0 --udp-ports 20000-20099
```

Without logins, the proxy refuses to listen beyond this machine. `--allow-anonymous` turns
that off and makes it an open proxy: whoever finds it can use your internet connection.

Behind a router, add its public IP address with `--block-networks`. If programs connect
from outside, add it with `--udp-address` too.

## Report to a control center

See [Control center](control-center.md#connect-a-box). It needs the `openssl` command, version 3 or later.

## Kerberos logins

For networks that already run Kerberos, such as Active Directory. You need:

- the MIT Kerberos library and its headers (`libkrb5-dev` on Debian)
- the `gssapi` Python package, which the first command below installs
- a keytab with the proxy's key, usually for `socks/<its host name>`

```sh
pip install '.[gssapi]'
./deploy/run-python.sh --host 0.0.0.0 --gssapi-keytab socks.keytab
```

| Option | What it does |
| --- | --- |
| `--gssapi-principal alice@EXAMPLE.COM` | lets only this person log in; repeat it for more. Without it, anyone who can get a ticket for the proxy may. |
| `--gssapi-allow-unprotected` | also accepts programs that neither sign nor encrypt their traffic |

curl's own Kerberos login is broken in at least 8.5.0 and 8.18.0, which Ubuntu 24.04 and
26.04 ship.
