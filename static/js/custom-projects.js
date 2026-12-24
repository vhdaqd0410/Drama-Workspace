// ===== 提成表·自定义项目 =====
// 场景：剪辑做了不在工作台的项目，也要算个人提成。
// 规则：
//   - 参与个人集数与提成；不计入组长的「部数提成」；
//   - 生成表格时排在该剪辑所有项目之后（最后一行）；
//   - 可单独指定项目ID、完成明细、固定提成金额（填了就不按集数单价算）。
//
// 名单来源：团队设置（team_members），按 组长 → 卡前 → 卡后 排序并着色。
// （早前读的是 plugins/commission/config.json 的旧名单，和团队页面不一致，已废弃）

(function () {
  var S = { el: null, month: '', roster: [], types: [], people: {}, filterTitle: '' };

  // 角色配色
  var TITLE_COLOR = {
    '组长': { bg: '#fff3e0', fg: '#e65100', dot: '🟠' },
    '卡前': { bg: '#e3f2fd', fg: '#1565c0', dot: '🔵' },
    '卡后': { bg: '#e8f5e9', fg: '#2e7d32', dot: '🟢' }
  };
  function colorOf(title) {
    return TITLE_COLOR[title] || { bg: '#f0f0f5', fg: '#555', dot: '⚪' };
  }

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function close() {
    if (S.el && S.el.parentNode) S.el.parentNode.removeChild(S.el);
    S.el = null;
  }

  function countAll() {
    var n = 0;
    Object.keys(S.people).forEach(function (k) { n += (S.people[k] || []).length; });
    return n;
  }

  function titleOf(name) {
    var r = S.roster.filter(function (x) { return x.name === name; })[0];
    return r ? (r.title || '') : '';
  }

  function render() {
    var box = S.el.querySelector('#cpBox');
    if (!box) return;

    var html = '';
    html += '<div class="cp-head">'
      +   '<div class="cp-title">自定义项目</div>'
      +   '<div class="cp-sub">' + esc(S.month) + ' · 已添加 ' + countAll() + ' 条</div>'
      +   '<button class="cp-x" id="cpClose">✕</button>'
      + '</div>';

    html += '<div class="cp-tip">这类项目只计个人集数提成，<b>不计入组长的部数提成</b>；'
      + '生成提成表时会排在该剪辑所有项目之后。<br>'
      + '<b>提成</b>留空 = 按集数规则自动算；填了 = 直接按这个金额算（该项目集数不再重复计单价）。</div>';

    // 添加区（两行，避免太挤）
    html += '<div class="cp-add">';
    html += '<div class="cp-line">';
    html += '<select id="cpPerson" class="cp-in cp-person">';
    html += '<option value="">选择剪辑…</option>';
    S.roster.forEach(function (r) {
      var c = colorOf(r.title);
      var tag = r.title ? '[' + r.title + '] ' : '';
      html += '<option value="' + esc(r.name) + '" data-title="' + esc(r.title) + '">'
        + c.dot + ' ' + esc(tag + r.name) + '</option>';
    });
    html += '</select>';
    html += '<input id="cpName" class="cp-in cp-name" placeholder="项目名称，如《某某》">';
    html += '<input id="cpEps" class="cp-in cp-eps" type="number" min="1" placeholder="集数">';
    html += '</div>';
    html += '<div class="cp-line">';
    html += '<input id="cpPid" class="cp-in cp-pid" placeholder="项目ID（可选）">';
    html += '<input id="cpDetail" class="cp-in cp-detail" placeholder="完成明细（可选，默认“自定义项目”）">';
    html += '<input id="cpComm" class="cp-in cp-comm" type="number" step="0.01" placeholder="提成金额（空=自动）">';
    html += '</div>';
    html += '<div class="cp-line">';
    html += '<input id="cpDate" class="cp-in cp-date" type="date" title="交付/结束日期（可不填）">';
    html += '<select id="cpType" class="cp-in cp-type">';
    S.types.forEach(function (t) {
      html += '<option value="' + esc(t) + '">' + esc(t) + '</option>';
    });
    html += '</select>';
    html += '<button class="btn btn-sm btn-primary" id="cpAdd">＋ 添加</button>';
    html += '</div>';
    html += '</div>';

    // 列表（按角色顺序分组显示）
    html += '<div class="cp-list">';
    var names = Object.keys(S.people).filter(function (k) { return (S.people[k] || []).length; });
    var _O = { '组长': 0, '卡前': 1, '卡后': 2 };
    names.sort(function (a, b) {
      var ta = _O[titleOf(a)] === undefined ? 9 : _O[titleOf(a)];
      var tb = _O[titleOf(b)] === undefined ? 9 : _O[titleOf(b)];
      return ta - tb;
    });
    if (!names.length) {
      html += '<div class="cp-empty">还没有自定义项目</div>';
    } else {
      names.forEach(function (nm) {
        var t = titleOf(nm);
        var c = colorOf(t);
        html += '<div class="cp-group">'
          + '<div class="cp-gname">'
          +   '<span class="cp-gtag" style="background:' + c.bg + ';color:' + c.fg + '">'
          +     (t ? esc(t) : '未设称号') + '</span>'
          +   esc(nm)
          + '</div>';
        (S.people[nm] || []).forEach(function (it, idx) {
          var commTxt = (it.commission === null || it.commission === undefined || it.commission === '')
            ? '自动' : ('¥' + it.commission);
          html += '<div class="cp-row">'
            +   '<span class="cp-rname" title="' + esc(it.name) + '">' + esc(it.name) + '</span>'
            +   '<span class="cp-reps">' + esc(it.episodes) + ' 集</span>'
            +   '<span class="cp-rcomm">' + commTxt + '</span>'
            +   '<span class="cp-rdate">' + esc(it.date || '—') + '</span>'
            +   '<span class="cp-rpid">' + esc(it.project_id || '—') + '</span>'
            +   '<button class="cp-del" data-nm="' + esc(nm) + '" data-idx="' + idx + '">✕</button>'
            + '</div>';
        });
        html += '</div>';
      });
    }
    html += '</div>';

    html += '<div class="cp-foot">'
      +   '<span class="cp-hint">保存后重新点「📊 生成提成表」即可生效</span>'
      +   '<button class="btn btn-sm" id="cpCancel">关闭</button>'
      +   '<button class="btn btn-sm btn-primary" id="cpSave">💾 保存</button>'
      + '</div>';

    box.innerHTML = html;

    box.querySelector('#cpClose').onclick = close;
    box.querySelector('#cpCancel').onclick = close;
    box.querySelector('#cpAdd').onclick = doAdd;
    box.querySelector('#cpSave').onclick = doSave;
    box.querySelectorAll('.cp-del').forEach(function (b) {
      b.onclick = function () {
        var nm = this.getAttribute('data-nm');
        var i = parseInt(this.getAttribute('data-idx'), 10);
        if (S.people[nm]) {
          S.people[nm].splice(i, 1);
          if (!S.people[nm].length) delete S.people[nm];
        }
        render();
      };
    });
  }

  function doAdd() {
    var box = S.el.querySelector('#cpBox');
    var person = box.querySelector('#cpPerson').value;
    var name = (box.querySelector('#cpName').value || '').trim();
    var eps = parseInt(box.querySelector('#cpEps').value, 10);
    var pid = (box.querySelector('#cpPid').value || '').trim();
    var detail = (box.querySelector('#cpDetail').value || '').trim();
    var commRaw = box.querySelector('#cpComm').value;
    var date = box.querySelector('#cpDate').value || '';
    var type = box.querySelector('#cpType').value || 'AI海外真人';

    if (!person) { toast('请选择剪辑', 'warning'); return; }
    if (!name) { toast('请填项目名称', 'warning'); return; }
    if (!eps || eps <= 0) { toast('集数要大于 0', 'warning'); return; }

    var comm = null;
    if (String(commRaw).trim() !== '') {
      var v = parseFloat(commRaw);
      if (isNaN(v)) { toast('提成金额不是有效数字', 'warning'); return; }
      comm = v;
    }

    S.people[person] = S.people[person] || [];
    S.people[person].push({
      name: name, episodes: eps, project_id: pid, detail: detail,
      commission: comm, date: date, project_type: type, note: ''
    });

    ['#cpName', '#cpEps', '#cpPid', '#cpDetail', '#cpComm'].forEach(function (sel) {
      var e = box.querySelector(sel);
      if (e) e.value = '';
    });
    render();
    toast('已添加，记得点保存', 'success', 2500);
  }

  function doSave() {
    const month = S.month;
    api('POST', '/api/commission/custom_projects', { month: S.month, people: S.people })
      .then(function (d) {
        if (d && d.ok) {
          toast('✅ 已保存 ' + countAll() + ' 条自定义项目', 'success', 4000);
          close();
          // 保存后重读当前月，避免卡片仍显示上一次补录的集数。
          if (document.getElementById('reportMonth')?.value === month && typeof reportChangeMonth === 'function') {
            reportChangeMonth();
          }
        } else {
          toast((d && d.message) || '保存失败', 'error');
        }
      })
      .catch(function (e) { toast('保存失败: ' + e.message, 'error'); });
  }

  window.openCustomProjects = function () {
    var month = (document.getElementById('reportMonth') || {}).value || '';
    if (!month) { toast('请先在页面上选择月份', 'warning'); return; }
    S.month = month;

    var mask = document.createElement('div');
    mask.className = 'cp-mask';
    mask.innerHTML = '<div class="cp-box" id="cpBox"><div class="cp-empty">加载中…</div></div>';
    document.body.appendChild(mask);
    S.el = mask;
    mask.addEventListener('click', function (e) { if (e.target === mask) close(); });

    api('GET', '/api/commission/custom_projects?month=' + encodeURIComponent(month))
      .then(function (d) {
        if (!S.el) return;
        if (!d || !d.ok) { toast((d && d.message) || '读取失败', 'error'); close(); return; }
        S.roster = d.roster || [];
        S.types = d.project_types || ['AI海外真人', 'AI真人'];
        S.people = d.people || {};
        render();
      })
      .catch(function (e) {
        if (!S.el) return;
        toast('读取失败: ' + e.message, 'error');
        close();
      });
  };
})();