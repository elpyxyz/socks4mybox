FROM nginxinc/nginx-unprivileged:1.30-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --chmod=755 remove-old-socket.sh /docker-entrypoint.d/
COPY public /usr/share/nginx/html
# The volume mounted here takes over its owner when it is first created.
USER root
RUN install -d -o nginx -m 755 /run/webui
USER nginx
