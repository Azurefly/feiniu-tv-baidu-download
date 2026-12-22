# 飞牛影视入库

在一个网页里搜节目、选期数，转存到百度网盘，再下载到飞牛 NAS。只显示能打开的分享，文件写入 NAS 并校验通过后，进度才到 100%。

**[下载飞牛安装包 ZIP](https://github.com/Azurefly/feiniu-tv-baidu-download/releases/latest/download/feiniu-tv-install.zip)** · 自动识别 x86_64 和 ARM64

## 首次安装

1. 在飞牛上启动 Docker，建好影视目录。把安装包解压到单独的应用目录，例如 `/vol1/1000/feiniu-tv`。
2. SSH 登录飞牛，运行下面的命令。把路径换成 `install.sh` 所在目录，按提示输入飞牛 IP、影视目录和网页密码。

   ```bash
   cd /vol1/1000/feiniu-tv && bash install.sh
   ```

3. 打开终端显示的网址，用 `admin` 和刚设置的密码登录。点右上角「连接百度网盘」，按提示授权。

首次启动需要联网安装百度网盘工具。默认网页端口为 `8088`。

## 怎么下载

例如要看《现在就出发》第 4 季第 7 期，输入节目名、季数和期数，点「搜索」→「查看文件」，核对上、下和加更，点「转存所选」。转存成功后，在「任务」里选好目录，点「下载到 NAS」。

## 已经装过

把新版 ZIP 解压到**原来有 `.env` 的目录**，再运行 `bash install.sh`。保留原目录名和数据卷，脚本会沿用已有配置。

[飞牛原生下载](docs/guide.md#飞牛原生下载) · [搜索代理](docs/guide.md#爱盼搜索代理) · [常见问题](docs/guide.md#常见问题) · [手动安装](docs/guide.md#手动安装)
