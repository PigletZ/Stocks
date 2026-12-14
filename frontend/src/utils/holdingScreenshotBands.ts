// Normalized bounds for the full-screen 同花顺 CNY A-share layout.
export const accountBands = [
  { key: 'total_assets', start: .02, end: .335, top: .239, bottom: .275 },
  { key: 'daily_pnl', start: .642, end: .974, top: .239, bottom: .275 },
  { key: 'market_value', start: .02, end: .335, top: .318, bottom: .354 },
  { key: 'available_cash', start: .337, end: .64, top: .318, bottom: .354 },
] as const
