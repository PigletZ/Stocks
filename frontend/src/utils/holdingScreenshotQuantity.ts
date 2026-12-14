export function parseAmount(text: string, signed = false) {
  const value = text.normalize('NFKC').trim().replace(/−/g, '-')
  if (!/^[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?$/.test(value)) return null
  const number = Number(value.replace(/,/g, ''))
  return Number.isFinite(number) && (signed || number >= 0) ? number : null
}

export function parseAccountCell(text: string, signed = false, shape?: { digits: number; minus: boolean }) {
  const value = text.normalize('NFKC').trim().replace(/−/g, '-').replace(/\s/g, '')
  // 同花顺当日盈亏右侧有百分比，必须能分离出完整的两位小数金额。
  const match = /^([+-]?[\d,]+\.\d{2})([+-]?\d+\.\d+%)?$/.exec(value)
  if (!match || (match[2] && (!signed || match[1].startsWith('-') !== match[2].startsWith('-')))) return null
  if (shape && (shape.digits !== match[1].replace(/\D/g, '').length || shape.minus !== match[1].startsWith('-'))) return null
  return parseAmount(match[1], signed)
}

export function holdingMismatch(market: number | null, quote: number | null, shares: number | null) {
  if (market === null || shares === null) return false
  if ((market === 0) !== (shares === 0)) return true
  if (quote === null) return false
  return Math.round((shares * quote + Number.EPSILON * shares * quote) * 100) !== Math.round(market * 100)
}

export function estimateHoldingQuantity(marketValue: number | null, currentPrice: number | null) {
  if (marketValue == null || marketValue <= 0 || currentPrice == null || currentPrice <= 0) return null
  const shares = Math.round(marketValue / currentPrice)
  return shares > 0 && shares <= 2_000_000_000 && !holdingMismatch(marketValue, currentPrice, shares) ? shares : null
}
