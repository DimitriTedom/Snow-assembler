from __future__ import annotations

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


def build_scale_filter(
    width: int,
    height: int,
    motion_profile: MotionProfile | None,
    duration: float,
    fps: int,
) -> str:
    return build_motion_filter(width, height, motion_profile, duration, fps)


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
) -> None:
    duration = asset.scene.duration if duration is None else duration
    video_filter = build_scale_filter(width, height, motion_profile, duration, fps)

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
) -> None:
    duration = asset.scene.duration if duration is None else duration
    video_filter = build_scale_filter(width, height, None, duration, fps)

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
        )
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise


def cleanup_temp_dir(temp_dir: Path) -> None:
    shutil.rmtree(temp_dir, ignore_errors=True)