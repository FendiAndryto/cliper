import type { CaptionWord, ClipEditPlan, SfxCue, TimeRange } from './types'

export interface WordGroup {
  words: CaptionWord[]
  start: number
  end: number
}

export const SAFE_ZONE_BOTTOM_PX: Record<string, number> = {
  tiktok_reels: 350,
  youtube_shorts: 310,
}

export function remapSourceTime(sourceTime: number, keepSegments: TimeRange[]): number | null {
  let cursor = 0
  for (const seg of keepSegments) {
    if (sourceTime < seg.start) return null
    if (sourceTime <= seg.end) return cursor + (sourceTime - seg.start)
    cursor += seg.end - seg.start
  }
  return null
}

export function remapWordsForSegments(
  words: CaptionWord[],
  sourceStart: number,
  keepSegments: TimeRange[],
): CaptionWord[] {
  const remapped: CaptionWord[] = []
  let cursor = 0
  for (const seg of keepSegments) {
    for (const word of words) {
      const absS = sourceStart + word.start
      const absE = sourceStart + word.end
      const ws = Math.max(absS, seg.start)
      const we = Math.min(absE, seg.end)
      if (we - ws < 0.02) continue
      remapped.push({
        start: Number((cursor + (ws - seg.start)).toFixed(4)),
        end: Number((cursor + (we - seg.start)).toFixed(4)),
        word: word.word,
        emphasis: word.emphasis ?? 'none',
      })
    }
    cursor += seg.end - seg.start
  }
  return remapped
}

export function remapRelativeOffsets(
  offsets: number[],
  sourceStart: number,
  keepSegments: TimeRange[],
): number[] {
  const mapped = new Set<number>()
  for (const offset of offsets) {
    const next = remapSourceTime(sourceStart + offset, keepSegments)
    if (next !== null && next >= 0.3) {
      mapped.add(Number(next.toFixed(3)))
    }
  }
  return [...mapped].sort((a, b) => a - b)
}

export function remapIntervalsForSegments(
  intervals: TimeRange[],
  sourceStart: number,
  keepSegments: TimeRange[],
): TimeRange[] {
  if (!intervals.length) return []
  const mapped: TimeRange[] = []
  let cursor = 0
  for (const seg of keepSegments) {
    for (const iv of intervals) {
      const ovS = Math.max(sourceStart + iv.start, seg.start)
      const ovE = Math.min(sourceStart + iv.end, seg.end)
      if (ovE - ovS < 0.04) continue
      const outS = Number((cursor + (ovS - seg.start)).toFixed(3))
      const outE = Number((cursor + (ovE - seg.start)).toFixed(3))
      const prev = mapped[mapped.length - 1]
      if (prev && outS <= prev.end + 0.05) {
        prev.end = Math.max(prev.end, outE)
      } else {
        mapped.push({ start: outS, end: outE })
      }
    }
    cursor += seg.end - seg.start
  }
  return mapped.filter((item) => item.end > item.start)
}

export function resolveTimeline(plan: ClipEditPlan): {
  clipDuration: number
  words: CaptionWord[]
  punches: number[]
  splitWindows: TimeRange[] | null
  sfxCues: SfxCue[]
} {
  const keepSegments = (plan.pacing.keep_segments ?? []).filter((seg) => seg.end > seg.start)
  const useJumpCut = Boolean(plan.pacing.jump_cut_enabled && keepSegments.length > 1)

  if (!useJumpCut) {
    const clipDuration = Math.max(0.2, plan.source_end - plan.source_start)
    return {
      clipDuration,
      words: (plan.captions.words ?? []).map((w) => ({
        start: Math.max(0, w.start),
        end: Math.min(clipDuration, w.end),
        word: w.word.trim(),
        emphasis: w.emphasis ?? 'none',
      })).filter((w) => w.end > w.start && w.word.length > 0),
      punches: [...(plan.pacing.punch_in_moments ?? [])],
      splitWindows: plan.layout.split_windows ?? null,
      sfxCues: [...(plan.audio.sfx_cues ?? [])],
    }
  }

  const clipDuration = Math.max(
    0.2,
    keepSegments.reduce((acc, seg) => acc + (seg.end - seg.start), 0),
  )
  const words = remapWordsForSegments(plan.captions.words ?? [], plan.source_start, keepSegments)
  const punches = remapRelativeOffsets(plan.pacing.punch_in_moments ?? [], plan.source_start, keepSegments)
  const splitWindows = plan.layout.split_windows
    ? remapIntervalsForSegments(plan.layout.split_windows, plan.source_start, keepSegments)
    : null
  const sfxCues: SfxCue[] = []
  for (const cue of plan.audio.sfx_cues ?? []) {
    const next = remapSourceTime(plan.source_start + cue.t, keepSegments)
    if (next !== null && next < clipDuration) {
      sfxCues.push({ ...cue, t: Number(next.toFixed(3)) })
    }
  }

  return { clipDuration, words, punches, splitWindows, sfxCues }
}

export function isInSplitShot(
  tSec: number,
  layoutMode: string,
  splitWindows: TimeRange[] | null | undefined,
): boolean {
  if (layoutMode === 'podcast_split') {
    if (!splitWindows) return true
    return splitWindows.some((w) => tSec >= w.start && tSec <= w.end)
  }
  if (layoutMode === 'podcast_auto_switch' && splitWindows && splitWindows.length > 0) {
    return splitWindows.some((w) => tSec >= w.start && tSec <= w.end)
  }
  return false
}

export function groupCaptionWords(
  words: CaptionWord[],
  clipDuration: number,
  maxWords = 3,
  maxChars = 24,
  pauseBreakSec = 0.35,
): WordGroup[] {
  const ordered = [...words]
    .map((w) => ({
      ...w,
      start: Math.max(0, w.start),
      end: Math.min(clipDuration, w.end),
      word: w.word.trim().replace(/\s+/g, ' '),
    }))
    .filter((w) => w.end > w.start && w.word.length > 0)
    .sort((a, b) => a.start - b.start || a.end - b.end)

  const groups: WordGroup[] = []
  let current: CaptionWord[] = []
  let charCount = 0

  for (const item of ordered) {
    if (current.length > 0) {
      const prev = current[current.length - 1]
      const gap = item.start - prev.end
      const prevEndsSentence = /[.!?,]$/.test(prev.word)
      const wouldExceed = current.length >= maxWords || charCount + 1 + item.word.length > maxChars
      if (gap > pauseBreakSec || prevEndsSentence || wouldExceed) {
        const groupEnd = Math.max(...current.map((w) => w.end))
        groups.push({ words: current, start: current[0].start, end: groupEnd })
        current = []
        charCount = 0
      }
    }
    current.push(item)
    charCount += item.word.length + (current.length > 1 ? 1 : 0)
  }

  if (current.length > 0) {
    const groupEnd = Math.max(...current.map((w) => w.end))
    groups.push({
      words: current,
      start: current[0].start,
      end: groupEnd,
    })
  }

  // Clamp consecutive groups so two phrases never overlap on screen.
  for (let i = 0; i < groups.length; i += 1) {
    const g = groups[i]
    const next = groups[i + 1]
    const holdEnd = next ? Math.min(next.start, g.end + 0.16) : Math.min(clipDuration, g.end + 0.16)
    g.end = Math.max(g.end, holdEnd)
  }

  return groups
}
