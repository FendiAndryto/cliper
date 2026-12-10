import React, { useMemo } from 'react'
import {
  AbsoluteFill,
  OffthreadVideo,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion'
import { CATEGORY_BADGES, MOTION_PALETTES, PRESET_TYPOGRAPHY } from './themes'
import {
  SAFE_ZONE_BOTTOM_PX,
  groupCaptionWords,
  isInSplitShot,
  resolveTimeline,
} from './timeline'
import type { CliperCompositionProps } from './types'

const FONT_STACK = "'Segoe UI', 'Inter', system-ui, -apple-system, sans-serif"

function formatHookText(text: string, uppercase: boolean): string {
  const clean = text.trim().replace(/\s+/g, ' ')
  return uppercase ? clean.toUpperCase() : clean
}

export const CliperComposition: React.FC<CliperCompositionProps> = ({
  plan,
  baseVideoUrl,
  timelineDurationSec,
  timelineWords,
  timelinePunches,
  timelineSplitWindows,
  timelineSfxCues,
}) => {
  const frame = useCurrentFrame()
  const { fps } = useVideoConfig()
  const tSec = frame / fps

  const resolved = useMemo(() => resolveTimeline(plan), [plan])
  const clipDuration = timelineDurationSec ?? resolved.clipDuration
  const words = timelineWords ?? resolved.words
  const punches = timelinePunches ?? resolved.punches
  const splitWindows = timelineSplitWindows !== undefined ? timelineSplitWindows : resolved.splitWindows
  const sfxCues = timelineSfxCues ?? resolved.sfxCues

  const preset = plan.captions.preset ?? 'bold_viral'
  const colorTheme = plan.captions.color_theme ?? 'neutral_dark'
  const palette = MOTION_PALETTES[colorTheme] ?? MOTION_PALETTES.neutral_dark
  const typography = PRESET_TYPOGRAPHY[preset] ?? PRESET_TYPOGRAPHY.clean_editorial
  const safeBottom = SAFE_ZONE_BOTTOM_PX[plan.captions.safe_zone] ?? 350

  const wordGroups = useMemo(
    () => groupCaptionWords(words, clipDuration),
    [words, clipDuration],
  )

  // Spring micro-impact zoom pulse on punch-in moments
  let punchScale = 1
  let punchFlash = 0
  for (const punchT of punches) {
    if (tSec >= punchT && tSec <= punchT + 0.65) {
      const localFrame = Math.max(0, frame - Math.round(punchT * fps))
      const pop = spring({
        frame: localFrame,
        fps,
        config: { damping: 14, stiffness: 220, mass: 0.6 },
      })
      const decay = interpolate(tSec - punchT, [0, 0.25, 0.65], [0, 1, 0], {
        extrapolateLeft: 'clamp',
        extrapolateRight: 'clamp',
      })
      punchScale = Math.max(punchScale, 1 + 0.028 * pop * decay)
      punchFlash = Math.max(
        punchFlash,
        interpolate(tSec - punchT, [0, 0.06, 0.28], [0, 0.14, 0], {
          extrapolateLeft: 'clamp',
          extrapolateRight: 'clamp',
        }),
      )
    }
  }

  // Subtle SFX cue pulse
  let sfxPulse = 0
  if (plan.audio.sfx_enabled) {
    for (const cue of sfxCues) {
      if (tSec >= cue.t && tSec <= cue.t + 0.45) {
        sfxPulse = Math.max(
          sfxPulse,
          interpolate(tSec - cue.t, [0, 0.08, 0.45], [0, 1, 0], {
            extrapolateLeft: 'clamp',
            extrapolateRight: 'clamp',
          }),
        )
      }
    }
  }

  // Hook Banner animation
  const hookEnabled = Boolean(
    plan.hook_overlay.enabled && plan.hook_overlay.text.trim() && plan.hook_overlay.duration_sec > 0.2,
  )
  const hookEndSec = hookEnabled ? Math.min(clipDuration, plan.hook_overlay.duration_sec) : 0
  const showHook = hookEnabled && tSec <= hookEndSec
  const startsInSplit = isInSplitShot(0.45, plan.layout.mode, splitWindows)

  const hookIn = spring({
    frame,
    fps,
    config: { damping: 14, stiffness: 210, mass: 0.65 },
  })
  const hookOut = hookEndSec > 0.35
    ? interpolate(tSec, [hookEndSec - 0.28, hookEndSec], [1, 0], {
        extrapolateLeft: 'clamp',
        extrapolateRight: 'clamp',
      })
    : 1
  const hookOpacity = Math.min(hookIn, hookOut)
  const hookSheenX = interpolate(tSec, [0.15, Math.min(1.6, Math.max(0.8, hookEndSec * 0.65))], [-120, 140], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  })

  // Branding: source credit + watermark
  const sourceCredit = plan.branding?.source_credit_text?.trim() || ''
  const watermarkText = plan.branding?.watermark_text?.trim() || ''
  const watermarkPos = plan.branding?.watermark_position ?? 'top_center'
  const wmStartSec = watermarkPos === 'top_center' && hookEndSec > 0 ? hookEndSec + 0.12 : 0
  const showWatermark = Boolean(watermarkText && tSec >= wmStartSec)
  const wmOpacity = showWatermark
    ? interpolate(tSec, [wmStartSec, wmStartSec + 0.3], [0, watermarkPos === 'anti_theft' ? 0.36 : 0.58], {
        extrapolateLeft: 'clamp',
        extrapolateRight: 'clamp',
      })
    : 0

  const isSplitNow = isInSplitShot(tSec, plan.layout.mode, splitWindows)

  // Broadcast Lower-Third Topic Card (cleanly above subtitles / bottom safe zone)
  const lowerStart = 0.3
  const lowerDur = Math.min(3.8, Math.max(1.8, clipDuration * 0.55))
  const lowerEnd = lowerStart + lowerDur
  const showLowerThird = Boolean(plan.title.trim() && clipDuration >= 1.2 && tSec >= lowerStart && tSec <= lowerEnd)
  const lowerIn = spring({
    frame: Math.max(0, frame - Math.round(lowerStart * fps)),
    fps,
    config: { damping: 16, stiffness: 180, mass: 0.7 },
  })
  const lowerOut = interpolate(tSec, [lowerEnd - 0.32, lowerEnd], [1, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  })
  const lowerAlpha = Math.min(lowerIn, lowerOut)
  const categoryBadge = plan.category ? (CATEGORY_BADGES[plan.category] ?? plan.category.toUpperCase()) : 'HIGHLIGHT'

  // Active kinetic subtitle group
  const activeGroup = wordGroups.find((g) => tSec >= g.start - 0.03 && tSec <= g.end + 0.02) ?? null
  const activeGroupStartFrame = activeGroup ? Math.round(activeGroup.start * fps) : 0
  const groupEnter = activeGroup
    ? spring({
        frame: Math.max(0, frame - activeGroupStartFrame),
        fps,
        config: { damping: 15, stiffness: 260, mass: 0.55 },
      })
    : 0

  const activeGroupInSplit = activeGroup
    ? isInSplitShot((activeGroup.start + activeGroup.end) / 2, plan.layout.mode, splitWindows)
    : isSplitNow

  const activeWordIdx = activeGroup
    ? activeGroup.words.reduce((best, word, idx) => (tSec >= word.start - 0.03 ? idx : best), 0)
    : -1

  const progressPct = Math.min(100, Math.max(0, (tSec / Math.max(0.1, clipDuration)) * 100))

  return (
    <AbsoluteFill style={{ backgroundColor: '#0B0D12', fontFamily: FONT_STACK, overflow: 'hidden' }}>
      {/* Layer 1: Framed Base Video with subtle spring punch-in micro-motion */}
      <AbsoluteFill
        style={{
          transform: `scale(${punchScale.toFixed(4)})`,
          transformOrigin: 'center center',
        }}
      >
        {baseVideoUrl ? (
          <OffthreadVideo
            src={baseVideoUrl}
            muted
            style={{ width: '100%', height: '100%', objectFit: 'cover' }}
          />
        ) : (
          <AbsoluteFill
            style={{
              background: 'linear-gradient(155deg, #131722 0%, #0B0D12 55%, #171936 100%)',
            }}
          />
        )}
      </AbsoluteFill>

      {/* Layer 2: Subtle Cinematic Framing Vignette & Punch/SFX Glow */}
      <AbsoluteFill
        style={{
          pointerEvents: 'none',
          background:
            'linear-gradient(180deg, rgba(8,10,16,0.34) 0%, rgba(8,10,16,0) 18%, rgba(8,10,16,0) 76%, rgba(8,10,16,0.42) 100%)',
        }}
      />
      {(punchFlash > 0.005 || sfxPulse > 0.01) && (
        <AbsoluteFill
          style={{
            pointerEvents: 'none',
            boxShadow: `inset 0 0 ${Math.round(70 + sfxPulse * 40)}px ${palette.accentGlow}`,
            opacity: Math.min(0.65, punchFlash * 2.5 + sfxPulse * 0.4),
          }}
        />
      )}

      {/* Layer 3: Top-left Source Credit Badge */}
      {sourceCredit && (
        <div
          style={{
            position: 'absolute',
            top: 88,
            left: 52,
            display: 'inline-flex',
            alignItems: 'center',
            gap: 10,
            padding: '8px 16px',
            borderRadius: 999,
            backgroundColor: palette.cardBg,
            border: `1px solid ${palette.cardBorder}`,
            backdropFilter: 'blur(8px)',
            opacity: interpolate(tSec, [0, 0.25], [0, 0.88], {
              extrapolateLeft: 'clamp',
              extrapolateRight: 'clamp',
            }),
            boxShadow: '0 8px 24px rgba(0,0,0,0.35)',
          }}
        >
          <span
            style={{
              width: 8,
              height: 8,
              borderRadius: '50%',
              backgroundColor: palette.accentBar,
              boxShadow: `0 0 10px ${palette.accentGlow}`,
            }}
          />
          <span
            style={{
              fontSize: 22,
              fontWeight: 600,
              color: 'rgba(248, 250, 252, 0.88)',
              letterSpacing: '0.02em',
            }}
          >
            {sourceCredit}
          </span>
        </div>
      )}

      {/* Layer 4: Spring-Physics Hook Banner */}
      {showHook && (
        <div
          style={{
            position: 'absolute',
            top: startsInSplit ? 94 : 166,
            left: 72,
            right: 72,
            display: 'flex',
            justifyContent: 'center',
            opacity: hookOpacity,
            transform: `translateY(${((1 - hookIn) * -28 + (1 - hookOut) * -14).toFixed(2)}px) scale(${(
              0.86 +
              0.14 * hookIn
            ).toFixed(4)})`,
          }}
        >
          <div
            style={{
              position: 'relative',
              overflow: 'hidden',
              maxWidth: 920,
              padding: preset === 'minimal_cinematic' ? '14px 26px' : '18px 30px',
              borderRadius: preset === 'minimal_cinematic' ? 12 : 20,
              backgroundColor: preset === 'minimal_cinematic' ? 'rgba(11,13,18,0.62)' : palette.hookBg,
              border: `1.5px solid ${palette.hookBorder}`,
              boxShadow: `0 18px 44px rgba(0, 0, 0, 0.48), 0 0 28px ${palette.accentGlow}`,
              backdropFilter: 'blur(12px)',
              textAlign: 'center',
            }}
          >
            {preset !== 'minimal_cinematic' && (
              <div
                style={{
                  position: 'absolute',
                  top: 0,
                  left: 0,
                  right: 0,
                  height: 5,
                  background: `linear-gradient(90deg, ${palette.accentBar}, ${palette.activeText})`,
                }}
              />
            )}
            <div
              style={{
                position: 'absolute',
                inset: 0,
                background:
                  'linear-gradient(110deg, transparent 30%, rgba(255,255,255,0.12) 50%, transparent 70%)',
                transform: `translateX(${hookSheenX}%)`,
                pointerEvents: 'none',
              }}
            />
            <span
              style={{
                position: 'relative',
                fontSize: plan.hook_overlay.text.length > 36 ? 40 : 48,
                fontWeight: 850,
                lineHeight: 1.18,
                letterSpacing: preset === 'minimal_cinematic' ? '0.04em' : '0.01em',
                color: palette.hookText,
                textShadow: '0 3px 12px rgba(0,0,0,0.65)',
              }}
            >
              {formatHookText(plan.hook_overlay.text, typography.uppercase)}
            </span>
          </div>
        </div>
      )}

      {/* Layer 5: Animated Broadcast Lower-Third Topic Card */}
      {showLowerThird && (
        <div
          style={{
            position: 'absolute',
            left: 56,
            right: 170,
            bottom: isSplitNow ? 245 : 535,
            opacity: lowerAlpha,
            transform: `translateX(${((1 - lowerIn) * -42).toFixed(2)}px)`,
          }}
        >
          <div
            style={{
              display: 'inline-flex',
              alignItems: 'stretch',
              gap: 14,
              maxWidth: '100%',
              padding: '12px 18px',
              borderRadius: 14,
              backgroundColor: palette.cardBg,
              border: `1px solid ${palette.cardBorder}`,
              backdropFilter: 'blur(10px)',
              boxShadow: '0 14px 32px rgba(0,0,0,0.42)',
            }}
          >
            <div
              style={{
                width: 6,
                borderRadius: 4,
                background: `linear-gradient(180deg, ${palette.activeText}, ${palette.accentBar})`,
                transformOrigin: 'top center',
                transform: `scaleY(${lowerIn.toFixed(3)})`,
                flexShrink: 0,
              }}
            />
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4, minWidth: 0 }}>
              <span
                style={{
                  fontSize: 18,
                  fontWeight: 800,
                  letterSpacing: '0.1em',
                  color: palette.activeText,
                  textTransform: 'uppercase',
                }}
              >
                {categoryBadge}
              </span>
              <span
                style={{
                  fontSize: 26,
                  fontWeight: 700,
                  lineHeight: 1.22,
                  color: '#F8FAFC',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  display: '-webkit-box',
                  WebkitLineClamp: 2,
                  WebkitBoxOrient: 'vertical',
                }}
              >
                {plan.title}
              </span>
            </div>
          </div>
        </div>
      )}

      {/* Layer 6: Brand Watermark */}
      {showWatermark && (
        <div
          style={{
            position: 'absolute',
            left: 90,
            right: 90,
            ...(watermarkPos === 'anti_theft'
              ? { bottom: isSplitNow ? 755 : 510 }
              : { top: 196 }),
            textAlign: 'center',
            opacity: wmOpacity,
            pointerEvents: 'none',
          }}
        >
          <span
            style={{
              fontSize: watermarkPos === 'anti_theft' ? 32 : 30,
              fontWeight: 750,
              letterSpacing: '0.04em',
              color: '#FFFFFF',
              textShadow: '0 2px 8px rgba(0,0,0,0.65)',
            }}
          >
            {watermarkText}
          </span>
        </div>
      )}

      {/* Layer 7: Kinetic Spring-Physics Word-by-Word Subtitles */}
      {activeGroup && (
        <div
          style={{
            position: 'absolute',
            left: activeGroupInSplit ? 76 : 74,
            right: activeGroupInSplit ? 76 : 136,
            ...(activeGroupInSplit
              ? { top: '50%', transform: `translateY(calc(-50% + ${((1 - groupEnter) * 14).toFixed(2)}px))` }
              : {
                  bottom: safeBottom,
                  transform: `translateY(${((1 - groupEnter) * 18).toFixed(2)}px)`,
                }),
            display: 'flex',
            flexWrap: 'wrap',
            justifyContent: 'center',
            alignItems: 'center',
            gap: '10px 14px',
            opacity: interpolate(groupEnter, [0, 1], [0.55, 1]),
          }}
        >
          {activeGroup.words.map((word, idx) => {
            const isActive = idx === activeWordIdx
            const wordStartFrame = Math.round(word.start * fps)
            const wordSpring = isActive
              ? spring({
                  frame: Math.max(0, frame - wordStartFrame),
                  fps,
                  config: { damping: 12, stiffness: 280, mass: 0.5 },
                })
              : 0

            const scale = isActive
              ? interpolate(wordSpring, [0, 1], [1, typography.popScale])
              : 1

            const emphasis = word.emphasis ?? 'none'
            let color = palette.primaryText
            if (emphasis === 'alert') color = palette.alertText
            else if (emphasis === 'highlight') color = palette.highlightText
            else if (isActive) color = palette.activeText

            const displayWord = typography.uppercase ? word.word.toUpperCase() : word.word

            return (
              <span
                key={`${word.start}-${idx}`}
                style={{
                  display: 'inline-block',
                  padding: typography.pillHighlight && isActive ? '4px 14px' : '2px 4px',
                  borderRadius: 14,
                  backgroundColor:
                    typography.pillHighlight && isActive ? 'rgba(11, 13, 18, 0.62)' : 'transparent',
                  boxShadow:
                    typography.pillHighlight && isActive
                      ? `0 6px 20px rgba(0,0,0,0.45), 0 0 18px ${palette.accentGlow}`
                      : 'none',
                  color,
                  fontSize: typography.fontSize,
                  fontWeight: typography.fontWeight,
                  letterSpacing: typography.letterSpacing,
                  lineHeight: 1.15,
                  transform: `scale(${scale.toFixed(4)})`,
                  textShadow:
                    '0 4px 12px rgba(0,0,0,0.92), 0 0 4px rgba(0,0,0,0.95), -2px -2px 0 rgba(0,0,0,0.75), 2px 2px 0 rgba(0,0,0,0.75)',
                }}
              >
                {displayWord}
              </span>
            )
          })}
        </div>
      )}

      {/* Layer 8: Subtle Bottom Retention Progress Ribbon */}
      <div
        style={{
          position: 'absolute',
          left: 0,
          right: 0,
          bottom: 0,
          height: 5,
          backgroundColor: 'rgba(255,255,255,0.12)',
        }}
      >
        <div
          style={{
            width: `${progressPct.toFixed(2)}%`,
            height: '100%',
            background: `linear-gradient(90deg, ${palette.accentBar}, ${palette.activeText})`,
            boxShadow: `0 0 12px ${palette.accentGlow}`,
          }}
        />
      </div>
    </AbsoluteFill>
  )
}
