// 修改面板：项目卡片列表 -> 展开分集（方块网格）-> 勾选要改的集 -> 批量登记
(function(){
  var S = { data: [], expanded: {}, picked: {}, summary: null,
            fDept: '', fMonth: '' };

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

  // ---------- 筛选选项 ----------
  function fillFilters(){
    var depts = {}, months = {};
    (S.data || []).forEach(function(p){
      if(p.department) depts[p.department] = 1;
      if(p.month) months[p.month] = 1;
    });
    var dSel = el('revDept'), mSel = el('revMonth');
    if(dSel && !dSel.getAttribute('data-filled')){
      Object.keys(depts).sort().forEach(function(d){
        var o = document.createElement('option'); o.value = d; o.textContent = d;
        dSel.appendChild(o);
      });
      dSel.setAttribute('data-filled', '1');
    }
    if(mSel && !mSel.getAttribute('data-filled')){
      Object.keys(months).sort().reverse().forEach(function(m){
        var o = document.createElement('option'); o.value = m; o.textContent = m;
        mSel.appendChild(o);
      });
      mSel.setAttribute('data-filled', '1');
    }
  }

  // ---------- 区间摘要：1-10 张大强 · 11-20 张婧杰 ----------
  function rangeSummary(plan){
    var keys = Object.keys(plan || {}).filter(function(k){ return /^\d+$/.test(k); })
      .map(Number).sort(function(a, b){ return a - b; });
    if(!keys.length) return '';
    var runs = [], cur = null;
    keys.forEach(function(ep){
      var ed = plan[String(ep)] || '';
      if(cur && cur.editor === ed && ep === cur.end + 1){ cur.end = ep; }
      else { if(cur) runs.push(cur); cur = { start: ep, end: ep, editor: ed }; }
    });
    if(cur) runs.push(cur);
    return runs.map(function(r){
      var rng = (r.start === r.end) ? String(r.start) : (r.start + '-' + r.end);
      return '<span class="rev-range"><b>' + rng + '</b> ' + esc(r.editor || '未分配') + '</span>';
    }).join('');
  }

  // ---------- 卡片 ----------
  function cardHTML(p){
    var name = p.name;
    var open = S.expanded[name];
    var badge = '';
    if(p.rev_open) badge += '<span class="rev-badge red">待改 ' + p.rev_open + '</span>';
    if(p.rev_submitted) badge += '<span class="rev-badge orange">已修改 ' + p.rev_submitted + '</span>';
    if(p.rev_verified) badge += '<span class="rev-badge done">已修改 ' + (p.rev_submitted + p.rev_verified) + '</span>';

    return '<div class="rev-card" data-proj="' + esc(name) + '">'
      + '<div class="rev-card-hd">'
      +   '<div class="rev-card-title" onclick="revJump(this)" data-name="' + esc(name) + '" '
      +     'title="点击跳到首页该项目卡片" style="cursor:pointer">' + esc(name) + '</div>'
      +   badge
      +   '<button class="rev-link-btn' + (p.rev_link ? ' has' : '') + '" onclick="revOpenLink(this)" data-name="' + esc(name) + '" '
      +     'title="' + (p.rev_link ? '打开修改链接' : '填写修改链接') + '">'
      +     (p.rev_link ? '🔗 修改链接' : '🔗 填链接') + '</button>'
      +   '<button class="rev-fenji-btn' + (open ? ' on' : '') + '" '
      +     'onclick="revToggleFenji(this)" data-name="' + esc(name) + '">📋 分集'
      +     (open ? ' ▴' : ' ▾') + '</button>'
      + '</div>'
      + '<div class="rev-card-meta">'
      +   (p.department ? '<span class="rev-dept">' + esc(p.department) + '</span>' : '')
      +   (p.month ? '<span class="rev-month">📅 ' + esc(p.month) + '</span>' : '')
      +   '<span class="rev-st rev-st-' + statusCls(p.status) + '">' + esc(p.status) + '</span>'
      +   (p.plan_count ? '<span class="rev-plancount">' + p.plan_count + ' 集</span>' : '')
      + '</div>'
      + (open ? ('<div class="rev-eps">' + epsHTML(p) + '</div>') : '')
      + '</div>';
  }

  function epsHTML(p){
    var plan = p.plan || {};
    var keys = Object.keys(plan).filter(function(k){ return /^\d+$/.test(k); })
      .map(Number).sort(function(a, b){ return a - b; });
    if(!keys.length){
      return '<div class="rev-eps-empty">该项目还没有分集分配，先去「分集管理」分配剪辑师。</div>';
    }
    var picked = S.picked[p.name] || {};
    var n = Object.keys(picked).length;

    var epst = p.ep_status || {};
    var blocks = keys.map(function(ep){
      var ed = plan[String(ep)] || '';
      var rec = epst[String(ep)] || null;
      var on = !!picked[ep];
      // 已有修改单的优先显示其实况：待改=红 / 待验收=橙 / 已验收=深绿
      var cls = 'rev-ep';
      var label = '';
      if(rec){
        var rs = rec.status;
        if(rs === 'open' || rs === 'rework'){ cls += ' st-open'; label = '待改'; }
        else if(rs === 'submitted' || rs === 'verified'){ cls += ' st-sub'; label = '已修改'; }
        else if(rs === 'verified'){ cls += ' st-done'; label = '已验收'; }
      } else if(on){
        cls += ' on'; label = '已勾选';
      }
      var tip = '第 ' + ep + ' 集 · ' + (ed || '未分配')
        + (label ? (' · ' + label + (rec && rec.issue ? ('：' + rec.issue) : '')) : '');
      return '<div class="' + cls + '" '
        + 'onclick="revEpClick(this,' + ep + ')" data-proj="' + esc(p.name) + '" '
        + 'data-rid="' + (rec ? rec.id : '') + '" '
        + 'title="' + esc(tip).replace(/"/g, '&quot;') + '">'
        + '<span class="rev-ep-n">' + ep + '</span>'
        + '<span class="rev-ep-e">' + esc(ed || '—') + '</span>'
        + (label ? '<span class="rev-ep-flag">' + label + '</span>' : '')
        + '</div>';
    }).join('');

    return '<div class="rev-range-bar">' + rangeSummary(plan) + '</div>'
      + '<div class="rev-eps-tools">'
      +   '<button class="rev-mini" onclick="revPickAll(this,1)">全选</button>'
      +   '<button class="rev-mini" onclick="revPickAll(this,0)">清空</button>'
      +   '<span class="rev-picked">已选 <b>' + n + '</b> 集</span>'
      +   '<button class="rev-btn ok" ' + (n ? '' : 'disabled ')
      +     'onclick="revSubmitPicked(this)">登记为待改</button>'
      + '</div>'
      + '<div class="rev-eps-grid">' + blocks + '</div>';
  }

  // ---------- 过滤 + 排序 + 渲染 ----------
  function sortList(list){
    var sel = el('revSort');
    var mode = sel ? sel.value : 'status';
    var ORDER = { '分集中': 0, '分集': 0, '待分集': 0, '剪辑中': 1, '审核中': 2,
      '修改中': 3, '待质检': 4, '质检中': 4, '待交付': 5, '交付中': 5 };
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
        var oa = (ORDER[a.status] === undefined) ? 9 : ORDER[a.status];
        var ob = (ORDER[b.status] === undefined) ? 9 : ORDER[b.status];
        return (oa - ob) || String(a.name).localeCompare(String(b.name), 'zh');
      });
    }
    return arr;
  }

  function filtered(){
    var d = el('revDept') ? el('revDept').value : '';
    var m = el('revMonth') ? el('revMonth').value : '';
    return (S.data || []).filter(function(p){
      if(d && p.department !== d) return false;
      if(m && p.month !== m) return false;
      return true;
    });
  }

  function render(){
    renderSummary();
    var body = el('revBody');
    if(!body) return;
    var list = filtered();
    if(!list.length){
      body.innerHTML = '<div class="rev-empty">没有符合条件的进行中项目。</div>';
      return;
    }
    body.innerHTML = sortList(list).map(cardHTML).join('');
  }

  function load(){
    return Promise.all([
      api2('GET', '/api/revisions/summary'),
      api2('GET', '/api/revisions/inprogress'),
      loadHost()
    ]).then(function(res){
      S.summary = res[0].summary || {};
      S.data = res[1].projects || [];
      fillFilters();
      render();
    }).catch(function(e){
      var body = el('revBody');
      if(body) body.innerHTML = '<div class="rev-empty">加载失败：' + esc(e.message || e) + '</div>';
    });
  }

  // ---------- 交互 ----------
  function toggleFenji(btn){
    var name = btn.getAttribute('data-name');
    S.expanded[name] = !S.expanded[name];
    if(!S.expanded[name]) delete S.picked[name];
    render();
  }

  // 点方块：已有修改单 → 弹操作菜单；没有 → 勾选/取消
  function epClick(node, ep){
    var rid = node.getAttribute('data-rid');
    if(rid){ epMenu(node, ep, rid); return; }
    toggleEp(node, ep);
  }

  function closeMenu(){
    var m = document.getElementById('revEpMenu');
    if(m) m.remove();
  }

  function epMenu(node, ep, rid){
    closeMenu();
    var done = node.classList.contains('st-sub') || node.classList.contains('st-done');
    var r = node.getBoundingClientRect();
    var m = document.createElement('div');
    m.id = 'revEpMenu';
    m.className = 'rev-ep-menu';
    m.style.left = Math.min(r.left, window.innerWidth - 150) + 'px';
    m.style.top = (r.bottom + 4) + 'px';
    m.innerHTML = (done
        ? '<div class="it" onclick="revEpAct(' + rid + ',\'reopen\')">↩ 改回待改</div>'
        : '<div class="it ok" onclick="revEpAct(' + rid + ',\'submit\')">✓ 标记已修改</div>')
      + '<div class="it danger" onclick="revEpDel(' + rid + ')">🗑 取消标记</div>';
    document.body.appendChild(m);

    setTimeout(function(){
      document.addEventListener('click', closeMenu, { once: true });
    }, 0);
  }

  function epAct(rid, action){
    closeMenu();
    api2('POST', '/api/revisions/' + rid + '/' + action, {}).then(function(d){
      if(d && d.ok){ if(window.toast) toast('已更新', 'success', 1300); load(); }
      else if(window.toast) toast((d && d.message) || '操作失败', 'error');
    });
  }

  function epDel(rid){
    closeMenu();
    api2('DELETE', '/api/revisions/' + rid).then(function(){
      if(window.toast) toast('已取消标记', 'success', 1300);
      load();
    });
  }

  function act2(rid, action){
    api2('POST', '/api/revisions/' + rid + '/' + action, {}).then(function(d){
      if(d && d.ok){ if(window.toast) toast('已更新', 'success', 1400); load(); }
      else if(window.toast) toast((d && d.message) || '操作失败', 'error');
    });
  }

  function del(rid){
    if(!confirm('删除这条修改记录？')) return;
    api2('DELETE', '/api/revisions/' + rid).then(function(){
      if(window.toast) toast('已删除', 'success', 1400);
      load();
    });
  }

  function toggleEp(node, ep){
    var name = node.getAttribute('data-proj');
    S.picked[name] = S.picked[name] || {};
    if(S.picked[name][ep]) delete S.picked[name][ep];
    else S.picked[name][ep] = true;
    node.classList.toggle('on', !!S.picked[name][ep]);
    var wrap = node.closest('.rev-card');
    if(wrap){
      var n = Object.keys(S.picked[name] || {}).length;
      var cnt = wrap.querySelector('.rev-picked b');
      if(cnt) cnt.textContent = n;
      var b = wrap.querySelector('.rev-eps-tools .rev-btn.ok');
      if(b) b.disabled = !n;
    }
  }

  function pickAll(btn, on){
    var wrap = btn.closest('.rev-card');
    var name = wrap.getAttribute('data-proj');
    S.picked[name] = {};
    wrap.querySelectorAll('.rev-ep:not(.st-open):not(.st-sub):not(.st-done)').forEach(function(node){
      var ep = parseInt(node.querySelector('.rev-ep-n').textContent, 10);
      if(on && ep) S.picked[name][ep] = true;
      node.classList.toggle('on', !!on);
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
    if(!eps.length){ if(window.toast) toast('先勾选要修改的集', 'warning'); return; }
    var proj = (S.data || []).find(function(x){ return x.name === name; }) || {};
    var plan = proj.plan || {};
    var editors = {};
    eps.forEach(function(ep){ editors[String(ep)] = plan[String(ep)] || ''; });

    btn.disabled = true; btn.textContent = '登记中…';
    // 不收集意见：改什么内容在表格/分秒帧上，这里只标记哪几集要改
    api2('POST', '/api/revisions/batch', {
      project: name, episodes: eps, editors: editors, issue: ''
    }).then(function(d){
      if(d && d.ok){
        S.picked[name] = {};
        if(window.toast) toast('已登记 ' + (d.created || 0) + ' 集' +
          (d.skipped ? ('，跳过重复 ' + d.skipped + ' 集') : ''), 'success', 2600);
        load();
      } else {
        btn.disabled = false; btn.textContent = '登记为待改';
        if(window.toast) toast((d && d.message) || '登记失败', 'error');
      }
    }).catch(function(e){
      btn.disabled = false; btn.textContent = '登记为待改';
      if(window.toast) toast('登记失败：' + (e.message || e), 'error');
    });
  }

  function jump(name){
    if(!name) return;
    if(typeof window.jumpToProject === 'function') window.jumpToProject(name);
    else if(window.toast) toast('首页跳转不可用，请刷新页面', 'warning');
  }

  function revJump(node){ jump(node.getAttribute('data-name')); }

  function revFilter(){ render(); }

  // 剪辑师访问地址（点一下复制）
  var HOST_URL = '';
  function loadHost(){
    return api2('GET', '/api/revisions/host').then(function(d){
      HOST_URL = (d && d.url) || '';
      var n = el('revHost');
      if(n) n.textContent = HOST_URL ? ('🔗 ' + HOST_URL) : '未取到访问地址';
    }).catch(function(){
      var n = el('revHost');
      if(n) n.textContent = '未取到访问地址';
    });
  }

  function copyHost(){
    if(!HOST_URL){ if(window.toast) toast('地址还没取到，请刷新', 'warning'); return; }
    var ok = false;
    try{
      if(typeof window.__copyText === 'function'){ window.__copyText(HOST_URL); ok = true; }
    }catch(_){}
    if(!ok){
      try{
        var ta = document.createElement('textarea');
        ta.value = HOST_URL; ta.style.position = 'fixed'; ta.style.opacity = '0';
        document.body.appendChild(ta); ta.select(); document.execCommand('copy');
        document.body.removeChild(ta); ok = true;
      }catch(_){}
    }
    if(window.toast) toast(ok ? ('已复制：' + HOST_URL) : '复制失败，请手动选中', ok ? 'success' : 'error', 2600);
  }

  window.revCopyHost = copyHost;

  // 项目改成「修改中」时弹出：选要改的集 + 填修改链接
  function openRevisionPicker(pname){
    return new Promise(function(resolve){
      api2('GET', '/api/revisions/project_plan/' + encodeURIComponent(pname))
        .then(function(d){
          var plan = (d && d.plan) || {};
          var epst = (d && d.ep_status) || {};
          var curLink = (d && d.link) || '';
          var keys = Object.keys(plan).filter(function(k){ return /^\d+$/.test(k); })
            .map(Number).sort(function(a, b){ return a - b; });
          var picked = {};

          var host = document.createElement('div');
          host.id = 'revPickerHost';
          host.className = 'rev-modal-mask';
          host.innerHTML = '<div class="rev-modal" style="width:min(680px,94vw)" '
            + 'onclick="event.stopPropagation()">'
            + '<div class="rev-modal-hd">标记修改 · ' + esc(pname)
            +   '<button class="rev-x" onclick="revPickerClose(0)">×</button></div>'
            + '<div class="rev-form">'
            +   '<label>修改链接（分秒帧审核页等）</label>'
            +   '<input id="revPickLink" value="' + esc(curLink) + '" placeholder="https://app.mediatrack.cn/...">'
            +   '<label style="margin-top:12px">勾选需要修改的集</label>'
            +   '<div class="rev-eps-tools" style="margin:8px 0">'
            +     '<button class="rev-mini" onclick="revPickAllIn(1)">全选</button>'
            +     '<button class="rev-mini" onclick="revPickAllIn(0)">清空</button>'
            +     '<span class="rev-picked">已选 <b id="revPickCnt">0</b> 集</span>'
            +   '</div>'
            +   '<div class="rev-eps-grid" id="revPickGrid">'
            +     keys.map(function(ep){
                    var rec = epst[String(ep)];
                    var cls = 'rev-ep' + (rec ? ((rec.status === 'submitted' || rec.status === 'verified') ? ' st-sub' : ' st-open') : '');
                    return '<div class="' + cls + '" data-ep="' + ep + '" '
                      + 'onclick="revPickOne(this,' + ep + ')">'
                      + '<span class="rev-ep-n">' + ep + '</span>'
                      + '<span class="rev-ep-e">' + esc(plan[String(ep)] || '—') + '</span>'
                      + (rec ? ('<span class="rev-ep-flag">' + ((rec.status === 'submitted' || rec.status === 'verified') ? '已修改' : '待改') + '</span>') : '')
                      + '</div>';
                  }).join('')
            +   '</div>'
            + '</div>'
            + '<div class="rev-modal-ft">'
            +   '<button class="rev-btn" onclick="revPickerClose(0)">取消</button>'
            +   '<button class="rev-btn ok" onclick="revPickerOk()">确定</button>'
            + '</div></div>';
          document.body.appendChild(host);
          host.addEventListener('click', function(ev){
            if(ev.target === host) revPickerClose(0);
          });

          window.__revPick = {
            name: pname, plan: plan, picked: {},
            done: function(ok){ resolve(ok); }
          };
        }).catch(function(){ resolve(false); });
    });
  }

  function pickOne(node, ep){
    var st = window.__revPick;
    if(!st) return;
    if(st.picked[ep]) delete st.picked[ep];
    else st.picked[ep] = true;
    node.classList.toggle('on', !!st.picked[ep]);
    var c = document.getElementById('revPickCnt');
    if(c) c.textContent = Object.keys(st.picked).length;
  }

  function pickAllIn(on){
    var st = window.__revPick;
    if(!st) return;
    st.picked = {};
    document.querySelectorAll('#revPickGrid .rev-ep').forEach(function(n){
      var ep = parseInt(n.getAttribute('data-ep'), 10);
      if(on && ep && !n.classList.contains('st-open') && !n.classList.contains('st-sub')){
        st.picked[ep] = true;
        n.classList.add('on');
      } else if(!on){
        n.classList.remove('on');
      }
    });
    var c = document.getElementById('revPickCnt');
    if(c) c.textContent = Object.keys(st.picked).length;
  }

  function pickerClose(ok){
    var st = window.__revPick;
    var host = document.getElementById('revPickerHost');
    if(host) host.remove();
    window.__revPick = null;
    if(st) st.done(!!ok);
  }

  function pickerOk(){
    var st = window.__revPick;
    if(!st){ pickerClose(0); return; }
    var linkEl = document.getElementById('revPickLink');
    var link = linkEl ? (linkEl.value || '').trim() : '';
    var eps = Object.keys(st.picked).map(Number);
    var name = st.name, plan = st.plan;

    var jobs = [];
    if(link){
      jobs.push(api2('POST', '/api/revisions/link/' + encodeURIComponent(name), { url: link }));
    }
    if(eps.length){
      var editors = {};
      eps.forEach(function(ep){ editors[String(ep)] = plan[String(ep)] || ''; });
      jobs.push(api2('POST', '/api/revisions/batch', {
        project: name, episodes: eps, editors: editors, issue: ''
      }));
    }
    if(!jobs.length){ pickerClose(1); return; }

    Promise.all(jobs).then(function(){
      if(window.toast) toast('已保存' + (eps.length ? ('，' + eps.length + ' 集标记为待改') : '修改链接'), 'success', 2600);
      pickerClose(1);
      if(window.revLoad) window.revLoad();
    }).catch(function(){
      if(window.toast) toast('保存失败', 'error');
      pickerClose(0);
    });
  }

  window.revOpenRevisionPicker = openRevisionPicker;
  window.revPickOne = pickOne;
  window.revPickAllIn = pickAllIn;
  window.revPickerClose = pickerClose;
  window.revPickerOk = pickerOk;


  // 修改链接：没填过直接填；填过了弹菜单（打开 / 修改 / 清除）
  function openLink(btn){
    var name = btn.getAttribute('data-name');
    var proj = (S.data || []).find(function(x){ return x.name === name; }) || {};
    var cur = proj.rev_link || '';
    if(!cur){ editLink(btn, name, proj, ''); return; }
    showLinkMenu(btn, name, proj, cur);
  }

  function closeLinkMenu(){
    var m = document.getElementById('revLinkMenu');
    if(m) m.remove();
  }

  function showLinkMenu(btn, name, proj, cur){
    closeLinkMenu();
    var r = btn.getBoundingClientRect();
    var m = document.createElement('div');
    m.id = 'revLinkMenu';
    m.className = 'rev-ep-menu';
    m.style.left = Math.min(r.left, window.innerWidth - 170) + 'px';
    m.style.top = (r.bottom + 4) + 'px';
    m.innerHTML =
        '<div class="it" onclick="revLinkOpen()">↗ 打开链接</div>'
      + '<div class="it" onclick="revLinkEdit()">✏️ 修改链接</div>'
      + '<div class="it" onclick="revLinkResolve()">🔍 解析短链</div>'
      + '<div class="it danger" onclick="revLinkClear()">🗑 清除链接</div>';
    document.body.appendChild(m);
    window.__revLinkCtx = { btn: btn, name: name, proj: proj, url: cur };
    setTimeout(function(){
      document.addEventListener('click', closeLinkMenu, { once: true });
    }, 0);
  }

  function linkCtx(){ return window.__revLinkCtx || null; }

  function linkOpen(){
    var c = linkCtx();
    closeLinkMenu();
    if(c && c.url) window.open(c.url, '_blank');
  }

  function linkEdit(){
    var c = linkCtx();
    closeLinkMenu();
    if(c) editLink(c.btn, c.name, c.proj, c.url);
  }

  function linkClear(){
    var c = linkCtx();
    closeLinkMenu();
    if(!c) return;
    api2('POST', '/api/revisions/link/' + encodeURIComponent(c.name), { url: '' })
      .then(function(d){
        if(d && d.ok){
          c.proj.rev_link = '';
          c.btn.textContent = '🔗 填链接';
          c.btn.classList.remove('has');
          c.btn.title = '填写修改链接';
          if(window.toast) toast('链接已清除', 'success', 1500);
        } else if(window.toast){
          toast('清除失败', 'error');
        }
      });
  }

  function editLink(btn, name, proj, cur){
    var url = prompt('填写「' + name + '」的修改链接\n（可以直接粘贴分享短链，会自动解析）',
                     cur || 'https://app.mediatrack.cn/');
    if(url === null) return;
    url = (url || '').trim();
    if(!url) return;

    // 先解析短链，拿到真实地址再保存
    api2('POST', '/api/revisions/resolve_link', { url: url })
      .then(function(rd){
        var final = (rd && rd.ok && rd.url) ? rd.url : url;
        var changed = rd && rd.ok && rd.changed;
        return api2('POST', '/api/revisions/link/' + encodeURIComponent(name), { url: final })
          .then(function(d){
            if(d && d.ok){
              proj.rev_link = final;
              if(btn){
                btn.textContent = '🔗 修改链接';
                btn.classList.add('has');
                btn.title = '打开 / 修改链接';
              }
              if(window.toast){
                toast(changed
                  ? '已解析短链并保存'
                  : '链接已保存', 'success', 2000);
              }
            } else if(window.toast){
              toast((d && d.message) || '保存失败', 'error');
            }
          });
      })
      .catch(function(){
        // 解析服务挂了也要能存原地址
        api2('POST', '/api/revisions/link/' + encodeURIComponent(name), { url: url })
          .then(function(d){
            if(d && d.ok){
              proj.rev_link = url;
              if(btn){ btn.textContent = '🔗 修改链接'; btn.classList.add('has'); }
              if(window.toast) toast('链接已保存（未解析）', 'success', 1800);
            }
          });
      });
  }

  function linkResolve(){
    var c = linkCtx();
    closeLinkMenu();
    if(!c) return;
    api2('POST', '/api/revisions/resolve_link', { url: c.url }).then(function(d){
      if(d && d.ok && d.url && d.changed){
        api2('POST', '/api/revisions/link/' + encodeURIComponent(c.name), { url: d.url })
          .then(function(r){
            if(r && r.ok){
              c.proj.rev_link = d.url;
              if(window.toast) toast('已解析并替换为新地址', 'success', 2200);
            }
          });
      } else if(window.toast){
        toast(d && d.message ? d.message : '这个地址不需要解析', 'info', 2000);
      }
    });
  }

  window.revLinkResolve = linkResolve;
  window.revLinkOpen = linkOpen;
  window.revLinkEdit = linkEdit;
  window.revLinkClear = linkClear;

  // 改口令
  function changePasscode(){
    api2('GET', '/api/revisions/passcode').then(function(d){
      var cur = (d && d.passcode) || '';
      var np = prompt('当前团队口令：' + cur + '\n\n输入新口令（至少 2 位）', '');
      if(np === null) return;
      np = (np || '').trim();
      if(np.length < 2){ if(window.toast) toast('口令至少 2 位', 'warning'); return; }
      api2('POST', '/api/revisions/passcode', { passcode: np }).then(function(r){
        if(r && r.ok){
          if(window.toast) toast('口令已改为：' + np, 'success', 3000);
        } else if(window.toast){
          toast((r && r.message) || '修改失败', 'error');
        }
      });
    });
  }

  window.revOpenLink = openLink;
  window.revChangePasscode = changePasscode;


  window.revLoad = load;
  window.revFilter = revFilter;
  window.revToggleFenji = toggleFenji;
  window.revToggleEp = toggleEp;
  window.revEpClick = epClick;
  window.revEpAct = epAct;
  window.revEpDel = epDel;
  window.revPickAll = pickAll;
  window.revSubmitPicked = submitPicked;
  window.revJump = revJump;
  window.__rev = { load: load, state: S };
})();
