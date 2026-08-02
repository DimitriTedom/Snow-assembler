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
from audio_mix import generate_synth_bed, sweeten_audio as render_sweetened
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
    b_roll_profiles: list[dict | None] | None = None
    text_overlays: list[dict | None] | None = None


@dataclass(frozen=True)
class SceneOverlay:
    b_roll: Path | None = None
    text: str | None = None

    @property
    def active(self) -> bool:
        return self.b_roll is not None or self.text is not None


_FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
]


def resolve_font_file() -> str | None:
    """First available TrueType/OpenType font for ``drawtext``, or None."""
    for candidate in _FONT_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    return None


def escape_drawtext(text: str) -> str:
    """Escape a label for a single-quoted ``drawtext=text=`` value.

    Percent signs expand template expressions, and filtergraph quoting has no
    escape inside single quotes, so a literal apostrophe must be closed and
    reopened.
    """
    return text.replace("%", "%%").replace("'", "'\\''")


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


def build_overlay_graph(
    width: int,
    height: int,
    video_filter: str,
    *,
    b_roll: Path | None,
    text: str | None,
    font: str | None,
) -> tuple[str, str] | None:
    """Return ``(filter_complex, map_label)`` for PiP + lower-third overlays.

    None when the scene has nothing to overlay, so the caller keeps the plain
    ``-vf`` path and renders stay byte-identical whenever overlays are off.
    ``b_roll`` becomes a seeded ~25%-width picture-in-picture in the bottom
    right; ``text`` becomes a lower-third title (skipped when no ``font``).
    """
    if b_roll is None and text is None:
        return None
    parts: list[str] = [f"[0:v]{video_filter}[v0]"]
    index = 0
    if b_roll is not None:
        pip_w = max(2, round(width * 0.25 / 2) * 2)
        parts.append(f"[1:v]scale={pip_w}:-2,format=yuv420p[br]")
        parts.append(
            f"[v{index}][br]overlay=x=W-w-16:y=H-h-16:shortest=1[v{index + 1}]"
        )
        index += 1
    if text is not None and font is not None:
        size = max(12, round(height * 0.045))
        margin = max(8, round(height * 0.05))
        fontfile = font.replace(":", "\\\\:")
        parts.append(
            f"[v{index}]drawtext=fontfile={fontfile}:"
            f"text='{escape_drawtext(text)}':"
            f"fontcolor=white:fontsize={size}:"
            f"x=(w-text_w)/2:y=h-text_h-{margin}:"
            f"box=1:boxcolor=black@0.45:boxborderw=10:"
            f"enable='gte(t,0.6)'[v{index + 1}]"
        )
        index += 1
    return ";".join(parts), f"[v{index}]"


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
    b_roll: Path | None = None,
    text: str | None = None,
    font: str | None = None,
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
    ]
    if b_roll is not None:
        command += ["-loop", "1", "-i", str(b_roll), "-t", f"{duration:.3f}"]

    graph = build_overlay_graph(
        width, height, video_filter, b_roll=b_roll, text=text, font=font
    )
    if graph is not None:
        graph_str, map_label = graph
        command += ["-filter_complex", graph_str, "-map", map_label]
    else:
        command += ["-vf", video_filter]

    command += [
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
    text: str | None = None,
    font: str | None = None,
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
    ]
    graph = build_overlay_graph(
        width, height, video_filter, b_roll=None, text=text, font=font
    )
    if graph is not None:
        graph_str, map_label = graph
        command += ["-filter_complex", graph_str, "-map", map_label]
    else:
        command += ["-vf", video_filter]

    command += [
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


def _music_bed(
    temp_dir: Path,
    duration: float,
    *,
    music_path: Path | None,
    seed: int | None,
) -> Path:
    """Return the music bed to mix: the caller's file or a seeded synth pad."""
    if music_path is not None:
        if not music_path.exists():
            raise FileNotFoundError(f"Music file not found: {music_path}")
        return music_path
    bed = temp_dir / "music_bed.wav"
    generate_synth_bed(bed, duration=duration, seed=seed)
    return bed


def _prepare_sweetened_audio(
    ffmpeg: str,
    temp_dir: Path,
    audio_path: Path,
    *,
    sweeten_audio: bool,
    music_path: Path | None,
    seed: int | None,
    duration: float,
) -> Path:
    """Mix narration + bed into a sweetened PCM track, or return narration."""
    if not sweeten_audio:
        return audio_path
    bed = _music_bed(temp_dir, duration, music_path=music_path, seed=seed)
    sweetened = temp_dir / "sweetened.wav"
    render_sweetened(ffmpeg, audio_path, bed, sweetened, duration=duration)
    return sweetened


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


def _build_overlay_plan(
    assets,
    *,
    b_roll: bool,
    overlay_text: bool,
    b_roll_images: list[Path] | None,
    seed: int | None,
    font: str | None,
) -> tuple[list[SceneOverlay], list[dict | None] | None, list[dict | None] | None]:
    """Per-scene PiP + lower-third plan.

    Roughly a third of interior scenes (never the first or last) get a seeded
    PiP pulled from ``b_roll_images`` (cycled with ``rng.randrange``); every
    scene with a non-empty label gets a lower-third when a font is available.
    The introspection lists come back ``None`` when nothing was applied, so
    renders stay explainable (and byte-identical when overlays are off).
    """
    rng = random.Random(seed)
    overlays: list[SceneOverlay] = []
    b_roll_profiles: list[dict | None] = []
    text_overlays: list[dict | None] = []
    for index, asset in enumerate(assets):
        pip: Path | None = None
        if b_roll and b_roll_images and 0 < index < len(assets) - 1 and rng.random() < 0.4:
            pip = b_roll_images[rng.randrange(len(b_roll_images))]
        text: str | None = None
        if overlay_text and font is not None and asset.scene.text.strip():
            text = asset.scene.text.strip()
        overlays.append(SceneOverlay(b_roll=pip, text=text))
        b_roll_profiles.append(
            {"scene": asset.scene.id, "image": pip.name} if pip is not None else None
        )
        text_overlays.append(
            {"scene": asset.scene.id, "text": text} if text is not None else None
        )
    if not any(profile is not None for profile in b_roll_profiles):
        b_roll_profiles = None
    if not any(entry is not None for entry in text_overlays):
        text_overlays = None
    return overlays, b_roll_profiles, text_overlays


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
    overlay_text: bool = False,
    sweeten_audio: bool = False,
    music_path: Path | None = None,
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
        font_file = resolve_font_file() if overlay_text else None
        overlays, _, text_overlays = _build_overlay_plan(
            assets,
            b_roll=False,
            overlay_text=overlay_text,
            b_roll_images=None,
            seed=seed,
            font=font_file,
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
                text=overlays[index - 1].text,
                font=font_file,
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

        final_audio = _prepare_sweetened_audio(
            ffmpeg,
            temp_dir,
            audio_path,
            sweeten_audio=sweeten_audio,
            music_path=music_path,
            seed=seed,
            duration=nominal_total,
        )
        mux_audio(ffmpeg, silent_video, final_audio, output_path)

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
            text_overlays=text_overlays,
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
    b_roll: bool = False,
    b_roll_images: list[Path] | None = None,
    overlay_text: bool = False,
    sweeten_audio: bool = False,
    music_path: Path | None = None,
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

        font_file = resolve_font_file() if (b_roll or overlay_text) else None
        overlays, b_roll_profiles, text_overlays = _build_overlay_plan(
            assets,
            b_roll=b_roll,
            overlay_text=overlay_text,
            b_roll_images=b_roll_images,
            seed=seed,
            font=font_file,
        )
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
                b_roll=overlays[index - 1].b_roll,
                text=overlays[index - 1].text,
                font=font_file,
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

        final_audio = _prepare_sweetened_audio(
            ffmpeg,
            temp_dir,
            audio_path,
            sweeten_audio=sweeten_audio,
            music_path=music_path,
            seed=seed,
            duration=nominal_total,
        )
        mux_audio(ffmpeg, silent_video, final_audio, output_path)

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
            b_roll_profiles=b_roll_profiles,
            text_overlays=text_overlays,
        )
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise


def cleanup_temp_dir(temp_dir: Path) -> None:
    shutil.rmtree(temp_dir, ignore_errors=True)