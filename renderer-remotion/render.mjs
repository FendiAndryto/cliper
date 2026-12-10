import fs from 'node:fs'
import http from 'node:http'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { bundle } from '@remotion/bundler'
import { renderMedia, selectComposition } from '@remotion/renderer'

const __dirname = path.dirname(fileURLToPath(import.meta.url))

function parseArgs(argv) {
  const args = {}
  for (let i = 0; i < argv.length; i += 1) {
    const token = argv[i]
    if (!token.startsWith('--')) continue
    const key = token.slice(2)
    const next = argv[i + 1]
    if (!next || next.startsWith('--')) {
      args[key] = 'true'
    } else {
      args[key] = next
      i += 1
    }
  }
  return args
}

function computeAdaptiveResources() {
  const cpus = Math.max(1, os.cpus()?.length || 2)
  const totalGb = os.totalmem() / (1024 ** 3)
  const freeGb = os.freemem() / (1024 ** 3)

  let concurrency
  let cacheMb
  if (totalGb < 10) {
    concurrency = freeGb < 2.2 ? 1 : Math.min(2, cpus)
    cacheMb = 256
  } else if (totalGb < 20) {
    concurrency = Math.min(4, Math.max(2, Math.floor(cpus / 2)))
    cacheMb = 512
  } else {
    concurrency = Math.min(8, Math.max(2, Math.floor(cpus * 0.75)))
    cacheMb = 1024
  }

  const ramCap = Math.max(1, Math.floor(freeGb / 0.7))
  concurrency = Math.max(1, Math.min(concurrency, ramCap, cpus, 8))
  return { concurrency, cacheMb, cpus, totalGb, freeGb }
}

function latestSourceMtimeMs() {
  const targets = [
    path.join(__dirname, 'package.json'),
    path.join(__dirname, 'tsconfig.json'),
    path.join(__dirname, 'src'),
  ]
  let latest = 0
  for (const target of targets) {
    if (!fs.existsSync(target)) continue
    const stat = fs.statSync(target)
    if (stat.isDirectory()) {
      for (const entry of fs.readdirSync(target)) {
        const full = path.join(target, entry)
        const s = fs.statSync(full)
        if (s.mtimeMs > latest) latest = s.mtimeMs
      }
    } else if (stat.mtimeMs > latest) {
      latest = stat.mtimeMs
    }
  }
  return Math.round(latest)
}

async function ensureBundle(rebuild = false) {
  const bundleDir = path.join(__dirname, '.bundle')
  const metaPath = path.join(bundleDir, '.cliper-bundle.json')
  const srcMtime = latestSourceMtimeMs()

  if (!rebuild && fs.existsSync(path.join(bundleDir, 'index.html')) && fs.existsSync(metaPath)) {
    try {
      const meta = JSON.parse(fs.readFileSync(metaPath, 'utf-8'))
      if (meta.srcMtime === srcMtime) {
        return bundleDir
      }
    } catch {
      // Rebuild if metadata is unreadable
    }
  }

  const tempOut = path.join(__dirname, `.bundle-tmp-${process.pid}`)
  fs.rmSync(tempOut, { recursive: true, force: true })
  const builtDir = await bundle({
    entryPoint: path.join(__dirname, 'src', 'index.ts'),
    outDir: tempOut,
    onProgress: () => {},
  })
  fs.writeFileSync(
    path.join(builtDir, '.cliper-bundle.json'),
    JSON.stringify({ srcMtime, builtAt: new Date().toISOString() }),
    'utf-8',
  )

  const staleDir = path.join(__dirname, `.bundle-old-${process.pid}`)
  fs.rmSync(staleDir, { recursive: true, force: true })
  if (fs.existsSync(bundleDir)) {
    fs.renameSync(bundleDir, staleDir)
  }
  fs.renameSync(builtDir, bundleDir)
  fs.rmSync(staleDir, { recursive: true, force: true })
  return bundleDir
}

function findLocalBrowser() {
  const candidates = process.platform === 'win32'
    ? [
        'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
        'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
        'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
        'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
      ]
    : process.platform === 'darwin'
      ? [
          '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
          '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
        ]
      : [
          '/usr/bin/chromium',
          '/usr/bin/chromium-browser',
          '/usr/bin/google-chrome',
          '/usr/bin/google-chrome-stable',
          '/usr/bin/microsoft-edge',
        ]
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) return candidate
  }
  return null
}

function serveSingleVideo(videoPath) {
  const stat = fs.statSync(videoPath)
  const fileSize = stat.size

  const server = http.createServer((req, res) => {
    const reqUrl = (req.url || '/').split('?')[0]
    if (reqUrl !== '/video.mp4') {
      res.writeHead(404)
      res.end()
      return
    }
    const commonHeaders = {
      'Content-Type': 'video/mp4',
      'Accept-Ranges': 'bytes',
      'Cache-Control': 'no-store',
    }
    if (req.method === 'HEAD') {
      res.writeHead(200, { ...commonHeaders, 'Content-Length': String(fileSize) })
      res.end()
      return
    }
    const rangeHeader = req.headers.range
    if (rangeHeader && rangeHeader.startsWith('bytes=')) {
      const [rawStart, rawEnd] = rangeHeader.slice(6).split('-')
      const start = Math.max(0, Number.parseInt(rawStart, 10) || 0)
      const end = rawEnd ? Math.min(fileSize - 1, Number.parseInt(rawEnd, 10)) : fileSize - 1
      if (start >= fileSize || end < start) {
        res.writeHead(416, { 'Content-Range': `bytes */${fileSize}` })
        res.end()
        return
      }
      res.writeHead(206, {
        ...commonHeaders,
        'Content-Range': `bytes ${start}-${end}/${fileSize}`,
        'Content-Length': String(end - start + 1),
      })
      fs.createReadStream(videoPath, { start, end }).pipe(res)
      return
    }
    res.writeHead(200, { ...commonHeaders, 'Content-Length': String(fileSize) })
    fs.createReadStream(videoPath).pipe(res)
  })

  return new Promise((resolve, reject) => {
    server.once('error', reject)
    server.listen(0, '127.0.0.1', () => {
      const addr = server.address()
      resolve({
        url: `http://127.0.0.1:${addr.port}/video.mp4`,
        close: () => new Promise((done) => server.close(() => done())),
      })
    })
  })
}

async function main() {
  const args = parseArgs(process.argv.slice(2))
  const planPath = args.plan
  const videoPath = args.video
  const outputPath = args.output
  if (!planPath || !videoPath || !outputPath) {
    console.error('Usage: node render.mjs --plan <plan.json> --video <base.mp4> --output <out.mp4>')
    process.exit(2)
  }

  const resolvedPlan = path.resolve(planPath)
  const resolvedVideo = path.resolve(videoPath)
  const resolvedOutput = path.resolve(outputPath)
  fs.mkdirSync(path.dirname(resolvedOutput), { recursive: true })

  const payload = JSON.parse(fs.readFileSync(resolvedPlan, 'utf-8'))
  const plan = payload.plan ?? payload
  const adaptive = computeAdaptiveResources()
  const concurrency = Math.max(1, Number.parseInt(args.concurrency || '', 10) || adaptive.concurrency)
  const cacheMb = Math.max(128, Number.parseInt(args['cache-mb'] || '', 10) || adaptive.cacheMb)
  const fps = Math.max(24, Math.min(60, Number.parseInt(args.fps || '', 10) || 30))
  const browserExecutable = args.browser || process.env.CLIPER_REMOTION_BROWSER || findLocalBrowser() || undefined

  const serveUrl = await ensureBundle(args['rebuild-bundle'] === 'true')
  const mediaServer = await serveSingleVideo(resolvedVideo)

  try {
    const inputProps = {
      plan,
      baseVideoUrl: mediaServer.url,
      fps,
      ...(payload.timelineDurationSec !== undefined ? { timelineDurationSec: payload.timelineDurationSec } : {}),
      ...(payload.timelineWords !== undefined ? { timelineWords: payload.timelineWords } : {}),
      ...(payload.timelinePunches !== undefined ? { timelinePunches: payload.timelinePunches } : {}),
      ...(payload.timelineSplitWindows !== undefined ? { timelineSplitWindows: payload.timelineSplitWindows } : {}),
      ...(payload.timelineSfxCues !== undefined ? { timelineSfxCues: payload.timelineSfxCues } : {}),
    }

    const composition = await selectComposition({
      serveUrl,
      id: 'CliperShort',
      inputProps,
      ...(browserExecutable ? { browserExecutable } : {}),
      chromiumOptions: {
        headless: true,
        disableWebSecurity: false,
      },
    })

    let lastLoggedPct = -1
    const totalFrames = Math.max(1, composition.durationInFrames || 1)
    await renderMedia({
      composition,
      serveUrl,
      codec: 'h264',
      x264Preset: 'fast',
      imageFormat: 'jpeg',
      jpegQuality: 94,
      crf: 18,
      pixelFormat: 'yuv420p',
      colorSpace: 'bt709',
      muted: true,
      overwrite: true,
      outputLocation: resolvedOutput,
      inputProps,
      concurrency,
      offthreadVideoCacheSizeInBytes: cacheMb * 1024 * 1024,
      offthreadVideoThreads: Math.min(2, adaptive.cpus),
      onProgress: ({ progress, renderedFrames }) => {
        const pct = Math.min(100, Math.max(0, Math.round(progress * 100)))
        if (pct === 100 || pct >= lastLoggedPct + 3) {
          lastLoggedPct = pct
          process.stderr.write(`CLIPER_PROGRESS ${pct} ${renderedFrames}/${totalFrames}\n`)
        }
      },
      ...(browserExecutable ? { browserExecutable } : {}),
      chromiumOptions: {
        headless: true,
        gl: args.gl || 'swangle',
      },
    })
  } finally {
    await mediaServer.close()
  }
}

main().catch((err) => {
  console.error(err?.stack || err?.message || String(err))
  process.exit(1)
})
