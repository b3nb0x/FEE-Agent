FROM caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
# Ein neues Volume übernimmt diese Rechte. Darin liegt der private Schlüssel der CA.
RUN chown 1000:1000 /data/caddy && chmod 700 /data/caddy
COPY --chmod=444 Caddyfile /etc/caddy/Caddyfile
USER 1000:1000
