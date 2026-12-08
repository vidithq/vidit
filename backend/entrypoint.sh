#!/bin/sh
# One command per role: a host only chooses which one to run, when and where
# (docs/engineering.md, Backend roles). Any other argument list runs as is,
# so `docker run <image> alembic history` and platform start commands that
# still name a script keep working.
set -eu

role="${1:-api}"
[ "$#" -gt 0 ] && shift

case "$role" in
    api)
        # Proxy headers let uvicorn read the request scheme from
        # X-Forwarded-Proto behind a reverse proxy. Scope trust with
        # UVICORN_FORWARDED_ALLOW_IPS (for example 127.0.0.1 or the proxy
        # subnet CIDR). Setting UVICORN_FORWARDED_ALLOW_IPS empty, or setting
        # TRUSTED_PROXY_HOPS=0 without UVICORN_FORWARDED_ALLOW_IPS, disables
        # proxy header processing completely so a directly exposed API ignores
        # client-sent forwarded headers.
        #
        # When behind a proxy, rate limits route through
        # app.ratelimit._client_ip (CLIENT_IP_HEADER when set, otherwise the
        # right-most trusted X-Forwarded-For hop).
        if [ -n "${UVICORN_FORWARDED_ALLOW_IPS+x}" ] && [ -z "$UVICORN_FORWARDED_ALLOW_IPS" ]; then
            exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" \
                --no-proxy-headers
        elif [ "${TRUSTED_PROXY_HOPS:-1}" = "0" ] && [ -z "${UVICORN_FORWARDED_ALLOW_IPS+x}" ]; then
            exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" \
                --no-proxy-headers
        else
            exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" \
                --proxy-headers --forwarded-allow-ips="${UVICORN_FORWARDED_ALLOW_IPS:-*}"
        fi
        ;;
    migrate)
        exec alembic upgrade head
        ;;
    worker)
        exec python scripts/run_import_worker.py
        ;;
    sync-conflicts)
        exec python scripts/sync_conflicts.py
        ;;
    *)
        exec "$role" "$@"
        ;;
esac
