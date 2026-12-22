import hmac
import json
import os
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

from flask import Flask, Response, jsonify, request, send_from_directory
from waitress import serve

from catalog import AipanError, Catalog, ServiceError, clean_share, explicit_seasons, normalize, safe_name, source_search
from fnos import FnOS
from jobs import Baidu, Jobs

STATIC = Path(__file__).parent / "static"


def request_object():
    value = request.get_json(silent=True)
    if not isinstance(value, dict):
        raise ServiceError("无效的页面请求。", 400)
    return value


def filters_from(body):
    title = body.get("title", "")
    if not isinstance(title, str) or len(title) > 100:
        raise ServiceError("请输入正确的节目名称。", 400)
    filters = {"title": normalize(title)}
    for field, name in (("season", "季"), ("episode", "期")):
        value = body.get(field)
        if value is not None and (type(value) is not int or not 1 <= value <= 999):
            raise ServiceError(f"请输入有效的{name}数。", 400)
        filters[field] = value
    return filters


class Search:
    PARALLEL_CHECKS = 3

    def __init__(self):
        self.cache = {}
        self.lock = threading.Lock()
        self.checks = ThreadPoolExecutor(max_workers=self.PARALLEL_CHECKS, thread_name_prefix="share-check")

    def get(self, filters):
        title, season = filters["title"], filters["season"]
        if not title:
            raise ServiceError("请输入要搜索的节目名称。", 400)
        query = f"{title}{season}" if season and not explicit_seasons(title, "") else title
        cache_key = (query, title, season)
        with self.lock:
            cached = self.cache.get(cache_key)
            if cached and cached[0] > time.monotonic():
                return cached[1]
        hits = []
        completed = False
        failure = None
        attempted = []
        for source, keyword in (("pansou", query), ("xiaokupan", query), ("pansou", title)):
            if (source, keyword) in attempted:
                continue
            if len({item["url"] for item in hits}) >= 4:
                break
            attempted.append((source, keyword))
            try:
                hits.extend(source_search(source, keyword))
                completed = True
            except AipanError as error:
                if failure is None or error.connection_failed:
                    failure = error
                if error.connection_failed:
                    break
        if not completed:
            raise failure or AipanError("搜索暂时不可用")
        unique = {}
        for item in hits:
            previous = unique.get(item["url"])
            if previous is None:
                unique[item["url"]] = item
            elif not previous["password"] and item["password"]:
                unique[item["url"]] = {**previous, "password": item["password"]}
        result = list(unique.values())
        if season:
            result.sort(key=lambda item: explicit_seasons(normalize(item["title"]), title) != {season})
        result = result[:120]
        with self.lock:
            if len(self.cache) >= 128:
                self.cache.pop(next(iter(self.cache)))
            self.cache[cache_key] = (time.monotonic() + (180 if result else 30), result)
        return result

    def verified(self, results, catalog):
        # Only cache the upstream hits. A share can expire between two identical searches.
        pending = {}
        remaining = iter(enumerate(results))
        checked = unconfirmed = 0
        yield {"checked": 0, "total": len(results), "unconfirmed": 0}
        try:
            while checked < len(results):
                while len(pending) < self.PARALLEL_CHECKS:
                    item = next(remaining, None)
                    if item is None:
                        break
                    pending[self.checks.submit(catalog.check_share, item[1])] = item
                done, _ = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    index, record = pending.pop(future)
                    checked += 1
                    update = {"checked": checked, "total": len(results)}
                    try:
                        future.result()
                    except ServiceError as error:
                        if error.code in {401, 403, 503}:
                            raise
                        if error.code >= 500:
                            unconfirmed += 1
                    else:
                        update.update(candidate=catalog.register(record), index=index)
                    yield {**update, "unconfirmed": unconfirmed}
        finally:
            for future in pending:
                future.cancel()


def create_app(*, data, media, display_root, password, baidu=None, fnos=None, monitor=True):
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 32 * 1024
    data.mkdir(parents=True, exist_ok=True)
    if not media.is_dir():
        raise RuntimeError("NAS_DOWNLOAD_ROOT 必须指向已有目录。")
    baidu = baidu or Baidu()
    fnos = fnos or FnOS()
    jobs = Jobs(data, media, display_root, baidu, fnos)
    catalog = Catalog(baidu)
    search = Search()
    if monitor:
        jobs.start_monitor()

    @app.before_request
    def authenticate():
        if request.path == "/health":
            return None
        auth = request.authorization
        if password and (
            not auth or auth.type != "basic" or auth.username != "admin"
            or not hmac.compare_digest((auth.password or "").encode(), password.encode())
        ):
            return "请使用部署时设置的页面密码登录。", 401, {
                "WWW-Authenticate": 'Basic realm="NAS Media", charset="UTF-8"'
            }
        if request.method == "POST" and request.headers.get("X-NAS-Media") != "1":
            raise ServiceError("请从当前页面提交操作。", 403)
        return None

    @app.after_request
    def protect(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
        return response

    @app.errorhandler(ServiceError)
    def service_error(error):
        return jsonify(error=str(error), baidu_code=error.baidu_code), error.code

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.get("/")
    def home():
        return send_from_directory(STATIC, "index.html")

    @app.get("/assets/<path:filename>")
    def assets(filename):
        return send_from_directory(STATIC, filename)

    @app.get("/api/account")
    def account():
        return {**baidu.account(), "root": display_root}

    @app.post("/api/account")
    def authorize():
        return baidu.authorize(request_object().get("confirmed") is True)

    @app.get("/api/fnos")
    def fnos_status():
        return fnos.status()

    @app.post("/api/fnos/authorize")
    def fnos_authorize():
        return fnos.authorize()

    @app.post("/api/fnos/complete")
    def fnos_complete():
        return fnos.finish_authorization(request_object().get("code"))

    @app.post("/api/search")
    def find():
        results = search.get(filters_from(request_object()))
        updates = search.verified(results, catalog)
        if request.accept_mimetypes.best == "application/x-ndjson":
            def stream():
                try:
                    for update in updates:
                        yield json.dumps(update, ensure_ascii=False) + "\n"
                except ServiceError as error:
                    yield json.dumps({"error": str(error)}, ensure_ascii=False) + "\n"
                finally:
                    updates.close()

            return Response(stream(), mimetype="application/x-ndjson", headers={"X-Accel-Buffering": "no"})

        candidates = []
        for update in updates:
            if "candidate" in update:
                candidates.append((update["index"], update["candidate"]))
        return {"candidates": [item for _, item in sorted(candidates)], "unconfirmed": update["unconfirmed"]}

    @app.post("/api/candidates")
    def add_candidate():
        body = request_object()
        url, password = clean_share(body.get("url"), body.get("password", ""))
        filters = filters_from(body)
        return catalog.register({"url": url, "password": password, "title": filters["title"] or "百度网盘分享", "source": "manual"})

    @app.post("/api/candidates/<candidate>/files")
    def files(candidate):
        body = request_object()
        return catalog.browse(candidate, filters_from(body), body, scan=body.get("scan") is True)

    @app.get("/api/jobs")
    def all_jobs():
        return {"jobs": [jobs.public(job) for job in jobs.list()], "root": display_root}

    @app.post("/api/jobs")
    def transfer():
        body = request_object()
        candidate, selected = body.get("candidate"), body.get("files")
        if (
            not isinstance(candidate, str) or not isinstance(selected, list)
            or not 1 <= len(selected) <= 80
            or any(not isinstance(item, str) or not item.isascii() or not item.isdecimal() for item in selected)
            or len(set(selected)) != len(selected)
        ):
            raise ServiceError("请勾选要转存的文件。每次最多 80 个。", 400)
        filters = filters_from(body)
        title = filters["title"] or "百度网盘分享"
        url, password, chosen = catalog.selected(candidate, selected)
        folder = title if safe_name(title) else "下载"
        parts = [folder]
        label = [title]
        for field, leading, trailing in (("season", "第", "季"), ("episode", "第", "期")):
            if filters[field] is not None:
                formatted = f"{leading}{filters[field]:02d}{trailing}"
                parts.append(formatted)
                label.append(formatted)
        job = jobs.transfer(url, password, chosen, " ".join(label), "/".join(parts))
        return jobs.public(job), 202

    @app.post("/api/jobs/<key>/download")
    def download(key):
        job = jobs.download(key, request_object().get("destination"))
        return jobs.public(job), 202

    @app.post("/api/jobs/<key>/stop")
    def stop_download(key):
        return jobs.public(jobs.stop_download(key)), 202

    @app.post("/api/jobs/<key>/delete")
    def delete_job(key):
        jobs.delete(key)
        return {"deleted": True}

    @app.post("/api/jobs/<key>/recheck")
    def recheck(key):
        return jobs.public(jobs.recheck(key)), 202

    return app


if __name__ == "__main__":
    dev = os.getenv("NAS_DEV") == "1"
    password = os.getenv("NAS_WEB_PASSWORD", "")
    if not dev and len(password) < 8:
        raise SystemExit("NAS_WEB_PASSWORD 至少需要 8 个字符。")
    media = Path(os.getenv("NAS_DOWNLOAD_ROOT", "/media"))
    display = os.getenv("NAS_DISPLAY_ROOT", str(media))
    app = create_app(
        data=Path(os.getenv("NAS_DATA_DIR", "data")), media=media, display_root=display, password=password,
    )
    serve(app, host="127.0.0.1" if dev else "0.0.0.0", port=int(os.getenv("NAS_PORT", "8080")), threads=8)
