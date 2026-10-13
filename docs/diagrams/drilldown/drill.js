/* 下钻跳转：在 SeeCode 生成的图上叠加「点节点跳到对应子图」。
 *
 * 为什么需要它：SeeCode 的节点点击是写死的 setFocus（viewer.client.js:358），
 * spec 里也没有 url/href 字段，所以原生做不到节点级跳转。这里不改它的 JSON
 * 契约，只在渲染后给指定节点接管点击。
 *
 * 两个坑（都是实测踩出来的）：
 * 1. 节点是 viewer 脚本执行后才进 DOM 的，DOMContentLoaded 时 querySelector
 *    还找不到，所以要轮询等它出现。
 * 2. viewer 的 click 监听器先注册，必须在**捕获阶段**用 stopImmediatePropagation
 *    拦下，否则它先跑完会写 #focus= 把跳转盖掉。
 *
 * 用法：window.__scDrill.links = { 节点id: 子图文件名 }
 * 未列出的节点保持原有行为（聚焦 + 详情面板）。
 */
(function () {
  // 注意：注入块会先预置 window.__scDrill = { links: {...} } 再内联本脚本，
  // 所以这里只能按 __scDrill.done 判重，不能一见到 __scDrill 就 return。
  var S = (window.__scDrill = window.__scDrill || { links: {} });
  if (S.done !== undefined || S._running) return;
  S._running = true;
  if (S.installed === undefined) S.installed = 0;

  var TIPS = '点击进入下钻';
  var style = document.createElement('style');
  style.textContent = [
    '[data-sc-drilly]{cursor:pointer}',
    '[data-sc-drilly]:hover .n-box{stroke-width:2.5}',
    '.sc-drill-badge{opacity:0;transition:opacity .16s ease}',
    '[data-sc-drilly]:hover .sc-drill-badge,',
    '[data-sc-drilly]:focus-visible .sc-drill-badge{opacity:1}'
  ].join('');
  document.head.appendChild(style);

  // 角标定位：n-box 的 x/y/width 由渲染时写入，静态 HTML 里读不到，
  // 所以优先用属性，拿不到再用 getBoundingClientRect 换算。
  function placeBadge(node) {
    if (node.querySelector('.sc-drill-badge')) return;
    var box = node.querySelector('.n-box');
    if (!box) return;
    var badge = document.createElementNS('http://www.w3.org/2000/svg', 'text');
    badge.setAttribute('class', 'sc-drill-badge');
    badge.setAttribute('font-size', '11');
    badge.setAttribute('fill', 'currentColor');
    badge.setAttribute('opacity', '.7');
    badge.textContent = '↘';

    var bx = parseFloat(box.getAttribute('x'));
    var by = parseFloat(box.getAttribute('y'));
    var bw = parseFloat(box.getAttribute('width'));
    if (isFinite(bx) && isFinite(by) && isFinite(bw)) {
      badge.setAttribute('x', bx + bw - 5);
      badge.setAttribute('y', by + 12);
      badge.setAttribute('text-anchor', 'end');
      node.appendChild(badge);
      return;
    }

    badge.setAttribute('x', '0');
    badge.setAttribute('y', '0');
    node.appendChild(badge);
    try {
      var r = box.getBoundingClientRect();
      var nr = node.getBoundingClientRect();
      var svg = node.ownerSVGElement;
      var pt = svg.createSVGPoint();
      pt.x = r.right - nr.left - 5;
      pt.y = r.top - nr.top + 12;
      var loc = pt.matrixTransform(node.getScreenCTM().inverse());
      badge.setAttribute('x', loc.x);
      badge.setAttribute('y', loc.y);
      badge.setAttribute('text-anchor', 'end');
    } catch (err) {
      /* 换算不了就让角标留在原点，不影响点击跳转 */
    }
  }

  function attach(node, id, href) {
    if (node.hasAttribute('data-sc-drilly')) return false;
    node.setAttribute('data-sc-drilly', '');
    node.setAttribute('tabindex', '0');
    node.setAttribute('role', 'link');
    node.setAttribute('aria-label', (node.getAttribute('aria-label') || id) + '，' + TIPS);
    node.title = TIPS + '：' + href;
    placeBadge(node);

    node.addEventListener('click', function (ev) {
      ev.stopPropagation();
      ev.stopImmediatePropagation();
      ev.preventDefault();
      window.location.href = href;
    }, true);

    node.addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter' || ev.key === ' ') {
        ev.stopPropagation();
        ev.preventDefault();
        window.location.href = href;
      }
    }, true);
    return true;
  }

  function install() {
    var links = window.__scDrill.links;
    var keys = Object.keys(links);
    if (!keys.length) return 0;
    var n = 0;
    keys.forEach(function (id) {
      var node = document.querySelector('[data-sc-node="' + id + '"]');
      if (node && attach(node, id, links[id])) n++;
    });
    window.__scDrill.installed = n;
    return n;
  }

  // 等节点渲染出来：最多轮询 6 秒
  var tries = 0;
  function tick() {
    var total = Object.keys(window.__scDrill.links).length;
    install();
    tries++;
    if (window.__scDrill.installed >= total || tries >= 60) {
      window.__scDrill.done = window.__scDrill.installed;
      return;
    }
    setTimeout(tick, 100);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', tick);
  } else {
    tick();
  }
})();