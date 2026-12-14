import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import ts from 'typescript'

const source = await readFile(new URL('../src/utils/latestLoader.ts', import.meta.url), 'utf8')
const { outputText } = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.ESNext } })
const { createLatestLoader } = await import('data:text/javascript;base64,' + Buffer.from(outputText).toString('base64'))

const fillSource = await readFile(new URL('../src/utils/tradeScreenshot.ts', import.meta.url), 'utf8')
const fillJs = ts.transpileModule(fillSource, {compilerOptions:{target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.ESNext}})
const {parseTradeTime,amountMatches,tradeCenters} = await import(
  'data:text/javascript;base64,' + Buffer.from(fillJs.outputText).toString('base64'))

test('fill timestamps retain seconds and require a complete date', () => {
  assert.equal(parseTradeTime('20260105 09:43:07'), '2026-01-05T09:43:07')
  assert.equal(parseTradeTime('20260105094307'), '2026-01-05T09:43:07')
  for (const input of ['20260229 09:41:12','09:42:12','20260105 09:30','20260105 09:61:11']) {
    assert.equal(parseTradeTime(input),'')
  }
  assert.equal(amountMatches(12.345,200,2469), true)
  assert.equal(amountMatches(12.345,200,2469.01), false)
  assert.equal(amountMatches(12.345,0,0), false)
})

test('locate broker rows from colored price and quantity cells without scanning neutral text', () => {
  const pixels = new Uint8ClampedArray(400*320*4)
  for (let y=23;y<37;y++) for (let x=140;x<290;x++) pixels[(y*400+x)*4]=222
  for (let y=123;y<137;y++) for (let x=140;x<290;x++) pixels[(y*400+x)*4+2]=155
  assert.deepEqual(tradeCenters(pixels,400,320), [29.5/400,129.5/400])
})

const numbers = await readFile(new URL('../src/utils/holdingScreenshotQuantity.ts', import.meta.url), 'utf8')
const js = ts.transpileModule(numbers, {compilerOptions: {target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.ESNext}})
const { parseAmount, parseAccountCell, holdingMismatch, estimateHoldingQuantity } = await import(
  'data:text/javascript;base64,' + Buffer.from(js.outputText).toString('base64'))

test('broker account fields preserve negative signs, exclude percentages and reject malformed OCR', () => {
  assert.equal(parseAccountCell(' 12,000.50\n'), 12000.50)
  assert.equal(parseAccountCell('−125.30 -1.23%', true), -125.30)
  assert.equal(parseAccountCell('500.24 3.22%', true), 500.24)
  assert.equal(parseAccountCell('500.24 -3.22%', true), null)
  assert.equal(parseAccountCell('125.3'), null)
  assert.equal(parseAccountCell('1,2,3.50'), null)
  assert.equal(parseAmount('-500'), null)
  assert.equal(parseAmount('－500', true), -500)
})

test('market value and quote must support the displayed whole share count', () => {
  assert.equal(estimateHoldingQuantity(14770, 10.55), 1400)
  assert.equal(estimateHoldingQuantity(14770.01, 10.55), null)
  assert.equal(estimateHoldingQuantity(0, 10.55), null)
  assert.equal(holdingMismatch(14770, 10.55, 140), true)
  assert.equal(holdingMismatch(0, null, 100), true)
  assert.equal(holdingMismatch(null, 10.55, 140), false)
  assert.equal(holdingMismatch(1.01, 1.005, 1), false)
})

test('independent glyph counts reject inserted digits and lost negative signs', () => {
  const shape = { digits: 5, minus: true }
  assert.equal(parseAccountCell('-9524.32', true, shape), null)
  assert.equal(parseAccountCell('524.32', true, shape), null)
  assert.equal(parseAccountCell('-524.32', true, shape), -524.32)
})

function deferred() {
  let resolve, reject
  const promise = new Promise((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}

test('slow previous stock response cannot overwrite the current stock', async () => {
  const previous=deferred(), current=deferred(), shown=[]
  const loader=createLatestLoader({resolve:value=>shown.push(value)})
  const first=loader.load(()=>previous.promise)
  const second=loader.load(()=>current.promise)
  current.resolve('current stock'); await second
  previous.resolve('previous stock'); await first
  assert.deepEqual(shown,['current stock'])
})

test('switching to a cached statement invalidates an older pending network response', async () => {
  const old=deferred(), shown=[], errors=[], busy=[]
  const loader=createLatestLoader({resolve:value=>shown.push(value), reject:error=>errors.push(error), pending:value=>busy.push(value)})
  const first=loader.load(()=>old.promise)
  await loader.load(async()=>'cached cashflow')
  old.resolve('slow income'); await first
  assert.deepEqual(shown,['cached cashflow'])
  assert.deepEqual(errors,[])
  assert.equal(busy.at(-1),false)
})

test('clearing a stock search prevents its pending results from reappearing', async () => {
  const pending=deferred(), shown=[]
  const loader=createLatestLoader({resolve:value=>shown.push(value)})
  const request=loader.load(()=>pending.promise)
  loader.cancel()
  pending.resolve('obsolete candidates'); await request
  assert.deepEqual(shown,[])
})

test('an old failure cannot hide the loading state or show errors for the new request', async () => {
  const old=deferred(), next=deferred(), busy=[], errors=[]
  const loader=createLatestLoader({resolve:()=>{}, reject:error=>errors.push(error), pending:value=>busy.push(value)})
  const first=loader.load(()=>old.promise), second=loader.load(()=>next.promise)
  old.reject(new Error('old failure')); await first
  assert.equal(busy.at(-1),true)
  assert.deepEqual(errors,[])
  next.resolve('new result'); await second
  assert.equal(busy.at(-1),false)
})

test('leaving the page blocks late completions and future fetches', async () => {
  const pending=deferred(), shown=[], busy=[]
  const loader=createLatestLoader({resolve:value=>shown.push(value),pending:value=>busy.push(value)})
  const request=loader.load(()=>pending.promise)
  loader.dispose()
  const before=busy.length
  pending.resolve('late'); await request
  let fetches=0
  await loader.load(async()=>{fetches++;return 'unexpected'})
  assert.deepEqual(shown,[])
  assert.equal(busy.length,before)
  assert.equal(fetches,0)
})

test('a current request failure is visible and stops loading', async () => {
  const failures=[], busy=[]
  const loader=createLatestLoader({resolve:()=>assert.fail('unexpected result'),reject:error=>failures.push(error.message),pending:value=>busy.push(value)})
  await loader.load(async()=>{throw new Error('actual failure')})
  assert.deepEqual(failures,['actual failure'])
  assert.equal(busy.at(-1),false)
})
