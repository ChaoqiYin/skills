"""Annotate a real recording without changing its timeline."""

import argparse
import json
import math
from pathlib import Path
import subprocess
import tempfile

from PIL import Image, ImageDraw, ImageFont


def probe(path):
    result = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
        "stream=width,height,duration:format=duration", "-of", "json", path])
    data = json.loads(result)
    if not data["streams"]:
        raise ValueError("No video stream")
    stream = data["streams"][0]
    return stream["width"], stream["height"], float(
        stream.get("duration") or data["format"]["duration"])


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n", *args], check=True)


def render(source, cues, font_path, output, work):
    width, height, duration = probe(source)
    if not isinstance(cues, list) or not cues or not math.isfinite(duration):
        raise ValueError("Expected timed captions and a finite recording")
    size = max(18, width // 36)
    font = ImageFont.truetype(str(font_path), size)
    band = size * 2
    args = ["-i", source]
    filters = [f"[0:v]setpts=PTS-STARTPTS,pad=ceil(iw/2)*2:ceil(ih/2)*2+{band}[v0]"]
    previous = 0
    for i, cue in enumerate(cues, 1):
        start, end = float(cue["start"]), float(cue["end"])
        text = cue["text"].strip()
        if not previous <= start < end <= duration or end - start < max(1, len(text) / 6):
            raise ValueError(f"Invalid timing or short hold at cue {i}")
        previous = end
        if not text or len(text.splitlines()) != 1 or font.getlength(text) > width - size:
            raise ValueError(f"Expected one readable line at cue {i}")
        strip = Image.new("RGB", (width, band), "#111827")
        ImageDraw.Draw(strip).text((width // 2, size), text, font=font, anchor="mm", fill="white")
        label = work / f"{i}.png"
        strip.save(label)
        args.extend(["-i", label])
        enable = f"enable='gte(t,{start})*lt(t,{end})'"
        effect = ""
        if "box" in cue:
            x, y, w, h = map(int, cue["box"])
            if not (0 <= x < x + w <= width and 0 <= y < y + h <= height):
                raise ValueError(f"Box outside recording at cue {i}")
            effect = f",drawbox={x}:{y}:{w}:{h}:yellow:3:{enable}"
        filters.append(f"[v{i-1}][{i}:v]overlay=0:H-h:{enable}{effect}[v{i}]")
    video = work / "video.mp4"
    ffmpeg(*args, "-filter_complex", ";".join(filters), "-map", f"[v{len(cues)}]",
           "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", video)
    actual = probe(video)[2]
    if abs(actual - duration) > 0.25:
        raise ValueError("Unexpected duration change")
    ffmpeg("-i", video, "-f", "null", "-")
    for i, cue in enumerate(cues, 1):
        middle = (float(cue["start"]) + float(cue["end"])) / 2
        frame = work / f"cue-{i}.png"
        ffmpeg("-ss", str(middle), "-i", video, "-frames:v", "1", frame)
        if not frame.is_file():
            raise ValueError(f"Missing preview for cue {i}")
    output.mkdir()
    for frame in work.glob("cue-*.png"):
        frame.rename(output / frame.name)
    video.rename(output / "video.mp4")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "cues", "font", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=args.output.parent) as folder:
        render(args.source, json.loads(args.cues.read_text(encoding="utf-8")),
               args.font, args.output, Path(folder))
