#!/bin/sh
# Serves CGP (cgp-serve), or runs the command given instead, in the timezone
# TZ, as the user PUID:PGID (1000:1000 by default). Started as root, it gives the image's
# 'cgp' user those IDs and drops to it; started as another user (docker run
# --user), it runs as that user.
set -e

[ $# -gt 0 ] || set -- cgp-serve

# TZ, e.g. Australia/Brisbane, sets the timezone of rrdtool's images and the
# logs. /etc/localtime follows it, for anything that reads that instead. An
# empty TZ (e.g. an unset variable in compose) means /etc/localtime's.
if [ -z "${TZ:-}" ]; then
    unset TZ
elif [ -f "/usr/share/zoneinfo/$TZ" ]; then
    if [ "$(id -u)" = 0 ]; then
        # fails when /etc/localtime is mounted from the host: TZ still wins
        ln -sf "/usr/share/zoneinfo/$TZ" /etc/localtime 2>/dev/null && echo "$TZ" >/etc/timezone || true
    fi
else
    case "$TZ" in
        # a POSIX timezone, e.g. AEST-10
        *[0-9]*) ;;
        *)
            echo "TZ='$TZ' isn't a timezone in /usr/share/zoneinfo (e.g. Australia/Brisbane), using /etc/localtime's" >&2
            unset TZ
            ;;
    esac
fi

if [ "$(id -u)" = 0 ]; then
    PUID=${PUID:-1000}
    PGID=${PGID:-1000}
    case "$PUID:$PGID" in
        *[!0-9:]* | :* | *:) echo "PUID and PGID must be numbers, not '$PUID' and '$PGID'" >&2; exit 1 ;;
    esac
    if [ "$(id -u cgp)" != "$PUID" ] || [ "$(id -g cgp)" != "$PGID" ]; then
        groupmod --non-unique --gid "$PGID" cgp
        usermod --non-unique --uid "$PUID" --gid "$PGID" cgp
        # rrdtool's font cache, which it refreshes when fonts change
        chown -R cgp:cgp /var/cache/fontconfig
    fi
    export HOME=/home/cgp USER=cgp
    exec setpriv --reuid=cgp --regid=cgp --init-groups -- "$@"
fi

exec "$@"
