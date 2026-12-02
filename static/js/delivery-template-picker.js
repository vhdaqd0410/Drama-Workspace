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
        var ex = it.exists ? '<span class="dtm-tag ex">项目下已存在</span>' : '';
        var broken = it.source_exists === false;
        var badTag = broken ? '<span class="dtm-tag bad">模板目录不存在</span>' : '';
        var dept = (it.departments || []).join('、');
        html += '<div class="dtm-item' + (it.is_default ? ' rec' : '')
          +        (broken ? ' broken' : '') + '" data-idx="' + i + '">'
          +   '<div class="dtm-row1">'
          +     '<span class="dtm-name">' + esc(it.folder_name || '模板') + '</span>'
          +     tag + ex + badTag
          +   '</div>'
          +   '<div class="dtm-path">' + esc(it.source) + '</div>'
          +   (dept ? '<div class="dtm-dept">适用部门：' + esc(dept) + '</div>' : '')
          +   (broken
                ? '<div class="dtm-fix">'
                  + (it.suggest_source
                      ? '这个路径已不存在，是不是改成了 <b>' + esc(it.suggest_source) + '</b>？'
                        + '<button class="dtm-fix-btn" data-fix="' + i + '">↻ 用新路径复制</button>'
                      : '这个路径已不存在，请到「设置 → 部门交付模板」里重新选择')
                  + '</div>'
                : '')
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

    // “用新路径复制”：模板目录改名后，本次先用建议路径，并顺手把配置改过去
    box.querySelectorAll('.dtm-fix-btn').forEach(function (b) {
      b.onclick = function (ev) {
        ev.stopPropagation();
        var idx = parseInt(this.getAttribute('data-fix'), 10);
        var it = S.items[idx];
        if (!it || !it.suggest_source) return;
        var sug = it.suggest_source;
        if (!confirm('把该模板路径改成：\n' + sug + '\n\n并保存到设置？')) return;
        api('POST', '/api/config', {
          delivery_templates: (function () {
            var arr = [];
            for (var k = 0; k < S.items.length; k++) {
              var x = S.items[k];
              arr.push({
                departments: x.departments || [],
                source: (k === idx) ? sug : x.source
              });
            }
            return arr;
          })()
        }).then(function (d) {
          if (!d || !d.ok) throw new Error((d && d.message) || '保存失败');
          toast('✅ 模板路径已更新为 ' + sug, 'success', 5000);
          if (S.busy) return;
          S.busy = true;
          close(it.folder_name ? sug : sug);
        }).catch(function (e) {
          toast('保存失败: ' + e.message, 'error');
        });
      };
    });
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