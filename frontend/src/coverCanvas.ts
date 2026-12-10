export type CoverTemplate = 'bold_podcast' | 'editorial_clean' | 'highlight_card'

export type CoverAccentId = 'gold' | 'indigo' | 'emerald' | 'rose' | 'cyan'

export interface CoverAccent {
  id: CoverAccentId
  label: string
  color: string
  glow: string
}

export const COVER_ACCENTS: CoverAccent[] = [
  { id: 'gold', label: 'Gold', color: '#FFD166', glow: 'rgba(255, 209, 102, 0.48)' },
  { id: 'indigo', label: 'Indigo', color: '#818CF8', glow: 'rgba(129, 140, 248, 0.48)' },
  { id: 'emerald', label: 'Emerald', color: '#34D399', glow: 'rgba(52, 211, 153, 0.45)' },
  { id: 'rose', label: 'Rose', color: '#FB7185', glow: 'rgba(251, 113, 133, 0.46)' },
  { id: 'cyan', label: 'Cyan', color: '#38BDF8', glow: 'rgba(56, 189, 248, 0.46)' },
]

export const COVER_TEMPLATES: { id: CoverTemplate; label: string; desc: string }[] = [
  { id: 'bold_podcast', label: 'Bold Podcast', desc: 'Teks besar tegas + aksen bar' },
  { id: 'editorial_clean', label: 'Editorial Card', desc: 'Kartu gelap rapi di zona grid' },
  { id: 'highlight_card', label: 'Highlight Frame', desc: 'Bingkai elegan + teks sorotan' },
]

export interface CoverRenderOptions {
  template: CoverTemplate
  headline: string
  kicker: string
  accentId: CoverAccentId
  watermarkText: string
  showWatermark: boolean
}

const COVER_W = 1080
const COVER_H = 1920
const FONT_FAMILY = "'Inter Variable', 'Segoe UI', system-ui, -apple-system, sans-serif"

function getAccent(id: CoverAccentId): CoverAccent {
  return COVER_ACCENTS.find((a) => a.id === id) ?? COVER_ACCENTS[0]
}

function wrapLines(ctx: CanvasRenderingContext2D, text: string, maxWidth: number, maxLines = 3): string[] {
  const words = text.trim().replace(/\s+/g, ' ').split(' ').filter(Boolean)
  if (words.length === 0) return []
  const lines: string[] = []
  let current = ''
  for (let i = 0; i < words.length; i += 1) {
    const word = words[i]
    const candidate = current ? `${current} ${word}` : word
    if (!current || ctx.measureText(candidate).width <= maxWidth) {
      current = candidate
    } else if (lines.length + 1 >= maxLines) {
      let clipped = current
      while (clipped.length > 1 && ctx.measureText(`${clipped}…`).width > maxWidth) {
        clipped = clipped.slice(0, -1).trimEnd()
      }
      lines.push(`${clipped}…`)
      return lines
    } else {
      lines.push(current)
      current = word
    }
  }
  if (current) lines.push(current)
  return lines
}

function drawRoundedRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number,
) {
  const radius = Math.min(r, w / 2, h / 2)
  ctx.beginPath()
  ctx.moveTo(x + radius, y)
  ctx.arcTo(x + w, y, x + w, y + h, radius)
  ctx.arcTo(x + w, y + h, x, y + h, radius)
  ctx.arcTo(x, y + h, x, y, radius)
  ctx.arcTo(x, y, x + w, y, radius)
  ctx.closePath()
}

export function renderCoverToCanvas(
  canvas: HTMLCanvasElement,
  source: HTMLVideoElement | HTMLImageElement | null,
  options: CoverRenderOptions,
): void {
  canvas.width = COVER_W
  canvas.height = COVER_H
  const ctx = canvas.getContext('2d')
  if (!ctx) return

  const accent = getAccent(options.accentId)

  // 1. Background video/image frame (object-fit: cover)
  ctx.fillStyle = '#0B0D12'
  ctx.fillRect(0, 0, COVER_W, COVER_H)

  if (source) {
    const sw = source instanceof HTMLVideoElement ? source.videoWidth : source.naturalWidth
    const sh = source instanceof HTMLVideoElement ? source.videoHeight : source.naturalHeight
    if (sw > 0 && sh > 0) {
      const scale = Math.max(COVER_W / sw, COVER_H / sh)
      const dw = sw * scale
      const dh = sh * scale
      const dx = (COVER_W - dw) / 2
      const dy = (COVER_H - dh) / 2
      ctx.save()
      ctx.filter = 'contrast(1.06) saturate(1.06)'
      ctx.drawImage(source, dx, dy, dw, dh)
      ctx.restore()
    }
  } else {
    const fallbackGrad = ctx.createLinearGradient(0, 0, COVER_W, COVER_H)
    fallbackGrad.addColorStop(0, '#161B2E')
    fallbackGrad.addColorStop(1, '#0B0D12')
    ctx.fillStyle = fallbackGrad
    ctx.fillRect(0, 0, COVER_W, COVER_H)
  }

  // 2. Cinematic top & bottom scrim for crisp typography contrast
  const topGrad = ctx.createLinearGradient(0, 0, 0, 440)
  topGrad.addColorStop(0, 'rgba(8, 10, 16, 0.62)')
  topGrad.addColorStop(1, 'rgba(8, 10, 16, 0)')
  ctx.fillStyle = topGrad
  ctx.fillRect(0, 0, COVER_W, 440)

  const botGrad = ctx.createLinearGradient(0, 820, 0, COVER_H)
  botGrad.addColorStop(0, 'rgba(8, 10, 16, 0)')
  botGrad.addColorStop(0.45, 'rgba(8, 10, 16, 0.66)')
  botGrad.addColorStop(1, 'rgba(8, 10, 16, 0.90)')
  ctx.fillStyle = botGrad
  ctx.fillRect(0, 820, COVER_W, COVER_H - 820)

  const rawHeadline = options.headline.trim()
  const rawKicker = options.kicker.trim()

  // 3. Template-specific typography & graphic chrome (positioned safely inside 3:4 profile grid crop!)
  if (options.template === 'editorial_clean') {
    const text = rawHeadline
    const fontSize = text.length <= 24 ? 72 : text.length <= 44 ? 62 : 54
    ctx.font = `800 ${fontSize}px ${FONT_FAMILY}`
    const lines = wrapLines(ctx, text, 810, 3)
    const lineHeight = Math.round(fontSize * 1.18)
    const hasKicker = rawKicker.length > 0
    const cardPadY = 42
    const cardH = cardPadY * 2 + lines.length * lineHeight + (hasKicker ? 56 : 0)
    const cardX = 84
    const cardW = COVER_W - 168
    const cardY = Math.round(1150 - cardH / 2)

    ctx.save()
    drawRoundedRect(ctx, cardX, cardY, cardW, cardH, 28)
    ctx.fillStyle = 'rgba(13, 16, 24, 0.84)'
    ctx.fill()
    ctx.lineWidth = 2
    ctx.strokeStyle = 'rgba(255, 255, 255, 0.16)'
    ctx.stroke()

    // Vertical accent stripe inside left edge
    drawRoundedRect(ctx, cardX + 26, cardY + 28, 10, cardH - 56, 6)
    ctx.fillStyle = accent.color
    ctx.fill()

    let cursorY = cardY + cardPadY
    ctx.textAlign = 'left'
    ctx.textBaseline = 'top'
    if (hasKicker) {
      ctx.font = `800 30px ${FONT_FAMILY}`
      ctx.fillStyle = accent.color
      ctx.fillText(rawKicker.toUpperCase(), cardX + 58, cursorY)
      cursorY += 54
    }

    ctx.font = `800 ${fontSize}px ${FONT_FAMILY}`
    ctx.fillStyle = '#F8FAFC'
    for (const line of lines) {
      ctx.fillText(line, cardX + 58, cursorY)
      cursorY += lineHeight
    }
    ctx.restore()
  } else if (options.template === 'highlight_card') {
    // Sleek studio outer border frame inside safe area
    ctx.save()
    drawRoundedRect(ctx, 48, 256, COVER_W - 96, 1408, 34)
    ctx.lineWidth = 4
    ctx.strokeStyle = accent.glow
    ctx.stroke()

    const text = rawHeadline.toUpperCase()
    const fontSize = text.length <= 20 ? 84 : text.length <= 38 ? 72 : 62
    ctx.font = `900 ${fontSize}px ${FONT_FAMILY}`
    const lines = wrapLines(ctx, text, 860, 3)
    const lineHeight = Math.round(fontSize * 1.18)

    let cursorY = 1040
    ctx.textAlign = 'center'
    ctx.textBaseline = 'top'

    if (rawKicker) {
      ctx.font = `800 30px ${FONT_FAMILY}`
      const kw = ctx.measureText(rawKicker.toUpperCase()).width + 48
      drawRoundedRect(ctx, (COVER_W - kw) / 2, cursorY, kw, 52, 999)
      ctx.fillStyle = accent.color
      ctx.fill()
      ctx.fillStyle = '#0B0D12'
      ctx.textBaseline = 'middle'
      ctx.fillText(rawKicker.toUpperCase(), COVER_W / 2, cursorY + 27)
      cursorY += 76
    }

    ctx.textBaseline = 'top'
    ctx.font = `900 ${fontSize}px ${FONT_FAMILY}`
    for (let idx = 0; idx < lines.length; idx += 1) {
      const line = lines[idx]
      ctx.shadowColor = 'rgba(0, 0, 0, 0.92)'
      ctx.shadowBlur = 18
      ctx.shadowOffsetY = 6
      ctx.lineWidth = 10
      ctx.strokeStyle = 'rgba(11, 13, 18, 0.92)'
      ctx.strokeText(line, COVER_W / 2, cursorY)
      ctx.fillStyle = idx === lines.length - 1 ? accent.color : '#FFFFFF'
      ctx.fillText(line, COVER_W / 2, cursorY)
      cursorY += lineHeight
    }
    ctx.restore()
  } else {
    // Default: bold_podcast (center-safe high-impact typography + glowing accent bar)
    const text = rawHeadline.toUpperCase()
    const fontSize = text.length <= 18 ? 90 : text.length <= 36 ? 78 : 66
    ctx.font = `900 ${fontSize}px ${FONT_FAMILY}`
    const lines = wrapLines(ctx, text, 890, 3)
    const lineHeight = Math.round(fontSize * 1.16)

    ctx.save()
    ctx.textAlign = 'center'
    ctx.textBaseline = 'top'

    let cursorY = 1020
    if (rawKicker) {
      ctx.font = `800 34px ${FONT_FAMILY}`
      ctx.shadowColor = 'rgba(0, 0, 0, 0.85)'
      ctx.shadowBlur = 10
      ctx.fillStyle = accent.color
      ctx.fillText(rawKicker.toUpperCase(), COVER_W / 2, cursorY)
      cursorY += 54
    }

    // Glowing horizontal accent bar
    ctx.shadowColor = accent.glow
    ctx.shadowBlur = 18
    drawRoundedRect(ctx, 380, cursorY, 320, 9, 999)
    ctx.fillStyle = accent.color
    ctx.fill()
    cursorY += 32

    ctx.font = `900 ${fontSize}px ${FONT_FAMILY}`
    for (const line of lines) {
      ctx.shadowColor = 'rgba(0, 0, 0, 0.94)'
      ctx.shadowBlur = 20
      ctx.shadowOffsetY = 7
      ctx.lineWidth = 12
      ctx.strokeStyle = 'rgba(11, 13, 18, 0.92)'
      ctx.strokeText(line, COVER_W / 2, cursorY)
      ctx.fillStyle = '#FFFFFF'
      ctx.fillText(line, COVER_W / 2, cursorY)
      cursorY += lineHeight
    }
    ctx.restore()
  }

  // 4. Optional Brand Watermark at top-center
  if (options.showWatermark && options.watermarkText.trim()) {
    ctx.save()
    ctx.font = `750 34px ${FONT_FAMILY}`
    ctx.textAlign = 'center'
    ctx.textBaseline = 'top'
    ctx.shadowColor = 'rgba(0, 0, 0, 0.78)'
    ctx.shadowBlur = 10
    ctx.fillStyle = 'rgba(255, 255, 255, 0.65)'
    ctx.fillText(options.watermarkText.trim(), COVER_W / 2, 174)
    ctx.restore()
  }
}

export function exportCoverJpegBlob(
  source: HTMLVideoElement | HTMLImageElement | null,
  options: CoverRenderOptions,
): Promise<Blob> {
  const offscreen = document.createElement('canvas')
  renderCoverToCanvas(offscreen, source, options)
  return new Promise((resolve, reject) => {
    offscreen.toBlob(
      (blob) => {
        if (blob) resolve(blob)
        else reject(new Error('Gagal menghasilkan gambar cover JPG.'))
      },
      'image/jpeg',
      0.93,
    )
  })
}
