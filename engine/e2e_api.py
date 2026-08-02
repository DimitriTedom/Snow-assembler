"""End-to-end check against a running Snow Assembler engine.

Exercises the real HTTP API (presets, project validation, the jobs endpoint,
and the multipart upload path) and asserts the narration-aware outputs:

- validation auto-detects timestamp naming
- same seed -> byte-identical renders (determinism through the full API)
- introspection fields (motionProfiles, boundaryTones, transitionProfiles,
  sceneDurations) are returned
- pause retiming moves the scene-1 cut into the narration pause
- b-roll PiP / lower-thirds / sweetened audio render through the jobs API
- outputs are H.264 + AAC (48 kHz stereo when sweetened), and the upload path
  sets its X-Snow-* headers

Requires the engine to be up:  `npm run engine:up` (or `docker compose up engine --build -d`).

Config (env vars, defaults match the docker-compose dev setup):
- ENGINE_E2E_URL        engine base URL        (default http://localhost:8001)
- ENGINE_E2E_HOST_ROOT  host root of /data/projects (default the CRAVE & CONQUER dir)
- ENGINE_E2E_PROJECT    container project dir  (default /data/projects/Snow-assembler/engine/test_episode)
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

BASE = os.getenv("ENGINE_E2E_URL", "http://localhost:8001").rstrip("/")
HOST_ROOT = Path(
    os.getenv(
        "ENGINE_E2E_HOST_ROOT",
        r"D:\SnowDev\Videos\Youtube\CRAVE & CONQUER",
    )
)
PROJECT_DIR = os.getenv(
    "ENGINE_E2E_PROJECT",
    "/data/projects/Snow-assembler/engine/test_episode",
)
FIXTURES = HOST_ROOT / PROJECT_DIR.removeprefix("/data/projects/")
TMP = Path(os.getenv("ENGINE_E2E_TMP", os.path.join(os.path.dirname(__file__), "e2e_tmp")))
TMP.mkdir(parents=True, exist_ok=True)

failures = []


def check(label, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {label}" + (f" — {detail}" if detail and condition else ""))
    if not condition:
        failures.append(f"{label}: {detail}")


def post_json(path, payload):
    request = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=180) as response:
        return json.loads(response.read())


def get_json(path):
    with urllib.request.urlopen(BASE + path, timeout=30) as response:
        return json.loads(response.read())


def poll_job(job_id, timeout=180):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = get_json(f"/assemble/jobs/{job_id}")
        if job["status"] in ("completed", "failed", "cancelled"):
            return job
        time.sleep(1.5)
    raise TimeoutError(f"job {job_id} did not finish in {timeout}s")


def file_md5(path: Path) -> str:
    digest = hashlib.md5()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def ffprobe_codecs(path: Path) -> dict[str, str]:
    ffprobe = shutil.which("ffprobe")
    result = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "stream=codec_type,codec_name",
         "-of", "default=noprint_wrappers=1", str(path)],
        capture_output=True, text=True,
    )
    codecs: dict[str, str] = {}
    name = None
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
    result = subprocess.run(
        [ffprobe, "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "csv=s=x:p=0", str(path)],
        capture_output=True, text=True,
    )
    line = result.stdout.strip()
    try:
        width, height = line.split("x")
        return int(width), int(height)
    except ValueError:
        return 0, 0


def ffprobe_audio(path: Path) -> dict:
    ffprobe = shutil.which("ffprobe")
    result = subprocess.run(
        [ffprobe, "-v", "error", "-select_streams", "a:0",
         "-show_entries", "stream=codec_name,channels,sample_rate",
         "-of", "default=noprint_wrappers=1", str(path)],
        capture_output=True, text=True,
    )
    info: dict = {}
    for line in result.stdout.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        info[key] = value
    return info


def host_path(container_path: str) -> Path:
    return HOST_ROOT / container_path.removeprefix("/data/projects/")


def container_path(host: Path) -> str:
    return "/data/projects/" + host.relative_to(HOST_ROOT).as_posix()


def build_overlay_project(tmp: Path) -> Path:
    """3-scene project with a b_roll/ folder and labelled scenes."""
    project = tmp / "overlay_project"
    project.mkdir(parents=True, exist_ok=True)
    images = project / "images"
    images.mkdir(parents=True, exist_ok=True)
    b_roll = project / "b_roll"
    b_roll.mkdir(parents=True, exist_ok=True)

    (project / "scenes.json").write_text(json.dumps({
        "timeline": [
            {"start_time": "00:00", "end_time": "00:02", "narration": "Scene one", "image_prompt": "t"},
            {"start_time": "00:02", "end_time": "00:04", "narration": "Scene two", "image_prompt": "t"},
            {"start_time": "00:04", "end_time": "00:06", "narration": "Scene three", "image_prompt": "t"},
        ]
    }), encoding="utf-8")

    source = (FIXTURES / "images" / "0000_test.png")
    for index in range(1, 4):
        (images / f"SCENE_0{index}.png").write_bytes(source.read_bytes())
    for name in ("b1.png", "b2.png"):
        (b_roll / name).write_bytes(source.read_bytes())

    (project / "narration.wav").write_bytes((FIXTURES / "narration.wav").read_bytes())
    return project


def main() -> int:
    # 1. presets
    presets = get_json("/presets")["presets"]
    preset_ids = [preset["id"] for preset in presets]
    check("presets include variety presets",
          "slideshow-natural" in preset_ids and "slideshow-aggressive" in preset_ids,
          str(preset_ids))

    # 2. validate/project
    validation = post_json("/validate/project",
                           {"project_dir": PROJECT_DIR, "media_type": "images", "image_naming": "auto"})
    check("validation matched all scenes",
          validation["matchedCount"] == 2 and validation["missingCount"] == 0,
          json.dumps(validation))
    check("validation auto-detected timestamp naming",
          validation["imageNaming"] == "timestamp", validation["imageNaming"])
    check("validation total duration", validation["totalDuration"] == 5.0,
          str(validation["totalDuration"]))

    # 3. assemble via jobs, same seed twice -> byte-identical
    base_payload = {
        "project_dir": PROJECT_DIR,
        "media_type": "images",
        "image_naming": "auto",
        "width": 1280,
        "height": 720,
        "fps": 24,
        "motion": "auto",
        "motion_intensity": 1.0,
        "seed": 42,
        "narration_probe": True,
        "retime": True,
        "transition": "auto",
        "transition_duration": 0.4,
        "quality": "draft",
        "export_captions": False,
    }

    outputs: list[Path] = []
    results: list[dict] = []
    for index in (1, 2):
        payload = dict(base_payload, output_filename=f"e2e_seed42_run{index}.mp4")
        started = post_json("/assemble/jobs", payload)
        job = poll_job(started["jobId"])
        check(f"job {index} completed", job["status"] == "completed",
              job.get("error") or job.get("message"))
        result = job["result"] or {}
        check(f"job {index} result has outputPath", bool(result.get("outputPath")),
              str(result))
        if result.get("outputPath"):
            outputs.append(host_path(result["outputPath"]))
            results.append(result)

    for index, path in enumerate(outputs, start=1):
        check(f"run {index} output exists on host",
              path.exists() and path.stat().st_size > 1000, str(path))

    if len(outputs) == 2:
        check("same seed is byte-identical", file_md5(outputs[0]) == file_md5(outputs[1]),
              f"{file_md5(outputs[0])} vs {file_md5(outputs[1])}")

    if results:
        first = results[0]
        check("result introspection: motionProfiles",
              len(first.get("motionProfiles") or []) == 2,
              json.dumps(first.get("motionProfiles")))
        check("result introspection: boundaryTones",
              len(first.get("boundaryTones") or []) == 1,
              str(first.get("boundaryTones")))
        check("result introspection: transitionProfiles",
              len(first.get("transitionProfiles") or []) == 1,
              str(first.get("transitionProfiles")))
        scene_durations = first.get("sceneDurations")
        check("result introspection: sceneDurations present",
              scene_durations is not None, str(scene_durations))
        check("result introspection: cutAheadOffsets key present",
              "cutAheadOffsets" in first, str(first.get("cutAheadOffsets")))
        if scene_durations:
            check("retime snapped boundary into pause", scene_durations[0] > 2.0,
                  str(scene_durations))
            check("retimed durations sum to timeline",
                  sum(scene_durations) == 5.0, str(scene_durations))

    if outputs:
        codecs = ffprobe_codecs(outputs[0])
        check("output codecs h264+aac",
              codecs.get("video") == "h264" and codecs.get("audio") == "aac",
              str(codecs))

    # 3b. post grade + letterbox through the jobs API
    grade_payload = dict(
        base_payload,
        output_filename="e2e_grade.mp4",
        grade=0.6,
        letterbox=True,
    )
    started = post_json("/assemble/jobs", grade_payload)
    grade_job = poll_job(started["jobId"])
    check("grade job completed", grade_job["status"] == "completed",
          grade_job.get("error") or grade_job.get("message"))
    grade_result = grade_job.get("result") or {}
    if grade_result.get("outputPath"):
        grade_path = host_path(grade_result["outputPath"])
        check("grade output exists", grade_path.exists() and grade_path.stat().st_size > 1000,
              str(grade_path))
        width, height = ffprobe_dimensions(grade_path)
        check("letterbox frame is 25% taller",
              (width, height) == (1280, 900), f"{width}x{height}")

    # 3c. b-roll PiP + lower-third titles through the jobs API
    overlay_project = build_overlay_project(TMP)
    overlay_payload = {
        "project_dir": container_path(overlay_project),
        "media_type": "images",
        "image_naming": "sequential",
        "width": 1280,
        "height": 720,
        "fps": 24,
        "motion": "none",
        "transition": "none",
        "seed": 1,
        "narration_probe": False,
        "retime": False,
        "quality": "draft",
        "b_roll": True,
        "b_roll_images_dir": container_path(overlay_project / "b_roll"),
        "overlay_text": True,
        "output_filename": "e2e_overlay.mp4",
    }
    started = post_json("/assemble/jobs", overlay_payload)
    overlay_job = poll_job(started["jobId"])
    check("overlay job completed", overlay_job["status"] == "completed",
          overlay_job.get("error") or overlay_job.get("message"))
    overlay_result = overlay_job.get("result") or {}
    b_roll_profiles = overlay_result.get("bRollProfiles")
    text_overlays = overlay_result.get("textOverlays")
    check("bRollProfiles picked the interior scene",
          b_roll_profiles is not None
          and b_roll_profiles[0] is None and b_roll_profiles[2] is None
          and b_roll_profiles[1] is not None,
          json.dumps(b_roll_profiles))
    check("textOverlays cover every labelled scene",
          text_overlays is not None and all(item is not None for item in text_overlays),
          json.dumps(text_overlays))
    if overlay_result.get("outputPath"):
        overlay_path = host_path(overlay_result["outputPath"])
        overlay_codecs = ffprobe_codecs(overlay_path)
        check("overlay output codecs h264+aac",
              overlay_codecs.get("video") == "h264" and overlay_codecs.get("audio") == "aac",
              str(overlay_codecs))

    # 3d. audio sweetening through the jobs API (procedural bed)
    sweet_payload = {
        "project_dir": container_path(overlay_project),
        "media_type": "images",
        "image_naming": "sequential",
        "width": 1280,
        "height": 720,
        "fps": 24,
        "motion": "none",
        "transition": "none",
        "seed": 1,
        "narration_probe": False,
        "retime": False,
        "quality": "draft",
        "sweeten_audio": True,
        "output_filename": "e2e_sweet.mp4",
    }
    started = post_json("/assemble/jobs", sweet_payload)
    sweet_job = poll_job(started["jobId"])
    check("sweeten job completed", sweet_job["status"] == "completed",
          sweet_job.get("error") or sweet_job.get("message"))
    if sweet_job.get("result", {}).get("outputPath"):
        sweet_path = host_path(sweet_job["result"]["outputPath"])
        sweet_codecs = ffprobe_codecs(sweet_path)
        check("sweetened output codecs h264+aac",
              sweet_codecs.get("video") == "h264" and sweet_codecs.get("audio") == "aac",
              str(sweet_codecs))
        sweet_audio = ffprobe_audio(sweet_path)
        check("sweetened audio is 48kHz stereo aac",
              sweet_audio.get("codec_name") == "aac"
              and sweet_audio.get("channels") == "2"
              and sweet_audio.get("sample_rate") == "48000",
              str(sweet_audio))

    # 4. upload endpoint (multipart) exercises Form fields incl. narration_probe/retime
    boundary = "----snow-e2e-" + uuid.uuid4().hex
    parts: list[bytes] = []

    def add_field(name, value):
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode()
        )

    def add_file(name, filename, content_type, data):
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; filename=\"{filename}\"\r\n"
            f"Content-Type: {content_type}\r\n\r\n".encode() + data + b"\r\n"
        )

    add_field("width", "1280")
    add_field("height", "720")
    add_field("fps", "24")
    add_field("motion", "auto")
    add_field("transition", "auto")
    add_field("quality", "draft")
    add_field("seed", "7")
    add_field("narration_probe", "true")
    add_field("retime", "true")
    add_field("b_roll", "true")
    add_field("overlay_text", "true")
    add_field("sweeten_audio", "true")
    add_field("output_filename", "upload_e2e.mp4")
    add_file("scenes_json", "scenes.json", "application/json", (FIXTURES / "scenes.json").read_bytes())
    add_file("narration", "narration.wav", "audio/wav", (FIXTURES / "narration.wav").read_bytes())
    add_file("music", "bed.wav", "audio/wav", (FIXTURES / "narration.wav").read_bytes())
    add_file("images", "0000_test.png", "image/png", (FIXTURES / "images" / "0000_test.png").read_bytes())
    add_file("images", "0002_test.png", "image/png", (FIXTURES / "images" / "0002_test.png").read_bytes())
    add_file("b_roll_images", "b1.png", "image/png", (FIXTURES / "images" / "0000_test.png").read_bytes())
    body = b"".join(parts) + f"--{boundary}--\r\n".encode()

    request = urllib.request.Request(
        BASE + "/assemble/images/upload",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    upload_out = TMP / "upload_e2e.mp4"
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            upload_out.write_bytes(response.read())
            headers = {key.lower(): value for key, value in response.headers.items()}
        check("upload returned a file", upload_out.stat().st_size > 1000,
              str(upload_out.stat().st_size))
        check("upload sets X-Snow-Scene-Count", headers.get("x-snow-scene-count") == "2",
              str(headers.get("x-snow-scene-count")))
        check("upload sets X-Snow-Total-Duration", headers.get("x-snow-total-duration") == "5.0",
              str(headers.get("x-snow-total-duration")))
        check("upload b-roll count is 0 on a 2-scene timeline",
              headers.get("x-snow-b-roll-count") == "0",
              str(headers.get("x-snow-b-roll-count")))
        check("upload text-overlay count matches scenes",
              headers.get("x-snow-text-overlay-count") == "2",
              str(headers.get("x-snow-text-overlay-count")))
        check("upload reports sweetened audio",
              headers.get("x-snow-sweetened") == "true",
              str(headers.get("x-snow-sweetened")))
        upload_codecs = ffprobe_codecs(upload_out)
        check("upload output codecs h264+aac",
              upload_codecs.get("video") == "h264" and upload_codecs.get("audio") == "aac",
              str(upload_codecs))
        upload_audio = ffprobe_audio(upload_out)
        check("upload sweetened audio is 48kHz stereo aac",
              upload_audio.get("codec_name") == "aac"
              and upload_audio.get("channels") == "2"
              and upload_audio.get("sample_rate") == "48000",
              str(upload_audio))
    except urllib.error.HTTPError as error:
        check("upload succeeded", False, f"HTTP {error.code}: {error.read()[:400]}")

    print()
    if failures:
        print(f"E2E FAILED: {len(failures)} failure(s)")
        for failure in failures:
            print(" -", failure)
        return 1
    print("E2E OK: all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
