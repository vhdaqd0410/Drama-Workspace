// 修改追踪面板
(function(){
  var S = { view: 'person', board: null, summary: null, items: [] };

  function el(id){ return document.getElementById(id); }
  function esc(s){ return String(s==null?'':s).replace(/[&<>"]/g, function(c){
    return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]; }); }
  function api2(method, url, body){
    var opt = { method: method, headers: { 'Content-Type': 'application/json' } };
    if(body) opt.body = JSON.stringify(body);
    var tk = (window.WB && WB.apiKey) || '';
    if(tk) opt.headers['X-API-KEY'] = tk;
    return fetch(url, opt).then(function(r){ return r.json(); });
  }

  // ---------- 统计 ----------
  function renderSummary(){
    var s = (S.summary || {});
    if(el('revStatOpen')) el('revStatOpen').textContent = s.open || 0;
    if(el('revStatSub')) el('revStatSub').textContent = s.submitted || 0;
    if(el('revStatOver')) el('revStatOver').textContent = s.overdue || 0;
    if(el('revStatDone')) el('revStatDone').textContent = s.verified_today || 0;
  }

  // ---------- 按人 ----------
  function renderPerson(){
    var b = S.board || {};
    var eds = (b.editors || []).slice();
    eds.sort(function(a, c){
      var w = { red: 0, orange: 1, green: 2 };
      return (w[a.dot] - w[c.dot]) || ((c.red + c.orange) - (a.red + a.orange));
    });
    if(!eds.length){
      return '<div class="rev-empty">当前还没有任何分配或修改记录。<br>'
        + '先在「分集管理」里给项目分配剪辑师，或在右上角登记一条修改。</div>';
    }
    return eds.map(function(e){
      var cls = e.dot === 'red' ? 'red' : (e.dot === 'orange' ? 'orange' : 'green');
      var head = '<div class="rev-person">'
        + '<span class="rev-dot ' + cls + '"></span>'
        + '<b>' + esc(e.name) + '</b>'
        + '<span class="rev-count">'
        +   (e.red ? '<em class="red">待改 ' + e.red + '</em>' : '')
        +   (e.orange ? '<em class="orange">待验收 ' + e.orange + '</em>' : '')
        +   (e.verified ? '<em class="done">已验收 ' + e.verified + '</em>' : '')
        +   (!e.red && !e.orange && !e.verified ? '<em class="green">无待办</em>' : '')
        + '</span></div>';
      var rows = (e.items || []).filter(function(t){ return t.status !== 'verified'; })
        .map(function(t){ return ticketRow(t); }).join('');
      return head + (rows ? '<div class="rev-rows">' + rows + '</div>' : '');
    }).join('');
  }

  function ticketRow(t){
    var cls = (t.status === 'submitted') ? 'orange' : 'red';
    return '<div class="rev-row">'
      + '<span class="rev-dot ' + cls + '"></span>'
      + '<span class="rev-ep">' + (t.episode ? ('第 ' + esc(t.episode) + ' 集') : '—') + '</span>'
      + '<span class="rev-issue">' + esc(t.issue || '（无描述）') + '</span>'
      + '<span class="rev-tag ' + t.status + '">' + esc(t.status_label) + '</span>'
      + (t.deadline ? '<span class="rev-dl' + (t.status !== 'submitted' ? ' over' : '') + '">' + esc(t.deadline) + '</span>' : '')
      + '<span class="rev-acts">' + actionsFor(t) + '</span>'
      + '</div>';
  }

  function actionsFor(t){
    var a = [];
    if(t.status === 'submitted'){
      a.push('<button class="rev-btn ok" onclick="revAct(' + t.id + ',\'verify\')">验收</button>');
      a.push('<button class="rev-btn" onclick="revAct(' + t.id + ',\'rework\')">打回</button>');
    } else {
      a.push('<button class="rev-btn" onclick="revAct(' + t.id + ',\'submit\')">标记已改</button>');
    }
    a.push('<button class="rev-btn del" onclick="revDel(' + t.id + ')">删</button>');
    return a.join('');
  }

  // ---------- 按项目 ----------
  function renderProject(){
    var items = (S.board && S.board.tickets) || [];
    var byP = {};
    items.forEach(function(t){
      var k = t.project || '未命名';
      (byP[k] = byP[k] || []).push(t);
    });
    var keys = Object.keys(byP).sort();
    if(!keys.length){ return '<div class="rev-empty">还没有修改记录。</div>'; }
    return keys.map(function(p){
      var ts = byP[p];
      var open = ts.filter(function(x){ return x.status === 'open' || x.status === 'rework'; }).length;
      var sub = ts.filter(function(x){ return x.status === 'submitted'; }).length;
      return '<div class="rev-proj">'
        + '<div class="rev-proj-hd"><b>' + esc(p) + '</b>'
        +   '<span class="rev-count">' + ts.length + ' 条'
        +   (open ? ' · <em class="red">待改 ' + open + '</em>' : '')
        +   (sub ? ' · <em class="orange">待验收 ' + sub + '</em>' : '') + '</span></div>'
        + ts.filter(function(x){ return x.status !== 'verified'; })
            .map(function(t){ return ticketRow(t); }).join('')
        + '</div>';
    }).join('');
  }

  // ---------- 待验收 ----------
  function renderVerify(){
    var items = (S.board && S.board.tickets) || [];
    var subs = items.filter(function(t){ return t.status === 'submitted'; });
    if(!subs.length){ return '<div class="rev-empty">🎉 没有待验收的修改。</div>'; }
    return subs.map(function(t){
      return '<div class="rev-row">'
        + '<span class="rev-dot orange"></span>'
        + '<span class="rev-ep">' + esc(t.project) + (t.episode ? (' · 第 ' + esc(t.episode) + ' 集') : '') + '</span>'
        + '<span class="rev-issue">' + esc(t.issue || '（无描述）') + '</span>'
        + '<span class="rev-meta">' + esc(t.editor || '') + '</span>'
        + '<span class="rev-acts">' + actionsFor(t) + '</span>'
        + '</div>';
    }).join('');
  }

  function render(){
    renderSummary();
    var body = el('revBody');
    if(!body) return;
    if(S.view === 'person') body.innerHTML = renderPerson();
    else if(S.view === 'project') body.innerHTML = renderProject();
    else body.innerHTML = renderVerify();
  }

  // ---------- 加载 ----------
  function load(){
    var p = (el('revProject') && el('revProject').value) || '';
    var q = p ? ('?project=' + encodeURIComponent(p)) : '';
    return Promise.all([
      api2('GET', '/api/revisions/summary'),
      api2('GET', '/api/revisions/board' + q)
    ]).then(function(res){
      S.summary = res[0].summary || {};
      S.board = res[1].board || {};
      render();
    }).catch(function(e){
      var body = el('revBody');
      if(body) body.innerHTML = '<div class="rev-empty">加载失败：' + esc(e.message || e) + '</div>';
    });
  }

  function switchView(v){
    S.view = v;
    document.querySelectorAll('.rev-tab').forEach(function(t){
      t.classList.toggle('active', t.getAttribute('data-v') === v);
    });
    render();
  }

  // ---------- 操作 ----------
  function act(id, action){
    api2('POST', '/api/revisions/' + id + '/' + action, {}).then(function(d){
      if(d && d.ok){ load(); if(window.toast) toast('已更新', 'success', 1200); }
      else if(window.toast){ toast((d && d.message) || '操作失败', 'error'); }
    });
  }

  function del(id){
    if(!confirm('删除这条修改记录？')) return;
    api2('DELETE', '/api/revisions/' + id).then(function(){ load(); });
  }

  // ---------- 登记 ----------
  function openCreate(){
    var proj = (el('revProject') && el('revProject').value) || '';
    var html = '<div class="rev-modal-mask" onclick="if(event.target===this)revCloseCreate()">'
      + '<div class="rev-modal">'
      + '<div class="rev-modal-hd">登记修改<button class="rev-x" onclick="revCloseCreate()">×</button></div>'
      + '<div class="rev-form">'
      + '<label>项目</label><input id="revFProj" value="' + esc(proj) + '" placeholder="项目名">'
      + '<label>集数</label><input id="revFEp" type="number" placeholder="第几集（可留空）">'
      + '<label>剪辑师</label><input id="revFEd" placeholder="负责人姓名">'
      + '<label>问题描述</label><textarea id="revFIssue" rows="3" placeholder="审片时发现的问题"></textarea>'
      + '<label>参考链接</label><input id="revFLink" placeholder="可留空">'
      + '<label>截止日期</label><input id="revFDeadline" type="date">'
      + '</div>'
      + '<div class="rev-modal-ft">'
      + '<button class="rev-btn" onclick="revCloseCreate()">取消</button>'
      + '<button class="rev-btn ok" onclick="revDoCreate()">登记</button>'
      + '</div></div></div>';
    var d = document.createElement('div');
    d.id = 'revModalHost';
    d.innerHTML = html;
    document.body.appendChild(d);
  }

  function closeCreate(){
    var h = el('revModalHost');
    if(h) h.remove();
  }

  function doCreate(){
    var body = {
      project: (el('revFProj').value || '').trim(),
      episode: (el('revFEp').value || '').trim(),
      editor: (el('revFEd').value || '').trim(),
      issue: (el('revFIssue').value || '').trim(),
      link: (el('revFLink').value || '').trim(),
      deadline: (el('revFDeadline').value || '').trim()
    };
    if(!body.project){ if(window.toast) toast('请填项目名', 'warning'); return; }
    api2('POST', '/api/revisions', body).then(function(d){
      if(d && d.ok){ closeCreate(); load(); if(window.toast) toast('已登记', 'success', 1500); }
      else if(window.toast){ toast((d && d.message) || '登记失败', 'error'); }
    });
  }

  // 加载项目列表（默认落到第一个有分集分配的项目，这样整面红绿墙能显示出来）
  function initProjects(){
    var sel = el('revProject');
    if(!sel) return Promise.resolve();
    if(sel.getAttribute('data-loaded')) return Promise.resolve();
    return api2('GET', '/api/revisions/projects').then(function(d){
      var list = (d && d.projects) || [];
      list.forEach(function(p){
        var o = document.createElement('option');
        o.value = p.name;
        o.textContent = p.name + (p.episodes ? ('（' + p.episodes + ' 集）') : '');
        sel.appendChild(o);
      });
      sel.setAttribute('data-loaded', '1');
      // 默认落到第一个有分集分配的项目，这样整面红绿墙能显示
      var first = list.find(function(p){ return p.episodes > 0; }) || list[0];
      if(first && !sel.value){ sel.value = first.name; }
    }).catch(function(){});
  }

  function boot(){
    return initProjects().then(load);
  }

  window.revLoad = load;
  window.revBoot = boot;
  window.revSwitch = switchView;
  window.revAct = act;
  window.revDel = del;
  window.revOpenCreate = openCreate;
  window.revCloseCreate = closeCreate;
  window.revDoCreate = doCreate;
  window.__rev = { load: load, state: S };
})();
