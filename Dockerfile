FROM python:3.11-slim
ARG BDPAN_SKILL_COMMIT=68cf5c7ba3246036ca350af96d4123de459c22b3
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    HOME=/data BDPAN_CONFIG_DIR=/data/bdpan \
    NAS_DATA_DIR=/data NAS_DOWNLOAD_ROOT=/media FNOS_CLI_CONFIG_DIR=/data/fnos \
    PATH="/data/.local/bin:${PATH}" \
    BDPAN_LOGIN_SCRIPT=/opt/baidu-drive/scripts/login.sh
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl dbus gnome-keyring && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 1000 --no-create-home --shell /usr/sbin/nologin nasmedia \
    && mkdir -p /data /media && chown 1000:1000 /data /media
RUN set -eu; \
    origin="https://raw.githubusercontent.com/baidu-netdisk/bdpan-storage/${BDPAN_SKILL_COMMIT}/skills/baidu-drive"; \
    mkdir -p /opt/baidu-drive/scripts; \
    curl -fsSL "${origin}/scripts/install.sh" -o /opt/baidu-drive/scripts/install.sh; \
    curl -fsSL "${origin}/scripts/login.sh" -o /opt/baidu-drive/scripts/login.sh; \
    curl -fsSL "${origin}/VERSION" -o /opt/baidu-drive/VERSION
RUN set -eu; \
    case "$(uname -m)" in \
      x86_64) asset=linux-x64; checksum=f3233408662bf667355135771ce0d6db856ef334f16c5a552a53970976ffdc79 ;; \
      aarch64) asset=linux-arm64; checksum=db7d7a1ecac51bf1213b1b3a7eee77e14b5d16604ace00f83ba6587dad649ebc ;; \
      *) echo 'Unsupported architecture for fnos-cli'; exit 1 ;; \
    esac; \
    curl -fsSL "https://github.com/fnnas-labs/fnos-cli-skill/releases/download/v0.6.2/fnos-cli-0.6.2-$asset.gz" -o /tmp/fnos-cli.gz; \
    printf '%s  %s\n' "$checksum" /tmp/fnos-cli.gz | sha256sum -c -; \
    gzip -dc /tmp/fnos-cli.gz > /usr/local/bin/fnos-cli; \
    chmod 755 /usr/local/bin/fnos-cli; rm /tmp/fnos-cli.gz; \
    mkdir -p /usr/local/share/doc/fnos-cli; \
    curl -fsSL https://github.com/fnnas-labs/fnos-cli-skill/releases/download/v0.6.2/fnnas-labs-fnos-cli-0.6.2.tgz -o /tmp/fnos-package.tgz; \
    printf '%s\n' '19f28e0b42e399e9c790f9c8c3ad904fbac4be6c283d51c37e1c3f9713da7f66  /tmp/fnos-package.tgz' | sha256sum -c -; \
    tar -xOzf /tmp/fnos-package.tgz package/LICENSE > /usr/local/share/doc/fnos-cli/LICENSE; \
    rm /tmp/fnos-package.tgz; \
    fnos-cli --version
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py catalog.py jobs.py fnos.py start.sh ./
COPY static ./static
USER nasmedia
EXPOSE 8080
CMD ["bash", "/app/start.sh"]
