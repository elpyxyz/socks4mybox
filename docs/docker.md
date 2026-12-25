# Run it with Docker

```sh
./deploy/install.sh
```

This one script does everything. The first run creates `.env` with a random password for
the web UI, and shows it. Open <http://localhost:8088> and log in with it. The proxy
starts again by itself after a reboot. Run the script again to [update](#update) or after
changing `.env`: it keeps your settings, users and data.

It also starts a small helper container, so that the web UI can
[change its domain and memory limit](#change-the-domain-and-memory-from-the-web-ui).

Once you add a user in the web UI, every program has to log in. If you remove the last
user, programs on this machine need no login again.

## Start, stop and restart

| Script in `deploy/` | What it does |
| --- | --- |
| `install.sh` | sets everything up, or updates it: runs `git pull`, builds and starts |
| `build.sh` | builds the images, without touching what is running |
| `run.sh` | starts everything, or restarts what a new build or `.env` changed |
| `restart.sh` | restarts everything, which ends all open connections |
| `stop.sh` | stops everything until you use `run.sh`, and keeps settings and data |

## Settings

Change them in `.env`, then run `./deploy/run.sh`.

| Setting | Default | What it does |
| --- | --- | --- |
| `UI_PASSWORD` * | random | the web UI's password |
| `UI_DOMAIN` ** | none | a domain for the web UI, with HTTPS |
| `UI_BIND`, `UI_PORT` | `127.0.0.1`, `8088` | where the web UI listens |
| `SOCKS_BIND`, `SOCKS_PORT` | `127.0.0.1`, `1080` | where the proxy listens |
| `UDP_PORTS` | `20000-20099` | the ports for UDP; each program using it takes one per socket |
| `UDP_ADDRESS` * | same as `SOCKS_BIND` | the IP address programs should send UDP to |
| `PRIVATE_NETWORK` * | `block` | `allow` lets programs reach this machine and its network too |
| `BLOCK_NETWORKS` * | none | more addresses programs cannot reach, separated by commas |
| `PROXY_MEMORY` ** | `512` | how many MB of memory the proxy may use, 256 to 4096 |
| `RESTART_HELPER` | `1` | `0` does without the helper container described below |

\* You can also change these on the web UI's settings page, without a restart. The later
change counts.

\*\* You can also change these there, with the restart below.

If you forget a password you set in the web UI, put a different `UI_PASSWORD` in `.env`
and run `./deploy/run.sh`.

## Change the domain and memory from the web UI

These need new containers, which only Docker can make. The web UI has no access to
Docker, because that would give it control of the whole machine. A separate container,
the helper, does this instead. It writes `.env`, accepts only a valid domain and memory
limit, and brings the old ones back if the containers do not start. A restart ends all
open connections.

The helper has Docker's socket, so **whoever took over the helper would control the
machine**. That is why it has no network and no open port, and why nothing can send it
commands: it asks the proxy whether there is a change, and checks the answer. It starts
and stops with the other containers. See what it does with `docker compose logs helper`.

To do without the helper, run `./deploy/install.sh --without-helper` once. The settings
page then shows a command that applies each change. To have it back, set
`RESTART_HELPER=1` in `.env` and run `./deploy/run.sh`.

In older versions the helper was a systemd service or a line in your crontab.
`install.sh` removes that. If you installed with `sudo` then, do so once more.

With `sudo`, root runs the scripts and containers from this folder, so whoever can change
its files can become root. `install.sh` warns you if the folder does not belong to root.
To prevent it, run `sudo chown -R root: .` in the folder. `install.sh` runs `git pull` as
the folder's owner.

If the web UI no longer opens at its domain, use <http://localhost:8088> on the machine,
or from elsewhere run `ssh -L 8088:localhost:8088 you@your-machine` first. You can also
empty `UI_DOMAIN` in `.env` and run `./deploy/run.sh`.

## Let other machines use the proxy

Read [Security](security.md) first.

1. Add a user in the web UI. Without one, nobody can use a proxy that is open to other
   machines.
2. Set `SOCKS_BIND=0.0.0.0` in `.env` and run `./deploy/run.sh`.
3. Let `SOCKS_PORT` (TCP) and `UDP_PORTS` (UDP) through the firewall.
4. If the machine or its router has a public IP address, put it in `BLOCK_NETWORKS`.
   Docker hides it from the proxy, so programs could otherwise use it to get behind your
   firewall.

If TCP works from another machine but UDP does not, set `UDP_ADDRESS` to the IP address
that machine uses to reach this one.

## Open the web UI from elsewhere

1. Point a domain's DNS at this machine.
2. Let ports 80 and 443 through the firewall.
3. Set `UI_DOMAIN=proxy.example.com` in `.env` and run `./deploy/run.sh`,
   or set the domain on the settings page as described above.

The web UI is then at `https://proxy.example.com`, with a certificate that renews
itself. Anyone can open its login page, so keep the password long. The domain is for the
web UI only, not for the proxy.

## Update

```sh
./deploy/install.sh
```

This gets the newest version with `git pull`, then builds and starts it. It keeps `.env`
and all data.

If `git pull` fails, the script stops, and the proxy keeps running as it was. This happens
without internet, or when you changed a file that the update changes too. Commit or undo
your change and run the script again. To install the files as they are now, without
updating, run `./deploy/install.sh --without-pull`.

## Back up

On the web UI's settings page, **Export** downloads:

- **Database:** one SQLite file with the users and their hashed passwords, settings, the
  latest 100 activities and one year of traffic per user. The web UI's own password is
  not in it.
- **Recent activity** and **Traffic:** the same data as CSV tables. Text that a
  spreadsheet could take for a formula starts with a `'`.

The files show who used the proxy and what they connected to, so keep them safe. They do
not include the containers' own logs. For those, run
`docker compose logs --no-color > logs.txt`.

To go back to an exported database:

```sh
./deploy/stop.sh
docker compose run --rm -T --no-deps --entrypoint sh proxy \
    -c 'cat > /data/new.db && rm -f /data/socks4mybox.db-* && mv /data/new.db /data/socks4mybox.db' \
    < socks4mybox-database-2026-12-24.db
./deploy/run.sh
```

The web UI's password is then `UI_PASSWORD` in `.env`.

## Remove

- `./deploy/stop.sh` stops everything and keeps the data.
- `docker compose down -v` deletes the data too.
