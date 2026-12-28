# Run it with Docker

```sh
sudo ./deploy/install.sh
```

This one script does everything. It also installs Docker, if [that is missing](#a-fresh-machine). If your
user may use Docker already, leave out `sudo`, here and for the other scripts. The first run creates
`.env` with a random password for the web UI, and shows it. Open <http://localhost:8088> and log in with it. The proxy
starts again by itself after a reboot. Run the script again after changing `.env`: it
keeps your settings, users and data. To get a newer version, see [Update](#update).

A new installation also [updates itself](#update-by-itself). That takes root: without `sudo`, the
script asks for it once in a terminal; elsewhere, its last lines show the command.
[SOCKS4MyBOXES](https://github.com/elpyxyz/socks4myboxes), the control center, has the same scripts,
which work the same way.

## A fresh machine

The first time, `sudo ./deploy/install.sh` also installs what is missing: `git`, `curl` and Docker with
Compose. Then it checks whether the machine can do WireGuard, which a
[control center](control-center.md) needs. Updates change nothing else on the machine.

- It works on **Debian, Ubuntu, Fedora, RHEL** and systems made from them.
- Docker comes from Docker's own packages, and only if their key is the one written in the script.
- **A Docker that is there already stays as it is.** If it is too old or has no Compose, the script
  says so and changes nothing.
- It opens no port, and gives no user the right to use Docker, because that is as good as root.

## What install.sh starts

Besides the proxy and the web UI, it starts a small helper container, so that the web UI can
[change what needs a restart](#change-settings-from-the-web-ui), and a tunnel container, which does
nothing until this machine joins a [control center](control-center.md).

Programs on this machine need no login, also when there are users. A user is for telling
programs apart. To have every program log in, choose that under **Use without a login** on
the settings page.

## What the web UI shows

| Page | What is on it |
| --- | --- |
| Overview | who is using the proxy, what went wrong lately, and traffic now and in the last 30 days |
| Connections | every open connection, with a button to end it, and recent activity |
| Users | who can log in. Add and remove users and change their passwords here |
| A user, by clicking the name | their connections, activity, addresses and traffic in the last year |
| Connect a program | what to type into a program, a command to try it, and the public IP address |
| Logs | what the proxy did and what went wrong: starts, logins, failed requests, changes and errors. It keeps the latest 100 entries of each kind of event, and **Download** saves them as a CSV table |
| Settings | everything under [Settings](#settings) that the web UI can change, the limits, and [exports](#back-up) |

The menu is at the side, and on a phone at the foot of the screen. There the logs are a
button on the connections page. A login lasts 12 hours.

## Start, stop and restart

| Script in `deploy/` | What it does |
| --- | --- |
| `install.sh` | sets everything up: installs Docker if [it is missing](#a-fresh-machine), runs `git pull`, builds, starts and switches on automatic updates |
| `update.sh` | gets the newest version, builds and starts it, and goes back by itself if that does not start |
| `auto-update.sh` | installs new releases [by itself](#update-by-itself), every night |
| `rollback.sh` | goes back to the version before the last `update.sh` |
| `build.sh` | builds the images, without touching what is running |
| `run.sh` | starts everything, or restarts what a new build or `.env` changed |
| `restart.sh` | restarts everything, which ends all open connections |
| `stop.sh` | stops everything until you use `run.sh`, and keeps settings and data |
| `machine-control.sh` | lets the control center [run commands](control-center.md#let-the-control-center-run-commands) on this machine, as root; off by default |

## Settings

Change them on the web UI's settings page, or in `.env`, then run `./deploy/run.sh`.

| Setting | Default | What it does |
| --- | --- | --- |
| `UI_PASSWORD` * | random | the web UI's password, at least 12 characters |
| `UI_DOMAIN` ** | none | a domain for the web UI, with HTTPS |
| `UI_BIND`, `UI_PORT` ** | `127.0.0.1`, `8088` | where the web UI listens |
| `SOCKS_BIND`, `SOCKS_PORT` ** | `127.0.0.1`, `1080` | where the proxy listens |
| `UDP_PORTS` ** | `20000-20099` | the ports for UDP, at most 1000 from the web UI; each program using it takes one per socket |
| `UDP_ADDRESS` * | same as `SOCKS_BIND` | the IP address programs should send UDP to |
| `ANONYMOUS` * | `local` | who needs no login: `local` is programs on this machine while `SOCKS_BIND` is `127.0.0.1`, `anyone` is every machine, `never` is nobody |
| `PRIVATE_NETWORK` * | `block` | `allow` lets programs reach this machine and its network too |
| `BLOCK_NETWORKS` * | none | more addresses programs cannot reach, separated by commas |
| `CONTROL_CENTER_HOST`, `CONTROL_CENTER_PORT` * | none, `443` | the IP address or domain, and the port, of the [control center](control-center.md) this proxy reports to; it listens on `7443`, so set that. Once this proxy [reports through WireGuard](control-center.md#only-through-wireguard-once-it-has-joined), another address counts only with a new join code |
| `CONTROL_CENTER_REPORT` * | `all` | what it is sent: `all`, or `totals` without names, addresses and sites |
| `CONTROL_CENTER_ORDERS` * | `refuse` | `allow` lets the control center [change users and end connections](control-center.md#let-the-control-center-change-things) here |
| `CONTROL_CENTER_JOIN_CODE` | none | the code from the control center that lets this proxy join, once |
| `PROXY_MEMORY` ** | `512` | how many MB of memory the proxy may use, 256 to 4096 |
| `RESTART_HELPER` | `1` | `0` does without the helper container described below |
| `AUTO_UPDATE` | `1` | whether `install.sh` switches [automatic updates](#update-by-itself) on (`1`) or off (`0`); without this line, it leaves them as they are |

\* The web UI changes these without a restart. The later change counts.

\*\* The web UI changes these with the restart below, which writes them to `.env`.

The web UI cannot change `RESTART_HELPER`, as switching it off there could not be undone
there, `AUTO_UPDATE`, which takes root, or `CONTROL_CENTER_JOIN_CODE`.

If you forget a password you set in the web UI, put a different `UI_PASSWORD` in `.env`
and run `./deploy/run.sh`.

## Change settings from the web UI

Addresses, ports, the domain and the memory limit need new containers, which only Docker
can make. The web UI has no access to
Docker, because that would give it control of the whole machine. A separate container,
the helper, does this instead. It writes `.env`, accepts only valid values for these
settings, and brings the old ones back if the containers do not start. A restart ends all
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

If the web UI no longer opens after a change, use <http://localhost:8088> on the machine,
or from elsewhere run `ssh -L 8088:localhost:8088 you@your-machine` first. If you changed
`UI_BIND` or `UI_PORT`, use those instead. You can also change `.env` back and run
`./deploy/run.sh`.

## Let other machines use the proxy

Read [Security](security.md) first.

1. Add a user in the web UI.
2. On the settings page, set the proxy's address to `0.0.0.0` and restart. Every program
   then needs a login, also on this machine, unless you choose **From any machine** under
   **Use without a login**. That makes it an open proxy: whoever finds it can use your
   internet connection.
3. Let `SOCKS_PORT` (TCP) and `UDP_PORTS` (UDP) through the firewall.
4. If the machine or its router has a public IP address, put it in `BLOCK_NETWORKS`.
   Docker hides it from the proxy, so programs could otherwise use it to get behind your
   firewall.

If TCP works from another machine but UDP does not, set `UDP_ADDRESS` to the IP address
that machine uses to reach this one.

## Open the web UI from elsewhere

1. Point a domain's DNS at this machine.
2. Let ports 80 and 443 through the firewall.
3. Set the domain on the settings page, such as `proxy.example.com`, and restart.

The web UI is then at `https://proxy.example.com`, with a certificate that renews
itself. Anyone can open its login page, so keep the password long. The domain is for the
web UI only, not for the proxy.

## Update

```sh
./deploy/update.sh
```

This gets the newest version, if there is one, and builds it while the old one keeps
running. Then it copies the database and starts the new version, which ends all open
connections. If nothing is new, it builds and starts what is here. It keeps `.env` and all
data.

| If this fails | Then |
| --- | --- |
| getting or building the new version, or copying the database | the old version keeps running, without a restart |
| the start of the new version | the old version is built and started again |

Either way it ends with a status other than 0 if it fails. If you changed a file that the
update changes too, put your changes aside with `git stash` and run it again.

**In v0.3.0-alpha and before, `update.sh` itself can fail,** for example with "the images that are
running are gone". Then get the new script first:

```sh
git fetch origin
git checkout main
git pull && ./deploy/update.sh
```

`install.sh` updates too, but cannot go back. To install the files as they are now,
without updating, run `./deploy/install.sh --without-pull`.

To get a release instead of the newest version, name it: `./deploy/update.sh v0.5.0-alpha`.
It cannot be older than what is installed.

### Update by itself

Every night after 4:00, this machine looks for a new release. Installing one ends all open
connections. `install.sh` switches this on for new installations, from v0.2.0-alpha on. To switch it
on for an older one, or off:

```sh
sudo ./deploy/auto-update.sh on
sudo ./deploy/auto-update.sh off
```

It needs `git`, `curl`, systemd and a git checkout from GitHub without commits of your own. If
something is missing, `install.sh` works all the same and its last lines say what. To never have it,
install with `./deploy/install.sh --without-auto-update`.

A folder that is at a release, as after `git checkout v0.5.0-alpha`, gets newer releases too: it
follows `main` again from then on. One that is at v0.4.0-alpha or before needs `./deploy/update.sh`
once by hand for that. To stay at a version, switch automatic updates off.

```mermaid
flowchart TD
    M["Merge into main"] --> T["GitHub runs all tests"]
    T --> R["A new release is published"]
    R -.->|"the machine asks, every night"| N{"New here, and<br>all tests passed?"}
    N -->|no| K["Nothing changes"]
    N -->|yes| U["update.sh builds it, copies<br>the database, and starts it"]
    U --> S{"Does it start?"}
    S -->|yes| D["Done"]
    S -->|no| B["The old version comes back,<br>and this release is not tried again"]
```

- **Only releases count:** tags such as `v0.5.0` or `v0.5.0-alpha`, on the main branch. What is
  merged but not released waits.
- **After `rollback.sh`** it leaves out the release that you went back from, and installs the
  next one.
- **Nothing connects to this machine,** so it works behind a router too, and GitHub has no key
  to it. [Security](security.md#automatic-updates) says whom you trust instead.
- **To look now:** `./deploy/auto-update.sh now`. Without systemd, run that from cron.
- **To see what it did:** `journalctl -u socks4mybox-update`. Nobody is told if an update
  failed.

### Go back

If the new version starts but does not work for you:

```sh
./deploy/rollback.sh
```

This also ends all open connections. It goes back one update, not more, and only one made
with `update.sh`. It builds the old version again, which needs the internet. `update.sh` then
gets the newest version again.

If this proxy reports to a control center through WireGuard, a version before v0.2.0-alpha
[cannot report any more](control-center.md#only-through-wireguard-once-it-has-joined).

Users, settings and traffic stay as they are now, with one exception: if the update
changed the format of the database, the old version cannot read it. The script then brings
back the copy from before the update and tells you so. What changed since is then only in
`/data/undone-update.db` in the proxy's container.

Both copies, `before-update.db` and `undone-update.db`, are in the same volume as the
database and hold the same private data. What was deleted before a copy was made is not in
it, but users that you remove later are. Each copy stays until the next one replaces it.

## Run it from CI

The scripts ask nothing, and end with a status other than 0 if something fails. Give
`install.sh` the settings in the environment, by their names in
[the table above](#settings), such as `UI_PASSWORD` from your CI system's secrets:

```sh
UI_PASSWORD="$PROXY_UI_PASSWORD" SOCKS_PORT=1081 ./deploy/install.sh --without-pull
```

- `--without-pull` installs the version that the job checked out, not a newer one.
- The settings go into `.env` and replace what is there. Empty ones are ignored. None can
  contain a `'` or a line break.
- Many CI systems empty the folder before each job, and `.env` goes with it. Then give
  every setting that is not at its default each time, above all `UI_PASSWORD`. Otherwise
  each job makes a new random one.
- The log does not show the password. If the containers do not start, it shows their state
  and last log lines.
- Let only one job at a time install on the same machine.

To only check that the images build, run `./deploy/build.sh`. It needs no `.env`.

## Back up

On the web UI's settings page, **Export** downloads:

- **Database:** one SQLite file with the users and their hashed passwords, settings, the
  latest 100 activities, the logs and one year of traffic per user. The web UI's own password is
  not in it.
- **Recent activity** and **Traffic:** the same data as CSV tables. Text that a
  spreadsheet could take for a formula starts with a `'`.

The files show who used the proxy and what they connected to, so keep them safe. The same
goes for the download on the logs page. Neither has all that the containers wrote to their
own logs, such as the details of unexpected errors. For those, run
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
