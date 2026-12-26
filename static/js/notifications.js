// 通知中心：交付提醒(逾期/今日/即将) + 待办提醒
// 可操作性：逾期/即将可改期或忽略；待办可勾选完成。
// 被忽略的提醒记在 localStorage，下次不再计入角标/展示。

let notifRequest=0;
function notifKey(kind,p,today){
  return JSON.stringify([kind,p.name,p.date||today,today]);
}
async function loadNotifications(){
  const seq=++notifRequest;
  try{
    const d=await api('GET','/api/notifications');
    if(!d?.ok) throw new Error('通知数据未就绪');
    if(seq!==notifRequest) return window._notifData;
    let dismissed=[];
    try{ dismissed=JSON.parse(localStorage.getItem('wbNotifDay')||'{}')[d.today]||[]; }catch(_){}
    const ignored=new Set(dismissed);
    for(const k of ['overdue','today_deliver','upcoming']){
      d[k]=(d[k]||[]).filter(p=>!ignored.has(notifKey(k,p,d.today)));
    }
    window._notifData=d;
    updateNotifBadge();
  }catch(e){
    if(seq===notifRequest) window._notifData={...window._notifData,ok:false};
  }
  return window._notifData;
}
function closeNotifications(){ $('wbNotifications')?.remove(); window._notifBodyEl=null; }
function notifGo(name){ closeNotifications(); jumpToProject(name); }

function updateNotifBadge(){
  const b = document.getElementById('notifBadge');
  if(!b) return;
  const d = window._notifData || {};
  const n = (d.overdue||[]).length + (d.today_deliver||[]).length + (d.upcoming||[]).length + (d.todos||[]).reduce((s,t)=>s+Number(t.count||0),0);
  b.title = '交付提醒和未完成待办，共 '+n+' 条';
  const taskBadge=$('taskBadge');
  const pending=n-(d.upcoming||[]).length;
  if(taskBadge){
    taskBadge.textContent=pending>99?'99+':String(pending);
    taskBadge.hidden=!pending; taskBadge.title='逾期、今日交付和待办';
  }
  if(n > 0){ b.style.display = 'inline-block'; b.textContent = n > 99 ? '99+' : n; }
  else b.style.display = 'none';
}
function openNotifications(){
  closeNotifications();
  const overlay = document.createElement('div');
  overlay.id='wbNotifications';
  overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.4);z-index:22000;display:flex;align-items:flex-start;justify-content:flex-end';
  overlay.onclick = function(e){ if(e.target===overlay) closeNotifications(); };
  const box = document.createElement('div');
  box.style.cssText = 'width:440px;max-width:94vw;height:100vh;background:#fff;box-shadow:-12px 0 40px rgba(0,0,0,.15);display:flex;flex-direction:column;animation:notifSlide .25s cubic-bezier(.4,0,.2,1)';
  const head = document.createElement('div');
  head.style.cssText = 'padding:16px 18px;border-bottom:1px solid var(--border,#e5e5ea);display:flex;align-items:center;justify-content:space-between';
  head.innerHTML = '<h3 style="margin:0;font-size:15px">🔔 通知中心</h3><div style="display:flex;gap:8px;align-items:center"><button class="btn btn-sm" onclick="notifRefresh()">🔄</button><button onclick="closeNotifications()" aria-label="关闭通知" style="border:none;background:none;font-size:18px;cursor:pointer">✕</button></div>';
  const body = document.createElement('div');
  body.style.cssText = 'flex:1;overflow-y:auto;padding:14px 16px';
  window._notifBodyEl = body;
  box.appendChild(head);
  box.appendChild(body);
  overlay.appendChild(box);
  document.body.appendChild(overlay);
  const style = document.createElement('style');
  style.id = 'notifSlideStyle';
  if(!document.getElementById('notifSlideStyle')){
    style.textContent = '@keyframes notifSlide{from{transform:translateX(40px);opacity:0}to{transform:translateX(0);opacity:1}}';
    document.head.appendChild(style);
  }
  body.textContent='加载提醒中…';
  notifRefresh();
}
function notifGroup(title, color, items, renderItem){
  if(!items || !items.length) return '';
  const rows = items.map(renderItem).join('');
  return '<div style="margin-bottom:16px"><div style="font-size:12px;font-weight:600;color:'+color+';margin-bottom:6px">'+title+' ('+items.length+')</div>'+rows+'</div>';
}
function notifRow(inner, name, actions){
  const go = name ? 'onclick="notifGo(\'' + jsq(name) + '\')"' : '';
  const acts = actions ? '<div onclick="event.stopPropagation()" style="display:flex;gap:6px;margin-top:6px">'+actions+'</div>' : '';
  return '<div style="padding:9px 12px;background:#fafafa;border:1px solid var(--border,#e5e5ea);border-radius:9px;margin-bottom:6px;font-size:13px;cursor:'+(name?'pointer':'default')+'" '+go+'>'+inner+acts+'</div>';
}
function renderNotifBody(body){
  const d = window._notifData || {};
  let html = d.ok ? '' : '<div class="qa-failure-summary">刷新失败，当前提醒可能不完整。请重试。</div>';
  let history = '';

  // 最近完成事件（质检/回传/交付/剪辑）—— 用户真正关心的
  const evs = Array.isArray(d.events) ? d.events.filter(e=>e.title||e.detail) : [];
  if(evs.length){
    const banner=html; html='';
    const STYLE = {
      qa_done:  {bg:'#fff8e1', fg:'#b45309', ic:'🔍', name:'质检完成'},
      deliver:  {bg:'#e3f2fd', fg:'#1565c0', ic:'📦', name:'回传完成'},
      sync:     {bg:'#e0f2f1', fg:'#00695c', ic:'✂️', name:'剪辑同步'}
    };
    html += '<div style="margin-bottom:16px"><div style="font-size:12px;font-weight:600;color:#0071e3;margin-bottom:6px">最近动态 ('+evs.length+')</div>';
    evs.forEach(function(ev,i){
      if(i===4) html+='<details><summary style="cursor:pointer">展开更早的记录</summary>';
      const st = ev.kind==='fm_review' ? {bg:'#e0f2f1',fg:'#146457',ic:'✓',name:'本轮修改已收齐'} : STYLE[ev.type] || {bg:'#f0f0f5', fg:'#6b7280', ic:'ℹ️', name:'事件'};
      const isErr = (ev.status === 'error');
      const bg = isErr ? '#fdecea' : st.bg;
      const fg = isErr ? '#b3261e' : st.fg;
      const title = ev.title || st.name;
      const go = ev.project && ev.kind!=='fm_review' ? 'onclick="notifGo(\'' + jsq(ev.project) + '\')"' : '';
      html += '<div style="padding:9px 12px;background:'+bg+';border:1px solid rgba(0,0,0,.06);border-radius:9px;margin-bottom:6px;font-size:13px;cursor:'+(ev.project?'pointer':'default')+'" '+go+'>'
        + '<div style="display:flex;align-items:center;gap:6px">'
        +   '<span>'+st.ic+'</span>'
        +   '<b style="color:'+fg+'">'+escHtml(title)+'</b>'
        +   '<span style="margin-left:auto;font-size:11px;color:#a1a1a6">'+escHtml(String(ev.time||'').slice(5,16))+'</span>'
        + '</div>'
        + '<div style="font-size:12px;color:#555;margin-top:3px;word-break:break-all">'+escHtml(ev.project||'')+'</div>'
        + (ev.detail ? '<div style="font-size:11.5px;color:#86868b;margin-top:2px">'+escHtml(ev.detail)+'</div>' : '')
        + (ev.kind==='fm_review' && ev.round && window.WB?.fmReview?.number(ev.project)===ev.round
            ? '<div style="margin-top:6px"><button class="btn btn-sm" data-fmr="detail" data-fmr-round="'+Number(ev.round)+'" data-fmr-project="'+escHtml(ev.project)+'">查看当前轮次</button></div>'
            : '')
        + (ev.type==='qa_done' && ev.has_report
            ? '<div style="margin-top:6px"><button class="btn btn-sm" onclick="event.stopPropagation();openQaReportFor(\''+jsq(ev.project||'')+'\')">📄 查看报告</button></div>'
            : '')
        + '</div>';
    });
    if(evs.length>4) html+='</details>';
    history=html+'</div>'; html=banner;
  }

  html += notifGroup('⚠️ 初版逾期 ('+ (d.today||'') +')', '#c5221f', d.overdue, function(p){
    return notifRow('<b>'+escHtml(p.name)+'</b> <span style="color:#c5221f;font-size:11px;margin-left:6px">逾期 '+escHtml(p.date)+'</span>'+(p.department?'<div style="font-size:11px;color:#86868b">'+escHtml(p.department)+'</div>':''), p.name,
      '<button class="btn btn-sm" onclick="notifReschedule(\''+jsq(p.name||'')+'\',\''+jsq(p.date)+'\')">🗓 改期</button>'
      +'<button class="btn btn-sm" onclick="notifDismiss(\'overdue:'+jsq(p.name||'')+'\')">今天忽略</button>');
  });
  html += notifGroup('今日待交初版', '#137333', d.today_deliver, function(p){
    return notifRow('<b>'+escHtml(p.name)+'</b>'+(p.department?'<div style="font-size:11px;color:#86868b">'+escHtml(p.department)+'</div>':''), p.name,
      '<button class="btn btn-sm" onclick="notifDismiss(\'today_deliver:'+jsq(p.name||'')+'\')">今天忽略</button>');
  });
  html += notifGroup('初版待交 (3天内)', '#ff9f0a', d.upcoming, function(p){
    return notifRow('<b>'+escHtml(p.name)+'</b> <span style="font-size:11px;color:#ff9f0a;margin-left:6px">'+escHtml(p.date)+'</span>'+(p.department?'<div style="font-size:11px;color:#86868b">'+escHtml(p.department)+'</div>':''), p.name,
      '<button class="btn btn-sm" onclick="notifReschedule(\''+jsq(p.name||'')+'\',\''+jsq(p.date)+'\')">🗓 改期</button>'
      +'<button class="btn btn-sm" onclick="notifDismiss(\'upcoming:'+jsq(p.name||'')+'\')">今天忽略</button>');
  });
  html += notifGroup('📌 待办提醒', '#0071e3', d.todos, function(t){
    const proj = jsq(t.project||'');
    const items = (t.items||[]).slice(0,5).map(function(it){
      return '<div style="display:flex;align-items:center;gap:8px;font-size:12px;color:#555;padding:2px 0"><input type="checkbox" onchange="notifTodoDone(\''+proj+'\','+it.id+',this.checked)"><span>'+escHtml(it.text)+'</span></div>';
    }).join('');
    return notifRow('<b>'+escHtml(t.project)+'</b> <span style="font-size:11px;color:#86868b">('+t.count+' 条待办)</span>'+items);
  });
  html+=history;
  if(!html) html = '<div style="color:#86868b;text-align:center;padding:40px 0">🎉 暂无提醒</div>';
  else html += '<div style="margin-top:16px"><button class="btn" style="width:100%" onclick="closeNotifications();switchTab(\'activity\')">🗂️ 打开任务中心</button></div>';
  // 审核流超时预警（功能5）
  html += '<div id="auditAlertSlot"></div>';
  body.innerHTML = html;
  loadAuditAlerts();
}

// 审核流超时提醒（功能5）：卡在审核/质检/修改超过3天的项目，责任到人
async function loadAuditAlerts(){
  const slot = document.getElementById('auditAlertSlot');
  if(!slot) return;
  try{
    const d = await api('GET','/api/audit/alerts?stale_days=3');
    if(!d || !d.ok || !d.alerts || !d.alerts.length){ return; }
    const rows = d.alerts.slice(0, 10).map(function(a){
      return '<div style="padding:8px 10px;background:#fff5f5;border:1px solid #ffd7d7;border-radius:8px;margin-bottom:6px;font-size:12px">'
        + '<b>'+escHtml(a.name)+'</b> <span style="color:#c5221f">卡在「'+escHtml(a.status)+'」'+a.days_stuck+' 天</span>'
        + '<div style="color:#86868b;margin-top:3px">👤 负责人：'+escHtml(a.owner||'未指派')+' · '+escHtml(a.department||'')+'</div>'
        + '</div>';
    }).join('');
    slot.innerHTML = '<div style="margin-top:16px;font-size:13px;font-weight:700">⚠️ 审核流超时预警 ('+d.alerts.length+')</div>' + rows
      + '<div style="margin-top:6px"><button class="btn btn-sm" onclick="closeNotifications();switchTab(\'activity\')">🗂️ 处理待办</button></div>';
  }catch(e){}
}

// 改期：弹日期选择器，设置新交付日期
function notifReschedule(name, oldDate){
  $('notifDateModal')?.remove();
  const overlay = document.createElement('div');
  overlay.id='notifDateModal';
  overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.35);z-index:23000;display:flex;align-items:center;justify-content:center';
  overlay.onclick = function(e){ if(e.target===overlay) overlay.remove(); };
  overlay.innerHTML = '<div style="background:#fff;border-radius:14px;padding:18px;width:320px;box-shadow:0 16px 48px rgba(0,0,0,.25)">'
    + '<div style="font-size:15px;font-weight:600;margin-bottom:12px">🗓 改期 · '+escHtml(name)+'</div>'
    + '<div style="font-size:12px;color:#86868b;margin-bottom:8px">原交付日期：'+escHtml(oldDate)+'</div>'
    + '<input type="date" id="notifNewDate" style="width:100%;padding:8px;border:1px solid #d1d5db;border-radius:8px;font-size:14px">'
    + '<div style="display:flex;gap:8px;margin-top:14px;justify-content:flex-end">'
    + '<button class="btn" onclick="document.getElementById(\'notifDateModal\').remove()">取消</button>'
    + '<button class="btn btn-primary" onclick="notifRescheduleGo(\''+jsq(name)+'\',this)">确定</button></div></div>';
  document.body.appendChild(overlay);
  document.getElementById('notifNewDate').focus();
}
function notifRescheduleGo(name, btn){
  const d = document.getElementById('notifNewDate');
  if(!d || !d.value){ toast('请选择日期','warning'); return; }
  const p = '/api/project/' + encodeURIComponent(name) + '/delivered_date';
  api('POST', p, { date: d.value }).then(function(r){
    if(r && r.ok){
      toast('✅ 已改期 ' + name + ' → ' + d.value, 'success');
      // 关闭弹层
      $('notifDateModal')?.remove();
      notifRefresh();
    } else toast((r&&r.message)||'改期失败','error');
  }).catch(function(e){ toast('改期失败: '+e.message,'error'); });
}
// 忽略某条提醒
function notifDismiss(key){
  const d=window._notifData;
  const i=key.indexOf(':'),kind=key.slice(0,i);
  const p=d[kind].find(v=>v.name===key.slice(i+1));
  if(!p) return;
  try{
    const prev=JSON.parse(localStorage.getItem('wbNotifDay')||'{}')[d.today]||[];
    localStorage.setItem('wbNotifDay',JSON.stringify({[d.today]:[...prev,notifKey(kind,p,d.today)]}));
  }catch(_){ return toast('无法保存忽略状态','warning'); }
  toast('今天不再提醒此交期，改期后会重新提醒','info');
  notifRefresh();
}
function notifTodoDone(project, id, done){
  const p = '/api/project/' + encodeURIComponent(project) + '/todos/' + id;
  api('PUT', p, { done: !!done }).then(function(r){
    if(r && r.ok){ toast(done?'✅ 已完成待办':'↩️ 已恢复待办','success'); notifRefresh(); }
    else { toast('操作失败','error'); notifRefresh(); }
  }).catch(function(e){ toast('操作失败: '+e.message,'error'); notifRefresh(); });
}
// 刷新通知面板 + 角标
function notifRefresh(){
  loadNotifications().then(function(){
    if(window._notifBodyEl?.isConnected) renderNotifBody(window._notifBodyEl);
  });
}

setInterval(()=>{ if(!document.hidden && !$('wbNotifications')) loadNotifications(); },300000);
document.addEventListener('keydown',e=>{ if(e.key==='Escape'){ if($('notifDateModal')) $('notifDateModal').remove(); else closeNotifications(); } });
