FROM python:3.14-alpine
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
# The volumes mounted here take over these owners when they are first created.
# openssl makes the key for the control center.
RUN apk add --no-cache openssl \
    && adduser -D -H -u 10001 socks \
    && install -d -o socks -m 700 /data \
    && install -d -o socks -m 755 /run/socks4mybox
COPY socks4mybox ./socks4mybox
# With a strict umask, only the owner may read the files of the checkout.
RUN chmod -R a+rX socks4mybox
USER socks
ENTRYPOINT ["python", "-m", "socks4mybox"]
