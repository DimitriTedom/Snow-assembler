from __future__ import annotations

import array
import hashlib
import math
import shutil
import struct
import subprocess
import wave
import zlib
from pathlib import Path

from audio import NarrationProbe
from scenes import AssemblerScene, format_match_key

SAMPLE_RATE = 16_000


def probe_from_rms(
    rms: list[float],
    *,
    window: float = 0.05,
    sample_rate: int = SAMPLE_RATE,
    duration: float | None = None,
) -> NarrationProbe:
    return NarrationProbe(
        sample_rate=sample_rate,
        window_seconds=window,
        rms=tuple(rms),
        duration=duration if duration is not None else len(rms) * window,
    )


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def write_png(path: Path, width: int = 320, height: int = 180, rgb=(80, 140, 200)) -> None:
    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    row = b"\x00" + bytes(rgb) * width
    raw = row * height
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )
    path.write_bytes(png)


def make_narration_wav(
    path: Path,
    seconds: float,
    *,
    sample_rate: int = SAMPLE_RATE,
    speech_level: float = 0.2,
    quiet: list[tuple[float, float]] | None = None,
) -> Path:
    quiet = quiet or []
    count = int(sample_rate * seconds)
    samples = array.array("h")
    freq = 220.0
    for index in range(count):
        time = index / sample_rate
        amplitude = 0.0
        for qs, qe in quiet:
            if qs <= time < qe:
                break
        else:
            amplitude = speech_level
        samples.append(int(amplitude * 32767.0 * math.sin(2 * math.pi * freq * time)))
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(samples.tobytes())
    return path


def build_scenes(durations: list[float]) -> list[AssemblerScene]:
    scenes: list[AssemblerScene] = []
    start = 0.0
    for index, duration in enumerate(durations, start=1):
        end = round(start + duration, 3)
        scenes.append(
            AssemblerScene(
                id=index,
                start=start,
                end=end,
                duration=round(duration, 3),
                text="",
                match_key=format_match_key(start),
            )
        )
        start = end
    return scenes


def ffprobe_codecs(path: Path) -> dict[str, str]:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return {}
    result = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,codec_name",
            "-of",
            "default=noprint_wrappers=1",
            str(path),
        ],
        capture_output=True,
        text=True,
    )
    codecs: dict[str, str] = {}
    name: str | None = None
    for line in result.stdout.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key == "codec_name":
            name = value
        elif key == "codec_type" and name:
            codecs[value] = name
            name = None
    return codecs


def ffprobe_dimensions(path: Path) -> tuple[int, int]:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return 0, 0
    result = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "csv=s=x:p=0",
            str(path),
        ],
        capture_output=True,
        text=True,
    )
    line = result.stdout.strip()
    if "x" not in line:
        return 0, 0
    try:
        width, height = line.split("x")
        return int(width), int(height)
    except ValueError:
        return 0, 0


def file_md5(path: Path) -> str:
    digest = hashlib.md5()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()
