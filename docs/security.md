# Security

## Before you let other machines in

- **SOCKS5 encrypts nothing, not even the login.** Across a network you do not trust,
  use the proxy through a VPN or an SSH tunnel.
- **Use long random passwords,** such as those the web UI suggests. New ones need at least
  12 characters. Logins from before that rule go on working, so change short ones.
- **UDP carries no login.** The proxy tells your program from others by its address, so
  do not open the UDP ports to people who share an address with you.

## With Docker

- **Programs on this machine need no login by default,** also when there are users. If
  other people use this machine, choose **Never, always log in** on the settings page.
- **The web UI is plain HTTP without `UI_DOMAIN`.** Do not open `UI_BIND` on a network
  you do not trust.
- **Whoever logs in to the web UI can open both it and the proxy to other machines,** as
  they can change the addresses, ports, domain and memory limit, and restart both. A
  separate helper container does this. It takes nothing else from the web UI, which has
  no access to Docker or the rest of the machine.
- **The helper container controls Docker, and so the whole machine.** It has no network
  and no open port. `./deploy/install.sh --without-helper` leaves it out.
- **Docker bypasses host firewalls** such as `ufw` for the ports it publishes.
- **Before version 28, Docker also let other machines on the same local network reach
  ports that are only open on `127.0.0.1`.** With an older one, choose **Never, always
  log in** on the settings page.

## The public IP address

The web UI shows the address the internet sees your machine at, next to the name. Your
machine cannot know it on its own, so while the page is open the proxy asks a service
outside for it, at most every half hour, also if none answers, and again when you press
**Look up again**: first `api.ipify.org`, then `ifconfig.me`, then `icanhazip.com`. Those services learn
your address, which they would learn from any connection you make to them anyway. When
nobody has the web UI open, nothing is asked.

## The control center

Off unless you set one up. Then [it learns](control-center.md#what-a-box-sends) all that the
web UI shows: also who connects to what, and from where. It never gets a password, hash or
key. With `CONTROL_CENTER_REPORT=totals` it gets only numbers for the whole box, and what kind of
machine that is: its operating system, architecture and when it started.

- **Both sides prove who they are** (mutual TLS 1.3). The box trusts only the authority from
  its join code, not those that browsers trust.
- **Once a box in Docker has joined, it reports only through WireGuard,** if that works, and
  never goes back to the way it joined. Mutual TLS stays the same inside. Until it works, the box
  stays on its old way, and says so in its log.
- **A container of its own does that, the tunnel.** It has the right to change its own network, and
  no other. It cannot read what it passes on, and the proxy does not get that right. Nothing
  listens in it, so the control center gets no further.
- **Every box has a key of its own,** which it makes itself and replaces with each renewal. Only
  who has the old key can renew, and the join code never leaves the box.
- **The control center can only watch, unless you allow more on the box,** on its settings page
  or with `CONTROL_CENTER_ORDERS=allow`. It can then end connections, and add, change and remove
  users, but not change settings. The box checks every order itself, and takes only those that are
  signed for it.
- **It can run commands on the machine only after root has [switched that on](control-center.md#let-the-control-center-run-commands)
  there.** Then whoever takes over the control center is root on this machine. The proxy cannot run
  anything: a service outside Docker checks the signature of each command itself, and commands come
  only through WireGuard.
- **Whoever took the control center over** would see what the users of every box do. On boxes
  that allow orders, they could also give themselves a login to the proxy. For that they need
  more than the part that is open to the internet, which cannot sign orders.
- **A copy of the volume `data` is a copy of the key.** Remove the box in the control center
  if one gets lost. The web UI's export does not have the key.

## Automatic updates

On in new installations made with `install.sh`, unless you [leave them out or switch them
off](docker.md#update-by-itself). With them, **whoever can publish a release
in the GitHub repository controls this machine** the night after, because the new version runs
here with access to Docker. The machine checks that the release is on the main branch and that
its tests passed, but somebody who took over the GitHub account could arrange both. So use a
second factor there, and let nobody push to the main branch without a pull request. The same
goes for updates by hand, only that you could look first.

## Logs

The logs page and the proxy's own log show who connected to what, who failed to log in and
from where, and what was changed in the web UI. They never show passwords. But the name of a
refused login can be anything, such as a password typed in the wrong place, so keep downloads
and database exports safe.

## Limits

- After 10 wrong passwords in a minute from one address, that user is blocked from there
  for up to a minute. If the password tried has 16 or more characters, at least 10 of them
  different, it takes 100, so it is harder for others to lock you out. The web UI's login
  has the same limit.
- A user can have 500 connections open, and all users together 750.
- With Docker, the proxy and the web server may each use up to 512 MB of memory, and the
  helper 256 MB. The tunnel may use 128 MB.

With Docker, you can change these on the web UI's settings page, except the memory of
the web server, the helper and the tunnel. More than 750 connections need more memory.
