// 修改面板：项目卡片列表 -> 展开分集 -> 勾选要改的集 -> 批量登记
(function(){
  var S = { data: [], expanded: {}, picked: {}, summary: null };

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

  function statusCls(st){
    if(!st) return 'gray';
    if(st.indexOf('剪辑') >= 0) return 'blue';
    if(st.indexOf('审核') >= 0 || st.indexOf('修改') >= 0) return 'orange';
    if(st.indexOf('质检') >= 0) return 'purple';
    if(st.indexOf('交付') >= 0) return 'green';
    return 'gray';
  }

  function renderSummary(){
    var s = S.summary || {};
    if(el('revStatOpen')) el('revStatOpen').textContent = s.open || 0;
    if(el('revStatSub')) el('revStatSub').textContent = s.submitted || 0;
    if(el('revStatOver')) el('revStatOver').textContent = s.overdue || 0;
    if(el('revStatDone')) el('revStatDone').textContent = s.verified_today || 0;
  }

  function cardHTML(p){
    var name = p.name;
    var open = S.expanded[name];
    var badge = '';
    if(p.rev_open) badge += '<span class="rev-badge red">待改 ' + p.rev_open + '</span>';
    if(p.rev_submitted) badge += '<span class="rev-badge orange">待验收 ' + p.rev_submitted + '</span>';
    if(p.rev_verified) badge += '<span class="rev-badge done">已验收 ' + p.rev_verified + '</span>';

    var html = '<div class="rev-card" data-proj="' + esc(name) + '">'
      + '<div class="rev-card-hd">'
      +   '<div class="rev-card-title" onclick="revJump(this)" data-name="' + esc(name) + '" '
      +     'title="点击跳到首页该项目卡片" style="cursor:pointer">' + esc(name) + '</div>'
      +   badge
      +   '<button class="rev-fenji-btn' + (open ? ' on' : '') + '" '
      +     'onclick="revToggleFenji(this)" data-name="' + esc(name) + '">\U0001F4CB \u5206\u96c6' + (open ? ' \u25b4' : ' \u25be') + '</button>'
      + '</div>'
      + '<div class="rev-card-meta">'
      +   (p.department ? '<span class="rev-dept">' + esc(p.department) + '</span>' : '')
      +   (p.month ? '<span class="rev-month">\U0001F4C5 ' + esc(p.month) + '</span>' : '')
      +   '<span class="rev-st rev-st-' + statusCls(p.status) + '">' + esc(p.status) + '</span>'
      +   (p.plan_count ? '<span class="rev-plancount">' + p.plan_count + ' \u96c6\u5df2\u5206\u914d</span>'
                        : '<span class="rev-plancount warn">\u672a\u5206\u914d\u526a\u8f91\u5e08</span>')
      + '</div>';

    if(open){ html += '<div class="rev-eps">' + epsHTML(p) + '</div>'; }
    html += '</div>';
    return html;
  }

  function epsHTML(p){
    var plan = p.plan || {};
    var keys = Object.keys(plan).filter(function(k){ return /^\d+$/.test(k); })
      .map(Number).sort(function(a, b){ return a - b; });
    if(!keys.length){
      return '<div class="rev-eps-empty">\u8be5\u9879\u76ee\u8fd8\u6ca1\u6709\u5206\u96c6\u5206\u914d\uff0c\u5148\u53bb\u300c\u5206\u96c6\u7ba1\u7406\u300d\u5206\u914d\u526a\u8f91\u5e08\u3002</div>';
    }
    var picked = S.picked[p.name] || {};
    var rows = keys.map(function(ep){
      var ed = plan[String(ep)] || '';
      var on = !!picked[ep];
      return '<label class="rev-ep-item' + (on ? ' on' : '') + '">'
        + '<input type="checkbox" ' + (on ? 'checked ' : '')
        +   'onchange="revPickEp(this, ' + ep + ')" data-proj="' + esc(p.name) + '">'
        + '<span class="rev-ep-no">\u7b2c ' + ep + ' \u96c6</span>'
        + '<span class="rev-ep-ed">' + esc(ed || '\u672a\u5206\u914d') + '</span>'
        + '</label>';
    }).join('');

    var n = Object.keys(picked).length;
    return '<div class="rev-eps-tools">'
      + '<button class="rev-mini" onclick="revPickAll(this,1)">\u5168\u9009</button>'
      + '<button class="rev-mini" onclick="revPickAll(this,0)">\u6e05\u7a7a</button>'
      + '<span class="rev-picked">\u5df2\u9009 <b>' + n + '</b> \u96c6</span>'
      + '<button class="rev-btn ok" ' + (n ? '' : 'disabled ')
      +   'onclick="revSubmitPicked(this)">\u767b\u8bb0\u4e3a\u5f85\u6539</button>'
      + '</div>'
      + '<div class="rev-eps-grid">' + rows + '</div>';
  }

  function render(){
    renderSummary();
    var body = el('revBody');
    if(!body) return;
    var list = S.data || [];
    if(!list.length){
      body.innerHTML = '<div class="rev-empty">\u6ca1\u6709\u8fdb\u884c\u4e2d\u7684\u9879\u76ee\u3002</div>';
      return;
    }
    body.innerHTML = sortList(list).map(cardHTML).join('');
  }

  function load(){
    return Promise.all([
      api2('GET', '/api/revisions/summary'),
      api2('GET', '/api/revisions/inprogress')
    ]).then(function(res){
      S.summary = res[0].summary || {};
      S.data = res[1].projects || [];
      render();
    }).catch(function(e){
      var body = el('revBody');
      if(body) body.innerHTML = '<div class="rev-empty">\u52a0\u8f7d\u5931\u8d25\uff1a' + esc(e.message || e) + '</div>';
    });
  }

  function toggleFenji(btn){
    var name = btn.getAttribute('data-name');
    S.expanded[name] = !S.expanded[name];
    if(!S.expanded[name]) delete S.picked[name];
    render();
  }

  function pickEp(cb, ep){
    var name = cb.getAttribute('data-proj');
    S.picked[name] = S.picked[name] || {};
    if(cb.checked) S.picked[name][ep] = true;
    else delete S.picked[name][ep];
    var wrap = cb.closest('.rev-card');
    if(wrap){
      var n = Object.keys(S.picked[name] || {}).length;
      var cnt = wrap.querySelector('.rev-picked b');
      if(cnt) cnt.textContent = n;
      var b = wrap.querySelector('.rev-eps-tools .rev-btn.ok');
      if(b) b.disabled = !n;
      var lab = cb.closest('.rev-ep-item');
      if(lab) lab.classList.toggle('on', cb.checked);
    }
  }

  function pickAll(btn, on){
    var wrap = btn.closest('.rev-card');
    var name = wrap.getAttribute('data-proj');
    S.picked[name] = {};
    wrap.querySelectorAll('input[type=checkbox]').forEach(function(cb){
      cb.checked = !!on;
      var ep = parseInt(cb.parentNode.querySelector('.rev-ep-no').textContent.replace(/\D/g, ''), 10);
      if(on && ep) S.picked[name][ep] = true;
      cb.parentNode.classList.toggle('on', !!on);
    });
    var n = Object.keys(S.picked[name]).length;
    var cnt = wrap.querySelector('.rev-picked b');
    if(cnt) cnt.textContent = n;
    var b = wrap.querySelector('.rev-eps-tools .rev-btn.ok');
    if(b) b.disabled = !n;
  }

  function submitPicked(btn){
    var wrap = btn.closest('.rev-card');
    var name = wrap.getAttribute('data-proj');
    var picked = S.picked[name] || {};
    var eps = Object.keys(picked).map(Number);
    if(!eps.length){ if(window.toast) toast('\u5148\u52fe\u9009\u8981\u4fee\u6539\u7684\u96c6', 'warning'); return; }
    var proj = (S.data || []).find(function(x){ return x.name === name; }) || {};
    var plan = proj.plan || {};
    var editors = {};
    eps.forEach(function(ep){ editors[String(ep)] = plan[String(ep)] || ''; });

    var issue = prompt('\u8fd9\u4e9b\u96c6\u7684\u4fee\u6539\u95ee\u9898\u662f\u4ec0\u4e48\uff1f\uff08\u53ef\u7559\u7a7a\uff0c\u4e4b\u540e\u9010\u6761\u8865\uff09', '');
    if(issue === null) return;
    btn.disabled = true; btn.textContent = '\u767b\u8bb0\u4e2d\u2026';
    api2('POST', '/api/revisions/batch', {
      project: name, episodes: eps, editors: editors, issue: (issue || '').trim()
    }).then(function(d){
      if(d && d.ok){
        S.picked[name] = {};
        if(window.toast) toast('\u5df2\u767b\u8bb0 ' + (d.created || 0) + ' \u96c6' +
          (d.skipped ? ('\uff0c\u8df3\u8fc7\u91cd\u590d ' + d.skipped + ' \u96c6') : ''), 'success', 2600);
        load();
      } else {
        btn.disabled = false; btn.textContent = '\u767b\u8bb0\u4e3a\u5f85\u6539';
        if(window.toast) toast((d && d.message) || '\u767b\u8bb0\u5931\u8d25', 'error');
      }
    }).catch(function(e){
      btn.disabled = false; btn.textContent = '\u767b\u8bb0\u4e3a\u5f85\u6539';
      if(window.toast) toast('\u767b\u8bb0\u5931\u8d25\uff1a' + (e.message || e), 'error');
    });
  }

  // 排序
  var STATUS_ORDER = { '分集中': 0, '分集': 0, '待分集': 0, '剪辑中': 1, '审核中': 2,
    '修改中': 3, '待质检': 4, '质检中': 4, '待交付': 5, '交付中': 5 };

  function sortList(list){
    var sel = el('revSort');
    var mode = sel ? sel.value : 'status';
    var arr = list.slice();
    if(mode === 'name'){
      arr.sort(function(a, b){ return String(a.name).localeCompare(String(b.name), 'zh'); });
    } else if(mode === 'time'){
      arr.sort(function(a, b){
        var c = String(b.month || '').localeCompare(String(a.month || ''));
        return c || String(a.name).localeCompare(String(b.name), 'zh');
      });
    } else {
      arr.sort(function(a, b){
        var oa = (STATUS_ORDER[a.status] === undefined) ? 9 : STATUS_ORDER[a.status];
        var ob = (STATUS_ORDER[b.status] === undefined) ? 9 : STATUS_ORDER[b.status];
        return (oa - ob) || String(a.name).localeCompare(String(b.name), 'zh');
      });
    }
    return arr;
  }

  // 跳回首页该项目卡片
  function revJump(node){
    var name = node.getAttribute('data-name');
    if(!name) return;
    if(typeof window.jumpToProject === 'function'){
      window.jumpToProject(name);
    } else if(window.toast){
      toast('首页跳转不可用，请刷新页面', 'warning');
    }
  }

  window.revLoad = load;
  window.revJump = revJump;
  window.revToggleFenji = toggleFenji;
  window.revPickEp = pickEp;
  window.revPickAll = pickAll;
  window.revSubmitPicked = submitPicked;
  window.__rev = { load: load, state: S };
})();
