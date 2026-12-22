#!/usr/bin/env bash
set -euo pipefail
bundle=$(cd -- "$(dirname -- "$0")" && pwd -P)
online=false
[[ ${1:-} == --online ]] && online=true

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
for file in compose.yaml VERSION SHA256SUMS; do
    [[ -f "$bundle/$file" ]] || fail "缺少 $file，请下载并完整解压 feiniu-tv-install.zip。"
done
version=$(<"$bundle/VERSION")
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail "安装包版本无效，请重新下载。"
printf '飞牛影视入库 v%s · %s\n' "$version" "$arch"

verify_image() {
    local expected
    echo "正在校验镜像…"
    expected=$(awk -v file="$archive" '$2 == file { print $1 }' "$bundle/SHA256SUMS")
    [[ "$expected" =~ ^[a-f0-9]{64}$ && -f "$image_file" ]] &&
        [[ "$(sha256sum < "$image_file" | cut -d' ' -f1)" == "$expected" ]] ||
        fail "镜像缺失或校验失败，请重新下载。"
}

image_file="$bundle/$archive"
if ! $online; then verify_image; fi
docker_cmd=(docker)
if ! docker info >/dev/null 2>&1; then
    echo "需要 Docker 管理权限。如果 sudo 提示输入密码，请输入飞牛登录密码。"
    docker_cmd=(sudo docker)
fi
"${docker_cmd[@]}" compose version >/dev/null || fail "请先在飞牛安装并启动 Docker 和 Docker Compose。"

is_project() {
    [[ -f "$1/compose.yaml" && -f "$1/.env" ]] &&
        grep -q 'NAS_MEDIA_DIR' "$1/compose.yaml" &&
        grep -q 'NAS_WEB_PASSWORD' "$1/compose.yaml" &&
        grep -q 'media-data:/data' "$1/compose.yaml"
}

choose_project() {
    local records name dir found="" found_name=""
    # A stopped Compose container still remembers the original project and volume.
    records=$("${docker_cmd[@]}" ps -a --filter label=com.docker.compose.service=media \
        --format '{{.Label "com.docker.compose.project"}}{{"\t"}}{{.Label "com.docker.compose.project.working_dir"}}') ||
        fail "无法读取 Docker 项目，请确认飞牛 Docker 正在运行。"
    while IFS=$'\t' read -r name dir; do
        [[ "$dir" == /* && -n "$name" ]] || continue
        is_project "$dir" || continue
        if is_project "$PWD" && [[ ! "$dir" -ef "$PWD" ]]; then continue; fi
        if [[ -n "$found" && ( "$dir" != "$found" || "$name" != "$found_name" ) ]]; then
            fail "找到了多个部署，请进入要升级的 .env 所在目录，再运行同一条命令。"
        fi
        found=$dir
        found_name=$name
    done <<< "$records"
    if [[ -n "$found" ]]; then
        project=$found
        project_name=$found_name
    elif is_project "$PWD"; then
        project=$PWD
    else
        project="$base/feiniu-tv"
    fi
    if [[ -e "$project/compose.yaml" && ! -e "$project/.env" ]] &&
       cmp -s "$bundle/compose.yaml" "$project/compose.yaml" && [[ ! -L "$project/compose.yaml" && ! -L "$project/.env" ]]; then
        return 0  # Previous first install stopped before credentials were entered.
    fi
    if [[ -e "$project/compose.yaml" || -e "$project/.env" ]]; then
        is_project "$project" || fail "$project 中已有其他配置，请核对安装位置。"
        [[ ! -L "$project/compose.yaml" && ! -L "$project/.env" ]] || fail "配置文件是符号链接，请使用手动升级。"
        # Only run known project definitions. Leave local Compose edits alone.
        if ! cmp -s "$bundle/compose.yaml" "$project/compose.yaml"; then
            case "$(sha256sum < "$project/compose.yaml" | cut -d' ' -f1)" in
                57ac68ba8faf7c6a3812dddcf4ea1def736a39336e360e36fcdd22db90b1d30e|\
                cde344cf6d0d980c1b459396e2dc4563746507120a424d7dfc5743be9500b4da) ;; # v1.0.0/1
                *) fail "$project/compose.yaml 有自定义改动，已保留原文件。请按手动安装说明升级。" ;;
            esac
        fi
    fi
}

project_name=""
project=$bundle
base="/vol1/$(id -u)"
[[ -d "$base" && -w "$base" ]] || base="$HOME"
if $online; then
    choose_project
    printf '应用目录 %s\n' "$project"
    mkdir -p -- "$project"
    image_file=$(mktemp "$project/.image.XXXXXXXX")
    trap 'rm -f -- "$image_file"' EXIT
    echo "正在下载 $arch 镜像…"
    curl -fL --progress-bar --retry 2 --connect-timeout 15 --max-time 900 \
        "https://github.com/Azurefly/feiniu-tv-baidu-download/releases/download/v$version/$archive" \
        -o "$image_file" || fail "下载失败，请检查飞牛到 GitHub 的网络，或使用 ZIP 安装包。"
    verify_image
fi
cd -- "$project"
if $online && [[ ! -e compose.yaml ]]; then
    (set -C; cat "$bundle/compose.yaml" > compose.yaml)
fi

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
    read -r _ _ ip _ <<< "${SSH_CONNECTION:-}"
    if ! $online || [[ ! "$ip" =~ ^(192\.168\.|10\.|172\.(1[6-9]|2[0-9]|3[01])\.) ]]; then
        ip=""
    fi
    while ! valid_ip "$ip"; do
        read -r -p '飞牛局域网 IP（例如 192.168.1.20）> ' ip
        valid_ip "$ip" || echo "请输入飞牛的 IPv4 地址，不含端口号。"
    done
    printf '网页地址 http://%s:8088\n' "$ip"
    while true; do
        if [[ -d "$base/影视" ]]; then
            IFS= read -r -p "影视目录（回车使用 $base/影视）> " media
            media=${media:-"$base/影视"}
        else
            IFS= read -r -p '已有的影视目录（例如 /vol1/1000/影视）> ' media
        fi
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
if [[ -n "$project_name" ]]; then compose+=(-p "$project_name"); fi
image=$("${compose[@]}" config --images) || fail "请检查 .env 和项目目录名。"
echo "正在导入镜像并启动服务…"
"${docker_cmd[@]}" load -i "$image_file"
"${docker_cmd[@]}" tag "feiniu-tv-baidu-download:$version-$arch" "$image"
"${compose[@]}" up -d --no-build --pull never
address=$("${compose[@]}" port media 8080) || fail "请用 sudo docker compose logs --tail 30 media 查看启动日志。"
if $online; then
    echo "正在检查网页，首次启动需要联网安装百度网盘工具…"
    if ! curl -fsS --noproxy '*' --retry 8 --retry-all-errors --retry-delay 3 --max-time 3 \
        "http://$address/health" -o /dev/null 2>/dev/null; then
        printf '网页暂未就绪。请稍后刷新，或在 %s 运行 sudo docker compose logs --tail 30 media 查看详情。\n' "$project"
    fi
else
    echo "首次启动需要联网安装百度网盘工具，请稍候再访问。"
fi
printf '\n请在局域网打开 http://%s\n用户名 admin，密码为你设置的网页密码。\n' "$address"
