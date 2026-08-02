export type ImageNaming = "auto" | "timestamp" | "sequential";
export type MotionMode = "none" | "ken_burns" | "auto";
export type MediaType = "images" | "videos";
export type TransitionMode =
  | "none"
  | "crossfade"
  | "fade_black"
  | "wipe_left"
  | "slide_left"
  | "auto";
export type QualityPreset = "draft" | "standard" | "high";
export type SceneSource = "snow_transcriber" | "timeline" | "generic";

export type SceneMatchSummary = {
  id: number;
  start: number;
  end: number;
  duration: number;
  match_key: string;
  image: string | null;
  text: string;
};

export type ValidationResult = {
  sceneSource: SceneSource;
  sceneCount: number;
  totalDuration: number;
  matchedCount: number;
  missingCount: number;
  unusedImageCount: number;
  imageNaming: ImageNaming;
  scenes: SceneMatchSummary[];
  missingScenes: SceneMatchSummary[];
  unusedImages: string[];
};

export type AssemblyResult = {
  sceneSource: SceneSource;
  sceneCount: number;
  totalDuration: number;
  outputPath: string;
  captionsPath?: string | null;
  cutAheadOffsets?: number[] | null;
  bRollProfiles?: Array<{ scene: number; image: string } | null> | null;
  textOverlays?: Array<{ scene: number; text: string } | null> | null;
};

export type ProjectAssemblyRequest = {
  project_dir: string;
  scenes_json_path?: string;
  images_dir?: string;
  videos_dir?: string;
  audio_path?: string;
  output_filename?: string;
  media_type?: MediaType;
  image_naming?: ImageNaming;
  width?: number;
  height?: number;
  fps?: number;
  motion?: MotionMode;
  narration_probe?: boolean;
  retime?: boolean;
  cut_ahead?: boolean;
  cut_ahead_max?: number;
  grade?: number;
  letterbox?: boolean;
  b_roll?: boolean;
  b_roll_images_dir?: string;
  overlay_text?: boolean;
  sweeten_audio?: boolean;
  music_path?: string;
  transition?: TransitionMode;
  transition_duration?: number;
  quality?: QualityPreset;
  export_captions?: boolean;
  scene_range_start?: number;
  scene_range_end?: number;
  preset_id?: string;
};
