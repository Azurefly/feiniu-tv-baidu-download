FROM python:3.11-slim AS baidu
ARG BDPAN_SKILL_COMMIT=68cf5c7ba3246036ca350af96d4123de459c22b3
ENV PATH="/root/.local/bin:${PATH}"
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl && rm -rf /var/lib/apt/lists/*
WORKDIR /tmp/bdpan-install
RUN set -eu; \
    origin="https://raw.githubusercontent.com/baidu-netdisk/bdpan-storage/${BDPAN_SKILL_COMMIT}/skills/baidu-drive"; \
    mkdir -p /opt/baidu-drive/scripts; \
    curl -fsSL "${origin}/scripts/install.sh" -o install.sh; \
    curl -fsSL "${origin}/scripts/login.sh" -o /opt/baidu-drive/scripts/login.sh; \
    curl -fsSL "${origin}/VERSION" -o /opt/baidu-drive/VERSION; \
    bash install.sh --yes; \
    install "$(command -v bdpan)" /opt/baidu-drive/bdpan; \
    /opt/baidu-drive/bdpan transfer select --help --no-check-update

FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    HOME=/data BDPAN_CONFIG_DIR=/data/bdpan \
    NAS_DATA_DIR=/data NAS_DOWNLOAD_ROOT=/media \
    BDPAN_LOGIN_SCRIPT=/opt/baidu-drive/scripts/login.sh
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 1000 --no-create-home --shell /usr/sbin/nologin nasmedia \
    && mkdir -p /data /media && chown 1000:1000 /data /media
COPY --from=baidu /opt/baidu-drive /opt/baidu-drive
RUN ln -s /opt/baidu-drive/bdpan /usr/local/bin/bdpan
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py catalog.py jobs.py ./
COPY static ./static
USER nasmedia
EXPOSE 8080
CMD ["python", "app.py"]
