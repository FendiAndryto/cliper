import React from 'react'
import { Composition } from 'remotion'
import { CliperComposition } from './CliperComposition'
import { resolveTimeline } from './timeline'
import type { ClipEditPlan, CliperCompositionProps } from './types'

const DEFAULT_PLAN: ClipEditPlan = {
  clip_id: 'preview_clip',
  project_id: 'preview_project',
  source_start: 0,
  source_end: 5,
  title: 'Preview Motion Graphics Remotion Studio',
  category: 'education',
  hook_overlay: {
    enabled: true,
    text: 'INI CONTOH HOOK REMOTION',
    duration_sec: 2.8,
  },
  viral_score: {
    overall: 92,
  },
  content_type: 'podcast',
  layout: {
    mode: 'solo_face_track',
    crop_keyframes: [{ t: 0, cx: 0.5, cy: 0.45, scale: 1 }],
    split_regions: null,
  },
  pacing: {
    jump_cut_enabled: false,
    min_silence_sec: 1.1,
    keep_segments: [{ start: 0, end: 5 }],
    punch_in_moments: [1.8],
  },
  captions: {
    preset: 'bold_viral',
    safe_zone: 'tiktok_reels',
    color_theme: 'neutral_dark',
    words: [
      { start: 0.2, end: 0.7, word: 'Animasi', emphasis: 'none' },
      { start: 0.7, end: 1.3, word: 'spring', emphasis: 'highlight' },
      { start: 1.3, end: 1.9, word: 'Remotion!', emphasis: 'alert' },
    ],
  },
  audio: {
    normalize_lufs: -14,
    voice_clarity: true,
    sfx_enabled: true,
    sfx_cues: [{ t: 0.05, name: 'whoosh', volume: 0.35 }],
  },
  branding: {
    watermark_text: '@poinnyaginii',
    watermark_position: 'top_center',
    source_credit_text: 'Cr: YT / Podcast Studio',
  },
}

const DEFAULT_PROPS: CliperCompositionProps = {
  plan: DEFAULT_PLAN,
  baseVideoUrl: '',
  fps: 30,
}

export const RemotionRoot: React.FC = () => {
  return (
    <Composition
      id="CliperShort"
      component={CliperComposition}
      durationInFrames={150}
      fps={30}
      width={1080}
      height={1920}
      defaultProps={DEFAULT_PROPS}
      calculateMetadata={({ props }) => {
        const fps = Math.max(24, Math.min(60, Number(props.fps) || 30))
        const timeline = props.timelineDurationSec ?? resolveTimeline(props.plan).clipDuration
        return {
          fps,
          width: 1080,
          height: 1920,
          durationInFrames: Math.max(1, Math.round(timeline * fps)),
        }
      }}
    />
  )
}
