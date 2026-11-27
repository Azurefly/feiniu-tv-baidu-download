import hashlib
import json
import re
import subprocess
import threading
import time
import unicodedata
from collections import Counter, deque
from pathlib import PurePosixPath
from urllib.parse import parse_qs, urlsplit

VIDEO = {".mp4", ".mkv", ".mov", ".avi", ".m4v", ".ts", ".webm", ".wmv", ".flv", ".m2ts"}
TYPES = ("上", "下", "加更", "还有加更", "正片")
NUMERALS = "零一二三四五六七八九"
NUMBER = r"[0-9零〇一二两三四五六七八九十]{1,3}"
PERIOD = re.compile(rf"(?:第\s*({NUMBER})\s*[期集]|(?<![a-z0-9])(?:ep?|s\d{{1,3}}e)\s*(\d{{1,3}})(?!\d))", re.I)
SEASON = re.compile(rf"(?:第\s*({NUMBER})\s*[季部]|(?<![a-z0-9])s(\d{{1,3}})(?=e|\b))", re.I)
EXTRA = re.compile(r"预告|先导|预热|纯享|花絮|彩蛋|片段|剪辑|混剪|回顾|直播|宣传|集锦|reaction|trailer|preview", re.I)
EDITION = re.compile(r"还有\s*加更|加更|(?<![上下])上(?:半[期集场]|[期集篇])?|下(?:半[期集场]|[期集篇])?|正片")
SHARE_ID = re.compile(r"/s/[A-Za-z0-9_-]{1,96}/?")
PASSWORD = re.compile(r"[A-Za-z0-9]{4}")
TRADITIONAL = str.maketrans("現在就出發還預純絮輯續兩", "现在就出发还预纯絮辑续两")


class ServiceError(Exception):
    def __init__(self, message, code=502, baidu_code=None, ambiguous=False):
        super().__init__(message)
        self.code = code
        self.baidu_code = baidu_code
        self.ambiguous = ambiguous


def normalize(value):
    return unicodedata.normalize("NFKC", value).translate(TRADITIONAL).strip()


def number(value):
    if value.isascii():
        return int(value)
    value = value.replace("两", "二").replace("〇", "零")
    if "十" in value:
        left, _, right = value.partition("十")
        if (left and left not in NUMERALS) or (right and right not in NUMERALS):
            return None
        return (NUMERALS.index(left) if left else 1) * 10 + (NUMERALS.index(right) if right else 0)
    return NUMERALS.index(value) if value in list(NUMERALS) else None


def safe_name(value):
    return (
        isinstance(value, str) and 0 < len(value.encode("utf-8")) <= 240
        and value not in {".", "..", ".nas-media-staging"}
        and not any(c in value for c in "/\\\x00")
        and not any(ord(c) < 32 for c in value)
    )


def clean_share(url, password=""):
    if not isinstance(url, str) or not isinstance(password, str) or len(url) > 2000:
        raise ServiceError("请输入百度网盘分享链接。", 400)
    try:
        parsed = urlsplit(url.strip())
    except ValueError as error:
        raise ServiceError("百度网盘分享链接格式有误。", 400) from error
    if parsed.scheme != "https" or parsed.netloc not in {"pan.baidu.com", "yun.baidu.com"} or not SHARE_ID.fullmatch(parsed.path):
        raise ServiceError("请输入 https://pan.baidu.com/s/ 开头的分享链接。", 400)
    code = password.strip() or parse_qs(parsed.query).get("pwd", [""])[0]
    if code and not PASSWORD.fullmatch(code):
        raise ServiceError("提取码应为 4 位字母或数字。", 400)
    return f"https://pan.baidu.com{parsed.path.rstrip('/')}", code


def source_search(source, query):
    payload = json.dumps({"name": query}, ensure_ascii=False)
    try:
        result = subprocess.run([
            "curl", "--disable", "--silent", "--show-error", "--fail",
            "--max-time", "9", "--connect-timeout", "3", "--max-filesize", "2000000",
            "--header", "Content-Type: application/json", "--data-binary", "@-",
            f"https://search.aipan.me/api/sources/{source}",
        ], input=payload, capture_output=True, text=True, timeout=11, check=True)
        data = json.loads(result.stdout)
        if not isinstance(data.get("list"), list) or data.get("code") not in {None, 200, 0}:
            raise ValueError("unexpected search result")
    except (subprocess.SubprocessError, ValueError, OSError, AttributeError) as error:
        raise ServiceError("爱盼搜索源暂时不可用。") from error
    results = []
    for item in data["list"]:
        if not isinstance(item, dict) or not isinstance(item.get("links"), list):
            continue
        title = str(item.get("name") or query).strip()[:240]
        for link in item["links"]:
            if not isinstance(link, dict) or link.get("service") != "BAIDU":
                continue
            try:
                url, password = clean_share(link.get("link"), link.get("pwd") or "")
            except ServiceError:
                continue
            results.append({"url": url, "password": password, "title": title, "source": source})
    return results


def explicit_seasons(text, title):
    forms = {number(match[1] or match[2]) for match in SEASON.finditer(text)}
    if title:
        pattern = rf"{re.escape(title)}[\s._-]*(\d{{1,2}})(?!\d|[Kk])"
        forms.update(int(match[1]) for match in re.finditer(pattern, text, re.I))
    return forms - {None}


def classify(item, filters, source_title):
    if item["directory"]:
        return "folder", ""
    if PurePosixPath(item["name"]).suffix.lower() not in VIDEO:
        return "other", ""
    text = normalize(str(PurePosixPath(item["path"]).with_suffix("")))
    components = [part for part in text.split("/") if part]
    if not components:
        components = [normalize(item["name"])]
    title = normalize(filters.get("title") or "")
    season, episode = filters.get("season"), filters.get("episode")
    if EXTRA.search(text):
        return "other", ""
    seasons = explicit_seasons(text, title)
    if not seasons:
        seasons = explicit_seasons(normalize(source_title), title)
    if season is not None and seasons and seasons != {season}:
        return "other", ""
    matches = list(PERIOD.finditer(text))
    episodes = {number(match[1] or match[2]) for match in matches} - {None}
    if episode is not None:
        if episodes and episodes != {episode}:
            return "other", ""
        if not episodes or (season is not None and seasons != {season}):
            return "review", ""
    if episode is None or season is not None and seasons != {season}:
        return "review", ""
    if title and title not in text and title not in normalize(source_title):
        return "review", ""
    file_text = components[-1]
    file_period = list(PERIOD.finditer(file_text))
    suffix = file_text[file_period[-1].end():] if file_period else file_text
    suffix = suffix.lstrip(" ._-(（[【")
    match = EDITION.match(suffix)
    if not match and "加更" in file_text:
        prefix = re.search(r"(?:还有\s*)?加更[\s._-]*(?=第|EP)", file_text, re.I)
        match = prefix
    if not match and not file_period and matches:
        for folder in reversed(components[:-1]):
            folder_period = list(PERIOD.finditer(folder))
            if folder_period:
                match = EDITION.match(folder[folder_period[-1].end():].lstrip(" ._-(（[【"))
                break
    if match:
        edition = match[0].strip()
        if edition.startswith(("上", "下")) and (len(edition) > 1 or re.match(r"^(?:[上下])(?:$|[\s._\-:：)）\]】]|\d+[pPkK])", suffix) or not file_period):
            return "match", edition[0]
        if "加更" in edition:
            return "match", "还有加更" if "还有" in edition else "加更"
        if edition == "正片":
            return "match", edition
    return "review", ""


def entries(data):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("items", "list", "files"):
            if isinstance(data.get(key), list):
                return data[key]
    raise ServiceError("百度网盘返回的文件列表格式无法识别。")


def parse_file(raw):
    if not isinstance(raw, dict):
        return None
    path = raw.get("path") or raw.get("remote_path")
    name = raw.get("server_filename") or raw.get("name")
    file_id = str(raw.get("fsid") or raw.get("fs_id") or "")
    if not isinstance(path, str) or not path.startswith("/") or len(path) > 2048:
        return None
    if not safe_name(name) or not re.fullmatch(r"[1-9][0-9]{0,23}", file_id):
        return None
    if any(part in {".", ".."} for part in path.split("/")):
        return None
    size = raw.get("size")
    if isinstance(size, str) and size.isascii() and size.isdecimal():
        size = int(size)
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        size = None
    directory = str(raw.get("isdir", raw.get("is_dir", False))).lower() in {"1", "true"}
    return {"id": file_id, "path": path, "name": name, "size": size, "directory": directory}


class Catalog:
    def __init__(self, baidu):
        self.baidu = baidu
        self.lock = threading.Lock()
        self.candidates = {}

    def register(self, record):
        key = hashlib.sha256(record["url"].encode()).hexdigest()[:24]
        with self.lock:
            now = time.monotonic()
            for expired in [key for key, item in self.candidates.items() if item["expires"] < now]:
                del self.candidates[expired]
            if key not in self.candidates and len(self.candidates) >= 500:
                del self.candidates[next(iter(self.candidates))]
            existing = self.candidates.get(key, {})
            self.candidates[key] = {
                **record, "password": record["password"] or existing.get("password", ""),
                "files": existing.get("files", {}), "expires": now + 3600,
            }
        return {"id": key, "title": record["title"], "source": record["source"]}

    def get(self, key):
        with self.lock:
            candidate = self.candidates.get(key)
            if not candidate or candidate["expires"] < time.monotonic():
                raise ServiceError("这条搜索结果已过期，请重新搜索或粘贴分享链接。", 404)
            return candidate

    def list_page(self, candidate, folder, page, password, timeout=20):
        args = ["transfer", "list", candidate["url"], "--page", str(page), "--page-size", "100"]
        if folder:
            args.extend(("--source-dir", folder["path"]))
        if password:
            args.extend(("-p", password))
        data = self.baidu.run(*args, timeout=timeout)
        raw_files = entries(data)
        files = [parsed for raw in raw_files if (parsed := parse_file(raw))]
        if raw_files and not files:
            raise ServiceError("分享目录返回了文件，但文件信息格式无法识别。")
        with self.lock:
            candidate["files"].update((item["id"], item) for item in files)
            candidate["password"] = password
        has_more = data.get("has_more", len(raw_files) >= 100) if isinstance(data, dict) else len(raw_files) >= 100
        return files, str(has_more).lower() in {"1", "true"}

    def browse(self, key, filters, body, scan=False):
        candidate = self.get(key)
        folder_id = body.get("folder_id")
        with self.lock:
            folder = candidate["files"].get(folder_id) if isinstance(folder_id, str) else None
            password = body.get("password") or candidate["password"]
        if folder_id and (not folder or not folder["directory"]):
            raise ServiceError("这个目录已过期，请重新打开分享。", 404)
        _, password = clean_share(candidate["url"], password)
        page = body.get("page", 1)
        if type(page) is not int or not 1 <= page <= 100:
            raise ServiceError("页码无效。", 400)

        files, more = self.list_page(candidate, folder, page, password)
        shown = files[:]
        partial = False
        if scan:
            queue = deque((item, 1) for item in files if item["directory"])
            if more:
                queue.appendleft((folder, page + 1))
            visited = {(folder_id, page)}
            until = time.monotonic() + 20
            while queue and len(visited) < 18 and time.monotonic() < until:
                child, child_page = queue.popleft()
                child_id = child["id"] if child else None
                if (child_id, child_page) in visited:
                    continue
                visited.add((child_id, child_page))
                try:
                    inner, inner_more = self.list_page(candidate, child, child_page, password, timeout=7)
                except ServiceError:
                    partial = True
                    continue
                shown.extend(item for item in inner if not item["directory"])
                queue.extend((item, 1) for item in inner if item["directory"])
                if inner_more:
                    queue.appendleft((child, child_page + 1))
            partial = partial or bool(queue)
        shown = list({item["id"]: item for item in shown}.values())
        output = []
        for item in shown:
            kind, edition = classify(item, filters, candidate["title"])
            output.append({**item, "kind": kind, "edition": edition})
        counts = Counter(item["edition"] for item in output if item["kind"] == "match")
        for item in output:
            item["suggested"] = item["kind"] == "match" and counts[item["edition"]] == 1
            if item["kind"] == "match" and not item["suggested"]:
                item["kind"] = "review"
        output.sort(key=lambda item: (
            ("folder", "match", "review", "other").index(item["kind"]),
            TYPES.index(item["edition"]) if item["edition"] in TYPES else len(TYPES),
            item["path"],
        ))
        return {"files": output, "more": more, "partial": partial}

    def selected(self, key, file_ids):
        candidate = self.get(key)
        with self.lock:
            files = [candidate["files"].get(file_id) for file_id in file_ids]
            password = candidate["password"]
        if any(not item or item["directory"] for item in files):
            raise ServiceError("只能转存已查看并勾选的具体文件。", 400)
        if any(item["size"] is None for item in files):
            raise ServiceError("选中的文件缺少大小信息，无法可靠校验，请重新打开分享目录。", 400)
        names = [normalize(item["name"]).casefold() for item in files]
        if len(set(names)) != len(names):
            raise ServiceError("选中了同名文件，请每个文件名只保留一个版本。", 409)
        return candidate["url"], password, files
