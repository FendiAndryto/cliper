import type { SubtitlePreset, VideoColorTheme } from './types'

export interface MotionPalette {
  primaryText: string
  activeText: string
  highlightText: string
  alertText: string
  accentBar: string
  accentGlow: string
  hookBg: string
  hookBorder: string
  hookText: string
  cardBg: string
  cardBorder: string
}

export const MOTION_PALETTES: Record<VideoColorTheme, MotionPalette> = {
  warm_studio: {
    primaryText: '#FFFDF7',
    activeText: '#FFD166',
    highlightText: '#A7F3D0',
    alertText: '#FF8A75',
    accentBar: '#F59E0B',
    accentGlow: 'rgba(255, 209, 102, 0.42)',
    hookBg: 'rgba(22, 17, 13, 0.80)',
    hookBorder: 'rgba(255, 209, 102, 0.45)',
    hookText: '#FFF7E6',
    cardBg: 'rgba(22, 17, 13, 0.78)',
    cardBorder: 'rgba(255, 209, 102, 0.34)',
  },
  cool_studio: {
    primaryText: '#F8FAFC',
    activeText: '#7DD3FC',
    highlightText: '#6EE7B7',
    alertText: '#FDE047',
    accentBar: '#38BDF8',
    accentGlow: 'rgba(125, 211, 252, 0.42)',
    hookBg: 'rgba(11, 17, 32, 0.80)',
    hookBorder: 'rgba(125, 211, 252, 0.45)',
    hookText: '#E0F2FE',
    cardBg: 'rgba(11, 17, 32, 0.78)',
    cardBorder: 'rgba(125, 211, 252, 0.35)',
  },
  bright_daylight: {
    primaryText: '#FFFFFF',
    activeText: '#FACC15',
    highlightText: '#4ADE80',
    alertText: '#FB7185',
    accentBar: '#FACC15',
    accentGlow: 'rgba(250, 204, 21, 0.48)',
    hookBg: 'rgba(15, 23, 42, 0.84)',
    hookBorder: 'rgba(250, 204, 21, 0.55)',
    hookText: '#FFFFFF',
    cardBg: 'rgba(15, 23, 42, 0.82)',
    cardBorder: 'rgba(255, 255, 255, 0.25)',
  },
  neutral_dark: {
    primaryText: '#F8FAFC',
    activeText: '#FDE68A',
    highlightText: '#86EFAC',
    alertText: '#FDA4AF',
    accentBar: '#6366F1',
    accentGlow: 'rgba(99, 102, 241, 0.45)',
    hookBg: 'rgba(13, 15, 20, 0.80)',
    hookBorder: 'rgba(129, 140, 248, 0.48)',
    hookText: '#F8FAFC',
    cardBg: 'rgba(13, 15, 20, 0.78)',
    cardBorder: 'rgba(129, 140, 248, 0.34)',
  },
}

export interface PresetTypography {
  fontSize: number
  fontWeight: number
  uppercase: boolean
  letterSpacing: string
  popScale: number
  pillHighlight: boolean
}

export const PRESET_TYPOGRAPHY: Record<SubtitlePreset, PresetTypography> = {
  bold_viral: {
    fontSize: 74,
    fontWeight: 900,
    uppercase: true,
    letterSpacing: '0.015em',
    popScale: 1.13,
    pillHighlight: true,
  },
  clean_editorial: {
    fontSize: 64,
    fontWeight: 780,
    uppercase: false,
    letterSpacing: '0.005em',
    popScale: 1.07,
    pillHighlight: true,
  },
  minimal_cinematic: {
    fontSize: 56,
    fontWeight: 600,
    uppercase: false,
    letterSpacing: '0.045em',
    popScale: 1.02,
    pillHighlight: false,
  },
}

export const CATEGORY_BADGES: Record<string, string> = {
  comedy_rage: 'LUCU / RAGE',
  education: 'EDUKASI',
  debate_hottake: 'DEBAT / OPINI',
  hype_climax: 'HYPE KLIMAKS',
  storytelling: 'CERITA',
  quotable: 'QUOTABLE',
}
