import type { FeeDetails, Rates } from '../api/client'

export const feeLabels = { estimated:'预估', confirmed:'已确认', pending:'待补', legacy:'历史录入' }

// Convert decimals to integer ratios before rounding each charge to cents.
function ratio(value:number) {
  const [mantissa, exponent] = String(value).split('e')
  const digits = (mantissa.split('.')[1]?.length || 0) - Number(exponent || 0)
  return [BigInt(mantissa.replace('.', '')) * 10n ** BigInt(Math.max(0,-digits)), 10n ** BigInt(Math.max(0,digits))]
}
function round(n:bigint,d:bigint) { return (2n*n+d)/(2n*d) }

export function quoteFee(rates:Rates|null, price:number|null, quantity:number|null, side:string):FeeDetails|null {
  if (!rates || !price || !quantity || price <= 0 || quantity <= 0 || !Number.isFinite(price) ||
    !Number.isSafeInteger(quantity) || !['buy','sell'].includes(side)) return null
  const [p, d] = ratio(price)
  function charge(rate:number) {
    const [r, scale] = ratio(rate)
    return round(p*BigInt(quantity!)*r,d*scale*100n)
  }
  const [m, ms] = ratio(rates.minimum)
  const floor = round(m*100n,ms)
  const raw = charge(side === 'buy' ? rates.buy : rates.sell)
  const commission = raw > floor ? raw : floor
  const transfer = charge(rates.transfer)
  const stamp = side === 'sell' ? charge(rates.stamp) : 0n
  return {rates, commission:Number(commission)/100, transfer:Number(transfer)/100, stamp:Number(stamp)/100,
    total:Number(commission+transfer+stamp)/100}
}

export function feeText(f: FeeDetails) {
  return '佣金 ' + f.commission.toFixed(2) + ' ＋ 过户费 ' + f.transfer.toFixed(2) +
    ' ＋ 印花税 ' + f.stamp.toFixed(2) + ' ＝ ' + f.total.toFixed(2) + ' 元'
}

export function receiptFields(text:string) {
  const input = text.normalize('NFKC').replace(/[ \t]/g,'')
  function single(label:string) {
    const hits = Array.from(input.matchAll(new RegExp('(?:'+label+')[：:¥￥元()“”‘’]*([0-9]{1,8}\\.\\d{2})(?![\\d.])','g')))
    return hits.length === 1 ? hits[0][1] : ''
  }
  return { total:single('费用合计|合计费用|总费用|交易费用合计|手续费合计'),
    commission:single('佣金|交易佣金'),transfer:single('过户费'),stamp:single('印花税|印化税') }
}
