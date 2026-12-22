# 使用与排查

[返回首页](../README.md) · [搜索和下载](#搜索和下载) · [飞牛原生下载](#飞牛原生下载) · [常见问题](#常见问题) · [手动安装](#手动安装)

## 安装和升级

飞牛启动 Docker 后，复制[首页的命令](../README.md#一条命令安装或升级)到 SSH 终端运行。脚本从本项目的 GitHub Release 下载当前机型对应的镜像，校验后导入。无需从 Docker Hub 拉取镜像。首次启动仍需联网安装百度网盘工具。

- **首次安装**会优先用 SSH 连接的飞牛局域网 IP。无法识别时按提示填写。选择已有的影视目录，设置至少 8 位的网页密码。若 `sudo` 询问密码，输入飞牛登录密码。默认端口为 `8088`。
- **升级**使用同一条命令。脚本会查找现有 Docker Compose 容器，保留原项目名和 `.env`。如果容器已删除或有多个部署，先进入目标 `.env` 和 `compose.yaml` 所在的目录再运行。若预期升级却提示首次安装，请按 Ctrl+C 退出并检查目录。
- **配置位置**会显示在终端。新安装优先使用飞牛的 `/vol1/用户编号/feiniu-tv`，该用户目录不可写时使用 `$HOME/feiniu-tv`。需要改代理或启用飞牛原生下载时，编辑其中的 `.env`。

## ZIP 安装

如果飞牛无法访问 GitHub，可在电脑上[下载安装包](https://github.com/Azurefly/feiniu-tv-baidu-download/releases/latest/download/feiniu-tv-install.zip)，完整解压到飞牛。首次安装选一个独立的应用目录，升级时解压到原来的 `.env` 所在目录。在飞牛终端进入包含 `install.sh` 的目录，运行 `bash install.sh`。

## 搜索和下载

1. **首次连接百度网盘**。点击右上角「连接百度网盘」，依次选择「同意并获取授权入口」和「打开百度授权页」。使用自己的百度账号确认授权，回到应用点击「我已完成授权」。这一步用于浏览和转存分享。
2. **搜索并打开分享**。填节目名称、季数和期数。爱盼按节目和季搜索，应用同时检查最多 3 条分享。百度网盘能读取根目录首页，且有可进入的目录或可勾选的文件时，结果就会出现。可以直接点「查看文件」，弹窗内按期筛选。检查只读取目录，不会转存或下载。已有链接可用「粘贴百度分享」打开，缺少提取码时可在弹窗补填。
3. **确认文件**。在弹窗内点「打开」进入子目录，点「返回上一级」或目录路径返回。切换目录会保留勾选。以《现在就出发》第 4 季第 7 期为例，明确匹配的第 7 期正片上、下和加更会预选。日期命名或同一内容有多个版本时，请查看「待确认」并手动勾选。
4. **转存后下载**。点「转存所选」后，页面切到「任务」标签。等任务显示「已转存 · 待下载」，确认 NAS 目标子目录，再点「下载到 NAS」。目标子目录相对于 `NAS_MEDIA_DIR`，留空时下载到影视根目录。
5. **管理任务**。任务在 NAS 后台运行。下载中可点「停止」，停止后可点「继续」，失败可重试未完成文件。删除任务只移除记录，已保存的文件会保留。进度显示已下载字节和已完成文件数，所有文件写入目标目录并通过大小校验后显示 100%。

## 飞牛原生下载

配置后可把下载交给飞牛的百度网盘应用，使用该应用登录的账号和设备权益。飞牛授权功能需要 fnOS 1.2.0800 或更高版本，原生下载还需要当前系统的授权网关支持百度网盘应用接口。[飞牛授权说明](https://help.fnnas.com/articles/v1/settings/authorize) · [百度网盘接口说明](https://github.com/fnnas-labs/fnos-cli-skill/blob/main/skills/fnos-cli/reference/baidu-netdisk.md)

1. 在飞牛应用中心安装并登录「百度网盘」，使用与本页转存相同的百度账号。`NAS_MEDIA_DIR` 填实际存储路径，例如 `/vol1/1000/影视`。
2. 在 `.env` 增加下面两项。`FNOS_PORT` 使用飞牛**管理页面的 HTTPS 端口**，示例中的 `5667` 按实际设置替换。然后执行 `sudo docker compose --env-file .env up -d --no-build --pull never` 应用配置。

   ```dotenv
   FNOS_HOST=192.168.1.20
   FNOS_PORT=5667
   ```

3. 打开本页右上角的百度网盘弹窗，在「飞牛原生下载」区域点击「获取飞牛授权入口」，再点「打开飞牛授权页」。在飞牛页面勾选「百度网盘」权限，复制一次性授权码，回到弹窗填入并点击「完成飞牛授权」。请在 5 分钟内完成。
4. 看到「已连接」后即可提交下载。如果显示「飞牛设备会员权益有效」，说明飞牛接口确认当前设备有会员权益。实际下载速度以任务和网络表现为准。

留空 `FNOS_HOST` 时，由 `bdpan` 下载。`FNOS_KEYRING_PASSWORD` 可在首次原生授权前设置，默认使用 `NAS_WEB_PASSWORD` 解锁容器内的凭据存储。

### 自签 HTTPS 证书

优先使用容器能访问的管理端主机名，并为该主机名配置容器信任的 HTTPS 证书。如果你的局域网飞牛使用自签证书，且你已核实目标设备，可显式设置 `FNOS_TLS_INSECURE=1`，这会跳过容器到飞牛管理端的 HTTPS 证书校验。修改 `.env` 后重新执行启动命令。

## 常见问题

| 现象 | 处理方式 |
| --- | --- |
| 找不到 `install.sh` | 下载 [feiniu-tv-install.zip](https://github.com/Azurefly/feiniu-tv-baidu-download/releases/latest/download/feiniu-tv-install.zip)，完整解压，进入包含 `install.sh` 和 `VERSION` 的文件夹。GitHub 的 Source code 压缩包只包含源码。 |
| 升级时又提示输入 IP | 按 Ctrl+C 退出，检查是否多解压了一层目录。把安装包内的文件放到原来有 `.env` 的那一层，再运行 `bash install.sh`。 |
| 网页打不开 | 首次启动需联网安装百度网盘工具。在安装目录执行 `sudo docker compose logs --tail 30 media` 查看启动情况。如果端口已被占用，把 `.env` 中的 `NAS_WEB_PORT` 改成空闲端口，重新运行 `bash install.sh`。 |
| `NAS_MEDIA_DIR is missing a value` | 在项目目录的 `.env` 填写飞牛上已存在的绝对目录，启动时指定 `--env-file .env`。 |
| 访问 `/var/run/docker.sock` 提示 `permission denied` | 在飞牛 SSH 终端用 `sudo docker compose ...` 执行部署命令。 |
| 构建镜像时，镜像源返回 `401 Unauthorized` 或超时 | 使用上面的预构建镜像部署步骤。 |
| 搜索没有可打开的分享 | 失效、已取消、提取码缺失或错误、根目录为空的分享会被隐藏。如果网盘超时或目录暂时无法验证，请稍后重新搜索。每次搜索都会再次检查分享。若提示授权失效，请在右上角重新连接百度网盘。 |
| 任务一直显示「等待网盘确认」 | 升级到 v1.0.3 或更新版本后会自动重新核对旧任务。约两分钟后仍缺文件时，打开「任务」查看「转存待核实」的目录、文件和提示。处理授权问题或等网盘同步后点击「重新检查转存」，此操作只读取网盘目录。 |
| 爱盼搜索报 HTTPS 握手失败，宿主机访问也出现 `curl (35)` | 给爱盼配置下方的搜索代理，或使用「粘贴百度分享」。 |
| 飞牛授权提示过期或与入口不匹配 | 回到弹窗重新获取入口，打开新入口后在 5 分钟内填回新的授权码。 |
| 飞牛原生接口返回 `403` | 在飞牛「我的账号 → 授权管理」检查百度网盘权限。权限已勾选时，确认当前 fnOS 授权网关支持百度网盘应用接口。[飞牛接口文档](https://github.com/fnnas-labs/fnos-cli-skill/blob/main/skills/fnos-cli/reference/baidu-netdisk.md) |
| 下载提示目标目录已有同名文件 | 检查 NAS 上的现有文件。本项目会保留该文件并报告冲突。 |

### 爱盼搜索代理

在 `.env` 里填写飞牛可访问的代理地址，然后执行 `sudo docker compose --env-file .env up -d --no-build --pull never`。代理只用于爱盼搜索。HTTP 代理使用 `http://`，需要通过代理解析域名的 SOCKS5 代理使用 `socks5h://`。

```dotenv
AIPAN_HTTPS_PROXY=http://192.168.1.10:7890
```

## 手动安装

以下步骤适合需要手动导入镜像或自行构建的用户。已有自定义 Compose 文件时，请先核对并保留你的改动。

准备启用了 Docker Compose 的飞牛 NAS，以及一个已创建的影视目录。容器以 UID `1000` 运行，该用户需要目录写入权限。影视目录应位于支持硬链接的本地文件系统上，例如 Btrfs 或 ext4。

### 1. 下载部署文件

在飞牛的 SSH 终端运行 `uname -m`。从同一个发布版本下载 `compose.yaml`、`SHA256SUMS` 和下表中的镜像压缩包，放到飞牛上的同一项目目录。下面的命令以 [v1.0.5](https://github.com/Azurefly/feiniu-tv-baidu-download/releases/tag/v1.0.5) 为例。

| `uname -m` 输出 | 镜像压缩包 |
| --- | --- |
| `x86_64` | `feiniu-tv-baidu-download-linux-amd64.tar.gz` |
| `aarch64` | `feiniu-tv-baidu-download-linux-arm64.tar.gz` |

### 2. 新建 `.env`

在项目目录新建 `.env`，修改示例 IP、影视目录和密码。用户名为 `admin`，密码至少 8 个字符。完整配置项见 [`.env.example`](../.env.example)。

```dotenv
NAS_BIND_IP=192.168.1.20
NAS_WEB_PORT=8088
NAS_MEDIA_DIR="/vol1/1000/影视"
NAS_WEB_PASSWORD=
```

### 3. 导入镜像并启动

在项目目录运行。ARM 飞牛把 `arch` 改为 `arm64`。使用其他发布版本时，把 `version` 改为对应版本号。

```bash
arch=amd64
version=1.0.5
archive="feiniu-tv-baidu-download-linux-$arch.tar.gz"

sudo docker compose --env-file .env config --quiet &&
  awk -v archive="$archive" '$2 == archive' SHA256SUMS | sha256sum -c - &&
  sudo docker load -i "$archive" &&
  image=$(sudo docker compose --env-file .env config --images) &&
  sudo docker tag "feiniu-tv-baidu-download:$version-$arch" "$image" &&
  sudo docker compose --env-file .env up -d --no-build --pull never
```

从局域网打开 `http://飞牛局域网IP:8088`，用 `admin` 和刚才设置的密码登录。首次启动时，容器需要联网从百度官方 CDN 安装并校验 `bdpan`。

### 升级或从源码构建

- **升级现有部署**。在原项目目录放入新版本的 `compose.yaml`、`SHA256SUMS` 和镜像包，沿用现有 `.env`，按上面的步骤导入并启动。授权和任务记录存放在当前 Compose 项目的 `media-data` 卷，影视文件保存在 `NAS_MEDIA_DIR`。
- **从源码构建**。在源码目录准备 `.env`，执行 `sudo docker compose --env-file .env up -d --build`。构建需要访问基础镜像源及项目依赖的下载地址。

## 开发与测试

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

测试使用模拟网盘覆盖分期筛选、手动勾选、转存、进度、落盘校验、停止和继续。真实下载和设备会员权益可以在自己的飞牛上验证。

[爱盼项目](https://github.com/unilei/aipan-netdisk-search) · [百度官方 bdpan CLI](https://github.com/baidu-netdisk/bdpan-storage)
