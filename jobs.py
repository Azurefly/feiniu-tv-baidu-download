import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import threading
import time
import unicodedata
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from catalog import ServiceError, entries, parse_file, safe_name
from fnos import PROVIDER, DownloadStopped

ERRORS = {
    -10: "百度网盘空间不足。",
    13003: "分享需要提取码，或提取码不正确。",
    13004: "分享已失效、已取消或不存在。",
    13041: "选择的文件已不属于这个分享。请重新查看目录。",
    13045: "这是当前百度账号自己的分享，请核对分享链接。",
    13061: "选中的文件已经变化。请重新查看目录。",
    13071: "百度网盘正在处理其他转存，请稍后重试。",
    13072: "超出百度网盘的单次转存数量限制。",
    13073: "超出百度网盘的单次转存数量限制。",
    42610: "百度网盘空间不足。",
}


class Baidu:
    def __init__(self):
        self.binary = os.getenv("BDPAN_COMMAND", "bdpan")
        self.login_script = Path(os.getenv("BDPAN_LOGIN_SCRIPT", "/opt/baidu-drive/scripts/login.sh"))
        self.version = os.getenv("BDPAN_SKILL_VERSION", "v1.7.8")

    @staticmethod
    def parse(output, returncode):
        try:
            data = json.loads(output)
        except ValueError as error:
            raise ServiceError("百度网盘工具未返回可识别的结果。", ambiguous=True) from error
        if not isinstance(data, (dict, list)):
            raise ServiceError("百度网盘工具返回了未知结果。", ambiguous=True)
        if isinstance(data, list):
            if returncode:
                raise ServiceError("百度网盘工具执行失败。", ambiguous=True)
            return data
        details = data.get("data", data)
        if not isinstance(details, dict):
            details = {}
        if details.get("status") in {"confirmation_required", "authorization_required", "authorization_pending"}:
            raise ServiceError("请先连接百度网盘，或完成已经发起的百度授权。", 401)
        if details.get("status") == "submitted":
            return details
        codes = (data.get("errno"), details.get("errno"), data.get("code"))
        if returncode or any(code not in (None, 0, "0", "") for code in codes):
            error = str(data.get("error", ""))
            if "token expired" in error.lower() or "授权已过期" in error:
                raise ServiceError("百度网盘授权已过期，请在右上角重新连接百度网盘。", 401)
            codes = (*codes, error)
            detected = re.findall(r"(?<!\d)-?\d{1,7}(?!\d)", " ".join(map(str, codes))[:1200])
            if {"-6", "13998", "13080", "13081"}.intersection(detected):
                raise ServiceError("百度网盘查询权限不足，请检查百度账号授权和权益。", 403, ambiguous=True)
            if "-9" in detected:
                raise ServiceError("百度网盘暂时找不到转存目录。", 404, -9, ambiguous=True)
            baidu_code = next((int(value) for value in detected if int(value) in ERRORS), None)
            if baidu_code:
                raise ServiceError(ERRORS[baidu_code], 422, baidu_code)
            raise ServiceError("百度网盘操作未能确认。请检查授权、空间和分享状态。", ambiguous=True)
        return data.get("data", data)

    def run(self, *args, timeout=30, progress=None):
        command = [
            self.binary, *args, "--json", "--no-check-update",
            "--auth-flow", "cli", "--skill-name", "baidu-drive", "--skill-version", self.version,
        ]
        try:
            with tempfile.TemporaryFile() as output:
                with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL) as process:
                    try:
                        if progress is None:
                            process.wait(timeout)
                        else:
                            deadline = time.monotonic() + timeout
                            while process.poll() is None:
                                if time.monotonic() >= deadline:
                                    raise subprocess.TimeoutExpired(command, timeout)
                                try:
                                    process.wait(timeout=0.75)
                                except subprocess.TimeoutExpired:
                                    progress()
                    except BaseException:
                        if process.poll() is None:
                            process.kill()
                        raise
                    output.seek(0)
                    raw = output.read(12_000_001)
                    if len(raw) > 12_000_000:
                        raise ServiceError("百度网盘返回结果过大，请缩小范围。", ambiguous=True)
        except FileNotFoundError as error:
            raise ServiceError("百度网盘工具未安装，请使用 Docker 部署。", 503) from error
        except subprocess.TimeoutExpired as error:
            raise ServiceError("百度网盘操作超时。", 504, ambiguous=True) from error
        except OSError as error:
            raise ServiceError("无法启动百度网盘工具。", 503) from error
        return self.parse(raw, process.returncode)

    def account(self):
        data = self.run("whoami", timeout=12)
        if not isinstance(data, dict):
            raise ServiceError("无法确认百度网盘授权状态。")
        return {"connected": data.get("authenticated") is True and data.get("has_valid_token") is True}

    def authorize(self, confirmed):
        args = ["bash", str(self.login_script)]
        if confirmed:
            args.append("--confirmed")
        try:
            call = subprocess.run(args, capture_output=True, timeout=25, text=True, stdin=subprocess.DEVNULL)
            response = json.loads(call.stdout)
            data = response["data"]
            status = data["status"]
        except (subprocess.SubprocessError, OSError, ValueError, TypeError, KeyError) as error:
            raise ServiceError("无法获取百度授权状态。请检查容器内的百度网盘工具。") from error
        if status == "authenticated" and not call.returncode and response.get("code") == 0:
            return {"connected": True}
        if status in {"authorization_required", "authorization_pending"}:
            link = data.get("auth_url")
            if isinstance(link, str):
                parsed = urlsplit(link)
                host = parsed.hostname or ""
                if parsed.scheme == "https" and (host == "baidu.com" or host.endswith(".baidu.com")):
                    return {"connected": False, "authorization_url": link}
            return {"connected": False, "pending": True}
        if status == "confirmation_required":
            return {"connected": False}
        raise ServiceError("无法开启百度授权。请确认工具版本和网络连接。")


DOWNLOAD_ACTIVE = {"download_queued", "downloading", "download_stopping", "verifying"}
TRANSFER_CHECK_SECONDS = 120


def cloud_entry(raw, directory):
    """Only accept direct children of the directory requested from the cloud."""
    if not isinstance(raw, dict):
        return None
    path = raw.get("path") or raw.get("remote_path") or raw.get("saved_path")
    if not isinstance(path, str) or not path:
        return None
    visible = path.removeprefix("/")
    if visible.startswith("我的应用数据/bdpan/"):
        path = "/apps/" + visible.removeprefix("我的应用数据/")
    elif not path.startswith("/"):
        path = "/apps/bdpan/" + path if "/" in path else directory + "/" + path
    location = PurePosixPath(path)
    if location.parent != PurePosixPath(directory):
        return None
    name = raw.get("server_filename") or raw.get("name") or location.name
    if name != location.name:
        return None
    return parse_file({**raw, "path": path, "name": name}, require_id=False)


def relative_directory(value):
    if not isinstance(value, str) or len(value) > 480:
        raise ServiceError("NAS 子目录无效。", 400)
    value = value.strip()
    if value and any(not safe_name(part) for part in value.split("/")):
        raise ServiceError("请输入影视目录内的相对路径，路径各层用 / 分隔。", 400)
    return value


def regular_size(path):
    try:
        info = path.lstat()
        return info.st_size if stat.S_ISREG(info.st_mode) else None
    except OSError:
        return None


def inside(root, path):
    if not path.resolve().is_relative_to(root):
        raise ServiceError("目录超出 NAS 影视根目录。", 422)
    return path


class Jobs:
    def __init__(self, data, media, display_root, baidu, fnos):
        self.database = data / "jobs.sqlite3"
        self.media = media.resolve()
        self.display_root = display_root.rstrip("/")
        self.baidu = baidu
        self.fnos = fnos
        self.lock = threading.RLock()
        self.transfer_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="transfer")
        self.download_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="download")
        self.active = set()
        self.download_controls = {}
        self.stop = threading.Event()
        self.monitor = None
        with self.db() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL UNIQUE,
                    created REAL NOT NULL, payload TEXT NOT NULL
                )
            """)
        self.recover()

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.database, timeout=10)) as conn, conn:
            yield conn

    def put(self, job):
        with self.db() as db:
            db.execute("UPDATE jobs SET payload = ? WHERE id = ?", (json.dumps(job, ensure_ascii=False), job["id"]))

    def get(self, key):
        with self.db() as db:
            row = db.execute("SELECT payload FROM jobs WHERE id = ?", (key,)).fetchone()
        if row is None:
            raise ServiceError("找不到这个任务。", 404)
        return json.loads(row[0])

    def list(self):
        with self.db() as db:
            rows = db.execute("SELECT payload FROM jobs ORDER BY created DESC LIMIT 100").fetchall()
        return [json.loads(row[0]) for row in rows]

    def recover(self):
        with self.db() as db:
            rows = db.execute("SELECT payload FROM jobs").fetchall()
        for row in rows:
            job = json.loads(row[0])
            # Older releases stopped polling expired jobs without changing their state.
            if job["state"] == "transferring" or (
                job["state"] == "transfer_pending" and "checked_count" not in job
            ):
                job.update(
                    state="transfer_pending", message="服务已重启，正在核对网盘里的文件。",
                    checked_count=0, check_until=time.time() + TRANSFER_CHECK_SECONDS,
                )
                self.put(job)
            if job["state"] in DOWNLOAD_ACTIVE:
                for item in job["files"]:
                    if item["state"] != "done":
                        item.update(state="failed", error="服务重启，可重试此文件。")
                        if not item.get("native", {}).get("submitted"):
                            item["received"] = 0
                job.update(state="download_failed", message="服务已重启，可以继续检查或重试未完成文件。")
                self.put(job)

    def start_monitor(self):
        if self.monitor is None:
            self.monitor = threading.Thread(target=self.watch_cloud, name="cloud-watch", daemon=True)
            self.monitor.start()

    def watch_cloud(self):
        while not self.stop.is_set():
            with self.db() as db:
                rows = db.execute(
                    "SELECT id FROM jobs WHERE json_extract(payload, '$.state') = 'transfer_pending'"
                ).fetchall()
            for (key,) in rows:
                self.schedule_check(key)
            self.stop.wait(7)

    def schedule_check(self, key):
        with self.lock:
            if key in self.active:
                return
            self.active.add(key)

        def task():
            try:
                self.check_transfer(key)
            finally:
                with self.lock:
                    self.active.discard(key)

        self.transfer_pool.submit(task)

    def transfer(self, url, password, files, title, suggested_destination):
        fingerprint = hashlib.sha256(json.dumps([url, sorted(item["id"] for item in files)]).encode()).hexdigest()
        with self.lock:
            with self.db() as db:
                row = db.execute("SELECT payload FROM jobs WHERE fingerprint = ?", (fingerprint,)).fetchone()
                if row:
                    job = json.loads(row[0])
                else:
                    key = uuid.uuid4().hex
                    job = {
                        "id": key, "title": title, "created": time.time(),
                        "suggested_destination": suggested_destination,
                        "state": "transferring", "message": "正在向百度网盘提交所选文件。",
                        "cloud": f"/apps/bdpan/飞牛影视/{key}",
                        "files": [{**file, "state": "waiting", "received": 0} for file in files],
                    }
                    db.execute("INSERT INTO jobs VALUES (?, ?, ?, ?)", (key, fingerprint, job["created"], json.dumps(job, ensure_ascii=False)))
            if row and job["state"] != "transfer_failed":
                return job
            job.update(state="transferring", message="正在向百度网盘提交所选文件。")
            self.put(job)
            self.transfer_pool.submit(self.submit_transfer, job["id"], url, password)
        return self.get(job["id"])

    def submit_transfer(self, key, url, password):
        job = self.get(key)
        args = ["transfer", "select", url, "--fsid", ",".join(file["id"] for file in job["files"]), "-d", job["cloud"]]
        if password:
            args.extend(("-p", password))
        try:
            outcome = self.baidu.run(*args, timeout=80)
            job["upstream_id"] = str(outcome.get("task_id", "")) if isinstance(outcome, dict) else ""
            job["message"] = "已提交转存，正在等百度网盘确认文件。"
        except ServiceError as error:
            job["message"] = str(error)
            if not error.ambiguous:
                job["state"] = "transfer_failed"
                self.put(job)
                return
            job["submit_issue"] = str(error)
        job.update(state="transfer_pending", checked_count=0, check_until=time.time() + TRANSFER_CHECK_SECONDS)
        self.put(job)
        self.schedule_check(key)

    def inspect_cloud(self, job, *, native=False):
        expected = {unicodedata.normalize("NFC", item["name"]): item for item in job["files"]}
        directories = [job["cloud"]]
        matches = {}
        visited = set()
        issue = ""
        while directories and len(visited) < 24 and len(matches) < len(expected):
            directory = directories.pop()
            if directory in visited:
                continue
            visited.add(directory)
            remaining = job["check_until"] - time.time()
            if remaining <= 0:
                break
            try:
                timeout = min(12, remaining)
                if native:
                    result = self.fnos.run("baidu-netdisk", "ls", directory, "--limit", "1000", timeout=timeout)
                else:
                    result = self.baidu.run("ls", directory, timeout=timeout)
                rows = entries(result)
            except ServiceError as error:
                return matches, str(error), error.code in {401, 403}
            for raw in rows:
                item = cloud_entry(raw, directory)
                if not item:
                    issue = "有网盘条目缺少有效的路径或文件名。"
                    continue
                if item["directory"]:
                    directories.append(item["path"])
                    continue
                wanted = expected.get(unicodedata.normalize("NFC", item["name"]))
                if wanted:
                    if item["size"] != wanted["size"]:
                        issue = "网盘中同名文件的大小与所选文件不符。"
                    else:
                        matches[wanted["name"]] = item["path"]
        if directories and len(matches) < len(expected) and len(visited) >= 24:
            issue = "转存目录层级过多，请核对网盘中的文件。"
        return matches, issue, False

    def check_transfer(self, key):
        job = self.get(key)
        if job["state"] != "transfer_pending":
            return
        total = len(job["files"])
        denied = False
        if time.time() < job["check_until"]:
            matches, issue, denied = self.inspect_cloud(job)
            if len(matches) < total and self.fnos.enabled:
                # Use a single complete listing from one account, never merge two partial results.
                native, native_issue, native_denied = self.inspect_cloud(job, native=True)
                if len(native) > len(matches):
                    matches, issue = native, native_issue
                elif native_denied and denied:
                    issue += native_issue
                denied = denied and native_denied
            job.update(checked_count=len(matches), check_issue=issue)
            for item in job["files"]:
                item["remote"] = matches.get(item["name"])
            if len(matches) == total:
                job.update(state="saved", message="所选文件已转存。可以下载到 NAS。")
                self.put(job)
                return
        message = f"网盘已核对 {job['checked_count']}/{total} 个文件。"
        issue = job.get("submit_issue", "") + job.get("check_issue", "")
        message += issue or "转存目录中暂未找到全部所选文件。"
        if denied or time.time() >= job["check_until"]:
            job["state"] = "transfer_unconfirmed"
            if not denied:
                message += "自动核对已超时，可稍后重新检查转存。"
        job["message"] = message
        self.put(job)

    def recheck(self, key):
        with self.lock:
            job = self.get(key)
            if job["state"] in {"transfer_pending", "transfer_unconfirmed"} and key not in self.active:
                job.update(
                    state="transfer_pending", check_until=time.time() + TRANSFER_CHECK_SECONDS,
                    message="正在重新核对网盘里的文件。",
                )
                self.put(job)
                self.schedule_check(key)
            return job

    def download(self, key, destination):
        with self.lock:
            job = self.get(key)
            if job["state"] in DOWNLOAD_ACTIVE or job["state"] == "done":
                return job
            if job["state"] not in {"saved", "download_failed", "download_stopped"}:
                raise ServiceError("请等百度网盘确认转存完成。", 409)
            destination = relative_directory(destination)
            if job["state"] != "saved" and job["destination"] != destination:
                raise ServiceError("重试会保留这批文件原来的 NAS 目录。", 409)
            inside(self.media, self.media / destination)
            if not job.get("provider"):
                job["provider"] = PROVIDER if self.fnos.enabled else "bdpan"
            if job["provider"] == PROVIDER and not self.fnos.enabled:
                raise ServiceError("请恢复飞牛原生下载配置后再继续这批任务。", 409)
            job.update(destination=destination, state="download_queued", message="下载任务排队中。")
            for item in job["files"]:
                if item["state"] != "done":
                    item.update(state="waiting", error="")
                    if not item.get("native", {}).get("submitted"):
                        item["received"] = 0
            control = threading.Event()
            self.download_controls[key] = control
            self.put(job)
            self.download_pool.submit(self.download_files, key, control)
            return job

    def stop_download(self, key):
        with self.lock:
            job = self.get(key)
            control = self.download_controls.get(key)
            if job["state"] == "download_stopped":
                return job
            if job["state"] not in DOWNLOAD_ACTIVE or control is None:
                raise ServiceError("当前任务没有可以停止的下载。", 409)
            control.set()
            job.update(state="download_stopping", message="正在停止下载。")
            self.put(job)
            return job

    def delete(self, key):
        with self.lock:
            job = self.get(key)
            if job["state"] in DOWNLOAD_ACTIVE or job["state"] in {"transferring", "transfer_pending"}:
                raise ServiceError("请等待任务结束，或先停止下载。", 409)
            if job.get("provider") == PROVIDER:
                for item in job["files"]:
                    self.fnos.cancel(item)
                    self.put(job)
                staged = inside(self.media, self.media / ".nas-media-staging" / key)
                shutil.rmtree(staged, ignore_errors=True)
            with self.db() as db:
                db.execute("DELETE FROM jobs WHERE id = ?", (key,))

    def download_files(self, key, control):
        job = self.get(key)

        def publish():
            with self.lock:
                if control.is_set():
                    self.put({**job, "state": "download_stopping", "message": "正在停止下载。"})
                else:
                    self.put(job)

        def finish(state, message):
            with self.lock:
                job.update(state=state, message=message)
                self.put(job)
                self.download_controls.pop(key, None)

        if control.is_set():
            finish("download_stopped", "下载已停止，可以继续未完成文件。")
            return
        try:
            directory = inside(self.media, self.media / job["destination"])
            directory.mkdir(parents=True, exist_ok=True)
        except (OSError, ServiceError):
            finish("download_failed", "无法写入 NAS 目录，请检查目录权限和挂载。")
            return
        native = job.get("provider") == PROVIDER
        job.update(state="downloading", message="飞牛百度网盘正在下载。" if native else "正在从百度网盘下载到 NAS。")
        publish()
        for index, item in enumerate(job["files"]):
            if control.is_set():
                break
            target = directory / item["name"]
            if item["state"] == "done" and regular_size(target) == item["size"]:
                continue
            stage_root = self.media / ".nas-media-staging" / key
            stage_name = item.get("stage", str(index)) if native else str(index)
            staged = stage_root / stage_name / item["name"]
            try:
                completed_native = native and item.get("native", {}).get("completed") and regular_size(staged) == item["size"]
                if native and (not item.get("stage") or item.get("native", {}).get("terminal") and not completed_native):
                    if item.get("stage"):
                        shutil.rmtree(inside(self.media, staged.parent), ignore_errors=True)
                    item["stage"] = f"{index}-{uuid.uuid4().hex[:8]}"
                    item.pop("native", None)
                    staged = stage_root / item["stage"] / item["name"]
                inside(self.media, target)
                inside(self.media, staged)
                staged.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                if target.exists() or target.is_symlink():
                    if staged.exists() and target.samefile(staged) and regular_size(target) == item["size"]:
                        item.update(state="done", received=item["size"], error="")
                        publish()
                        staged.unlink(missing_ok=True)
                        continue
                    raise ServiceError("目标目录里已有同名文件。")
                if not native or not item.get("native", {}).get("submitted"):
                    shutil.rmtree(staged.parent)
                    staged.parent.mkdir(mode=0o775 if native else 0o700)
                item.update(state="downloading", received=0, error="")
                publish()

                def progress():
                    if control.is_set():
                        raise DownloadStopped()
                    received = sum(
                        regular_size(Path(directory) / name) or 0
                        for directory, _, names in os.walk(staged.parent)
                        for name in names
                    )
                    received = min(received, item["size"])
                    if received != item["received"]:
                        item["received"] = received
                        publish()

                if native and not completed_native:
                    if not re.match(r"^/vol[0-9]+/", self.display_root):
                        raise ServiceError("飞牛原生下载需要 /vol 开头的 NAS 实际目录。", 400)
                    host_dir = str(PurePosixPath(self.display_root) / staged.parent.relative_to(self.media).as_posix())
                    self.fnos.download(item, host_dir, control, publish)
                elif not native:
                    result = self.baidu.run("download", item["remote"], str(staged), timeout=86400, progress=progress)
                    if isinstance(result, dict) and result.get("status") == "submitted":
                        raise ServiceError("下载工具尚未确认本地文件。")
                if regular_size(staged) != item["size"]:
                    raise ServiceError("下载后的文件大小与网盘记录不符。")
                os.link(staged, target)
                item.update(state="done", received=item["size"], error="")
                publish()
                staged.unlink(missing_ok=True)
            except DownloadStopped:
                item.update(state="waiting", received=item["received"] if native else 0, error="")
                break
            except (ServiceError, OSError) as error:
                message = str(error) if isinstance(error, ServiceError) else "写入失败。请检查存储空间、同名文件和 NAS 目录权限。"
                item.update(state="failed", error=message, received=0)
                publish()
            finally:
                try:
                    pending_native = native and item.get("native", {}).get("submitted") and not item["native"].get("terminal")
                    if not pending_native and staged.parent.resolve().is_relative_to(self.media):
                        shutil.rmtree(staged.parent, ignore_errors=True)
                        staged.parent.parent.rmdir()
                except OSError:
                    pass
        if control.is_set() and any(item["state"] != "done" for item in job["files"]):
            finish("download_stopped", "下载已停止，可以继续未完成文件。")
            return
        job.update(state="verifying", message="正在校验 NAS 上的实际文件。")
        publish()
        for item in job["files"]:
            if item["state"] == "done" and regular_size(directory / item["name"]) != item["size"]:
                item.update(state="failed", received=0, error="NAS 目录里的文件缺失或大小不符。")
        complete = all(item["state"] == "done" for item in job["files"])
        finish(
            "done" if complete else "download_failed",
            "所选文件已全部写入 NAS。" if complete else "有文件未完成，可以重试未完成文件。",
        )

    def public(self, job):
        state = job["state"]
        destination = job.get("destination")
        result = {
            "id": job["id"], "title": job["title"], "created": job["created"],
            "state": state, "message": job["message"],
            "destination": destination, "cloud": job["cloud"],
            "suggested_destination": job.get("suggested_destination", ""),
            "provider": job.get("provider"),
            "files": [{key: file.get(key) for key in ("name", "state", "size", "received", "error")} for file in job["files"]],
        }
        if destination is not None:
            result["save_path"] = str(PurePosixPath(self.display_root) / destination)
        if state in {"transfer_pending", "transfer_unconfirmed"}:
            result["can_recheck"] = state == "transfer_unconfirmed"
            for file, item in zip(result["files"], job["files"]):
                file["confirmed"] = bool(item.get("remote"))
        return result
