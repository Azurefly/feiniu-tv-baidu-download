import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("bash") and shutil.which("sha256sum"), "Bash and sha256sum required")
class InstallerTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.app = self.home / "feiniu-tv"
        self.media = self.home / "影视"
        self.media.mkdir()
        for name in ("compose.yaml", "install.sh"):
            shutil.copy(ROOT / name, self.root)
        (self.root / "VERSION").write_text("1.2.3\n")
        digest = hashlib.sha256(b"image").hexdigest()
        (self.root / "SHA256SUMS").write_text(
            "".join(f"{digest}  feiniu-tv-baidu-download-linux-{arch}.tar.gz\n" for arch in ("amd64", "arm64"))
        )
        self.setup = subprocess.check_output(
            ["bash", ROOT / "scripts/package-setup.sh"], cwd=self.root, text=True
        )
        self.commands = self.root / "calls"
        self.env = {
            "PATH": f"{self.root}:{os.environ['PATH']}", "HOME": str(self.home),
            "TMPDIR": str(self.root), "CALLS": str(self.commands),
            "SSH_CONNECTION": "192.168.1.2 60000 192.168.1.20 22",
        }
        # Isolate the installer from host volumes, Docker, privilege prompts and the network.
        for name, body in {
            "id": "echo 999999999",
            "uname": 'echo "${ARCH:-x86_64}"',
            "sudo": "exit 1",
            "docker": """
                case "$*" in
                    ps*) printf '%s' "$PROJECTS" ;;
                    *'config --images') echo test-media ;;
                    *'port media 8080') echo 192.168.1.20:8088 ;;
                    load*) test -s "$3" ;;
                esac""",
            "curl": """
                case "$*" in
                    *'/health'*) exit 0 ;;
                    *'/v1.2.3/feiniu-tv-baidu-download-linux-'*) printf '%s' "${CONTENT:-image}" > "${!#}" ;;
                    *) exit 1 ;;
                esac""",
        }.items():
            path = self.root / name
            path.write_text('#!/bin/bash\necho "$0 $*" >> "$CALLS"\n' + body + '\n')
            path.chmod(0o700)

    def install(self, inputs="", cwd=None, success=True):
        result = subprocess.run(["bash", "-c", self.setup], env=self.env, cwd=cwd or self.home,
                                input=inputs, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        self.assertFalse(list(self.home.rglob(".image.*")))
        return result.stdout + result.stderr

    def test_fresh_then_upgrade_from_another_directory(self):
        result = self.install("\nexample-123\nexample-123\n")
        self.assertIn("http://192.168.1.20:8088", result)
        self.assertNotIn("example-123", result)
        self.assertIn("linux-amd64.tar.gz", self.commands.read_text())
        env = self.app / ".env"
        self.assertIn("NAS_BIND_IP=192.168.1.20", env.read_text())
        self.assertEqual(env.stat().st_mode & 0o077, 0)
        original = env.read_bytes() + b"AIPAN_HTTPS_PROXY=http://example.org:1234\n"
        env.write_bytes(original)
        legacy = self.home / "old deploy"
        self.app.rename(legacy)
        self.env["PROJECTS"] = f"old-project\t{legacy}\n"
        self.install()
        self.assertEqual((legacy / ".env").read_bytes(), original)
        self.assertIn("-p old-project up -d --no-build --pull never", self.commands.read_text())
        self.assertFalse(self.app.exists())

    def test_arm_checksum_and_interrupted_install(self):
        self.env.update(ARCH="aarch64", CONTENT="corrupted")
        self.assertIn("校验失败", self.install(success=False))
        self.assertNotIn("docker load", self.commands.read_text())
        self.assertFalse((self.app / ".env").exists())
        del self.env["CONTENT"]
        self.install(success=False)
        self.install("\nexample-123\nexample-123\n")
        self.assertIn("linux-arm64.tar.gz", self.commands.read_text())
        self.assertNotIn("linux-amd64.tar.gz", self.commands.read_text())

    def test_no_automatic_overwrite_or_ambiguous_upgrade(self):
        self.install("\nexample-123\nexample-123\n")
        second = self.home / "second"
        shutil.copytree(self.app, second)
        self.env["PROJECTS"] = f"first\t{self.app}\nsecond\t{second}\n"
        self.assertIn("多个部署", self.install(success=False))
        self.install(cwd=second)
        self.assertIn("-p second up", self.commands.read_text())
        config = second / "compose.yaml"
        changed = config.read_bytes() + b"# custom\n"
        config.write_bytes(changed)
        self.assertIn("自定义", self.install(cwd=second, success=False))
        self.assertEqual(config.read_bytes(), changed)
