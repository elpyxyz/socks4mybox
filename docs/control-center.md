# Report to a control center

A **box** is a machine that runs this proxy. The **control center** is a separate website
that watches many boxes. A box reports to it once a minute. The control center never
connects to a box, so a box needs no open port. It cannot change anything on a box either,
unless you [allow that on the box](#let-the-control-center-change-things), and it cannot run
commands on the machine unless you [switch that on as root](#let-the-control-center-run-commands).

Nothing is sent until you do the steps below.

```mermaid
sequenceDiagram
    actor You
    participant B as Box
    participant C as Control center
    You->>C: Add a box
    C-->>You: Join code, works once
    You->>B: Address and join code
    B->>C: Who are you?
    C-->>B: Its certificate authority, checked against the code
    B->>B: Make a private key, which never leaves the box
    B->>C: Join: a certificate request, and proof of having the code
    C-->>B: Certificate for this box only
    B->>C: My WireGuard key, signed
    C-->>B: Your place in the WireGuard network, signed
    B->>B: Try it. From here on only through WireGuard
    loop Every minute, over mutual TLS
        B->>C: Users, connections, activity, traffic, latest logs
    end
    opt If you allow orders on the box
        B->>C: Any orders?
        C-->>B: Such as: remove user bob, signed
        B->>B: Check the signature
        B->>C: Report, and what came of the order
    end
    B->>C: After 20 days: renew, with a new key, signed with the old one
```

**[How the control center and a box connect](https://github.com/elpyxyz/socks4myboxes/blob/main/docs/connectivity.md)**
explains the whole way with diagrams: HTTPS, WireGuard and SSH, the ports, ufw, Cloudflare, both on
one computer, and what the box's log means if it does not show up.

## Connect a box

**Add box** in the control center shows one command that does all of this. By hand it is:

1. Add the box in the control center, and copy its join code.
2. In the box's `.env`, set these and run `./deploy/run.sh`:

   ```sh
   CONTROL_CENTER_HOST=control.example.com
   CONTROL_CENTER_PORT=7443
   CONTROL_CENTER_JOIN_CODE=s4mb2-...
   ```

   The control center listens on port 7443. Without that line, the box tries 443. Which
   address goes in the first line depends on [the way the box takes](#ways-to-the-control-center).

3. `docker compose logs proxy` now says `control center: joined`. The code is used up, so
   you can delete it from `.env`. A moment later it says `from now on only through WireGuard`,
   see [below](#only-through-wireguard-once-it-has-joined).

**If it says `its certificate is not right`,** such as `IP address mismatch`, the box calls the
control center by a name or address that is not in its certificate. On the control center, set
`CONTROL_CENTER_HOST` in `.env` to the one that the box calls, and run `./deploy/run.sh`. That
makes a new certificate and keeps the boxes. The box tries again by itself, but if its join code is
older than 15 minutes by then, it needs a new one. If that is an address in your own network, have
the router always give out the same one.

With plain Python, the code goes in the environment, where other users cannot see it:

```sh
SOCKS4MYBOX_JOIN_CODE=s4mb2-... ./deploy/run-python.sh \
    --control-center-host control.example.com --control-center-port 7443 \
    --control-center-keys ~/.socks4mybox
```

It needs the `openssl` command, version 3 or later, which the Docker image has.

To stop reporting, empty `CONTROL_CENTER_HOST`. To make a box a new one, set another join
code.

### Boxes with the proxy preinstalled

**Make the image before the box joins, and leave the join code out of it.** Each box then
makes its own key and gets its own code. If several boxes shared one, whoever opened one
box could pose as all of them. The key is in the volume `data`, in `control-center/`.

## Only through WireGuard, once it has joined

With Docker, a box can join any way you like. Then it sets up WireGuard by itself, tries it,
and from then on reaches the control center **only** that way. [`setup.sh`](docker.md#a-fresh-machine)
checks whether the machine can do WireGuard. Boxes that joined before do the same after an update. UDP port 51820 of the control center has to
be reachable.

```mermaid
flowchart LR
    subgraph Box
        P["proxy"] -->|Unix socket| T["tunnel<br>a container of its own"]
    end
    P -->|"join, once"| G["Control center<br>port 7443"]
    T -->|"everything after that,<br>WireGuard, UDP 51820"| G
```

| What happens | What the box does |
| --- | --- |
| WireGuard does not work, or the control center is too old for it | it stays on the way it joined, says why in its log, and tries again every hour |
| WireGuard worked, but fails later | it reports nothing until WireGuard works again. **It never goes back to the other way.** The proxy goes on working |
| the control center moves, or its address or WireGuard key changes | nothing gets through. Set the new address, and join with a new code |
| you go back to a version of the proxy from before this | the control center refuses it. Update again, or join with a new code |
| the control center goes back to its database from before the move | it does not know the box's place in the network any more. Join with a new code |

A new join code always starts from the beginning, over the address in the settings. After the
move, changing `CONTROL_CENTER_HOST` or its port alone has no effect, but emptying the address
still stops the reports.

Boxes cannot reach each other through WireGuard. The network is a
[star with the control center in the middle](https://github.com/elpyxyz/socks4myboxes/blob/main/docs/connectivity.md#the-network-at-a-glance),
which passes nothing on between them.

Once all your boxes have moved, the control center can close TCP port 7443 or 2222 again, until the
next box joins that way.

If it does not work, look at `docker compose logs proxy tunnel`. If the control center
turned the box away, its **Logs** page can say so, as **Join code refused** or **Box refused**. Its
guide has [what each message means](https://github.com/elpyxyz/socks4myboxes/blob/main/docs/connectivity.md#if-a-box-does-not-show-up).

**With plain Python** the box stays on the way you chose, because setting up WireGuard takes
root. Use [the script below](#wireguard) before it joins.

## Ways to the control center

This is how a box joins, and with plain Python also how it reports. A box in Docker needs UDP 51820
open as well, whichever way it joins, to [move to WireGuard](#only-through-wireguard-once-it-has-joined).
It does that by itself. The steps under [WireGuard](#wireguard) are only for joining that way, and for
plain Python.

| | HTTPS | WireGuard | SSH |
| --- | --- | --- | --- |
| **Pick it if** | you want the least to set up | you can install it on the box | the box gets out no other way |
| **Open on the control center** | TCP 7443, closed until you open it | UDP 51820, which does not answer strangers | TCP 2222, or nothing more with an SSH tunnel you already have |
| **On the box** | nothing more to install | a tunnel, set up once as root | a service that keeps the login open, set up once as root |
| **`CONTROL_CENTER_HOST`** | its domain or public address | its address in the tunnel, `10.77.0.1` | `172.17.0.1`, or `127.0.0.1` with plain Python |

These are the usual ports and addresses. If you changed them on the control center, the command
from **Add box** has yours. Mutual TLS is the same in all of them. The tunnels go around it and
do not replace it.

### WireGuard

```sh
sudo ./deploy/setup.sh        # once: installs WireGuard, nftables and what else is missing
sudo ./deploy/wireguard.sh    # shows the box's public key, for the control center
sudo ./deploy/wireguard.sh --address 10.77.0.16 --center-address 10.77.0.1 \
    --center-key '<its public key>' --center-endpoint control.example.com:51820
```

Set `CONTROL_CENTER_HOST=10.77.0.1` and `CONTROL_CENTER_PORT=7443`, and go on with the join
code as above. Only traffic to that one address uses the tunnel, and only the box can open
connections in it. A firewall rule drops those from the control center, so whoever took it
over could not get at the box's ports that way. If you set the tunnel up before there was
this rule, run the second command again. Do so too after reloading a firewall of your own
with `nft flush ruleset`, as that removes the rule.

To remove the tunnel and its key, run `sudo ./deploy/wireguard.sh --remove`.

With `PRIVATE_NETWORK=allow`, programs that use the proxy can reach the tunnel's other end
too. They get no further than its login or certificate check, but `block`, the default, is
better.

### SSH

**Add box** in the control center has the commands for this. `172.17.0.1` is the usual address of
the box itself, as its containers see it. The box's end of the SSH login waits there, on port
7443. If the box has `ufw` on, let the proxy's container reach it:

```sh
sudo ufw allow proto tcp from 172.16.0.0/12 to 172.17.0.1 port 7443
```

The control center's guide has more on
[SSH](https://github.com/elpyxyz/socks4myboxes/blob/main/docs/connectivity.md#ssh) and on
[a tunnel of your own](https://github.com/elpyxyz/socks4myboxes/blob/main/docs/connectivity.md#my-own-ssh-tunnel).

## Update both sides

**Update the control center first, then the boxes within a few days.** A box that has joined
stays joined.

With [automatic updates](docker.md#update-by-itself) on both, this happens by itself: the control
center looks for a release after 3:00, and the boxes after 4:00, each by its own clock. **So switch
them on for the control center too.** New installations have them on, but one from before
December 28, 2026 does not, and new boxes would then get ahead of it.

| | What happens until you update the other one |
| --- | --- |
| **Older box**, last updated on December 26, 2026 or before | It cannot renew its certificate, or join with a new code. From 20 days after its last certificate it reports less often and takes no orders. After 30 days it needs a new join code. |
| **Older control center** | The box refuses its orders and its join codes, and cannot renew its certificate either. |

On a box in Docker, run [`./deploy/update.sh`](docker.md#update).

## Let the control center change things

Off unless you allow it, and only the box itself can allow it. On the settings page of its web
UI, set **What it may do** to **Make changes**. That applies at once, and the control center
knows within about a minute. To take it back, choose **Only watch**.

Without the web UI, set it in the box's `.env` and run `./deploy/run.sh`:

```sh
CONTROL_CENTER_ORDERS=allow
```

With plain Python it is `--control-center-orders allow`.

If the two differ, the later change counts. What you saved in the web UI stays until the value
in `.env` changes. So if you allowed it in the web UI while `.env` says `refuse`, take it back in
the web UI: `.env` says `refuse` already, and running `./deploy/run.sh` again changes nothing.

The control center can then do these four things, and nothing else.
[Commands for the machine](#let-the-control-center-run-commands) have a switch of their own:

| Order | What the box does |
| --- | --- |
| `disconnect` | ends one open connection |
| `add_user` | adds a user |
| `change_password` | changes the password of a user, and ends their connections |
| `remove_user` | removes a user, and ends their connections |

- **It cannot change settings**, so it cannot open the proxy to more machines, let programs into
  your network, or allow itself more.
- **The box takes only signed orders**, that are for this box and new. The part of the control
  center that is open to the internet passes them on, but cannot make any up. An older control
  center does not sign them, so [update it first](#update-both-sides).
- **The clocks have to be right.** If those of the box and the control center are more than 5
  minutes apart, the box refuses orders and says so.
- **The box checks every order again**, and writes each one to its log:
  `docker compose logs proxy | grep "control center"`.
- **Passwords arrive as a hash**, the same as the box stores. The box never learns the password
  until that user logs in.
- **Whoever took over the whole control center could give themselves a login** to the proxy. That is
  the price of managing users there, so allow it only where you need it.

With plain Python and a users file, only `disconnect` works.

## Let the control center run commands

**Any command, as root, on the whole machine.** Off unless root switches it on, on the machine
itself. The page of the box in the control center shows the command for that:

```sh
sudo ./deploy/machine-control.sh on box-12 <fingerprint>
sudo ./deploy/machine-control.sh off
```

**Whoever takes over the control center then has this machine too.** So switch it on only where you
need it. The control center runs no command without its second factor, and asks for a new code after
15 minutes. That stops somebody with a stolen password, but not somebody who has the whole server.

```mermaid
sequenceDiagram
    participant C as Control center
    participant P as Proxy, in Docker
    participant S as Service on the machine, root
    P->>C: Any orders? (only through WireGuard)
    C-->>P: A command, signed
    S->>P: Anything for me?
    P-->>S: The command, still signed
    S->>S: Check signature, box and time, and that it is new
    S->>S: Write it to the machine's log, then run it
    S->>P: How it ended, and what it printed
    P->>C: The same, at once (only through WireGuard)
```

- **Commands come only through WireGuard.** A box that has [not moved there](#only-through-wireguard-once-it-has-joined)
  takes none.
- **The service trusts nobody but the control center.** It checks each order itself, with a copy of
  the control center's certificate that the fingerprint has proved to be the right one. Whoever took
  over the proxy, or the part of the control center that is open to the internet, can run nothing.
- **One command at a time, for at most 30 minutes.** The control center can stop it before. You see
  the last 64 KB of what it printed when it has ended. There is no live terminal, and a command that
  asks something gets no answer.
- **When a command ends, so does all that it started in the background.** Start what is to stay with
  `systemctl` or `systemd-run`.
- **Restarting Docker or updating the proxy works.** The result comes once the proxy is back. After a
  restart of the machine, the box says that the command was interrupted.
- **The machine's log has every command in full:** `journalctl -u socks4mybox-machine`. Do not put
  passwords in commands: they would be in there, and in the control center.
- **A new join code switches it off.** Neither an update nor a setting in the web UI can switch it on.

It needs systemd, Python 3.9 or later and OpenSSL 3 on the machine, and Docker that belongs to root.
It does not work with plain Python. The service is a copy of `deploy/machine.py` that only root can
change, so an update leaves it as it is. If there is a new version, `update.sh` says so. After an
automatic update, only `journalctl -u socks4mybox-update` has that.

## What a box sends

What the web UI shows: users, open connections, recent activity, traffic, settings and a
preview of the logs. And about the machine: its operating system, its architecture and when
it started.
**So the control center knows who connected to what, on every box.** Tell the people who
use the proxy, and protect the control center accordingly.

Passwords, their hashes, keys and join codes never leave the box. Neither does the name of
a refused login if the box has no user of that name, as it may be a password typed in the
wrong place. In the logs, the text of such an entry is replaced.

To send **only totals**, choose that on the settings page, or set
`CONTROL_CENTER_REPORT=totals` in `.env`. The control center then gets only what is
above the empty line below: nothing about any one user. It keeps what it already has, so delete
that there. If you choose `all` again, what happened in between is not sent, except the traffic of
each user by day. The preview of the logs then shows when something was logged, but not the text.

```json
{
  "report": "all", "version": "0.2.0", "started": 1798223162, "needs_login": true, "local": false,
  "opened": 340, "open": 1, "sent": 1048576, "received": 73400320, "user_count": 2,
  "orders": "allow", "machine": "refuse", "done": [{"id": 7, "error": ""}],
  "system": {"os": "Debian GNU/Linux 13 (trixie)", "os_id": "debian", "os_like": "",
             "arch": "x86_64", "booted": 1798000000},

  "users": ["alice", "bob"],
  "settings": {"anonymous": "local", "private_network": "block", "...": "..."},
  "connections": [
    {"id": 340, "client": "192.0.2.7:50312", "user": "alice", "host": "example.com",
     "port": 443, "ip": "203.0.113.9", "udp": false, "started": 1798223500.1,
     "sent": 1200, "received": 56000}
  ],
  "events": [
    {"id": 412, "kind": "closed", "client": "192.0.2.7:50311", "user": "alice",
     "target": "example.org:443", "detail": "", "sent": 900, "received": 4100,
     "seconds": 2.5, "time": 1798223498.7}
  ],
  "dropped": 0,
  "logs": [
    {"severity": "warning", "event": "Login refused", "user": "alice",
     "time": 1798223490.2, "message": "192.0.2.7:50310: login failed for 'alice': wrong login"}
  ],
  "traffic": [
    {"day": "2026-12-25", "user": "alice", "opened": 300, "sent": 900000, "received": 70000000}
  ]
}
```

| Field | What it is |
| --- | --- |
| `report` | `all`, or `totals` if everything from `users` on is left out |
| `started` | when the proxy started; all times are in seconds since 1970 |
| `opened`, `sent`, `received` | connections and bytes since then, as the proxy's users see it |
| `open`, `user_count` | how many connections are open now, and how many users there are |
| `local` | whether only the box itself can reach the proxy |
| `orders` | `allow` if the control center may change things, otherwise `refuse` |
| `machine` | `allow` if the control center may run commands, otherwise `refuse`. Older boxes do not send it, and take none |
| `system` | the machine itself, see below. Older boxes do not send it |
| `done` | what came of the orders since the last report; `error` is empty if it worked. [Commands](#commands) have more |
| `settings` | those of the web UI's settings page that need no restart, but not its password |
| `connections` | the ones open now, all of them |
| `events` | what ended since the last report, oldest first: `closed` connections, `failed` requests and refused `login`s |
| `dropped` | how many events were lost since `started`, see below |
| `logs` | the latest 20 log entries, oldest first; `severity` is `info`, `warning` or `error`. `user` is who the entry is about, or `null`. Older boxes do not send `user`, or no `logs` at all |
| `traffic` | totals by day (UTC) and user |

`user` is `null` for programs that did not log in, and for refused logins with a name that
no user has.

**The machine**, in `system`. What the box does not know is `null`:

| Field | What it is |
| --- | --- |
| `os` | the name of the operating system, to show |
| `os_id` | a short name to choose an icon by, such as `debian`, `ubuntu`, `fedora` or `macos` |
| `os_like` | the systems it is made from, such as `rhel centos fedora`, for when there is no icon for `os_id`. Empty if it names none |
| `arch` | as `uname -m` says, such as `x86_64` or `aarch64` |
| `booted` | when the machine started. It can differ by a second from report to report |

- The first three are `PRETTY_NAME`, `ID` and `ID_LIKE` in the machine's `/etc/os-release`. Texts
  have at most 100 characters.
- **In Docker**, the proxy cannot see that file, so `install.sh`, `update.sh`, `run.sh` and
  `restart.sh` give it a copy. After you upgrade the operating system, run one of them. Until one
  has run, the first three are `null`.
- With Docker Desktop, `arch` and `booted` are those of the virtual machine that Docker runs in.

**How to store it**

- An event is known by `started` and `id` together. The same one can come twice, if an
  answer got lost: keep it once.
- A row in `traffic` replaces an earlier one for the same day and user. The first report
  after a start has the last 30 days, later ones the days that may have changed. Plain
  Python has no database, so there it is empty.
- `logs` is a preview, which replaces the one before. The box's own web UI has more of them.
  `message` can hold text from strangers, such as the name of a host: show it as text only.
  It is empty if an entry has none.
- A report has at most 2000 events. If more wait, the next report follows at once.
- While it cannot reach the control center, a box keeps the latest 10,000 events, and counts
  the others in `dropped`. When the proxy stops, it tries once to send the rest. What cannot
  be sent then is lost, except the traffic by day.

## For the control center: the protocol

HTTP over TLS 1.3 on one port, in which the client certificate is **optional**, because a
box that joins has none yet. A report can take several MB: accept 16. Answers have status
200 and at most 64 KB; the box takes any other status as a refusal, does not follow
redirects, and tries again after 2 minutes, then 4, up to 15.

| Request | Client certificate | Body | Answer |
| --- | --- | --- | --- |
| `GET /v1/ca` | no | | the CA certificate, as PEM |
| `POST /v1/join` | no | `{"box", "request", "proof"}` | `{"certificate"}` |
| `POST /v1/report` | **required** | the report above | anything, ignored |
| `POST /v1/orders` | **required** | `{}` | `{"orders": [...]}`, see below |
| `POST /v1/renew` | **required** | `{"signed"}` | `{"certificate"}` |
| `POST /v1/wireguard` | **required** | `{"signed"}` | `{"signed"}` or `{}`, see below |

`request` is a certificate request (PKCS #10) and `certificate` the certificate, both PEM. No
part that is open to the internet has to be trusted with either:

- **Joining:** `box` is the name in the join code. `proof` is HMAC-SHA256 of `request`, in
  lowercase hex. Its key is the SHA-256 of the code's secret, as lowercase hex, which is what
  the control center stores. The secret itself is never sent, so whoever is in between cannot
  use it for a key of their own.
- **Renewing:** `signed` is the request in a signed message (CMS, as PEM, with its content),
  signed with the box's old key and certificate. Check that before you sign:
  `openssl cms -verify -purpose sslclient -no-CApath -no-CAstore -CAfile ca.pem -signer signer.pem`.
  There must be exactly one certificate in `signer.pem`, and it must be this box's last one.

The **join code** is `s4mb2-<fingerprint>-<secret>`: the SHA-256 of the CA certificate (DER)
in lowercase hex, and 22 to 128 characters of `A-Za-z0-9_-`. The secret starts with the name of
the box, as in `box-12-<random>`, and the box takes no certificate for another one, whose
orders it would follow. Codes with `s4mb1-` are from before the proof. Boxes from then would send
the secret, so give out no such codes any more.

**WireGuard.** A box in Docker asks for its place in the network before its first report, and
every hour until it has moved there.

```json
{"wireguard_key": "<the box's public key>", "time": 1798223162.25}
{"box": "box-12", "time": 1798223162.5, "action": "wireguard",
 "address": "10.77.0.16", "center_address": "10.77.0.1", "center_port": 7443,
 "center_key": "<your public key>", "center_endpoint": "control.example.com:51820"}
```

- The first is what the box signs, in the same way as a request to renew. Check it like that, and
  refuse one that is not newer than the last from this box. A new key replaces the old one, and the
  same key gets the same address again.
- The second is the answer, signed like an order. Both addresses are private IPv4 addresses, and the
  key has to work within seconds.
- Answer `{}` if the box is in the network already, because it was added with WireGuard. Any other
  status than 200, such as 404 from before this, means that it is not possible.
- The box tries `GET /v1/ca` there for up to 20 seconds. Only then does it switch, and it reports
  there at once.
- **From the first report that comes from the box's address in the network, refuse all requests of
  that box from elsewhere,** with 403. Do not count the try: if the answer to it got lost, the box is
  still on its old way. Lift this when the box joins with a new code.

**Orders.** A box asks for them only while `orders` or `machine` is `allow`, between two reports. Hold
back the answer until there is an order, for up to 25 seconds, so that orders arrive at once.
After orders the box reports at once, with what came of each one in `done`.

A box has one request open at a time. If a command ends while it waits for orders, it hangs up and
reports, then asks again. So keep the orders if it has hung up before your answer.

```json
{"orders": [
  {"id": 7, "signed": "-----BEGIN CMS-----\n..."}
]}
```

`signed` is a signed message (CMS, as PEM, with its content) that says one of these:

```json
{"box": "box-12", "time": 1798223162.25, "action": "disconnect", "connection": 340, "started": 1798223162}
{"box": "box-12", "time": 1798223163.5, "action": "add_user", "user": "carol", "hash": "scrypt$16384$8$1$<salt>$<hash>"}
{"box": "box-12", "time": 1798223164.75, "action": "change_password", "user": "bob", "hash": "scrypt$16384$8$1$<salt>$<hash>"}
{"box": "box-12", "time": 1798223166.0, "action": "remove_user", "user": "bob"}
```

- `id` is a number of yours. The box counts nothing else outside of `signed`, and refuses an
  order without it. Boxes from before signed orders look only at the same values beside `id`.
- `box` is the name in the box's certificate, without the last number. `time` is when you
  signed it, and has to be later than in the last order for that box. The box refuses what is
  more than 5 minutes off.
- Sign with a key that the authority certified for extended key usage `emailProtection` only,
  which is what openssl wants for signed messages. Keep that key, and the way to get such a
  certificate, away from the part that is open to the internet. `openssl cms -sign -binary
  -nodetach -nosmimecap` makes the message.
- `connection` and `started` are from the report, as the numbers of connections begin again when the
  proxy starts.
- `hash` is scrypt with n 16384, r 8, p 1, a salt of 16 bytes and 64 bytes of output, in
  lowercase hex. A box takes no others.
- At most 20 at once, and 64 KB, which is enough for about 12. Send each one **only once**, and none
  that is older than a minute: whoever gave it has given up on it by then.
- Boxes from before this do not ask, and their reports have no `orders`.

<a id="commands"></a>**Commands** are orders too, with these two actions:

```json
{"box": "box-12", "time": 1798223162.25, "action": "run_command", "command": "systemctl status docker"}
{"box": "box-12", "time": 1798223170.5, "action": "stop_command"}
```

- Give them only to a box whose last report has `"machine": "allow"`, and only if it asks **from its
  address in the WireGuard network**. The box refuses them otherwise, but the service that runs them
  cannot tell which way an order came.
- `command` is text for `/bin/sh` of at most 4000 bytes in UTF-8. Line breaks and tabs are the only
  control characters in it. Send one at a time: a second one is refused while the first is running.
- Show the command that switches this on with the name of the box and the SHA-256 of the CA
  certificate, as in the join code.

What came of `run_command` is in `done` once it has ended, which can be after more than 30 minutes, if
the proxy was away. That of `stop_command` has only `id` and `error`.

```json
{"id": 7, "error": "", "exit": 0, "output": "...", "cut": false}
```

| Field | What it is |
| --- | --- |
| `error` | empty if the command ended by itself, whatever its exit status |
| `exit` | the exit status, 0 to 255, or `null` if it did not end by itself |
| `output` | the last 64 KB that it printed, errors included. It can hold anything: show it as text only |
| `cut` | whether there was more |

An order that was refused has only `id` and `error`, also if it was a command.

The control center must:

1. **Have a certificate authority of its own**, used for nothing else. Its key signs every
   box in, so keep it away from the website if you can.
2. **Keep the certificates apart.** Boxes get extended key usage `clientAuth` only, the server
   `serverAuth` only, and keys for orders `emailProtection` only. Otherwise a box could pose as
   the control center, or the server could give orders.
3. **Name every address of the server** in its certificate (`subjectAltName`): the domain,
   and the IP address in the WireGuard network.
4. **Decide itself which box it is.** It puts its own id for the box in the certificate and
   ignores the name in the request. The certificate's common name is the box and a number for
   each of its certificates, such as `box-12-3`. A box takes no certificate for another box
   than the one in its join code, or than before.
5. **Make secrets random (128 bits or more), short-lived and good for one key.** Store only
   their hash. The same code with the same request again gets a certificate again, as the
   first answer may have got lost. With another request it is refused.
6. **Answer 401 without a client certificate, and 403 for a removed box**, on every request.
   A removed box stays out that way, with no revocation list.
7. **Keep certificates short**, such as 30 days. A box renews after two thirds of the time.
   One that was off for longer needs a new join code.
8. **Treat reports as claims.** A box that was taken over can send anything. Even an honest
   one passes on names that others chose, such as `host` and `target`. Show them as text, never
   as HTML.
9. **Guard the reports.** They show who visited what. Ask for a second factor to log in,
   encrypt the database's disk and backups, delete `events` and `connections` after a set
   time, such as 30 days, and write none of it to the website's logs.
10. **Refuse new passwords under 12 characters.** The box gets only the hash, so it cannot
    check that. Hash one at once, and never store or log it. Delete the hash once the box
    has it. Keep a log of who ordered what.

**Nothing in front of the control center may end TLS,** unless it has the control center's own
certificate and checks those of the boxes. Such a proxy must also remove any header of the same name
that a client sends. Cloudflare's normal proxy cannot do this, so boxes refuse it. See
[the pros and cons](https://github.com/elpyxyz/socks4myboxes/blob/main/docs/connectivity.md#cloudflare-in-front-of-port-7443).

Changing the authority means that every box has to join again.

`tests/control_center.py` is a small working example.
