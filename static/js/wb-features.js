/* wb-features.js — 新增功能模块：排期看板 / 剪辑师视图 / 离线只读缓存
 * 全部挂在 window.WB 命名空间下，避免污染全局。
 * 依赖：wb-shared.js 先加载（提供 WB.api / WB.escHtml / WB.htm / WB.toast）。
 */
(function(){
  var WB = window.WB || (window.WB = {});
  var escHtml = WB.escHtml || function(s){ return String(s==null?'':s); };
  var htm = escHtml;
  var api = WB.api || function(){ throw new Error('api not ready'); };
  var toast = WB.toast || function(){};

  /* ============================================================
   * 离线只读缓存
   * ============================================================ */
  var OFFLINE_KEY = 'wb_offline_cache_v1';
  var OFFLINE_BADGE_ID = 'wbOfflineBadge';

  var offline = {
    _data: null,
    _enabled: false,

    // 拉取并缓存离线数据（项目+待办+分集）
    async refresh(){
      try{
        var d = await api('GET','/api/offline/cache');
        if(d && d.ok){
          this._data = d;
          localStorage.setItem(OFFLINE_KEY, JSON.stringify(d));
          return true;
        }
      }catch(e){}
      return false;
    },

    // 启用离线模式：若有缓存则用缓存，否则先尝试拉取
    async enable(){
      var cached = localStorage.getItem(OFFLINE_KEY);
      if(cached){
        try{ this._data = JSON.parse(cached); }catch(_){}
      }
      if(!this._data){
        var ok = await this.refresh();
        if(!ok){ toast('离线模式：无法获取数据缓存','warning'); return false; }
      }
      this._enabled = true;
      this._showBadge(true);
      toast('离线只读模式已启用','info');
      // 切换到项目看板展示缓存
      if(typeof WB.offlineRender === 'function') WB.offlineRender();
      return true;
    },

    disable(){
      this._enabled = false;
      this._showBadge(false);
      // 退出离线后恢复实时看板
      if(typeof loadProjects === 'function'){
        try{ loadProjects(); }catch(_){}
      }
      toast('已退出离线模式','info');
    },

    isEnabled(){ return this._enabled; },
    getData(){ return this._data; },

    _showBadge(on){
      var el = document.getElementById(OFFLINE_BADGE_ID);
      if(on && !el){
        var b = document.createElement('div');
        b.id = OFFLINE_BADGE_ID;
        b.style.cssText = 'position:fixed;left:12px;bottom:12px;z-index:23000;background:#1d1d1f;color:#fff;padding:8px 12px;border-radius:8px;font-size:12px;box-shadow:0 4px 14px rgba(0,0,0,.25);display:flex;align-items:center;gap:8px';
        b.innerHTML = '📴 离线只读'
          + '<button onclick="WB.offline.disable()" style="background:none;border:none;color:#ffd60a;cursor:pointer;font-size:11px">退出</button>';
        document.body.appendChild(b);
      } else if(!on && el){
        el.remove();
      }
    }
  };

  // 离线模式：渲染项目看板（只读，从缓存）
  WB.offlineRender = function(){
    var data = offline.getData();
    var target = document.getElementById('dashboardContent') || document.querySelector('#tab-dashboard');
    if(!data) return;
    var projects = data.projects || [];
    var html = '<div style="display:flex;align-items:center;gap:10px;margin-bottom:14px;padding:10px 14px;background:#1d1d1f;color:#fff;border-radius:10px">'
      + '<span>📴 离线只读模式 · 缓存于 ' + escHtml(data.cached_at||'') + '</span>'
      + '<span style="margin-left:auto;font-size:12px;opacity:.8">' + projects.length + ' 个项目 · 仅可查看</span></div>';
    html += '<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:14px">';
    projects.forEach(function(p){
      var plan = p.episode_plan || {};
      var edCount = Object.keys(plan).length;
      html += '<div style="background:#fff;border:1px solid #e5e5ea;border-radius:12px;padding:14px">'
        + '<div style="font-weight:600;font-size:14px">' + escHtml(p.name) + '</div>'
        + '<div style="font-size:12px;color:#86868b;margin-top:4px">'
        + '状态：' + escHtml(p.custom_status||'未设置')
        + ' · 集数：' + (p.current_episodes||0) + '/' + (p.total_episodes||0)
        + ' · 分集：' + edCount + ' 集</div>'
        + (p.due_date ? '<div style="font-size:12px;color:#b58100;margin-top:4px">📅 截止 ' + escHtml(p.due_date) + '</div>' : '')
        + '</div>';
    });
    html += '</div>';
    target.innerHTML = html;
    // 切到 dashboard tab
    if(typeof switchTab === 'function') switchTab('dashboard');
  };

  // 离线入口（可从设置或命令面板调用）
  WB.offline = offline;
  WB.toggleOffline = function(){
    if(offline.isEnabled()) offline.disable();
    else offline.enable();
  };

  /* ============================================================
   * 排期看板（甘特图）
   * ============================================================ */
  /* ============================================================
   * 剪辑师个人视图
   * ============================================================ */
  var editor = {
    _data: [],
    _selected: '',
    _search: '',          // 项目名搜索关键词

    _scope:'active', _sort:'missing', _seq:0,
    async load(){
      const seq=++this._seq;
      var el = document.getElementById('editorContent');
      if(!el) return;
      // 先出轮廓骨架 + 扫光，再等数据（与首页加载项目卡片同一套 sk-* 效果）
      const line=wbSkeletonLine;
      const person=`<div class="ed-person"><div class="wb-tools">${line('30%',16)}${line('22%')}</div>
        <div class="ed-track"></div>${line('78%')}</div>`;
      const project=`<div class="ed-one">${line('46%',16)}<div class="ed-track"></div>
        ${line('31%')}${line('38%')}${line('21%')}</div>`;
      el.setAttribute('aria-busy','true');
      el.innerHTML=`<div role="status" aria-label="正在读取剪辑进度" class="ed-sk">
        <div class="wb-tools">${line('92px',20)}${line('285px',32)}</div>
        ${wbSkeletonMetrics(5)}
        <div class="wb-tools ed-tools">${line('215px',34)}${line('130px',34)}${line('240px')}</div>
        <div class="ed-layout sk-grid">
          <div class="sk-card">${person.repeat(6)}</div>
          <div class="sk-card"><div class="ed-title">${line('24%',18)}</div>${project.repeat(4)}</div>
        </div></div>`;
      try{
        var d = await api('GET','/api/editor/view?scope='+this._scope);
        if(seq!==this._seq) return;
        if(!d || !d.ok) throw new Error(d?.message||'进度不可用');
        this._data = (d.editors || []).map(ed=>{
          const count=(ed.projects||[]).reduce((sum,p)=>sum+(p.verified===false?p.total_count:0),0);
          return {...ed,unverified:count,remaining:Math.max(0,ed.episode_count-ed.done_count-count)};
        });
        this._render(el);
        return true;
      }catch(e){
        if(seq!==this._seq) return;
        el.innerHTML = '<div style="color:var(--danger)">读取进度失败 · '+escHtml(e.message)+' <button class="btn" onclick="WB.editor.load()">重试</button></div>';
        return false;
      }finally{
        if(seq===this._seq) el.removeAttribute('aria-busy');
      }
    },
    select(name){
      this._selected = name;
      this.drawPeople();
    },
    setSearch(value){
      this._search = value || '';
      this.drawPeople();
    },
    async backfillCompleted(){
      if(!confirm('确认执行？\n\n将把已移入「00已完成」目录、但状态尚未设置（未设置）的项目，\n批量补写状态为「已完成」，使首页/剪辑师/看板口径一致。\n\n确认继续？')) return;
      try{
        var d = await api('POST','/api/editor/backfill_completed');
        if(d && d.ok){
          toast('✅ ' + (d.message || ('已补齐 ' + (d.updated||0) + ' 个项目状态')), 'success');
          this.load();
        } else {
          toast((d&&d.message)||'补齐失败','error');
        }
      }catch(e){
        toast('❌ 补齐失败: '+e.message,'error');
      }
    },

    _render(el){
      const all=this._data;
      const sum=key=>all.reduce((s,e)=>s+Number(e[key]||0),0);
      const projects=new Set(all.flatMap(e=>e.projects.map(p=>p.project)));
      el.innerHTML=`<div class="wb-tools"><h3>剪辑进度</h3>
        <select id="edScope" aria-label="查看范围" onchange="WB.editor._scope=this.value;WB.editor.load()">
          <option value="active">未完成项目</option><option value="all">含历史项目</option>
        </select>
        <button class="btn btn-sm" onclick="WB.editor.load()">刷新进度</button>
        <button class="btn btn-sm" title="仅处理已移到 00已完成 目录且未设状态的项目" onclick="WB.editor.backfillCompleted()">补齐已完成状态</button>
      </div>
      <div class="wb-metrics">
        <div><span>有分集的项目</span><b>${projects.size}</b></div>
        <div><span>已分配集数</span><b>${sum('episode_count')}</b></div>
        <div><span>已输出</span><b class="wb-ok">${sum('done_count')}</b></div>
        <div><span>待输出</span><b class="wb-attn">${sum('remaining')}</b></div>
        <div><span title="未能读取成片目录，不计入待输出">未核实</span><b>${sum('unverified')}</b></div>
      </div>
      <div class="wb-tools ed-tools">
        <input type="search" aria-label="搜索剪辑师或项目" placeholder="搜索剪辑师或项目" value="${escHtml(this._search)}" oninput="WB.editor.setSearch(this.value)">
        <select id="edSort" aria-label="进度排序" onchange="WB.editor._sort=this.value;WB.editor.drawPeople()">
          <option value="missing">待输出多的在前</option><option value="load">分配多的在前</option><option value="role">按岗位排序</option>
        </select>
        <span class="wb-muted">按分集表与已输出文件核对，未核实的集数单独列出</span>
      </div>
      <div class="ed-layout"><div id="edPeople"></div><div id="edProjects"></div></div>`;
      el.querySelector('#edScope').value=this._scope;
      el.querySelector('#edSort').value=this._sort;
      this.drawPeople();
    },
    drawPeople(){
      const left=document.getElementById('edPeople'),right=document.getElementById('edProjects');
      if(!left||!right) return;
      const kw=this._search.trim().toLowerCase(), matches=s=>String(s||'').toLowerCase().includes(kw);
      const rows=this._data.filter(ed=>matches(ed.name)||ed.projects.some(p=>matches(p.project)));
      if(this._sort!=='role'){
        const key=this._sort==='load'?'episode_count':'remaining';
        rows.sort((a,b)=>Number(!!a.resigned)-Number(!!b.resigned)||b[key]-a[key]);
      }
      const person=rows.find(ed=>ed.name===this._selected)||rows[0];
      if(!person){
        left.innerHTML='<p class="wb-empty">没有匹配的剪辑师</p>';
        right.innerHTML='<p class="wb-empty">可更换关键词或切换到含历史项目</p>';return;
      }
      this._selected=person.name;
      const pct=(done,total)=>total?Math.min(100,Math.round(done/total*100)):0;
      const bar=(done,total)=>`<div class="ed-track"><i style="width:${pct(done,total)}%"></i></div>`;
      left.innerHTML=rows.map((ed,i)=>`<button class="ed-person wl-card${ed.resigned?' resigned':''}" style="--d:${Math.min(i,8)*35}ms" aria-pressed="${ed===person}" data-person="${escHtml(ed.name)}" onclick="WB.editor.select(this.dataset.person)">
          <span class="wb-tools"><b>${escHtml(ed.name)}</b> <small>${ed.title?_roleBadge(ed.title):''}${ed.not_in_team?' · 历史成员':ed.resigned?' · 已离职':''}</small>
          <strong class="${ed.remaining?'wb-attn':'wb-ok'}">${ed.remaining?'待输出 '+ed.remaining:ed.unverified?'待核实':ed.episode_count?'已齐':'未分配'}</strong></span>
          ${bar(ed.done_count,ed.episode_count)}
          <span class="wb-tools wb-muted">${ed.project_count} 个项目 <span>已输出 ${ed.done_count} / ${ed.episode_count} 集</span></span>
        </button>`).join('');
      const list=person.projects.filter(p=>matches(person.name)||matches(p.project)).sort((a,b)=>
        Number(a.status==='已完成')-Number(b.status==='已完成') ||
        Number(!a.missing?.length)-Number(!b.missing?.length) ||
        String(a.due||'9999').localeCompare(b.due||'9999')||_workflowOrder(a.status)-_workflowOrder(b.status));
      const ranges=xs=>FenjiCore.numbersToRanges(xs||[])||'—';
      right.innerHTML=`<div class="wb-tools ed-title"><h3>${escHtml(person.name)}　<span class="wb-muted">${list.length} 个项目</span></h3>
          <small class="wb-muted">已输出 ${person.done_count} / ${person.episode_count} 集</small></div>`+
        list.map(p=>{
          const missing=p.missing||[], known=p.verified!==false;
          return `<article class="ed-one"><div class="wb-tools">
            <button class="wb-project-link" data-project="${escHtml(p.project)}" onclick="jumpToProject(this.dataset.project)">${escHtml(p.project)}</button>
            <span class="wb-muted">${escHtml(p.status||'未设状态')} ${p.due?' · '+escHtml(p.due)+' 交':''}</span>
            <b>${known? p.done_count+' / '+p.total_count+' 集':'待核实'}</b></div>
            ${bar(p.done_count,p.total_count)}
            <div class="ed-range"><span>负责</span>${ranges(p.episodes)}</div>
            <div class="ed-range ${!known?'':missing.length?'wb-attn':'wb-ok'}"><span>${known?'待输出':'未核实'}</span>${!known?'暂未读到输出状态':missing.length?ranges(missing):'全部已输出'}</div>
            <div class="wb-tools"><details><summary>已输出集号</summary>${known?ranges(p.done):'待核实'}</details>
              <button class="btn btn-sm" data-project="${escHtml(p.project)}" onclick="adjustEpisodesFromCard(this.dataset.project)">调整分集</button></div></article>`;
        }).join('')+(list.length?'':'<p class="wb-empty">当前范围没有已分配的项目</p>');
    }
  };
  WB.editor = editor;

  /* ===== 内部工具 ===== */
  // 交付流程顺序：分集(0)→剪辑(1)→审核(2)→修改(3)→交付(4)→质检(5)→已完成(6)
  // 未设置/未知返回 -1（视为流程最前）；已完成返回 6（放最后）。
  function _workflowOrder(status){
    var s = String(status||'').trim();
    if(!s) return -1;
    var map = { '分集':0,'分集中':0, '剪辑':1,'剪辑中':1, '审核':2,'审核中':2,
                '修改':3,'修改中':3, '交付':4,'交付中':4,'待交付':4,
                '质检':5,'待质检':5,'质检中':5, '完成':6,'已完成':6 };
    if(map[s] !== undefined) return map[s];
    if(s.indexOf('分集')>=0) return 0;
    if(s.indexOf('剪辑')>=0) return 1;
    if(s.indexOf('审核')>=0) return 2;
    if(s.indexOf('修改')>=0) return 3;
    if(s.indexOf('交付')>=0) return 4;
    if(s.indexOf('质检')>=0) return 5;
    if(s.indexOf('完成')>=0) return 6;
    return -1;
  }
  function _statusCls(status){
    var s = String(status||'').trim();
    if(!s) return { cls:'default', color:'#c0c0c5', text:'—' };
    if(s.indexOf('完成')>=0) return { cls:'completed', color:'#34c759', text:s };
    if(s.indexOf('质检')>=0) return { cls:'zhijian', color:'#0071e3', text:s };
    if(s.indexOf('交付')>=0) return { cls:'jiaofu', color:'#b58100', text:s };
    if(s.indexOf('修改')>=0) return { cls:'xiugai', color:'#ff9500', text:s };
    if(s.indexOf('审核')>=0) return { cls:'shenhe', color:'#af52de', text:s };
    if(s.indexOf('剪辑')>=0) return { cls:'jianji', color:'#ff3b30', text:s };
    if(s.indexOf('分集')>=0) return { cls:'fenji', color:'#86868b', text:s };
    return { cls:'default', color:'#86868b', text:s };
  }

  window.WB = WB;
})();
