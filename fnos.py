import json
import os
import re
import subprocess
import time
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from catalog import ServiceError, parse_file

PROVIDER = "fnos"
TASK_ID = re.compile(r"[A-Za-z0-9_-]{1,96}")


class DownloadStopped(Exception):
    pass


def records(data):
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        for field in ("list", "items", "tasks", "taskList", "records", "data"):
            value = data.get(field)
            if isinstance(value, (list, dict)):
                result = records(value)
                if result or isinstance(value, list):
                    return result
        if "status" in data or "fs_id" in data:
            return [data]
    return []


def task_id(data):
    if not isinstance(data, dict):
        return ""
    for key in ("taskId", "taskid", "task_id", "id"):
        value = str(data.get(key) or "")
        if TASK_ID.fullmatch(value):
            return value
    return ""


def integer(value, fallback=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


class FnOS:
    def __init__(self):
        self.host = os.getenv("FNOS_HOST", "").strip()
        self.port = integer(os.getenv("FNOS_PORT", "5667"))
        self.binary = os.getenv("FNOS_CLI", "fnos-cli")
        self.tls_insecure = os.getenv("FNOS_TLS_INSECURE") == "1"
        self.profile = "media"

    @property
    def enabled(self):
        return bool(self.host)

    def run(self, *args, timeout=22, write=False):
        if not self.enabled or not 1 <= self.port <= 65535:
            raise ServiceError("请先配置飞牛访问地址。", 409)
        command = [
            self.binary, "--host", self.host, "--port", str(self.port),
            "--scheme", "https", "--profile", self.profile,
        ]
        if self.tls_insecure:
            command.append("--tls-insecure")
        command.extend(args)
        try:
            call = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired as error:
            raise ServiceError("飞牛原生网盘请求超时。", 504, ambiguous=write) from error
        except (OSError, UnicodeError) as error:
            raise ServiceError("无法运行飞牛官方 CLI。", 503) from error
        if call.returncode:
            detail = (call.stderr + call.stdout).lower()
            if args[0] == "login" and "--code" in args and any(
                word in detail for word in ("pending", "expired", "invalid_grant", "invalid code", "过期")
            ):
                raise ServiceError("授权码已失效或与当前入口不匹配。请重新获取飞牛授权入口。", 400)
            if "403" in detail or "insufficient scope" in detail:
                raise ServiceError("飞牛拒绝访问百度网盘。请在飞牛授权管理中确认百度网盘权限。", 403)
            if "401" in detail or any(word in detail for word in ("not logged in", "no session", "saved fnos session", "未登录", "重新登录")):
                raise ServiceError("请先完成飞牛百度网盘授权。", 401)
            if any(word in detail for word in ("certificate", "x509", "证书")):
                raise ServiceError("无法验证飞牛 HTTPS 证书，请检查飞牛地址和证书配置。", 502)
            if "secret" in detail or "keyring" in detail or "dbus" in detail:
                raise ServiceError("飞牛授权安全存储不可用，请检查容器日志。", 503)
            raise ServiceError("飞牛原生网盘操作未能确认。请检查授权、路径和飞牛百度网盘应用。", ambiguous=write)
        try:
            data = json.loads(call.stdout)
        except ValueError as error:
            raise ServiceError("飞牛返回的数据无法识别。", ambiguous=write) from error
        if isinstance(data, dict):
            if data.get("errno") not in {None, 0, "0"} or data.get("code") not in {None, 0, "0", 200, "200"}:
                if str(data.get("code")) in {"401", "2000"} or str(data.get("errno")) == "-6":
                    raise ServiceError("请在飞牛百度网盘应用里确认账号授权。", 401)
                raise ServiceError("飞牛原生网盘请求失败。请检查下载目录权限和账号。")
            return data.get("data", data)
        return data

    def status(self):
        if not self.enabled:
            return {"enabled": False, "authorized": False}
        try:
            data = self.run("baidu-netdisk", "status", timeout=12)
        except ServiceError as error:
            return {"enabled": True, "authorized": False, "message": str(error)}
        if not isinstance(data, dict):
            return {"enabled": True, "authorized": False, "message": "飞牛授权状态无法识别。"}
        entitlement = data.get("iot") or {}
        return {
            "enabled": True, "authorized": data.get("authorized") is True,
            "device_vip": isinstance(entitlement, dict) and str(entitlement.get("is_iot_svip")) == "1",
        }

    def authorize(self):
        result = self.run("login", "--authorize-only", "--device-name", "飞牛影视入库")
        link = result.get("authorization_url") if isinstance(result, dict) else None
        try:
            parsed = urlsplit(link)
            if (
                isinstance(link, str) and parsed.scheme == "https" and parsed.hostname
                and parsed.hostname.casefold() == self.host.casefold() and (parsed.port or 443) == self.port
                and not parsed.username and parsed.path == "/signin"
            ):
                return {"authorization_url": link}
        except (ValueError, TypeError):
            pass
        raise ServiceError("飞牛没有返回有效的授权入口。")

    def finish_authorization(self, code):
        if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9_-]{3,200}", code.strip()):
            raise ServiceError("请输入飞牛页面提供的一次性授权码。", 400)
        data = self.run("login", "--code", code.strip())
        if not isinstance(data, dict) or not data.get("token_persisted") or not data.get("refresh_token_persisted"):
            raise ServiceError("飞牛授权凭据未能写入安全存储。")
        return self.status()

    def resolve_file(self, item):
        remote = PurePosixPath(item["remote"])
        for raw in records(self.run("baidu-netdisk", "ls", str(remote.parent), "--limit", "1000")):
            file = parse_file(raw)
            if file and file["path"] == str(remote) and file["size"] == item["size"] and not file["directory"]:
                return file["id"]
        raise ServiceError("飞牛百度网盘找不到这份已转存文件。请确认原生应用和转存使用同一账号。", 409)

    def find_task(self, ref, host_dir, name):
        expected_path = str(PurePosixPath(host_dir) / name)
        for state in ("running", "completed"):
            for page in range(1, 51):
                data = self.run(
                    "baidu-netdisk", "task", "list", "--transfer", "download",
                    "--state", state, "--page", str(page),
                )
                rows = records(data)
                for row in rows:
                    candidate = task_id(row)
                    path = row.get("targetPath") or row.get("target_path")
                    saved = row.get("savePath") or row.get("save_path")
                    if candidate and (candidate == ref if ref else path == host_dir or saved in {host_dir, expected_path}):
                        return row
                if len(rows) < 200:
                    break
        return None

    def download(self, item, host_dir, control, publish):
        native = item.setdefault("native", {})
        if not native.get("submitted"):
            if control.is_set():
                raise DownloadStopped()
            identifier = self.resolve_file(item)
            native.update(submitted=True, host_dir=host_dir)
            publish()
            try:
                data = self.run("baidu-netdisk", "download", host_dir, identifier, "--conflict", "fail", "--yes", write=True)
            except ServiceError as error:
                if not error.ambiguous:
                    native.clear()
                    publish()
                    raise
            else:
                if (identifier := task_id(data)):
                    native["task_id"] = identifier
                    publish()
        deadline = time.monotonic() + 86400
        discovery_deadline = time.monotonic() + 38
        resume = True
        pause_sent = False
        while time.monotonic() < deadline:
            row = self.find_task(native.get("task_id"), host_dir, item["name"])
            if row is None:
                if time.monotonic() >= discovery_deadline:
                    raise ServiceError("暂未查到对应的飞牛下载任务。可稍后重试检查，原任务记录已保留。")
            else:
                identifier = task_id(row)
                status = integer(row.get("status"), -1)
                native["task_id"] = identifier
                discovery_deadline = time.monotonic() + 38
                item["received"] = max(0, min(item["size"], integer(row.get("currentSize", row.get("current_size")))))
                if status == 5:
                    native.update(terminal=True, completed=True)
                    publish()
                    return
                if status == 6:
                    native["terminal"] = True
                    publish()
                    error = integer(row.get("failCode", row.get("fail_code", 0)))
                    raise ServiceError(f"飞牛下载失败（错误码 {error}）。" if error else "飞牛下载任务失败。")
                if status == 4:
                    if control.is_set() or not resume:
                        publish()
                        raise DownloadStopped()
                    self.run("baidu-netdisk", "task", "resume", identifier, "--yes", write=True)
                    resume = False
                elif control.is_set() and not pause_sent:
                    self.run("baidu-netdisk", "task", "pause", identifier, "--yes", write=True)
                    pause_sent = True
                publish()
            time.sleep(1.5)
        raise ServiceError("飞牛下载仍在进行。可以稍后继续检查任务。")

    def cancel(self, item):
        native = item.get("native")
        if not native or not native.get("submitted") or native.get("terminal"):
            return
        row = self.find_task(native.get("task_id"), native["host_dir"], item["name"])
        if not row and not native.get("task_id"):
            raise ServiceError("暂时无法确认飞牛原生任务，请稍后再删除。", 409)
        if row and integer(row.get("status"), -1) not in {5, 6}:
            ref = task_id(row)
            self.run("baidu-netdisk", "task", "cancel", ref, "--yes", write=True)
            for _ in range(5):
                time.sleep(1)
                result = self.find_task(ref, native["host_dir"], item["name"])
                if result is None or integer(result.get("status"), -1) in {5, 6}:
                    break
            else:
                raise ServiceError("飞牛尚未确认取消下载，请稍后重试。", 409)
        native["terminal"] = True
