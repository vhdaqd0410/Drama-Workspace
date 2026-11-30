// ===== 交付模板选择弹窗 =====
// 场景：项目状态改为「待交付」时，让用户选用哪个交付模板，再把该模板复制到项目目录。
// 为什么不让后端按部门自动选：
//   部门规则能覆盖大多数情况，但用户实际会遇到例外（同一部门不同项目用不同模板），
//   与其让她反复改配置，不如每次交付时给一次明确选择。
//   所以自动推荐（按部门匹配）会高亮标出，但最终由用户点。

(function () {
  var S = { el: null, project: '', items: [], resolve: null, busy: false };

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function close(result) {
    if (S.el && S.el.parentNode) S.el.parentNode.removeChild(S.el);
    S.el = null;
    S.busy = false;
    var cb = S.resolve;
    S.resolve = null;
    if (typeof cb === 'function') cb(result);
  }

  function ensureEl() {
    if (S.el) return S.el;
    var mask = document.createElement('div');
    mask.className = 'dtm-mask';
    mask.innerHTML = '<div class="dtm-box" id="dtmBox"></div>';
    document.body.appendChild(mask);
    mask.addEventListener('click', function (e) {
      if (e.target === mask) close(null);   // 点遮罩=取消（不改状态）
    });
    S.el = mask;
    return mask;
  }

  function render() {
    var box = S.el.querySelector('#dtmBox');
    if (!box) return;
    var html = '';
    html += '<div class="dtm-head">'
      +   '<div class="dtm-title">选择交付模板</div>'
      +   '<div class="dtm-sub">' + esc(S.project) + '</div>'
      +   '<button class="dtm-x" id="dtmClose">✕</button>'
      + '</div>';
    html += '<div class="dtm-body">';
    if (!S.items.length) {
      html += '<div class="dtm-empty">还没有配置交付模板<br>'
        + '<span style="font-size:11.5px">去「设置 → 📦 部门交付模板」里添加</span></div>';
    } else {
      S.items.forEach(function (it, i) {
        var tag = it.is_default ? '<span class="dtm-tag rec">推荐</span>' : '';
        var ex = it.exists ? '<span class="dtm-tag ex">已存在</span>' : '';
        var dept = (it.departments || []).join('、');
        html += '<div class="dtm-item' + (it.is_default ? ' rec' : '') + '" data-idx="' + i + '">'
          +   '<div class="dtm-row1">'
          +     '<span class="dtm-name">' + esc(it.folder_name || '模板') + '</span>'
          +     tag + ex
          +   '</div>'
          +   '<div class="dtm-path">' + esc(it.source) + '</div>'
          +   (dept ? '<div class="dtm-dept">适用部门：' + esc(dept) + '</div>' : '')
          + '</div>';
      });
    }
    html += '</div>';
    html += '<div class="dtm-foot">'
      +   '<span class="dtm-hint">' + (S.items.length ? '点一个模板即复制到项目目录' : '') + '</span>'
      +   '<button class="btn btn-sm" id="dtmCancel">取消（不改状态）</button>'
      + '</div>';
    box.innerHTML = html;

    box.querySelector('#dtmClose').onclick = function () { close(null); };
    box.querySelector('#dtmCancel').onclick = function () { close(null); };
    var rows = box.querySelectorAll('.dtm-item');
    for (var i = 0; i < rows.length; i++) {
      rows[i].onclick = function () {
        if (S.busy) return;
        var idx = parseInt(this.getAttribute('data-idx'), 10);
        var it = S.items[idx];
        if (!it) return;
        S.busy = true;
        close(it.source);      // 返回模板路径
      };
    }
  }

  // 返回 Promise：解析为模板路径字符串；取消为 null
  window.pickDeliveryTemplate = function (projectName) {
    return new Promise(function (resolve) {
      S.project = projectName || '';
      S.items = [];
      S.resolve = resolve;
      ensureEl();
      var box = S.el.querySelector('#dtmBox');
      if (box) box.innerHTML = '<div class="dtm-head"><div class="dtm-title">选择交付模板</div>'
        + '<div class="dtm-sub">' + esc(projectName) + '</div></div>'
        + '<div class="dtm-body"><div class="dtm-empty">读取模板中…</div></div>';
      api('GET', '/api/project/' + encodeURIComponent(projectName) + '/delivery_templates')
        .then(function (d) {
          if (!S.el) return;             // 期间被关掉了
          S.items = (d && d.items) || [];
          render();
        })
        .catch(function (e) {
          if (!S.el) return;
          S.items = [];
          render();
          toast('读取交付模板失败: ' + e.message, 'error');
        });
    });
  };
})();