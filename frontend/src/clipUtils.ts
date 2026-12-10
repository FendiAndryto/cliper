import type { Clip } from './api'

const INVALID_FILENAME_CHARS = /[<>:"/\\|?*\x00-\x1f]+/g
const WHITESPACE_RUN = /\s+/g
const MAX_STEM_LENGTH = 100

export function getClipDownloadFilename(clip: Pick<Clip, 'id' | 'title' | 'filename'>): string {
  const provided = clip.filename?.trim()
  if (provided) return provided

  let raw = clip.title.trim()
  if (raw.toLowerCase().endsWith('.mp4')) {
    raw = raw.slice(0, -4)
  }

  let cleaned = raw.replace(INVALID_FILENAME_CHARS, ' ').replace(WHITESPACE_RUN, ' ').replace(/^[ .]+|[ .]+$/g, '')
  if (cleaned.length > MAX_STEM_LENGTH) {
    let truncated = cleaned.slice(0, MAX_STEM_LENGTH)
    const lastSpace = truncated.lastIndexOf(' ')
    if (lastSpace >= MAX_STEM_LENGTH / 2) {
      truncated = truncated.slice(0, lastSpace)
    }
    cleaned = truncated.replace(/[ .\-_]+$/g, '')
  }

  const stem = cleaned || `clip-${clip.id.slice(0, 8)}`
  return `${stem}.mp4`
}

export async function copyTextToClipboard(text: string): Promise<boolean> {
  if (!text) return false

  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch {
      // Fall through to legacy execCommand copy fallback for non-secure contexts
    }
  }

  const textarea = document.createElement('textarea')
  textarea.value = text
  textarea.setAttribute('readonly', '')
  textarea.style.position = 'fixed'
  textarea.style.top = '-9999px'
  textarea.style.left = '-9999px'
  textarea.style.opacity = '0'
  document.body.appendChild(textarea)

  try {
    textarea.focus()
    textarea.select()
    textarea.setSelectionRange(0, text.length)
    return document.execCommand('copy')
  } catch {
    return false
  } finally {
    document.body.removeChild(textarea)
  }
}
