FROM postgres:15-alpine

# Use Alpine's maintained C privilege-drop helper rather than the bundled
# Go binary flagged by CVE-2025-68121. The upstream entrypoint invokes
# gosu postgres <command>; keep that interface and verify the actual uid.
RUN set -eux; \
    apk add --no-cache 'su-exec=0.3-r0'; \
    rm -f /usr/local/bin/gosu /usr/local/bin/su-exec; \
    ln -s /sbin/su-exec /usr/local/bin/gosu; \
    test "$(gosu postgres id -u)" = "$(id -u postgres)"
COPY init.sql /docker-entrypoint-initdb.d/10-supoclip.sql
