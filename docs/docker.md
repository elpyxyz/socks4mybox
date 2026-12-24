# Run it with Docker

```sh
./deploy/run-docker.sh
```

The first run creates `.env` with a random password for the web UI, and shows it. Open
<http://localhost:8088> and log in with it. The proxy starts again by itself after a
reboot.

Once you add a user in the web UI, every program has to log in. If you remove the last
user, programs on this machine need no login again.

## Settings

Change them in `.env`, then run `./deploy/run-docker.sh` again.

| Setting | Default | What it does |
| --- | --- | --- |
| `UI_PASSWORD` * | random | the web UI's password |
| `UI_DOMAIN` | none | a domain for the web UI, with HTTPS |
| `UI_BIND`, `UI_PORT` | `127.0.0.1`, `8088` | where the web UI listens |
| `SOCKS_BIND`, `SOCKS_PORT` | `127.0.0.1`, `1080` | where the proxy listens |
| `UDP_PORTS` | `20000-20099` | the ports for UDP; each program using it takes one per socket |
| `UDP_ADDRESS` * | same as `SOCKS_BIND` | the IP address programs should send UDP to |
| `PRIVATE_NETWORK` * | `block` | `allow` lets programs reach this machine and its network too |
| `BLOCK_NETWORKS` * | none | more addresses programs cannot reach, separated by commas |

\* You can also change these on the web UI's settings page, without a restart. The later
change counts.

If you forget a password you set in the web UI, put a different `UI_PASSWORD` in `.env`
and run the script again.

## Let other machines use the proxy

Read [Security](security.md) first.

1. Add a user in the web UI. Without one, nobody can use a proxy that is open to other
   machines.
2. Set `SOCKS_BIND=0.0.0.0` in `.env` and run `./deploy/run-docker.sh` again.
3. Let `SOCKS_PORT` (TCP) and `UDP_PORTS` (UDP) through the firewall.
4. If the machine or its router has a public IP address, put it in `BLOCK_NETWORKS`.
   Docker hides it from the proxy, so programs could otherwise use it to get behind your
   firewall.

If TCP works from another machine but UDP does not, set `UDP_ADDRESS` to the IP address
that machine uses to reach this one.

## Open the web UI from elsewhere

1. Point a domain's DNS at this machine.
2. Let ports 80 and 443 through the firewall.
3. Set `UI_DOMAIN=proxy.example.com` in `.env` and run `./deploy/run-docker.sh` again.

The web UI is then at `https://proxy.example.com`, with a certificate that renews
itself. Anyone can open its login page, so keep the password long. The domain is for the
web UI only, not for the proxy.

## Update

```sh
git pull
./deploy/run-docker.sh
```

This keeps `.env` and all data.

## Back up

Users, settings, the latest 100 activities and one year of traffic per user are in one
SQLite file. To copy it to `backup.db` while the proxy runs:

```sh
docker compose exec proxy python -c "import sqlite3; sqlite3.connect('/data/socks4mybox.db').execute(\"VACUUM INTO '/data/backup.db'\")"
docker compose cp proxy:/data/backup.db . && docker compose exec proxy rm /data/backup.db
```

## Stop or remove

- `docker compose down` stops everything and keeps the data.
- `docker compose down -v` deletes the data too.
