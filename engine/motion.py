from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Literal

MotionKind = Literal[
    "zoom_in",
    "zoom_out",
    "pan_left",
    "pan_right",
    "pan_up",
    "pan_down",
    "drift",
    "rotate",
]
MotionMode = Literal["none", "ken_burns", "auto"]

DEFAULT_KINDS: tuple[MotionKind, ...] = (
    "zoom_in",
    "zoom_out",
    "pan_left",
    "pan_right",
    "pan_up",
    "pan_down",
    "drift",
    "rotate",
)

_KIND_WEIGHTS: dict[MotionKind, float] = {
    "zoom_in": 0.18,
    "zoom_out": 0.16,
    "pan_left": 0.12,
    "pan_right": 0.12,
    "pan_up": 0.12,
    "pan_down": 0.12,
    "drift": 0.12,
    "rotate": 0.06,
}

# Motion begins 0.25s before the emphasized word and lands on it.
_LEAD_SECONDS = 0.25

@dataclass(frozen=True)
class MotionProfile:
    """A single scene's camera move.

    For zoompan kinds, ``amount`` is the zoom target (e.g. 1.12). For the
    ``rotate`` kind it is the rotation angle in degrees.

    ``start_fraction`` / ``peak_fraction`` (0..1) hold the move still, run it
    between those points, then hold again so it lands on the emphasized word.
    When ``start_fraction`` is None the move runs uniformly across the scene.
    """

    kind: MotionKind
    amount: float
    start_fraction: float | None = None
    peak_fraction: float | None = None

    def to_dict(self) -> dict:
        """Serializable summary for API introspection."""
        return {
            "kind": self.kind,
            "amount": round(self.amount, 3),
            "startFraction": self.start_fraction,
            "peakFraction": self.peak_fraction,
        }

    def __post_init__(self) -> None:
        if self.kind == "rotate":
            amount = max(0.1, min(self.amount, 3.0))
        else:
            amount = max(1.0, min(self.amount, 1.5))
        object.__setattr__(self, "amount", amount)

        if self.start_fraction is not None:
            start = max(0.0, min(self.start_fraction, 1.0))
            peak = max(0.0, min(self.peak_fraction if self.peak_fraction is not None else start, 1.0))
            if peak < start + 0.05:
                peak = min(1.0, start + 0.05)
            object.__setattr__(self, "start_fraction", start)
            object.__setattr__(self, "peak_fraction", peak)


def generate_motion_profiles(
    scene_count: int,
    *,
    mode: MotionMode = "auto",
    seed: int | None = None,
    intensity: float = 1.0,
    emphases: list[float] | None = None,
    scene_durations: list[float] | None = None,
) -> list[MotionProfile | None]:
    """Build one motion profile per scene.

    ``mode="none"`` returns all-None (static shots). ``mode="ken_burns"`` keeps
    the legacy uniform zoom-in for backward compatibility. ``mode="auto"``
    produces a seeded per-scene variety of zoom/pan/drift/rotate moves so every
    shot feels individually framed.

    ``emphases`` (one normalized 0..1 value per scene, peak narration position)
    makes each move *land on* the emphasized word: the camera holds, moves, then
    settles at the emphasis point. ``scene_durations`` (seconds, per scene) is
    used to convert the fixed lead time into per-scene fractions. Same ``seed``
    + same input reproduces the exact same sequence.
    """
    if scene_count <= 0:
        return []

    if mode == "none":
        return [None] * scene_count
    if mode == "ken_burns":
        return [MotionProfile(kind="zoom_in", amount=1.08)] * scene_count
    return _generate_auto(
        scene_count,
        seed=seed,
        intensity=intensity,
        emphases=emphases,
        scene_durations=scene_durations,
    )


def _generate_auto(
    scene_count: int,
    *,
    seed: int | None,
    intensity: float,
    emphases: list[float] | None,
    scene_durations: list[float] | None,
) -> list[MotionProfile | None]:
    rng = random.Random(seed)
    kinds = list(DEFAULT_KINDS)
    weights = [_KIND_WEIGHTS[kind] for kind in kinds]

    profiles: list[MotionProfile | None] = []
    previous: MotionKind | None = None
    for index in range(scene_count):
        kind = _pick_kind(rng, kinds, weights, previous)
        emphasis = _normalize_emphasis(emphases[index]) if emphases and index < len(emphases) else None
        if emphasis is None:
            profiles.append(MotionProfile(kind=kind, amount=_amount_for(kind, rng, intensity)))
        else:
            duration = scene_durations[index] if scene_durations and index < len(scene_durations) else 1.0
            start, peak = _timing_from_emphasis(emphasis, duration)
            profiles.append(
                MotionProfile(
                    kind=kind,
                    amount=_amount_for(kind, rng, intensity),
                    start_fraction=start,
                    peak_fraction=peak,
                )
            )
        previous = kind
    return profiles


def _normalize_emphasis(value: float) -> float | None:
    if value is None:
        return None
    return max(0.0, min(float(value), 1.0))


def _timing_from_emphasis(emphasis: float, duration: float) -> tuple[float, float]:
    if duration <= 0:
        return 0.0, emphasis
    peak = emphasis
    start = max(0.0, peak - _LEAD_SECONDS / duration)
    min_active = min(0.25 / duration, 0.6)
    if peak - start < min_active:
        start = max(0.0, peak - min_active)
    if peak - start < 0.05:
        start = 0.0
    return start, peak


def _pick_kind(
    rng: random.Random,
    kinds: list[MotionKind],
    weights: list[float],
    previous: MotionKind | None,
) -> MotionKind:
    for _ in range(10):
        choice = rng.choices(kinds, weights=weights, k=1)[0]
        if choice != previous:
            return choice
    fallback = [kind for kind in kinds if kind != previous]
    return rng.choice(fallback) if fallback else kinds[0]


def _amount_for(kind: MotionKind, rng: random.Random, intensity: float) -> float:
    if kind == "rotate":
        return rng.uniform(0.4, 1.2) * intensity
    if kind in ("pan_left", "pan_right", "pan_up", "pan_down"):
        return rng.uniform(1.08, 1.2) * intensity
    if kind == "drift":
        return rng.uniform(1.05, 1.12) * intensity
    return rng.uniform(1.06, 1.16) * intensity


def build_motion_filter(
    width: int,
    height: int,
    profile: MotionProfile | None,
    duration: float,
    fps: int,
) -> str:
    """Return an FFmpeg ``-vf`` chain for a scene.

    ``None`` renders a static fitted shot (hard-cropped to the canvas, black
    letterbox bars). Pans/zoom-outs/drift/rotate use a full-bleed cover crop so
    movement never reveals black bars.
    """
    frames = max(1, int(round(duration * fps)))

    if profile is None:
        return _fit_base(width, height)

    if profile.kind == "rotate":
        return _rotate_filter(width, height, profile, duration)

    base = _fit_base(width, height) if profile.kind == "zoom_in" else _cover_base(width, height)
    zoom = _zoompan_expression(profile, frames, width, height, fps)
    return f"{base},{zoom}"


def _fit_base(width: int, height: int) -> str:
    return (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black"
    )


def _cover_base(width: int, height: int) -> str:
    return (
        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height}:(iw-{width})/2:(ih-{height})/2"
    )


def _zoompan_expression(
    profile: MotionProfile,
    frames: int,
    width: int,
    height: int,
    fps: int,
) -> str:
    start, peak, active = _frame_timing(profile, frames)
    span_x = "(iw-iw/zoom)"
    span_y = "(ih-ih/zoom)"
    amount = profile.amount

    if profile.kind == "zoom_in":
        step = max(0.0001, (amount - 1.0) / active)
        zexpr = (
            f"if(lte(on,{start}),1.0,"
            f"if(lte(on,{peak}),min(zoom+{step:.5f},{amount:.4f}),{amount:.4f}))"
        )
        xexpr = "iw/2-(iw/zoom/2)"
        yexpr = "ih/2-(ih/zoom/2)"
    elif profile.kind == "zoom_out":
        step = max(0.0001, (amount - 1.0) / active)
        zexpr = (
            f"if(lte(on,{start}),{amount:.4f},"
            f"if(lte(on,{peak}),max(1.0,zoom-{step:.5f}),1.0))"
        )
        xexpr = "iw/2-(iw/zoom/2)"
        yexpr = "ih/2-(ih/zoom/2)"
    elif profile.kind in ("pan_left", "pan_right"):
        zexpr = f"{amount:.4f}"
        if profile.kind == "pan_right":
            xexpr = (
                f"if(lte(on,{start}),0,"
                f"if(lte(on,{peak}),({span_x})*(on-{start})/{active},{span_x}))"
            )
        else:
            xexpr = (
                f"if(lte(on,{start}),({span_x}),"
                f"if(lte(on,{peak}),({span_x})*(1-(on-{start})/{active}),0))"
            )
        yexpr = "ih/2-(ih/zoom/2)"
    elif profile.kind in ("pan_up", "pan_down"):
        zexpr = f"{amount:.4f}"
        xexpr = "iw/2-(iw/zoom/2)"
        if profile.kind == "pan_down":
            yexpr = (
                f"if(lte(on,{start}),0,"
                f"if(lte(on,{peak}),({span_y})*(on-{start})/{active},{span_y}))"
            )
        else:
            yexpr = (
                f"if(lte(on,{start}),({span_y}),"
                f"if(lte(on,{peak}),({span_y})*(1-(on-{start})/{active}),0))"
            )
    else:  # drift
        step = max(0.0001, (amount - 1.0) / active * 0.6)
        zexpr = (
            f"if(lte(on,{start}),1.0,"
            f"if(lte(on,{peak}),min(zoom+{step:.5f},{amount:.4f}),{amount:.4f}))"
        )
        xexpr = (
            f"if(lte(on,{start}),0,"
            f"if(lte(on,{peak}),({span_x})*(on-{start})/{active}*0.5,({span_x})*0.5))"
        )
        yexpr = (
            f"if(lte(on,{start}),0,"
            f"if(lte(on,{peak}),({span_y})*(on-{start})/{active}*0.35,({span_y})*0.35))"
        )

    return (
        f"zoompan=z='{zexpr}':x='{xexpr}':y='{yexpr}'"
        f":d={frames}:s={width}x{height}:fps={fps}"
    )


def _frame_timing(profile: MotionProfile, frames: int) -> tuple[int, int, int]:
    if profile.start_fraction is None:
        return 0, frames, max(1, frames)
    start = int(round(max(0.0, profile.start_fraction) * frames))
    peak = int(round(max(0.0, profile.peak_fraction if profile.peak_fraction is not None else profile.start_fraction) * frames))
    start = max(0, min(start, frames - 1))
    peak = max(start + 1, min(peak, frames))
    return start, peak, max(1, peak - start)


def _rotate_filter(width: int, height: int, profile: MotionProfile, duration: float) -> str:
    big_w = max(width + 2, int(math.ceil(width * 1.2)))
    big_h = max(height + 2, int(math.ceil(height * 1.2)))

    if profile.start_fraction is None:
        ramp = "clip(t/{dur:.3f},0,1)".format(dur=duration)
    else:
        peak_t = (profile.peak_fraction if profile.peak_fraction is not None else profile.start_fraction) * duration
        start_t = profile.start_fraction * duration
        active_t = max(0.2, peak_t - start_t)
        if start_t + active_t > duration:
            active_t = max(0.2, duration - start_t)
        start_t = max(0.0, min(start_t, duration - active_t))
        ramp = f"clip((t-{start_t:.3f})/{active_t:.3f},0,1)"

    rotate = (
        f"rotate='{profile.amount:.4f}*PI/180*{ramp}':ow=iw:oh=ih:c=black"
    )
    return (
        f"{_cover_base(width, height)},"
        f"scale={big_w}:{big_h}:force_original_aspect_ratio=increase,"
        f"{rotate},"
        f"crop={width}:{height}:(iw-{width})/2:(ih-{height})/2"
    )
