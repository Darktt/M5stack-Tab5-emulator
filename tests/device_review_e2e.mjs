// Playwright UI scenarios for test_device_review_e2e.py. No raw request or page dumps.
import { createRequire } from 'node:module'
import { readFileSync } from 'node:fs'
import { setTimeout as delay } from 'node:timers/promises'

const { chromium, firefox, webkit } = createRequire(import.meta.url)('playwright')
const options = JSON.parse(readFileSync(0, 'utf8'))
const { engine, language, link } = options
let step = 'launch'

function markStep(name) {
  step = name
  if (process.env.TAB5_E2E_VERBOSE === '1') console.log(language, link, step)
}

// Only these fixed assertion labels are safe to print on failure.
class ReviewFailure extends Error {}

async function reviewFlow(a, b, short, reload, config, mark) {
  const cpp = config.language === 'cpp'
  const channel = config.link === 'usb' ? 'USB Serial' : 'Wi-Fi'
  const header = ['模擬裝置操作確認', '通道　' + channel, '型號　M5Stack Tab5', '序號　fixture']
  const deploy = [...header, cpp ? '操作　燒錄 Arduino C++ 韌體' : '操作　上傳 MicroPython 程式',
    cpp ? '目標　firmware.bin' : '目標　main.py', '大小　' + config.size + ' 位元組', 'SHA-256　' + config.digest]
  const logs = run => [...header, '操作　讀取序列日誌', cpp ? '語言　Arduino C++' : '語言　MicroPython', '執行編號　' + run]
  const at = (p, id) => p.locator('#' + id)
  const click = (p, id) => at(p, id).click({timeout: 5000})
  function check(ok, reason) { if (!ok) throw new ReviewFailure(reason) }
  async function select(p) {
    await at(p, 'language').selectOption(config.language)
    await at(p, 'link').selectOption(config.link)
    check(!await at(p, 'logs').isEnabled(), 'unexpected log access')
  }
  async function open(p, run) {
    await click(p, run ? 'logs' : 'deploy')
    await p.locator('dialog').waitFor({state:'visible', timeout:5000})
    const lines = run ? logs(run) : deploy
    check((await at(p, 'summary').innerText()) === lines.join('\n'), 'summary mismatch')
    check(await at(p, 'cancel').evaluate(el => el === document.activeElement), 'cancel focus')
    check(!await at(p, 'deploy').isEnabled() && !await at(p, 'logs').isEnabled(), 'not locked')
  }
  async function done(p, text) {
    await p.locator('dialog').waitFor({state:'hidden', timeout:9000})
    await p.getByText(text, {exact:true}).waitFor({state:'visible', timeout:9000})
    check(await at(p, 'deploy').isEnabled(), 'controls not restored')
  }
  const cancelled = '已取消，未執行操作。'
  const deployed = run => '模擬部署完成 · ' + run + '。可另行確認讀取日誌。'
  const read = run => run + ' · 已讀取 3 行日誌，頁面不顯示原文。'
  async function deployOnce(p) {
    await open(p)
    await click(p, 'confirm')
    await done(p, deployed('run-1'))
  }

  mark('narrow summary and Escape')
  await select(a)
  await open(a)
  check(await at(a, 'summary').evaluate(el => {
    const box = el.getBoundingClientRect()
    return window.innerWidth === 320 && box.left >= 0 && box.right <= window.innerWidth &&
      el.scrollWidth <= el.clientWidth && el.scrollHeight <= el.clientHeight
  }), 'summary clipped')
  await at(a, 'cancel').press('Escape')
  await done(a, cancelled)
  for (const id of ['cancel', 'dismiss']) {
    mark(id)
    await open(a)
    await click(a, id)
    await done(a, cancelled)
    check(!await at(a, 'logs').isEnabled(), 'cancelled deployment')
  }

  mark('keyboard confirmation')
  await open(a)
  await at(a, 'cancel').press('Tab')
  check(await at(a, 'confirm').evaluate(el => el === document.activeElement), 'Tab focus')
  await at(a, 'confirm').press('Enter')
  await done(a, deployed('run-1'))
  mark('independent log approval')
  await open(a, 'run-1')
  await click(a, 'cancel')
  await done(a, cancelled)
  await open(a, 'run-1')
  await click(a, 'confirm')
  await done(a, read('run-1'))

  mark('two tabs and duplicate confirmation')
  await select(b)
  await deployOnce(b)
  await open(b, 'run-1')
  await open(a)
  await click(a, 'cancel')
  await done(a, cancelled)
  check(await b.locator('dialog').isVisible(), 'other dialog closed')
  await open(a)
  await at(a, 'confirm').dblclick()
  await done(a, deployed('run-2'))
  await click(b, 'confirm')
  await done(b, read('run-1'))
  await open(a, 'run-2')
  await click(a, 'confirm')
  await done(a, read('run-2'))

  mark('reload with pending prompt')
  await open(a)
  await reload()
  check(!await a.locator('dialog').isVisible() && !await at(a, 'logs').isEnabled(), 'stale page')
  await select(a)
  await deployOnce(a)

  mark('log timeout and same-run recovery')
  await select(short)
  await deployOnce(short)
  await open(short, 'run-1')
  await done(short, '提示已逾時，請重新確認。')
  await open(short, 'run-1')
  await click(short, 'confirm')
  await done(short, read('run-1'))
}

// Sanitized diagnostics only. Browser errors can contain paths and environment data.
function launchReason(error) {
  if (/executable doesn't exist|ENOENT/i.test(error.message)) return 'missing browser executable'
  if (/MachPortRendezvousServer.*Permission denied/i.test(error.message)) {
    return 'macOS Mach port denied. Use python3 -B tests/run_browser_e2e.py --build with local Docker'
  }
  if (/denied|not permitted|EACCES/i.test(error.message)) return 'browser launch permission denied'
  if (error.name === 'TimeoutError') return 'timeout'
  if (/closed|exited|crash|SIG[A-Z]+/.test(error.message)) return 'browser exited during launch'
  return 'failed'
}

async function startBrowser() {
  const launch = { headless: true, timeout: 20000 }
  // The Linux test image provides its own native Chromium (including on ARM64).
  if (engine === 'chromium' && process.env.TAB5_CHROMIUM_PATH) {
    launch.executablePath = process.env.TAB5_CHROMIUM_PATH
  }
  const driver = { chromium, firefox, webkit }[engine]
  try {
    return await driver.launch(launch)
  } catch (error) {
    // Retry only the Linux system Chromium launch, before creating a context or touching the app.
    const reason = launchReason(error)
    if (process.platform !== 'linux' || !launch.executablePath ||
        !['failed', 'browser exited during launch', 'timeout'].includes(reason)) throw error
    console.warn(engine, language, link, 'launch', reason, 'retrying once')
    await delay(500)
    return driver.launch(launch)
  }
}

async function main() {
  const browser = await startBrowser()
  try {
    console.log(engine, browser.version(), language, link)
    markStep('load')
    const context = await browser.newContext({viewport:{width:320, height:640}})
    try {
      context.setDefaultTimeout(8000)
      const a = await context.newPage()
      const b = await context.newPage()
      const short = await context.newPage()
      await a.goto(options.url)
      await b.goto(options.url)
      await short.goto(options.shortUrl)
      await reviewFlow(a, b, short, () => a.reload(), options, markStep)
    } finally {
      await context.close()
    }
  } finally {
    await browser.close()
  }
}

main().catch(error => {
  // Browser exceptions can contain document text, paths and network details.
  let reason = error.name === 'TimeoutError' ? 'timeout' : 'failed'
  if (error instanceof ReviewFailure) reason = error.message
  else if (step === 'launch') reason = launchReason(error)
  console.error(engine, language, link, step, reason)
  process.exitCode = 1
})
