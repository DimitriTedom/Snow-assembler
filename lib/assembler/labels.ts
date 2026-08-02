export const MOVE_LABELS: Record<string, string> = {
  zoom_in: "zoom in",
  zoom_out: "zoom out",
  pan_left: "pan left",
  pan_right: "pan right",
  pan_up: "pan up",
  pan_down: "pan down",
  drift: "drift",
  rotate: "rotate",
};

export const CUT_LABELS: Record<string, string> = {
  none: "hard cut",
  crossfade: "crossfade",
  fade_black: "fade to black",
  wipe_left: "wipe",
  slide_left: "slide",
};

export function formatDuration(seconds: number) {
  const minutes = Math.floor(seconds / 60);
  const remainder = (seconds % 60).toFixed(1);
  return `${minutes}m ${remainder}s`;
}

export function formatMoveLabel(kind: string) {
  return MOVE_LABELS[kind] ?? kind.replace(/_/g, " ");
}

export function formatCutLabel(mode: string, duration: number) {
  const label = CUT_LABELS[mode] ?? mode.replace(/_/g, " ");
  return mode === "none" ? label : `${label} ${duration.toFixed(2)}s`;
}

export function formatCutAheadLabel(seconds: number) {
  return `lead ${seconds.toFixed(2)}s`;
}

export function formatGradeLabel(value: number) {
  if (value <= 0) {
    return "Off";
  }
  if (value < 0.4) {
    return "Subtle";
  }
  if (value < 0.7) {
    return "Moderate";
  }
  return "Cinematic";
}

export function formatPhase(phase: string) {
  switch (phase) {
    case "rendering_clips":
      return "Rendering scenes";
    case "concatenating":
      return "Applying transitions";
    case "muxing_audio":
      return "Muxing narration";
    case "starting":
      return "Starting";
    case "done":
      return "Complete";
    default:
      return phase.replace(/_/g, " ");
  }
}
