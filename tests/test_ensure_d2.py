import hashlib
import importlib.util
import io
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch


SKILLS = Path(__file__).resolve().parents[1] / "plugins/bottack/skills"
SCRIPT = SKILLS / "architecture-diagram/scripts/ensure_d2.py"
spec = importlib.util.spec_from_file_location("ensure_d2", SCRIPT)
d2 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d2)


class D2Tests(unittest.TestCase):
    def test_setup_defers_installation_until_rendering(self):
        for page in (SKILLS / "setup-bot").rglob("*.md"):
            with self.subTest(page=page):
                self.assertNotIn("ensure_d2.py", page.read_text(encoding="utf-8"))
        render = SKILLS / "architecture-diagram"
        command = f"python3 {SCRIPT.relative_to(render).as_posix()}"
        self.assertIn(command, (render / "SKILL.md").read_text(encoding="utf-8"))

    @patch.object(d2, "urlopen")
    def test_system_version_skips_download(self, download):
        with patch.object(d2.shutil, "which", return_value=str(SCRIPT)), patch.object(
            d2, "version", return_value=d2.VERSION
        ):
            self.assertEqual(d2.ensure_d2(), (SCRIPT, "system"))
        download.assert_not_called()

    @patch.object(d2, "urlopen")
    def test_bad_checksum_preserves_existing_file(self, download):
        download.return_value = io.BytesIO(b"invalid")
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "d2"
            target.write_bytes(b"previous")
            with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                d2.install(target, "linux-amd64")
            self.assertEqual(target.read_bytes(), b"previous")
            self.assertEqual(list(target.parent.iterdir()), [target])

    @patch.object(d2.platform, "system", return_value="Linux")
    @patch.object(d2.platform, "machine", return_value="aarch64")
    @patch.object(d2.shutil, "which", return_value=None)
    @patch.object(d2, "urlopen")
    def test_install_then_reuse(self, download, *_):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w:gz") as archive:
            info = tarfile.TarInfo("release/bin/d2")
            info.size = 4
            archive.addfile(info, io.BytesIO(b"test"))
        data.seek(0)
        download.return_value = data
        digest = hashlib.sha256(data.getvalue()).hexdigest()
        with tempfile.TemporaryDirectory() as folder, patch.object(
            Path, "home", return_value=Path(folder)
        ), patch.dict(d2.SHA256, {"linux-arm64": digest}), patch.object(
            d2, "version", side_effect=[None, d2.VERSION, d2.VERSION]
        ):
            path, status = d2.ensure_d2()
            self.assertEqual(status, "installed")
            self.assertEqual(path.read_bytes(), b"test")
            self.assertEqual(d2.ensure_d2(), (path, "cached"))
            download.assert_called_once()
