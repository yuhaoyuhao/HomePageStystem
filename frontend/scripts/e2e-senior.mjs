#!/usr/bin/env node
/**
 * 适老流程真实浏览器回归。
 *
 * 这是一个独立的、无外部依赖的 CDP 流程。它只使用 E2E_BASE 指向的 API，
 * 在自己的临时库里造一间房、两个合同和读数链，不读取演示库或业务库。
 * 页面上的成功提示不足以证明写入成功，所以每次关键操作都用 API 重新核对。
 */
import { spawn } from 'node:child_process'
import { existsSync, mkdirSync, rmSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { tmpdir } from 'node:os'

const args = process.argv.slice(2)
const flag = (name, fallback) => {
  const index = args.indexOf(`--${name}`)
  if (index < 0) return fallback
  const value = args[index + 1]
  args.splice(index, 2)
  return value
}
const BASE = flag('base', process.env.E2E_BASE || 'http://127.0.0.1:5190').replace(/\/$/, '')
const WIDTH = Number(flag('width', '390'))
const HEIGHT = Number(flag('height', '1000'))
const PASSWORD = process.env.E2E_ADMIN_PASSWORD || 'Init#E2E2026'
const NEXT_PASSWORD = process.env.E2E_ADMIN_NEXT_PASSWORD || `${PASSWORD}Changed`
const OUT = process.env.E2E_OUT ? resolve(process.env.E2E_OUT) : null

if (process.env.E2E_ALLOW_ISOLATED !== '1' || !/test/i.test(process.env.E2E_DB_NAME || '')) {
  throw new Error('拒绝运行：必须设置 E2E_ALLOW_ISOLATED=1 且 E2E_DB_NAME 必须包含 test')
}
if (!/:5190(?:\/|$)/.test(BASE)) throw new Error('拒绝运行：E2E_BASE 必须指向隔离浏览器端口 5190')

const sleep = (ms) => new Promise((resolvePromise) => setTimeout(resolvePromise, ms))
const pad = (value) => String(value).padStart(2, '0')
const dateText = (date) => `${date.getUTCFullYear()}-${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())}`
const monthText = (date) => `${date.getUTCFullYear()}-${pad(date.getUTCMonth() + 1)}`
const businessToday = () => {
  const parts = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date())
  const value = Object.fromEntries(parts.filter((part) => part.type !== 'literal').map((part) => [part.type, Number(part.value)]))
  return { year: value.year, month: value.month, day: value.day }
}
const monthStart = (offset = 0) => {
  const today = businessToday()
  return new Date(Date.UTC(today.year, today.month - 1 + offset, 1))
}
const monthEnd = (month) => new Date(Date.UTC(month.getUTCFullYear(), month.getUTCMonth() + 1, 0))
const addDays = (date, days) => new Date(date.getTime() + days * 86400000)
const businessDate = () => {
  const today = businessToday()
  return new Date(Date.UTC(today.year, today.month - 1, today.day))
}
const strictNumber = (value, label) => {
  if (value === null || value === undefined || value === '') throw new Error(`${label} 缺失`)
  const number = Number(value)
  if (!Number.isFinite(number)) throw new Error(`${label} 不是有限数字：${String(value)}`)
  return number
}
const assertMoney = (actual, expected, label) => {
  const actualNumber = strictNumber(actual, label)
  const expectedNumber = strictNumber(expected, `${label}期望值`)
  if (Math.abs(actualNumber - expectedNumber) > 0.001) throw new Error(`${label}错误：${actualNumber}，期望 ${expectedNumber}`)
}

function findChrome() {
  if (process.env.CHROME_PATH && existsSync(process.env.CHROME_PATH)) return process.env.CHROME_PATH
  const candidates = [
    '/usr/bin/google-chrome', '/usr/bin/google-chrome-stable', '/usr/bin/chromium',
    '/usr/bin/chromium-browser', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  ]
  const found = candidates.find((candidate) => existsSync(candidate))
  if (!found) throw new Error('找不到 Chrome/Chromium，请设置 CHROME_PATH')
  return found
}

class CDP {
  constructor(socket) {
    this.socket = socket
    this.nextId = 0
    this.pending = new Map()
    socket.addEventListener('message', (event) => {
      const message = JSON.parse(event.data)
      const pending = this.pending.get(message.id)
      if (!pending) return
      this.pending.delete(message.id)
      message.error ? pending.reject(new Error(message.error.message)) : pending.resolve(message.result)
    })
    this.timeoutMs = Number(process.env.E2E_CDP_TIMEOUT_MS || 15000)
  }

  send(method, params = {}, sessionId) {
    const id = ++this.nextId
    const payload = { id, method, params }
    if (sessionId) payload.sessionId = sessionId
    this.socket.send(JSON.stringify(payload))
    return new Promise((resolvePromise, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id)
        reject(new Error(`CDP 请求超时：${method}`))
      }, this.timeoutMs)
      this.pending.set(id, {
        resolve: (value) => { clearTimeout(timer); resolvePromise(value) },
        reject: (error) => { clearTimeout(timer); reject(error) },
      })
    })
  }
}

async function startChrome() {
  const profile = join(tmpdir(), `rental-e2e-${Date.now()}`)
  const chrome = spawn(findChrome(), [
    '--headless=new', '--disable-gpu', '--hide-scrollbars', '--no-first-run', '--no-sandbox',
    '--remote-debugging-port=0', `--user-data-dir=${profile}`, 'about:blank',
  ], { stdio: ['ignore', 'pipe', 'pipe'] })
  const endpoint = await new Promise((resolvePromise, reject) => {
    const timer = setTimeout(() => reject(new Error('Chrome 启动超时')), 20000)
    const read = (chunk) => {
      const match = String(chunk).match(/DevTools listening on (ws:\/\/\S+)/)
      if (match) { clearTimeout(timer); resolvePromise(match[1]) }
    }
    chrome.stderr.on('data', read)
    chrome.stdout.on('data', read)
    chrome.on('exit', (code) => { clearTimeout(timer); reject(new Error(`Chrome 退出，code=${code}`)) })
  })
  const socket = new WebSocket(endpoint)
  await new Promise((resolvePromise, reject) => { socket.addEventListener('open', resolvePromise); socket.addEventListener('error', reject) })
  const cdp = new CDP(socket)
  const { targetId } = await cdp.send('Target.createTarget', { url: 'about:blank' })
  const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true })
  return { chrome, profile, socket, cdp, sessionId }
}

async function main() {
  mkdirSync(OUT || resolve('.e2e-artifacts'), { recursive: true })
  const browser = await startChrome()
  const { cdp, sessionId } = browser
  const call = (method, params = {}) => cdp.send(method, params, sessionId)
  await call('Page.enable')
  await call('Runtime.enable')
  await call('Emulation.setFocusEmulationEnabled', { enabled: true })
  await call('Emulation.setDeviceMetricsOverride', { width: WIDTH, height: HEIGHT, deviceScaleFactor: 1, mobile: WIDTH < 600 })
  const evaluate = async (expression) => {
    const result = await call('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || '浏览器脚本执行失败')
    return result.result?.value
  }
  const failOnPageError = async () => {
    const error = await evaluate(`(() => {
      const body = document.body?.innerText || ''
      const node = document.querySelector('.load-state[role="alert"], [data-test="server-error"], .error-page')
      return node?.innerText || (/服务器内部错误|页面加载失败/.test(body) ? body.slice(0, 300) : '')
    })()`)
    if (error) throw new Error(`页面显示错误：${error}`)
  }
  const waitFor = async (expression, label) => {
    for (let index = 0; index < 80; index += 1) {
      await failOnPageError()
      if (await evaluate(expression)) return
      await sleep(150)
    }
    const diagnostic = await evaluate(`(document.body?.innerText || '').slice(0, 1200)`)
    throw new Error(`等待超时：${label}\n页面内容：${diagnostic}`)
  }
  const navigate = async (path) => {
    await call('Page.navigate', { url: `${BASE}${path}` })
    await sleep(1200)
    await failOnPageError()
  }
  const clickText = async (label) => {
    const clicked = await evaluate(`(() => {
      const el = [...document.querySelectorAll('button')].find((candidate) => candidate.textContent.trim() === ${JSON.stringify(label)} && candidate.offsetParent !== null)
      if (!el || el.disabled) return false
      el.click()
      return true
    })()`)
    if (!clicked) throw new Error(`找不到可点击按钮：${label}`)
    await sleep(250)
  }
  const api = async (path, method = 'GET', body) => evaluate(`fetch('/api/v1${path}', {
    method: ${JSON.stringify(method)},
    headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + localStorage.getItem('token') },
    ${body === undefined ? '' : `body: JSON.stringify(${JSON.stringify(body)}),`}
  }).then(async (response) => {
    const payload = await response.json().catch(() => ({}))
    if (!response.ok || payload.code !== 0) throw Error(payload.message || ('HTTP ' + response.status))
    return payload.data
  })`)
  const screenshot = async (name) => {
    if (!OUT) return
    const shot = await call('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true })
    writeFileSync(join(resolve(OUT), name), Buffer.from(shot.data, 'base64'))
  }

  try {
    await navigate('/login')
    await evaluate(`fetch('/api/v1/auth/login', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: 'admin', password: ${JSON.stringify(PASSWORD)} })
    }).then(async (response) => {
      const payload = await response.json()
      if (!response.ok || payload.code !== 0) throw Error(payload.message || ('HTTP ' + response.status))
      const user = payload.data
      localStorage.setItem('token', user.access_token)
      localStorage.setItem('refresh_token', user.refresh_token)
      localStorage.setItem('user', JSON.stringify(user.user))
      if (user.user.must_change_password) {
        const changed = await fetch('/api/v1/auth/password', {
          method: 'PUT', headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + user.access_token },
          body: JSON.stringify({ old_password: ${JSON.stringify(PASSWORD)}, new_password: ${JSON.stringify(NEXT_PASSWORD)} }),
        }).then(async (response) => {
          const result = await response.json()
          if (!response.ok || result.code !== 0) throw Error(result.message || ('HTTP ' + response.status))
          return result.data
        })
        localStorage.setItem('token', changed.access_token)
        localStorage.setItem('refresh_token', changed.refresh_token)
        user.user.must_change_password = false
        localStorage.setItem('user', JSON.stringify(user.user))
      }
      localStorage.setItem('simple-home', 'true')
      localStorage.setItem('font', 'max')
    })`)

    const current = monthStart(0)
    const previous = monthStart(-1)
    const twoMonthsAgo = monthStart(-2)
    const oldStart = monthStart(-4)
    const oldEnd = addDays(monthStart(-3), -1)
    const currentStart = twoMonthsAgo
    const currentPeriod = monthText(current)
    const previousPeriod = monthText(previous)
    const oldPeriod = monthText(twoMonthsAgo)
    const oldTenant = await api('/tenants', 'POST', { name: `E2E历史租客-${Date.now()}`, phone: '13900000001' })
    const tenant = await api('/tenants', 'POST', { name: `E2E当前租客-${Date.now()}`, phone: '13900000002' })
    const secondTenant = await api('/tenants', 'POST', { name: `E2E下一户-${Date.now()}`, phone: '13900000003' })
    const court = await api('/courtyards', 'POST', { name: `E2E院落-${Date.now()}`, address: 'CI隔离库', electric_price: 1 })
    const suffix = Date.now()
    const room = await api('/rooms', 'POST', { courtyard_id: court.id, room_no: `E2E-101-${suffix}`, rent_price: 500 })
    const oldLease = await api('/leases', 'POST', {
      room_id: room.id, tenant_id: oldTenant.id, start_date: dateText(oldStart), end_date: dateText(oldEnd),
      rent_price: 500, deposit: 0, electric_deposit: 0,
    })
    await api('/bills', 'POST', { lease_id: oldLease.id, type: 'other', period: oldPeriod, amount_due: '777.00', due_date: dateText(oldEnd) })
    await api(`/leases/${oldLease.id}/checkout`, 'POST', { checkout_date: dateText(oldEnd) })
    const lease = await api('/leases', 'POST', {
      room_id: room.id, tenant_id: tenant.id, start_date: dateText(currentStart), end_date: dateText(addDays(currentStart, 400)),
      rent_price: 500, deposit: 5000, electric_deposit: 0, initial_electric_reading: 100, adults: 2,
    })
    const secondRoom = await api('/rooms', 'POST', { courtyard_id: court.id, room_no: `E2E-102-${suffix}`, rent_price: 500 })
    const secondLease = await api('/leases', 'POST', {
      room_id: secondRoom.id, tenant_id: secondTenant.id, start_date: dateText(currentStart), end_date: dateText(addDays(currentStart, 400)),
      rent_price: 500, deposit: 0, electric_deposit: 0, initial_electric_reading: 50,
    })
    await api('/meter-readings/batch', 'POST', { period: oldPeriod, items: [{ room_id: room.id, lease_id: lease.id, meter_type: 'electric', reading: 200, reading_date: dateText(monthEnd(twoMonthsAgo)) }] })
    await api('/meter-readings/batch', 'POST', { period: previousPeriod, items: [{ room_id: room.id, lease_id: lease.id, meter_type: 'electric', reading: 300, reading_date: dateText(monthEnd(previous)) }] })
    await api('/meter-readings/batch', 'POST', { period: oldPeriod, items: [{ room_id: secondRoom.id, lease_id: secondLease.id, meter_type: 'electric', reading: 100, reading_date: dateText(monthEnd(twoMonthsAgo)) }] })
    await api('/meter-readings/batch', 'POST', { period: previousPeriod, items: [{ room_id: secondRoom.id, lease_id: secondLease.id, meter_type: 'electric', reading: 150, reading_date: dateText(monthEnd(previous)) }] })

    await navigate(`/meters?period=${currentPeriod}&courtyard_id=${court.id}`)
    await waitFor(`!!document.querySelector('.guided-card input[aria-label*="本次度读数"]')`, '逐户抄表卡片')
    const input = async (value, roomNo = room.room_no) => {
      await evaluate(`(() => {
        const el = document.querySelector('.guided-card input[aria-label*=${JSON.stringify(roomNo)}][aria-label*="本次度读数"]')
        if (!el) throw Error('读数输入框不存在')
        el.focus()
        el.select()
      })()`)
      for (const character of String(value)) {
        const code = `Digit${character}`
        const keyCode = 48 + Number(character)
        await call('Input.dispatchKeyEvent', { type: 'keyDown', key: character, code, text: character, unmodifiedText: character, windowsVirtualKeyCode: keyCode, nativeVirtualKeyCode: keyCode })
        await call('Input.dispatchKeyEvent', { type: 'keyUp', key: character, code, windowsVirtualKeyCode: keyCode, nativeVirtualKeyCode: keyCode })
      }
      await call('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 })
      await call('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 })
      await sleep(300)
    }
    await input(299)
    await clickText('保存并下一户')
    await waitFor(`document.body.innerText.includes('低于上次读数')`, '低于上次读数提示')
    if (!(await evaluate(`document.querySelector('.guided-card')?.innerText.includes(${JSON.stringify(room.room_no)})`))) throw Error('失败保存错误地前进到了下一户')
    let sheet = await api(`/meter-readings/sheet?period=${currentPeriod}`)
    const row = sheet.find((item) => item.lease_id === lease.id)
    if (!row || row.electric.reading !== null) throw Error('低于上次读数被错误保存')
    console.log('PASS 低读数拒存')
    await input(700)
    await waitFor(`document.querySelector('.guided-alert.warning')?.textContent.includes(${JSON.stringify(previousPeriod)})`, '异常用量提示')
    await clickText('保存并下一户')
    await waitFor(`document.querySelector('.guided-card')?.innerText.includes(${JSON.stringify(secondRoom.room_no)})`, '保存成功进入下一户')
    sheet = await api(`/meter-readings/sheet?period=${currentPeriod}`)
    if (sheet.find((item) => item.lease_id === lease.id)?.electric.reading !== 700) throw Error('有效读数没有保存')
    await api('/bills/generate', 'POST', { period: currentPeriod })
    const bills = await api(`/bills?lease_id=${lease.id}&page_size=100`)
    const deposit = bills.items.find((bill) => bill.type === 'deposit')
    if (!deposit) throw Error('押金账单不存在')
    await api(`/bills/${deposit.id}/pay`, 'POST', { amount: 5000, pay_method: 'cash', idempotency_key: `e2e-${Date.now()}` })
    console.log('PASS 异常用量提示可核对后保存')

    const currentBills = await api(`/bills?lease_id=${lease.id}&page_size=100`)
    const oldBills = await api(`/bills?lease_id=${oldLease.id}&page_size=100`)
    const remainingOf = (items) => items.items
      .filter((bill) => bill.status !== 'voided' && !bill.is_refund && bill.counts_as_income)
      .reduce((sum, bill) => sum + Math.max(strictNumber(bill.amount_due, '账单应收') - strictNumber(bill.amount_received, '账单已收'), 0), 0)
    const expectedCurrentRemaining = remainingOf(currentBills)
    const expectedOldRemaining = remainingOf(oldBills)
    if (expectedOldRemaining <= 0 || expectedCurrentRemaining <= 0) throw Error(`E2E 账单准备失败：old=${expectedOldRemaining} current=${expectedCurrentRemaining}`)
    const roomDetail = await api(`/rooms/${room.id}/detail`)
    const accountSummary = roomDetail.room.current_lease.account_summary
    assertMoney(accountSummary.current_remaining_total, expectedCurrentRemaining, '当前合同未交汇总')
    assertMoney(accountSummary.remaining_total, expectedCurrentRemaining, '当前户各账期未交汇总')

    await navigate(`/rooms/${room.id}`)
    await waitFor(`!!document.querySelector('[data-test="account-summary"]')`, '本户明白账')
    const currentOutstanding = await evaluate(`(() => [...document.querySelectorAll('.account-lines .account-line')].find((el) => el.firstElementChild?.textContent.includes('各账期合计未交'))?.innerText || '')()`)
    const expectedText = `¥${expectedCurrentRemaining.toFixed(2)}`
    if (!currentOutstanding.includes(expectedText) || /777/.test(currentOutstanding)) throw Error(`明白账金额错误：${currentOutstanding}，期望 ${expectedText}`)
    await clickText('查看费用明细')
    await waitFor(`location.pathname === '/bills' && new URLSearchParams(location.search).get('lease_id') === '${lease.id}'`, '当前合同账单筛选')
    console.log('PASS 明白账只显示当前合同')

    await call('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false })
    const water = await api('/water-charges/batch', 'POST', { period: currentPeriod, items: [{ lease_id: lease.id, amount: 7.5 }] })
    if (water.saved.length !== 1) throw Error('未能录入手工水费')
    await navigate(`/leases/${lease.id}`)
    await call('Network.enable')
    await call('Network.setBlockedURLs', { urls: ['*/api/v1/water-charges?*'] })
    await clickText('办理退租')
    await waitFor(`!!document.querySelector('[data-test="settlement-formula"]')`, '退租结算公式')
    if (!(await evaluate(`document.body.innerText.includes('确认后会开押金退还单')`))) throw Error('退租预览缺少实际退款提示')
    const checkoutDate = dateText(businessDate())
    const checkoutPreview = await api(`/leases/${lease.id}/checkout?dry_run=true`, 'POST', { checkout_date: checkoutDate })
    const expectedRefund = strictNumber(checkoutPreview.refund, '预览应退金额')
    await clickText('确认退租结算')
    await waitFor(`document.body.innerText.includes('退租结算完成')`, '退租结果')
    if (!(await evaluate(`document.querySelector('[data-test="refund-status"]')?.textContent.includes('实际退款还需')`))) throw Error('退租结果缺少实际退款待办')
    const finalLease = await api(`/leases/${lease.id}`)
    const finalRoom = await api(`/rooms/${room.id}/detail`)
    const finalBills = await api(`/bills?lease_id=${lease.id}&page_size=100`)
    const refundBills = finalBills.items.filter((bill) => bill.type === 'deposit_refund')
    if (finalLease.status !== 'terminated') throw Error(`退租后合同状态错误：${finalLease.status}`)
    if (finalLease.checkout_date !== checkoutDate) throw Error(`退租日期错误：${finalLease.checkout_date}，期望 ${checkoutDate}`)
    if (finalRoom.room.status !== 'vacant') throw Error(`退租后房态错误：${finalRoom.room.status}`)
    if (refundBills.length !== 1 || refundBills[0].status !== 'unpaid') {
      throw Error(`退租后押金退还单错误：${JSON.stringify(refundBills)}`)
    }
    assertMoney(refundBills[0].amount_due, expectedRefund, '退租押金退还单金额')
    assertMoney(refundBills[0].amount_received, 0, '退租押金退还单已收金额')
    await screenshot('senior-checkout.png')
    console.log('PASS 退租预览与结果保留实际退款待办')
    await call('Network.setBlockedURLs', { urls: [] })
    const recorded = await api(`/water-charges?lease_id=${lease.id}&period=${currentPeriod}`)
    assertMoney(recorded[0]?.amount, 7.5, '水费查询失败后保留手工金额')
    console.log('PASS 水费查询失败时退租仍保留已录的 7.50 元')

    const secondBills = await api(`/bills?lease_id=${secondLease.id}&period=${currentPeriod}`)
    const rent = secondBills.items.find(bill => bill.type === 'rent')
    await api(`/bills/${rent.id}/pay`, 'POST', { amount: 300, pay_method: 'cash', idempotency_key: `receipt-${suffix}` })
    const receipt = await api(`/bills/${rent.id}/receipt`, 'POST', {})
    await api(`/receipts/${receipt.code}/revoke`, 'POST', {})
    await navigate(`/bills?lease_id=${secondLease.id}&period=${currentPeriod}`)
    await clickText('收据')
    await waitFor(`document.body.innerText.includes('重签收据')`, '重签入口')
    await clickText('重签收据')
    await waitFor(`!!document.querySelector('input[aria-label="收据链接"]')`, '重签链接')
    const links = await api(`/bills/${rent.id}/receipts`)
    if (links.length !== 2 || !links[0].active || links[1].active || links[0].code === receipt.code) throw Error('重签状态错误')
    console.log('PASS 整单收据已撤销，重新打开账单可重签')

    await clickText('完成')
    await clickText('收款')
    await waitFor(`document.body.innerText.includes('确认收款')`, '登记收款')
    await clickText('确认收款')
    if (await evaluate(`!!document.querySelector('[data-test="review-confirm"]')`)) await clickText('核对无误，确认收款')
    if (await evaluate(`document.body.innerText.includes('仍然收齐')`)) await clickText('仍然收齐')
    await waitFor(`!!document.querySelector('[data-test="undo-payment"]')`, '刚签发的单笔收据')
    const single = (await api(`/bills/${rent.id}/receipts`)).find(link => link.payment_id && link.active)
    if (!single) throw Error('收款后没有签发单笔收据')
    // 模拟旧版第二次请求无法送达，退款事务本身须作废对应的单笔链接。
    await call('Network.setBlockedURLs', { urls: ['*/api/v1/receipts/*/revoke'] })
    await clickText('收错了，撤销这笔收款')
    await clickText('撤销这笔')
    await waitFor(`document.body.innerText.includes('已撤销这笔收款')`, '撤销收款结果')
    await call('Network.setBlockedURLs', { urls: [] })
    const afterUndo = await api(`/bills/${rent.id}`)
    assertMoney(afterUndo.amount_received, 300, '撤销后保留首笔收款')
    const history = await api(`/bills/${rent.id}/receipts`)
    if (history.find(link => link.code === single.code)?.active !== false || !history.find(link => link.code === links[0].code)?.active) {
      throw Error('撤销收款未准确作废对应的单笔收据')
    }
    console.log('PASS 无需第二次请求即可撤销收款和单笔收据，保留整单收据')

    const booked = await api('/rooms', 'POST', { courtyard_id: court.id, room_no: `E2E-103-${suffix}`, rent_price: 500 })
    const signPending = (offset) => api('/leases', 'POST', {
      room_id: booked.id, tenant_id: oldTenant.id, start_date: dateText(monthStart(offset)), end_date: dateText(monthEnd(monthStart(offset))),
      rent_price: 500, deposit: 0, electric_deposit: 0,
    })
    await signPending(1)
    const child = await signPending(2)
    await navigate(`/leases/${child.id}`)
    await clickText('取消合同')
    await clickText('确认取消合同')
    await waitFor(`document.body.innerText.includes('房间仍有预订')`, '取消后的真实房态')
    const bookedDetail = await api(`/rooms/${booked.id}/detail`)
    if (bookedDetail.room.status !== 'booked') throw Error('取消后原预订丢失')
    console.log('PASS 取消后一份合同后仍显示预订')
  } finally {
    browser.socket.close()
    browser.chrome.kill()
    await sleep(300)
    rmSync(browser.profile, { recursive: true, force: true })
  }
}

main().catch((error) => {
  console.error(`适老 E2E 失败：${error.stack || error.message}`)
  process.exitCode = 1
})
