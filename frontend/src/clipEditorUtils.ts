import type { CaptionWord, WordEmphasis } from './api'

export interface PreviewWordGroup {
  words: CaptionWord[]
  start: number
  end: number
}

export function groupPreviewWords(
  words: CaptionWord[],
  maxWords = 3,
  maxChars = 24,
  pauseBreakSec = 0.35,
): PreviewWordGroup[] {
  const ordered = [...words]
    .filter((w) => w.end > w.start && w.word.trim().length > 0)
    .sort((a, b) => a.start - b.start || a.end - b.end)

  const groups: PreviewWordGroup[] = []
  let current: CaptionWord[] = []
  let charCount = 0

  for (const word of ordered) {
    const clean = word.word.trim()
    if (current.length > 0) {
      const prev = current[current.length - 1]
      const gap = word.start - prev.end
      const prevEndsSentence = /[.!?,]$/.test(prev.word.trim())
      const wouldExceed = current.length >= maxWords || charCount + 1 + clean.length > maxChars
      if (gap > pauseBreakSec || prevEndsSentence || wouldExceed) {
        groups.push({ words: current, start: current[0].start, end: prev.end })
        current = []
        charCount = 0
      }
    }
    current.push(word)
    charCount += clean.length + (current.length > 1 ? 1 : 0)
  }

  if (current.length > 0) {
    groups.push({ words: current, start: current[0].start, end: current[current.length - 1].end })
  }
  return groups
}

export function findActiveCaptionGroup(
  groups: PreviewWordGroup[],
  timeSec: number,
): { group: PreviewWordGroup; activeIndex: number } | null {
  for (const group of groups) {
    if (timeSec >= group.start - 0.04 && timeSec <= group.end + 0.12) {
      let activeIndex = 0
      for (let i = 0; i < group.words.length; i += 1) {
        if (timeSec >= group.words[i].start - 0.04) {
          activeIndex = i
        }
      }
      return { group, activeIndex }
    }
  }
  return null
}

export function cycleEmphasis(current: string): WordEmphasis {
  if (current === 'highlight') return 'alert'
  if (current === 'alert') return 'none'
  return 'highlight'
}

export function formatSecondsPrecise(seconds: number): string {
  const safe = Math.max(0, seconds)
  const mins = Math.floor(safe / 60)
  const secs = safe - mins * 60
  return `${mins}:${secs < 10 ? '0' : ''}${secs.toFixed(1)}`
}
