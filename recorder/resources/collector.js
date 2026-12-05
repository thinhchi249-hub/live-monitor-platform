(() => {
  if (window.top !== window || window.__tongke) return;
  const config = __CONFIG__;
  const host = location.hostname;
  const matches = config.demo ? location.origin === config.origin && location.pathname === '/demo' :
    config.domains.some(d => host === d || host.endsWith('.' + d));
  if (!matches) return;
  navigator.mediaDevices?.setCaptureHandleConfig?.({handle: config.handle, permittedOrigins: [config.origin]});
  const baseRows = [
    '[data-e2e="live-room-comment-item"]', '[data-e2e="live-chat-message"]',
    '.webcast-chatroom___item', '.webcast-chatroom__item', '.webcast-chatroom___content-with-emoji',
    '#chatroom .chat-message', '.chat-history .comment-cell', '#liveroom__sidebar .comment-cell',
    '[data-tongke-chat]'
  ].join(',');
  let custom = {}, rowSelector = baseRows, queue = [], dropped = 0, notice = '';
  const previous = new WeakMap();
  const tidy = s => (s || '').replace(/[\u200b-\u200d\ufeff]/g, '').replace(/\s+/g, ' ').trim();
  function readText(el) {
    if (!el) return '';
    // Platform emoji can be images with a text alternative.
    if (!el.querySelector('img')) return tidy(el.innerText || el.textContent);
    const copy = el.cloneNode(true);
    copy.querySelectorAll('img').forEach(img => img.replaceWith(img.alt || ''));
    return tidy(copy.textContent);
  }
  function inspect(row, initial = false) {
    if (row.parentElement?.closest(rowSelector)) return;
    if (row.matches('.system,.gift-comment') || row.querySelector('.gift-comment')) return;
    const line = readText(row);
    if (!line || previous.get(row) === line) return;
    previous.set(row, line);
    if (initial) return;
    const userEl = row.querySelector('[data-e2e*="nickname"],[class*="nickname"],.username,.user-name,.name,[data-tongke-user]');
    let user = readText(userEl).replace(/[：:]$/, '').trim();
    let text = '';
    if (user) {
      const after = line.indexOf(user);
      text = after >= 0 ? line.slice(after + user.length).replace(/^[\s:：]+/, '') : '';
    } else {
      const m = line.match(/^(.{1,80}?)[：:]\s*(.+)$/u);
      if (m) { user = m[1].trim(); text = m[2].trim(); }
      else if (custom.chat) text = line;
    }
    if (!text) return;
    queue.push({at: Date.now(), user, text});
    if (queue.length > 20000) { queue.shift(); dropped++; }
  }
  function setup() {
    document.querySelectorAll(rowSelector).forEach(el => inspect(el, true));
    const observer = new MutationObserver(records => {
      const rows = new Set();
      for (const change of records) {
        const parent = change.target.nodeType === 1 ? change.target : change.target.parentElement;
        const row = parent?.closest(rowSelector);
        if (row) rows.add(row);
        for (const node of change.addedNodes) {
          if (node.nodeType !== 1) continue;
          if (node.matches(rowSelector)) rows.add(node);
          node.querySelectorAll(rowSelector).forEach(el => rows.add(el));
        }
      }
      rows.forEach(el => inspect(el));
    });
    observer.observe(document.documentElement, {subtree:true, childList:true, characterData:true});
  }
  if (document.documentElement) setup();
  else document.addEventListener('DOMContentLoaded', setup, {once:true});

  const metricSelectors = {
    online: '[data-e2e="live-room-audience"],[data-e2e="live-room-user-count"],[data-e2e="live-room-audience-count"],#liveroom__sidebar .billboard .top-count,.current-watching,[data-tongke="online"]',
    likes: '[data-e2e="live-room-like-count"],[data-e2e="live-room-digg-count"],.like-fan-group .like-group,.like-count,[data-tongke="likes"]',
    views: '[data-e2e="live-room-total-user-count"],[data-tongke="views"]'
  };
  const keywords = { online:'人?在线(?:人数|观众)?|当前观看(?:人数)?', likes:'本场(?:获赞|点赞)|获赞|点赞(?:数)?|个赞|本场赞', views:'累计观看(?:人数|人次)?|总观看(?:人数|人次)?|人(?:已)?看过|观看人次' };
  const number = '([0-9]+(?:[,，][0-9]{3})*(?:\\.[0-9]+)?\\s*[万亿wWkK]?\\+?)';
  const visible = el => !!el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden';
  const normalize = s => s?.replace(/\s+/g, '') || null;
  function metrics() {
    const out = {};
    const isDirectory = host === 'live.kuaishou.com' && location.pathname === '/';
    const root = isDirectory
      ? [...document.querySelectorAll('video')].find(v => !v.paused && v.readyState >= 2)?.closest('.player-container')
      : document.body;
    if (!root) return out;
    const relevant = el => visible(el) && !(host === 'live.kuaishou.com' && el.closest('.info-main'));
    for (const key of Object.keys(metricSelectors)) {
      const el = [...root.querySelectorAll(custom[key] || metricSelectors[key])].find(relevant);
      const raw = readText(el);
      const single = raw.match(new RegExp(number, 'g'));
      out[key] = single?.length === 1 ? normalize(single[0]) : null;
    }
    if (Object.values(out).every(Boolean)) return out;
    const candidates = new Set(root.querySelectorAll('[title],[aria-label]'));
    if (document.body) {
      const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
      for (let node; (node = walker.nextNode());) {
        if (node.length > 60 || !/[赞看在线]/.test(node.data)) continue;
        let parent = node.parentElement;
        for (let depth = 0; parent && depth < 3; depth++, parent = parent.parentElement) {
          if (root.contains(parent) && !parent.matches('script,style,noscript')) candidates.add(parent);
        }
      }
    }
    for (const el of candidates) {
      if (el.childElementCount > 3 || el.closest('#chatroom,.chat-history,' + rowSelector)) continue;
      const raw = tidy(el.getAttribute('title') || el.getAttribute('aria-label') || el.textContent);
      if (raw.length > 46 || !raw || !/[赞看在线]/.test(raw) || !relevant(el)) continue;
      for (const [key, label] of Object.entries(keywords)) {
        if (out[key] || custom[key]) continue;
        // Require a whole metric, so labels next to unrelated numbers cannot match.
        const left = raw.match(new RegExp('^(?:' + label + ')[\\s·：:]*' + number + '(?:人|次)?$'));
        const right = raw.match(new RegExp('^' + number + '\\s*(?:' + label + ')$'));
        out[key] = normalize((left || right)?.[1]);
      }
    }
    return out;
  }

  let cancelPick = null;
  function selector(el, repeat) {
    const parts = [];
    let node = el;
    while (node && node !== document.body) {
      if (node.id && !/^[\d:]/.test(node.id) && !(repeat && node === el)) {
        parts.unshift('#' + CSS.escape(node.id)); break;
      }
      let part = node.localName;
      const cls = [...node.classList].filter(c => !/active|hover|selected/.test(c)).slice(0, 3);
      part += cls.map(c => '.' + CSS.escape(c)).join('');
      if (!(repeat && node === el) && node.parentElement?.querySelectorAll(':scope > ' + part).length > 1) {
        const siblings = [...node.parentElement.children].filter(e => e.localName === node.localName);
        part += ':nth-of-type(' + (siblings.indexOf(node) + 1) + ')';
      }
      parts.unshift(part);
      if (repeat && node === el.parentElement && node.classList.length && document.querySelectorAll(parts.join(' > ')).length) break;
      if (!repeat && document.querySelectorAll(parts.join(' > ')).length === 1) break;
      node = node.parentElement;
    }
    return parts.join(' > ');
  }
  function pick(key) {
    cancelPick?.();
    const tip = document.createElement('div');
    tip.style.cssText = 'position:fixed;z-index:2147483647;left:50%;top:18px;transform:translateX(-50%);background:#f9d545;color:#171b19;font:600 16px sans-serif;border-radius:9px;padding:14px 24px;pointer-events:none;';
    const label = {chat:'一条包含昵称和内容的弹幕',online:'在线人数',likes:'点赞数',views:'累计观看'}[key];
    tip.textContent = '点击' + label + ' · Esc 取消';
    const rect = document.createElement('div');
    rect.style.cssText = 'position:fixed;pointer-events:none;z-index:2147483646;border:2px solid #fbd129;background:#ffdb4320;box-sizing:border-box;';
    document.body.append(rect, tip);
    function target(e) {
      let el = e.target;
      if (key === 'chat') {
        const known = el.closest(baseRows);
        if (known) return known;
        for (let p = el; p && p !== document.body; p = p.parentElement) {
          const t = readText(p);
          if (t.length > 400) break;
          if (/^.{1,80}[:：].+/.test(t) && [...p.parentElement.children].filter(n => n.tagName === p.tagName).length > 1) return p;
        }
      }
      return el;
    }
    function move(e) {
      const r = target(e).getBoundingClientRect();
      Object.assign(rect.style, {top:r.top+'px',left:r.left+'px',width:r.width+'px',height:r.height+'px'});
    }
    function close() {
      tip.remove(); rect.remove(); document.removeEventListener('pointermove',move,true);
      document.removeEventListener('click',click,true); document.removeEventListener('keydown',escape,true); cancelPick = null;
    }
    function click(e) {
      e.preventDefault(); e.stopImmediatePropagation();
      const el = target(e);
      custom[key] = selector(el, key === 'chat');
      if (key === 'chat') {
        rowSelector = custom.chat;
        document.querySelectorAll(rowSelector).forEach(x => inspect(x,true));
      }
      notice = '已选取' + label; close();
    }
    function escape(e) { if (e.key === 'Escape') { e.preventDefault(); close(); } }
    document.addEventListener('pointermove',move,true); document.addEventListener('click',click,true);
    document.addEventListener('keydown',escape,true); cancelPick = close;
  }
  let lastMetrics = {}, readAt = 0;
  window.__tongke = { pick, drain() {
    if (Date.now()-readAt > 3000) { lastMetrics = metrics(); readAt = Date.now(); }
    const rows = queue; queue = [];
    const video = [...document.querySelectorAll('video')].find(v => !v.paused && v.readyState >= 2);
    let issue = '';
    if (!video && !config.demo) {
      const pageText = document.body?.innerText?.slice(0,4000) || '';
      issue = ['请求过快，请稍后重试','当前直播间仅支持登录用户观看','直播已结束','直播暂未开始'].find(x => pageText.includes(x)) || '';
    }
    const result = {rows, metrics:lastMetrics, dropped, notice, title:document.title, issue,
      muted:!!video && (video.muted || video.volume === 0),
      chatFound:!!document.querySelector(rowSelector), url:location.href,
      playing:!!video};
    notice = ''; return result;
  }};
})();
