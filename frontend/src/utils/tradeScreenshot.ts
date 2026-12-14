export function parseTradeTime(text: string) {
  const match = /^(20\d{2})(\d{2})(\d{2})([01]\d|2[0-3]):?([0-5]\d):?([0-5]\d)$/.exec(
    text.normalize('NFKC').replace(/\s/g, ''))
  if (!match) return ''
  const [, y, m, d, hour, minute, second] = match
  const day = y + '-' + m + '-' + d
  const stamp = Date.parse(day + 'T00:00:00Z')
  return Number.isFinite(stamp) && new Date(stamp).toISOString().slice(0, 10) === day
    ? day + 'T' + hour + ':' + minute + ':' + second : ''
}

export function amountMatches(price: number, quantity: number, amount: number) {
  return price > 0 && quantity > 0 && Number.isSafeInteger(quantity) && amount > 0 &&
    Math.abs(price * quantity - amount) < .00499999
}

export interface FillDraft {
  code: string; label: string; direction: '' | 'buy' | 'sell'; time: string
  price: string; quantity: string; amount: string; fee: string; include: boolean
}

export function tradeCenters(pixels: Uint8ClampedArray, width: number, height: number) {
  // 同花顺历史成交用红蓝文字显示价格和股数，持仓页中间的盈亏两行不能作为成交。
  const centers: number[] = []
  let start = -1, last = -1
  for (let y = 0; y <= height; y++) {
    let left = 0, right = 0
    if (y < height) {
      for (let x = Math.round(width * .33); x < width * .744; x++) {
        const i = (y * width + x) * 4
        const r = pixels[i], g = pixels[i+1], b = pixels[i+2]
        if (Math.max(r, g, b) < 78 || Math.abs(r - b) < 33) continue
        if (x < width * .54) left++
        else right++
      }
    }
    if (left >= width * .004 && right >= width * .003) {
      if (start < 0) start = y
      last = y
    }
    if (start >= 0 && (y - last > width * .005 || y === height)) {
      if (last - start > width * .012 && last - start < width * .066) centers.push((start + last) / (2 * width))
      start = -1
    }
  }
  return centers
}
