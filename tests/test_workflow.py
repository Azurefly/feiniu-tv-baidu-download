import tempfile
import threading
import time
import unittest
from pathlib import Path

from app import create_app
from catalog import ServiceError, classify


class FakeBaidu:
    def __init__(self):
        self.selected = []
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
            self.block_after_partial.wait(3)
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


if __name__ == "__main__":
    unittest.main()
