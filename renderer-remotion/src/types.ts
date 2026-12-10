export type LayoutMode =
  | 'solo_face_track'
  | 'podcast_split'
  | 'podcast_auto_switch'
  | 'gaming_webcam'
  | 'blur_fill'

export type SubtitlePreset = 'bold_viral' | 'clean_editorial' | 'minimal_cinematic'

export type VideoColorTheme =
  | 'warm_studio'
  | 'cool_studio'
  | 'bright_daylight'
  | 'neutral_dark'

export type WordEmphasis = 'none' | 'highlight' | 'alert' | string

export type SfxName = 'whoosh' | 'pop' | 'ding' | 'riser'

export type WatermarkPosition = 'top_center' | 'anti_theft'

export interface TimeRange {
  start: number
  end: number
}

export interface HookOverlay {
  enabled: boolean
  text: string
  duration_sec: number
}

export interface ViralScore {
  overall: number
  hook?: number | null
  pacing?: number | null
  value_or_emotion?: number | null
  reasoning?: string | null
}

export interface CropKeyframe {
  t: number
  cx: number
  cy: number
  scale: number
}

export interface ClipLayout {
  mode: LayoutMode
  crop_keyframes: CropKeyframe[]
  split_regions?: Record<string, unknown>[] | null
  split_windows?: TimeRange[] | null
}

export interface ClipPacing {
  jump_cut_enabled: boolean
  min_silence_sec: number
  keep_segments: TimeRange[]
  punch_in_moments: number[]
}

export interface CaptionWord extends TimeRange {
  word: string
  emphasis: WordEmphasis
}

export interface ClipCaptions {
  preset: SubtitlePreset
  safe_zone: string
  color_theme?: VideoColorTheme
  words: CaptionWord[]
}

export interface SfxCue {
  t: number
  name: SfxName
  volume: number
}

export interface ClipAudio {
  normalize_lufs?: number | null
  voice_clarity: boolean
  voice_volume?: number
  bgm_track?: string | null
  bgm_volume?: number
  bgm_ducking?: boolean
  sfx_enabled?: boolean
  sfx_volume?: number
  sfx_cues?: SfxCue[]
}

export interface ClipBranding {
  watermark_text?: string | null
  watermark_position?: WatermarkPosition
  source_credit_text?: string | null
}

export interface ClipEditPlan {
  clip_id: string
  project_id: string
  source_start: number
  source_end: number
  title: string
  category?: string | null
  social_caption?: string | null
  hook_overlay: HookOverlay
  viral_score: ViralScore
  content_type: string
  layout: ClipLayout
  pacing: ClipPacing
  captions: ClipCaptions
  audio: ClipAudio
  branding?: ClipBranding | null
}

export interface CliperCompositionProps extends Record<string, unknown> {
  plan: ClipEditPlan
  baseVideoUrl: string
  fps: number
  timelineDurationSec?: number
  timelineWords?: CaptionWord[]
  timelinePunches?: number[]
  timelineSplitWindows?: TimeRange[] | null
  timelineSfxCues?: SfxCue[]
}
