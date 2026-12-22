import json
import os
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from app import Search, create_app
from catalog import AipanError, ServiceError, classify, source_search
from fnos import FnOS
from jobs import Baidu, Jobs


class FakeBaidu:
    def __init__(self):
        self.selected = []
        self.submissions = 0
        self.writes = []
        self.block_after_partial = threading.Event()
        self.show_cloud = False
        self.bad_size = set()
        titles = {
            "101": "第07期（上）.mp4",
            "102": "第七期下.mkv",
            "103": "加更第7期.mp4",
            "104": "第7期还有加更.mp4",
            "105": "第17期上.mp4",
            "106": "第7期上·纯享.mp4",
            "107": "20261121.mp4",
            "108": "第6期加更.mkv",
        }
        self.files = [{
            "name": name, "fs_id": file_id, "path": "/现在就出发第四季/" + name,
            "size": 64, "is_dir": False,
        } for file_id, name in titles.items()]

    def run(self, operation, *args, progress=None, **kwargs):
        if operation == "transfer" and args[0] == "list":
            return {"files": self.files, "has_more": False}
        if operation == "transfer" and args[0] == "select":
            self.submissions += 1
            self.selected = args[args.index("--fsid") + 1].split(",")
            self.cloud = args[args.index("-d") + 1]
            return {"status": "submitted", "task_id": "test-task"}
        if operation == "ls":
            return [
                {**item, "path": self.cloud + "/" + item["name"]}
                for item in self.files if item["fs_id"] in self.selected and self.show_cloud
            ]
        if operation == "download":
            remote, destination = args
            target = Path(destination)
            self.writes.append(target.name)
            target.write_bytes(b"x" * 16)
            progress()
            deadline = time.monotonic() + 3
            while not self.block_after_partial.wait(0.025) and time.monotonic() < deadline:
                progress()
            target.write_bytes(b"x" * (31 if target.name in self.bad_size else 64))
            return {"local": destination}
        raise AssertionError((operation, args))

    def account(self):
        return {"connected": True}


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.media = self.root / "media"
        self.media.mkdir()
        self.baidu = FakeBaidu()
        self.addCleanup(self.baidu.block_after_partial.set)
        self.app = create_app(
            data=self.root / "data", media=self.media, display_root="/vol1/1000/影视",
            password="", baidu=self.baidu, monitor=False,
        )
        self.client = self.app.test_client()
        self.headers = {"X-NAS-Media": "1"}
        self.filters = {"title": "现在就出发", "season": 4, "episode": 7}

    def post(self, route, body, expected=200):
        response = self.client.post(route, json=body, headers=self.headers)
        self.assertEqual(response.status_code, expected, response.get_json())
        return response.get_json()

    def wait_for(self, predicate):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            jobs = self.client.get("/api/jobs").get_json()["jobs"]
            if jobs and predicate(jobs[0]):
                return jobs[0]
            time.sleep(0.025)
        self.fail(f"expected job state did not arrive: {jobs}")

    def choose(self):
        candidate = self.post("/api/candidates", {
            **self.filters, "url": "https://pan.baidu.com/s/1fixture?pwd=test",
        })
        found = self.post("/api/candidates/" + candidate["id"] + "/files", self.filters)
        files = found["files"]
        self.assertEqual([file["id"] for file in files if file["suggested"]], ["101", "102", "103", "104"])
        self.assertEqual(next(file["kind"] for file in files if file["id"] == "107"), "review")
        self.assertFalse(any(file["suggested"] for file in files if file["id"] in {"105", "106", "108"}))
        return {"candidate": candidate["id"], "files": ["101", "102", "103", "104"], **self.filters}

    @staticmethod
    def hits(*names):
        return [{"url": "https://pan.baidu.com/s/" + name, "title": name, "source": "pansou",
                 "password": "a9Bc"} for name in names]

    def test_search_lists_only_openable_shares_and_never_selects_files(self):
        hits = self.hits("video", "expired", "badcode", "empty", "timeout", "malformed", "unknownsize", "folder")

        def probe(*args, timeout):
            self.assertEqual(args[:2], ("transfer", "list"))
            self.assertEqual(args[3:], ("--page", "1", "--page-size", "100", "-p", "a9Bc"))
            self.assertLessEqual(timeout, 10)
            key = args[2].split("/")[-1]
            if key in {"expired", "badcode"}:
                return Baidu.parse(json.dumps({"errno": 13004 if key == "expired" else 13003}), 1)
            if key == "timeout":
                raise ServiceError("超时", 504)
            return {
                "video": self.baidu.files,
                "empty": [],
                "malformed": [{"name": "no path"}],
                "unknownsize": [{**self.baidu.files[0], "size": None}],
                "folder": [{"fsid": 8, "path": "/第七期", "server_filename": "第七期", "isdir": 1}],
            }[key]

        with patch.object(Search, "get", return_value=hits), patch.object(self.baidu, "run", side_effect=probe):
            data = self.post("/api/search", self.filters)
        self.assertEqual([item["title"] for item in data["candidates"]], ["video", "folder"])
        self.assertEqual(data["unconfirmed"], 2)
        self.assertNotIn("a9Bc", str(data))
        self.assertNotIn("pan.baidu.com", str(data))
        key = data["candidates"][0]["id"]
        self.post("/api/jobs", {**self.filters, "candidate": key, "files": ["101"]}, 400)
        self.assertEqual(self.baidu.submissions, 0)
        self.assertTrue(self.post("/api/candidates/" + key + "/files", self.filters)["files"])

    def test_cached_search_rechecks_expiration_and_empty_root(self):
        with patch("app.source_search", return_value=self.hits("first", "second", "third", "fourth")) as source:
            key = self.post("/api/search", self.filters)["candidates"][0]["id"]
            self.baidu.files = []
            self.assertEqual(self.post("/api/search", self.filters)["candidates"], [])
            source.assert_called_once()
            self.post("/api/candidates/" + key + "/files", self.filters, 422)
            with patch.object(self.baidu, "run", side_effect=ServiceError("过期", 422, 13004)):
                self.assertEqual(self.post("/api/search", self.filters)["candidates"], [])

    def test_stream_returns_fast_share_before_slow_failures(self):
        release = threading.Event()
        slow_started = threading.Event()

        def probe(*args, **kwargs):
            if args[2].endswith("/fast"):
                self.assertTrue(slow_started.wait(2))
                return self.baidu.files
            slow_started.set()
            self.assertTrue(release.wait(3))
            raise ServiceError("超时", 504)

        with patch.object(Search, "get", return_value=self.hits("slow", "fast", "hidden", "unreadable")), \
                patch.object(self.baidu, "run", side_effect=probe) as run:
            response = self.client.post("/api/search", json=self.filters,
                                        headers={**self.headers, "Accept": "application/x-ndjson"})
            updates = map(json.loads, response.response)
            try:
                self.assertEqual(next(updates)["checked"], 0)
                first = next(updates)
                self.assertEqual(first["candidate"]["title"], "fast")
                self.assertEqual(first["checked"], 1)
                self.assertLessEqual(run.call_count, Search.PARALLEL_CHECKS)
            finally:
                release.set()
            rest = list(updates)
            self.assertFalse(any("candidate" in item for item in rest))
            self.assertEqual(rest[-1], {"checked": 4, "total": 4, "unconfirmed": 3})

    def test_search_distinguishes_account_failure_from_no_results(self):
        with patch.object(Search, "get", return_value=[]):
            self.assertEqual(self.post("/api/search", self.filters)["candidates"], [])
        with patch.object(Search, "get", return_value=self.hits("private")), \
                patch.object(self.baidu, "run", side_effect=ServiceError("请连接百度网盘", 401)):
            self.assertEqual(self.post("/api/search", self.filters, 401)["error"], "请连接百度网盘")
            response = self.client.post("/api/search", json=self.filters,
                                        headers={**self.headers, "Accept": "application/x-ndjson"})
            updates = list(map(json.loads, response.response))
            self.assertEqual(updates[-1], {"error": "请连接百度网盘"})
            self.assertNotIn("private", str(updates))

    def test_manual_selection_then_download_and_verify(self):
        selection = self.choose()
        selection["files"] = ["101", "102", "104", "107"]
        created = self.post("/api/jobs", selection, 202)
        key = created["id"]
        self.wait_for(lambda job: job["state"] == "transfer_pending")
        self.post("/api/jobs/" + key + "/download", {"destination": "错误时机"}, 409)
        self.assertCountEqual(self.baidu.selected, selection["files"])
        self.assertEqual(self.post("/api/jobs", selection, 202)["id"], key)
        self.baidu.show_cloud = True
        self.post("/api/jobs/" + key + "/recheck", {}, 202)
        self.wait_for(lambda job: job["state"] == "saved")
        self.assertFalse(self.baidu.writes)
        self.post("/api/jobs/" + key + "/download", {"destination": "../其他目录"}, 400)
        target = "现在就出发/第04季/第07期"
        self.post("/api/jobs/" + key + "/download", {"destination": target}, 202)
        self.wait_for(lambda job: job["state"] == "downloading" and job["files"][0]["received"] == 16)
        self.assertFalse((self.media / target / self.baidu.files[0]["name"]).exists())
        self.baidu.block_after_partial.set()
        job = self.wait_for(lambda job: job["state"] == "done")
        self.assertEqual(job["save_path"], "/vol1/1000/影视/" + target)
        self.assertEqual(len(list((self.media / target).iterdir())), 4)
        self.assertTrue(all(file.stat().st_size == 64 for file in (self.media / target).iterdir()))

    def test_partial_failure_retries_only_missing_file(self):
        selection = self.choose()
        selection["files"] = ["101", "102"]
        self.baidu.show_cloud = True
        self.baidu.block_after_partial.set()
        self.baidu.bad_size.add(self.baidu.files[1]["name"])
        key = self.post("/api/jobs", selection, 202)["id"]
        self.wait_for(lambda job: job["state"] == "saved")
        self.post("/api/jobs/" + key + "/download", {"destination": "电视"}, 202)
        job = self.wait_for(lambda job: job["state"] == "download_failed")
        self.assertEqual([file["state"] for file in job["files"]], ["done", "failed"])
        self.baidu.bad_size.clear()
        self.post("/api/jobs/" + key + "/download", {"destination": "电视"}, 202)
        self.wait_for(lambda job: job["state"] == "done")
        self.assertEqual(self.baidu.writes.count(self.baidu.files[0]["name"]), 1)
        self.assertEqual(self.baidu.writes.count(self.baidu.files[1]["name"]), 2)

    def test_listing_needs_authorization_then_rechecks_without_resubmitting(self):
        selection = self.choose()
        original_run = self.baidu.run

        def expired(operation, *args, **kwargs):
            if operation == "ls":
                return Baidu.parse('{"code":2,"data":{"status":"confirmation_required"}}', 1)
            return original_run(operation, *args, **kwargs)

        with patch.object(self.baidu, "run", side_effect=expired):
            key = self.post("/api/jobs", selection, 202)["id"]
            job = self.wait_for(lambda job: job["state"] == "transfer_unconfirmed")
        self.assertTrue(job["can_recheck"])
        self.assertIn("授权", job["message"])
        self.post("/api/jobs/" + key + "/download", {"destination": ""}, 409)
        self.assertEqual(self.post("/api/jobs", selection, 202)["id"], key)
        self.baidu.show_cloud = True
        self.post("/api/jobs/" + key + "/recheck", {}, 202)
        self.wait_for(lambda job: job["state"] == "saved")
        self.assertEqual(self.baidu.submissions, 1)

    def test_unconfirmed_job_can_be_removed_after_timeout(self):
        with patch("jobs.TRANSFER_CHECK_SECONDS", 0):
            key = self.post("/api/jobs", self.choose(), 202)["id"]
            job = self.wait_for(lambda job: job["state"] == "transfer_unconfirmed")
        self.assertIn("超时", job["message"])
        self.post("/api/jobs/" + key + "/delete", {})
        self.assertEqual(self.client.get("/api/jobs").get_json()["jobs"], [])

    def test_existing_expired_task_checks_only_its_own_directory(self):
        key = "old-task"
        cloud = "/apps/bdpan/飞牛影视/" + key
        old = {
            "id": key, "state": "transfer_pending", "cloud": cloud, "check_until": 1,
            "files": [{"name": "a.mp4", "size": 10}, {"name": "b.mp4", "size": 20}],
            "title": "旧任务", "created": 1, "upstream_id": "old-id",
        }
        data = self.root / "data"
        with closing(sqlite3.connect(data / "jobs.sqlite3")) as db, db:
            db.execute("INSERT INTO jobs VALUES (?,?,?,?)", (key, "old", 1, json.dumps(old)))
        drive = Mock()
        jobs = Jobs(data, self.media, "/vol1/1000/影视", drive, Mock(enabled=False))
        self.assertGreater(jobs.get(key)["check_until"], time.time())
        drive.run.return_value = [
            {"path": cloud + "/a.mp4", "size": "10"},
            {"path": cloud + "/b.mp4", "size": 30},
            {"path": cloud + "2/b.mp4", "size": 20},
            {"path": cloud + "/../b.mp4", "size": 20},
        ]
        jobs.check_transfer(key)
        pending = jobs.get(key)
        self.assertEqual(pending["state"], "transfer_pending")
        self.assertIn("1/2", pending["message"])
        self.assertEqual([item["confirmed"] for item in jobs.public(pending)["files"]], [True, False])
        pending["check_until"] = 1
        jobs.put(pending)
        jobs.check_transfer(key)
        paused = jobs.get(key)
        self.assertEqual(paused["state"], "transfer_unconfirmed")
        self.assertIn("1/2", paused["message"])
        self.assertEqual(paused["upstream_id"], "old-id")
        drive.run.side_effect = [
            [{"path": cloud + "/a.mp4", "size": "10"}, {"path": cloud + "/下", "isdir": 1}],
            [{"saved_path": "我的应用数据/bdpan/飞牛影视/old-task/下/b.mp4", "size": 20}],
        ]
        jobs.recheck(key)
        jobs.transfer_pool.shutdown(wait=True)
        saved = jobs.get(key)
        self.assertEqual(saved["state"], "saved")
        self.assertEqual(saved["files"][1]["remote"], cloud + "/下/b.mp4")
        self.assertTrue(all(call.args[0] == "ls" for call in drive.run.call_args_list))

    def test_native_listing_can_confirm_all_files_but_cannot_combine_accounts(self):
        drive = Mock()
        native = Mock(enabled=True)
        jobs = Jobs(self.root / "data", self.media, "/vol1/1000/影视", drive, native)
        selected = [{"id": "1", "name": "a.mp4", "size": 10}, {"id": "2", "name": "b.mp4", "size": 20}]
        drive.run.return_value = {"status": "submitted"}
        with patch.object(jobs, "schedule_check"):
            job = jobs.transfer("fixture", "", selected, "示例", "示例")
            jobs.transfer_pool.shutdown(wait=True)
        cloud = job["cloud"]
        files = [{"path": cloud + "/" + file["name"], "size": file["size"]} for file in job["files"]]
        drive.run.return_value = files[:1]
        native.run.return_value = {"list": files[1:]}
        jobs.check_transfer(job["id"])
        self.assertEqual(jobs.get(job["id"])["state"], "transfer_pending")
        native.run.return_value = {"list": files}
        jobs.check_transfer(job["id"])
        self.assertEqual(jobs.get(job["id"])["state"], "saved")

    def test_stop_continue_and_delete_preserves_completed_files(self):
        selection = {**self.choose(), "files": ["101"]}
        self.baidu.show_cloud = True
        key = self.post("/api/jobs", selection, 202)["id"]
        self.wait_for(lambda job: job["state"] == "saved")
        route = "/api/jobs/" + key
        target = self.media / "电视" / self.baidu.files[0]["name"]
        self.post(route + "/download", {"destination": "电视"}, 202)
        self.wait_for(lambda job: job["files"][0]["received"] == 16)
        self.post(route + "/delete", {}, 409)
        self.post(route + "/stop", {}, 202)
        self.wait_for(lambda job: job["state"] == "download_stopped")
        self.assertFalse(target.exists())
        self.baidu.block_after_partial.set()
        self.post(route + "/download", {"destination": "电视"}, 202)
        self.wait_for(lambda job: job["state"] == "done")
        self.post(route + "/delete", {})
        self.assertEqual(self.client.get("/api/jobs").get_json()["jobs"], [])
        self.assertEqual(target.stat().st_size, 64)

    def test_native_download_pauses_and_resumes_same_task(self):
        self.baidu.show_cloud = True
        native = FnOS()
        native.host = "nas.local"
        status, task = 3, None
        submissions = []
        name = self.baidu.files[0]["name"]

        def commands(*args, **options):
            nonlocal status, task
            if args[1:2] == ("ls",):
                return {"list": [{"fs_id": "201", "path": args[2] + "/" + name, "server_filename": name, "size": 64}]}
            if args[1:2] == ("download",):
                self.assertEqual(args[3], "201")
                self.assertIn("--yes", args)
                task = {"id": "native-1", "targetPath": args[2], "currentSize": 16}
                submissions.append(args[2])
                return {"status": "submitted"}
            if args[1:3] == ("task", "list"):
                group = args[args.index("--state") + 1]
                matches = task and (group == "completed") == (status == 5)
                return {"list": [{**task, "status": status}] if matches else []}
            if args[1:3] == ("task", "pause"):
                self.assertEqual(args[3], "native-1")
                status = 4
                return {}
            if args[1:3] == ("task", "resume"):
                self.assertEqual(args[3], "native-1")
                stage = self.media / task["targetPath"].split("/影视/", 1)[1]
                (stage / name).write_bytes(b"x" * 64)
                task["currentSize"] = 64
                status = 5
                return {}
            self.fail(f"unexpected native command: {args}")

        native.run = commands
        app = create_app(
            data=self.root / "native-data", media=self.media, display_root="/vol1/1000/影视",
            password="", baidu=self.baidu, fnos=native, monitor=False,
        )
        self.client = app.test_client()
        selection = {**self.choose(), "files": ["101"]}
        key = self.post("/api/jobs", selection, 202)["id"]
        self.wait_for(lambda job: job["state"] == "saved")
        route = "/api/jobs/" + key
        target = self.media / "电视" / name
        self.post(route + "/download", {"destination": "电视"}, 202)
        self.wait_for(lambda job: job["files"][0]["received"] == 16)
        self.post(route + "/stop", {}, 202)
        stopped = self.wait_for(lambda job: job["state"] == "download_stopped")
        self.assertEqual(stopped["provider"], "fnos")
        self.assertEqual(stopped["files"][0]["received"], 16)
        self.assertFalse(target.exists())
        self.post(route + "/download", {"destination": "电视"}, 202)
        self.wait_for(lambda job: job["state"] == "done")
        self.assertEqual(len(submissions), 1)
        self.assertEqual(self.baidu.writes, [])
        self.assertEqual(target.stat().st_size, 64)

    def test_rejects_unlisted_ids_and_cross_origin_style_requests(self):
        selection = self.choose()
        response = self.client.post("/api/jobs", json=selection)
        self.assertEqual(response.status_code, 403)
        self.post("/api/jobs", {**selection, "files": ["999"]}, 400)
        self.assertEqual(self.client.get("/api/jobs").get_json()["jobs"], [])

    def test_explicit_season_overrides_search_title_and_preview_is_excluded(self):
        def check(name, expected):
            item = {"name": name, "path": "/" + name, "directory": False}
            self.assertEqual(classify(item, self.filters, "现在就出发4"), expected)

        check("S03E07 上.mp4", ("other", ""))
        check("第7期下·花絮.mp4", ("other", ""))
        check("EP07 上.mp4", ("match", "上"))
        check("第7期还有加更.mkv", ("match", "还有加更"))
        check("第7期上海特辑.mp4", ("review", ""))


class AipanSearchTest(unittest.TestCase):
    def test_tls_reset_is_reported_without_retrying_other_endpoints(self):
        curl = subprocess.CompletedProcess([], 35, stdout="\n000", stderr="Connection reset by peer")
        with patch("catalog.subprocess.run", return_value=curl) as run:
            with self.assertRaisesRegex(AipanError, "HTTPS 握手失败.*curl 35"):
                Search().get({"title": "现在就出发", "season": 4})
        run.assert_called_once()

    def test_upstream_http_error_is_distinct_from_network_reset(self):
        curl = subprocess.CompletedProcess([], 0, stdout="unexpected\n403", stderr="")
        with patch("catalog.subprocess.run", return_value=curl):
            with self.assertRaisesRegex(AipanError, "HTTP 403"):
                source_search("pansou", "公开课")

    def test_proxy_is_scoped_to_search_subprocess_and_string_code_is_accepted(self):
        proxy = "http://proxy.example:17896"
        upstream = '{"code":"200","list":[{"name":"公开课","links":[{"service":"BAIDU","link":"https://pan.baidu.com/s/1test"}]}]}'
        curl = subprocess.CompletedProcess([], 0, stdout=upstream + "\n200", stderr="")
        with patch.dict(os.environ, {"AIPAN_HTTPS_PROXY": proxy}, clear=True):
            with patch("catalog.subprocess.run", return_value=curl) as run:
                self.assertEqual(len(source_search("pansou", "公开课")), 1)
                self.assertNotIn("HTTPS_PROXY", os.environ)
                self.assertEqual(run.call_args.kwargs["env"]["HTTPS_PROXY"], proxy)


if __name__ == "__main__":
    unittest.main()
