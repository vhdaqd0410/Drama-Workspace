// ===== 分秒帧板块（待办清单）=====
// 业务口径（用户确定）：除二部以外的项目全部要传分秒帧。
//   进行中（active_statuses）→ 列在最上面，未填上传地址的高亮提示补填。
//   已完成 → 折叠区，默认收起。
//
// 为什么不用 iframe：实测 iframe 里点登录必定跳系统浏览器（跨域 iframe 的 window.open
// 冒泡到顶层 WebView，pywebview 把它交给 webbrowser.open）。全局改掉又会把主窗口 14 处
// window.open 一起带走。所以登录/上传统一走软件内独立窗口（实测可正常登录，cookie 持久）。

(function () {
  var state = {
    active: [],
    stale: [],
    completed: [],
    stats: {},
    keyword: '',
    onlyMissing: false,
    showCompleted: false,
    showStale: false,
    currentUrl: '',
    projectName: ''
  };
  window._fmState = state;

  function el(id) { return document.getElementById(id); }

  const esc = WB.escHtml;
  const wrongAddress = '这里只允许分秒帧网址，请粘贴上传项目页。分享链接请在「本轮审阅」中填写';

  function isFmUrl(url) {
    try {
      var u = new URL(url);
      return u.protocol === 'https:' && !u.username && !u.password && !u.port &&
        /(^|\.)mediatrack\.cn$/i.test(u.hostname) && !/(^|[\/\\])reviews([\/\\]|$)/i.test(decodeURIComponent(u.pathname));
    } catch (e) { return false; }
  }

  // 部门是否被排除（与后端 exclude_dept_keywords 一致）
  function deptExcluded(dept) {
    var kw = (window._fmCfg && window._fmCfg.exclude_dept_keywords) || ['二部'];
    var d = String(dept || '');
    if (!d.trim()) return false;
    for (var i = 0; i < kw.length; i++) {
      if (kw[i] && d.indexOf(kw[i]) >= 0) return true;
    }
    return false;
  }
  window.fmDeptExcluded = deptExcluded;

  async function ensureCfg() {
    if (window._fmCfg) return window._fmCfg;
    try {
      var d = await api('GET', '/api/fenmiaozhen/config');
      if (d && d.ok) window._fmCfg = d;
    } catch (e) {}
    return window._fmCfg || {};
  }

  let loadSeq = 0;
  window.fmLoadList = async function () {
    const seq = ++loadSeq;
    await ensureCfg();
    if (seq !== loadSeq) return;
    var wrap = el('fmListWrap');
    if (wrap && !state.active.length && !state.completed.length) {
      wrap.innerHTML = '<div class="fm-empty">正在加载…</div>';
    }
    try {
      var d = await api('GET', '/api/fenmiaozhen/board');
      if (seq !== loadSeq) return;
      if (!d || !d.ok) throw new Error((d && d.msg) || '接口返回失败');
      state.active = d.active || [];
      state.stale = d.stale || [];
      state.completed = d.completed || [];
      state.stats = d.stats || {};
    } catch (e) {
      if (seq !== loadSeq) return;
      if (wrap) wrap.innerHTML = '<div class="fm-empty">加载失败: ' + esc(e.message) + '</div>';
      return;
    }
    window.fmRenderList();
  };

  window.fmFilterList = function () {
    var inp = el('fmSearch');
    state.keyword = ((inp && inp.value) || '').trim().toLowerCase();
    window.fmRenderList();
  };

  window.fmToggleOnlyMissing = function (chk) {
    state.onlyMissing = !!(chk && chk.checked);
    window.fmRenderList();
  };

  window.fmToggleCompleted = function () {
    state.showCompleted = !state.showCompleted;
    window.fmRenderList();
  };

  window.fmToggleStale = function () {
    state.showStale = !state.showStale;
    window.fmRenderList();
  };

  // 状态标签：颜色直接复用主页 badge 配色（.badge.xxx），保证两边一致
  function statusTag(status) {
    var s = String(status || '').trim();
    if (!s) return '<span class="fm-tag">未设置</span>';
    var cls = 'default';
    try {
      if (typeof getBadge === 'function') {
        var b = getBadge(s);
        if (b && b.cls) cls = b.cls;
      }
    } catch (e) {}
    return '<span class="badge ' + cls + '">' + esc(WB.flow.label({custom_status:s})) + '</span>';
  }

  // 部门标签
  function deptTag(dept) {
    var d = String(dept || '').replace(/^AI漫剧/, '');
    if (!d) return '<span class="fm-tag dept">—</span>';
    return '<span class="fm-tag dept" title="' + esc(dept) + '">' + esc(d) + '</span>';
  }

  function rowHtml(it, mode) {
    var miss = !it.has_link;
    var cls = 'fm-row' + (mode === 'stale' ? ' is-stale' : (miss ? ' is-miss' : ' is-ok'));
    var nameArg = esc(JSON.stringify(it.name));

    var flag;
    if (mode === 'stale') {
      flag = '<span class="fm-flag stale">目录失效</span>';
    } else if (miss) {
      flag = '<span class="fm-flag miss">✕ 未填</span>';
    } else {
      flag = '<span class="fm-flag ok">✓ 已配</span>';
    }

    var acts = '';
    if (mode !== 'stale') {
      if (miss) {
        acts = '<button class="btn btn-sm btn-primary" onclick="fmSetLink(' + nameArg + ')">填写上传地址</button>';
      } else {
        acts = '<button class="btn btn-sm btn-primary" onclick="fmOpenFor(' + nameArg + ')">上传项目页</button>'
             + '<button class="btn btn-sm" onclick="fmSetLink(' + nameArg + ')">编辑</button>'
             + '<button class="btn btn-sm" onclick="fmRemoveLink(' + nameArg + ')">移除</button>';
      }
    }

    if (mode === 'active' && it.review_round) {
      var title = '第' + it.review_round + '轮' + (it.custom_status === '修改中' ? '批注' : '审阅');
      acts = '<button class="btn btn-sm" onclick="WB.fmReview.open(' + nameArg + ')">' + esc(title) + '</button>' + acts;
    }

    // 项目名可点击 → 回首页定位并高亮
    return '<div class="' + cls + '">'
      +   '<a class="fm-row-name" title="' + esc(it.name) + '（点击回到首页定位）" '
      +      'onclick="fmJumpTo(' + nameArg + ')">' + esc(it.name) + '</a>'
      +   '<div>' + deptTag(it.department) + '</div>'
      +   '<div>' + statusTag(it.custom_status) + '</div>'
      +   '<div>' + flag + '</div>'
      +   '<div class="fm-row-acts">' + acts + '</div>'
      + '</div>';
  }

  // 点击项目名 → 主页定位 + 高亮
  window.fmJumpTo = function (name) {
    if (typeof jumpToProject === 'function') {
      jumpToProject(name);
    } else if (typeof switchTab === 'function') {
      switchTab('dashboard');
    }
  };

  window.fmRenderList = function () {
    var wrap = el('fmListWrap');
    if (!wrap) return;

    var kw = state.keyword;
    function match(x) {
      if (!kw) return true;
      return String(x.name).toLowerCase().indexOf(kw) >= 0
          || String(x.department || '').toLowerCase().indexOf(kw) >= 0;
    }

    var act = state.active.filter(match);
    if (state.onlyMissing) act = act.filter(function (x) { return !x.has_link; });
    var done = state.completed.filter(match);

    var st = el('fmStatus');
    var s = state.stats || {};
    if (st) {
      st.textContent = '进行中 ' + (s.active || 0) + ' 个'
        + (s.missing ? '（未填上传地址 ' + s.missing + ' 个）' : '')
        + (s.stale ? ' · 目录失效 ' + s.stale + ' 个' : '')
        + ' · 已完成 ' + (s.completed || 0) + ' 个';
    }

    var html = '';

    // 顶部工具条
    html += '<div class="fm-tools">'
      + '<label class="fm-chk"><input type="checkbox" id="fmOnlyMissing" '
      + (state.onlyMissing ? 'checked' : '')
      + ' onchange="fmToggleOnlyMissing(this)"> 只看未填上传地址</label>'
      + '<span class="fm-tools-tip">勾选后只筛选进行中的项目</span>'
      + '</div>';

    const review = it => it.review_round || it.custom_status === '待提交审核';
    const waiting = act.filter(review).sort((a, b) =>
      Number(a.has_link)-Number(b.has_link) || WB.flow.rank(a)-WB.flow.rank(b));
    const other = act.filter(it => !review(it));
    const group = (title, items) => '<div class="fm-sec-head">' + title +
      '<span class="fm-sec-count">' + items.length + '</span></div>' +
      items.map(it => rowHtml(it, 'active')).join('');
    html += group('送审与修改', waiting);
    if (!waiting.length) {
      html += '<div class="fm-empty-sm">' + (kw || state.onlyMissing ? '没有匹配的送审项目' : '当前没有待送审、审核或修改中的项目') + '</div>';
    }
    if (other.length) html += group('其他进行中项目', other);

    // 目录失效（僵尸记录）：单独折叠，不进主清单
    var stale = (state.stale || []).filter(match);
    var staleTotal = stale.length;
    if (staleTotal) {
      html += '<div class="fm-sec-head fm-sec-fold" onclick="fmToggleStale()">'
        + '<span class="fm-fold-arrow">' + (state.showStale ? '▼' : '▶') + '</span>'
        + '⚠️ 目录失效<span class="fm-sec-count">' + staleTotal + '</span>'
        + '<span class="fm-sec-hint">点击' + (state.showStale ? '收起' : '展开') + '</span>'
        + '</div>';
      if (state.showStale) {
        html += '<div class="fm-sec-note">这些项目在数据库里还有记录（状态停在审核环节），但在磁盘上已经找不到目录，'
          + '可能是已删除或改过名。不计入待传清单；确认废弃后可到首页把它们改成「已完成」。</div>';
        stale.forEach(function (it) { html += rowHtml(it, 'stale'); });
      }
    }

    // 已完成（折叠）
    html += '<div class="fm-sec-head fm-sec-fold" onclick="fmToggleCompleted()">'
      + '<span class="fm-fold-arrow">' + (state.showCompleted ? '▼' : '▶') + '</span>'
      + '✅ 已完成<span class="fm-sec-count">' + done.length + '</span>'
      + '<span class="fm-sec-hint">点击' + (state.showCompleted ? '收起' : '展开') + '</span>'
      + '</div>';
    if (state.showCompleted) {
      if (!done.length) {
        html += '<div class="fm-empty-sm">没有已完成项目</div>';
      } else {
        done.forEach(function (it) { html += rowHtml(it, 'done'); });
      }
    }

    wrap.innerHTML = html;
  };

  // 打开某个项目的分秒帧（独立窗口 + 复制成片目录）
  window.fmOpenFor = function (name) {
    var it = (state.active || []).concat(state.completed || [], state.stale || [])
      .filter(function (x) { return x.name === name; })[0];
    if (!it || !it.url) { window.fmSetLink(name); return; }
    state.currentUrl = it.url;
    state.projectName = name;
    var pn = el('fmProjName');
    if (pn) pn.textContent = '· ' + name;
    window.fmOpenWindow(it.url, name);
  };

  window.fmSetLink = async function (name) {
    var all = (state.active || []).concat(state.completed || [], state.stale || []);
    var cur = (all.filter(function (x) { return x.name === name; })[0] || {}).url || '';
    var u = prompt('请输入「' + name + '」在分秒帧的上传项目页地址：\n（打开分秒帧项目页后，复制地址栏网址）',
                   cur || 'https://app.mediatrack.cn/');
    if (!u) return;
    u = u.trim();
    if (!isFmUrl(u)) { toast(wrongAddress, 'error'); return; }
    try {
      var r = await api('POST', '/api/fenmiaozhen/link/' + encodeURIComponent(name), { url: u });
      if (r && r.ok) {
        toast('已保存上传地址', 'success');
        window.fmLoadList();
      } else {
        toast((r && r.msg) || '保存失败', 'error');
      }
    } catch (e) { toast('保存失败: ' + e.message, 'error'); }
  };

  window.fmRemoveLink = async function (name) {
    if (!confirm('确认移除「' + name + '」的上传地址？本轮审阅记录将保留。')) return;
    try {
      var r = await api('DELETE', '/api/fenmiaozhen/link/' + encodeURIComponent(name));
      if (r && r.ok) { toast('已移除', 'success'); window.fmLoadList(); }
      else toast('移除失败', 'error');
    } catch (e) { toast('移除失败: ' + e.message, 'error'); }
  };

  // 打开软件内独立窗口（桌面版）；浏览器访问时新标签页
  window.fmOpenWindow = function (url, project) {
    var target = url || state.currentUrl || 'https://app.mediatrack.cn/';
    var proj = project || state.projectName || '';
    var title = '分秒帧' + (proj ? ' - ' + proj : '');
    if (!isFmUrl(target)) target = 'https://app.mediatrack.cn/';

    if (!window.__IS_DESKTOP__) {
      window.open(target, '_blank');
      return;
    }
    fetch('/api/_self/fenmiaozhen', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url: target, title: title, project: proj })
    }).then(function (r) { return r.json(); }).then(function (d) {
      if (d && d.ok) {
        toast(d.path_copied
          ? '✅ 已打开分秒帧窗口，成片目录路径已复制（上传时 Ctrl+V 定位）'
          : '✅ 已打开分秒帧窗口（未找到成片目录，路径未复制）',
          'success', 5000);
      } else {
        toast((d && d.message) || '打开失败', 'error');
      }
    }).catch(function (e) { toast('打开失败: ' + e.message, 'error'); });
  };

  window.fmOpenInBrowser = function () {
    window.open(state.currentUrl || 'https://app.mediatrack.cn/', '_blank');
  };

  window.fmTabEnter = function () { window.fmLoadList(); };

  // 从项目卡片进来：确保有链接后直接开独立窗口
  window.fmOpenForProject = async function (name) {
    var enc = encodeURIComponent(name);
    var url = '';
    try {
      var d = await api('GET', '/api/fenmiaozhen/link/' + enc);
      if (d && d.ok && d.has_link) url = d.url;
    } catch (e) { toast(e.message, 'error'); return false; }

    if (!url) {
      var entered = prompt('🔗 请输入「' + name + '」在分秒帧的上传项目页地址：', 'https://app.mediatrack.cn/');
      if (!entered) return false;
      entered = entered.trim();
      if (!isFmUrl(entered)) { toast(wrongAddress, 'error'); return false; }
      try {
        var saved = await api('POST', '/api/fenmiaozhen/link/' + enc, { url: entered });
        if (!(saved && saved.ok)) {
          toast((saved && saved.msg) || '链接保存失败', 'error');
          return false;
        }
        url = saved.url;
      } catch (e) {
        toast('链接保存失败: ' + e.message, 'error');
        return false;
      }
    }

    state.currentUrl = url;
    state.projectName = name;
    if (typeof switchTab === 'function') switchTab('fenmiaozhen');
    window.fmOpenWindow(url, name);
    return true;
  };

  // 兼容旧调用方，只用于上传入口
  // 返回 true=已有链接，false=用户取消
  window.fmEnsureLink = async function (name) {
    await ensureCfg();
    try {
      var d = await api('GET', '/api/fenmiaozhen/link/' + encodeURIComponent(name));
      if (d && d.ok && d.has_link) return true;
    } catch (e) {}
    var entered = prompt('⚠️ 该项目要传分秒帧，但还没有上传地址。\n\n'
      + '请粘贴「' + name + '」在分秒帧的上传项目页地址：', 'https://app.mediatrack.cn/');
    if (!entered) return false;
    entered = entered.trim();
    if (!isFmUrl(entered)) {
      toast(wrongAddress, 'error');
      return false;
    }
    try {
      var r = await api('POST', '/api/fenmiaozhen/link/' + encodeURIComponent(name), { url: entered });
      if (r && r.ok) {
        toast('✅ 上传项目页已保存', 'success');
        return true;
      }
      toast((r && r.msg) || '保存失败', 'error');
    } catch (e) { toast('保存失败: ' + e.message, 'error'); }
    return false;
  };
})();