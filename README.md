# 飞牛影视入库

面向家庭局域网的单页应用。用爱盼查找百度分享，查看实际文件，手动确认、转存百度网盘，再把所选文件下载到飞牛 NAS。

## 在飞牛 fnOS 部署

1. 从 GitHub 下载源码 ZIP 并在飞牛上解压。准备一个可写的本地影视目录。
2. 将项目内的 .env.example 复制为 .env，填写下面的选项。

| 配置 | 用途 |
| --- | --- |
| NAS_BIND_IP | 飞牛的局域网 IP |
| NAS_WEB_PORT | 页面端口，默认 8088 |
| NAS_MEDIA_DIR | 飞牛影视根目录的绝对路径，例如 /vol1/1000/影视 |
| NAS_WEB_PASSWORD | 页面密码，至少 8 个字符。登录用户名为 admin |
| AIPAN_HTTPS_PROXY | 可选。给爱盼搜索设置飞牛能访问的出站代理 |

容器以 UID 1000 运行。请给该用户影视目录的写入权限。下载的临时文件和最终文件都在这个挂载内，使用支持硬链接的本地文件系统，例如 Btrfs 或 ext4。

### 使用预构建镜像

Docker 镜像源出现 401 或连接超时时，可以直接导入镜像。用 uname -m 查看飞牛架构，在 [v1.0.1 发布页](https://github.com/Azurefly/feiniu-tv-baidu-download/releases/tag/v1.0.1) 下载对应的 tar.gz。x86_64 选 amd64，aarch64 选 arm64。把压缩包和已填写的 .env 放在项目目录。

```bash
arch=amd64  # ARM 飞牛改成 arm64
sudo docker load -i "feiniu-tv-baidu-download-linux-$arch.tar.gz"
image=$(sudo docker compose --env-file .env config --images)
sudo docker tag "feiniu-tv-baidu-download:1.0.1-$arch" "$image"
sudo docker compose --env-file .env up -d --no-build --pull never
```

此方式无需在飞牛上拉取基础镜像或构建。首次启动时，容器从百度官方 CDN 安装经过校验的 bdpan CLI，并写入持久卷。爱盼搜索和百度网盘操作需要网络。

### 从源码构建

可访问 Docker 镜像源时，在项目目录用 sudo docker compose --env-file .env up -d --build 启动，也可用飞牛 Docker 的 Compose 项目功能启动。

启动后打开 http://飞牛局域网IP:8088，用 admin 和页面密码登录。页面只绑定配置的局域网 IP。

首次点击「连接百度网盘」，用飞牛上已经登录的**同一个百度账号**确认官方授权。授权页会在单独的浏览器标签中打开。回到本页点击「我已完成授权」。官方 bdpan 的授权与飞牛百度网盘套件的会话独立，之后的搜索、浏览分享目录、转存、下载、重试和状态查看都在本页完成。

## 飞牛无法连接爱盼

如果爱盼搜索提示 HTTPS 握手失败，且飞牛宿主机访问爱盼也返回 curl 35 / HTTP 000，可让搜索通过你已有的代理出站。代理需要允许飞牛的地址访问。填入路由器或代理设备的局域网地址和代理端口。

```dotenv
AIPAN_HTTPS_PROXY=http://192.168.1.20:7890
```

SOCKS 代理可使用 socks5h://。修改 .env 后，用原部署命令重新启动容器。该设置只用于爱盼查询，百度网盘操作按原来的网络路径运行。

## 使用

1. 填节目名、季数、期数。爱盼按节目和季搜索。也可粘贴已有的百度分享链接并输入提取码。
2. 点击「查看文件」。嵌套分享可直接打开子目录，或使用有时间和目录数量上限的「扫描子目录」。
3. 确认复选框。明确匹配的正片上下和加更会预选。「第 7 期加更」与「第 7 期还有加更」属于不同条目。日期命名、同内容多版本等待确认项默认留空。可逐个改选。
4. 点「转存所选」。后台确认本次选中的具体文件出现在百度网盘的应用数据目录后，任务会出现「下载到 NAS」。
5. 确认 NAS 目标子目录，点「下载到 NAS」。下载留在 NAS 后台执行。进度条显示本批已写入的字节和通过校验的文件数。全部文件写入目标目录并通过大小校验后显示 100%。同名目标文件会保留，页面会提示冲突。

转存和下载分开提交。关闭页面后任务继续。服务重启后会恢复转存确认，下载中断的任务可从页面重试未完成文件。百度授权和任务记录存于 Docker 持久卷，媒体文件写入 NAS_MEDIA_DIR。

爱盼是上游站点，遇到接口限流、访问限制或搜索超时时可粘贴已有的百度分享。需要百度账号有权访问相应分享，下载速度和限额以账号和网络实际情况为准。

## 验证

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

测试用模拟网盘验证分期筛选、手动勾选、选择性转存、两步触发、下载进度、落盘校验和失败重试。真实授权与下载需在用户的百度网盘账号及目标 NAS 目录上验证。

- [百度官方 bdpan CLI](https://github.com/baidu-netdisk/bdpan-storage)
- [爱盼项目](https://github.com/unilei/aipan-netdisk-search)
