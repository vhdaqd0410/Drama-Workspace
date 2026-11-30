// ===== 提成表·自定义项目 =====
// 场景：剪辑做了不在工作台的项目，也要算个人提成。
// 这类项目：
//   - 参与个人集数/提成；
//   - 不计入组长的「部数提成」（后端按 is_custom + 空项目ID 排除）；
//   - 在表格里跟在该剪辑所有正常项目之后（最后一行）。
// 存储按月份隔离，避免上月记录串到本月。

(function () {
  var S = { el: null, month: '', roster: [], types: [], people: {}, adding: null };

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
    Object.keys(S.people).forEach(function (k) {
      n += (S.people[k] || []).length;
    });
    return n;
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
      + '生成提成表时会排在该剪辑所有项目之后。</div>';

    // 添加区
    html += '<div class="cp-add">';
    html += '<select id="cpPerson" class="cp-in cp-person">';
    html += '<option value="">选择剪辑…</option>';
    S.roster.forEach(function (r) {
      html += '<option value="' + esc(r.name) + '">' + esc(r.name)
        + (r.role ? '（' + esc(String(r.role).replace('剪辑', '')) + '）' : '') + '</option>';
    });
    html += '</select>';
    html += '<input id="cpName" class="cp-in cp-name" placeholder="项目名称，如《某某》">';
    html += '<input id="cpEps" class="cp-in cp-eps" type="number" min="1" placeholder="集数">';
    html += '<input id="cpDate" class="cp-in cp-date" type="date" title="交付/结束日期（可不填）">';
    html += '<select id="cpType" class="cp-in cp-type">';
    S.types.forEach(function (t) {
      html += '<option value="' + esc(t) + '">' + esc(t) + '</option>';
    });
    html += '</select>';
    html += '<button class="btn btn-sm btn-primary" id="cpAdd">添加</button>';
    html += '</div>';

    // 列表
    html += '<div class="cp-list">';
    var names = Object.keys(S.people).filter(function (k) { return (S.people[k] || []).length; });
    if (!names.length) {
      html += '<div class="cp-empty">还没有自定义项目</div>';
    } else {
      names.forEach(function (nm) {
        html += '<div class="cp-group"><div class="cp-gname">' + esc(nm) + '</div>';
        (S.people[nm] || []).forEach(function (it, idx) {
          html += '<div class="cp-row">'
            +   '<span class="cp-rname">' + esc(it.name) + '</span>'
            +   '<span class="cp-reps">' + esc(it.episodes) + ' 集</span>'
            +   '<span class="cp-rdate">' + esc(it.date || '—') + '</span>'
            +   '<span class="cp-rtype">' + esc(it.project_type || '') + '</span>'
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
    var date = box.querySelector('#cpDate').value || '';
    var type = box.querySelector('#cpType').value || 'AI海外真人';

    if (!person) { toast('请选择剪辑', 'warning'); return; }
    if (!name) { toast('请填项目名称', 'warning'); return; }
    if (!eps || eps <= 0) { toast('集数要大于 0', 'warning'); return; }

    S.people[person] = S.people[person] || [];
    S.people[person].push({ name: name, episodes: eps, date: date, project_type: type, note: '' });

    // 清空输入，保留人选择方便连续添加
    box.querySelector('#cpName').value = '';
    box.querySelector('#cpEps').value = '';
    render();
    toast('已添加，记得点保存', 'success', 2500);
  }

  function doSave() {
    api('POST', '/api/commission/custom_projects', { month: S.month, people: S.people })
      .then(function (d) {
        if (d && d.ok) {
          toast('✅ 已保存 ' + countAll() + ' 条自定义项目', 'success', 4000);
          close();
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