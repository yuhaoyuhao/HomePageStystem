#!/usr/bin/env node
/**
 * 前端视觉走查（开发工具，不进 build）。
 *
 * 用真实浏览器逐页量测：横向溢出、文字裁切、渐变残留、焦点环可见性，
 * 并在三种宽度 × 明暗双主题下出图。设计规范里那些「改的时候看不出来、
 * 上线后才会被用户看到」的坑，靠它守。
 *
 * 用法：
 *   npm run walk                          # 默认 16 页 × 1440px × 浅色
 *   npm run walk -- --pages bills,reports --width 390
 *   npm run walk -- --theme dark --fonts default,xl
 *   npm run walk -- --print /receipt/xxx   # 打印视图（media=print）
 *   npm run walk -- --focus                 # 焦点环可见性
 *   npm run walk -- --text-page dashboard --text '.kpi-value'   # 读页面渲染出来的文字
 *
 * 登录用环境变量 WALK_AUTH 传 JSON（{"username":"...","password":"..."}）。
 * 不传则走匿名模式，只能看公开页（如收据）。
 */
import { spawn } from 'node:child_process'
import { mkdirSync, writeFileSync, rmSync, existsSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { resolve, join } from 'node:path'

const args = process.argv.slice(2)
const flag = (n, d) => { const i = args.indexOf('--' + n); if (i === -1) return d; const v = args[i + 1]; args.splice(i, 2); return v }
const has = (n) => { const i = args.indexOf('--' + n); if (i === -1) return false; args.splice(i, 1); return true }

const BASE = flag('base', 'http://127.0.0.1:5175')
const OUT = resolve(flag('out', '.taste-skill/walk'))
const WIDTH = Number(flag('width', '1440'))
const HEIGHT = Number(flag('height', '900'))
const THEME = flag('theme', 'light')
const FONTS = flag('fonts', 'default').split(',')
const PAGES = flag('pages', 'login,dashboard,monthly,board,rooms,room-detail,tenants,leases,lease-create,lease-detail,repairs,meters,bills,reports,system,receipt').split(',')
const PRINT_PATH = flag('print', '')
const FOCUS = has('focus')
const EMPTY = has('empty')
const EMPTY_PAGE = flag('empty-page', 'tenants')
const ERROR = has('error')
const ERROR_PAGE = flag('error-page', 'tenants')
const ERROR_API = flag('error-api', 'tenants')
const LONG = has('longtext')
const LONG_PAGE = flag('long-page', 'bills')
// 定点截图：滚到某个区块并单独拍它。量测给的是数字，这个给的是「长什么样」
const SHOT = flag('shot', '')
const SHOT_PAGE = flag('shot-page', '')
// 定点截图前先点一下：验证「点 A 落到 B」，而不是只看 A 长什么样
const CLICK = flag('click', '')
// 键盘闭环：焦点陷阱、Esc 关闭、焦点归还
const KEYS = has('keys')
// 表单校验态：错误提示可见性、是否被裁、焦点有没有归到出错字段
const VALIDATE = has('validate')
const SIMPLE = has('simple')
// 读页面实际渲染出来的文字：验证「数字怎么显示」这类问题——
// 盒子和截图只能看出大小位置，看不出这个百分比到底写的是 0.00% 还是 <0.01%
const TEXT = flag('text', '')
const TEXT_PAGE = flag('text-page', '')

const ALL_PAGES = ['login', 'dashboard', 'monthly', 'board', 'rooms', 'room-detail', 'tenants', 'leases', 'lease-create', 'lease-detail', 'repairs', 'meters', 'bills', 'reports', 'system', 'receipt']
const ROOM_ID = Number(flag('room-id', '1'))
const LEASE_ID = Number(flag('lease-id', '68'))

// ---------------------------------------------------------------- Chrome
function findChrome() {
  if (process.env.CHROME_PATH) return process.env.CHROME_PATH
  const candidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/usr/bin/google-chrome',
    '/usr/bin/chromium',
  ]
  for (const c of candidates) if (existsSync(c)) return c
  throw new Error('找不到 Chrome。用 CHROME_PATH 环境变量指定可执行文件路径。')
}

async function launchChrome() {
  const dir = join(tmpdir(), 'walk-profile-' + Date.now())
  const chrome = spawn(findChrome(), [
    '--headless=new', '--disable-gpu', '--hide-scrollbars', '--no-first-run',
    '--remote-debugging-port=0', `--user-data-dir=${dir}`, 'about:blank',
  ], { stdio: ['ignore', 'pipe', 'pipe'] })
  const wsUrl = await new Promise((res, rej) => {
    const t = setTimeout(() => rej(new Error('Chrome 启动超时')), 20000)
    chrome.stderr.on('data', (d) => {
      const m = String(d).match(/DevTools listening on (ws:\/\/\S+)/)
      if (m) { clearTimeout(t); res(m[1]) }
    })
    chrome.on('exit', (c) => { clearTimeout(t); rej(new Error('Chrome 退出，code=' + c)) })
  })
  return { chrome, wsUrl, dir }
}

// ---------------------------------------------------------------- 极简 CDP
class CDP {
  constructor(ws) {
    this.ws = ws
    this.id = 0
    this.pending = new Map()
    this.listeners = new Map()
    ws.addEventListener('message', (ev) => {
      const msg = JSON.parse(ev.data)
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve: ok, reject } = this.pending.get(msg.id)
        this.pending.delete(msg.id)
        msg.error ? reject(new Error(msg.error.message)) : ok(msg.result)
      } else if (msg.method) {
        for (const fn of this.listeners.get(msg.method) || []) fn(msg.params)
      }
    })
  }
  send(method, params = {}, sessionId) {
    const id = ++this.id
    const payload = { id, method, params }
    if (sessionId) payload.sessionId = sessionId
    this.ws.send(JSON.stringify(payload))
    return new Promise((ok, reject) => this.pending.set(id, { resolve: ok, reject }))
  }
  on(method, fn) {
    if (!this.listeners.has(method)) this.listeners.set(method, [])
    this.listeners.get(method).push(fn)
  }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

async function main() {
  mkdirSync(OUT, { recursive: true })
  const { chrome, wsUrl, dir } = await launchChrome()
  const ws = new WebSocket(wsUrl)
  await new Promise((ok, rej) => { ws.addEventListener('open', ok); ws.addEventListener('error', rej) })
  const cdp = new CDP(ws)
  const rows = []
  let sessionId = null

  const openPage = async () => {
    const { targetId } = await cdp.send('Target.createTarget', { url: 'about:blank' })
    const att = await cdp.send('Target.attachToTarget', { targetId, flatten: true })
    sessionId = att.sessionId
    await cdp.send('Page.enable', {}, sessionId)
    await cdp.send('Runtime.enable', {}, sessionId)
    await cdp.send('Network.enable', {}, sessionId)
    return sessionId
  }
  const evaluate = async (expression) => {
    const r = await cdp.send('Runtime.evaluate', {
      expression, awaitPromise: true, returnByValue: true,
    }, sessionId)
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || 'evaluate 异常')
    return r.result?.value
  }
  const navigate = async (url) => {
    const loaded = new Promise((ok) => cdp.on('Page.loadEventFired', ok))
    await cdp.send('Page.navigate', { url }, sessionId)
    await Promise.race([loaded, sleep(15000)])
  }
  const screenshot = async (path, full = false, clip = null) => {
    const r = await cdp.send('Page.captureScreenshot', {
      format: 'jpeg', quality: 78, captureBeyondViewport: full,
      ...(clip ? { clip: { ...clip, scale: 1 } } : {}),
    }, sessionId)
    writeFileSync(path, Buffer.from(r.data, 'base64'))
  }
  // 等页面内容真的出来（不是骨架屏），量测之前必须等，否则量的是加载态
  const waitContent = async () => {
    await evaluate(`(() => { const t0 = Date.now(); return new Promise(r => { const tick = () => { const x = (document.body.innerText||'').trim(); if ((x.length > 60 && !/加载中|正在加载/.test(x)) || Date.now()-t0 > 9000) return r(true); setTimeout(tick, 200) }; tick() }) })()`)
    await sleep(700)
  }

  // ---- 键盘：发真实按键事件，不靠合成 event（合成事件走不到浏览器的默认行为）
  const KEYMAP = {
    Tab: { vk: 9, code: 'Tab', text: '\t' },
    Enter: { vk: 13, code: 'Enter', text: '\r' },
    Escape: { vk: 27, code: 'Escape' },
    ArrowDown: { vk: 40, code: 'ArrowDown' },
    ArrowUp: { vk: 38, code: 'ArrowUp' },
    ArrowRight: { vk: 39, code: 'ArrowRight' },
  }
  const pressKey = async (key, opts = {}) => {
    const m = KEYMAP[key]
    const modifiers = opts.meta ? 4 : opts.ctrl ? 2 : 0
    if (!m) { await cdp.send('Input.insertText', { text: key }, sessionId); await sleep(150); return }
    const base = {
      windowsVirtualKeyCode: m.vk, nativeVirtualKeyCode: m.vk,
      code: opts.ctrl ? 'ControlLeft' : opts.meta ? 'MetaLeft' : m.code,
      key: opts.ctrl ? 'Control' : opts.meta ? 'Meta' : key,
      modifiers,
    }
    await cdp.send('Input.dispatchKeyEvent', { type: m.text ? 'keyDown' : 'rawKeyDown', ...base, ...(m.text ? { text: m.text, unmodifiedText: m.text } : {}) }, sessionId)
    await cdp.send('Input.dispatchKeyEvent', { type: 'keyUp', ...base }, sessionId)
    await sleep(160)
  }
  const activeInfo = () => evaluate(`(() => {
    const el = document.activeElement;
    if (!el) return null;
    const cs = getComputedStyle(el);
    return {
      tag: el.tagName.toLowerCase(),
      cls: typeof el.className === 'string' ? el.className.trim().split(/\\s+/).slice(0,2).join('.') : '',
      label: (el.getAttribute('aria-label') || el.innerText || el.getAttribute('placeholder') || '').trim().slice(0, 26),
      role: el.getAttribute('role') || '',
      inOverlay: !!el.closest('[role="dialog"], [role="alertdialog"], .app-drawer, .app-modal'),
      visible: cs.display !== 'none' && cs.visibility !== 'hidden' && (cs.opacity !== '0'),
    };
  })()`)

  try {
    await openPage()
    await cdp.send('Emulation.setDeviceMetricsOverride', {
      width: WIDTH, height: HEIGHT, deviceScaleFactor: 1, mobile: WIDTH < 600,
    }, sessionId)
    // headless 里页面 visibilityState 是 hidden，浏览器会挂起 CSS 动画：
    // 退场动画不推进 → animationend 不来 → 浮层永远卸载不掉。
    // 这不是产品缺陷，是环境缺陷，强制聚焦把它消掉。
    await cdp.send('Emulation.setFocusEmulationEnabled', { enabled: true }, sessionId)

    // 登录：拿 token 写进 localStorage，后续页面直接带登录态
    const creds = process.env.WALK_AUTH
    await navigate(`${BASE}/login`)
    await sleep(800)
    if (creds) {
      const login = await evaluate(`fetch('/api/v1/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(${JSON.stringify(JSON.parse(creds))})}).then(r=>r.json())`)
      if (login.code !== 0) throw new Error('登录失败：' + JSON.stringify(login).slice(0, 200))
      const d = login.data
      await evaluate(`(() => { localStorage.setItem('token', ${JSON.stringify(d.access_token)}); localStorage.setItem('refresh_token', ${JSON.stringify(d.refresh_token)}); localStorage.setItem('user', ${JSON.stringify(JSON.stringify(d.user))}); return true })()`)
      console.log('登录：' + d.user.username + '（' + d.user.role + '）')
    } else {
      await evaluate(`(() => { localStorage.removeItem('token'); localStorage.removeItem('refresh_token'); localStorage.removeItem('user'); return true })()`)
      console.log('匿名模式（只看公开页）')
    }
    if (SIMPLE) await evaluate(`(() => { localStorage.setItem('simple-home', 'true'); localStorage.setItem('font', 'max'); return true })()`)

    // ---- 打印视图（收据要能打印：操作栏要隐藏）
    if (PRINT_PATH) {
      // 真实打印宽度是 A4（96dpi 下约 794px），拿 1440px 的视口去测打印没有意义
      await cdp.send('Emulation.setDeviceMetricsOverride', { width: 794, height: 1123, deviceScaleFactor: 1, mobile: false }, sessionId)
      await navigate(BASE + PRINT_PATH)
      await sleep(2000)
      await cdp.send('Emulation.setEmulatedMedia', { media: 'print' }, sessionId)
      await sleep(600)
      const st = await evaluate(`(() => {
        const vis = (sel) => { const el = document.querySelector(sel); if (!el) return null; const cs = getComputedStyle(el); return cs.display !== 'none' && cs.visibility !== 'hidden' };
        const W = document.documentElement.clientWidth;
        const wide = [];
        for (const el of document.querySelectorAll('body *')) {
          const r = el.getBoundingClientRect();
          if (!r.width || !r.height || r.right <= W + 1) continue;
          const p = el.parentElement;
          if (p && p.getBoundingClientRect().right > W + 1) continue;
          wide.push(el.tagName.toLowerCase() + '.' + (typeof el.className === 'string' ? el.className.trim().split(/\\s+/).slice(0,2).join('.') : '') + ' 右缘' + Math.round(r.right));
        }
        return {
          width: W,
          overflow: document.documentElement.scrollWidth - W,
          toolbarVisible: vis('.receipt-toolbar'),
          buttons: [...document.querySelectorAll('button')].filter(b => getComputedStyle(b).display !== 'none' && getComputedStyle(b).visibility !== 'hidden' && b.offsetParent !== null).map(b => b.innerText.trim()).filter(Boolean),
          paperBg: (document.querySelector('.receipt-page') ? getComputedStyle(document.querySelector('.receipt-page')).backgroundColor : null),
          wide: wide.slice(0, 5),
        }
      })()`)
      await screenshot(join(OUT, 'print-a4.jpg'))
      // 直接导出 PDF：这就是用户点「打印收据」后送进打印机的样子
      const pdf = await cdp.send('Page.printToPDF', {
        printBackground: true, paperWidth: 8.27, paperHeight: 11.69,
        marginTop: 0.4, marginBottom: 0.4, marginLeft: 0.4, marginRight: 0.4,
      }, sessionId)
      writeFileSync(join(OUT, 'print-a4.pdf'), Buffer.from(pdf.data, 'base64'))
      console.log('\n打印视图（A4 794px）：')
      console.log(JSON.stringify(st, null, 1))
      console.log('  PDF：' + join(OUT, 'print-a4.pdf'))
      rows.push({ print: st })
    }

    // ---- 焦点环：Tab 走一圈，看每个可聚焦元素有没有可见焦点样式
    if (FOCUS) {
      await navigate(BASE + '/dashboard')
      await sleep(2000)
      if (THEME === 'dark') { await evaluate(`(() => { document.documentElement.classList.add('dark'); return true })()`); await sleep(400) }
      const focus = await evaluate(`(() => {
        const els = [...document.querySelectorAll('a[href], button, input, select, textarea, [tabindex]:not([tabindex="-1"])')]
          .filter(e => e.offsetParent !== null && !e.disabled);
        // 焦点环与它落在的那块背景的对比度：WCAG 对焦点指示器要求 ≥ 3:1
        const lum = (rgb) => {
          const m = String(rgb).match(/(\\d+(?:\\.\\d+)?)/g);
          if (!m || m.length < 3) return null;
          const c = [0, 1, 2].map(i => { const v = Number(m[i]) / 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); });
          return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
        };
        const bgAt = (x, y) => {
          const hit = document.elementFromPoint(x, y);
          for (let p = hit; p; p = p.parentElement) {
            const c = getComputedStyle(p).backgroundColor;
            if (c && c !== 'rgba(0, 0, 0, 0)' && !/rgba\\(0, 0, 0, 0\\)/.test(c)) return c;
          }
          return getComputedStyle(document.body).backgroundColor;
        };
        const out = [];
        for (const el of els.slice(0, 40)) {
          el.focus();
          const cs = getComputedStyle(el);
          const ring = cs.outlineStyle !== 'none' && parseFloat(cs.outlineWidth) > 0;
          const shadow = cs.boxShadow && cs.boxShadow !== 'none';
          const r = el.getBoundingClientRect();
          // 环画在 outline-offset 之外，取外侧那一点的背景
          const off = parseFloat(cs.outlineOffset || '0') || 0;
          const probeX = Math.min(window.innerWidth - 2, Math.max(2, r.right + off + 1));
          const probeY = Math.min(window.innerHeight - 2, Math.max(2, r.top + r.height / 2));
          const bg = bgAt(probeX, probeY);
          // 焦点指示可能由 outline 和 ring 两部分组成（Nuxt UI 的输入框就是
          // 半透明 outline + 实色 ring）。取其中更强的那一个来判对比度，
          // 只看 outline 会把实色 ring 的控件误判成「看不清」。
          const l2 = lum(bg);
          const contrastOf = (c) => {
            const l1 = lum(c);
            return (l1 && l2) ? (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05) : null;
          };
          const ringColors = String(cs.boxShadow || '').match(/rgba?\([^)]+\)/g) || [];
          const contrasts = [contrastOf(cs.outlineColor), ...ringColors.map(contrastOf)].filter(v => v !== null);
          const contrast = contrasts.length ? Math.max(...contrasts) : null;
          const clipped = [];
          const need = parseFloat(cs.outlineWidth || '0') + off + 2;
          for (let p = el.parentElement; p; p = p.parentElement) {
            const pcs = getComputedStyle(p);
            if (pcs.overflow === 'visible' && pcs.overflowX === 'visible' && pcs.overflowY === 'visible') continue;
            const pr = p.getBoundingClientRect();
            const margin = parseFloat(pcs.overflowClipMargin || '0') || 0;
            const effNeed = Math.max(0, need - margin);
            const tight = (r.left - pr.left < effNeed) || (pr.right - r.right < effNeed) || (r.top - pr.top < effNeed) || (pr.bottom - r.bottom < effNeed);
            if (tight) clipped.push((typeof p.className === 'string' ? p.className.trim().split(/\\s+/).slice(0,2).join('.') : p.tagName) + ' overflow=' + pcs.overflow + ' clip-margin=' + pcs.overflowClipMargin);
          }
          out.push({ text: (el.innerText || el.getAttribute('aria-label') || el.tagName).trim().slice(0, 18), ring, shadow, clipped,
            outline: cs.outlineStyle + ' ' + cs.outlineWidth + ' ' + cs.outlineColor, bg, contrast,
            cls: (typeof el.className === 'string' ? el.className : '') });
        }
        return out;
      })()`)
      const noRing = focus.filter((f) => !f.ring && !f.shadow)
      const clipped = focus.filter((f) => f.clipped.length)
      const lowContrast = focus.filter((f) => f.contrast !== null && f.contrast < 3)
      console.log('\n焦点环：' + focus.length + ' 个可聚焦元素，' + noRing.length + ' 个没有可见焦点样式，' + clipped.length + ' 个可能被祖先裁切，' + lowContrast.length + ' 个对比度不足 3:1')
      noRing.slice(0, 12).forEach((f) => console.log('   无焦点样式：' + f.text))
      clipped.slice(0, 12).forEach((f) => console.log('   可能被裁：' + f.text + ' ← ' + f.clipped.join(' / ')))
      lowContrast.slice(0, 12).forEach((f) => console.log('   对比不足：' + f.text + ' ' + f.outline + ' on ' + f.bg + ' = ' + (f.contrast || 0).toFixed(2) + ':1\n      class: ' + f.cls))
      console.log('   焦点样式示例：' + (focus.find((f) => f.ring)?.outline || ''))
      const cc = focus.filter((f) => f.contrast !== null).map((f) => f.contrast)
      if (cc.length) console.log('   焦点环对比度：最低 ' + Math.min(...cc).toFixed(2) + ':1，中位 ' + cc.sort((a, b) => a - b)[Math.floor(cc.length / 2)].toFixed(2) + ':1')
      // 焦点态截图：数值判定只能说明「可能」，看不看得见要靠眼睛
      // 注意：两次 focus 要分开做 —— 在同一个 evaluate 里连着 focus，最后一个会抢走焦点，两张图就一样了
      const focusOne = (cls) => evaluate(`(() => {
        const el = [...document.querySelectorAll('a[href], button, input, select, textarea, [tabindex]:not([tabindex="-1"])')]
          .filter(e => e.offsetParent !== null && !e.disabled).find(e => e.classList.contains(${JSON.stringify(cls)}));
        if (!el) return false;
        el.focus();
        return document.activeElement === el;
      })()`)
      if (await focusOne('topbar-nav-item')) { await sleep(250); await screenshot(join(OUT, 'focus-nav.jpg')) }
      if (await focusOne('stat-link')) { await sleep(250); await screenshot(join(OUT, 'focus-kpi.jpg')) }
      rows.push({ focus, noRing: noRing.length, clipped: clipped.length })
    }

    // ---- 空态：注入一个必然搜不到���关键词，看列表空时的提示长什么样
    if (EMPTY) {
      await navigate(BASE + '/' + EMPTY_PAGE)
      await sleep(2000)
      const r = await evaluate(`(() => {
        const input = [...document.querySelectorAll('input')].find(i => /搜索|房号|姓名|关键词|租客/i.test(i.getAttribute('placeholder') || i.getAttribute('aria-label') || ''));
        if (!input) return { ok: false, why: '没找到搜索框' };
        const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
        setter.call(input, 'zzz查无此户');
        input.dispatchEvent(new Event('input', { bubbles: true }));
        // 搜索多半是服务端筛选：输入后还要回车（或等 debounce 后点查询）
        input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true }));
        input.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true }));
        input.blur();
        return { ok: true, placeholder: input.getAttribute('placeholder') || input.getAttribute('aria-label') };
      })()`)
      await sleep(1800)
      const st = await evaluate(`(() => {
        const body = document.body.innerText || '';
        const emptyEl = [...document.querySelectorAll('.empty-state, .empty, [class*="empty"], .load-state')].map(e => (e.innerText || '').trim().replace(/\\s+/g, ' ').slice(0, 60)).filter(Boolean);
        return { emptyEl, snippet: body.replace(/\\s+/g, ' ').slice(-260) };
      })()`)
      await screenshot(join(OUT, 'empty-' + EMPTY_PAGE + '.jpg'))
      console.log('\n空态（' + EMPTY_PAGE + '）：' + JSON.stringify(r))
      console.log('  提示元素：' + JSON.stringify(st.emptyEl))
      console.log('  页面尾部：' + st.snippet)
      rows.push({ empty: st })
    }

    // ---- 错误态：拦截一个接口故意返回 500，看页面自己的失败提示长什么样
    if (ERROR) {
      // Fetch 域把匹配的请求暂停下来，我们直接回一个 500。
      // 注意：命中的请求必须 fulfill 或 continue，否则页面会一直等着。
      const onPaused = async (params) => {
        if (params.sessionId && params.sessionId !== sessionId) return
        try {
          await cdp.send('Fetch.fulfillRequest', {
            requestId: params.requestId,
            responseCode: 500,
            responseHeaders: [{ name: 'Content-Type', value: 'application/json' }],
            body: Buffer.from(JSON.stringify({ code: 5000, message: '走查注入的失败' })).toString('base64'),
          }, sessionId)
        } catch { /* 页面已关 */ }
      }
      cdp.on('Fetch.requestPaused', onPaused)
      await cdp.send('Fetch.enable', { patterns: [{ urlPattern: `*/api/v1/${ERROR_API}*`, requestStage: 'Request' }] }, sessionId)
      await navigate(BASE + '/' + ERROR_PAGE)
      await sleep(2500)
      const st = await evaluate(`(() => {
        const body = document.body.innerText || '';
        const failEls = [...document.querySelectorAll('.load-state, .empty-state, [class*="error"], [role="alert"]')]
          .map(e => (e.innerText || '').trim().replace(/\\s+/g, ' ').slice(0, 70)).filter(Boolean);
        const toasts = [...document.querySelectorAll('[role="status"], .app-toast, .notification, [class*="toast"]')]
          .map(e => (e.innerText || '').trim().replace(/\\s+/g, ' ').slice(0, 70)).filter(Boolean);
        return { failEls, toasts, hasRetry: /重试|重新加载|再试/.test(body), snippet: body.replace(/\\s+/g, ' ').slice(-200) };
      })()`)
      await screenshot(join(OUT, 'error-' + ERROR_PAGE + '.jpg'))
      console.log('\n错误态（' + ERROR_PAGE + ' / ' + ERROR_API + ' 注入 500）：')
      console.log('  页面内提示：' + JSON.stringify(st.failEls))
      console.log('  浮层提示：' + JSON.stringify(st.toasts))
      console.log('  有重试入口：' + st.hasRetry)
      rows.push({ error: st })
      await cdp.send('Fetch.disable', {}, sessionId)
    }

    // ---- 长文本：把用户自由文本（租客名、备注、金额）塞成长串，看布局会不会被撑破
    if (LONG) {
      await navigate(BASE + '/' + LONG_PAGE)
      await sleep(1500)
      await evaluate(`(() => { const t0 = Date.now(); return new Promise(r => { const tick = () => { const x = (document.body.innerText||'').trim(); if ((x.length > 60 && !/加载中|正在加载/.test(x)) || Date.now()-t0 > 9000) return r(true); setTimeout(tick, 200) }; tick() }) })()`)
      await sleep(600)
      const r = await evaluate(`(() => {
        const long = '超长自由文本测试'.repeat(10);
        const W = document.documentElement.clientWidth;
        const before = document.documentElement.scrollWidth - W;
        const targets = [...document.querySelectorAll('td, th, .kpi-value, .kpi-label, .status-badge, .app-chip, .num')].slice(0, 60);
        for (const el of targets) {
          const t = document.createTextNode(long);
          el.textContent = '';
          el.appendChild(t);
        }
        void document.body.offsetHeight;
        const after = document.documentElement.scrollWidth - W;
        const tbl = document.querySelector('.business-table');
        const td0 = document.querySelector('.business-table td');
        const over = [];
        for (const el of document.querySelectorAll('body *')) {
          const b = el.getBoundingClientRect();
          if (!b.width || !b.height || b.right <= W + 1) continue;
          const p = el.parentElement;
          if (p && p.getBoundingClientRect().right > W + 1) continue;
          over.push(el.tagName.toLowerCase() + '.' + (typeof el.className === 'string' ? el.className.trim().split(/\\s+/).slice(0,2).join('.') : '') + ' 右缘' + Math.round(b.right));
        }
        return { count: targets.length, before, after, over: over.slice(0, 6),
          tableLayout: tbl ? getComputedStyle(tbl).tableLayout : null,
          tableWidth: tbl ? Math.round(tbl.getBoundingClientRect().width) : null,
          tdClass: td0 ? td0.className : null,
          tdOverflowWrap: td0 ? getComputedStyle(td0).overflowWrap : null,
          tdMaxWidth: td0 ? getComputedStyle(td0).maxWidth : null };
      })()`)
      await screenshot(join(OUT, 'longtext-' + LONG_PAGE + '.jpg'))
      console.log('\n长文本（' + LONG_PAGE + '，塞入 ' + r.count + ' 处）：')
      console.log('  横向溢出：' + r.before + 'px → ' + r.after + 'px')
      console.log('  表格宽 ' + r.tableWidth + 'px（layout=' + r.tableLayout + '） td=' + (r.tdClass || '无') + ' wrap=' + r.tdOverflowWrap + ' max-width=' + r.tdMaxWidth)
      r.over.forEach((o) => console.log('   撑出视口 ' + o))
      rows.push({ longtext: r })
    }

    // ---- 定点截图：滚到某区块单独拍它
    if (SHOT) {
      const list = (SHOT_PAGE ? [SHOT_PAGE] : PAGES).map((p) => ({
        name: p,
        path: p === 'room-detail' ? '/rooms/' + ROOM_ID
          : p === 'lease-detail' ? '/leases/' + LEASE_ID
          : p === 'receipt' ? '/receipt/32a80fd04da97980'
          : '/' + p,
      }))
      console.log('\n定点截图：' + SHOT)
      for (const t of list) {
        await navigate(BASE + t.path)
        await evaluate(`(() => { const el = document.documentElement; el.classList.remove('font-sm','font-xl','font-max'); ${FONTS[0] !== 'default' ? `el.classList.add('font-${FONTS[0]}');` : ''} ${THEME === 'dark' ? "el.classList.add('dark');" : ''} return true })()`)
        await waitContent()
        if (CLICK) {
          const clicked = await evaluate(`(() => {
            const el = document.querySelector(${JSON.stringify(CLICK)});
            if (!el) return false;
            el.click();
            return true;
          })()`)
          await sleep(1200)
          await waitContent()
          const where = await evaluate(`(() => location.pathname + location.search)()`)
          console.log('   点击 ' + CLICK + ' → ' + (clicked ? where : '没找到该元素'))
        }
        const box = await evaluate(`(() => {
          const el = document.querySelector(${JSON.stringify(SHOT)});
          if (!el) return null;
          el.scrollIntoView({ block: 'start', inline: 'nearest' });
          const b = el.getBoundingClientRect();
          const W = document.documentElement.clientWidth;
          // captureScreenshot 的 clip 用文档坐标，不是视口坐标——差一个 scrollX/scrollY
          const dx = window.scrollX, dy = window.scrollY;
          // 直接子元素的盒子：量间距靠数字，不靠目测截图
          const kids = [], over = [];
          for (const k of el.querySelectorAll(':scope > *')) {
            const kb = k.getBoundingClientRect();
            const cls = k.tagName.toLowerCase() + '.' + (typeof k.className === 'string' ? k.className.trim().split(/\\s+/).slice(0,2).join('.') : '');
            const isOver = kb.width && (kb.right > b.right + 1 || kb.left < b.left - 1);
            if (isOver) over.push(cls);
            kids.push(cls + ' 左' + Math.round(kb.left) + ' 宽' + Math.round(kb.width) + (isOver ? ' ⚠超出父盒' : ''));
          }
          return { x: b.x + dx, y: b.y + dy, w: b.width, h: b.height, vw: W, kids: kids.slice(0, 10), over };
        })()`)
        if (!box) { console.log('   ' + t.name + '：找不到 ' + SHOT); continue }
        await sleep(400)
        const clip = {
          x: Math.max(0, box.x - 8), y: Math.max(0, box.y - 8),
          width: Math.min(box.w + 16, box.vw),
          height: box.h + 16,
        }
        await screenshot(join(OUT, 'shot-' + t.name + '.jpg'), true, clip)
        console.log('   ' + t.name + '：' + Math.round(box.w) + '×' + Math.round(box.h) + ' @' + Math.round(box.x) + ',' + Math.round(box.y) + (box.over && box.over.length ? '  ⚠ ' + box.over.length + ' 个子元素超出父盒' : ''))
        box.kids.forEach(k => console.log('      ' + k))
      }
    }

    // ---- 读渲染出来的文字：验证「数字怎么显示」
    if (TEXT) {
      const list = (TEXT_PAGE ? [TEXT_PAGE] : PAGES).map((p) => ({
        name: p,
        path: p === 'room-detail' ? '/rooms/' + ROOM_ID
          : p === 'lease-detail' ? '/leases/' + LEASE_ID
          : p === 'receipt' ? '/receipt/32a80fd04da97980'
          : '/' + p,
      }))
      console.log('\n页面文字：' + TEXT)
      for (const t of list) {
        await navigate(BASE + t.path)
        await waitContent()
        const items = await evaluate(`(() => {
          const sel = ${JSON.stringify(TEXT)};
          const out = [];
          for (const el of document.querySelectorAll(sel)) {
            const r = el.getBoundingClientRect();
            if (!r.width || !r.height) continue;                 // 不可见的不算渲染出来的
            const txt = (el.innerText || el.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ');
            if (!txt) continue;
            out.push({ text: txt.slice(0, 80), tag: el.tagName.toLowerCase(),
              cls: (typeof el.className === 'string' ? el.className.trim().split(/\\s+/).slice(0,2).join('.') : '') });
          }
          return out;
        })()`)
        if (!items.length) { console.log('   ' + t.name + '：没有匹配的元素'); continue }
        console.log('   ' + t.name + '（' + items.length + ' 处）：')
        items.forEach(i => console.log('      ' + i.text + '   ← ' + i.tag + '.' + i.cls))
        rows.push({ text: { page: t.name, items } })
      }
    }

    // ---- 键盘闭环验收：焦点陷阱、Esc 关闭、焦点归还
    if (KEYS) {
      const keys = []
      const check = (name, ok, detail) => {
        keys.push({ name, ok, detail: detail || '' })
        console.log((ok ? '  ✓ ' : '  ! ') + name + (detail ? '  —— ' + detail : ''))
      }
      const clickByText = (text) => evaluate(`(() => {
        const b = [...document.querySelectorAll('button')].find(el => el.innerText.trim() === ${JSON.stringify(text)} && el.offsetParent !== null);
        if (!b) return false; b.click(); return true;
      })()`)
      const selectedId = () => evaluate(`(() => { const el = document.querySelector('.command-option.selected'); return el ? el.id : null })()`)
      // 诊断：浮层到底卸载了没、停在哪一步。浮层卸载依赖退场动画播完，
      // 一旦卡住只看「还在」看不出原因，所以把状态与命中的规则一起摊开。
      const overlayState = (sel) => evaluate(`(() => {
        const el = document.querySelector(${JSON.stringify(sel)});
        if (!el) return '已卸载';
        const cs = getComputedStyle(el);
        return ['state=' + (el.dataset.state || '?'), 'display=' + cs.display, 'visibility=' + cs.visibility, 'opacity=' + cs.opacity].join(' ');
      })()`)
      const closeTrace = async (sel) => {
        const before = await evaluate(`(() => {
          const el = document.querySelector(${JSON.stringify(sel)});
          if (!el) return 'none';
          const cs = getComputedStyle(el);
          // Tailwind v4 把工具类放在 @layer 里，只遍历顶层 cssRules 会一条都看不到
          const hits = [];
          const walkRules = (list) => {
            for (const rule of list) {
              if (rule.cssRules && rule.type !== 7) { walkRules(rule.cssRules); continue }
              if (!rule.selectorText || !rule.style) continue;
              for (const one of rule.selectorText.split(',')) {
                try {
                  if (el.matches(one.trim()) && (rule.style.animation || rule.style.transitionDuration)) {
                    hits.push(one.trim() + ' ⇒ ' + (rule.style.animation || '-'));
                  }
                } catch {}
              }
            }
          };
          for (const sheet of document.styleSheets) { let l; try { l = sheet.cssRules } catch { continue } walkRules(l) }
          return JSON.stringify({ state: el.dataset.state, anim: cs.animation, hits: hits.slice(0, 6) });
        })()`)
        await pressKey('Escape')
        const trace = []
        let last = 0
        for (const ms of [150, 500, 1500]) {
          await sleep(ms - last); last = ms
          trace.push(ms + 'ms:' + await overlayState(sel))
        }
        return { before, trace }
      }

      console.log('\n键盘闭环：')

      // 1) Tab 顺序：跳过链接在第一位，搜索入口能被 Tab 到
      await navigate(BASE + '/dashboard')
      await waitContent()
      const trail = []
      let triggerAt = -1
      for (let i = 0; i < 24; i++) {
        await pressKey('Tab')
        const info = await activeInfo()
        if (!info) break
        trail.push(info.cls || info.tag)
        if (/command-trigger/.test(info.cls || '')) { triggerAt = i; break }
      }
      check('Tab 顺序：跳过链接在最前，搜索入口可 Tab 到', triggerAt >= 0 && /skip-link/.test(trail[0] || ''),
        trail.slice(0, 6).join(' → '))

      // 2) 搜索入口 → 命令面板，焦点进输入框
      await pressKey('Enter')
      await sleep(800)
      const cmdFocus = await activeInfo()
      check('命令面板打开后焦点落在搜索输入框', !!cmdFocus && cmdFocus.inOverlay && /input/i.test(cmdFocus.tag),
        cmdFocus ? cmdFocus.tag + ' «' + cmdFocus.label + '»' : '无焦点信息')

      // 3) 方向键移动选中项
      const selBefore = await selectedId()
      await pressKey('ArrowDown')
      const selAfter = await selectedId()
      check('↓ 能移动选中项', !!selBefore && !!selAfter && selBefore !== selAfter, selBefore + ' → ' + selAfter)

      // 4) Esc 关闭并把焦点还给触发它的元素
      const cmdTrace = await closeTrace('.app-modal')
      const cmdClosed = await evaluate(`(() => !document.querySelector('.command-option'))()`)
      const afterEsc = await activeInfo()
      check('Esc 关闭命令面板', cmdClosed, cmdClosed ? '浮层已卸载' : '浮层还在｜前置 ' + cmdTrace.before + '｜' + cmdTrace.trace.join('  '))
      check('关闭后焦点回到触发它的按钮', !!afterEsc && /command-trigger/.test(afterEsc.cls || ''),
        afterEsc ? afterEsc.cls + ' «' + afterEsc.label + '»' : '无')

      // 5) 收款抽屉：焦点陷阱 + Esc
      await navigate(BASE + '/bills')
      await waitContent()
      const opened = await clickByText('收款')
      await sleep(1000)
      const payFocus = await activeInfo()
      check('收款抽屉打开后焦点进入浮层', opened && !!payFocus && payFocus.inOverlay,
        opened ? (payFocus ? payFocus.cls + ' «' + payFocus.label + '»' : '无焦点') : '找不到收款按钮')
      let escaped = 0
      for (let i = 0; i < 14; i++) {
        await pressKey('Tab')
        const info = await activeInfo()
        if (!info || !info.inOverlay) escaped++
      }
      check('抽屉内 Tab 不会逃出（焦点陷阱）', escaped === 0, escaped ? escaped + ' 次焦点跑到浮层外' : '14 次 Tab 都在浮层内')
      await pressKey('Escape')
      await sleep(700)
      const drawerGone = await evaluate(`(() => !document.querySelector('.app-drawer'))()`)
      check('Esc 关闭收款抽屉', drawerGone, drawerGone ? '抽屉已卸载' : '抽屉还在')

      // 6) 手机侧滑菜单
      await cdp.send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true }, sessionId)
      await navigate(BASE + '/dashboard')
      await waitContent()
      const menuOpened = await evaluate(`(() => { const b = document.querySelector('.topbar-menu-trigger'); if (!b || b.offsetParent === null) return false; b.click(); return true })()`)
      await sleep(1000)
      const menuFocus = await activeInfo()
      check('手机菜单打开后焦点进入浮层', menuOpened && !!menuFocus && menuFocus.inOverlay,
        menuOpened ? (menuFocus ? menuFocus.cls + ' «' + menuFocus.label + '»' : '无焦点') : '菜单按钮不可见')
      let escaped2 = 0
      for (let i = 0; i < 14; i++) {
        await pressKey('Tab')
        const info = await activeInfo()
        if (!info || !info.inOverlay) escaped2++
      }
      check('手机菜单内 Tab 不会逃出', escaped2 === 0, escaped2 ? escaped2 + ' 次焦点跑到浮层外' : '14 次 Tab 都在浮层内')
      const menuTrace = await closeTrace('.app-drawer')
      const menuGone = await evaluate(`(() => !document.querySelector('.app-drawer'))()`)
      check('Esc 关闭手机菜单', menuGone, menuGone ? '抽屉已卸载' : '抽屉还在｜前置 ' + menuTrace.before + '｜' + menuTrace.trace.join('  '))

      console.log('\n键盘闭环：' + keys.filter(k => k.ok).length + ' / ' + keys.length + ' 通过')
      rows.push({ keys })
    }

    // ---- 表单校验态：错误提示有没有出现、有没有被裁、焦点有没有归位
    if (VALIDATE) {
      console.log('\n表单校验态：')
      const cases = [
        { page: '/leases/create', step: '不选房直接下一步', expect: 'room_id' },
        { page: '/leases/create', step: '选房后不选租客就下一步', expect: 'tenant_id' },
      ]
      for (const c of cases) {
        await navigate(BASE + c.page)
        await waitContent()
        if (c.expect === 'tenant_id') {
          // 选房 → 第一次「下一步」进入租客步 → 第二次「下一步」才触发租客校验
          await evaluate(`(() => { const room = document.querySelector('.pick-room'); if (room) room.click(); return !!room })()`)
          await sleep(400)
          await evaluate(`(() => { const next = [...document.querySelectorAll('button')].find(el => el.innerText.trim() === '下一步'); if (next) next.click(); return !!next })()`)
          await sleep(800)
          await evaluate(`(() => { const next = [...document.querySelectorAll('button')].find(el => el.innerText.trim() === '下一步'); if (next) next.click(); return !!next })()`)
        } else {
          await evaluate(`(() => {
            const next = [...document.querySelectorAll('button')].find(el => el.innerText.trim() === '下一步');
            if (next) next.click();
            return !!next;
          })()`)
        }
        await sleep(900)
        const v = await evaluate(`(() => {
          const W = document.documentElement.clientWidth;
          const alert = document.querySelector('.wizard-error');
          const cs = alert ? getComputedStyle(alert) : null;
          const active = document.activeElement;
          // 焦点落点有三种，都算数：出错字段、错误提示本身、步骤标题
          const holder = active ? active.closest('[data-field]') : null;
          const onAlert = !!active && !!active.closest('.wizard-error');
          const onHeading = !!active && /^H[1-6]$/.test(active.tagName);
          const fieldErrors = [...document.querySelectorAll('[data-slot="base-error"], [data-field] [class*="error"]')]
            .filter(el => el.offsetParent !== null && el.innerText.trim())
            .map(el => el.innerText.trim().slice(0, 30));
          return {
            hasAlert: !!alert,
            alertText: alert ? alert.innerText.trim().slice(0, 44) : '',
            alertVisible: cs ? cs.display !== 'none' && cs.visibility !== 'hidden' : false,
            alertClipped: alert ? alert.scrollWidth > alert.clientWidth + 2 : false,
            focusField: holder ? holder.dataset.field : null,
            focusOnAlert: onAlert,
            focusOnHeading: onHeading,
            focusMoved: !!(holder || onAlert || onHeading),
            fieldErrors: fieldErrors.slice(0, 4),
            overflow: document.documentElement.scrollWidth - W,
          };
        })()`)
        await screenshot(join(OUT, 'validate-' + c.expect + '.jpg'))
        const ok = v.hasAlert && v.alertVisible && !v.alertClipped && v.overflow <= 1 && v.focusMoved
        console.log((ok ? '  ✓ ' : '  ! ') + c.step + (v.hasAlert ? '：«' + v.alertText + '»' : '：没有出现错误提示'))
        console.log('      焦点=' + (v.focusOnAlert ? '错误提示' : v.focusField ? '字段 ' + v.focusField : v.focusOnHeading ? '步骤标题' : '未移动')
          + ' 横向溢出=' + v.overflow + 'px'
          + (v.fieldErrors.length ? ' 字段级提示=' + JSON.stringify(v.fieldErrors) : ''))
        rows.push({ validate: { case: c.step, ...v } })
      }
    }

    // ---- 常规逐页量测
    if (!PRINT_PATH && !FOCUS && !EMPTY && !ERROR && !LONG && !SHOT && !KEYS && !VALIDATE && !TEXT) {
      const targets = PAGES.map((p) => ({
        name: p,
        path: p === 'room-detail' ? '/rooms/' + ROOM_ID
          : p === 'lease-detail' ? '/leases/' + LEASE_ID
          : p === 'receipt' ? '/receipt/32a80fd04da97980'
          : '/' + p,
      }))
      for (const font of FONTS) {
        for (const t of targets) {
          await navigate(BASE + t.path)
          await evaluate(`(() => { const el = document.documentElement; el.classList.remove('font-sm','font-xl','font-max'); ${font !== 'default' ? `el.classList.add('font-${font}');` : ''} ${THEME === 'dark' ? "el.classList.add('dark');" : ''} return true })()`)
          await waitContent()
          const m = await evaluate(`(() => {
            const W = document.documentElement.clientWidth;
            // 只有「祖先都没裁切」时才算真溢出：被 overflow 裁掉的超出部分看不见，
            // 在横向滚动容器里的宽表格也是设计行为。误报会让人忽略真问题。
            const clippedByAncestor = (el) => {
              for (let p = el.parentElement; p; p = p.parentElement) {
                if (getComputedStyle(p).overflowX !== 'visible') return true;
              }
              return false;
            };
            const wide = [];
            for (const el of document.querySelectorAll('body *')) {
              const r = el.getBoundingClientRect();
              if (!r.width || !r.height || r.right <= W + 1) continue;
              const p = el.parentElement;
              if (p && p.getBoundingClientRect().right > W + 1) continue;
              if (clippedByAncestor(el)) continue;
              wide.push(el.tagName.toLowerCase() + '.' + (typeof el.className === 'string' ? el.className.trim().split(/\\s+/).slice(0,2).join('.') : ''));
            }
            const clipped = [];
            for (const el of document.querySelectorAll('.kpi-value,.stat-value,.business-td,.amount-value,.kpi-label,.report-kpi-value,.panel-header button')) {
              if (el.scrollWidth > el.clientWidth + 2 && el.clientWidth > 0) {
                const cs = getComputedStyle(el);
                if (cs.overflow === 'visible' && cs.textOverflow !== 'ellipsis') continue;
                clipped.push((el.innerText || '').trim().slice(0, 20));
              }
            }
            const grads = [];
            for (const el of document.querySelectorAll('body *')) {
              const bg = getComputedStyle(el).backgroundImage;
              if (bg && bg.includes('gradient(')) grads.push(el.tagName.toLowerCase() + '.' + (typeof el.className === 'string' ? el.className.trim().split(/\\s+/)[0] : ''));
            }
            // 子元素撑破父盒：文字压到隔壁格子上。
            // 这类问题在视口层面完全看不见——表格整体没溢出，是格子里的字跑出去了。
            const bleed = [];
            for (const el of document.querySelectorAll('body *')) {
              const pb = el.getBoundingClientRect();
              if (!pb.width || !pb.height) continue;
              const ps = getComputedStyle(el);
              if (ps.overflowX !== 'visible') continue;      // 父盒自己裁掉了，看不见就不算
              if (ps.display.startsWith('inline')) continue; // inline 盒算不出内容区
              for (const kid of el.children) {
                const ks = getComputedStyle(kid);
                if (ks.position === 'absolute' || ks.position === 'fixed') continue // 脱流，超出是设计
                if (ks.transform !== 'none') continue // 旋转过的元素超出是设计（收据的章就是这样盖上去的）
                const kb = kid.getBoundingClientRect();
                if (!kb.width || !kb.height) continue;
                if (kb.right > pb.right + 1) {
                  const pcls = typeof el.className === 'string' ? el.className.trim().split(/\\s+/).slice(0,2).join('.') : '';
                  bleed.push(kid.tagName.toLowerCase() + '.' + (typeof kid.className === 'string' ? kid.className.trim().split(/\\s+/).slice(0,2).join('.') : '')
                    + ' 超出 ' + Math.round(kb.right - pb.right) + 'px（父 ' + pcls + ' 宽 ' + Math.round(pb.width)
                    + ' / 子宽 ' + Math.round(kb.width) + '）');
                  break;
                }
              }
            }
            return { overflow: document.documentElement.scrollWidth - W, wide: wide.slice(0,4), clipped: clipped.slice(0,6), grads: grads.slice(0,4), bleed: bleed.slice(0,6) };
          })()`)
          const tag = FONTS.length > 1 ? font + '-' : ''
          await screenshot(join(OUT, tag + t.name + '.jpg'))
          rows.push({ font, page: t.name, ...m })
          if (m.wide.length || m.clipped.length || m.grads.length || m.bleed.length) {
            console.log('\n! [' + font + '] ' + t.name + ' 溢出 ' + m.overflow + 'px')
            m.wide.forEach(w => console.log('   溢出元素 ' + w))
            m.clipped.forEach(c => console.log('   裁切 «' + c + '»'))
            m.grads.forEach(g => console.log('   渐变 ' + g))
            m.bleed.forEach(b => console.log('   撑破父盒 ' + b))
          }
        }
      }
      const bad = rows.filter(r => r.wide.length || r.clipped.length || r.grads.length || r.bleed.length)
      console.log('\n共 ' + rows.length + ' 屏，问题 ' + bad.length + ' 屏')
      console.log('截图目录：' + OUT)
    }
    writeFileSync(join(OUT, 'report.json'), JSON.stringify(rows, null, 1))
  } finally {
    try { ws.close() } catch {}
    chrome.kill()
    // Chrome 退出时还在写 profile 目录，立刻删会报 ENOTEMPTY；等它收工再清
    await sleep(400)
    try { rmSync(dir, { recursive: true, force: true }) } catch { /* 残留交给系统清理临时目录 */ }
  }
}

main().catch((e) => { console.error('走查失败：' + e.message); process.exit(1) })
