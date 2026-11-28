#!/usr/bin/env bash
set -euo pipefail

if ! command -v bdpan >/dev/null 2>&1; then
    install_dir=$(mktemp -d)
    trap 'rm -rf -- "$install_dir"' EXIT
    (
        cd "$install_dir"
        bash /opt/baidu-drive/scripts/install.sh --yes
    )
    rm -rf -- "$install_dir"
    trap - EXIT
fi

if [[ -n "${FNOS_HOST:-}" ]]; then
    if [[ "${1:-}" != --fnos-session ]]; then
        export XDG_RUNTIME_DIR
        XDG_RUNTIME_DIR=$(mktemp -d /tmp/fnos-runtime.XXXXXX)
        exec dbus-run-session -- bash /app/start.sh --fnos-session
    fi
    # The login collection uses the deployment password unless an independent
    # keyring password was supplied before the first authorization.
    printf '%s' "${FNOS_KEYRING_PASSWORD:-${NAS_WEB_PASSWORD:?Missing NAS_WEB_PASSWORD}}" |
        gnome-keyring-daemon --unlock --components=secrets >/dev/null
fi

exec python /app/app.py
