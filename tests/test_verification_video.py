import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "plugins/bottack/skills/verification-video/scripts/render.py"


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe")
                     and importlib.util.find_spec("PIL"), "Video tools unavailable")
class VideoTests(unittest.TestCase):
    def setUp(self):
        from PIL import ImageFont
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        try:
            font = ImageFont.truetype("Arial.ttf" if sys.platform == "darwin" else "DejaVuSans.ttf", 18)
        except OSError:
            self.skipTest("Test font unavailable")
        self.command = [sys.executable, SCRIPT, "raw.mp4", "cues.json", font.path, "review"]
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "color=c=navy:s=640x360:d=4", "-c:v", "mpeg4", "raw.mp4"],
                       cwd=self.root, check=True)

    def run_video(self, cues):
        (self.root / "cues.json").write_text(json.dumps(cues))
        return subprocess.run(self.command, cwd=self.root, capture_output=True, text=True)

    def test_caption_and_timed_box(self):
        from PIL import Image
        result = self.run_video([dict(start=0, end=2, text="Open", box=[50, 40, 100, 60]),
                                 dict(start=2, end=4, text="Saved")])
        self.assertEqual(result.returncode, 0, result.stderr)
        for i in (1, 2):
            with Image.open(self.root / f"review/cue-{i}.png") as frame:
                self.assertGreater(frame.height, 360)
                self.assertEqual(frame.getpixel((51, 41))[0] > 180, i == 1)
                self.assertGreater(frame.crop((0, 360, 640, frame.height)).getextrema()[0][1], 180)

    def test_invalid_timeline(self):
        result = self.run_video([dict(start=2, end=5, text="Saved")])
        self.assertIn("Invalid timing", result.stderr)
        self.assertFalse((self.root / "review").exists())
