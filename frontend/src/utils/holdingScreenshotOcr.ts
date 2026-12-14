import { createWorker, OEM, PSM, type Block } from 'tesseract.js'
import workerPath from 'tesseract.js/dist/worker.min.js?url'
import corePath from 'tesseract.js-core/tesseract-core-lstm.wasm.js?url'
import chineseModel from '@tesseract.js-data/chi_sim/4.0.0_best_int/chi_sim.traineddata.gz?url'
import { estimateHoldingQuantity, parseAccountCell, parseAmount } from './holdingScreenshotQuantity'
import type { HoldingAccount } from '../api/client'

// 同花顺全屏持仓页。和预览框共用坐标，用户选择后才读取这四处金额。
import { accountBands } from './holdingScreenshotBands'
import { amountMatches, parseTradeTime, tradeCenters, type FillDraft } from './tradeScreenshot'

export interface HoldingStock { code: string; name: string }
export interface RecognizedHolding {
  name: string
  code: string
  brokerPnl: number | null
  marketValue: number | null
  costPrice: number | null
  quotePrice: number | null
  quantity: number | null
}

interface TextLine { text: string; center: number; height: number }

function compact(value: string) {
  return value.normalize('NFKC').replace(/\s/g, '')
}

function numberCell(text: string | undefined) {
  return parseAmount(compact(text ?? ''))
}

function columnLines(blocks: Block[] | null): TextLine[] {
  const words = (blocks ?? []).flatMap(block => block.paragraphs.flatMap(paragraph =>
    paragraph.lines.flatMap(line => line.words))).filter(word => word.text.trim())
  const y = (word: typeof words[number]) => (word.bbox.y0 + word.bbox.y1) / 2
  words.sort((a, b) => y(a) - y(b))
  const lines: { center: number; height: number; words: typeof words }[] = []
  for (const word of words) {
    const center = y(word)
    const height = word.bbox.y1 - word.bbox.y0
    const line = lines[lines.length - 1]
    if (line && Math.abs(line.center - center) <= Math.max(5, Math.min(line.height, height) * .55)) {
      line.words.push(word)
      line.height = Math.max(line.height, height)
    } else {
      lines.push({ center, height, words: [word] })
    }
  }
  return lines.map(({ center, height, words }) => ({ center, height,
    text: words.sort((a, b) => a.bbox.x0 - b.bbox.x0).map(word => word.text).join('') }))
}

function readRows(left: TextLine[], right: TextLine[], stocks: HoldingStock[], pnl:TextLine[]) {
  const identities = new Map<string, HoldingStock | null>()
  for (const stock of stocks) {
    identities.set(stock.code, stock)
    const name = compact(stock.name)
    if (name) identities.set(name, identities.has(name) ? null : stock)
  }
  const prices = right.filter(line => numberCell(line.text) !== null)
  function alignedValue(line: TextLine | undefined) {
    if (!line) return null
    const nearby = prices.filter(row => Math.abs(row.center - line.center) <= Math.max(8, line.height * .75))
    return numberCell(nearby.sort((a, b) => Math.abs(a.center - line.center) - Math.abs(b.center - line.center))[0]?.text)
  }
  const result: RecognizedHolding[] = []
  for (const [index, label] of left.entries()) {
    const text = compact(label.text)
    const amount = left[index + 1]
    const nearby = amount && amount.center - label.center <= Math.max(26, label.height * 2.8) ? amount : undefined
    const marketValue = numberCell(nearby?.text)
    const security = identities.get(text)
    const nameLike = /^[*A-Za-z\p{Script=Han}]{2,10}$/u.test(text) && /\p{Script=Han}/u.test(text)
    if (!security && (!nameLike || marketValue == null || /持仓|市值|清仓|盈亏|详情|管理/.test(text))) continue
    const quote = marketValue == null ? null : alignedValue(nearby)
    const quotePrice = quote !== null && quote > 0 ? quote : null
    const aligned = pnl.filter(r => Math.abs(r.center - label.center) < Math.max(7, label.height * .65))
    const brokerPnl = aligned.length===1 && !aligned[0].text.includes('%') ? parseAccountCell(aligned[0].text,true) : null
    result.push({ brokerPnl, name: security?.name ?? text, code: security?.code ?? '', marketValue,
      costPrice: alignedValue(label), quotePrice, quantity: estimateHoldingQuantity(marketValue, quotePrice) })
  }
  return result
}

function captureColumn(image: HTMLImageElement, top: number, bottom: number, start: number, end: number, zoom = 1) {
  const width = image.naturalWidth * (end - start)
  const height = image.naturalHeight * (bottom - top)
  const scale = Math.min(2 * zoom, 1440 * zoom / image.naturalWidth, 3000 / height)
  const canvas = document.createElement('canvas')
  canvas.width = Math.max(1, Math.round(width * scale))
  canvas.height = Math.max(1, Math.round(height * scale))
  const context = canvas.getContext('2d', { willReadFrequently: true })
  if (!context) throw new Error('当前浏览器无法处理截图')
  context.fillStyle = '#fff'
  context.fillRect(0, 0, canvas.width, canvas.height)
  context.drawImage(image, image.naturalWidth * start, image.naturalHeight * top, width, height, 0, 0, canvas.width, canvas.height)
  const pixels = context.getImageData(0, 0, canvas.width, canvas.height)
  let brightness = 0
  let samples = 0
  for (let i = 0; i < pixels.data.length; i += 80) {
    brightness += Math.max(pixels.data[i], pixels.data[i + 1], pixels.data[i + 2])
    samples++
  }
  const dark = brightness / samples < 128
  const clamp = (n: number) => Math.min(255, Math.max(0, n))
  for (let i = 0; i < pixels.data.length; i += 4) {
    const r = pixels.data[i], g = pixels.data[i + 1], b = pixels.data[i + 2]
    const gray = dark ? 255 - clamp((Math.max(r, g, b) - 40) * 3) : clamp((Math.min(r, g, b) - 35) * 1.4)
    pixels.data[i] = pixels.data[i + 1] = pixels.data[i + 2] = gray
  }
  context.putImageData(pixels, 0, 0)
  return canvas
}

export async function recognizeTradeScreenshot(image: HTMLImageElement, catalog: HoldingStock[],
  signal: AbortSignal, progress: (value: number) => void): Promise<FillDraft[]> {
  const scan = document.createElement('canvas')
  scan.width = 1000
  scan.height = Math.round(1000 * image.naturalHeight / image.naturalWidth)
  if (scan.height < 80 || scan.height > 8000) throw new Error('请按原图宽度截取成交列表')
  const ctx = scan.getContext('2d')!
  ctx.drawImage(image, 0, 0, scan.width, scan.height)
  const centers = tradeCenters(ctx.getImageData(0, 0, scan.width, scan.height).data, scan.width, scan.height)
  if (centers.length > 100 || !centers.length) return []
  const langPath = new URL('.', new URL(chineseModel, window.location.href)).href.replace(/\/$/, '')
  const worker = await createWorker('chi_sim', OEM.LSTM_ONLY,
    { langPath, workerPath, corePath, workerBlobURL:false, cacheMethod:'none', errorHandler: () => undefined })
  const terminate = () => { void worker.terminate() }
  signal.addEventListener('abort', terminate, { once:true })
  const drafts: FillDraft[] = []
  const ratio = image.naturalWidth / image.naturalHeight
  try {
    signal.throwIfAborted()
    await worker.setParameters({ tessedit_pageseg_mode: PSM.SINGLE_LINE })
    for (const center of centers) {
      const cell = async (x: number, right: number, dy: number, bottom: number, zoom = 1.4) => {
        signal.throwIfAborted()
        if ((center + dy) < 0 || (center + bottom) * ratio > 1) return ''
        const area = captureColumn(image, (center + dy) * ratio, (center + bottom) * ratio, x, right, zoom)
        const result = await worker.recognize(area)
        return compact(result.data.text)
      }
      await worker.setParameters({ tessedit_char_whitelist: '' })
      const label = await cell(.02, .308, -.054, .011)
      await worker.setParameters({ tessedit_char_whitelist: '买入卖出' })
      const side = await cell(.85, .98, -.053, .006, 1)
      const matches = catalog.filter(stock => compact(stock.name) === label || stock.code === label)
      await worker.setParameters({ tessedit_char_whitelist: '0123456789:' })
      const time = parseTradeTime(await cell(.082, .315, .013, .057, 2.2))
      if (!time && !/^(买入|卖出)$/.test(side)) continue
      await worker.setParameters({ tessedit_char_whitelist: '0123456789.,' })
      let price = null, quantity = null, amount = null
      for (const zoom of [1, 1.4, 1.15]) {
        const p = numberCell(await cell(.318, .54, -.03, .03, zoom))
        const q = numberCell(await cell(.542, .753, -.03, .03, zoom))
        const a = numberCell(await cell(.758, .99, .008, .057, zoom))
        if (p && q && a && amountMatches(p, q, a)) {
          price = p; quantity = q; amount = a
          break
        }
        if (zoom === 1) { price = p; quantity = q; amount = a }
      }
      drafts.push({ code:matches.length === 1 ? matches[0].code : '', label, time,
        direction: side === '买入' ? 'buy' : side === '卖出' ? 'sell' : '',
        price: String(price ?? ''), quantity: String(quantity ?? ''), amount: String(amount ?? ''), fee: '', include: true })
      progress(drafts.length / centers.length)
    }
    return drafts
  } finally {
    signal.removeEventListener('abort', terminate)
    await worker.terminate()
  }
}

// Isolate the amount from the smaller P&L percentage. The independent ink spans
// also catch an inserted digit or lost minus sign before it reaches the form.
function amountRegion(canvas: HTMLCanvasElement, daily: boolean) {
  const { width, height } = canvas
  const pixels = canvas.getContext('2d')!.getImageData(0, 0, width, height).data
  const spans: { start: number; end: number; top: number; bottom: number }[] = []
  for (let x = 0; x < width; x++) {
    let top = height, bottom = -1
    for (let y = 0; y < height; y++) {
      if (pixels[(y * width + x) * 4] < 140) {
        top = Math.min(top, y)
        bottom = y
      }
    }
    if (bottom <= top) continue
    const last = spans[spans.length - 1]
    if (last && last.end === x - 1) {
      last.end = x
      last.top = Math.min(last.top, top)
      last.bottom = Math.max(last.bottom, bottom)
    } else spans.push({ start: x, end: x, top, bottom })
  }
  if (!spans.length) return null
  const size = Math.max(...spans.map(s => s.bottom - s.top + 1))
  if (size < 10) return null
  if (daily) {
    const split = spans.findIndex((s, i) => i >= 3 && s.start - spans[i-1].end > size * .43)
    if (split > 0) {
      const end = Math.floor((spans[split - 1].end + spans[split].start) / 2)
      const context = canvas.getContext('2d')!
      context.fillStyle = '#fff'
      context.fillRect(end, 0, width - end, height)
      spans.splice(split)
    }
  }
  const first = spans[0]
  const minus = first.bottom - first.top < size * .25 && first.end - first.start > size * .2
  // Adjacent wide digits (especially 44) can touch after scaling.
  const digits = spans.filter(s => s.bottom - s.top >= size * .78)
    .reduce((count, s) => count + Math.max(1, Math.round((s.end - s.start + 1) / (size * .7))), 0)
  return { digits, minus }
}

export async function recognizeHoldingScreenshot(image: HTMLImageElement, top: number, bottom: number,
  catalog: HoldingStock[], signal: AbortSignal, progress: (fraction: number) => void, readAccount: boolean) {
  signal.throwIfAborted()
  let column = 0, step = 1
  const langPath = new URL('.', new URL(chineseModel, window.location.href)).href.replace(/\/$/, '')
  const worker = await createWorker('chi_sim', OEM.LSTM_ONLY, {
    langPath,
    workerPath, corePath, workerBlobURL: false, cacheMethod: 'none',
    logger: message => {
      if (message.status === 'recognizing text') progress(.2 + .8 * (column + step * message.progress) / (readAccount ? 8 : 4))
    },
    errorHandler: () => undefined,
  })
  const terminate = () => { void worker.terminate() }
  signal.addEventListener('abort', terminate, { once: true })
  try {
    signal.throwIfAborted()
    await worker.setParameters({ tessedit_pageseg_mode: PSM.SPARSE_TEXT })
    const left = await worker.recognize(captureColumn(image, top, bottom, 0, .30), {}, { blocks: true })
    column = 1
    await worker.setParameters({ tessedit_char_whitelist: '0123456789,.' })
    const columnImage = captureColumn(image, top, bottom, .77, 1)
    const right = await worker.recognize(columnImage, {}, { blocks: true })
    const prices = columnLines(right.data.blocks)
    // Sparse column recognition can misread a leading digit. Re-read individual
    // lines with different segmentation and leave conflicting prices for review.
    if (prices.length > 210) throw new Error('请缩小持仓识别范围')
    await worker.setParameters({ tessedit_pageseg_mode: PSM.SINGLE_LINE })
    step = 1 / Math.max(prices.length, 1)
    for (const [index, line] of prices.entries()) {
      column = 2 + index * step
      signal.throwIfAborted()
      const first = numberCell(line.text)
      if (first === null) continue
      const y = Math.max(0, Math.floor(line.center - line.height * .88))
      const end = Math.min(columnImage.height, Math.ceil(line.center + line.height * .88))
      const region = document.createElement('canvas')
      region.width = columnImage.width
      region.height = end - y
      region.getContext('2d')!.drawImage(columnImage, 0, -y)
      const cell = await worker.recognize(region)
      if (first !== numberCell(cell.data.text)) line.text = ''
    }
    column=3
    step=1
    await worker.setParameters({ tessedit_pageseg_mode: PSM.SPARSE_TEXT, tessedit_char_whitelist: '0123456789,.+-%' })
    const pnl = await worker.recognize(captureColumn(image, top, bottom, .51, .75), {}, {blocks:true})
    const rows = readRows(columnLines(left.data.blocks), prices, catalog, columnLines(pnl.data.blocks))
    const account: HoldingAccount = {}
    if (readAccount) {
      step = 1
      column = 3
      await worker.setParameters({ tessedit_pageseg_mode: PSM.SINGLE_LINE, tessedit_char_whitelist: '0123456789,.+-%' })
      for (const band of accountBands) {
        signal.throwIfAborted()
        column++
        const region = captureColumn(image, band.top, band.bottom, band.start, band.end)
        const daily = band.key === 'daily_pnl'
        const shape = amountRegion(region, daily)
        if (!shape) continue
        const result = await worker.recognize(region)
        const amount = parseAccountCell(result.data.text, daily, shape)
        if (amount !== null) account[band.key] = amount
      }
    }
    return { rows, account }
  } finally {
    signal.removeEventListener('abort', terminate)
    await worker.terminate()
  }
}

export async function receiptText(img:HTMLImageElement,signal:AbortSignal) {
  signal.throwIfAborted()
  const langPath = new URL('.', new URL(chineseModel,window.location.href)).href.slice(0,-1)
  const worker=await createWorker('chi_sim',OEM.LSTM_ONLY,{langPath,workerPath,corePath,
    workerBlobURL:false,cacheMethod:'none',errorHandler:()=>undefined})
  const stop=()=>{void worker.terminate()}
  signal.addEventListener('abort',stop,{once:true})
  try {
    signal.throwIfAborted()
    await worker.setParameters({tessedit_pageseg_mode:PSM.SPARSE_TEXT})
    const result=await worker.recognize(captureColumn(img,0,1,0,1),{},{blocks:true})
    return columnLines(result.data.blocks).map(l=>l.text).join('\n')
  } finally { signal.removeEventListener('abort',stop);await worker.terminate() }
}
