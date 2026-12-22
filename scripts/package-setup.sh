#!/usr/bin/env bash
# Run in the release directory. Include the small files in the launcher so
# switching "latest" mid-install cannot mix different releases.
set -euo pipefail
cat <<'HEADER'
#!/usr/bin/env bash
install_release() (
set -euo pipefail
bundle=$(mktemp -d)
trap 'rm -rf -- "$bundle"' EXIT
HEADER
for file in VERSION SHA256SUMS compose.yaml install.sh; do
    printf 'cat > "$bundle/%s" <<\x27END_FILE\x27\n' "$file"
    cat "$file"
    printf 'END_FILE\n'
done
cat <<'FOOTER'
bash "$bundle/install.sh" --online
)
install_release
FOOTER
