from __future__ import annotations

import random
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ffmpeg_util import ensure_ffmpeg, run_command

TransitionMode = Literal[
    "none", "crossfade", "fade_black", "wipe_left", "slide_left", "auto"
]

_XFADE_MAP: dict[str, str] = {
    "crossfade": "fade",
    "fade_black": "fadeblack",
    "wipe_left": "wipeleft",
    "slide_left": "slideleft",
}

_AUTO_TYPES: list[TransitionMode] = ["none", "crossfade", "fade_black", "wipe_left", "slide_left"]
_AUTO_WEIGHTS: list[float] = [0.35, 0.3, 0.15, 0.1, 0.1]

# Hard beats favor instant cuts and wipes; soft breaths favor dissolves.
_HARD_BIAS: list[float] = [1.6, 0.5, 0.7, 1.3, 1.0]
_SOFT_BIAS: list[float] = [0.6, 1.4, 1.3, 0.7, 0.8]


@dataclass(frozen=True)
class TransitionProfile:
    """Transition applied between two consecutive clips.

    ``mode="none"`` means a hard cut and ``duration`` is ignored (kept as 0.0).
    """

    mode: TransitionMode
    duration: float

    def to_dict(self) -> dict:
        """Serializable summary for API introspection."""
        return {
            "mode": self.mode,
            "duration": round(self.duration, 3),
        }


def build_transition_profiles(
    segment_count: int,
    *,
    transition: TransitionMode = "none",
    transition_duration: float = 0.4,
    seed: int | None = None,
    boundary_tones: list[bool] | None = None,
) -> list[TransitionProfile]:
    """Build one transition per segment (segment i joins clip i and i+1).

    ``transition="auto"`` mixes hard cuts, crossfades, dips and wipes with a
    seeded pattern and jitters each duration around ``transition_duration`` so
    cuts never feel machine-uniform. When ``boundary_tones`` is given, each cut
    is biased toward the narration: hard cuts/wipes on beats (True), dissolves
    on breaths (False). Any concrete mode repeats that mode for every segment
    (legacy behavior).
    """
    if segment_count <= 0:
        return []

    if transition != "auto":
        return [TransitionProfile(mode=transition, duration=transition_duration)] * segment_count

    rng = random.Random(seed)
    profiles: list[TransitionProfile] = []
    previous: TransitionMode | None = None
    for index in range(segment_count):
        hard = bool(boundary_tones[index]) if boundary_tones and index < len(boundary_tones) else None
        mode = _pick_transition(rng, previous, hard)
        if mode == "none":
            profiles.append(TransitionProfile(mode="none", duration=0.0))
        else:
            lower, upper = (0.4, 1.0) if hard else (0.7, 1.8)
            jittered = transition_duration * rng.uniform(lower, upper)
            profiles.append(
                TransitionProfile(mode=mode, duration=max(0.1, min(jittered, 2.0)))
            )
        previous = mode
    return profiles


def _pick_transition(
    rng: random.Random,
    previous: TransitionMode | None,
    hard: bool | None,
) -> TransitionMode:
    if hard is True:
        weights = [w * b for w, b in zip(_AUTO_WEIGHTS, _HARD_BIAS)]
    elif hard is False:
        weights = [w * b for w, b in zip(_AUTO_WEIGHTS, _SOFT_BIAS)]
    else:
        weights = _AUTO_WEIGHTS

    for _ in range(10):
        choice = rng.choices(_AUTO_TYPES, weights=weights, k=1)[0]
        if choice != previous:
            return choice
    fallback = [mode for mode in _AUTO_TYPES if mode != previous]
    return rng.choice(fallback) if fallback else _AUTO_TYPES[0]


def concat_clips(
    clip_paths: list[Path],
    output_path: Path,
    *,
    transition: TransitionMode = "none",
    transition_duration: float = 0.4,
    scene_durations: list[float] | None = None,
    fps: int = 30,
    seed: int | None = None,
    boundary_tones: list[bool] | None = None,
) -> list[TransitionProfile]:
    """Concatenate clips, applying per-segment transitions.

    Returns the transition profiles that were actually applied (one per
    segment), which callers can use for introspection.
    """
    if not clip_paths:
        raise ValueError("No clips to concatenate.")

    ffmpeg = ensure_ffmpeg()

    if len(clip_paths) == 1:
        _concat_copy(ffmpeg, clip_paths, output_path)
        return []

    durations = scene_durations or [0.0] * len(clip_paths)
    if len(durations) != len(clip_paths):
        raise ValueError("scene_durations length must match clip_paths.")

    profiles = build_transition_profiles(
        len(clip_paths) - 1,
        transition=transition,
        transition_duration=transition_duration,
        seed=seed,
        boundary_tones=boundary_tones,
    )

    if all(profile.mode == "none" for profile in profiles):
        _concat_copy(ffmpeg, clip_paths, output_path)
        return profiles

    _concat_mixed(
        ffmpeg,
        clip_paths,
        output_path,
        durations=durations,
        profiles=profiles,
        fps=fps,
    )
    return profiles


def _concat_copy(ffmpeg: str, clip_paths: list[Path], output_path: Path) -> None:
    concat_file = output_path.with_suffix(".txt")
    lines = [f"file '{path.as_posix()}'" for path in clip_paths]
    concat_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    command = [
        ffmpeg,
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_file),
        "-c",
        "copy",
        str(output_path),
    ]

    try:
        run_command(command, "Failed to concatenate scene clips.")
    finally:
        concat_file.unlink(missing_ok=True)


def _concat_mixed(
    ffmpeg: str,
    clip_paths: list[Path],
    output_path: Path,
    *,
    durations: list[float],
    profiles: list[TransitionProfile],
    fps: int,
) -> None:
    """Concatenate clips with per-segment transition variety.

    Segments that are hard cuts split the sequence into "runs" of fades. Each
    run is rendered with its own xfade chain, then the runs are joined with the
    concat filter (a true cut between runs).
    """
    runs: list[list[int]] = []
    current = [0]
    for index in range(1, len(clip_paths)):
        if profiles[index - 1].mode == "none":
            runs.append(current)
            current = [index]
        else:
            current.append(index)
    runs.append(current)

    inputs: list[str] = []
    for path in clip_paths:
        inputs.extend(["-i", str(path)])

    filter_parts: list[str] = []
    run_labels: list[str] = []

    for run in runs:
        if len(run) == 1:
            run_labels.append(f"[{run[0]}:v]")
            continue
        run_labels.append(_xfade_run(filter_parts, run, durations, profiles))

    if len(run_labels) == 1:
        final_label = run_labels[0]
    else:
        filter_parts.append(
            "".join(run_labels) + f"concat=n={len(run_labels)}:v=1:a=0[vout]"
        )
        final_label = "[vout]"

    filter_complex = ";".join(filter_parts)
    command = [
        ffmpeg,
        "-y",
        *inputs,
        "-filter_complex",
        filter_complex,
        "-map",
        final_label,
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(fps),
        str(output_path),
    ]
    run_command(command, "Failed to concatenate clips with mixed transitions.")


def _xfade_run(
    filter_parts: list[str],
    run: list[int],
    durations: list[float],
    profiles: list[TransitionProfile],
) -> str:
    """Append an xfade chain for one run and return its output label."""
    current = f"[{run[0]}:v]"
    elapsed = durations[run[0]]
    for index in range(1, len(run)):
        clip_idx = run[index]
        profile = profiles[clip_idx - 1]
        xfade_name = _XFADE_MAP.get(profile.mode, "fade")
        out_label = f"[v{clip_idx - 1}]"
        offset = max(0.0, elapsed - profile.duration)
        filter_parts.append(
            f"{current}[{clip_idx}:v]xfade=transition={xfade_name}"
            f":duration={profile.duration:.3f}:offset={offset:.3f}{out_label}"
        )
        current = out_label
        elapsed += durations[clip_idx] - profile.duration
    return current
