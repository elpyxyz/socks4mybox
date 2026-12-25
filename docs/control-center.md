# Report to a control center

A **box** is a machine that runs this proxy. The **control center** is a separate website
that watches many boxes. A box reports to it once a minute. The control center cannot
change anything on a box, and never connects to one, so a box needs no open port.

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
    B->>C: Join: the code's secret and a certificate request
    C-->>B: Certificate for this box only
    loop Every minute, over mutual TLS
        B->>C: Totals
    end
    B->>C: Renew, in good time and with a new key
```

## Connect a box

1. Add the box in the control center, and copy its join code.
2. In the box's `.env`, set these and run `./deploy/run.sh`:

   ```sh
   CONTROL_CENTER_HOST=control.example.com
   CONTROL_CENTER_JOIN_CODE=s4mb1-...
   ```

3. `docker compose logs proxy` now says `control center: joined`. The code is used up, so
   you can delete it from `.env`.

With plain Python, the code goes in the environment, where other users cannot see it:

```sh
SOCKS4MYBOX_JOIN_CODE=s4mb1-... ./deploy/run-python.sh \
    --control-center-host control.example.com --control-center-keys ~/.socks4mybox
```

It needs the `openssl` command, which the Docker image has.

To stop reporting, empty `CONTROL_CENTER_HOST`. To make a box a new one, set another join
code.

### Boxes with the proxy preinstalled

**Make the image before the box joins, and leave the join code out of it.** Each box then
makes its own key and gets its own code. If several boxes shared one, whoever opened one
box could pose as all of them. The key is in the volume `data`, in `control-center/`.

## HTTPS or WireGuard

| | HTTPS | WireGuard |
| --- | --- | --- |
| **The control center** | is open to the internet | can be reached through the tunnel only |
| **On the box** | nothing more to install | a tunnel, set up once as root |
| **`CONTROL_CENTER_HOST`** | its domain | its address in the tunnel |

Mutual TLS is the same in both. WireGuard goes around it and does not replace it.

For WireGuard, install it on the box (`apt install wireguard-tools`), then:

```sh
sudo ./deploy/wireguard.sh    # shows the box's public key, for the control center
sudo ./deploy/wireguard.sh --address 10.77.0.2 --center-address 10.77.0.1 \
    --center-key '<its public key>' --center-endpoint control.example.com:51820
```

Set `CONTROL_CENTER_HOST=10.77.0.1`, and go on with the join code as above. Only traffic to
that one address uses the tunnel. The control center can also reach the box through it, so
do not open more ports there than you mean to.
With `PRIVATE_NETWORK=allow`, programs that use the proxy can reach the tunnel's other end
too. They get no further than its login or certificate check, but `block`, the default, is
better.

## What a box sends

```json
{
  "version": "0.1.0", "started": 1798223162,
  "open": 12, "opened": 340, "sent": 1048576, "received": 73400320,
  "users": 3, "needs_login": true, "local": false
}
```

- `started` is when the proxy started, in seconds since 1970. `opened`, `sent` and
  `received` (connections and bytes) count from then on; `open` is how many there are now.
- `local` is whether only the box itself can reach the proxy.

It never sends what anyone connects to, the users' names, or their addresses. The control
center does see the box's own IP address, as any website does.

## For the control center: the protocol

HTTP over TLS 1.3 on one port, in which the client certificate is **optional**, because a
box that joins has none yet. Answers have status 200 and at most 64 KB; the box takes any
other status as a refusal, does not follow redirects, and tries again after 2 minutes, then
4, up to 15.

| Request | Client certificate | Body | Answer |
| --- | --- | --- | --- |
| `GET /v1/ca` | no | | the CA certificate, as PEM |
| `POST /v1/join` | no | `{"secret", "request"}` | `{"certificate"}` |
| `POST /v1/report` | **required** | the report above | anything, ignored |
| `POST /v1/renew` | **required** | `{"request"}` | `{"certificate"}` |

`request` is a certificate request (PKCS #10) and `certificate` the certificate, both PEM.

The **join code** is `s4mb1-<fingerprint>-<secret>`: the SHA-256 of the CA certificate (DER)
in lowercase hex, and 22 to 128 characters of `A-Za-z0-9_-`.

The control center must:

1. **Have a certificate authority of its own**, used for nothing else. Its key signs every
   box in, so keep it away from the website if you can.
2. **Keep box and server certificates apart.** Boxes get extended key usage `clientAuth`
   only, the server `serverAuth` only. Otherwise a box could pose as the control center.
3. **Name every address of the server** in its certificate (`subjectAltName`): the domain,
   and with WireGuard also the IP address in the tunnel.
4. **Decide itself which box it is.** It puts its own id for the box in the certificate and
   ignores the name in the request.
5. **Make secrets random (128 bits or more), short-lived and good for one key.** Store only
   their hash. The same secret with the same request again gets a certificate again, as the
   first answer may have got lost. With another request it is refused.
6. **Answer 401 without a client certificate, and 403 for a removed box**, on every request.
   A removed box stays out that way, with no revocation list.
7. **Keep certificates short**, such as 30 days. A box renews after two thirds of the time.
   One that was off for longer needs a new join code.
8. **Treat reports as claims.** A box that was taken over can send anything.

If a reverse proxy ends TLS in front of the control center, it must check the client
certificate, and remove any header of the same name that a client sends.

Changing the authority means that every box has to join again.

`tests/control_center.py` is a small working example.
