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

exec python /app/app.py
