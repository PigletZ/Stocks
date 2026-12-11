export function estimateHoldingQuantity(marketValue: number | null, currentPrice: number | null) {
  if (marketValue == null || marketValue <= 0 || currentPrice == null || currentPrice <= 0) return null
  const shares = Math.round(marketValue / currentPrice)
  return shares > 0 && shares <= 2_000_000_000 && Math.abs(marketValue - shares * currentPrice) <= 0.0051 ? shares : null
}
