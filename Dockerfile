FROM python:3.14-alpine
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY socks4mybox ./socks4mybox
# The volumes mounted here take over these owners when they are first created.
RUN adduser -D -H -u 10001 socks \
    && install -d -o socks -m 700 /data \
    && install -d -o socks -m 755 /run/socks4mybox
USER socks
ENTRYPOINT ["python", "-m", "socks4mybox"]
