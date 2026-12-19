/* ============ 任务中心 Tab ============ */
let activityVersion=0;
async function loadActivityTab(silent=false){
  const el = $('activityContent'), id=++activityVersion;
  if(!el) return;
  if(!el.querySelector('#actSearch')) el.innerHTML='<p class="wb-empty">读取任务中…</p>';
  try{
    const [data,notices]=await Promise.all([api('GET','/api/activity_log?limit=200'),loadNotifications()]);
    if(id!==activityVersion || !el.isConnected) return;
    if(!data?.ok) throw new Error(data?.message || '任务列表不可用');
    if(silent && el.contains(document.activeElement)) return;
    const saved=['actSearch','actType','actStatus'].map(key=>[key,$(key)?.value||'']);
    el.innerHTML=renderTaskSummary(data,notices||{})+_renderActivityHTML(data);
    for(const [key,val] of saved) if($(key)) $(key).value=val;
    _bindActivityFilters();_filterActivity();
  }catch(e){
    if(id===activityVersion && !silent) el.innerHTML='<p class="wb-empty">'+escHtml(e.message)+' <button class="btn" onclick="loadActivityTab()">重试</button></p>';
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
async function loadReportTab(){
  const el = document.getElementById('reportContent');
  if(!el) return;
  const previous=$('reportMonth')?.value;
  const now = new Date();
  const curMonth = now.getFullYear() + '-' + String(now.getMonth()+1).padStart(2,'0');
  const html = `
  <div style="display:flex;gap:10px;margin-bottom:16px;align-items:center;flex-wrap:wrap">
    <label style="color:var(--text-sec)">📅 选择月份</label>
    <select id="reportMonth" onchange="reportChangeMonth()" style="padding:8px;border:1px solid #e5e5ea;border-radius:8px">
      ${_monthOptions()}
    </select>

    <button class="btn btn-sm" id="btnCommission" onclick="showCommissionReport()" style="background:#af52de;color:#fff" title="从分集数据计算本月每人绩效与提成">💰 提成/绩效</button>
    <button class="btn btn-sm" id="btnPersonCards" onclick="showPersonCards()" style="background:#0071e3;color:#fff" title="年度每人工作量卡片与趋势">👥 个人卡片</button>
    <button class="btn btn-sm" onclick="exportCommissionReport()" style="background:#ff9500;color:#fff" title="按分集数据生成月度最终提成表（Excel）">📊 生成提成表</button>
    <button class="btn btn-sm" onclick="openCustomProjects()" style="background:#5e5ce6;color:#fff" title="给剪辑补录不在工作台的项目（只算个人提成，不计组长部数）">➕ 自定义项目</button>
    <label style="display:flex;align-items:center;gap:4px;font-size:12px;color:var(--text-sec);cursor:pointer" title="仅当月卡前（一卡剪辑）规则有变动时勾选，勾选后卡前提成构成整格标黄">
      <input type="checkbox" id="chkCardRuleChanged" style="width:15px;height:15px"> 本月卡前规则变动（标黄）
    </label>
    <button class="btn btn-sm" onclick="openInsightsDialog()" title="跨月统计、状态和交付日历">数据洞察</button>
    <button class="btn btn-sm" onclick="_downloadExcel()" style="background:#34c759;color:#fff">📥 下载 Excel</button>
  </div>
  <div id="monthSummary"></div>
  <div id="reportWorkloadBoard" style="margin-bottom:20px"></div>
  <div id="commissionBoard" style="margin-bottom:20px"></div>
  <div id="personCardsBoard" style="margin-bottom:20px"></div>
  <div id="reportBody">正在加载...</div>`;
  el.innerHTML = html;
  if(previous) $('reportMonth').value=previous;
  reportChangeMonth();
}
function reportChangeMonth(){
  _loadReportData();
  for(const id of ['commissionBoard','personCardsBoard']) if($(id)) $(id).replaceChildren();
  _setActiveBtn('');
  if($('reportWorkloadBoard')) $('reportWorkloadBoard').replaceChildren();
  if(typeof renderWorkloadBoard==='function') renderWorkloadBoard('reportWorkloadBoard');
}

// 按钮反馈：高亮当前视图按钮 + 显示加载态
function _setActiveBtn(activeId){
  ['btnCommission','btnPersonCards'].forEach(function(id){
    const b = document.getElementById(id);
    if(!b) return;
    if(id === activeId){ b.style.outline = '2px solid #fff'; b.style.boxShadow = '0 0 0 3px rgba(0,0,0,.25)'; b.style.transform='scale(1.04)'; }
    else { b.style.outline = ''; b.style.boxShadow = ''; b.style.transform=''; }
  });
}
function _btnLoading(id, on){
  const b = document.getElementById(id);
  if(!b) return;
  const txt = id === 'btnCommission' ? '💰 提成/绩效' : '👥 个人卡片';
  if(on){ b.dataset.orig = b.innerHTML; b.innerHTML = txt + ' ⏳'; b.disabled = true; }
  else { b.innerHTML = b.dataset.orig || txt; b.disabled = false; b.dataset.orig=''; }
}

// 个人工作量卡片（功能2）：年度逐月集数 + 角色 + 汇总 + 趋势
async function showPersonCards(){
  _setActiveBtn('btnPersonCards');
  _btnLoading('btnPersonCards', true);
  await _loadPersonCards();
  _btnLoading('btnPersonCards', false);
}
async function _loadPersonCards(){
  const el = document.getElementById('personCardsBoard');
  if(!el) return;
  el.innerHTML = '<div style="text-align:center;padding:20px;color:var(--text-sec)">👥 正在加载个人卡片...</div>';
  try{
    // 跟随月度报告页选中的月份（默认当前月）
    const monthSel = document.getElementById('reportMonth');
    const month = monthSel ? (monthSel.value || '') : '';
    let url = '/api/commission/person_cards';
    const qs = [];
    if(month){ qs.push('month=' + encodeURIComponent(month)); qs.push('year=' + encodeURIComponent(month.slice(0,4))); }
    if(qs.length) url += '?' + qs.join('&');
    const d = await api('GET', url);
    if($('reportMonth')?.value!==month) return;
    if(!d || !d.ok){ el.innerHTML = '<div style="color:var(--red);padding:12px">'+escHtml(d?.message||'加载失败')+'</div>'; return; }
    const cards = d.cards || [];
    const focusMonth = d.month || month || '';
    if(!cards.length){ el.innerHTML = '<div style="color:var(--text-sec);padding:20px;text-align:center">'+(focusMonth?escHtml(focusMonth):escHtml(d.year))+' 暂无分集数据</div>'; return; }
    // 若指定了月份，就只展示该月；否则展示全年 12 个月
    const months = focusMonth ? [focusMonth] : ['01','02','03','04','05','06','07','08','09','10','11','12'].map(m=>d.year+'-'+m);
    const maxTotal = Math.max(...cards.map(c=>c.annual_total), 1);
    let html = '<div style="background:#fff;border:1px solid var(--border,#e5e5ea);border-radius:12px;padding:14px">'
      + '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px">'
      + '<h4 style="margin:0;font-size:14px">👥 个人工作量卡片（'+(focusMonth?escHtml(focusMonth)+' 月 · ':escHtml(d.year)+' 年 · ')+cards.length+' 人）</h4>'
      + '<span style="font-size:11px;color:var(--text-sec)">点击上方按钮即可刷新 · 数据实时来自分集</span>'
      + '</div><div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:12px">';
    cards.forEach(c => {
      const barW = Math.round(c.annual_total/maxTotal*100);
      const monthCells = months.map(m => {
        const v = c.monthly[m] || 0;
        return '<div style="flex:1;text-align:center"><div style="font-size:10px;color:var(--text-sec)">'+m.slice(5)+'</div>'
          + '<div style="font-size:11px;font-weight:600">'+(v||'·')+'</div></div>';
      }).join('');
      html += '<div style="border:1px solid var(--border,#e5e5ea);border-radius:10px;padding:10px">'
        + '<div style="display:flex;justify-content:space-between;align-items:center">'
        + '<span style="font-weight:700;font-size:14px">'+escHtml(c.name)+'</span>'
        + '<span style="font-size:11px;color:var(--text-sec)">'+escHtml(c.role)+'</span></div>'
        + '<div style="font-size:11px;color:var(--text-sec);margin:6px 0">'+(focusMonth?'本月 <b style="color:#0071e3">'+c.annual_total+'</b> 集':'年度 <b style="color:#0071e3">'+c.annual_total+'</b> 集 · 参与 '+c.month_count+' 个月 · 峰值 <b>'+c.best_eps+'</b> 集('+escHtml(c.best_month||'—')+')')+'</div>'
        + '<div style="display:flex;align-items:center;gap:8px;margin-bottom:8px">'
        + '<div style="flex:1;height:8px;background:#f0f2f5;border-radius:4px;overflow:hidden"><div style="width:'+barW+'%;height:100%;background:linear-gradient(90deg,#5ac8fa,#0071e3);border-radius:4px"></div></div>'
        + '</div>'
        + '<div style="display:flex;gap:2px;margin-top:6px">'+monthCells+'</div>'
        + '</div>';
    });
    html += '</div></div>';
    el.innerHTML = html;
  }catch(e){
    el.innerHTML = '<div style="color:var(--red);padding:12px">加载失败: '+escHtml(e.message)+'</div>';
  }
}

// 提成/绩效全链路报表（功能1）：从分集数据计算每人绩效+提成，支持各维度排序
let _commissionSort = {key:'commission', dir:-1};
async function showCommissionReport(){
  _setActiveBtn('btnCommission');
  _btnLoading('btnCommission', true);
  await _loadCommissionReport();
  _btnLoading('btnCommission', false);
}
async function _loadCommissionReport(){
  const el = document.getElementById('commissionBoard');
  if(!el) return;
  const month = document.getElementById('reportMonth')?.value || '';
  el.innerHTML = '<div style="text-align:center;padding:20px;color:var(--text-sec)">💰 正在计算提成/绩效...</div>';
  try{
    const d = await api('GET','/api/commission/monthly?month=' + encodeURIComponent(month));
    if($('reportMonth')?.value!==month) return;
    if(!d || !d.ok){ el.innerHTML = '<div style="color:var(--red);padding:12px">' + escHtml(d?.message||'加载失败') + '</div>'; return; }
    const s = d.summary || {};
    let rows = d.rows || [];
    // 排序：按当前 key + dir
    const {key, dir} = _commissionSort;
    rows = rows.slice().sort(function(a,b){
      let va=a[key], vb=b[key];
      // 角色列按 组长 → 卡前 → 卡后 的业务顺序排，不是按字面串排
      if(key==='role'){
        const _rk = {'组长':0, '卡前':1, '卡后':2};
        let ra = _rk[_dispRole(va)], rb = _rk[_dispRole(vb)];
        ra = (ra===undefined ? 9 : ra); rb = (rb===undefined ? 9 : rb);
        if(ra !== rb) return dir*(ra-rb);
        return String(a.name||'').localeCompare(String(b.name||''));
      }
      if(key==='name'){ va=String(va||''); vb=String(vb||''); return dir*(va<vb?-1:va>vb?1:0); }
      va=Number(va||0); vb=Number(vb||0);
      return dir*(va-vb);
    });
    // 可排序列定义
    const cols = [
      {k:'name', label:'姓名'},
      {k:'role', label:'角色'},
      {k:'episodes', label:'集数', right:true},
      {k:'quota', label:'基准', right:true},
      {k:'is_complete', label:'达标', center:true},
      {k:'overtime_bonus', label:'超额', right:true},
      {k:'shortage_penalty', label:'缺集扣', right:true},
      {k:'group_bonus', label:'组奖', right:true},
      {k:'commission', label:'提成', right:true},
    ];
    let html = '<div style="background:#fff;border:1px solid var(--border,#e5e5ea);border-radius:12px;padding:14px">';
    html += '<div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;margin-bottom:10px">'
      + '<h4 style="margin:0;font-size:14px">💰 提成 / 绩效（' + escHtml(month) + ' · 分集数据）</h4>'
      + '<span style="font-size:12px;color:var(--text-sec)">总提成 <b style="color:#af52de">'+ (s.total_commission||0) +'</b> 元 · 达标 '+s.met_quota+'/'+s.total_people+' · 集数 '+s.total_episodes+' · 点击表头排序</span>'
      + '</div>';
    html += '<table style="width:100%;border-collapse:collapse;font-size:12px">'
      + '<thead><tr style="background:#f5f5f7;border-bottom:2px solid #e5e5ea">'
      + cols.map(function(c){
        const align = c.right ? 'text-align:right' : (c.center ? 'text-align:center' : 'text-align:left');
        const arrow = key===c.k ? (dir>0?' ▲':' ▼') : '';
        const sortable = c.k !== 'is_complete';
        return '<th style="padding:8px;'+align+';cursor:'+(sortable?'pointer':'default')+';user-select:none" '
          + (sortable ? 'onclick="commissionSort(\''+c.k+'\')" title="'+(c.k==='role'?'按 组长→卡前→卡后 排序':'点击排序')+'"' : '')
          + '>'+c.label+arrow+'</th>';
      }).join('')
      + '</tr></thead><tbody>';
    rows.forEach(r => {
      html += '<tr style="border-bottom:1px solid #f0f0f0">'
        + '<td style="padding:6px 8px">'+escHtml(r.name)+'</td>'
        + '<td style="padding:6px 8px;color:var(--text-sec)">'+_roleBadge(r.role)+'</td>'
        + '<td style="padding:6px 8px;text-align:right">'+r.episodes+'</td>'
        + '<td style="padding:6px 8px;text-align:right">'+(r.quota||'—')+'</td>'
        + '<td style="padding:6px 8px;text-align:center;color:'+(r.is_complete?'#34c759':'#ff3b30')+'">'+(r.is_complete?'✔':'✘')+'</td>'
        + '<td style="padding:6px 8px;text-align:right;color:#34c759">'+(r.overtime_bonus||0)+'</td>'
        + '<td style="padding:6px 8px;text-align:right;color:#ff3b30">'+(r.shortage_penalty||0)+'</td>'
        + '<td style="padding:6px 8px;text-align:right">'+(r.group_bonus||0)+'</td>'
        + '<td style="padding:6px 8px;text-align:right;font-weight:700;color:'+(r.commission>=0?'#0071e3':'#c5221f')+'">'+(r.commission||0)+'</td>'
        + '</tr>';
    });
    html += '</tbody></table></div>';
    el.innerHTML = html;
  }catch(e){
    el.innerHTML = '<div style="color:var(--red);padding:12px">加载失败: '+escHtml(e.message)+'</div>';
  }
}
// 角色显示名：统一为三种（组长 / 卡前 / 卡后）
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
  _loadCommissionReport();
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
  el.innerHTML = '<div style="text-align:center;padding:30px;color:#86868b">🔍 正在加载 ' + (month||'') + ' 报告...</div>';
  try{
    const d = await api('GET','/api/report/monthly?month=' + encodeURIComponent(month));
    if(id!==monthRequestId || !el.isConnected) return;
    if(!d.ok){ el.innerHTML = '<div style="color:#ff3b30;padding:20px">加载失败</div>'; return; }
    el.innerHTML = _renderReportHTML(d);
    const metrics = el.querySelector('.wb-metrics');
    if(metrics && $('monthSummary')) $('monthSummary').appendChild(metrics);
  }catch(e){
    if(id!==monthRequestId) return;
    el.innerHTML = '<div style="color:#ff3b30;padding:20px">加载失败: '+escHtml(e.message)+'</div>';
  }
}

function _renderReportHTML(d){
  const fmtSize = (b) => { b = Number(b)||0; if(b<1024) return b+'B'; if(b<1048576) return (b/1024).toFixed(1)+'KB'; if(b<1073741824) return (b/1048576).toFixed(1)+'MB'; return (b/1073741824).toFixed(2)+'GB'; };
  const ds = d.delivery_stats || {};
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
    <div><span>当月回传量</span><b>${fmtSize(ds.total_bytes)}</b><small>按实际回传时间 · ${ds.file_count||0} 个文件</small></div>
  </div>`;
  if(!summary.length){
    html += '<div style="text-align:center;padding:60px;color:#86868b">📭 ' + d.month + ' 没有设置月份的项目</div>';
    return html;
  }

  html += `<h3 style="margin:16px 0 8px">🏢 按部门汇总</h3>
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
  const month = document.getElementById('reportMonth')?.value || '';
  if(!month){ toast && toast('请先选择月份','warning'); return; }
  const highlight = document.getElementById('chkCardRuleChanged')?.checked ? true : false;
  const msg = '正在按分集数据生成 ' + month + ' 月度提成表...';
  if(typeof toast === 'function') toast(msg, 'info');
  try{
    const d = await api('POST', '/api/commission/report', {month: month, open: 1, highlight_card_rule: highlight});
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
  }
}
