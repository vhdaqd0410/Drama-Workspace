// 按部门直接创建版本目录。手动选择及未转换的旧模板仍使用弹窗。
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
    mask.innerHTML = '<div class="dtm-box" id="dtmBox" role="dialog" aria-modal="true" aria-label="选择交付模板"></div>';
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
        html += '<div role="button" tabindex="0" class="dtm-item' + (it.is_default ? ' rec' : '')
          +        (broken ? ' broken' : '') + '" data-idx="' + i + '">'
          +   '<div class="dtm-row1">'
          +     '<span class="dtm-name">' + esc(it.folder_name || '模板') + '</span>'
          +     tag + ex + badTag
          +   '</div>'
          +   (it.versions?.length
                 ? '<div class="dtm-versions">'+it.versions.map(v=>'<span>'+esc(v)+'</span>').join('')+'</div>'
                 : '<div class="dtm-path">' + esc(it.source) + '</div>')
          +   (dept ? '<div class="dtm-dept">适用部门　' + esc(dept) + '</div>' : '')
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
      +   '<span class="dtm-hint">' + (S.items.length ? '选择模板后准备交付目录，已有文件会保留' : '') + '</span>'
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
        const active=S.resolve;
        api('GET','/api/config').then(function(current){
          const rows=current?.config?.delivery_templates||[];
          if(!rows[idx]||rows[idx].source!==it.source||active!==S.resolve)
            throw Error('模板已变更，请重新选择');
          rows[idx].source=sug;
          return api('POST','/api/config',{delivery_templates:rows});
        }).then(function (d) {
          if(active!==S.resolve)return;
          if (!d || !d.ok) throw new Error((d && d.message) || '保存失败');
          toast('✅ 模板路径已更新为 ' + sug, 'success', 5000);
          if (S.busy) return;
          S.busy = true;
          close(sug);
        }).catch(function (e) {
          toast('保存失败: ' + e.message, 'error');
        });
      };
    });
    var rows = box.querySelectorAll('.dtm-item');
    for (var i = 0; i < rows.length; i++) {
      rows[i].onkeydown=function(e){
        if(e.target===this && (e.key==='Enter'||e.key===' ')){e.preventDefault();this.click();}
      };
      rows[i].onclick = function () {
        if (S.busy) return;
        var idx = parseInt(this.getAttribute('data-idx'), 10);
        var it = S.items[idx];
        if (!it) return;
        if(it.source_exists===false)return toast('原模板不可用，请先修复或选择其他模板。','warning');
        S.busy = true;
        close(it.choice||it.source);
      };
    }
  }

  // 自动匹配时不挂载弹窗，避免待交付操作闪屏。过期响应不能关闭下一次选择。
  window.pickDeliveryTemplate = function (projectName) {
    if(S.resolve)close(null);
    return new Promise(function (resolve) {
      S.project = projectName || '';
      S.items = [];
      S.resolve = resolve;
      api('GET', '/api/project/' + encodeURIComponent(projectName) + '/delivery_templates')
        .then(function (d) {
          if (S.resolve!==resolve) return;
          if (!d?.ok) throw Error(d?.message||'交付模板不可用');
          if (d.auto_choice){close(d.auto_choice);return;}
          S.items=d.items||[];
          ensureEl();render();
          S.el.querySelector('.dtm-item.rec,.dtm-item,#dtmCancel')?.focus();
        })
        .catch(function (e) {
          if(S.resolve!==resolve)return;
          close(null);
          toast('读取交付模板失败。'+e.message,'error');
        });
    });
  };
  document.addEventListener('keydown',function(e){
    if(S.el&&e.key==='Escape'){e.preventDefault();close(null);}
  });
})();
