# 飞牛影视入库

一个页面搜节目、选剧集、转存百度网盘、下载到飞牛 NAS。

## 一条命令安装或升级

启动 Docker，在飞牛 SSH 终端粘贴运行。

```bash
bash -c "$(curl -fsSL https://github.com/Azurefly/feiniu-tv-baidu-download/releases/latest/download/setup.sh)"
```

首次按提示设置影视目录和网页密码，打开终端显示的网址，用 `admin` 登录。升级会自动识别原部署，保留已有配置。

[连不上 GitHub？用 ZIP 安装](docs/guide.md#zip-安装) · [使用指南](docs/guide.md) · [常见问题](docs/guide.md#常见问题)
