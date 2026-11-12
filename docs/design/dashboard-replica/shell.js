/* ==========================================================================
   院落经营台 · 共用外壳
   侧栏与顶栏只在这里写一份，所有页面通过 body[data-page] 高亮当前项
   ========================================================================== */

const ICONS = {
  dashboard: '<rect x="3" y="3" width="6" height="6" rx="1.6" fill="currentColor"/><rect x="11" y="3" width="6" height="6" rx="1.6" fill="currentColor"/><rect x="3" y="11" width="6" height="6" rx="1.6" fill="currentColor"/><rect x="11" y="11" width="6" height="6" rx="1.6" fill="currentColor"/>',
  monthly: '<rect x="3" y="4" width="14" height="13" rx="2.2" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M3 8h14M7 2.6v2.8M13 2.6v2.8" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
  board: '<rect x="3" y="3" width="6" height="6" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.5"/><rect x="11" y="3" width="6" height="6" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.5"/><rect x="3" y="11" width="6" height="6" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.5"/><rect x="11" y="11" width="6" height="6" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.5"/>',
  rooms: '<path d="M3.2 9.4 10 3.6l6.8 5.8" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/><path d="M5 8.6v7.8h10V8.6" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/><path d="M8.6 16.4v-4h2.8v4" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/>',
  tenants: '<circle cx="10" cy="7" r="3.1" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M4.2 16.4c.6-2.9 2.9-4.6 5.8-4.6s5.2 1.7 5.8 4.6" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
  leases: '<path d="M5 3.2h7.2L16 6.9v9.9H5z" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/><path d="M12 3.4v3.8h3.6M7.4 11h6.2M7.4 14h4.2" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
  repairs: '<path d="M12.6 3.4a4.2 4.2 0 0 0-5.2 5.4l-4 4a1.6 1.6 0 0 0 2.3 2.3l4-4a4.2 4.2 0 0 0 5.4-5.2l-2.4 2.4-2.1-2.1z" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/>',
  meters: '<rect x="4" y="3" width="12" height="14" rx="2" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M7 7h6M7 10h6M7 13h3.4" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
  bills: '<rect x="2.8" y="5" width="14.4" height="10.4" rx="2.2" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M2.8 8.6h14.4" stroke="currentColor" stroke-width="1.5"/><circle cx="14.6" cy="12.4" r="1.1" fill="currentColor"/>',
  reports: '<path d="M3.4 15.6h13.2M5.4 15.2V9.4M9.4 15.2V5.6M13.4 15.2v-3.6" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/>',
  system: '<circle cx="10" cy="10" r="2.6" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M10 2.8v1.8M10 15.4v1.8M17.2 10h-1.8M4.6 10H2.8M15.1 4.9l-1.3 1.3M6.2 13.8l-1.3 1.3M15.1 15.1l-1.3-1.3M6.2 6.2 4.9 4.9" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
};

const NAV = [
  {
    group: '日常经营',
    items: [
      { key: 'dashboard', label: '工作台', href: 'index.html', icon: 'dashboard' },
      { key: 'monthly', label: '本月要做的事', href: 'monthly.html', icon: 'monthly', caret: true },
      { key: 'board', label: '房态看板', href: 'board.html', icon: 'board' },
    ],
  },
  {
    group: '房源与客源',
    items: [
      { key: 'rooms', label: '院落与房间', href: 'rooms.html', icon: 'rooms' },
      { key: 'tenants', label: '租客管理', href: 'tenants.html', icon: 'tenants' },
      { key: 'leases', label: '合同管理', href: 'leases.html', icon: 'leases' },
      { key: 'repairs', label: '报修工单', href: 'repairs.html', icon: 'repairs' },
    ],
  },
  {
    group: '抄表与经营',
    items: [
      { key: 'meters', label: '抄表录入', href: 'meters.html', icon: 'meters' },
      { key: 'bills', label: '账单管理', href: 'bills.html', icon: 'bills' },
      { key: 'reports', label: '统计报表', href: 'reports.html', icon: 'reports' },
      { key: 'system', label: '系统设置', href: 'system.html', icon: 'system' },
    ],
  },
];

const PAGE_META = {
  dashboard: { group: '日常经营', title: '工作台' },
  monthly: { group: '日常经营', title: '本月要做的事' },
  board: { group: '日常经营', title: '房态看板' },
  rooms: { group: '房源与客源', title: '院落与房间' },
  tenants: { group: '房源与客源', title: '租客管理' },
  leases: { group: '房源与客源', title: '合同管理' },
  repairs: { group: '房源与客源', title: '报修工单' },
  meters: { group: '抄表与经营', title: '抄表录入' },
  bills: { group: '抄表与经营', title: '账单管理' },
  reports: { group: '抄表与经营', title: '统计报表' },
  system: { group: '抄表与经营', title: '系统设置' },
};

function sidebarHTML(active) {
  const nav = NAV.map((group) => `
    <p class="nav-group">${group.group}</p>
    ${group.items.map((item) => `
      <a class="nav-item${item.key === active ? ' is-active' : ''}" href="${item.href}"
         ${item.key === active ? 'aria-current="page"' : ''}>
        <svg class="nav-icon" viewBox="0 0 20 20" aria-hidden="true">${ICONS[item.icon]}</svg>
        <span>${item.label}</span>
        ${item.caret ? '<svg class="nav-caret" viewBox="0 0 16 16" aria-hidden="true"><path d="m4.5 6.5 3.5 3.5 3.5-3.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>' : ''}
      </a>`).join('')}
  `).join('');

  return `
    <div class="brand-row">
      <a class="brand" href="index.html" aria-label="院落经营台 工作台">
        <svg class="brand-mark" viewBox="0 0 32 32" aria-hidden="true">
          <path d="M16 3.2c6.4 0 11.6 4.3 11.6 9.6 0 4.6-3.9 8.2-8.9 8.2h-2.9c-2.6 0-4.7 1.7-4.7 3.8 0 1.6 1.3 2.9 3.1 2.9" fill="none" stroke="#3FAE4E" stroke-width="3.4" stroke-linecap="round"/>
          <path d="M16 28.8c-6.4 0-11.6-4.3-11.6-9.6 0-4.6 3.9-8.2 8.9-8.2h2.9c2.6 0 4.7-1.7 4.7-3.8 0-1.6-1.3-2.9-3.1-2.9" fill="none" stroke="#8ED894" stroke-width="3.4" stroke-linecap="round"/>
        </svg>
        <span class="brand-name">院落经营台</span>
      </a>
      <button class="icon-btn icon-btn--quiet" type="button" aria-label="收起侧栏">
        <svg viewBox="0 0 20 20" aria-hidden="true"><rect x="3" y="4" width="14" height="12" rx="2.4" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M8 4v12" stroke="currentColor" stroke-width="1.5"/></svg>
      </button>
    </div>

    <label class="search">
      <svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="9" cy="9" r="5.2" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="m13 13 3.4 3.4" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>
      <input type="search" placeholder="搜索房间、租客、账单…" aria-label="搜索" />
      <kbd>⌘K</kbd>
    </label>

    <nav class="nav" aria-label="主导航">${nav}</nav>

    <div class="sidebar-foot">
      <section class="promo">
        <p class="promo-title">还有 12 户没交齐<br />¥32,200 待收</p>
        <p class="promo-copy">本月回收率 75%，逾期 3 笔。一键发出催缴，回款平均快 3 天。</p>
        <button class="promo-btn" type="button">一键催缴</button>
      </section>

      <button class="account" type="button">
        <span class="avatar" aria-hidden="true">郝</span>
        <span class="account-text">
          <span class="account-name">郝宇</span>
          <span class="account-role">管理员 · 平房一院</span>
        </span>
        <svg class="account-caret" viewBox="0 0 16 16" aria-hidden="true"><path d="m6.5 4.5 3.5 3.5-3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>
      </button>
    </div>`;
}

function topbarHTML(page) {
  const meta = PAGE_META[page] || PAGE_META.dashboard;
  const crumbTitle = document.body.dataset.crumb || meta.title;
  return `
    <nav class="crumbs" aria-label="当前位置">
      <span>${meta.group}</span>
      <svg viewBox="0 0 16 16" aria-hidden="true"><path d="m6.5 4.5 3.5 3.5-3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>
      <strong>${crumbTitle}</strong>
    </nav>
    <div class="topbar-actions">
      <button class="icon-btn" type="button" aria-label="通知">
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M6.2 8.2a3.8 3.8 0 1 1 7.6 0c0 3 1.2 4.2 1.2 4.2H5s1.2-1.2 1.2-4.2Z" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/><path d="M8.6 15a1.6 1.6 0 0 0 2.8 0" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>
        <i class="dot" aria-hidden="true"></i>
      </button>
      <button class="icon-btn" type="button" aria-label="客服">
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4 11.4V9.6a6 6 0 0 1 12 0v1.8" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><rect x="2.8" y="10.8" width="3.6" height="5.8" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.5"/><rect x="13.6" y="10.8" width="3.6" height="5.8" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.5"/></svg>
      </button>
      <button class="icon-btn" type="button" aria-label="帮助">
        <svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="7.2" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M8.2 8a1.9 1.9 0 1 1 2.6 1.8c-.6.3-.8.7-.8 1.4" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><circle cx="10" cy="13.9" r=".9" fill="currentColor"/></svg>
      </button>
    </div>`;
}

function renderShell() {
  const page = document.body.dataset.page || 'dashboard';
  const sidebar = document.getElementById('appSidebar');
  const topbar = document.getElementById('appTopbar');
  if (sidebar) sidebar.innerHTML = sidebarHTML(page);
  if (topbar) topbar.innerHTML = topbarHTML(page);
}

/* ── 共用小组件 ───────────────────────────────────────────────────────── */

const STATUS = {
  rented: { label: '在租', cls: 'pill--green' },
  vacant: { label: '空置', cls: 'pill--quiet' },
  repair: { label: '维修中', cls: 'pill--amber' },
  disabled: { label: '停用', cls: 'pill--quiet' },
  booked: { label: '已预订', cls: 'pill--blue' },
  active: { label: '在租', cls: 'pill--green' },
  expiring: { label: '即将到期', cls: 'pill--amber' },
  ended: { label: '已退租', cls: 'pill--quiet' },
  pending: { label: '待收', cls: 'pill--amber' },
  paid: { label: '已收', cls: 'pill--green' },
  overdue: { label: '逾期', cls: 'pill--red' },
  void: { label: '已作废', cls: 'pill--quiet' },
  open: { label: '待处理', cls: 'pill--amber' },
  processing: { label: '处理中', cls: 'pill--blue' },
  done: { label: '已完成', cls: 'pill--green' },
  blacklist: { label: '黑名单', cls: 'pill--red' },
  normal: { label: '正常', cls: 'pill--green' },
};

function pill(key) {
  const s = STATUS[key] || { label: key, cls: 'pill--quiet' };
  return `<span class="pill ${s.cls}">${s.label}</span>`;
}

const money = (n) => '¥' + Number(n).toLocaleString('zh-CN');

function renderTable(selector, columns, rows) {
  const table = document.querySelector(selector);
  if (!table) return;
  if (columns.some((c) => c.width)) {
    table.style.tableLayout = 'fixed';
    const cols = columns.map((c) => `<col${c.width ? ` style="width:${c.width}"` : ''}>`).join('');
    table.insertAdjacentHTML('afterbegin', `<colgroup>${cols}</colgroup>`);
  }
  const head = columns.map((c) => `<th class="${c.align === 'right' ? 'ta-r' : ''}">${c.label}</th>`).join('');
  const body = rows.map((row) => `
    <tr>${columns.map((c) => {
      const value = c.render ? c.render(row) : row[c.key];
      return `<td class="${c.align === 'right' ? 'ta-r' : ''}${c.cls ? ' ' + c.cls : ''}">${value ?? '<span class="dash">—</span>'}</td>`;
    }).join('')}</tr>`).join('');
  table.innerHTML = `<thead><tr>${head}</tr></thead><tbody>${body}</tbody>`;
}

/* 把页面里的 console.assert 结果挂到 body 上，便于无头浏览器一次性核对 */
const __assertFailures = [];
const __nativeAssert = console.assert.bind(console);
console.assert = (cond, msg) => {
  if (!cond) __assertFailures.push(String(msg));
  __nativeAssert(cond, msg);
};
window.addEventListener('load', () => {
  document.body.dataset.assert = __assertFailures.length ? 'FAIL: ' + __assertFailures.join(' | ') : 'ok';
});

/* ── 抽屉：点行/卡片出详情，不跳页 ─────────────────────────────────── */

let drawerEls = null;

function ensureDrawer() {
  if (drawerEls) return drawerEls;

  const scrim = document.createElement('div');
  scrim.className = 'drawer-scrim';
  scrim.addEventListener('click', closeDrawer);

  const drawer = document.createElement('aside');
  drawer.className = 'drawer';
  drawer.setAttribute('aria-hidden', 'true');
  drawer.innerHTML = `
    <header class="drawer-head">
      <div>
        <p class="drawer-eyebrow"></p>
        <h2></h2>
        <p class="drawer-sub"></p>
      </div>
      <button class="drawer-close" type="button" aria-label="关闭">✕</button>
    </header>
    <div class="drawer-body"></div>
    <footer class="drawer-foot"></footer>`;

  document.body.append(scrim, drawer);
  drawer.querySelector('.drawer-close').addEventListener('click', closeDrawer);
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeDrawer();
  });

  drawerEls = { scrim, drawer };
  return drawerEls;
}

function openDrawer({ eyebrow = '', title = '', sub = '', body = '', actions = [] }) {
  const { scrim, drawer } = ensureDrawer();
  drawer.querySelector('.drawer-eyebrow').textContent = eyebrow;
  drawer.querySelector('h2').textContent = title;
  drawer.querySelector('.drawer-sub').textContent = sub;
  drawer.querySelector('.drawer-body').innerHTML = body;
  drawer.querySelector('.drawer-foot').innerHTML = actions
    .map((a) => `<button type="button" class="${a.primary ? 'is-primary' : ''}">${a.label}</button>`)
    .join('');
  drawer.setAttribute('aria-hidden', 'false');
  scrim.classList.add('is-open');
  drawer.classList.add('is-open');
}

function closeDrawer() {
  if (!drawerEls) return;
  drawerEls.drawer.setAttribute('aria-hidden', 'true');
  drawerEls.scrim.classList.remove('is-open');
  drawerEls.drawer.classList.remove('is-open');
}

renderShell();
