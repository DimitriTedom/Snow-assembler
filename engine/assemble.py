from __future__ import annotations

import math
import random
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ffmpeg_util import QualityPreset, encode_args, ensure_ffmpeg, run_command
from audio import NarrationProbe, probe_narration
from images import SceneAsset
from motion import MotionMode, MotionProfile, build_motion_filter, generate_motion_profiles
from transitions import TransitionMode, concat_clips
from videos import VideoAsset

ProgressCallback = Callable[[int, int, str], None] | None

# Cut-ahead pacing (L-cuts): how far a beat cut may lead the narration line.
_CUT_AHEAD_MIN = 0.1
_CUT_AHEAD_MAX = 0.35


@dataclass(frozen=True)
class AssemblyResult:
    output_path: Path
    scene_count: int
    total_duration: float
    temp_dir: Path
    captions_path: Path | None = None
    motion_profiles: list[dict] | None = None
    boundary_tones: list[bool] | None = None
    transition_profiles: list[dict] | None = None
    scene_durations: list[float] | None = None
    cut_ahead_offsets: list[float] | None = None


def build_scale_filter(
    width: int,
    height: int,
    motion_profile: MotionProfile | None,
    duration: float,
    fps: int,
) -> str:
    return build_motion_filter(width, height, motion_profile, duration, fps)


def build_grade_filter(
    width: int,
    height: int,
    *,
    grade: float = 0.0,
    letterbox: bool = False,
    seed: int | None = None,
) -> str:
    """Post-grade filter chain for the ``grade``/``letterbox`` settings.

    Empty string when nothing is requested, so existing renders stay untouched
    (and stay byte-identical for determinism). ``grade`` in [0, 1] scales a
    subtle vignette, film grain and a gentle contrast/saturation lift; the
    grain is seeded so two runs with the same seed render identical frames.
    ``letterbox`` adds cinema bars on top and bottom, growing the frame height
    by 25%.
    """
    if grade <= 0 and not letterbox:
        return ""
    parts: list[str] = []
    if grade > 0:
        strength = min(1.0, max(0.0, grade))
        parts.append(
            f"eq=contrast={1.0 + 0.12 * strength:.3f}:"
            f"saturation={1.0 + 0.08 * strength:.3f}"
        )
        parts.append(
            f"vignette=angle={math.pi / 5.0 * (0.5 + 0.6 * strength):.5f}"
        )
        grain = int(strength * 10 + 0.5)
        if grain > 0:
            noise = f"noise=alls={grain}:allf=t"
            if seed is not None:
                noise += f":all_seed={seed}"
            parts.append(noise)
    if letterbox:
        bar = max(1, round(height * 0.125))
        parts.append(
            f"pad=w={width}:h={height + 2 * bar}:x=0:y={bar}:color=black"
        )
    return ",".join(parts)


def image_to_clip(
    ffmpeg: str,
    asset: SceneAsset,
    output_path: Path,
    *,
    width: int,
    height: int,
    fps: int,
    motion_profile: MotionProfile | None = None,
    quality: QualityPreset = "standard",
    duration: float | None = None,
    grade: float = 0.0,
    letterbox: bool = False,
    grade_seed: int | None = None,
) -> None:
    duration = asset.scene.duration if duration is None else duration
    video_filter = build_scale_filter(width, height, motion_profile, duration, fps)
    grade_filter = build_grade_filter(
        width, height, grade=grade, letterbox=letterbox, seed=grade_seed
    )
    if grade_filter:
        video_filter = f"{video_filter},{grade_filter}"

    command = [
        ffmpeg,
        "-y",
        "-loop",
        "1",
        "-i",
        str(asset.image_path),
        "-t",
        f"{duration:.3f}",
        "-vf",
        video_filter,
        "-c:v",
        "libx264",
        *encode_args(quality),
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(fps),
        "-an",
        str(output_path),
    ]

    run_command(command, f"Failed to render scene {asset.scene.id:02d}")


def video_to_clip(
    ffmpeg: str,
    asset: VideoAsset,
    output_path: Path,
    *,
    width: int,
    height: int,
    fps: int,
    quality: QualityPreset = "standard",
    duration: float | None = None,
    grade: float = 0.0,
    letterbox: bool = False,
    grade_seed: int | None = None,
) -> None:
    duration = asset.scene.duration if duration is None else duration
    video_filter = build_scale_filter(width, height, None, duration, fps)
    grade_filter = build_grade_filter(
        width, height, grade=grade, letterbox=letterbox, seed=grade_seed
    )
    if grade_filter:
        video_filter = f"{video_filter},{grade_filter}"

    command = [
        ffmpeg,
        "-y",
        "-i",
        str(asset.video_path),
        "-t",
        f"{duration:.3f}",
        "-vf",
        video_filter,
        "-c:v",
        "libx264",
        *encode_args(quality),
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(fps),
        "-an",
        str(output_path),
    ]

    run_command(command, f"Failed to trim scene {asset.scene.id:02d} ({asset.video_path.name})")


def mux_audio(
    ffmpeg: str,
    video_path: Path,
    audio_path: Path,
    output_path: Path,
) -> None:
    command = [
        ffmpeg,
        "-y",
        "-i",
        str(video_path),
        "-i",
        str(audio_path),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-shortest",
        str(output_path),
    ]

    run_command(command, "Failed to mux narration audio.")


def _probe_narration_safe(audio_path: Path) -> NarrationProbe | None:
    try:
        return probe_narration(audio_path)
    except Exception:
        return None


def _motion_summaries(motion_profiles: list[MotionProfile | None] | None) -> list[dict] | None:
    if motion_profiles is None:
        return None
    return [profile.to_dict() if profile else None for profile in motion_profiles]


def _boundary_tones(
    probe: NarrationProbe | None,
    assets,
    snapped: list[bool] | None = None,
) -> list[bool] | None:
    if probe is None or len(assets) < 2:
        return None
    return [
        True
        if snapped and snapped[index]
        else probe.boundary_tone(assets[index].scene.end, assets[index + 1].scene.start)
        for index in range(len(assets) - 1)
    ]


def _retimed_plan(
    probe: NarrationProbe | None,
    assets,
    *,
    retime: bool,
    total: float,
) -> tuple[list[float] | None, list[bool] | None]:
    """Effective per-scene durations when pause retiming is active.

    Cut points are snapped into narration pauses; the resulting durations
    still sum to ``total``, so the overall video length never changes.
    Returns (None, None) when there is nothing to retime.
    """
    if probe is None or not retime or len(assets) < 2:
        return None, None
    boundaries = [asset.scene.end for asset in assets[:-1]]
    retimed, snapped = probe.retimed_boundaries(boundaries, end=total)
    starts = [0.0] + retimed
    ends = retimed + [total]
    durations = [round(ends[i] - starts[i], 3) for i in range(len(assets))]
    return durations, snapped


def _cut_ahead_boundaries(
    base: list[float],
    *,
    total: float,
    boundary_tones: list[bool] | None,
    snapped: list[bool] | None,
    seed: int | None,
    max_shift: float = _CUT_AHEAD_MAX,
    min_hold: float = 0.5,
) -> tuple[list[float], list[float]]:
    """Move beat boundaries slightly earlier than the narration (L-cut push).

    ``base`` holds the narration-synced cut points (nominal scene ends, or the
    retimed ones). Beat boundaries — hard ``boundary_tones`` that were *not*
    snapped onto a pause — lead the narration by a seeded amount in
    [``_CUT_AHEAD_MIN``, ``max_shift``], so the next image appears just before
    its line lands. Breath cuts and un-probed edits stay put. Each scene keeps
    at least ``min_hold`` seconds.

    Returns ``(shifted, offsets)``: the effective cut points and, per boundary,
    how many seconds the visual leads the narration (0.0 when it does not).
    """
    if not base:
        return [], []
    rng = random.Random(seed)
    shifted: list[float] = []
    offsets: list[float] = []
    prev = 0.0
    for index, boundary in enumerate(base):
        eligible = boundary_tones is not None and bool(boundary_tones[index])
        if eligible and snapped:
            eligible = not snapped[index]
        lead = round(rng.uniform(_CUT_AHEAD_MIN, max_shift), 3) if eligible else 0.0
        point = max(boundary - lead, prev + min_hold)
        point = min(point, total - min_hold)
        shifted.append(round(point, 3))
        offsets.append(max(0.0, round(boundary - point, 3)))
        prev = point
    return shifted, offsets


def _apply_cut_ahead(
    probe: NarrationProbe | None,
    assets,
    *,
    effective_durations: list[float] | None,
    boundary_tones: list[bool] | None,
    snapped: list[bool] | None,
    cut_ahead: bool,
    seed: int | None,
    total: float,
    cut_ahead_max: float,
) -> tuple[list[float] | None, list[float] | None]:
    """Return ``(durations, offsets)`` after L-cut pacing, if it applies.

    Beat cuts are pushed a seeded amount earlier than the narration while the
    total stays fixed. ``offsets`` is None when nothing moved, so callers can
    keep the retimed/nominal plan untouched.
    """
    if probe is None or not cut_ahead or len(assets) < 2:
        return effective_durations, None
    if effective_durations is not None:
        boundaries: list[float] = []
        cursor = 0.0
        for duration in effective_durations[:-1]:
            cursor = round(cursor + duration, 3)
            boundaries.append(cursor)
    else:
        boundaries = [asset.scene.end for asset in assets[:-1]]

    shifted, offsets = _cut_ahead_boundaries(
        boundaries,
        total=total,
        boundary_tones=boundary_tones,
        snapped=snapped,
        seed=seed,
        max_shift=cut_ahead_max,
    )
    if not any(offset > 0 for offset in offsets):
        return effective_durations, None

    starts = [0.0] + shifted
    ends = shifted + [total]
    durations = [round(ends[i] - starts[i], 3) for i in range(len(assets))]
    return durations, offsets


def assemble_video_episode(
    assets: list[VideoAsset],
    audio_path: Path,
    output_path: Path,
    *,
    width: int = 1920,
    height: int = 1080,
    fps: int = 30,
    transition: TransitionMode = "none",
    transition_duration: float = 0.4,
    quality: QualityPreset = "standard",
    seed: int | None = None,
    narration_probe: bool = True,
    retime: bool = True,
    cut_ahead: bool = True,
    cut_ahead_max: float = _CUT_AHEAD_MAX,
    grade: float = 0.0,
    letterbox: bool = False,
    on_progress: ProgressCallback = None,
) -> AssemblyResult:
    if not assets:
        raise ValueError("No matched scene videos to assemble.")

    if not audio_path.exists():
        raise FileNotFoundError(f"Narration audio not found: {audio_path}")

    ffmpeg = ensure_ffmpeg()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    temp_dir = Path(tempfile.mkdtemp(prefix="snow-assembler-video-"))
    clip_paths: list[Path] = []
    durations: list[float] = []

    try:
        total = len(assets)
        nominal_total = round(sum(asset.scene.duration for asset in assets), 3)
        probe = (
            _probe_narration_safe(audio_path)
            if narration_probe and (retime or transition == "auto")
            else None
        )
        effective_durations, snapped = _retimed_plan(
            probe, assets, retime=retime, total=nominal_total
        )
        boundary_tones = _boundary_tones(probe, assets, snapped=snapped)
        effective_durations, cut_ahead_offsets = _apply_cut_ahead(
            probe,
            assets,
            effective_durations=effective_durations,
            boundary_tones=boundary_tones,
            snapped=snapped,
            cut_ahead=cut_ahead,
            seed=seed,
            total=nominal_total,
            cut_ahead_max=cut_ahead_max,
        )
        for index, asset in enumerate(assets, start=1):
            if on_progress:
                on_progress(index, total, "rendering_clips")
            clip_path = temp_dir / f"scene_{asset.scene.id:04d}.mp4"
            duration = effective_durations[index - 1] if effective_durations else asset.scene.duration
            video_to_clip(
                ffmpeg,
                asset,
                clip_path,
                width=width,
                height=height,
                fps=fps,
                quality=quality,
                duration=duration,
                grade=grade,
                letterbox=letterbox,
                grade_seed=seed + index if seed is not None else None,
            )
            clip_paths.append(clip_path)
            durations.append(duration)

        if on_progress:
            on_progress(total, total, "concatenating")

        silent_video = temp_dir / "video_only.mp4"
        transition_profiles = concat_clips(
            clip_paths,
            silent_video,
            transition=transition,
            transition_duration=transition_duration,
            scene_durations=durations,
            fps=fps,
            seed=seed,
            boundary_tones=boundary_tones,
        )

        if on_progress:
            on_progress(total, total, "muxing_audio")

        mux_audio(ffmpeg, silent_video, audio_path, output_path)

        total_duration = round(sum(asset.scene.duration for asset in assets), 3)
        return AssemblyResult(
            output_path=output_path,
            scene_count=len(assets),
            total_duration=total_duration,
            temp_dir=temp_dir,
            boundary_tones=boundary_tones,
            transition_profiles=[profile.to_dict() for profile in transition_profiles],
            scene_durations=effective_durations,
            cut_ahead_offsets=cut_ahead_offsets,
        )
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise


def assemble_image_episode(
    assets: list[SceneAsset],
    audio_path: Path,
    output_path: Path,
    *,
    width: int = 1920,
    height: int = 1080,
    fps: int = 30,
    motion: MotionMode = "none",
    motion_intensity: float = 1.0,
    seed: int | None = None,
    motion_profiles: list[MotionProfile | None] | None = None,
    transition: TransitionMode = "none",
    transition_duration: float = 0.4,
    quality: QualityPreset = "standard",
    narration_probe: bool = True,
    retime: bool = True,
    cut_ahead: bool = True,
    cut_ahead_max: float = _CUT_AHEAD_MAX,
    grade: float = 0.0,
    letterbox: bool = False,
    on_progress: ProgressCallback = None,
) -> AssemblyResult:
    if not assets:
        raise ValueError("No matched scene assets to assemble.")

    if not audio_path.exists():
        raise FileNotFoundError(f"Narration audio not found: {audio_path}")

    ffmpeg = ensure_ffmpeg()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    temp_dir = Path(tempfile.mkdtemp(prefix="snow-assembler-"))
    clip_paths: list[Path] = []
    durations: list[float] = []

    try:
        total = len(assets)
        nominal_total = round(sum(asset.scene.duration for asset in assets), 3)
        probe = (
            _probe_narration_safe(audio_path)
            if narration_probe and (retime or motion == "auto" or transition == "auto")
            else None
        )
        effective_durations, snapped = _retimed_plan(
            probe, assets, retime=retime, total=nominal_total
        )
        boundary_tones = _boundary_tones(probe, assets, snapped=snapped)
        effective_durations, cut_ahead_offsets = _apply_cut_ahead(
            probe,
            assets,
            effective_durations=effective_durations,
            boundary_tones=boundary_tones,
            snapped=snapped,
            cut_ahead=cut_ahead,
            seed=seed,
            total=nominal_total,
            cut_ahead_max=cut_ahead_max,
        )

        if motion_profiles is None:
            emphases = None
            scene_durations = None
            if probe is not None:
                if effective_durations is not None:
                    starts = [0.0]
                    for item in effective_durations[:-1]:
                        starts.append(starts[-1] + item)
                    emphases = [
                        probe.emphasis_in(starts[i], starts[i] + effective_durations[i])
                        for i in range(len(assets))
                    ]
                    scene_durations = effective_durations
                else:
                    emphases = [
                        probe.emphasis_in(asset.scene.start, asset.scene.end)
                        for asset in assets
                    ]
                    scene_durations = [asset.scene.duration for asset in assets]
            motion_profiles = generate_motion_profiles(
                total,
                mode=motion,
                seed=seed,
                intensity=motion_intensity,
                emphases=emphases,
                scene_durations=scene_durations,
            )
        if len(motion_profiles) != total:
            raise ValueError("motion_profiles length must match assets.")

        for index, asset in enumerate(assets, start=1):
            if on_progress:
                on_progress(index, total, "rendering_clips")
            clip_path = temp_dir / f"scene_{asset.scene.id:04d}.mp4"
            duration = effective_durations[index - 1] if effective_durations else asset.scene.duration
            image_to_clip(
                ffmpeg,
                asset,
                clip_path,
                width=width,
                height=height,
                fps=fps,
                motion_profile=motion_profiles[index - 1],
                quality=quality,
                duration=duration,
                grade=grade,
                letterbox=letterbox,
                grade_seed=seed + index if seed is not None else None,
            )
            clip_paths.append(clip_path)
            durations.append(duration)

        if on_progress:
            on_progress(total, total, "concatenating")

        silent_video = temp_dir / "video_only.mp4"
        transition_profiles = concat_clips(
            clip_paths,
            silent_video,
            transition=transition,
            transition_duration=transition_duration,
            scene_durations=durations,
            fps=fps,
            seed=seed,
            boundary_tones=boundary_tones,
        )

        if on_progress:
            on_progress(total, total, "muxing_audio")

        mux_audio(ffmpeg, silent_video, audio_path, output_path)

        total_duration = round(sum(asset.scene.duration for asset in assets), 3)
        return AssemblyResult(
            output_path=output_path,
            scene_count=len(assets),
            total_duration=total_duration,
            temp_dir=temp_dir,
            motion_profiles=_motion_summaries(motion_profiles),
            boundary_tones=boundary_tones,
            transition_profiles=[profile.to_dict() for profile in transition_profiles],
            scene_durations=effective_durations,
            cut_ahead_offsets=cut_ahead_offsets,
        )
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise


def cleanup_temp_dir(temp_dir: Path) -> None:
    shutil.rmtree(temp_dir, ignore_errors=True)