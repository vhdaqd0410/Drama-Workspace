// 分秒帧窗口内注入的整套界面（工具条 + 分集面板 + 上传监控 + 复制/跳转）
// 由 pywebview 在每次页面加载完成后 evaluate_js 注入，作用域仅限分秒帧窗口。
//
// 为什么独立成文件而不是写在 Python 字符串里：
//   1. 可以 node --check 做语法校验，也能被测试直接读；
//   2. 界面代码长了之后，Python 里的 r"""...""" 几乎无法维护。
//
// 设计要点：
//   - 毛玻璃浮层，右下角常驻，默认半透明、hover 变实，尽量不挡分秒帧自己的控件
//   - 分集按「剪辑师 + 集号区间」聚合展示（第 3-6 集），不是一集一行
//   - 搜索框一个输入口，自动识别：集号 / 人名；另可切到「换项目」按项目名模糊搜
//   - 复制链接与跳转都是自建浮层，不用 window.prompt（WebView2 里样式与可用性都不稳）

(function () {
  // node 测试环境：没有 DOM，只导出纯函数供单测，不碰 document
  if (typeof window === 'undefined') {
    if (typeof module !== 'undefined' && module.exports) {
      module.exports = {
        toRanges: toRanges,
      createUploadTracker: createUploadTracker,
        groupByEditor: groupByEditor,
        fmtRanges: fmtRanges
      };
    }
    return;
  }

  if (window.__FM_UI_READY__) { return; }
  window.__FM_UI_READY__ = true;

  // ============ 状态 ============
  var S = {
    data: null,          // 后端返回的分集数据
    q: '',               // 当前搜索词（分集视图）
    loading: false,
    panelOpen: false,
    jumpOpen: false,
    view: 'eps',         // 'eps' 分集视图 | 'proj' 项目搜索视图
    projItems: [],       // 项目搜索结果
    projQ: '',
    lastUrlId: ''        // 上一次看到的 URL 里的项目ID（用于自动跟随）
  };

  // ============ 工具 ============
  function el(id) { return document.getElementById(id); }

  function toast(msg) {
    var tip = el('__fm_tip');
    if (!tip) { return; }
    tip.textContent = msg;
    tip.classList.add('on');
    clearTimeout(window.__fmTipTimer);
    window.__fmTipTimer = setTimeout(function () {
      tip.classList.remove('on');
    }, 3000);
  }

  function currentFmId() {
    // 分秒帧项目页形如 https://app.mediatrack.cn/projects/<id>/files
    var m = String(location.href || '').match(/\/projects\/(\d+)/);
    return m ? m[1] : '';
  }

  // ============ 样式 ============
  function injectStyle() {
    if (el('__fm_style')) { return; }
    var st = document.createElement('style');
    st.id = '__fm_style';
    st.textContent = [
      '#__fm_bar{position:fixed;right:16px;bottom:16px;z-index:2147483647;',
      'display:flex;align-items:center;gap:4px;padding:6px;border-radius:18px;',
      'background:rgba(255,255,255,.62);',
      'backdrop-filter:blur(20px) saturate(180%);-webkit-backdrop-filter:blur(20px) saturate(180%);',
      'border:1px solid rgba(255,255,255,.72);',
      'box-shadow:0 8px 28px rgba(0,0,0,.14);',
      'font:12.5px/1.4 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;',
      'opacity:.86;transition:opacity .18s,transform .18s}',
      '#__fm_bar:hover{opacity:1}',

      '.__fm_btn{display:flex;align-items:center;gap:5px;padding:6px 11px;border-radius:13px;',
      'border:0;background:transparent;color:#1d1d1f;cursor:pointer;white-space:nowrap;',
      'font:12.5px/1.4 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;transition:background .15s}',
      '.__fm_btn:hover{background:rgba(0,113,227,.12);color:#0071e3}',
      '.__fm_btn.on{background:rgba(0,113,227,.16);color:#0071e3;font-weight:600}',

      '#__fm_up{display:none;margin:0 4px;padding:4px 10px;border-radius:11px;',
      'background:rgba(0,113,227,.9);color:#fff;font-size:11.5px;font-weight:600;white-space:nowrap}',

      // 面板
      '#__fm_panel{position:fixed;right:16px;bottom:66px;width:392px;max-height:68vh;z-index:2147483647;',
      'display:none;flex-direction:column;border-radius:16px;overflow:hidden;',
      'background:rgba(255,255,255,.72);',
      'backdrop-filter:blur(26px) saturate(180%);-webkit-backdrop-filter:blur(26px) saturate(180%);',
      'border:1px solid rgba(255,255,255,.78);box-shadow:0 14px 44px rgba(0,0,0,.18);',
      'font:13px/1.5 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;color:#1d1d1f}',
      '#__fm_panel.on{display:flex}',

      '.__fm_head{display:flex;align-items:center;gap:8px;padding:12px 14px 10px;',
      'border-bottom:1px solid rgba(0,0,0,.06)}',
      '.__fm_title{flex:1;min-width:0;font-size:13px;font-weight:600;overflow:hidden;',
      'text-overflow:ellipsis;white-space:nowrap}',
      '.__fm_sub{font-size:11px;color:#6b7280;margin-top:2px;font-weight:400;overflow:hidden;',
      'text-overflow:ellipsis;white-space:nowrap}',
      '.__fm_x{border:0;background:transparent;cursor:pointer;font-size:15px;color:#9ca3af;',
      'padding:2px 4px;border-radius:8px;line-height:1}',
      '.__fm_x:hover{background:rgba(0,0,0,.06);color:#374151}',
      '.__fm_mini{border:0;background:rgba(0,113,227,.1);color:#0071e3;cursor:pointer;',
      'font:11.5px/1 inherit;padding:5px 9px;border-radius:8px;white-space:nowrap;font-weight:600}',
      '.__fm_mini:hover{background:rgba(0,113,227,.18)}',
      '.__fm_view{display:flex;flex-direction:column;flex:1;min-height:0}',

      '.__fm_prow{padding:9px 14px;border-bottom:1px solid rgba(0,0,0,.045);cursor:pointer;transition:background .12s}',
      '.__fm_prow:hover{background:rgba(0,113,227,.08)}',
      '.__fm_pname{font-size:12.5px;font-weight:600;color:#111827;overflow:hidden;',
      'text-overflow:ellipsis;white-space:nowrap}',
      '.__fm_pmeta{display:flex;flex-wrap:wrap;gap:5px;margin-top:4px}',
      '.__fm_ptag{font-size:10.5px;padding:1px 7px;border-radius:8px;',
      'background:rgba(255,149,0,.14);color:#c2410c;white-space:nowrap}',
      '.__fm_ptag.ghost{background:rgba(0,0,0,.05);color:#6b7280}',

      '.__fm_search{padding:9px 12px;border-bottom:1px solid rgba(0,0,0,.06)}',
      '.__fm_input{width:100%;box-sizing:border-box;padding:8px 11px;border-radius:10px;',
      'border:1px solid rgba(0,0,0,.1);background:rgba(255,255,255,.85);',
      'font:12.5px/1.4 inherit;color:#1d1d1f;outline:none;transition:border-color .15s,box-shadow .15s}',
      '.__fm_input:focus{border-color:#0071e3;box-shadow:0 0 0 3px rgba(0,113,227,.13)}',
      '.__fm_hint{padding:6px 12px 0;font-size:10.5px;color:#9ca3af}',

      '.__fm_list{flex:1;overflow:auto;padding:4px 0 6px}',
      '.__fm_row{padding:9px 14px;border-bottom:1px solid rgba(0,0,0,.045);transition:background .12s}',
      '.__fm_row:last-child{border-bottom:0}',
      '.__fm_row:hover{background:rgba(0,113,227,.06)}',
      '.__fm_row.hit{background:rgba(255,214,10,.22)}',
      '.__fm_rowtop{display:flex;align-items:baseline;gap:8px}',
      '.__fm_ed{font-size:13px;font-weight:600;color:#111827;flex:1;min-width:0;',
      'overflow:hidden;text-overflow:ellipsis;white-space:nowrap}',
      '.__fm_cnt{font-size:11px;color:#6b7280;background:rgba(0,0,0,.05);padding:1px 7px;',
      'border-radius:9px;white-space:nowrap}',
      '.__fm_ranges{font-size:11.5px;color:#4b5563;margin-top:3px;line-height:1.55;word-break:break-word}',
      '.__fm_row.none .__fm_ed{color:#9ca3af;font-weight:400}',
      '.__fm_empty{padding:26px 16px;text-align:center;font-size:12px;color:#9ca3af;line-height:1.7}',

      // 跳转浮层
      '#__fm_jump{position:fixed;right:16px;bottom:66px;width:392px;z-index:2147483647;',
      'display:none;flex-direction:column;gap:10px;padding:14px;border-radius:16px;',
      'background:rgba(255,255,255,.75);',
      'backdrop-filter:blur(26px) saturate(180%);-webkit-backdrop-filter:blur(26px) saturate(180%);',
      'border:1px solid rgba(255,255,255,.8);box-shadow:0 14px 44px rgba(0,0,0,.18);',
      'font:13px/1.5 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;color:#1d1d1f}',
      '#__fm_jump.on{display:flex}',
      '.__fm_jrow{display:flex;gap:8px}',
      '.__fm_jbtn{border:0;border-radius:9px;padding:7px 14px;cursor:pointer;font:12.5px inherit;',
      'background:#0071e3;color:#fff;font-weight:600}',
      '.__fm_jbtn.ghost{background:rgba(0,0,0,.06);color:#374151;font-weight:400}',

      // 提示
      '#__fm_tip{position:fixed;right:16px;bottom:96px;z-index:2147483647;max-width:76vw;',
      'padding:9px 13px;border-radius:12px;background:rgba(28,28,32,.9);color:#fff;',
      'font:12.5px/1.5 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;',
      'box-shadow:0 6px 20px rgba(0,0,0,.26);word-break:break-all;',
      'opacity:0;transform:translateY(6px);pointer-events:none;transition:opacity .18s,transform .18s}',
      '#__fm_tip.on{opacity:1;transform:none}'
    ].join('');
    document.head.appendChild(st);
  }

  // ============ 区间聚合 ============
  // 把同一剪辑师的连续集号压成区间：[1,2,5,6,7] -> [[1,2],[5,7]]
  function toRanges(nums) {
    var out = [];
    nums.forEach(function (n) {
      var last = out[out.length - 1];
      if (last && n === last[1] + 1) { last[1] = n; }
      else { out.push([n, n]); }
    });
    return out;
  }

  function groupByEditor(items) {
    var map = {}, order = [];
    (items || []).forEach(function (it) {
      var ed = String(it.editor || '').trim();
      var key = ed || '未分配';
      if (!map[key]) { map[key] = []; order.push(key); }
      var n = parseInt(it.ep, 10);
      map[key].push(isNaN(n) ? null : n);
    });
    var groups = [];
    order.forEach(function (key) {
      var nums = (map[key] || []).filter(function (x) { return x !== null; })
        .sort(function (a, b) { return a - b; });
      // 去重，防止同一集号重复录入导致区间算错
      nums = nums.filter(function (v, i) { return i === 0 || v !== nums[i - 1]; });
      groups.push({
        editor: key,
        isNone: (key === '未分配'),
        ranges: toRanges(nums),
        count: nums.length
      });
    });
    // 按起始集号排序，方便对着集数进度看
    groups.sort(function (a, b) {
      var ra = a.ranges.length ? a.ranges[0][0] : 999999;
      var rb = b.ranges.length ? b.ranges[0][0] : 999999;
      return ra - rb;
    });
    return groups;
  }

  function fmtRanges(ranges) {
    if (!ranges.length) { return '—'; }
    return ranges.map(function (r) {
      return (r[0] === r[1]) ? ('第 ' + r[0] + ' 集') : ('第 ' + r[0] + '-' + r[1] + ' 集');
    }).join('，');
  }

  // ============ 渲染 ============
  function render() {
    var list = el('__fm_list');
    if (!list) { return; }
    var d = S.data;

    if (!d || !d.ok) {
      list.innerHTML = '<div class="__fm_empty">'
        + (d && d.message ? d.message : '未关联项目')
        + '<br><span style="font-size:11px;opacity:.8">从工作台项目卡片打开分秒帧即可关联</span>'
        + '</div>';
      return;
    }

    var groups = groupByEditor(d.items);
    var q = String(S.q || '').trim();

    if (q) {
      var isEp = /^\d{1,4}$/.test(q);
      groups = groups.filter(function (g) {
        if (isEp) {
          var ep = parseInt(q, 10);
          return g.ranges.some(function (r) { return ep >= r[0] && ep <= r[1]; });
        }
        return g.editor.toLowerCase().indexOf(q.toLowerCase()) >= 0;
      });
    }

    if (!groups.length) {
      list.innerHTML = '<div class="__fm_empty">'
        + (q ? '没有匹配的集号或人名' : '该项目还没有分集分配记录')
        + '</div>';
      return;
    }

    var html = '';
    groups.forEach(function (g) {
      html += '<div class="__fm_row' + (g.isNone ? ' none' : '') + '">'
        +   '<div class="__fm_rowtop">'
        +     '<span class="__fm_ed">' + esc(g.editor) + '</span>'
        +     '<span class="__fm_cnt">' + g.count + ' 集</span>'
        +   '</div>'
        +   '<div class="__fm_ranges">' + esc(fmtRanges(g.ranges)) + '</div>'
        + '</div>';
    });
    list.innerHTML = html;
  }

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function setHead(d) {
    var t = el('__fm_title');
    var s = el('__fm_sub');
    if (!t) { return; }
    if (d && d.ok) {
      t.textContent = d.project || '分集';
      t.title = d.project || '';
      var bits = [];
      if (d.count) { bits.push(d.count + ' 集有分配'); }
      if (d.department) { bits.push(d.department.replace('AI漫剧', '')); }
      if (d.custom_status) { bits.push(d.custom_status); }
      if (s) { s.textContent = bits.join(' · '); }
    } else {
      t.textContent = '分集';
      if (s) { s.textContent = ''; }
    }
  }

  // ============ 数据 ============
  function loadEpisodes(fmId, projectName) {
    var api = window.pywebview && window.pywebview.api;
    var list = el('__fm_list');
    if (!api || !api.get_episodes) {
      if (list) { list.innerHTML = '<div class="__fm_empty">桥未就绪，请重试</div>'; }
      return;
    }
    if (S.loading) { return; }
    S.loading = true;
    if (list) { list.innerHTML = '<div class="__fm_empty">加载中…</div>'; }

    // 不传 projectName 时优先后台用当前页面 URL 的项目ID 反查（用户无需知道 ID）
    var id = (fmId !== undefined) ? fmId : currentFmId();
    var pname = projectName || '';

    api.get_episodes(pname, id || '').then(function (d) {
      S.loading = false;
      S.data = d;
      setHead(d);
      render();
    }).catch(function (e) {
      S.loading = false;
      S.data = { ok: false, message: '加载失败: ' + (e && e.message ? e.message : e) };
      setHead(null);
      render();
    });
  }

  // 项目搜索
  function searchProjects(kw) {
    var api = window.pywebview && window.pywebview.api;
    var box = el('__fm_projlist');
    if (!api || !api.search_projects) {
      if (box) { box.innerHTML = '<div class="__fm_empty">桥未就绪</div>'; }
      return;
    }
    if (box) { box.innerHTML = '<div class="__fm_empty">搜索中…</div>'; }
    api.search_projects(kw || '', 40).then(function (d) {
      S.projItems = (d && d.items) || [];
      renderProjects(d);
    }).catch(function (e) {
      if (box) { box.innerHTML = '<div class="__fm_empty">搜索失败: ' + (e && e.message ? e.message : e) + '</div>'; }
    });
  }

  function renderProjects(d) {
    var box = el('__fm_projlist');
    if (!box) { return; }
    var items = S.projItems || [];
    if (!items.length) {
      box.innerHTML = '<div class="__fm_empty">没有匹配的项目</div>';
      return;
    }
    var html = '';
    items.forEach(function (p, idx) {
      var st = p.custom_status || '未设置';
      var ep = p.total_episodes ? (p.current_episodes + '/' + p.total_episodes + ' 集') : '';
      html += '<div class="__fm_prow" data-idx="' + idx + '">'
        +   '<div class="__fm_pname">' + esc(p.name) + '</div>'
        +   '<div class="__fm_pmeta">'
        +     '<span class="__fm_ptag">' + esc(st) + '</span>'
        +     (p.department ? '<span class="__fm_ptag ghost">' + esc(String(p.department).replace('AI漫剧', '')) + '</span>' : '')
        +     (ep ? '<span class="__fm_ptag ghost">' + esc(ep) + '</span>' : '')
        +   '</div>'
        + '</div>';
    });
    box.innerHTML = html;
    // 事件绑定（避免拼 onclick 时的转义风险）
    var rows = box.querySelectorAll('.__fm_prow');
    for (var i = 0; i < rows.length; i++) {
      rows[i].onclick = function () {
        var idx = parseInt(this.getAttribute('data-idx'), 10);
        var p = S.projItems[idx];
        if (!p) { return; }
        setView('eps');
        loadEpisodes('', p.name);   // 直接按项目名查，不依赖分秒帧ID
        toast('已切到：' + p.name);
      };
    }
  }

  // 视图切换：分集 / 项目搜索
  function setView(v) {
    S.view = v;
    var epsBox = el('__fm_view_eps');
    var projBox = el('__fm_view_proj');
    var btn = el('__fm_switch');
    if (epsBox) { epsBox.style.display = (v === 'eps') ? '' : 'none'; }
    if (projBox) { projBox.style.display = (v === 'proj') ? '' : 'none'; }
    if (btn) { btn.textContent = (v === 'proj') ? '↩ 返回' : '⇄ 换项目'; }
    var q = el('__fm_q');
    if (q) {
      q.value = '';
      q.placeholder = (v === 'proj') ? '输入项目名模糊搜索' : '集号 / 人名';
      try { q.focus(); } catch (e) {}
    }
    var hint = el('__fm_hint');
    if (hint) {
      hint.textContent = (v === 'proj')
        ? '搜项目名（制作中的排前面），点一行就看它的分集'
        : '输入 12 查集号；输入姓名查该人所有集；在分秒帧里切项目会自动跟随';
    }
    S.q = '';
    S.projQ = '';
    if (v === 'proj') {
      searchProjects('');
    }
  }

  // 自动跟随：分秒帧内切项目（Next.js 走 history API）也要换数据
  function hookLocation() {
    if (window.__fmLocHooked) { return; }
    window.__fmLocHooked = true;

    function onChange() {
      var id = currentFmId();
      if (id === S.lastUrlId) { return; }
      S.lastUrlId = id;
      if (S.panelOpen && S.view === 'eps') {
        loadEpisodes();   // 传 undefined → 内部重新读当前页项目ID
      }
    }

    ['pushState', 'replaceState'].forEach(function (m) {
      var orig = history[m];
      if (typeof orig !== 'function') { return; }
      history[m] = function () {
        var r = orig.apply(this, arguments);
        setTimeout(onChange, 80);
        return r;
      };
    });
    window.addEventListener('popstate', function () { setTimeout(onChange, 80); });
    window.addEventListener('hashchange', function () { setTimeout(onChange, 80); });
    // 兜底：有些框架不走 history API，低频轮询
    setInterval(onChange, 1500);
  }

  // ============ 分集面板 ============
  function buildPanel() {
    if (el('__fm_panel')) { return; }
    var p = document.createElement('div');
    p.id = '__fm_panel';
    p.innerHTML =
        '<div class="__fm_head">'
      +   '<div style="flex:1;min-width:0">'
      +     '<div class="__fm_title" id="__fm_title">分集</div>'
      +     '<div class="__fm_sub" id="__fm_sub"></div>'
      +   '</div>'
      +   '<button class="__fm_mini" id="__fm_switch">⇄ 换项目</button>'
      +   '<button class="__fm_x" id="__fm_close">✕</button>'
      + '</div>'
      + '<div class="__fm_search">'
      +   '<input class="__fm_input" id="__fm_q" placeholder="集号 / 人名">'
      +   '<div class="__fm_hint" id="__fm_hint">输入 12 查集号；输入姓名查该人所有集</div>'
      + '</div>'
      + '<div class="__fm_view" id="__fm_view_eps">'
      +   '<div class="__fm_list" id="__fm_list"></div>'
      + '</div>'
      + '<div class="__fm_view" id="__fm_view_proj" style="display:none;flex:1;min-height:0">'
      +   '<div class="__fm_list" id="__fm_projlist"></div>'
      + '</div>';
    document.body.appendChild(p);

    p.querySelector('#__fm_close').onclick = function () { togglePanel(false); };
    p.querySelector('#__fm_switch').onclick = function () {
      setView(S.view === 'proj' ? 'eps' : 'proj');
    };

    var input = p.querySelector('#__fm_q');
    var timer = null;
    input.oninput = function () {
      var v = this.value;
      if (S.view === 'proj') {
        S.projQ = v;
        clearTimeout(timer);
        timer = setTimeout(function () { searchProjects(S.projQ); }, 280);
        return;
      }
      S.q = v;
      render();
    };
    input.onkeydown = function (e) {
      if (e.key !== 'Enter') { return; }
      if (S.view === 'proj') {
        clearTimeout(timer);
        searchProjects(this.value);
      }
    };
  }

  function togglePanel(force) {
    buildPanel();
    var p = el('__fm_panel');
    var btn = el('__fm_btn_eps');
    if (!p) { return; }
    var willOpen = (force === undefined) ? !p.classList.contains('on') : !!force;
    if (willOpen) {
      p.classList.add('on');
      if (btn) { btn.classList.add('on'); }
      S.panelOpen = true;
      // 每次打开都重新取，跟着当前页面项目走
      S.lastUrlId = currentFmId();
      setView('eps');
      loadEpisodes();
    } else {
      p.classList.remove('on');
      if (btn) { btn.classList.remove('on'); }
      S.panelOpen = false;
    }
  }

  // ============ 跳转浮层 ============
  function buildJump() {
    if (el('__fm_jump')) { return; }
    var j = document.createElement('div');
    j.id = '__fm_jump';
    j.innerHTML =
        '<div style="font-size:12.5px;font-weight:600">跳转到分秒帧链接</div>'
      + '<input class="__fm_input" id="__fm_jump_url" placeholder="https://app.mediatrack.cn/projects/…">'
      + '<div class="__fm_jrow">'
      +   '<button class="__fm_jbtn" id="__fm_jump_ok">打开</button>'
      +   '<button class="__fm_jbtn ghost" id="__fm_jump_cancel">取消</button>'
      + '</div>'
      + '<div style="font-size:10.5px;color:#9ca3af">只支持 mediatrack.cn 的地址</div>';
    document.body.appendChild(j);

    var input = j.querySelector('#__fm_jump_url');
    j.querySelector('#__fm_jump_ok').onclick = function () {
      var u = String(input.value || '').trim();
      if (!u) { return; }
      if (!/^https?:\/\/([\w.-]+\.)?mediatrack\.cn(\/|$)/i.test(u)) {
        toast('只支持 mediatrack.cn 的链接');
        return;
      }
      location.href = u;
    };
    j.querySelector('#__fm_jump_cancel').onclick = function () { toggleJump(false); };
    input.onkeydown = function (e) {
      if (e.key === 'Enter') { j.querySelector('#__fm_jump_ok').click(); }
    };
  }

  function toggleJump(force) {
    buildJump();
    var j = el('__fm_jump');
    if (!j) { return; }
    var willOpen = (force === undefined) ? !j.classList.contains('on') : !!force;
    if (willOpen) {
      togglePanel(false);
      j.classList.add('on');
      var input = el('__fm_jump_url');
      if (input) {
        input.value = location.href || '';
        setTimeout(function () { input.focus(); input.select(); }, 30);
      }
      S.jumpOpen = true;
    } else {
      j.classList.remove('on');
      S.jumpOpen = false;
    }
  }

  // ============ 复制链接 ============
  function copyLink() {
    var u = location.href;
    var done = false;
    var timer = setTimeout(function () {
      if (done) { return; }
      done = true;
      fallbackCopy();
    }, 1500);

    function fallbackCopy() {
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(u).then(
            function () { toast('已复制：' + u); },
            function () { manualCopy(); }
          );
        } else { manualCopy(); }
      } catch (e) { manualCopy(); }
    }
    function manualCopy() {
      var ta = document.createElement('textarea');
      ta.value = u;
      ta.style.cssText = 'position:fixed;left:-9999px;top:0';
      document.body.appendChild(ta);
      ta.select();
      var ok = false;
      try { ok = document.execCommand('copy'); } catch (e) {}
      document.body.removeChild(ta);
      toast(ok ? ('已复制：' + u) : '复制失败，请手动选中地址');
    }

    try {
      if (window.pywebview && window.pywebview.api && window.pywebview.api.copy_clipboard) {
        window.pywebview.api.copy_clipboard(u).then(function (r) {
          if (done) { return; }
          done = true;
          clearTimeout(timer);
          if (r && r.ok) { toast('已复制：' + u); }
          else { fallbackCopy(); }
        }).catch(function () {
          if (done) { return; }
          done = true;
          clearTimeout(timer);
          fallbackCopy();
        });
        return;
      }
    } catch (e) {}
    if (!done) { done = true; clearTimeout(timer); }
    fallbackCopy();
  }

  // ============ 工具条 ============
  function buildBar() {
    if (el('__fm_bar')) { return; }
    var bar = document.createElement('div');
    bar.id = '__fm_bar';
    bar.innerHTML =
        '<div id="__fm_up"></div>'
      + '<button class="__fm_btn" id="__fm_btn_eps">📋 分集</button>'
      + '<button class="__fm_btn" id="__fm_btn_copy">🔗 复制</button>'
      + '<button class="__fm_btn" id="__fm_btn_jump">🧭 跳转</button>';
    document.body.appendChild(bar);

    var tip = document.createElement('div');
    tip.id = '__fm_tip';
    document.body.appendChild(tip);

    el('__fm_btn_eps').onclick = function () { togglePanel(); };
    el('__fm_btn_copy').onclick = copyLink;
    el('__fm_btn_jump').onclick = function () { toggleJump(); };
  }

  // ============ 上传进度 ============

  function createUploadTracker() {
    var batch='',selected=new Map(),requests=new Map(),parts=new Map(),commits=new Set(),failed=new Set(),enumerating=false;
    function pending(){return selected.size>commits.size||enumerating;}
    function beginSelection(){if(!pending()&&!requests.size){selected.clear();parts.clear();commits.clear();failed.clear();batch=Date.now()+'-'+Math.random().toString(36).slice(2);}enumerating=true;}
    function endSelection(){enumerating=false;}
    function select(files){
      if(!files.length)return;
      if(!pending() && requests.size===0){selected.clear();parts.clear();commits.clear();failed.clear();batch=Date.now()+'-'+Math.random().toString(36).slice(2);}
      for(var file of files)selected.set([file.webkitRelativePath||file.name,file.size,file.lastModified].join('|'),Number(file.size)||0);
    }
    function identify(url,method){
      try{
        var parsed=new URL(url,'https://app.mediatrack.cn/');
        var key=parsed.origin+parsed.pathname;
        var part=parsed.searchParams.get('partNumber')||parsed.searchParams.get('partnumber');
        var upload=parsed.searchParams.get('uploadId')||parsed.searchParams.get('uploadid');
        return {key:key,part:part,upload:upload,commit:method==='POST'&&!!upload};
      }catch(_){return null;}
    }
    function begin(id,url,method,size){
      var meta=identify(url,method);
      if(!meta||!(method==='PUT'||meta.commit))return false;
      meta.size=Number(size)||0;meta.loaded=0;
      requests.set(id,meta);return true;
    }
    function progress(id,loaded,total){
      var item=requests.get(id);if(item){item.loaded=Number(loaded)||0;if(total)item.size=Number(total);}
    }
    function end(id,status){
      var item=requests.get(id);if(!item)return;
      requests.delete(id);
      if(status>=200&&status<300){
        failed.delete(item.key);
        if(item.part)parts.set(item.key+'|'+item.upload+'|'+item.part,item.size);
        else if(item.commit||!item.upload){
          commits.add(item.key);
          if(!item.commit)parts.set(item.key,item.size);
        }
      }else failed.add(item.key);
    }
    function snapshot(){
      var total=Array.from(selected.values()).reduce((s,n)=>s+n,0);
      var loaded=Array.from(parts.values()).reduce((s,n)=>s+n,0);
      var working=new Set();
      for(var item of requests.values()){loaded+=item.loaded;working.add(item.key);}
      var done=Math.min(selected.size,commits.size), running=working.size;
      return {active:requests.size,loaded:Math.min(loaded,total||loaded),total:total,
        queue:{batch:batch,total:selected.size,done:done,running:running,enumerating:enumerating,
          pending:Math.max(0,selected.size-done-running),failed:failed.size,
          complete:!enumerating&&selected.size>0&&done===selected.size&&requests.size===0&&failed.size===0}};
    }
    return {select:select,beginSelection:beginSelection,endSelection:endSelection,begin:begin,progress:progress,end:end,snapshot:snapshot};
  }
  var upTracker=createUploadTracker(), lastUpSent=0, bridgeBusy=false, reportPending=false, upLive=true;
  function upSummary(){return upTracker.snapshot();}
  function upPaint(){
    var box=el('__fm_up');if(!box)return;
    var s=upSummary(),q=s.queue;
    box.style.display=q.total?'block':'none';
    box.textContent=q.complete?'全部 '+q.total+' 项上传完成':
      '⬆ 上传 '+q.done+'/'+q.total+(q.failed?' · '+q.failed+' 项待重试':q.pending?' · 等待 '+q.pending+' 项':'');
  }
  function upReport(force){
    if(!upLive)return;
    var now=Date.now();
    upPaint();
    if(bridgeBusy){reportPending=true;return;}
    if(!force&&now-lastUpSent<700)return;
    if(!window.pywebview?.api?.upload_report)return;
    lastUpSent=now;bridgeBusy=true;
    Promise.resolve(window.pywebview.api.upload_report(JSON.stringify(upSummary())))
      .catch(function(){})
      .finally(function(){bridgeBusy=false;if(reportPending){reportPending=false;setTimeout(()=>upReport(true),120);}});
  }
  function hookUpload(){
    if(window.__fmUploadHook)return;
    window.__fmUploadHook=true;
    document.addEventListener('change',function(e){
      if(e.target?.type==='file'){upTracker.select(Array.from(e.target.files||[]));upReport(true);}
    },true);
    document.addEventListener('drop',function(e){
      var items=Array.from(e.dataTransfer?.items||[]);
      var entries=items.map(item=>item.webkitGetAsEntry?.()).filter(Boolean);
      if(!entries.some(entry=>entry.isDirectory)){
        upTracker.select(Array.from(e.dataTransfer?.files||[]));upReport(true);return;
      }
      // 文件夹可能分多次返回目录项。枚举未结束时不能把最先上传的一集视为整批完成。
      upTracker.beginSelection();upReport(true);
      function visit(entry,path){
        if(entry.isFile)return new Promise((resolve,reject)=>entry.file(file=>{
          upTracker.select([{name:file.name,size:file.size,lastModified:file.lastModified,webkitRelativePath:path+file.name}]);
          upReport(false);resolve();
        },reject));
        var reader=entry.createReader();
        async function readAll(){
          while(true){
            var batch=await new Promise((resolve,reject)=>reader.readEntries(resolve,reject));
            if(!batch.length)return;
            await Promise.all(batch.map(child=>visit(child,path+entry.name+'/')));
          }
        }
        return readAll();
      }
      Promise.all(entries.map(entry=>visit(entry,''))).then(()=>{
        upTracker.endSelection();upReport(true);
      }).catch(()=>{upReport(true);toast('部分文件夹无法读取，暂不能确认整批上传完成');});
    },true);
    window.addEventListener('pagehide',()=>{upLive=false;clearInterval(upHeartbeat);});
    var XO=XMLHttpRequest.prototype.open, XS=XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.open=function(method,url){
      this.__fmId='u'+Math.random().toString(36).slice(2);
      this.__fmMethod=String(method).toUpperCase();this.__fmUrl=String(url);
      return XO.apply(this,arguments);
    };
    XMLHttpRequest.prototype.send=function(body){
      var xhr=this,id=xhr.__fmId,method=xhr.__fmMethod;
      var sized=body instanceof Blob || body instanceof ArrayBuffer || ArrayBuffer.isView(body);
      if((sized||method==='POST'&&/[?&]upload[Ii]d=/.test(xhr.__fmUrl||''))&&upTracker.begin(id,xhr.__fmUrl,method,body?.size||body?.byteLength)){
        upReport(true);
        if(xhr.upload)xhr.upload.addEventListener('progress',function(e){upTracker.progress(id,e.loaded,e.total);upReport(false);});
        xhr.addEventListener('loadend',function(){upTracker.end(id,xhr.status);upReport(true);},{once:true});
      }
      try{return XS.apply(this,arguments);}catch(e){upTracker.end(id,0);upReport(true);throw e;}
    };
    var nativeFetch=window.fetch;
    if(nativeFetch)window.fetch=function(resource,options){
      options=options||{};
      var method=String(options.method||resource.method||'GET').toUpperCase();
      var url=typeof resource==='string'?resource:resource.url;
      var body=options.body,id='f'+Math.random().toString(36).slice(2);
      var known=body instanceof Blob || body instanceof ArrayBuffer || ArrayBuffer.isView(body) || (method==='POST'&&/[?&]upload[Ii]d=/.test(url||''));
      var watched=known&&upTracker.begin(id,url,method,body?.size||body?.byteLength);
      if(watched)upReport(true);
      return nativeFetch.apply(this,arguments).then(function(response){
        if(watched){upTracker.end(id,response.status);upReport(true);}return response;
      },function(error){if(watched){upTracker.end(id,0);upReport(true);}throw error;});
    };
    var upHeartbeat=setInterval(()=>{if(upSummary().queue.total)upReport(false);},1100);
  }
  // ============ 初始化 ============
  injectStyle();
  buildBar();
  hookUpload();
  hookLocation();
})();