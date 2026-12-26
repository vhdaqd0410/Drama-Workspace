/* ============ 任务中心 Tab ============ */
let activityVersion=0;
async function loadActivityTab(silent=false){
  const el = $('activityContent'), id=++activityVersion;
  if(!el) return;
  if(!el.querySelector('#actSearch')) el.innerHTML=reportSkeleton('activity');
  try{
    const [data,notices]=await Promise.all([api('GET','/api/activity_log?limit=200'),loadNotifications()]);
    if(id!==activityVersion || !el.isConnected) return;
    if(!data?.ok) throw new Error(data?.message || '任务列表不可用');
    if(silent && el.contains(document.activeElement)) return;
    const saved=['actSearch','actType','actStatus'].map(key=>[key,$(key)?.value||'']);
    el.innerHTML=renderTaskSummary(data,notices||{})+_renderActivityHTML(data);
    for(const [key,val] of saved) if($(key)) $(key).value=val;
    _bindActivityFilters();_filterActivity();
    return notices?.ok!==false;
  }catch(e){
    if(id===activityVersion && !silent) el.innerHTML='<p class="wb-empty">'+escHtml(e.message)+' <button class="btn" onclick="loadActivityTab()">重试</button></p>';
    return false;
  }
}
function wbProjectLink(name){
  return `<button class="wb-project-link" data-project="${escHtml(name||'')}" onclick="jumpToProject(this.dataset.project)">${escHtml(name||'未命名项目')}</button>`;
}
function renderTaskSummary(data,notices){
  const active=data.active_tasks||[];
  const pending=(notices.overdue||[]).map(p=>({...p,tag:'逾期'}))
    .concat((notices.today_deliver||[]).map(p=>({...p,tag:'今天'})));
  const todos=(notices.todos||[]).reduce((n,t)=>n+Number(t.count||0),0);
  const failed=(data.logs||[]).filter(l=>['error','fail','failed'].includes(l.status));
  const kinds={qa:'质检',sync:'素材同步',deliver:'回传',delivery:'交付'};
  const live=active.map(t=>`<div class="wb-task-line"><strong>${kinds[t.kind]||'进行中'}</strong>
    ${wbProjectLink(t.project)}<span class="wb-muted">${escHtml(t.message||'')}</span>
    <b>${t.total? Number(t.current||0)+' / '+Number(t.total):'进行中'}</b></div>`).join('');
  const soon=pending.slice(0,5).map(p=>`<div class="wb-task-line"><strong class="wb-attn">${p.tag}</strong>${wbProjectLink(p.name)}<span>${escHtml(p.date||'')}</span></div>`).join('');
  return `<div class="wb-tools"><h3>任务中心</h3><span class="wb-muted">运行状态每 15 秒更新</span>
    <button class="btn btn-sm" onclick="openTaskBoard()">全部待办</button>
    <button class="btn btn-sm" onclick="openNotifications()">交期与通知</button></div>
    <div class="wb-metrics">
      <div><span>正在运行</span><b>${active.length}</b></div>
      <button onclick="openNotifications()"><span>逾期及今日交付</span><b class="wb-attn">${notices.ok?pending.length:'—'}</b></button>
      <button onclick="openTaskBoard()"><span>未完成待办</span><b>${notices.ok?todos:'—'}</b></button>
      <button onclick="document.getElementById('actStatus').value='fail';_filterActivity()"><span>近期失败记录</span><b class="wb-attn">${failed.length}</b></button>
    </div><div class="wb-activity">
    ${live||'<span class="wb-muted">当前没有运行中的同步、质检或回传</span>'}
    ${soon}${pending.length>5?'<button class="btn" onclick="openNotifications()">查看其余交期</button>':''}</div>
    <div class="wb-tools" style="margin:20px 0 12px"><h3>操作记录</h3><span class="wb-muted">最近 ${data.logs.length} 条 · 失败记录可能已重试成功</span></div>`;
}
setInterval(()=>{
  if(!document.hidden && $('tab-activity')?.classList.contains('active') && !$('wbNotifications')) loadActivityTab(true);
},15000);
function _renderActivityHTML(d){
  const logs = d.logs || [];
  const fmtSize = (b) => { b = Number(b)||0; if(b<1024) return b+'B'; if(b<1048576) return (b/1024).toFixed(1)+'KB'; if(b<1073741824) return (b/1048576).toFixed(1)+'MB'; return (b/1073741824).toFixed(2)+'GB'; };
  const statusCls = (s) => {
    if(s==='success') return 'color:#34c759';
    if(s==='fail'||s==='error') return 'color:#ff3b30';
    return 'color:#86868b';
  };

  let html = `
  <div style="display:flex;gap:10px;margin-bottom:16px;align-items:center">
    <input id="actSearch" placeholder="🔍 搜索项目名..." style="flex:1;padding:8px;border:1px solid #e5e5ea;border-radius:8px">
    <select id="actType"><option value="">全部类型</option><option value="sync">📦 同步</option><option value="deliver">📤 回传</option></select>
    <select id="actStatus"><option value="">全部状态</option><option value="success">✅ 成功</option><option value="fail">❌ 失败</option></select>
    <button class="btn btn-sm btn-primary" onclick="loadActivityTab()" style="padding:8px 14px">🔄 刷新</button>
  </div>`;

  // 进行中的任务
  if(!logs.length){
    html += '<div style="text-align:center;padding:60px;color:#86868b">📭 暂无操作日志</div>';
  }else{
    html += `<table style="width:100%;border-collapse:collapse;font-size:13px">
      <thead>
        <tr style="background:#f5f5f7;border-bottom:2px solid #e5e5ea">
          <th style="padding:10px;text-align:left">时间</th>
          <th style="padding:10px;text-align:left">类型</th>
          <th style="padding:10px;text-align:left">项目</th>
          <th style="padding:10px;text-align:left">详情</th>
          <th style="padding:10px;text-align:right">大小</th>
          <th style="padding:10px;text-align:center">状态</th>
        </tr>
      </thead><tbody>`;
    logs.forEach(l => {
      const icon = l.type==='sync' ? '📦' : '📤';
      const st = ['error','failed'].includes(l.status)?'fail':l.status || '';
      const label = st==='success'?'成功':st==='fail'?'失败':st==='info'?'信息':st;
      const detail = l.message || l.file_name || l.action || '';
      const time = (l.created_at||'').replace('T',' ').slice(0,19);
      html += `<tr style="border-bottom:1px solid #f0f0f0">
        <td style="padding:8px 10px;color:#86868b;font-size:12px">${time}</td>
        <td style="padding:8px 10px">${icon} ${l.type==='sync'?'同步':'回传'}</td>
        <td style="padding:8px 10px;font-weight:500">${wbProjectLink(l.project_name)}</td>
        <td style="padding:8px 10px;color:#555">${escHtml(detail)}</td>
        <td style="padding:8px 10px;text-align:right;font-variant-numeric:tabular-nums">${fmtSize(l.file_size||0)}</td>
        <td style="padding:8px 10px;text-align:center;font-weight:600;${statusCls(st)}">${escHtml(label)}</td>
      </tr>`;
    });
    html += '</tbody></table>';
  }
  return html;
}

function _bindActivityFilters(){
  const q = document.getElementById('actSearch');
  const t = document.getElementById('actType');
  const s = document.getElementById('actStatus');
  if(q) q.oninput = () => _filterActivity();
  if(t) t.onchange = () => _filterActivity();
  if(s) s.onchange = () => _filterActivity();
}

function _filterActivity(){
  const el = document.getElementById('activityContent');
  if(!el) return;
  const q = (document.getElementById('actSearch')?.value||'').toLowerCase();
  const t = document.getElementById('actType')?.value||'';
  const s = document.getElementById('actStatus')?.value||'';
  const rows = el.querySelectorAll('tbody tr');
  let total = 0;
  rows.forEach(tr => {
    const name = tr.cells[2]?.textContent.toLowerCase()||'';
    const typeIcon = tr.cells[1]?.textContent||'';
    const statusText = tr.cells[5]?.textContent||'';
    const pass = (!q || name.includes(q))
      && (!t || (t==='sync' && typeIcon.includes('📦')) || (t==='deliver' && typeIcon.includes('📤')))
      && (!s || (s==='success' && statusText.includes('成功')) || (s==='fail' && statusText.includes('失败')));
    tr.style.display = pass ? '' : 'none';
    if(pass) total++;
  });
}

/* ============ 月度报告 Tab ============ */
let reportPage='overview', reportEpoch=0, commissionData=null;
const reportViews={overview:'monthOverview',pay:'commissionBoard',people:'personCardsBoard'};
async function loadReportTab(){
  const el = document.getElementById('reportContent');
  if(!el) return;
  const previous=$('reportMonth')?.value;
  const html = `
  <div style="display:flex;gap:10px;margin-bottom:16px;align-items:center;flex-wrap:wrap">
    <label for="reportMonth" style="color:var(--text-sec)">${WB.icon("calendar")} 选择月份</label>
    <select id="reportMonth" onchange="reportChangeMonth()" style="padding:8px;border:1px solid #e5e5ea;border-radius:8px">
      ${_monthOptions()}
    </select>

    <div class="month-nav" role="group" aria-label="月报视图">
      <button data-view="overview" onclick="showMonthView('overview')">月报概览</button>
      <button data-view="pay" id="btnCommission" onclick="showCommissionReport()">提成 / 绩效</button>
      <button data-view="people" id="btnPersonCards" onclick="showPersonCards()">个人卡片</button>
    </div>
    <button class="btn btn-sm" onclick="openInsightsDialog()" title="跨月统计和交付日历">数据洞察</button>
    <button class="btn btn-sm" onclick="_downloadExcel()">下载 Excel</button>
    <div class="month-actions wb-tools">
    <button class="btn btn-sm" onclick="exportCommissionReport()" title="按分集数据生成月度最终提成表（Excel）">${WB.icon("table")}生成提成表</button>
    <button class="btn btn-sm" onclick="openCustomProjects()" title="给剪辑补录不在工作台的项目（只算个人提成，不计组长部数）">${WB.icon("plus")}自定义项目</button>
    <label style="display:flex;align-items:center;gap:4px;font-size:12px;color:var(--text-sec);cursor:pointer" title="仅当月卡前（一卡剪辑）规则有变动时勾选，勾选后卡前提成构成整格标黄">
      <input type="checkbox" id="chkCardRuleChanged" style="width:15px;height:15px"> 本月卡前规则变动（标黄）
    </label>
    </div>
  </div>
  <section id="monthOverview">
    <div id="monthSummary"></div>
    <div id="reportWorkloadBoard" style="margin-bottom:20px"></div>
    <div id="reportBody"></div>
  </section>
  <section id="commissionBoard" hidden></section>
  <section id="personCardsBoard" hidden></section>`;
  el.innerHTML = html;
  if(previous) $('reportMonth').value=previous;
  return showMonthView('overview');
}
function reportChangeMonth(){return showMonthView(reportPage);}
function showCommissionReport(){return showMonthView('pay');}
function showPersonCards(){return showMonthView('people');}

async function _loadPersonCards(){
  const month=$('reportMonth').value;
  const params=new URLSearchParams({month,year:month.slice(0,4)});
  return api('GET','/api/commission/person_cards?'+params);
}

function reportSkeleton(view){
  const line=wbSkeletonLine;
  if(view==='people') return '<div class="person-grid">'+
    `<div class="wb-sheet wb-sk-row">${line('43%',18)}${line('68%')}${line('100%',6)}</div>`.repeat(6)+'</div>';
  return wbSkeletonMetrics(4)+'<div class="wb-sheet">'+
    `<div class="wb-sk-row wb-tools">${line('18%')}${line('32%')}${line('13%')}${line('16%')}</div>`.repeat(5)+'</div>';
}

async function showMonthView(page){
  const seq=++reportEpoch, month=$('reportMonth').value;
  reportPage=page;
  commissionData=null;
  const panel=$(reportViews[page]);
  for(const [key,id] of Object.entries(reportViews)) $(id).hidden=key!==page;
  for(const b of document.querySelectorAll('.month-nav [data-view]')){
    b.setAttribute('aria-pressed',String(b.dataset.view===page));
    b.removeAttribute('aria-busy');
  }
  const selected=document.querySelector('.month-nav [aria-pressed=true]');
  selected.setAttribute('aria-busy','true');
  panel.setAttribute('aria-busy','true');
  const valid=()=>seq===reportEpoch && panel.isConnected && $('reportMonth')?.value===month;
  try{
    if(page==='overview'){
      $('reportWorkloadBoard').replaceChildren();
      const results=await Promise.all([_loadReportData(),renderWorkloadBoard('reportWorkloadBoard',month)]);
      return results.every(x=>x!==false);
    }
    panel.innerHTML=reportSkeleton(page);
    const data=await (page==='people'?_loadPersonCards():
      api('GET','/api/commission/monthly?month='+encodeURIComponent(month)));
    if(!valid())return;
    if(!data?.ok)throw new Error(data?.message||'数据未就绪');
    if(page==='people') renderPersonCards(panel,data,month);
    else{
      commissionData=data;
      renderPay(panel,data);
    }
    return true;
  }catch(error){
    if(valid())panel.innerHTML=`<p class="wb-empty">${escHtml(error.message)} <button class="btn" onclick="reportChangeMonth()">重试</button></p>`;
    return false;
  }finally{
    if(valid()){
      panel.removeAttribute('aria-busy');
      selected.removeAttribute('aria-busy');
    }
  }
}

function renderPersonCards(panel,data,month){
  const cards=data.cards||[], max=Math.max(0,...cards.map(c=>Number(c.annual_total)||0));
  panel.innerHTML=`<div class="wb-tools wb-month-head"><h3>${escHtml(month)} · 个人工作量</h3><span class="wb-muted">${cards.length} 人 · 本月分集及自定义项目</span>
    <button class="btn btn-sm btn-primary" style="margin-left:auto" data-person-export>导出个人集数</button></div>
    <div class="person-grid">`+cards.map((c,i)=>{
      const eps=Number(c.annual_total)||0, custom=Number(c.custom_episodes)||0;
      const tag=custom ? `<span class="wb-custom-tag">含自定义 ${custom} 集</span>` : '';
      return `<article role="button" tabindex="0" aria-haspopup="dialog" class="wb-sheet wb-person-card" style="--i:${Math.min(i,7)}">
        <div class="wb-tools"><b>${escHtml(c.name)}</b>${_roleBadge(c.role)}</div>
        <div class="wb-person-value"><span><strong>${eps}</strong> 集</span>${tag}</div>
        <div class="wb-meter"><i style="width:${Math.max(0,eps/(max||1)*100)}%"></i></div>
        <small class="wb-muted">${(c.details||[]).length} 条记录　查看分集明细 →</small>
      </article>`;
    }).join('')+'</div>'+(cards.length?'':'<p class="wb-empty">本月暂无分集或自定义项目</p>');
  const exportButton=panel.querySelector('[data-person-export]');
  if(exportButton)exportButton.onclick=()=>openPersonExport(month);
  panel.querySelectorAll('.wb-person-card').forEach((el,i)=>{
    el.onclick=()=>openPersonBreakdown(cards[i],month);
    el.onkeydown=e=>{
      if(e.key==='Enter'||e.key===' '){e.preventDefault();el.click();}
    };
  });
}

function openPersonBreakdown(card,month){
  const dlg=document.createElement('dialog');
  dlg.id='personBreakdown';
  dlg.setAttribute('aria-labelledby','personTitle');
  const rows=card.details||[], total=Number(card.annual_total)||0, custom=Number(card.custom_episodes)||0;
  const assigned=rows.filter(row=>!row.is_custom).sort((a,b)=>b.episodes.length-a.episodes.length);
  const added=rows.filter(row=>row.is_custom);
  dlg.innerHTML='<button class="btn btn-sm" style="float:right">关闭</button>'+
    '<h3 id="personTitle">'+escHtml(card.name)+' · 分集明细</h3>'+
    '<p>'+escHtml(month)+'　合计 '+total+' 集'+(custom?'　分集 '+(total-custom)+' 集 · 自定义 '+custom+' 集':'')+'</p>'+
    added.map(row=>
      '<section class="wb-custom-project"><span class="wb-custom-tag">自定义项目</span><b>'+escHtml(row.project)+'</b>'+
      '<p>'+Number(row.count)+' 集'+(row.detail?'　·　'+escHtml(row.detail):'')+'</p></section>'
    ).join('')+
    assigned.map(row=>{
      const nums=row.episodes.filter(v=>/^\d+$/.test(v)).map(Number);
      const other=row.episodes.filter(v=>!/^\d+$/.test(v));
      const ranges=[FenjiCore.numbersToRanges(nums),...other].filter(Boolean).join('、');
      return '<section><b>'+escHtml(row.project)+'</b><p>'+row.episodes.length+' 集　·　'+escHtml(ranges)+'</p></section>';
    }).join('');
  dlg.querySelector('button').onclick=()=>dlg.close();
  dlg.onclose=()=>dlg.remove();
  document.body.append(dlg);
  dlg.showModal();
}

let _commissionSort = {key:'commission',dir:-1};
const wbMoney=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:2});
function payAmount(n,positive=false){
  const v=Number(n)||0;
  return (v<0?'−':v>0&&positive?'+':'')+'¥'+wbMoney.format(Math.abs(v));
}
// 四处共用同一范围选择器。快捷选项直接保存，自填只在按回车或点击应用时提交。
const scopeShortcuts=[0,30,40];
function leaderScopeMax(item){
  const total=Number(item.total_episodes);
  return Number.isInteger(total) && total>0 ? Math.min(999,total) : 999;
}
function leaderScopeButtons(item){
  const current=Number(item.leader_partial_episodes)||0, max=leaderScopeMax(item);
  const custom=current>0 && !scopeShortcuts.includes(current);
  return `<div class="leader-options" role="group" aria-label="项目剪辑范围">${scopeShortcuts.map(n=>
    `<button type="button" data-limit="${n}" aria-pressed="${n===current}"${n>max?' disabled title="超出整剧总集数"':''}>${n?'前 '+n+' 集':'整剧'}</button>`
  ).join('')}
    <label class="leader-custom${custom?' is-set':''}">前
      <input data-scope-input type="text" inputmode="numeric" autocomplete="off" value="${custom?current:''}" placeholder="自填"
        aria-label="自定义前几集" title="填写 1 到 ${max} 的整数，按回车保存">集</label>
    <button type="button" data-scope-apply>应用</button></div>`;
}

function bindLeaderScope(container,item,onSaved){
  const input=container.querySelector('[data-scope-input]');
  async function submit(button){
    const typed=!button.hasAttribute('data-limit');
    const value=typed?input.value.normalize('NFKC').trim():button.dataset.limit;
    const limit=Number(value), max=leaderScopeMax(item);
    if(!/^\d{1,3}$/.test(value) || limit>max || (typed && !limit)){
      toast('请填写 1 到 '+max+' 的整数，整剧请直接选「整剧」','warning');
      input.setAttribute('aria-invalid','true');
      input.focus();input.select();
      return;
    }
    if(await saveLeaderScope(item,limit,container)){
      input.removeAttribute('aria-invalid');
      const custom=!scopeShortcuts.includes(limit);
      input.value=custom?String(limit):'';
      input.closest('.leader-custom').classList.toggle('is-set',custom);
      if(onSaved)onSaved();
    }
  }
  input.oninput=()=>input.removeAttribute('aria-invalid');
  input.onfocus=()=>input.select();
  input.onkeydown=e=>{
    if(e.key!=='Enter'||e.isComposing)return;
    e.preventDefault();e.stopPropagation();
    if(!e.repeat)return submit(container.querySelector('[data-scope-apply]'));
  };
  container.onclick=e=>{
    const button=e.target.closest('[data-limit],[data-scope-apply]');
    if(button && !button.disabled)return submit(button);
  };
}

let scopeSaving=false, exportingCommission=false;
async function saveLeaderScope(item,limit,container){
  const previous=Number(item.leader_partial_episodes)||0;
  if(previous===limit)return true;
  if(typeof fjSyncBusy!=='undefined' && fjSyncBusy){toast('分集正在同步，完成后再调整范围','info');return false;}
  if(exportingCommission)return toast('正在生成提成表，请生成后再调整范围','info');
  if(scopeSaving)return toast('正在保存，请稍后再试','info');
  scopeSaving=true;
  const seq=reportEpoch;
  container.setAttribute('aria-busy','true');
  const controls=[...container.querySelectorAll('button:enabled,input:enabled')];
  controls.forEach(b=>b.disabled=true);
  let saved=false;
  try{
    const res=await api('POST','/api/project/'+encodeURIComponent(item.name)+'/leader_scope',
      {previous,leader_partial_episodes:limit});
    if(!res?.ok)throw new Error(res?.message||'保存失败');
    saved=true;
    item.leader_partial_episodes=limit;
    for(const list of [projects,...allSections.map(s=>s.projects),...Object.values(allProjects)]){
      if(Array.isArray(list))for(const p of list)if(p.name===item.name)p.leader_partial_episodes=limit;
    }
    document.querySelectorAll('.leader-flag').forEach(flag=>{
      if(flag.dataset.project!==item.name)return;
      refreshLeaderFlag(flag,limit);
    });
    if(typeof fjScopeSaved==='function')fjScopeSaved(item.name,limit);
    container.querySelectorAll('[data-limit]').forEach(b=>b.setAttribute('aria-pressed',String(Number(b.dataset.limit)===limit)));
    if(typeof onProjectScopeChanged==='function'){
      try{await onProjectScopeChanged(item.name,limit);}
      catch(_){toast('剪辑范围已保存，请刷新项目进度','warning');}
    }
    if(reportPage==='pay' && commissionData && $('commissionBoard')?.isConnected){
      const month=$('reportMonth').value;
      const latest=await api('GET','/api/commission/monthly?month='+encodeURIComponent(month));
      if(seq===reportEpoch && month===$('reportMonth')?.value){
        if(!latest?.ok)throw new Error('月报刷新失败');
        commissionData=latest;
        updateLeaderTotals(latest);
        paintPayRows();
      }
    }
    toast(limit?'已设为前 '+limit+' 集，组长按半部计奖':'已恢复整剧剪辑和计奖','success');
  }catch(err){
    if(saved && seq===reportEpoch && reportPage==='pay' && $('commissionBoard')){
      commissionData=null;
      $('commissionBoard').innerHTML='<p class="wb-empty">剪辑范围已保存，金额需要重新核对。 <button class="btn" onclick="showCommissionReport()">刷新提成</button></p>';
    }
    toast(saved?'范围已保存，请刷新月报核对金额':err.message,'error');
  }finally{
    controls.forEach(b=>b.disabled=false);
    container.removeAttribute('aria-busy');
    scopeSaving=false;
  }
  return saved;
}

function leaderSummary(row){
  return `<strong>${escHtml(row.name)} · 组奖</strong>
    <span>整剧 <b>${row.full_count}</b> 部</span><span class="leader-amber">半提成 <b>${row.half_count}</b> 部</span>
    <span>折合 <b>${row.group_units}</b> 部</span><strong class="leader-value">${payAmount(row.group_bonus)}</strong>
    <span class="leader-toggle"></span>`;
}

function leaderPanels(data){
  return data.rows.map((r,i)=>!r.group_projects?.length?'':`
    <details class="wb-sheet leader-pay" data-leader="${i}">
      <summary class="wb-tools">${leaderSummary(r)}</summary>
      <div class="wb-tools leader-filter">
        <input type="search" placeholder="搜索项目名或编号" aria-label="搜索组奖项目">
        <label><input type="checkbox"> 只看半提成</label>
        <small class="wb-muted">整剧 ${payAmount(r.group_rate)} · 只剪前段 ${payAmount(r.group_rate/2)}，范围同步到分集、质检和回传</small>
      </div>
      <div class="leader-list"></div>
    </details>`).join('');
}

function drawLeaderRows(panel){
  const row=commissionData.rows[Number(panel.dataset.leader)];
  const query=panel.querySelector('[type=search]').value.trim().toLowerCase();
  const partial=panel.querySelector('[type=checkbox]').checked;
  const list=panel.querySelector('.leader-list'), pos=list.scrollTop;
  list.innerHTML=row.group_projects.map((item,i)=>{
    if(!item.name.toLowerCase().includes(query)||(partial&&!item.leader_partial_episodes))return '';
    return `<div class="leader-item" data-index="${i}">
      <div>${escHtml(item.name)} <small class="wb-muted">已分配 ${item.assigned} 集</small></div>
      ${leaderScopeButtons(item)}
      <b class="${item.leader_partial_episodes?'leader-amber':''}">${payAmount(item.units*row.group_rate)}</b>
    </div>`;
  }).join('')||'<p class="wb-empty">没有符合条件的项目</p>';
  list.querySelectorAll('.leader-item').forEach(el=>{
    bindLeaderScope(el.querySelector('.leader-options'),row.group_projects[Number(el.dataset.index)]);
  });
  list.scrollTop=pos;
}

function updateLeaderTotals(data){
  const board=$('commissionBoard');
  board.querySelector('.pay-metrics').innerHTML=payMetrics(data.summary);
  board.querySelectorAll('.leader-pay').forEach(panel=>{
    const row=data.rows.find(r=>r.name===panel.dataset.name);
    if(!row){panel.remove();return;}
    panel.dataset.leader=data.rows.indexOf(row);
    panel.querySelector('summary').innerHTML=leaderSummary(row);
    if(panel.open)drawLeaderRows(panel);
  });
}

function payMetrics(s={}){
  return `<div><span>本月总提成</span><b class="pay-net${s.total_commission<0?' pay-minus':''}">${payAmount(s.total_commission)}</b></div>
      <div><span>已达标</span><b class="wb-ok">${Number(s.met_quota)||0} <small>/ ${Number(s.total_people)||0} 人</small></b></div>
      <div><span>未达标</span><b class="wb-attn">${Number(s.unmet_quota)||0} 人</b></div>
      <div><span>合计集数</span><b>${Number(s.total_episodes)||0} 集</b></div>`;
}

function renderPay(panel,data){
  panel.innerHTML=`<div class="wb-metrics pay-metrics">${payMetrics(data.summary)}</div>
    ${leaderPanels(data)}
    <div class="wb-sheet">
      <div class="wb-tools wb-pay-tools"><h3>提成明细</h3>
        <span class="wb-muted">按计提集数核对基准，单击列名排序</span>
        <input type="search" id="paySearch" placeholder="搜索姓名或角色" aria-label="搜索姓名或角色" oninput="paintPayRows()">
        <select id="payScope" aria-label="达标筛选" onchange="paintPayRows()">
          <option value="all">全部人员</option><option value="short">只看未达标</option><option value="met">只看达标</option>
        </select>
      </div>
      <div id="payTable"></div>
    </div>`;
  panel.querySelectorAll('.leader-pay').forEach(box=>{
    box.dataset.name=data.rows[Number(box.dataset.leader)].name;
    box.ontoggle=()=>{if(box.open && box.isConnected)drawLeaderRows(box);};
    box.querySelector('.leader-filter').oninput=()=>drawLeaderRows(box);
  });
  paintPayRows();
}

function paintPayRows(){
  if(!commissionData || !$('payTable'))return;
  const q=$('paySearch').value.trim().toLowerCase(), scope=$('payScope').value;
  const {key,dir}=_commissionSort;
  const rows=(commissionData.rows||[]).filter(r=>
    (scope==='all'||!!r.is_complete===(scope==='met')) &&
    [r.name,r.role,_dispRole(r.role)].join(' ').toLowerCase().includes(q));
  rows.sort((a,b)=>{
    if(key==='name')return dir*String(a.name).localeCompare(b.name,'zh-CN');
    if(key==='role'){
      const ranks={'组长':0,'卡前':1,'卡后':2};
      const rank=r=>ranks[_dispRole(r)]??3;
      return dir*(rank(a.role)-rank(b.role))||String(a.name).localeCompare(b.name,'zh-CN');
    }
    return dir*(Number(a[key]||0)-Number(b[key]||0));
  });
  const cols=[['name','姓名'],['role','角色'],['episodes','集数'],['quota','计提 / 基准'],['overtime_bonus','超额奖'],['shortage_penalty','缺集扣款'],['group_bonus','组奖'],['custom_bonus','额外提成'],['commission','提成合计']];
  const th=cols.map(([k,label])=>`<th aria-sort="${key===k?dir>0?'ascending':'descending':'none'}"><button onclick="commissionSort('${k}')">${label}${key===k?(dir>0?' ↑':' ↓'):''}</button></th>`).join('');
  const cell=(value,cls='')=>`<td class="${cls}">${Number(value)?payAmount(value,true):'—'}</td>`;
  const body=rows.map(r=>{
    const n=Number(r.billable_episodes??r.episodes)||0, quota=Number(r.quota)||0;
    const label=!quota?'按集计提':r.is_complete?(n===quota?'达标':'超 '+(n-quota)+' 集'):'差 '+(quota-n)+' 集';
    const status=quota&&!r.is_complete?'short':'met';
    return `<tr>
      <td><strong>${escHtml(r.name)}</strong></td><td>${_roleBadge(r.role)}</td><td>${Number(r.episodes)||0}</td>
      <td class="quota ${status}"><div class="wb-tools">${n} / ${quota||'—'} <small>${label}</small></div>
        ${quota?`<div class="wb-meter"><i style="width:${Math.max(0,Math.min(100,n*100/quota))}%"></i></div>`:''}</td>
      ${cell(r.overtime_bonus,'wb-ok')}${cell(-Math.abs(r.shortage_penalty||0),'pay-minus')}${cell(r.group_bonus)}${cell(r.custom_bonus)}
      <td class="pay-net ${r.commission<0?'pay-minus':''}"><strong>${payAmount(r.commission)}</strong>
      ${!quota?`<small>含按集 ${payAmount((Number(r.commission)||0)-(Number(r.group_bonus)||0)-(Number(r.custom_bonus)||0))}</small>`:''}</td>
    </tr>`;
  }).join('');
  $('payTable').innerHTML=rows.length?`<table><thead><tr>${th}</tr></thead><tbody>${body}</tbody></table>`:'<p class="wb-empty">没有符合条件的提成记录</p>';
}
function _dispRole(role){
  var s = String(role||'');
  if(s.indexOf('组长') >= 0) return '组长';
  if(s.indexOf('一卡') >= 0 || s.indexOf('卡前') >= 0) return '卡前';
  if(s.indexOf('二卡') >= 0 || s.indexOf('卡后') >= 0 || s.indexOf('助理') >= 0) return '卡后';
  return s || '—';
}

// 角色徽章：与团队成员页同一套配色（组长橙 / 卡前蓝 / 卡后绿）
function _roleBadge(role){
  var r = _dispRole(role);
  var ts = (typeof TEAM_TITLE_STYLE !== 'undefined') ? TEAM_TITLE_STYLE[r] : null;
  if(!ts){
    return '<span style="color:var(--text-sec)">'+escHtml(r || '—')+'</span>';
  }
  return '<span style="background:'+ts.bg+';color:'+ts.fg+';border:1px solid '+ts.bd
    + ';padding:1px 8px;border-radius:10px;font-size:10.5px;font-weight:600;white-space:nowrap">'
    + ts.icon + ' ' + escHtml(r) + '</span>';
}

// 表头点击排序（功能2）
function commissionSort(key){
  if(_commissionSort.key === key) _commissionSort.dir = -_commissionSort.dir;
  else _commissionSort = {key:key, dir:key==='name'||key==='role'?1:-1};
  paintPayRows();
}

function _monthOptions(){
  const now = new Date();
  let out = '';
  for(let i=0;i<18;i++){
    const d = new Date(now.getFullYear(), now.getMonth()-i, 1);
    const ym = d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0');
    out += `<option value="${ym}" ${i===0?'selected':''}>${ym}${i===0?' · 本月':''}</option>`;
  }
  return out;
}

let monthRequestId=0;
async function _loadReportData(){
  const id=++monthRequestId;
  if($('monthSummary')) $('monthSummary').replaceChildren();
  const el = document.getElementById('reportBody');
  if(!el) return;
  const monthSel = document.getElementById('reportMonth');
  const month = monthSel ? monthSel.value : '';
  el.innerHTML=reportSkeleton('overview');
  try{
    const d = await api('GET','/api/report/monthly?month=' + encodeURIComponent(month));
    if(id!==monthRequestId || !el.isConnected) return;
    if(!d?.ok) throw new Error(d?.message || '月报读取失败');
    el.innerHTML = _renderReportHTML(d);
    const metrics = el.querySelector('.wb-metrics');
    if(metrics && $('monthSummary')) $('monthSummary').appendChild(metrics);
  }catch(e){
    if(id!==monthRequestId || !el.isConnected) return;
    el.innerHTML = '<div class="wb-empty">月报加载失败 · '+escHtml(e.message)+' <button class="btn" onclick="reportChangeMonth()">重试</button></div>';
    return false;
  }
}

function _renderReportHTML(d){
  const summary = d.summary_by_department || [];
  const projects = d.projects || [];

  const completed=projects.filter(p=>p.custom_status==='已完成').length;
  const n=projects.length, pct=n?Math.round(completed/n*100):0;
  const total=summary.reduce((s,row)=>s+Number(row.total_eps||0),0);
  const delivered=projects.filter(p=>p.delivery_status==='delivered').length;
  let html=`<div class="wb-metrics">
    <div><span>归属本月</span><b>${n} 部</b><small>${summary.length} 个部门</small></div>
    <div><span>项目完成率</span><b class="wb-ok">${n?pct+'%':'—'}</b><small>已完成 ${completed} · 未完成 ${n-completed}</small></div>
    <div><span>已交付项目</span><b>${delivered} 部</b><small>按项目交付状态统计</small></div>
    <div><span>项目总集数</span><b>${total} 集</b><small>${projects.filter(p=>!Number(p.total_episodes)).length} 部未填总集数</small></div>
  </div>`;
  if(!summary.length){
    html += '<div class="wb-empty">'+WB.icon('calendar')+' '+WB.escHtml(d.month||'本月')+' 暂无归属项目</div>';
    return html;
  }

  html += `<h3 style="margin:16px 0 8px">${WB.icon("team")} 按部门汇总</h3>
  <table style="width:100%;border-collapse:collapse;font-size:13px;margin-bottom:20px">
    <thead><tr style="background:#f5f5f7;border-bottom:2px solid #e5e5ea">
      <th style="padding:10px;text-align:left">部门</th>
      <th style="padding:10px;text-align:right">项目数</th>
      <th style="padding:10px;text-align:right">已完成</th>
      <th style="padding:10px;text-align:right">制作中</th>
      <th style="padding:10px;text-align:right">已交付</th>
      <th style="padding:10px;text-align:right">总集数</th>
    </tr></thead><tbody>`;
  summary.forEach(s => {
    html += `<tr style="border-bottom:1px solid #f0f0f0">
      <td style="padding:8px 10px;font-weight:500">${escHtml(s.department||'(未分类)')}</td>
      <td style="padding:8px 10px;text-align:right">${s.total}</td>
      <td style="padding:8px 10px;text-align:right;color:#34c759">${s.completed}</td>
      <td style="padding:8px 10px;text-align:right;color:#ff9500">${s.editing}</td>
      <td style="padding:8px 10px;text-align:right;color:#007aff">${s.delivered}</td>
      <td style="padding:8px 10px;text-align:right">${s.total_eps}</td>
    </tr>`;
  });
  html += '</tbody></table>';

  html += `<h3 style="margin:16px 0 8px">📋 项目清单 (${projects.length} 个)</h3>
  <div class="wb-tools" style="margin-bottom:10px">
    <input id="monthKeyword" placeholder="搜索项目或部门" oninput="filterMonthRows()">
    <select id="monthStage" aria-label="筛选项目状态" onchange="filterMonthRows()"><option value="">全部项目</option><option value="open">未完成</option><option value="done">已完成</option><option value="sent">已交付</option></select>
    <span class="wb-muted" id="monthMatches"></span>
  </div>
  <div style="max-height:400px;overflow-y:auto;border:1px solid #e5e5ea;border-radius:8px">
  <table style="width:100%;border-collapse:collapse;font-size:13px">
    <thead style="position:sticky;top:0;background:#f5f5f7">
      <tr>
        <th style="padding:8px 10px;text-align:left">项目</th>
        <th style="padding:8px 10px;text-align:left">部门</th>
        <th style="padding:8px 10px;text-align:left">状态</th>
      </tr>
    </thead><tbody>`;
  projects.forEach(p => {
    html += `<tr data-month-stage="${p.custom_status==='已完成'?'done':'open'} ${p.delivery_status==='delivered'?'sent':''}" style="border-bottom:1px solid var(--border)">
      <td style="padding:6px 10px"> <button class="wb-project-link" data-project="${escHtml(p.name||'')}" onclick="jumpToProject(this.dataset.project)">${escHtml(p.name||'')}</button></td>
      <td style="padding:6px 10px">${_deptBadge(p.department)}</td>
      <td style="padding:6px 10px">${_monthStatusBadge(p.custom_status)}</td>
    </tr>`;
  });
  html += '</tbody></table></div>';
  return html;
}

// 月度报告：部门 / 状态 徽章（让清单一眼能分级）
function filterMonthRows(){
  const q=$('monthKeyword').value.trim().toLowerCase(), stage=$('monthStage').value;
  let count=0;
  document.querySelectorAll('#reportBody [data-month-stage]').forEach(row=>{
    row.hidden=!row.textContent.toLowerCase().includes(q)||!row.dataset.monthStage.includes(stage);
    if(!row.hidden) count++;
  });
  $('monthMatches').textContent='匹配 '+count+' 部';
}
function _deptBadge(dept){
  var s = String(dept || '').trim();
  if(!s) return '<span style="color:#a1a1a6">—</span>';
  return '<span style="background:#f0f1f3;color:#4b5563;border:1px solid #e2e3e7;padding:1px 8px;border-radius:10px;font-size:11px;white-space:nowrap">🏢 ' + escHtml(s) + '</span>';
}

function _monthStatusBadge(status){
  var s = String(status || '').trim();
  if(!s) return '<span style="background:#f0f0f5;color:#6b7280;border:1px solid #e0e0e6;padding:1px 8px;border-radius:10px;font-size:11px">未设置</span>';
  var bg = '#f0f0f5', fg = '#6b7280', bd = '#e0e0e6', icon = '⚪';
  if(s.indexOf('完成') >= 0){ bg='#e8f5e9'; fg='#2e7d32'; bd='#c3e6c8'; icon='✅'; }
  else if(s.indexOf('质检') >= 0){ bg='#fff8e1'; fg='#b45309'; bd='#fcd9a8'; icon='🔍'; }
  else if(s.indexOf('交付') >= 0){ bg='#e3f2fd'; fg='#1565c0'; bd='#b6dcff'; icon='📦'; }
  else if(s.indexOf('修改') >= 0){ bg='#fdecea'; fg='#b3261e'; bd='#f7c4c0'; icon='✏️'; }
  else if(s.indexOf('审核') >= 0){ bg='#f3e8fd'; fg='#6b21a8'; bd='#e0ccf5'; icon='👀'; }
  else if(s.indexOf('剪辑') >= 0){ bg='#e0f2f1'; fg='#00695c'; bd='#b2dfdb'; icon='✂️'; }
  else if(s.indexOf('分集') >= 0){ bg='#fff3e0'; fg='#e65100'; bd='#ffd7a8'; icon='📋'; }
  return '<span style="background:'+bg+';color:'+fg+';border:1px solid '+bd+';padding:1px 8px;border-radius:10px;font-size:11px;font-weight:600;white-space:nowrap">'+icon+' '+escHtml(s)+'</span>';
}

function _downloadExcel(){
  const month = document.getElementById('reportMonth')?.value || '';
  if(!month) return;
  const key = window.__API_KEY__ || '';
  const url = '/api/report/monthly/export?month=' + month + (key ? '&key=' + encodeURIComponent(key) : '');
  window.open(url, '_blank');
}

// 生成月度最终提成表（复用提成工具的生成规律，直接在工作台产出 Excel）
async function exportCommissionReport(){
  if(scopeSaving)return toast('计奖范围正在保存，请稍后再生成','info');
  if(exportingCommission)return toast('提成表正在生成，请稍候','info');
  const month = document.getElementById('reportMonth')?.value || '';
  if(!month){ toast && toast('请先选择月份','warning'); return; }
  const options={month,open:1,highlight_card_rule:!!$('chkCardRuleChanged')?.checked};
  const msg = '正在按分集数据生成 ' + month + ' 月度提成表...';
  if(typeof toast === 'function') toast(msg, 'info');
  exportingCommission=true;
  try{
    const d = await api('POST', '/api/commission/report', options);
    if(!d || !d.ok){
      alert('生成失败：' + ((d && (d.error || d.message)) || '未知错误'));
      return;
    }
    const info = '✅ 已生成：' + d.path + '\n人员 ' + d.people + ' 人 · 项目 ' + d.projects + ' 部 · '
               + '全组提成 ' + (d.total_commission||0) + ' 元';
    if(typeof toast === 'function') toast('已生成并打开提成表', 'success');
    if(d.issue_count && d.issue_count > 0){
      const list = (d.issues||[]).slice(0, 30).map((s,i)=>'  '+(i+1)+'. '+s).join('\n');
      alert(info + '\n\n⚠️ 数据校验发现 ' + d.issue_count + ' 处问题（请核对）：\n' + list
            + (d.issue_count > 30 ? '\n  ...（共 ' + d.issue_count + ' 条）' : ''));
    } else {
      alert(info + '\n\n✅ 数据校验通过（ID/名称/集数/日期均无异常）');
    }
  }catch(e){
    alert('生成失败：' + e.message);
  }finally{
    exportingCommission=false;
  }
}
