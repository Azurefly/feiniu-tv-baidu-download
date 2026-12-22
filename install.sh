#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"

fail() {
    printf '安装未完成。%s\n' "$1" >&2
    exit 1
}

case "$(uname -m)" in
    x86_64|amd64) arch=amd64 ;;
    aarch64|arm64) arch=arm64 ;;
    *) fail "安装包支持 x86_64 和 ARM64 设备。" ;;
esac
archive="feiniu-tv-baidu-download-linux-$arch.tar.gz"
for file in compose.yaml VERSION SHA256SUMS "$archive"; do
    [[ -f "$file" ]] || fail "缺少 $file，请下载并完整解压 feiniu-tv-install.zip。"
done
version=$(<VERSION)
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail "安装包版本无效，请重新下载。"
printf '飞牛影视入库 v%s · %s\n正在校验镜像…\n' "$version" "$arch"
awk -v file="$archive" '$2 == file { print $1 "  " file }' SHA256SUMS | sha256sum -c - ||
    fail "镜像校验失败，请重新下载并解压安装包。"

docker_cmd=(docker)
if ! docker info >/dev/null 2>&1; then
    echo "需要 Docker 管理权限。如果 sudo 提示输入密码，请输入飞牛登录密码。"
    docker_cmd=(sudo docker)
fi
"${docker_cmd[@]}" compose version >/dev/null || fail "请先在飞牛安装并启动 Docker 和 Docker Compose。"

valid_ip() {
    local part
    [[ "$1" != 0.0.0.0 && "$1" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || return 1
    for part in ${1//./ }; do
        (( 10#$part <= 255 )) || return 1
    done
}

# Escape literal values for Compose's double-quoted .env format.
env_value() {
    local value=${2//\\/\\\\}
    value=${value//\"/\\\"}
    printf '%s="%s"\n' "$1" "${value//\$/\$\$}"
}

if [[ -e .env || -L .env ]]; then
    [[ -f .env && -r .env ]] || fail "无法读取已有的 .env，请检查文件权限。"
    echo "已找到 .env，将保留原配置。"
else
    echo "首次安装。如果你正在升级，请按 Ctrl+C 退出，回到原来有 .env 的目录操作。"
    while true; do
        read -r -p '飞牛局域网 IP（例如 192.168.1.20）> ' ip
        valid_ip "$ip" && break
        echo "请输入飞牛的 IPv4 地址，不含端口号。"
    done
    while true; do
        IFS= read -r -p '已有的影视目录（例如 /vol1/1000/影视）> ' media
        [[ "$media" = /* && -d "$media" ]] && break
        echo "找不到这个目录，请填写飞牛上已存在的绝对路径。"
    done
    while true; do
        IFS= read -rs -p '设置网页密码（至少 8 位，输入时不显示）> ' password
        echo
        [[ ${#password} -ge 8 ]] || continue
        IFS= read -rs -p '再输一次网页密码 > ' confirm
        echo
        [[ "$password" == "$confirm" ]] && break
        echo "两次输入不同，请重新设置。"
    done
    (
        umask 077
        set -C
        {
            printf 'NAS_BIND_IP=%s\nNAS_WEB_PORT=8088\n' "$ip"
            env_value NAS_MEDIA_DIR "$media"
            env_value NAS_WEB_PASSWORD "$password"
        } > .env
    )
    unset password confirm
fi

compose=("${docker_cmd[@]}" compose --env-file .env -f compose.yaml)
image=$("${compose[@]}" config --images) || fail "请检查 .env 和项目目录名。"
echo "正在导入镜像并启动服务…"
"${docker_cmd[@]}" load -i "$archive"
"${docker_cmd[@]}" tag "feiniu-tv-baidu-download:$version-$arch" "$image"
"${compose[@]}" up -d --no-build --pull never
address=$("${compose[@]}" port media 8080) || fail "请用 sudo docker compose logs --tail 30 media 查看启动日志。"
printf '\n请在局域网打开 http://%s\n用户名 admin，使用 .env 中设置的网页密码。\n首次启动需要联网安装百度网盘工具，请稍候再访问。\n' "$address"
