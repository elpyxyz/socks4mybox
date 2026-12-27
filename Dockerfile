FROM python:3.14-alpine AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
# The volumes mounted here take over these owners when they are first created.
# openssl makes the key for the control center.
RUN apk add --no-cache openssl \
    && adduser -D -H -u 10001 socks \
    && install -d -o socks -m 700 /data \
    && install -d -o socks -m 755 /run/socks4mybox \
    && install -d -m 700 /tunnel \
    && install -d -o socks -g root -m 770 /run/tunnel
COPY socks4mybox ./socks4mybox
# With a strict umask, only the owner may read the files of the checkout.
RUN chmod -R a+rX socks4mybox

# As root, but without any right except to change the network of its container.
FROM base AS tunnel
RUN apk add --no-cache iproute2-minimal wireguard-tools-wg
ENTRYPOINT ["python", "-m", "socks4mybox.tunnel"]

FROM base AS proxy
USER socks
ENTRYPOINT ["python", "-m", "socks4mybox"]
