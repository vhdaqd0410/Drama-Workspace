// 工具函数 + 常量 + 渲染函数
/* ============ Config & Utils ============ */
const API='';
let projects=[], allSections=[], allProjects={}, fenjiLight=[], qaRunning=false, pollDashboard=null, pollQA=null, qaStartTime=0;

function $(id){return document.getElementById(id)}
function el(tag,cls,html){const e=document.createElement(tag);if(cls)e.className=cls;if(html!==undefined)e.innerHTML=html;return e}
async function api(method,path,body){const opts={method,headers:{}};if(body!==undefined){if(body instanceof FormData){opts.body=body}else{opts.headers['Content-Type']='application/json';opts.body=JSON.stringify(body)}}const r=await fetch(API+path,opts);const ct=r.headers.get('content-type')||'';if(!r.ok){let msg=r.status+' '+r.statusText;try{const j=await r.json();if(j&&(j.message||j.msg||j.error))msg=j.message||j.msg||j.error;}catch(e){}throw new Error(msg)}return ct.includes('application/json')?r.json():r.text()}

// 安全地把任意字符串嵌入 JS 单引号字符串（用于 onclick 属性等）。
// escHtml/htm 只处理 HTML 实体，浏览器解析 onclick 属性时会先解码实体再交给 JS，
// 导致 ' 被实体转义后仍能逃逸出 JS 字符串 → XSS。jsq 额外转义 \ 与换行、</script>。
function jsq(s){
  if(s===undefined||s===null)return '';
  return String(s)
    .replace(/\\/g,'\\\\')
    .replace(/&/g,'&amp;')
    .replace(/'/g,"\\'")
    .replace(/"/g,'&quot;')
    .replace(/\r/g,'\\r')
    .replace(/\n/g,'\\n')
    .replace(/</g,'\\u003C')
    .replace(/>/g,'\\u003E');
}
// 统一 HTML 内容转义（各文件已有的 escHtml/htm 行为不一致，这里给一个兜底别名）
window.jsq = jsq;

function toast(msg,type='info',duration){
  return WB.toast(msg,type,duration);
}

/* ============ 提示音 + 质检完成全局弹窗 ============ */
// 软件没有托盘气泡，后台时靠 SSE 事件 + 强制唤前置来解决「感知不到」
function playNotifySound(kind){
  try{
    var AC = window.AudioContext || window.webkitAudioContext;
    if(!AC) return;
    if(!window._notifyAC) window._notifyAC = new AC();
    var ctx = window._notifyAC;
    if(ctx.state === 'suspended'){ try{ ctx.resume(); }catch(_){} }
    var freqs = (kind === 'error') ? [520, 392] : [880, 1175];
    var t0 = ctx.currentTime;
    freqs.forEach(function(f, i){
      var osc = ctx.createOscillator();
      var gain = ctx.createGain();
      osc.type = 'sine';
      osc.frequency.value = f;
      gain.gain.setValueAtTime(0.0001, t0 + i * 0.18);
      gain.gain.exponentialRampToValueAtTime(0.18, t0 + i * 0.18 + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, t0 + i * 0.18 + 0.16);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(t0 + i * 0.18);
      osc.stop(t0 + i * 0.18 + 0.18);
    });
  }catch(_){}
}

function openQaReportFor(name){
  if(!name) return;
  var path = '/api/project/' + encodeURIComponent(name) + '/qa_report?fmt=html';
  var u = (typeof _qaApiUrl === 'function') ? _qaApiUrl(path) : path;
  window.open(u, '_blank');
}

function _showQaDoneModal(p){
  p = p || {};
  var name = p.project || '未命名项目';
  var passed = parseInt(p.passed) || 0;
  var warn = parseInt(p.warnings) || 0;
  var fail = parseInt(p.failed) || 0;
  var ok = fail === 0;
  // 1) 先把窗口拉到前台（最小化/托盘时也能看到弹窗）
  if(document.hidden || !document.hasFocus()) return;
  // 2) 提示音
  if(!window.__IS_DESKTOP__) playNotifySound(ok ? 'ok' : 'error');
  // 3) 弹窗
  var ov = document.createElement('div');
  ov.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.45);z-index:24000;display:flex;align-items:center;justify-content:center';
  var accent = ok ? (warn?'#ae6708':'#248744') : '#c52f39';
  ov.innerHTML = '<div style="width:440px;max-width:92vw;background:#fff;border-radius:16px;overflow:hidden;box-shadow:0 24px 64px rgba(0,0,0,.3)">'
    + '<div style="padding:18px 20px;background:' + accent + ';color:#fff">'
    +   '<div style="font-size:17px;font-weight:700">' + (ok ? (warn?'质检完成，有警告':'质检通过') : '质检发现 '+fail+' 个失败项') + '</div>'
    +   '<div style="font-size:12.5px;opacity:.92;margin-top:4px;word-break:break-all">' + escHtml(name) + '</div>'
    + '</div>'
    + '<div style="padding:18px 20px">'
    +   '<div style="display:flex;gap:10px;margin-bottom:16px">'
    +     '<div style="flex:1;text-align:center;background:#e8f5e9;border-radius:10px;padding:10px 4px"><div style="font-size:20px;font-weight:700;color:#2e7d32">' + passed + '</div><div style="font-size:11px;color:#4b7a52">通过</div></div>'
    +     '<div style="flex:1;text-align:center;background:#fff8e1;border-radius:10px;padding:10px 4px"><div style="font-size:20px;font-weight:700;color:#b45309">' + warn + '</div><div style="font-size:11px;color:#8a6a35">警告</div></div>'
    +     '<div style="flex:1;text-align:center;background:#fdecea;border-radius:10px;padding:10px 4px"><div style="font-size:20px;font-weight:700;color:#b3261e">' + fail + '</div><div style="font-size:11px;color:#9a4a44">失败</div></div>'
    +   '</div>'
    +   '<div style="display:flex;gap:8px;justify-content:flex-end">'
    +     '<button class="btn" data-act="close">关闭</button>'
    +     '<button class="btn" data-act="go">去质检中心</button>'
    +     (p.has_report?'<button class="btn btn-primary" data-act="report">📄 查看质检报告</button>':'')
    +   '</div>'
    + '</div></div>';
  if(p.problem_videos?.length){
    const issues=document.createElement('div');
    issues.className='qa-failure-summary';
    issues.textContent='失败文件　'+p.problem_videos.join('、')+(fail>p.problem_videos.length?' 等':'');
    ov.querySelector('[data-act=go]').parentElement.before(issues);
  }
  document.body.appendChild(ov);
  var close = function(){ try{ ov.remove(); }catch(_){} };
  ov.addEventListener('click', function(e){
    var a = e.target && e.target.getAttribute && e.target.getAttribute('data-act');
    if(e.target === ov || a === 'close'){ close(); }
    else if(a === 'report'){ openQaReportFor(name); close(); }
    else if(a === 'go'){
      close();
      if(window.__IS_DESKTOP__) fetch('/api/_self/focus',{method:'POST'}).catch(()=>{});
      switchTab('qa');
      if(typeof qa2FocusIssues==='function') qa2FocusIssues(name);
    }
  });
  // 自动关闭（30 秒），避免一直挡着
  setTimeout(function(){ if(document.body.contains(ov)) close(); }, 30000);
}

/* ============ 监控项目（钉到悬浮任务卡） ============ */
window.__watched = window.__watched || new Set();

async function toggleTaskCard(){
  try{
    var r = await api('POST', '/api/_self/toggle_taskcard');
    if(r && r.ok){
      toast(r.hidden ? '已隐藏桌面浮窗' : '已显示桌面浮窗', 'success');
      var b = document.getElementById('btnTaskCard');
      if(b) b.style.opacity = r.hidden ? '0.45' : '1';
    } else {
      toast((r && r.message) || '操作失败', 'error');
    }
  }catch(e){
    toast('操作失败: ' + (e.message || e), 'error');
  }
}

async function loadWatchedSet(){
  try{
    var d = await api('GET', '/api/monitored');
    window.__watched = new Set((d && d.projects) || []);
  }catch(e){
    window.__watched = new Set();
  }
}

async function toggleWatch(name, btn){
  try{
    var d = await api('POST', '/api/monitored/toggle', { name: name });
    if(d && d.ok){
      window.__watched = new Set(d.projects || []);
      var on = !!d.monitored;
      toast(on ? ('📌 已加入监控：' + name) : ('已取消监控：' + name), 'success');
      if(btn){
        btn.textContent = on ? '已监控' : '监控';
        btn.style.background = on ? '#8b8ff5' : '';
        btn.style.color = on ? '#fff' : '';
        btn.style.borderColor = on ? '#8b8ff5' : '';
      }
    } else {
      toast((d && d.message) || '操作失败', 'error');
    }
  }catch(e){
    toast('操作失败: ' + (e.message || e), 'error');
  }
}

/* ============ 桌面版 SSE 实时通知 ============ */
let _sseSource=null;
function initDesktopSSE(){
  if(_sseSource)return;
  try{
    _sseSource=new EventSource('/api/sse');
    _sseSource.onopen=()=>console.log('[SSE] 连接已建立');
    _sseSource.onmessage=(evt)=>{
      if(!evt.data) return;
      try{
        const payload=JSON.parse(evt.data);
        if(payload.type==='done' && payload.kind==='edit'){
          if(!document.hidden && document.hasFocus()) showEditCompleteDialog(payload.project,payload.total,payload.current,true);
          _scheduleSseRefresh();
        } else if(payload.type==='fm_review'){
          window.WB?.fmReview?.changed(payload);
        } else if(payload.type==='notify'){
          const level=payload.level==='error'?'error':'success';
          toast(payload.title+': '+payload.message, level);
          _scheduleSseRefresh();
        } else if(payload.type==='sync'){
          // 同步进度事件 → 更新卡片进度显示 + 完成后刷新
          if(payload.status==='done'){
            if(!window.__IS_DESKTOP__) playNotifySound('ok');
            toast('✅ '+payload.project+' 素材同步完成','success');
            _scheduleSseRefresh();
          } else if(payload.status==='error'){
            if(!window.__IS_DESKTOP__) playNotifySound('error');
            toast('❌ '+payload.project+' 同步失败 '+(payload.message||''),'error');
            _scheduleSseRefresh();
          } else {
            // 纯进度变化 → 静默刷新（让卡片上的进度条动起来）
            _scheduleSseRefresh(800);
          }
        } else if(payload.type==='deliver'){
          if(payload.status==='start'){
            toast('📤 '+payload.project+' 开始回传','info');
          } else if(payload.status==='done'){
            if(!window.__IS_DESKTOP__) playNotifySound('ok');
            if(typeof loadNotifications==='function') loadNotifications();
            if(payload.partial){
              toast(payload.project+' · '+(payload.message||'仅回传部分集数'),'warning',8000);
              _scheduleSseRefresh();
              return;
            }
            toast('✅ '+payload.project+' 回传完成','success');
            // 回传完成一律弹窗（含整目录交付）：后台/托盘时也能知道
            setTimeout(function(){
              if(typeof _showDeliverDoneModal === 'function'){
                try{
                  _showDeliverDoneModal(payload.project, {
                    mode: payload.mode || '', subpath:payload.subpath||'', folder:''
                  });
                }catch(_){}
              }
            }, 300);
          } else if(payload.status==='error'){
            if(!window.__IS_DESKTOP__) playNotifySound('error');
            toast('❌ '+payload.project+' 回传失败 '+(payload.message||''),'error');
          }
          _scheduleSseRefresh();
        } else if(payload.type==='qa_error'){
          toast('质检异常 · '+payload.project+'　'+(payload.message||''),'error');
          _scheduleSseRefresh();
        } else if(payload.type==='qa_done'){
          // 质检完成：不管当前停在哪一页都要弹窗 + 可看报告
          if(typeof _showQaDoneModal === 'function'){
            try{ _showQaDoneModal(payload); }catch(_){}
          }
          _scheduleSseRefresh();
        } else if(payload.type==='goto_tab'){
          // 浮窗按钮「去质检页」等：切到指定页签
          try{
            if(payload.tab==='fenji' && payload.project && typeof openFenjiFor==='function') openFenjiFor(payload.project);
            else if(payload.tab && typeof switchTab === 'function') switchTab(payload.tab);
          }catch(_){}
        } else if(payload.type==='open_deliver'){
          // 浮窗按钮「去回传」：跳到项目并打开成片输出/交付预览
          // 必须等定位成功再开弹窗，否则遮罩会盖在全站上导致所有按钮点不了
          try{
            var _dp = payload.project || '';
            if(_dp && typeof openDeliverablesModal === 'function'){
              // 同软件内弹窗：只开成片界面，不跳页面
              const p=projects.find(item=>item.name===_dp);
              const stage=p && WB.flow.stage(p);
              const mode=stage==='修改中'?'revising':['待交付','@qa','交付中','已完成'].includes(stage)?'delivery':'editing';
              openDeliverablesModal(_dp, mode);
            }
          }catch(_){}
        } else if(payload.type==='search'){
          // 全局搜索热键按下 → 打开搜索框
          if(typeof openSearchModal === 'function'){
            setTimeout(function(){ openSearchModal(); }, 120);
          }
        } else if(payload.type==='nas'){
          // NAS 可达性变化 → 显示/隐藏离线横幅
          _handleNasStatus(payload.ok, payload.roots);
        } else if(payload.type==='jump'){
          // 外部扩展（Premiere CEP 面板）请求：跳转并高亮某个项目
          if(payload.project && typeof jumpToProject === 'function'){
            setTimeout(function(){ jumpToProject(payload.project); }, 150);
          }
        }
      }catch(_){}
    };
    _sseSource.onerror=()=>{
      _sseSource?.close();
      console.warn('[SSE] 连接断开，3s 后重连');
      _sseSource=null;
      setTimeout(()=>{try{initDesktopSSE();}catch(_){}},3000);
      _scheduleSseRefresh(3500);
    };
  }catch(e){console.warn('SSE init exception',e);}
}
let _sseRefreshTimer=null;
function _scheduleSseRefresh(delay){
  delay = delay || 1500;
  if(_sseRefreshTimer) clearTimeout(_sseRefreshTimer);
  _sseRefreshTimer = setTimeout(()=>{
    _sseRefreshTimer = null;
    if(typeof notifRefresh==='function') notifRefresh();
    try{ loadProjects(); }catch(_){}
  }, delay);
}

// ===== NAS 离线横幅 =====
let _nasOfflineEl = null;
function _handleNasStatus(ok, roots){
  if(ok){
    // 恢复在线
    if(_nasOfflineEl){ _nasOfflineEl.remove(); _nasOfflineEl = null; }
    return;
  }
  if(_nasOfflineEl) return; // 已显示
  // 找出离线的根路径
  let offlineList = '';
  if(roots){
    offlineList = Object.keys(roots).filter(function(r){ return !roots[r]; });
  }
  const names = offlineList.length ? offlineList.join('<br>') : 'NAS 路径不可访问';
  const bar = document.createElement('div');
  bar.id = 'nasOfflineBanner';
  bar.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:23000;background:#c5221f;color:#fff;padding:10px 16px;text-align:center;font-size:13px;font-weight:600;box-shadow:0 2px 10px rgba(0,0,0,.3)';
  bar.innerHTML = '⚠️ NAS 离线：以下路径不可访问<br><span style="font-size:11px;font-weight:400;opacity:.9">' + names + '</span>'
    + '<span style="margin-left:12px;cursor:pointer;font-weight:400;font-size:12px" onclick="if(window.WB){WB.offline.enable();}">📴 切换离线模式</span>'
    + '<button onclick="this.parentElement.remove()" style="position:absolute;right:10px;top:6px;background:none;border:none;color:#fff;font-size:16px;cursor:pointer">✕</button>';
  document.body.appendChild(bar);
  _nasOfflineEl = bar;
}

/* ============ 全局快捷键 ============ */
// 快捷键配置（从后端设置加载，可在设置界面修改）
// search: 如 'ctrl+space' / 'ctrl+g' / '' = 默认 ctrl+space
window._shortcutConfig = { search: '' };
function _getSearchShortcut(){
  var s = window._shortcutConfig && window._shortcutConfig.search;
  var sc = s ? String(s).toLowerCase().trim() : '';
  // 未配置时默认用 Ctrl+Space
  return sc || 'ctrl+space';
}
// ===== 剪辑完成自动扫描提醒 =====
var _editWatcherStarted = false;
var _editAlertedProjects = {};  // 记录已提醒过的项目，避免重复提醒
function initEditCompleteWatcher(){
  if(window.__IS_DESKTOP__ || _editWatcherStarted) return;
  _editWatcherStarted = true;
  // 启动 20 秒后先检查一次（打开软件就能发现已完成的剪辑项目），之后每 10 分钟
  setTimeout(checkEditCompleteProjects, 20000);
  setInterval(checkEditCompleteProjects, 10*60*1000);
}
async function checkEditCompleteProjects(){
  // 刚跳转过项目时，5 秒内不跑自动完成检测（避免打断跳转）
  try{
    if(window._suppressEditAlertUntil && Date.now() < window._suppressEditAlertUntil) return;
  }catch(_){}
  try{
    // 用轻量任务接口（含剪辑中项目的实时集数），避免拉几千个项目卡死
    var d = await api('GET', '/api/tasks/active');
    var list = (d && d.tasks) || [];
    for(var i=0; i<list.length; i++){
      var p = list[i];
      if(p.type !== 'edit') continue;
      var total = Number(p.total) || 0;
      var cur = Number(p.current) || 0;
      var nm = p.project || '';
      if(!nm || total <= 0 || cur < total) continue;
      if(_editAlertedProjects[nm]) continue;
      _editAlertedProjects[nm] = true;
      try{ showEditCompleteDialog(nm, total, cur, true); }catch(_){}
      break;   // 一次只提醒一个，避免刷屏
    }
  }catch(e){ console.warn('[edit-watch] 检测失败', e); }
}


function showEditCompleteDialog(name, total, current, recorded=false){
  // 不管前台后台都走后端通知通道：右下角浮窗 + 提示音（前台也不会漏）
  try{
    if(!recorded) fetch('/api/_self/notify_event', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        type: 'done',
        project: name,
        title: '✂️ 项目已剪辑完成',
        detail: '已产出 ' + current + '/' + total + ' 集'
      })
    }).catch(function(){});
  }catch(_){}
  const p=projects.find(x=>x.name===name);
  if(!p || !['剪辑中','待提交审核'].includes(p.custom_status))return;
  const erbu=WB.flow.erbu(p);
  const overlay=document.createElement('div');
  overlay.className='modal-overlay active edit-complete';
  overlay.innerHTML=`<div class="modal" role="dialog" aria-labelledby="edit-complete-title">
    <div class="modal-head"><h3 id="edit-complete-title">初版成片已齐</h3></div>
    <div class="modal-body"><b>${htm(name)}</b>
      <p>已输出 ${Number(current)} / ${Number(total)} 集。${erbu?'核对成片后回传制作部审核。':'上传到分秒帧后，再进入审核并填写审阅链接。'}</p></div>
    <div class="modal-foot">
      <button class="btn btn-sm" data-next="later">稍后</button>
      ${p.custom_status==='剪辑中'?'<button class="btn btn-sm" data-next="wait">标为待送审</button>':''}
      ${erbu?'':'<button class="btn btn-sm" data-next="sent">已上传，送审</button>'}
      <button class="btn btn-sm btn-primary" data-next="upload">${erbu?'回传初版':'上传初版'}</button>
    </div></div>`;
  overlay.addEventListener('click',ev=>{
    const next=ev.target.closest('[data-next]')?.dataset.next;
    if(!next)return;
    closeEditCompleteDialog(null, overlay);
    if(next==='later')return;
    const latest=projects.find(x=>x.name===name);
    if(!latest || latest.custom_status!==p.custom_status)return toast('项目阶段已变化，请在看板核对','info');
    if(next==='upload')return submitReview(name);
    updateStatus(name,next==='wait'?'待提交审核':'审核中');
  });
  // 点击遮罩空白处也关闭
  overlay.addEventListener('click', function(ev){ if(ev.target === overlay) closeEditCompleteDialog(null, overlay); });
  document.body.appendChild(overlay);
}
// 关闭“项目已剪完”弹窗（兼容旧调用：有的按钮传 this，有的只传遮罩）
function closeEditCompleteDialog(btn, overlayEl){
  var node = overlayEl || (btn && btn.closest && btn.closest('.modal-overlay'));
  if(!node && btn){ node = btn.parentElement && btn.parentElement.parentElement && btn.parentElement.parentElement.parentElement; }
  while(node && node.classList && !node.classList.contains('modal-overlay')) node = node.parentElement;
  if(node && node.remove) node.remove();
}
// 解析快捷键配置字符串，判断当前按键是否匹配
function _matchShortcut(e, shortcutStr){
  if(!shortcutStr) return false;
  var parts = String(shortcutStr).toLowerCase().split('+').map(function(x){return x.trim();});
  // e.metaKey / e.ctrlKey 可能在非浏览器环境为 undefined，做布尔归一
  var ctrl = !!(e.ctrlKey || e.metaKey);
  var alt = !!e.altKey;
  var shift = !!e.shiftKey;
  var key = e.key ? e.key.toLowerCase() : '';
  if(key === ' ') key = 'space';
  // 用 e.code 兜底（浏览器里 e.key 可能是大写/特殊值）
  if(e.code){
    var c = e.code;
    if(/^Key[A-Z]$/.test(c)) key = c.slice(3).toLowerCase();
    else if(c === 'Space') key = 'space';
    else if(c === 'Enter') key = 'enter';
  }
  var hasCtrl = parts.indexOf('ctrl')>=0 || parts.indexOf('control')>=0;
  var hasAlt = parts.indexOf('alt')>=0;
  var hasShift = parts.indexOf('shift')>=0;
  if(hasCtrl !== ctrl) return false;
  if(hasAlt !== alt) return false;
  if(hasShift !== shift) return false;
  var main = parts[parts.length-1];
  return key === main;
}

function bindShortcuts(){
  document.addEventListener('keydown', function(e){
    var tag = (e.target.tagName || '').toUpperCase();
    var isInput = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || e.target.isContentEditable;
    var searchSc = _getSearchShortcut();

    // 打开全局搜索：优先用配置的快捷键；未配置时用默认 Ctrl+K / Ctrl+F
    var defaultSearch = (e.ctrlKey || e.metaKey) && (e.key.toLowerCase() === 'k' || e.key.toLowerCase() === 'f');
    if(defaultSearch || _matchShortcut(e, searchSc)){
      e.preventDefault();
      openSearchModal();
      return;
    }
    if(isInput) return;
    if(e.key === 'F5' || ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'r' && !e.shiftKey)){
      e.preventDefault();
      wbRefresh(document.getElementById('wbRefresh'));
      return;
    }
    if((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === 'r'){
      e.preventDefault();
      scanProjects();
      return;
    }
    if(e.key === 'Escape'){
      var modal = document.querySelector('.modal-overlay');
      if(modal){
        // detailModal 必须先走 closeDeliverablesModal() 清理轮询，否则直接 remove
        // 会导致 deliver-events.js 的进度轮询泄漏（继续每 2s 打 /api/projects 直到超时）
        if(modal.id === 'detailModal' && typeof closeDeliverablesModal === 'function'){
          closeDeliverablesModal();
          return;
        }
        modal.remove();
      }
      return;
    }
  });
}

function openSearchModal(){
  // 已有搜索框则移除，避免重复
  var old = document.getElementById('searchModal');
  if(old) old.remove();
  var sc = _getSearchShortcut() || 'Ctrl+K / Ctrl+F';
  var html = '<div id="searchModal" style="position:fixed;top:0;left:0;right:0;bottom:0;background:rgba(0,0,0,.35);z-index:22000;display:flex;justify-content:center;align-items:flex-start;padding-top:12vh" onclick="if(event.target===this)this.remove()">'
    + '<div style="width:min(700px,92vw);background:#fff;border-radius:14px;box-shadow:0 16px 48px rgba(0,0,0,.25);overflow:hidden">'
    + '<div style="display:flex;align-items:center;gap:10px;padding:16px 20px;border-bottom:1px solid #e5e5ea">'
    + '<span style="font-size:18px">🔍</span>'
    + '<input id="searchInput" placeholder="搜索项目/月份/部门/剪辑师/交付日期/待办..." autofocus style="flex:1;border:none;outline:none;font-size:16px;background:transparent" oninput="filterSearchResults()" onkeydown="if(event.key===\'Enter\')jumpToFirstResult();if(event.key===\'Escape\')this.closest(\'#searchModal\').remove()">'
    + '<span style="font-size:11px;color:#86868b;background:#f0f2f5;padding:3px 8px;border-radius:6px;white-space:nowrap">'+sc+'</span>'
    + '</div>'
    + '<div id="searchResults" style="max-height:60vh;overflow-y:auto"></div>'
    + '<div style="padding:8px 16px;background:#fafafa;border-top:1px solid #f0f0f0;font-size:11px;color:#86868b;display:flex;gap:14px;flex-wrap:wrap">'
    + '<span>↑↓ 选择 · Enter 打开 · Esc 关闭</span>'
    + '<span style="margin-left:auto">跨项目·待办·剪辑师 搜索</span>'
    + '</div>'
    + '</div></div>';
  document.body.insertAdjacentHTML('beforeend', html);
  var inp = document.getElementById('searchInput');
  if(inp) inp.focus();
  filterSearchResults();
}

// 回车跳转到第一个搜索结果
function jumpToFirstResult(){
  var first = document.querySelector('#searchResults .search-result-item');
  if(first) jumpToProjectItem(first);
}

// 模糊匹配：支持子序列匹配（如 "昼夜回响" 匹配 "昼夜回响"）
function fuzzyMatch(text, pattern){
  if(!pattern) return true;
  text = String(text||'').toLowerCase();
  pattern = String(pattern||'').toLowerCase();
  if(text.indexOf(pattern) >= 0) return true;      // 子串包含
  // 子序列匹配：pattern 的字符按顺序出现在 text 里（如 "zh" 匹配 "z...h..."）
  let pi = 0;
  for(let i=0; i<text.length && pi<pattern.length; i++){
    if(text[i] === pattern[pi]) pi++;
  }
  return pi === pattern.length;
}

function searchSectionTitle(title, items, builder){
  if(!items || !items.length) return '';
  var rows = items.map(builder).join('');
  return '<div style="font-size:11px;font-weight:700;color:#86868b;padding:8px 12px 4px;text-transform:uppercase;letter-spacing:.4px;background:#fafafa">'+title+' ('+items.length+')</div>'+rows;
}

function filterSearchResults(){
  var kw = (document.getElementById('searchInput')?.value || '').trim();
  var results = document.getElementById('searchResults');
  if(!results) return;
  if(!kw){
    // 空关键词：显示本地项目列表
    var secs = (typeof allSections !== 'undefined' && allSections) ? allSections : [];
    var items = [];
    secs.forEach(function(sec){ (sec.projects||[]).forEach(function(p){ items.push({name:p.name||'', section:sec.name, month:p.project_month||'', status:p.custom_status||''}); }); });
    if(!items.length){ results.innerHTML = '<div style="color:#86868b;padding:20px;text-align:center">暂无项目</div>'; return; }
    var html = items.slice(0, 50).map(searchItemRow).join('');
    results.innerHTML = html;
    return;
  }
  // 有关键词：走后端全局搜索
  api('GET','/api/search?q=' + encodeURIComponent(kw)).then(function(d){
    if(!d || !d.ok){ results.innerHTML = '<div style="color:#86868b;padding:20px;text-align:center">搜索失败</div>'; return; }
    var html = '';
    html += searchSectionTitle('📁 项目', d.projects, searchItemRow);
    html += searchSectionTitle('🎬 剪辑师', d.editors, function(ed){
      return '<div class="search-result-item" style="padding:10px 12px;cursor:pointer;border-bottom:1px solid #f0f0f0;font-size:13px" onclick="toast(\''+jsq(ed.name+' 负责 '+ed.count+' 集 / '+ed.projects+' 部')+'\',\'info\')"><b>'+escHtml(ed.name)+'</b> <span style="color:#86868b;font-size:11px;margin-left:6px">'+ed.count+' 集 · '+ed.projects+' 部项目</span></div>';
    });
    html += searchSectionTitle('📌 待办', d.todos, function(t){
      return '<div class="search-result-item" style="padding:10px 12px;cursor:pointer;border-bottom:1px solid #f0f0f0;font-size:13px" onclick="jumpToProject(\''+jsq(t.project||'')+'\')"><span style="color:#0071e3">📌</span> '+escHtml(t.text)+' <span style="color:#86868b;font-size:11px;margin-left:6px">· '+escHtml(t.project)+'</span></div>';
    });
    html += searchSectionTitle('📅 交付日期', d.delivered_dates, function(p){
      return '<div class="search-result-item" style="padding:10px 12px;cursor:pointer;border-bottom:1px solid #f0f0f0;font-size:13px" onclick="jumpToProject(\''+jsq(p.name||'')+'\')">📅 '+escHtml(p.date)+' · <b>'+escHtml(p.name)+'</b> <span style="color:#86868b;font-size:11px;margin-left:6px">'+escHtml(p.department)+'</span></div>';
    });
    if(!html) html = '<div style="color:#86868b;padding:20px;text-align:center">未找到匹配：项目 / 剪辑师 / 待办 / 交付日期</div>';
    results.innerHTML = html;
  }).catch(function(e){
    results.innerHTML = '<div style="color:#86868b;padding:20px;text-align:center">搜索失败: '+escHtml(e.message)+'</div>';
  });
}

// 搜索结果里直接发起素材同步
function syncFromSearch(name, el){
  if(!name) return;
  try{
    if(el){ el.disabled = true; el.textContent = '同步中…'; el.style.opacity = '.6'; }
  }catch(_){}
  var _restore = function(){
    try{ if(el){ el.disabled = false; el.textContent = '⬇ 同步素材'; el.style.opacity = '1'; } }catch(_){}
  };
  try{
    if(typeof api !== 'function'){ _restore(); return; }
    api('POST','/api/sync/' + encodeURIComponent(name)).then(function(r){
      if(r && r.ok){
        toast('已开始同步：' + name, 'success', 3000);
      } else {
        toast((r && r.message) || '同步启动失败', 'error');
        _restore();
      }
    }).catch(function(e){
      toast('同步启动失败: ' + (e.message || e), 'error');
      _restore();
    });
  }catch(e){
    toast('同步启动失败: ' + (e.message || e), 'error');
    _restore();
  }
}
try{ window.syncFromSearch = syncFromSearch; }catch(_){}

function searchItemRow(it){
  var monthBadge = it.month ? '<span style="background:#e3f2fd;color:#1565c0;padding:1px 7px;border-radius:10px;font-size:11px;margin-left:6px">📅 '+it.month+'</span>' : '';
  var ddBadge = it.delivered_date ? '<span style="background:#e8f5e9;color:#137333;padding:1px 7px;border-radius:10px;font-size:11px;margin-left:6px">📦 '+it.delivered_date+'</span>' : '';
  // 未同步的项目：行尾给一个「同步素材」按钮
  var _ss = String(it.sync_status || '').toLowerCase();
  var _synced = (_ss === 'syncing' || _ss === 'done' || _ss === 'synced' || _ss === 'success');
  var syncBtn = (!_synced)
    ? '<button class="btn btn-sm" onclick="event.stopPropagation();syncFromSearch(\'' + jsq(it.name) + '\',this)" '
      + 'style="margin-left:8px;padding:2px 9px;font-size:11px;background:#e8f0fe;color:#0071e3;border:1px solid #c2d9f5;border-radius:6px;cursor:pointer" '
      + 'title="同步该项目素材到制作部">⬇ 同步素材</button>'
    : '';
  return '<div class="search-result-item" data-name="' + (it.name||'').replace(/"/g, "&quot;") + '" style="padding:10px 12px;cursor:pointer;border-radius:6px;display:flex;justify-content:space-between;align-items:center;font-size:13px;border-bottom:1px solid #f0f0f0" onclick="jumpToProjectItem(this)">'
    + '<span><span style="font-weight:500">'+escHtml(it.name)+'</span>'+monthBadge+ddBadge+'</span>'
    + '<span style="display:flex;align-items:center;color:#86868b;font-size:11px">'+escHtml(it.section)+ (it.status?' · '+escHtml(it.status):'')+syncBtn+'</span>'
    + '</div>';
}

// 复制项目名（卡片名字旁的小按钮）
function copyProjectName(name){
  name = String(name || '').trim();
  if(!name) return;
  var ok = false;
  try{
    if(typeof window.__copyText === 'function'){
      window.__copyText(name);
      ok = true;
    }
  }catch(_){}
  if(!ok){
    try{
      var ta = document.createElement('textarea');
      ta.value = name;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
      ok = true;
    }catch(_){}
  }
  try{
    if(typeof toast === 'function'){
      toast(ok ? '已复制：' + name : '复制失败，请手动选择', ok ? 'success' : 'error', 2000);
    }
  }catch(_){}
}
try{ window.copyProjectName = copyProjectName; }catch(_){}

function jumpToProjectItem(el){
  var name = el.getAttribute('data-name') || '';
  var m = document.getElementById('searchModal');
  if(m) m.remove();
  jumpToProject(name);
}
function jumpToProject(name, cb){
  // 标记已完成提醒（多个入口都要覆盖），避免跳转瞬间又弹“已剪辑完成”通知
  try{ window._suppressEditAlertUntil = Date.now() + 5000; }catch(_){}
  // 切到 dashboard tab
  try{ switchTab('dashboard'); }catch(_){}
  // 清除所有筛选，确保卡片可见
  try{
    if($('globalSearch'))$('globalSearch').value='';
    if($('filterDept'))$('filterDept').value='';
    if($('filterStatus'))$('filterStatus').value='';
    if($('filterMonth'))$('filterMonth').value='';
  }catch(_){}
  // 只展开目标所在分区。
  window._locateName=name;
  // 重新渲染确保卡片存在
  try{ renderDashboard(); }catch(_){}

  // 项目多时 renderDashboard 要渲染几千张卡片，固定 300ms 经常还没渲染完，
  // 于是报「未找到项目卡片」。改成轮询重试，最多等 3 秒。
  function _finishLocate(ok){
    window._locateName=null;
    if(!ok){
      // 关键兜底：定位失败时把成片弹窗的遮罩关掉，
      // 否则 detailModal 的 active 会永久盖住全站，所有按钮都点不了
      try{
        if(typeof closeDeliverablesModal === 'function') closeDeliverablesModal();
      }catch(_){}
      try{
        var dm = document.getElementById('detailModal');
        if(dm) dm.classList.remove('active');
      }catch(_){}
    }
    if(typeof cb === 'function'){
      try{ cb(!!ok); }catch(_){}
    }
  }
  var _findAttempt = 0;
  function _locateTarget(){
    var cards = document.querySelectorAll('.card');
    var target = null;
    for(var i=0;i<cards.length;i++){
      var tn = cards[i].querySelector('.card-title-name');
      if(tn && (tn.getAttribute('title') === name || tn.textContent === name)){
        target = cards[i];
        break;
      }
    }
    if(!target && _findAttempt < 50){
      _findAttempt++;
      setTimeout(_locateTarget, 200);
      return;
    }
    if(!target){
      toast('未找到项目卡片（可能已不在当前数据中）', 'info');
      _finishLocate(false);
      return;
    }
    // 若目标所在分组处于折叠状态，先展开该分组，确保卡片可见可定位（已完成组默认折叠）
    var secBlock = target.closest('.section-block');
    if(secBlock && secBlock.classList.contains('section-collapsed')){
      secBlock.classList.remove('section-collapsed');
      var arrow = secBlock.querySelector('.section-arrow');
      if(arrow) arrow.textContent = '▼';
    }
    // 滚动到卡片
    target.scrollIntoView({ behavior: 'smooth', block: 'center' });
    // 跳转后：先用缓存把页面上的卡片填上（不 force，避免几十个项目同时扫盘把服务拖慢）
    setTimeout(function(){
      try{
        var seen = {}, n = 0;
        document.querySelectorAll('[data-project-name]').forEach(function(el){
          var nm = el.getAttribute('data-project-name');
          if(!nm || seen[nm] || n >= 30) return;
          seen[nm] = 1; n++;
          try{ if(typeof fetchEpisodeStatus === 'function') fetchEpisodeStatus(nm, false); }catch(_){}
        });
      }catch(e){ console.warn('[jump] 刷新失败', e); }
    }, 700);
    // 高亮动画
    target.classList.add('search-highlight');
    // 移除旧的高亮（清理）
    document.querySelectorAll('.card.search-highlight').forEach(function(c){ if(c!==target) c.classList.remove('search-highlight'); });
    setTimeout(function(){ target.classList.remove('search-highlight'); }, 3000);
    _finishLocate(true);
  }
  setTimeout(_locateTarget, 300);
}


  function switchTab(name){
  if(!document.getElementById('tab-'+name)) name='dashboard';
  document.querySelectorAll('.tab').forEach(t=>{
    const on=t.dataset.tab===name;
    t.classList.toggle('active',on);
    t.setAttribute('aria-selected',String(on));
    t.tabIndex=on?0:-1;
  });
  window.WB?.moveTabIndicator?.();
  document.querySelectorAll('.tab-panel').forEach(p=>p.classList.toggle('active',p.id==='tab-'+name));
  // 离开 QA 页时停止质检进度轮询，避免切走后仍在后台每 1.5s 打请求
  if(name!=='qa' && typeof qa2StopPolling==='function') qa2StopPolling();
  if(name==='fenji'){
    // 若正由 openFenjiFor/_openFenjiCore 指定项目打开，则跳过这里的无参加载，
    // 避免并发把目标项目覆盖掉（_openFenjiCore 会自己 loadFenjiProjects(name)）
    // 注意：_fjPendingTarget 可能存在一段时间，用“调用前刚置位”的短窗口判断，
    // 否则从分集页切走再切回时会永远不加载。
    var _skipLoad = false;
    try{
      if(window._fjSkipAutoLoadUntil && Date.now() < window._fjSkipAutoLoadUntil) _skipLoad = true;
    }catch(_){}
    if(!window._fjPendingTarget && !_skipLoad){
      // 切回分集页不重复拉数据：项目下拉已有选项且距上次加载不超 60 秒时直接复用，
      // 避免每次切页都拉 /api/team/members + /api/projects/light 并重建 DOM，造成卡顿。
      var _now = Date.now();
      var _sel = document.getElementById('fjProject');
      var _loaded = !!(_sel && _sel.options && _sel.options.length > 1);
      var _fresh = window._fjLastSwitchLoad && (_now - window._fjLastSwitchLoad) < 60000;
      if(!(_loaded && _fresh)){
        window._fjLastSwitchLoad = _now;
        loadFenjiProjects();
      }
    }
    if(typeof fjUpdateTplBadge==='function')fjUpdateTplBadge();
    if(typeof fjUpdateTargetBadge==='function')fjUpdateTargetBadge();
  }
  if(name==='qa'){
    loadQAProjects();
    if(typeof loadQASummary==='function') loadQASummary();
    // 切回质检页：若任务仍在运行，恢复进度轮询（切走时被 qa2StopPolling 停了）
    try{
      if(typeof qa2StartPolling === 'function' && typeof qa2State !== 'undefined'
         && qa2State && qa2State.running && qa2State.tmpProjectName
         && !qa2State.pollTimer){
        qa2StartPolling();
      }
    }catch(_){}
  }
  if(name==='activity') loadActivityTab();
  if(name==='report') loadReportTab();
  if(name==='editor' && window.WB?.editor) WB.editor.load();
  if(name==='fenmiaozhen' && typeof fmTabEnter==='function'){ fmTabEnter(); }
  if(name==='risk' && typeof loadRiskCenter==='function'){ loadRiskCenter(); }
  if(name==='settings')loadConfig();
}

/* ============ Dashboard ============ */
const WF_STATUS_OPTIONS = [
  {v:'', label:'未设置', cls:'default'},
  {v:'分集中', label:'分集中', cls:'fenji', group:'制作'},
  {v:'剪辑中', label:'剪辑中', cls:'jianji', group:'制作'},
  {v:'待提交审核', label:'待送审', cls:'daijiaofu', group:'制作'},
  {v:'审核中', label:'审核中', cls:'shenhe', group:'审核'},
  {v:'修改中', label:'修改中', cls:'xiugai', group:'审核'},
  {v:'待交付', label:'待交付', cls:'daijiaofu', group:'审核'},
  {v:'待质检', label:'待质检', cls:'zhijian', group:'交付'},
  {v:'质检中', label:'质检中', cls:'zhijian', group:'交付'},
  {v:'交付中', label:'待回传', cls:'jiaofu', group:'交付'},
  {v:'已完成', label:'已完成', cls:'completed'},
];
function getBadge(status){
  if(!status)return{cls:'default',text:'未设置'};
  const s=String(status);
  for(const opt of WF_STATUS_OPTIONS){
    if(opt.v && s===opt.v)return{cls:opt.cls, text:opt.label};
  }
  if(/^[二三四五六七八九十]审中$/.test(s))return{cls:'shenhe',text:s};
  if(s.includes('完成'))return{cls:'completed',text:s};
  return{cls:'default',text:s};
}
function statusPickerHTML(value,label){
  const repair=label==='质检待修复';
  const hint=repair?'质检待修复 · 修复后重检':({
    '分集中':'分集后开始剪辑','剪辑中':'初版齐后送审','待提交审核':'上传后转审核',
    '审核中':'有意见转修改，通过后待交付','修改中':'修改收齐后再送审','待交付':'备齐版本后转待质检',
    '待质检':'开始检测后自动更新','质检中':'等待质检结果','交付中':'回传完成后归档'
  })[value];
  const option=opt=>{
    const selected=opt.v===value;
    const title=opt.v==='已完成'?(selected?'已完成':'完成并归档'):opt.v===''?(selected?'未设置':'清除状态'):
      repair && selected?'质检退回':opt.label;
    return `<button type="button" data-choice="${WB.escHtml(opt.v)}" aria-pressed="${selected}" class="sp-opt ${opt.cls}">
      ${selected?'<svg viewBox="0 0 16 16" aria-hidden="true"><path d="m3 8 3.2 3.2L13 4.8"/></svg>':
        opt.group?'<i></i>':opt.v?'<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2 2.5h12v3H2zM3 6v7h10V6M6.5 8.5h3"/></svg>':''}
      ${WB.escHtml(title)}</button>`;
  };
  return `<div class="sp-head"><strong>项目状态</strong><span>${WB.escHtml(hint || label)}</span></div>
    <div class="sp-body">${['制作','审核','交付'].map(group=>`<div class="sp-group" role="group" aria-label="${group}">
      <b>${group}</b>${WF_STATUS_OPTIONS.filter(opt=>opt.group===group).map(option).join('')}</div>`).join('')}</div>
    <div class="sp-foot">${option(WF_STATUS_OPTIONS[0])}${option(WF_STATUS_OPTIONS.at(-1))}</div>`;
}
let activeStatusPicker=null;
function toggleStatusPicker(anchor){
  const same=activeStatusPicker?.anchor===anchor;
  activeStatusPicker?.close();
  if(same || anchor.disabled)return;
  const value=anchor.dataset.prev, name=anchor.dataset.project;
  const panel=document.createElement('div');
  panel.className='status-picker';
  panel.setAttribute('role','dialog');
  panel.setAttribute('aria-label','更改项目状态');
  panel.innerHTML=statusPickerHTML(value,anchor.querySelector('span').textContent);
  const events=new AbortController(),opts={capture:true,signal:events.signal};
  function close(restore=false){
    if(events.signal.aborted)return;
    events.abort();
    panel.remove();
    anchor.setAttribute('aria-expanded','false');
    activeStatusPicker=null;
    if(restore===true && anchor.isConnected)anchor.focus({preventScroll:true});
  }
  activeStatusPicker={anchor,close};
  document.body.append(panel);
  anchor.setAttribute('aria-expanded','true');
  const rect=anchor.getBoundingClientRect(), margin=8, gap=6;
  const above=rect.bottom+gap+panel.offsetHeight>innerHeight-margin && rect.top>innerHeight-rect.bottom;
  panel.classList.toggle('above',above);
  panel.style.left=Math.max(margin,Math.min(rect.left,innerWidth-panel.offsetWidth-margin))+'px';
  const top=above?rect.top-gap-panel.offsetHeight:rect.bottom+gap;
  panel.style.top=Math.max(margin,Math.min(top,innerHeight-margin-panel.offsetHeight))+'px';
  const outside=e=>{if(!anchor.contains(e.target)&&!panel.contains(e.target))close();};
  for(const event of ['focusin','pointerdown','contextmenu'])document.addEventListener(event,outside,opts);
  window.addEventListener('resize',close,opts);
  window.addEventListener('blur',close,{signal:events.signal});
  // 模板弹窗关闭后可能补发上一帧的滚动事件，不要误关刚打开的状态面板。
  const startX=window.scrollX, startY=window.scrollY;
  window.addEventListener('scroll',e=>{
    if(panel.contains(e.target))return;
    if(e.target===document){
      if(window.scrollY!==startY || window.scrollX!==startX)close();
    }else if(e.target?.contains?.(anchor))close();
  },opts);
  const choices=[...panel.querySelectorAll('[data-choice]')];
  const current=panel.querySelector('[aria-pressed="true"]') || choices[0];
  window.addEventListener('keydown',e=>{
    if(e.key==='Escape'){e.preventDefault();e.stopPropagation();close(true);return;}
    if(e.key==='Tab'){close(true);return;}
    if(!panel.contains(e.target))return;
    const i=choices.indexOf(e.target);
    const to={ArrowUp:i-3,ArrowDown:i+3,ArrowLeft:i-1,ArrowRight:i+1,Home:0,End:choices.length-1}[e.key];
    if(!Number.isInteger(to))return;
    e.preventDefault();e.stopPropagation();
    choices[Math.min(choices.length-1,Math.max(0,to))].focus({preventScroll:true});
  },opts);
  panel.addEventListener('click',async e=>{
    const item=e.target.closest('button[data-choice]');
    if(!item)return;
    e.stopPropagation();
    close(true);
    if(item.dataset.choice===value || !anchor.isConnected || anchor.dataset.prev!==value)return;
    anchor.value=item.dataset.choice;
    anchor.disabled=true;
    try{await onStatusChange(name,anchor);}
    finally{
      anchor.disabled=false;
      if(anchor.isConnected && anchor.dataset.prev!==value){
        const text=getBadge(anchor.dataset.prev).text;
        anchor.querySelector('span').textContent=text;
        anchor.setAttribute('aria-label','项目状态，'+text);
      }
    }
  });
  current.focus({preventScroll:true});
}
function qaBadgeHTML(qa){
  if(!qa||qa.status===undefined||qa.status===null)return'<span class="qa-badge pending">⚪ 未质检</span>';
  const q=String(qa.status).toLowerCase();
  if(q==='pass'||q==='ok'||q==='passed')return'<span class="qa-badge pass">🟢✅ 全部通过</span>';
  if(q==='warn'||q==='warning')return`<span class="qa-badge warn">🟡⚠️ ${qa.count||qa.warnings||1}</span>`;
  if(q==='fail'||q==='error')return`<span class="qa-badge fail">🔴❌ ${qa.count||qa.failed||1}</span>`;
  return`<span class="qa-badge pending">${WB.escHtml(qa.status)}</span>`;
}
function projectEpisodeLimit(p){
  const n=Number(p?.leader_partial_episodes)||0,full=Number(p?.total_episodes)||0;
  return n && full>0 ? Math.min(n,full) : n;
}
function episodeProgressPercent(current,total){
  if(!total)return 0;
  return current>=total ? 100 : Math.min(99,Math.round(current/total*100));
}
function assignSummaryHTML(proj, actual){
  const limit=projectEpisodeLimit(proj);
  const plan=_parsePlan(proj.episode_plan||proj.episodes_plan||{});
  const groups=new Map();
  for(const [ep,name] of Object.entries(plan)){
    if(limit && +ep>limit)continue;
    if(!groups.has(name))groups.set(name,[]);
    if(Number.isInteger(+ep)&&+ep>0)groups.get(name).push(+ep);
  }
  if(!groups.size)return '暂无分配';
  const raw=actual||window._episodeStatusCache?.[proj.name]|| (typeof _episodeStatusCache!=='undefined'?_episodeStatusCache[proj.name]:null);
  const data=Number(raw?.scope_limit||0)===limit ? raw : null;
  const present=new Set(data?.present||[]),missing=new Set(data?.missing||[]);
  const span=(eps,cls,label)=>eps.length?`<span class="assign-${cls}" title="${label}">${_compactRange(eps)}</span>`:'';
  return Array.from(groups,([name,eps])=>{
    eps.sort((a,b)=>a-b);
    const runs=[];
    for(const n of eps){
      const cls=data?.ok&&present.has(n)?'done':data?.ok&&missing.has(n)?'missing':'unknown';
      const last=runs.at(-1);
      if(last&&last.cls===cls&&last.eps.at(-1)+1===n)last.eps.push(n);
      else runs.push({cls,eps:[n]});
    }
    return `<span class="assign-person"><b>${WB.escHtml(name)}</b> ${runs.map(r=>span(r.eps,r.cls,{'done':'已输出','missing':'未输出','unknown':'待核实'}[r.cls])).join('<span class="assign-comma">,</span>')}<span class="assign-unit">集</span></span>`;
  }).join('<span class="assign-separator"> | </span>');
}

function renderActions(p){
  const name=jsq(p.name), attr=WB.escHtml(p.name);
  const btn=(label,handler,extra='')=>`<button class="btn btn-sm" ${extra} onclick="${handler}">${label}</button>`;
  const actions=[], more=[];
  const dept=p.source_department||p.department||'';
  const enabled=typeof fmDeptExcluded==='function' ? !fmDeptExcluded(dept) : !dept.includes('二部');
  if(enabled && (dept || WB.fmReview.has(p.name))){
    if(WB.fmReview.has(p.name) && p.custom_status==='修改中' && !WB.flow.rework(p)){
      actions.push(btn('提交复审',`submitRevision('${name}')`,'data-resubmit'));
      more.push(btn('审核通过，准备交付',`finalReviewComplete('${name}')`));
    }
    (p.custom_status==='修改中'?more:actions).push(btn('分秒帧',`openFenmiaozhen('${name}')`,`data-fm-proj="${attr}" title="打开分秒帧上传项目页"`));
    more.push(btn('修改上传项目页',`editFenmiaozhenLink('${name}')`));
  }
  if(p.on_group!==false && p.group_path)more.push(btn('创建本地项目',`createLocalProject('${name}')`));
  if(p.production_path)more.push(btn('重新定位制作部',`relocateProduction('${name}')`));
  if(p.custom_status && !['已完成','@qa','待同步'].includes(WB.flow.stage(p)))
    more.push(btn('进入质检',`qaStartFor('${name}')`));
  actions.push(btn('详情',`openProjectDetail('${name}')`));
  if(more.length)actions.push(`<details class="flow-more"><summary class="btn btn-sm" aria-label="更多项目操作">更多⌄</summary><div>${more.join('')}</div></details>`);
  return actions.join('');
}

// ===== 通用确认弹窗（统一风格，替代原生 confirm） =====
let _confirmResolve = null;
function showConfirm(message, title='确认', okText='确定', cancelText='取消'){
  return new Promise((resolve) => {
    _confirmResolve = resolve;
    const modal = document.querySelector('#confirmModal .modal');
    // 重建标准确认结构（避免被 chooseDeleteMode 等覆盖后缺元素）
    modal.innerHTML = '<div class="modal-head"><h3>'+escHtml(title)+'</h3><span class="modal-close" onclick="closeConfirm(false)">×</span></div>'
      + '<div class="modal-body"><div style="font-size:13px;line-height:1.6;white-space:pre-line;color:var(--text)">'+escHtml(message)+'</div></div>'
      + '<div class="modal-foot"><button class="btn" onclick="closeConfirm(false)">'+escHtml(cancelText)+'</button><button class="btn btn-primary" onclick="closeConfirm(true)">'+escHtml(okText)+'</button></div>';
    document.getElementById('confirmModal').classList.add('active');
  });
}
function closeConfirm(result){
  document.getElementById('confirmModal').classList.remove('active');
  if(_confirmResolve){ _confirmResolve(result); _confirmResolve = null; }
}

// ===== 创建本地剪辑项目（拉取我负责集数的素材 + 剧本） =====
const LOCAL_PROJ_PROGRESS_HTML = '<div class="modal-head"><h3>📁 创建本地剪辑项目</h3><span class="modal-close" onclick="document.getElementById(\'localProjModal\').classList.remove(\'active\')">×</span></div>'
  + '<div class="modal-body">'
  + '<div id="localProjStage" style="color:var(--text-sec);font-size:13px;margin-bottom:12px">准备中...</div>'
  + '<div style="background:var(--bg);border-radius:6px;height:8px;overflow:hidden"><div id="localProjBar" style="height:100%;width:0%;background:var(--blue);transition:width .3s var(--ease)"></div></div>'
  + '<div id="localProjPct" style="text-align:right;font-size:12px;color:var(--text-sec);margin-top:6px">0%</div>'
  + '</div>';

async function createLocalProject(name){
  const ok = await showConfirm(
    '创建本地剪辑项目「'+name+'」？\n\n将根据设置：\n· 在本地项目盘创建「序号-项目名」文件夹\n· 复制模板结构\n· 只拉取你负责集数的素材（扁平放入 01原素材/第N集）\n· 拉取整个剧本文件夹',
    '📁 创建本地剪辑项目', '创建'
  );
  if(!ok) return;

  // 使用统一风格的进度弹窗（重置为进度条结构）
  const overlay = document.getElementById('localProjModal');
  const modal = overlay.querySelector('.modal');
  modal.innerHTML = LOCAL_PROJ_PROGRESS_HTML;
  const stageEl = document.getElementById('localProjStage');
  const barEl = document.getElementById('localProjBar');
  const pctEl = document.getElementById('localProjPct');
  overlay.classList.add('active');

  try{
    const r = await api('POST', '/api/project/' + encodeURIComponent(name) + '/create_local_project');
    if(!r || !r.ok){
      overlay.classList.remove('active');
      toast('❌ ' + ((r && r.message) || '创建失败'), 'error');
      return;
    }
    // 轮询进度
    const timer = setInterval(async () => {
      try{
        const d = await api('GET', '/api/project/' + encodeURIComponent(name) + '/local_project_progress');
        const t = (d && d.task) || {};
        if(t.status === 'done' || t.status === 'error'){
          clearInterval(timer);
          overlay.classList.remove('active');
          if(t.status === 'done'){
            toast('✅ 本地剪辑项目创建成功', 'success');
          } else {
            toast('❌ 创建失败', 'error');
          }
          showLocalProjResult(t.message || '', t.status === 'done');
          return;
        }
        // 更新进度
        if(t.stage) stageEl.textContent = t.stage + (t.total ? (' (' + t.done + '/' + t.total + ')') : '');
        const pct = t.total > 0 ? Math.round(t.done / t.total * 100) : 0;
        barEl.style.width = pct + '%';
        pctEl.textContent = pct + '%';
      }catch(e){ /* 忽略单次轮询失败 */ }
    }, 600);
  }catch(e){
    overlay.classList.remove('active');
    toast('❌ 创建失败: ' + e.message, 'error');
  }
}

// 用统一风格的弹窗显示创建结果
function showLocalProjResult(message, isSuccess){
  const overlay = document.getElementById('localProjModal');
  const modal = overlay.querySelector('.modal');
  modal.innerHTML = '<div class="modal-head"><h3>' + (isSuccess ? '✅ 创建成功' : '❌ 创建失败') + '</h3><span class="modal-close" onclick="document.getElementById(\'localProjModal\').classList.remove(\'active\')">×</span></div>'
    + '<div class="modal-body">'
    + '<div style="font-size:13px;line-height:1.6;white-space:pre-line;color:var(--text);margin-bottom:16px">' + (message || '') + '</div>'
    + '<div style="display:flex;justify-content:flex-end"><button class="btn btn-primary" onclick="document.getElementById(\'localProjModal\').classList.remove(\'active\')">知道了</button></div>'
    + '</div>';
  overlay.classList.add('active');
}

// ===== 分集中 → 跳转分集页并触发"同步到工作台" =====
async function goFenjiSync(name){
  // 不能按固定延时推断分集已载入，否则慢盘或切换目标时可能同步到别的项目。
  if(!await _openFenjiCore(name) || $('fjProject').value!==name || !$('tab-fenji').classList.contains('active'))return;
  return fjSyncToWorkbench();
}

async function openInitialUpload(name){
  if(!window.__IS_DESKTOP__) return openFenmiaozhen(name);
  const result=await api('POST','/api/_self/fm_open?project='+encodeURIComponent(name));
  if(!result?.ok)throw new Error(result?.message || '未能打开分秒帧');
  toast('已打开分秒帧，上传后将状态改为审核中并粘贴审阅链接','success',5500);
}

function fmUploadFromComplete(name,button){
  if(button)closeEditCompleteDialog(button);
  return openInitialUpload(name).catch(e=>toast(e.message,'error'));
}

// ===== 待提交审核 → 进入审核流程 =====
// 二部项目：自动批量回传；其他部门：打开成片目录+分秒帧，确认已上传
function submitReview(name){
  const p = projects.find(x => x.name === name);
  // 二部项目 → 自动批量回传审核
  if(p && WB.flow.erbu(p)){
    if(!confirm('项目「'+name+'」为二部项目，将自动全选成片并批量回传审核。是否继续？')) return;
    // 标记：成片列表加载后自动全选 + 批量回传
    if(typeof openDeliverablesModal === 'function') openDeliverablesModal(name, 'editing', true);
    else if(typeof openSmart === 'function'){ openSmart(name, 'editing'); }
    return;
  }
  // 手动上传后，用户通过状态下拉或“已上传，送审”确认。
  return fmUploadFromComplete(name);
}

// ===== 修改中 → 提交下一轮审核（N审递增） =====
function submitRevision(name,reviewToken){
  const p = projects.find(x => x.name === name);
  if(reviewToken || window.WB?.fmReview?.has(name)){
    return showConfirm('确认已在分秒帧上传本轮修改？继续后可粘贴新的审阅链接。', '提交复审', '已上传，进入审核')
      .then(ok => ok && updateStatus(name, '审核中',reviewToken));
  }
  if(!confirm('项目「'+name+'」修改完成，提交下一轮审核？')) return;
  if(p && WB.flow.erbu(p)){
    // 二部项目进入修改预览，核对文件后确认回传。
    if(typeof openDeliverablesModal === 'function') openDeliverablesModal(name, 'revising', true);
    else toast('修改回传功能不可用','warning');
    return;
  }
  // 其他部门：打开修改文件夹 + 分秒帧，确认已上传
  if(typeof openSmart === 'function'){ openSmart(name, 'revising'); }
  if(typeof openFenmiaozhen === 'function'){ openFenmiaozhen(name); }
  if(confirm('请确认修改内容是否已经上传至分秒帧并提交审核？')){
    return submitRevisionSetStatus(name);
  }
}
// 计算下一轮审核状态并更新
function submitRevisionSetStatus(name){
  const p = projects.find(x => x.name === name);
  const cur = p ? (p.custom_status || '') : '';
  // 前端计算下一审核轮次：修改中→审核中(第1次)；N审中→N+1审中
  let next;
  if(cur.indexOf('修改中') >= 0){
    next = '审核中';
  } else {
    // 已在审核中/N审中，取当前审核数+1
    const m = cur.match(/^([二三四五六七八九十])审中$/);
    const cn = ['零','一','二','三','四','五','六','七','八','九','十'];
    if(m){
      const idx = cn.indexOf(m[1]);
      next = (idx >= 0 && idx < cn.length-1) ? cn[idx+1]+'审中' : '审核中';
    } else next = '审核中';
  }
  return updateStatus(name, next);
}

// ===== 终审完毕：所有审核通过，直接进入待交付（自动创建 000交付） =====
function finalReviewComplete(name,reviewToken){
  if(typeof pickDeliveryTemplate !== 'function' && !confirm('项目「'+name+'」全部审核通过，标记为待交付？')) return;
  // 待交付状态会自动触发后端创建 000交付 文件夹
  return updateStatus(name, '待交付',reviewToken);
}
function selectMetric(key){
  const stats=window._overviewStats || {};
  const month=key==='left'?stats.last_month:stats.month || new Date().toLocaleDateString('sv-SE').slice(0,7);
  $('globalSearch').value='';
  $('filterDept').value='';
  const select=$('filterMonth');
  if(key!=='all' && month && !Array.from(select.options).some(o=>o.value===month))
    select.add(new Option(month,month));
  select.value=key==='all'?'':month;
  $('filterStatus').value=({active:'@active',done:'已完成',left:'@left',all:'@all',month:'@month'})[key];
  renderDashboard(true);
}
function renderStats(){
  const os=window._overviewStats||{};
  const metrics=[
    ['all','有制作记录',os.total,'blue','📁',''],
    ['month','本月项目',os.this_month,'','📅','background:#fff3cd;color:#856404'],
    ['done','本月已完成',os.this_month_done,'green','✅',''],
    ['active','本月制作中',os.producing,'orange','🎬',''],
    ['left','上月遗留未交',os.last_month_left,'','⏳','background:#fbe9e7;color:#c62828']
  ];
  const row=$('statsRow');
  const old=Array.from(row.querySelectorAll('.stat-num'),n=>n.textContent);
  const html=metrics.map(([key,label,num,cls,icon,style])=>
    `<div class="stat-card" data-metric="${key}" role="button" tabindex="0" style="cursor:pointer"
        onclick="selectMetric('${key}')" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();this.click()}">
      <div class="stat-icon ${cls}" style="${style}">${icon}</div>
      <div><div class="stat-num">${num??'—'}</div><div class="stat-label">${label}</div></div>
     </div>`).join('');
  if(row._markup!==html || !row.firstElementChild?.dataset.metric){
    row.innerHTML=html;
    row._markup=html;
    if(old.length)row.querySelectorAll('.stat-num').forEach((n,i)=>{
      if(n.textContent!==old[i])n.classList.add('wb-number-change');
    });
  }
  renderOverviewCharts();
}

function renderOverviewCharts(){
  const wrap = $('overviewCharts');
  if(!wrap || wrap.hidden) return;
  const allList = (typeof projects !== 'undefined' && Array.isArray(projects)) ? projects : [];
  const nowMonth = window._overviewStats?.month || new Date().toLocaleDateString('sv-SE').slice(0,7);
  // 只统计当月项目（project_month == 当前月）
  const list = allList.filter(p => p.project_month === nowMonth && hasProjectActivity(p));
  if(list.length === 0){ wrap.innerHTML=''; return; }

  // 部门分布
  const deptCount = {};
  list.forEach(p=>{ const d=(p.department||'未分部门'); deptCount[d]=(deptCount[d]||0)+1; });
  const deptArr = Object.entries(deptCount).sort((a,b)=>b[1]-a[1]);
  const deptMax = deptArr[0] ? deptArr[0][1] : 1;

  // 工作流状态分布（含未设置）
  const statusCount = new Map();
  for(const p of list){
    const text=WB.flow.stage(p)==='审核中'?'审核中':WB.flow.label(p);
    statusCount.set(text,(statusCount.get(text)||0)+1);
  }
  const statusArr=Array.from(statusCount).sort((a,b)=>b[1]-a[1]);
  const statusMax = statusArr[0] ? statusArr[0][1] : 1;

  const statusColor = {
    '分集中':'#8e44ad','剪辑中':'#2980b9','审核中':'#16a085','修改中':'#e67e22',
    '待交付':'#d35400','待回传':'#16836b','待送审':'#5371d1','质检待修复':'#c0392b','待质检':'#f39c12','质检中':'#9b59b6',
    '已完成':'#27ae60','未设置':'#bdc3c7'
  };

  function barChart(title, data, max, colorFn){
    const rows = data.map(([label, val])=>{
      const w = max>0 ? Math.max(3, Math.round(val/max*100)) : 0;
      const c = colorFn(label);
      return `<div style="display:flex;align-items:center;gap:8px;margin-bottom:6px">
        <div style="width:90px;font-size:12px;color:#4a4a4a;text-align:right;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${WB.escHtml(label)}</div>
        <div style="flex:1;height:18px;background:#f0f2f5;border-radius:4px;overflow:hidden"><div style="width:${w}%;height:100%;background:${c};border-radius:4px;transition:width .4s"></div></div>
        <div style="width:30px;font-size:12px;font-weight:600;color:#333">${val}</div>
      </div>`;
    }).join('');
    return `<div style="background:#fff;border:1px solid var(--border);border-radius:12px;padding:16px 18px;box-shadow:var(--shadow)">
      <div style="font-weight:700;font-size:14px;margin-bottom:12px">${title}</div>
      ${rows}
    </div>`;
  }

  wrap.innerHTML =
    barChart('🏢 部门项目分布（本月）', deptArr, deptMax, ()=>'#5c6bc0') +
    barChart('📊 工作流状态分布（本月）', statusArr, statusMax, l=>statusColor[l]||'#95a5a6');
}

// ===== 工作量 / 数据看板（可指定容器，月度报告复用） =====
// 工作量看板排序状态
let _wlSortKey = 'assigned';
let _wlSortDir = 1;
function workloadSort(val){
  if(val === 'assigned'){ _wlSortKey='assigned'; _wlSortDir=1; }
  else if(val === 'assigned_asc'){ _wlSortKey='assigned'; _wlSortDir=-1; }
  else if(val === 'status'){ _wlSortKey='status'; _wlSortDir=1; }
  else if(val === 'role'){ _wlSortKey='role'; _wlSortDir=1; }
  else if(val === 'name'){ _wlSortKey='name'; _wlSortDir=1; }
  // 重新渲染所有工作量看板（数据洞察/月度报告共用）
  ['workloadBoard','reportWorkloadBoard'].forEach(function(id){
    if(document.getElementById(id)) renderWorkloadBoard(id);
  });
}
async function renderWorkloadBoard(containerId, month){
  const board = document.getElementById(containerId || 'workloadBoard');
  if(!board) return;
  try{
    const _m = month || (document.getElementById('reportMonth') ? document.getElementById('reportMonth').value : '');
    const version=board._requestVersion=(board._requestVersion||0)+1;
    const d = await api('GET', '/api/stats/dashboard' + (_m ? ('?month=' + encodeURIComponent(_m)) : ''));
    if(version!==board._requestVersion || !board.isConnected) return;
    if(!d || !d.ok) return;
    const editors = d.editors || [];
    const dept = d.dept_stats || [];
    const trend = d.trend || [];
    const summary = d.summary || {};

    // === 剪辑师工作量看板（全宽卡片网格 + 排序） ===
    let html = '<div style="margin-top:20px">';

    // 排序状态（全局，点下拉切换）
    const sortKey = _wlSortKey || 'assigned';
    const sortDir = _wlSortDir === -1 ? -1 : 1;
    // 排序后的编辑器列表：assigned 默认从高到低(dir=1)，assigned_asc 从低到高(dir=-1)
    const sortedEditors = editors.slice().sort(function(a,b){
      let va, vb;
      if(sortKey === 'name'){ va=String(a.name||''); vb=String(b.name||''); return sortDir*(va<vb?-1:va>vb?1:0); }
      if(sortKey === 'status'){
        const rank = function(e){ if(!(e.quota||0)) return 1; return (e.assigned||0)>=(e.quota||0)?0:2; };
        const r = rank(a)-rank(b); if(r!==0) return r; // 达标在前
        va=a.assigned||0; vb=b.assigned||0; return vb-va; // 同状态按集数从高到低
      }
      if(sortKey === 'role'){
        const _rk = {'组长':0, '卡前':1, '卡后':2};
        const _dr = function(t){
          const s = String(t||'');
          if(s.indexOf('组长')>=0) return '组长';
          if(s.indexOf('一卡')>=0 || s.indexOf('卡前')>=0) return '卡前';
          if(s.indexOf('二卡')>=0 || s.indexOf('卡后')>=0 || s.indexOf('助理')>=0) return '卡后';
          return s;
        };
        const ra = _rk[_dr(a.title)], rb = _rk[_dr(b.title)];
        const r = (ra===undefined?9:ra) - (rb===undefined?9:rb);
        if(r!==0) return r;
        return (b.assigned||0)-(a.assigned||0);
      }
      va=a.assigned||0; vb=b.assigned||0;
      return sortDir===1 ? (vb-va) : (va-vb); // assigned: dir1=高到低, dir-1=低到高
    });

    const maxAssigned = editors.length ? editors[0].assigned : 1;
    const editorCards = sortedEditors.map(function(e){
      const assigned = e.assigned || 0;
      const quota = e.quota || 0;
      // 组长（quota=0）没有基准集数，永远算绿色达标，不能显示成红色未达
      const isLead = quota <= 0;
      const reached = isLead || (quota > 0 && assigned >= quota);
      const gap = quota>0 ? Math.max(0, quota-assigned) : 0;
      const qpct = quota>0 ? Math.min(100, Math.round(assigned/quota*100)) : (maxAssigned>0?Math.round(assigned/maxAssigned*100):0);
      const barColor = reached ? '#34c759' : '#ff3b30';
      let state;
      if(quota<=0) state = '<span style="font-size:11px;color:#1a8a3a;font-weight:600">✓ 组长（无基准）</span>';
      else if(reached) state = '<span style="color:#34c759;font-weight:700">✓ 达标</span>';
      else state = `<span style="color:#ff3b30;font-weight:700">✗ 差${gap}集</span>`;
      return `<div style="border:1px solid ${reached?'#c8f0d6':'#ffd7d7'};background:${reached?'#f6fff8':'#fff7f7'};border-radius:10px;padding:10px 12px;display:flex;flex-direction:column;gap:5px;cursor:pointer;transition:transform .08s" title="点击查看「${htm(e.name)}」的集数明细" onclick="showEditorDetail('${jsq(e.name)}')" onmouseover="this.style.transform='scale(1.02)'" onmouseout="this.style.transform=''">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:4px">
          <span style="font-weight:700;font-size:13px;display:flex;align-items:center;gap:4px;min-width:0" title="${htm(e.name)}"><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${htm(e.name)}</span>${(typeof _roleBadge==='function' && e.title)?_roleBadge(e.title):''}${e.resigned?'<span style="background:#f0f0f5;color:#8e8e93;border:1px solid #e0e0e6;padding:0 6px;border-radius:8px;font-size:10px;white-space:nowrap">已离职</span>':''}</span>
          <span style="font-size:11px;color:#86868b;white-space:nowrap">${e.projects}部</span>
        </div>
        <div style="display:flex;align-items:baseline;gap:4px">
          <span style="font-size:20px;font-weight:800;color:${reached?'#1a8a3a':'#c5221f'}">${assigned}</span>
          <span style="font-size:11px;color:#86868b">集${quota>0?' / '+quota+'提':''}</span>
        </div>
        <div style="height:7px;background:#f0f2f5;border-radius:4px;overflow:hidden;position:relative">
          <div style="width:${qpct}%;height:100%;background:${barColor};border-radius:4px"></div>
          ${quota>0?`<div style="position:absolute;top:-1px;bottom:-1px;left:100%;width:2px;background:#ff9500" title="卡点${quota}"></div>`:''}
        </div>
        <div style="font-size:11px">${state}</div>
      </div>`;
    }).join('');

    // 排序下拉
    const sortOpts = [
      ['assigned','按集数','⬇ 从高到低'],
      ['assigned_asc','按集数','⬆ 从低到高'],
      ['status','按达标状态','达标在前'],
      ['role','按角色','组长→卡前→卡后'],
      ['name','按姓名','A-Z'],
    ];
    const sortSelect = '<select id="wlSortSelect" onchange="workloadSort(this.value)" style="padding:5px 8px;border:1px solid var(--border,#e5e5ea);border-radius:6px;font-size:12px">'
      + sortOpts.map(function(o){
          const selVal = (sortKey==='assigned'&&sortDir===1)?'assigned':(sortKey==='assigned'?'assigned_asc':sortKey);
          return '<option value="'+o[0]+'"'+(selVal===o[0]?' selected':'')+'>'+o[1]+' '+o[2]+'</option>';
        }).join('')
      + '</select>';

    html += `<div style="background:#fff;border:1px solid var(--border);border-radius:12px;padding:16px 18px;box-shadow:var(--shadow)">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;flex-wrap:wrap;gap:8px">
        <div style="font-weight:700;font-size:14px">👥 剪辑师工作量（${_m || '本月'}）</div>
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
          <span style="font-size:11px;color:#86868b">共 ${summary.total_editors||0} 人 · ${summary.total_assigned||0} 集 · <span style="color:#ff3b30">红=未达</span> · <span style="color:#34c759">绿=达标</span> · <span style="color:#ff9500">橙=卡点</span></span>
          ${sortSelect}
        </div>
      </div>
      <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px">${editorCards || '<div style="color:#86868b;padding:20px;text-align:center">暂无分集数据</div>'}</div>
    </div>`;

    html += '</div>';

    // === 产能趋势（近6个月） ===
    if(trend.length){
      const tMax = Math.max(...trend.map(x=>Math.max(x.total,x.done,x.delivered,1)));
      const trendHtml = trend.map(function(t){
        const wTotal = Math.round(t.total/tMax*100);
        const wDone = Math.round(t.done/tMax*100);
        const wDel = Math.round(t.delivered/tMax*100);
        return `<div style="flex:1;min-width:80px;display:flex;flex-direction:column;align-items:center;gap:4px">
          <div style="display:flex;align-items:flex-end;height:120px;gap:3px">
            <div title="立项 ${t.total}" style="width:16px;background:#5c6bc0;border-radius:3px 3px 0 0;height:${wTotal}%"></div>
            <div title="完成 ${t.done}" style="width:16px;background:#27ae60;border-radius:3px 3px 0 0;height:${wDone}%"></div>
            <div title="交付 ${t.delivered}" style="width:16px;background:#3498db;border-radius:3px 3px 0 0;height:${wDel}%"></div>
          </div>
          <div style="font-size:11px;color:#666">${t.month.slice(5)}月</div>
          <div style="font-size:10px;color:#999">${t.total}·${t.done}·${t.delivered}</div>
        </div>`;
      }).join('');
      html += `<div style="background:#fff;border:1px solid var(--border);border-radius:12px;padding:16px 18px;box-shadow:var(--shadow);margin-top:16px">
        <div style="font-weight:700;font-size:14px;margin-bottom:12px">📈 产能趋势（近6个月）</div>
        <div style="display:flex;justify-content:space-around;margin-bottom:8px">${trendHtml}</div>
        <div style="display:flex;gap:14px;justify-content:center;font-size:11px;color:#86868b">
          <span><span style="display:inline-block;width:10px;height:10px;background:#5c6bc0;border-radius:2px;margin-right:4px"></span>立项</span>
          <span><span style="display:inline-block;width:10px;height:10px;background:#27ae60;border-radius:2px;margin-right:4px"></span>完成</span>
          <span><span style="display:inline-block;width:10px;height:10px;background:#3498db;border-radius:2px;margin-right:4px"></span>交付</span>
        </div>
      </div>`;
    }

    board.innerHTML = html;
  }catch(e){
    board.innerHTML = '';
  }
}

// ===== 点击剪辑师卡片：弹出集数明细（按项目分组的集号构成）=====
// 支持两种形态：完整弹窗 / 紧凑浮窗（跳转项目卡片后保留，可拖动、可展开）
async function showEditorDetail(editorName){
  try{
    const d = await api('GET', '/api/stats/dashboard');
    if(!d || !d.ok){ toast('加载明细失败', 'error'); return; }
    const editors = d.editors || [];
    const e = editors.find(function(x){ return x.name === editorName; });
    if(!e){ toast('未找到「' + editorName + '」的明细', 'warning'); return; }

    // 明细行：每个项目一行，展示集号构成
    const detail = e.project_detail || [];
    const buildRows = function(){
      if(detail.length === 0){
        return '<div style="color:#86868b;padding:14px;text-align:center;font-size:13px">暂无集数明细（该剪辑师当月未分配分集）</div>';
      }
      return detail.map(function(pd){
        const eps = pd.episodes || [];
        const segs = [];
        const sorted = eps.slice().sort(function(a,b){ return a-b; });
        sorted.forEach(function(n, i){
          const prev = sorted[i-1];
          if(i===0 || n !== prev+1){ segs.push([n, n]); }
          else { segs[segs.length-1][1] = n; }
        });
        const segText = segs.map(function(s){ return s[0]===s[1] ? s[0] : s[0]+'-'+s[1]; }).join('、');
        return '<div style="padding:9px 2px;border-bottom:1px solid #f0f2f5">'
          + '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px">'
            + '<div style="font-weight:600;font-size:12.5px;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;cursor:pointer;color:var(--blue,#1d4ed8);text-decoration:underline" title="点击前往项目卡片「'+htm(pd.project)+'」，明细窗口将保留为右下角浮窗" onclick="event.stopPropagation();jumpToProjectKeepFloat(\''+jsq(pd.project)+'\')">📁 '+htm(pd.project)+'</div>'
            + '<span style="font-size:11px;color:#2E7D32;font-weight:700;white-space:nowrap">'+pd.count+'集</span>'
          + '</div>'
          + '<div style="font-size:12px;color:#555;margin-top:3px;word-break:break-all">集号：<b>'+htm(segText)+'</b></div>'
        + '</div>';
      }).join('');
    };

    // 头部分（标题 + 统计行）
    const headerHtml = function(){
      return '<div style="padding:14px 16px;background:linear-gradient(135deg,#eef4ff,#dbe8ff);display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #dbe3f0">'
        + '<div style="font-weight:700;font-size:14px">👤 '+htm(e.name)+' — 集数明细（本月 '+(d.month||'')+'）</div>'
        + '<button onclick="closeEditorDetail(this)" style="border:none;background:none;font-size:18px;cursor:pointer;color:#666;line-height:1" title="关闭">×</button>'
      + '</div>'
      + '<div style="padding:6px 16px;border-bottom:1px solid #f0f2f5;font-size:12px;color:#86868b;display:flex;gap:14px;flex-wrap:wrap">'
        + '<span>总集数：<b style="color:#c5221f">'+(e.assigned||0)+'</b> 集</span>'
        + '<span>涉及项目：<b>'+(e.projects||0)+'</b> 部</span>'
        + (e.quota?'<span>提成卡点：<b style="color:#ff9500">'+e.quota+'</b> 集</span>':'')
        + '<span style="color:#aaa">点击项目 → 保留本窗并跳转卡片</span>'
      + '</div>';
    };
    // 列表滚动区：min-height:0 让 flex 子项可收缩形成滚动；onwheel 阻止滚轮穿透主页面
    const listHtml = '<div class="editor-detail-list" style="padding:10px 16px;overflow-y:auto;flex:1;min-height:0;-webkit-overflow-scrolling:touch" onwheel="editorDetailWheel(event)">'+buildRows()+'</div>';

    // 创建浮窗容器（初始即完整形态）
    const wrap = document.createElement('div');
    wrap.id = 'editorDetailFloat';
    wrap.style.cssText = 'position:fixed;z-index:21000;width:460px;max-width:92vw;display:flex;flex-direction:column;box-shadow:0 10px 34px rgba(0,0,0,.25);border-radius:12px;overflow:hidden;background:#fff;border:1px solid #dbe3f0';
    // 打开时居中显示完整明细
    wrap.style.top = '50%';
    wrap.style.left = '50%';
    wrap.style.transform = 'translate(-50%,-50%)';
    wrap.style.height = '70vh';
    wrap.style.maxHeight = '82vh';
    wrap.innerHTML = '<div class="editor-detail-float-body" style="display:flex;flex-direction:column;height:100%;min-height:0">'
      + headerHtml() + listHtml
      + '<div style="padding:10px 16px;border-top:1px solid #eee;display:flex;justify-content:space-between;align-items:center;gap:8px">'
        + '<span style="font-size:11px;color:#aaa">⬅ 拖动边缘可移动本窗</span>'
        + '<div style="display:flex;gap:8px">'
          + '<button class="btn btn-sm" onclick="floatEditorDetailToggleMin()" title="收起为小浮窗">⬇ 收起</button>'
          + '<button class="btn btn-sm btn-primary" onclick="closeEditorDetail(this)">关闭</button>'
        + '</div>'
      + '</div>'
      + '</div>';
    document.body.appendChild(wrap);

    // 启用拖动（标题栏）
    makeEditorDetailDraggable(wrap);
  }catch(err){
    toast('❌ 加载明细失败: ' + err.message, 'error');
  }
}

// 拖动浮窗
function makeEditorDetailDraggable(el){
  let dragging = false, offX = 0, offY = 0;
  el.addEventListener('mousedown', function(e){
    // 只在标题栏区域拖动
    if(!e.target.closest('.editor-detail-float-body') && !(e.target === el)) return;
    // 排除点击按钮/链接
    if(e.target.closest('button,a,input')) return;
    dragging = true;
    el.style.transform = 'none';
    el.style.transition = 'none';
    offX = e.clientX - el.offsetLeft;
    offY = e.clientY - el.offsetTop;
    function mv(ev){
      if(!dragging) return;
      el.style.left = (ev.clientX - offX) + 'px';
      el.style.top = (ev.clientY - offY) + 'px';
    }
    function up(){ dragging = false; document.removeEventListener('mousemove', mv); document.removeEventListener('mouseup', up); }
    document.addEventListener('mousemove', mv);
    document.addEventListener('mouseup', up);
  });
}

// 关闭明细（浮窗/完整）
function closeEditorDetail(btn){
  const w = document.getElementById('editorDetailFloat');
  if(w) w.remove();
}

// 阻止滚轮事件穿透到主页面：
//  - 列表内部可继续滚动（原生平滑滚动）时，仅阻止事件冒泡
//  - 列表已到滚动边界时，阻止默认的滚动链（scroll chaining），避免滚轮滚动主页面
function editorDetailWheel(e){
  const el = e.currentTarget;
  if(!el) return;
  const canScroll = el.scrollHeight > el.clientHeight;
  if(canScroll){
    // 列表本身可滚动：让原生滚动生效，仅阻断事件向主页面传播
    e.stopPropagation();
    return;
  }
  // 列表不可滚动或已到边界：阻止穿透到主页面
  e.preventDefault();
  e.stopPropagation();
}

// 跳转项目卡片，但保留明细浮窗
function jumpToProjectKeepFloat(name){
  // 把完整浮窗切换为右下角小浮窗（不遮页面）
  const w = document.getElementById('editorDetailFloat');
  if(w){
    // 记录原始内容引用（从当前 DOM 读取即可，无需重建）
    w.style.transform = 'none';
    w.style.top = '';
    w.style.left = '';
    w.style.bottom = '16px';
    w.style.right = '16px';
    w.style.width = '340px';
    w.style.height = '40vh';
    w.style.maxHeight = '40vh';
    // 切换为可展开的紧凑视图
    const body = w.querySelector('.editor-detail-float-body');
    if(body){
      // 保持 flex 布局 + 固定高度，保证内部列表区形成滚动容器
      body.style.height = '100%';
      body.style.minHeight = '0';
    }
    // 标记为迷你态，供展开按钮判断
    w.dataset.mode = 'mini';
    // 替换底部操作为"展开"按钮
    const foot = w.querySelector('.editor-detail-float-body > div:last-child');
    if(foot){
      foot.innerHTML = '<span style="font-size:11px;color:#aaa">集数明细已保留</span>'
        + '<div style="display:flex;gap:8px">'
        + '<button class="btn btn-sm" onclick="floatEditorDetailToggleMin()">↕ 展开</button>'
        + '<button class="btn btn-sm" onclick="closeEditorDetail(this)">✕</button>'
        + '</div>';
    }
  }
  // 跳转到项目卡片（与搜索逻辑一致）
  jumpToProject(name);
}

// 在迷你浮窗与完整浮窗之间切换
function floatEditorDetailToggleMin(){
  const w = document.getElementById('editorDetailFloat');
  if(!w) return;
  const isMini = w.dataset.mode === 'mini';
  if(isMini){
    // 展开为完整明细
    w.dataset.mode = 'full';
    w.style.width = '460px';
    w.style.maxHeight = '82vh';
    w.style.height = '70vh';
    // 恢复底部按钮
    const foot = w.querySelector('.editor-detail-float-body > div:last-child');
    if(foot){
      foot.innerHTML = '<span style="font-size:11px;color:#aaa">⬅ 拖动边缘可移动本窗</span>'
        + '<div style="display:flex;gap:8px">'
          + '<button class="btn btn-sm" onclick="floatEditorDetailToggleMin()">⬇ 收起</button>'
          + '<button class="btn btn-sm btn-primary" onclick="closeEditorDetail(this)">关闭</button>'
        + '</div>';
    }
  } else {
    // 收起为小浮窗
    w.dataset.mode = 'mini';
    w.style.width = '340px';
    w.style.height = '40vh';
    w.style.maxHeight = '40vh';
    const foot = w.querySelector('.editor-detail-float-body > div:last-child');
    if(foot){
      foot.innerHTML = '<span style="font-size:11px;color:#aaa">集数明细已保留</span>'
        + '<div style="display:flex;gap:8px">'
        + '<button class="btn btn-sm" onclick="floatEditorDetailToggleMin()">↕ 展开</button>'
        + '<button class="btn btn-sm" onclick="closeEditorDetail(this)">✕</button>'
        + '</div>';
    }
  }
}

function getDeptStyle(dept){
  if(!dept)return '';
  const map={
    'AI漫剧二部':'background:#e3f2fd;color:#1565c0;border:1px solid #bbdefb',
    'AI漫剧六部':'background:#fff3e0;color:#e65100;border:1px solid #ffe0b2',
    'AI漫剧一部海外':'background:#f3e5f5;color:#7b1fa2;border:1px solid #e1bee7',
    'AI漫剧九部海外':'background:#e8f5e9;color:#2e7d32;border:1px solid #c8e6c9',
    '组内NAS':'background:#fce4ec;color:#c2185b;border:1px solid #f8bbd0',
    '已完成':'background:#f5f5f5;color:#616161;border:1px solid #e0e0e0',
  };
  for(const[k,v]of Object.entries(map)){if(dept.includes(k))return v;}
  return 'background:#f0f0f5;color:#555;border:1px solid #e0e0e0';
}

// 卡片上「📋 分集详情」：展开/收起下方明细（明细由 episode.js 渲染）
function toggleCardDetail(name, btn){
  var safe = WB.projectKey(String(name));
  var box = document.getElementById('ep-missing-detail-' + safe);
  if(!box){
    if(typeof toast === 'function') toast('明细还在加载，稍等一下再点', 'info', 1800);
    return;
  }
  var show = (box.style.display === 'none' || !box.style.display);
  box.style.display = show ? '' : 'none';
  // 同步原「▼ 展开明细」按钮的文字
  var orig = document.getElementById('ep-missing-detail-' + safe + '-btn');
  if(orig){
    orig.textContent = show ? '▲ 收起明细' : '▼ 展开明细';
    orig.style.display = 'none';      // 原来那个隐藏，统一由 meta 行这个控制
  }
  if(btn) btn.classList.toggle('on', show);
  if(show){
    try{ box.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); }catch(_){}
  }
}
try{ window.toggleCardDetail = toggleCardDetail; }catch(_){}

function leaderFlagLabel(limit){
  return limit ? '前'+limit+'集 · 半提成' : '整剧提成';
}
function refreshLeaderFlag(flag,limit){
  flag.dataset.scope=limit;
  flag.textContent=leaderFlagLabel(limit);
}

// 仅在点击时创建一份选择器，避免为看板上每张卡片都挂载菜单和事件。
let activeCardScope=null;
function toggleCardScope(flag){
  const same=activeCardScope?.flag===flag;
  activeCardScope?.close();
  if(same)return;
  const item={name:flag.dataset.project,leader_partial_episodes:Number(flag.dataset.scope),total_episodes:Number(flag.dataset.total)};
  const panel=document.createElement('div');
  panel.className='card-scope-pop';
  panel.setAttribute('role','dialog');
  panel.setAttribute('aria-label','剪辑范围与组长提成');
  panel.innerHTML=`<div><strong>剪辑范围与组长提成</strong><button type="button" aria-label="关闭">×</button></div>
    ${leaderScopeButtons(item)}<small>只剪前段按半部计，联动输出、质检和回传</small>`;
  document.body.append(panel);
  const rect=flag.getBoundingClientRect(), margin=8;
  const above=rect.bottom+panel.offsetHeight+margin>innerHeight && rect.top>=panel.offsetHeight+margin;
  panel.style.left=Math.max(margin,Math.min(rect.left,innerWidth-panel.offsetWidth-margin))+'px';
  panel.style.top=(above?rect.top-panel.offsetHeight-margin:rect.bottom+margin)+'px';
  const events=new AbortController(), opts={capture:true,signal:events.signal};
  function close(restoreFocus=false){
    if(events.signal.aborted)return;
    events.abort();
    panel.remove();
    flag.setAttribute('aria-expanded','false');
    activeCardScope=null;
    if(restoreFocus===true && flag.isConnected)flag.focus({preventScroll:true});
  }
  activeCardScope={flag,close};
  flag.setAttribute('aria-expanded','true');
  const outside=e=>{if(!flag.contains(e.target) && !panel.contains(e.target))close();};
  document.addEventListener('pointerdown',outside,opts);
  document.addEventListener('focusin',outside,opts);
  window.addEventListener('resize',close,opts);
  window.addEventListener('scroll',close,opts);
  window.addEventListener('keydown',e=>{
    if(e.key==='Escape'){e.stopPropagation();e.preventDefault();close(true);}
  },opts);
  panel.querySelector('button[aria-label="关闭"]').onclick=()=>close(true);
  bindLeaderScope(panel.querySelector('.leader-options'),item,()=>close(true));
  panel.querySelector('[aria-pressed="true"], [data-scope-input]').focus({preventScroll:true});
}

function projectCardHTML(p){
  const limit=Number(p.leader_partial_episodes)||0;
  const badge=getBadge(WB.flow.rework(p)?'待质检':p.custom_status);
  const _st=p.custom_status||'';
  const dept=p.department?`<span class="dept-badge" style="${getDeptStyle(p.department)}">${WB.escHtml(p.department)}</span>`:'';

  const required=projectEpisodeLimit(p);
  const raw=window._episodeStatusCache?.[p.name];
  const cached=Number(raw?.scope_limit||0)===required ? raw : null;
  const total=required || cached?.total || p.total_episodes || 0;
  const current=cached?.current_count ?? cached?.present?.length ?? (required ? 0 : p.current_episodes || 0);
  const pct=episodeProgressPercent(current,total);
  const awaiting=required && !cached;
  const progressId = 'prog-' + WB.projectKey(p.name);
  const progressHTML = total && ['','剪辑中'].includes(_st) ?
    `<div class="card-progress" id="${progressId}">
      <div class="card-progress-bar"><div class="card-progress-fill${pct<100?' missing':''}" style="width:${pct}%"></div></div>
      <div class="card-progress-text"><span>${cached?'输出进度':awaiting?'待核对':'上次记录'}</span><span>${awaiting?'—':current} / ${total} 集${awaiting?'':' · '+pct+'%'}</span></div>
    </div>` : '';

  // === 同步进度条 — syncing 时显示 ===
  const syncProgId = 'sync-prog-' + WB.projectKey(p.name);
  let syncProgressHTML = '';
  if (p.sync_status === 'syncing') {
    const sp = p.sync_progress || '准备中...';
    const m = sp.match(/^(\d+)%\s*(.*)$/);
    const pct = m ? parseInt(m[1]) : 0;
    const label = m ? m[2] : sp;
    syncProgressHTML = `<div class="card-progress card-sync-progress" id="${syncProgId}">
      <div class="card-progress-bar"><div class="card-progress-fill sync-fill" style="width:${pct}%"></div></div>
      <div class="card-progress-text"><span>📦 ${WB.escHtml(label)}</span><span class="sync-pct">${pct}%</span></div>
    </div>`;
  }

  // === 智能打开按钮 ===
  const pname = jsq(p.name);
  // DOM id / 属性用安全标识（jsq 转义后的内容不适合做 id，故单独从原始名生成）
  const safeId = WB.projectKey(String(p.name||''));
  const pnameAttr = WB.escHtml(p.name);
  // 空壳项目（无状态+未交付+0集）强制不显示月份，即使有脏数据
  const _s = String(p.custom_status||'').trim(), _d = String(p.delivery_status||'').trim(), _t = Number(p.total_episodes||0);
  const _isShell = (!_s || _s==='待同步') && (!_d || _d==='pending') && _t===0;
  const month = (!_isShell && p.project_month)
    ? `<span class="dept-badge card-month" onclick="setProjectMonth('${pname}')" style="background:#fff3cd;color:#856404;border:1px solid #ffe08a;cursor:pointer" title="点击修改月份"><span class="wb-sun" aria-hidden="true">📅 </span><svg class="wb-icon" aria-hidden="true"><use href="#wb-ic-calendar"/></svg>${WB.escHtml(p.project_month)}</span>`
    : (_isShell ? '' : `<span class="dept-badge card-month" onclick="setProjectMonth('${pname}')" style="background:#f0f0f5;color:#999;border:1px dashed #ccc;cursor:pointer" title="点击设置月份"><span class="wb-sun" aria-hidden="true">📅 </span><svg class="wb-icon" aria-hidden="true"><use href="#wb-ic-calendar"/></svg>未设月份</span>`);
  let openBtns = '';
  const isGroup = p.project_type === 'group' || p.source_path;
  const hasGroup = !!p.group_path;
  const hasProd = !!p.production_path;
  const status = p.custom_status || '';

  if (hasGroup && isGroup) {
    openBtns += `<button class="btn btn-sm" onclick="openSmart('${pname}','group_output')" title="打开组内 NAS 成片目录">组内 NAS</button>`;
  } else if (hasProd) {
    openBtns += `<button class="btn btn-sm" onclick="openSmart('${pname}','prod')">📁 打开项目</button>`;
  }
  // 监控：钉到右下角悬浮任务卡，持续显示集数进度
  (function(){
    var _on = window.__watched && window.__watched.has(p.name);
    openBtns += '<button class="btn btn-sm" onclick="event.stopPropagation();toggleWatch(\'' + pname + '\',this)" '
      + 'title="' + (_on ? '点击取消监控' : '钉到悬浮任务卡，持续显示集数进度') + '" '
      + 'style="' + (_on ? 'background:#8b8ff5;color:#fff;border-color:#8b8ff5' : '') + '">'
      + (_on ? '已监控' : '监控') + '</button>';
  })();
  const _isDone2 = status === '已完成';
  // 制作部按钮：非已完成项目打开制作部项目根，已完成项目打开制作部的 000交付
  if (hasProd && (p.project_type === 'production' || p.has_production_match || _isDone2)) {
    let which2 = 'prod';
    if (_isDone2) which2 = 'prod_delivery';
    else if (status === '修改中') which2 = 'dest_revision';
    else if (status === '剪辑中' || WB.flow.stage(p) === '审核中') which2 = 'dest';
    openBtns += `<button class="btn btn-sm" onclick="openSmart('${pname}','${which2}')" title="打开制作部对应目录">制作部</button>`;
  }

  const epPanel = `<div class="card-episodes-panel" id="ep-panel-${safeId}"></div>`;
  const summary = cached ? buildEpSummaryHtml(cached,p.name,null,_st)
    : hasGroup && _st ? {html:episodeActions(p.name,_st)} : null;
  const epSummaryBox = `<div class="${summary?.className || 'ep-missing-summary'}" data-ep-summary="${pnameAttr}">${summary?.html||''}</div>`;

  const bulkChk = window._bulkMode
    ? `<input type="checkbox" class="bulk-card-chk" data-pname="${pnameAttr}" onchange="updateBulkBar()" title="选择此项目">`
    : '';
  return`<div class="card" data-phase="${WB.escHtml(WB.flow.stage(p))}">
    <div class="card-stripe ${badge.cls}"></div>
    <div class="card-head">
      <div class="card-title-line">${bulkChk}<span class="card-title-name" title="${pnameAttr}" data-project-name="${pnameAttr}">${pnameAttr}</span><button type="button" class="card-copy-btn" onclick="event.stopPropagation();copyProjectName('${jsq(p.name)}')" title="复制项目名" aria-label="复制项目名"><span class="wb-sun" aria-hidden="true">📋</span><svg class="wb-icon" aria-hidden="true"><use href="#wb-ic-copy"/></svg></button>${(() => { const _dom = p.is_domestic ? 1 : 0; return _dom ? '<span class="dept-badge" onclick="toggleDomestic(\'' + jsq(p.name) + '\',1)" style="background:#e8f5e9;color:#2e7d32;border:1px solid #c8e6c9;cursor:pointer" title="国内项目（统计为 AI真人），点击取消标记"><span class="wb-sun" aria-hidden="true">✅ </span>国内</span>' : '<span class="dept-badge" onclick="toggleDomestic(\'' + jsq(p.name) + '\',0)" style="background:#f0f0f5;color:#999;border:1px dashed #ccc;cursor:pointer" title="海外项目，点击标记为国内（统计为 AI真人）">海外</span>'; })()}<button class="btn btn-sm ep-search-btn" onclick="searchEpisodeEditor('${jsq(p.name)}')" title="按集号检索该集剪辑师">查剪辑</button></div>
      <div class="card-meta-line"><button type="button" class="leader-flag" data-project="${pnameAttr}" data-scope="${limit}" data-total="${Number(p.total_episodes)||0}" aria-haspopup="dialog" aria-expanded="false" title="选择整剧或自定前几集，联动输出、质检、回传及组长提成" onclick="event.stopPropagation();toggleCardScope(this)">${leaderFlagLabel(limit)}</button>${dept}${month}<button type="button" class="badge editable-badge ${badge.cls}" aria-label="项目状态，${WB.escHtml(WB.flow.label(p))}" aria-haspopup="dialog" aria-expanded="false" data-project="${pnameAttr}" value="${WB.escHtml(_st)}" data-prev="${WB.escHtml(_st)}" onclick="toggleStatusPicker(this)" oncontextmenu="activeStatusPicker?.close();return statusContextMenu(event, this, '${jsq(p.name)}')" title="左键改状态，右键定位文件"><span>${WB.escHtml(WB.flow.label(p))}</span><svg width="11" height="11" viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 4.5 6 8l3.5-3.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg></button></div>
    </div>
    ${WB.flow.next(p,cached)}
    ${syncProgressHTML}
    ${progressHTML}
    ${epSummaryBox}
    ${epPanel}
    <div class="card-assignment">
      <div class="assign-summary">${assignSummaryHTML(p)}</div>
      <div class="card-plan-tools">
        <button type="button" class="card-fenji-btn" onclick="event.stopPropagation();toggleEpisodesPanel('${pname}', this)" title="展开/收起分集面板" aria-expanded="false">分集</button>
        <button type="button" class="card-todo" id="ctodo-trigger-${WB.projectKey(p.name)}" onclick="cardToggleTodo('${pname}')">待办<span class="ctodo-count"></span></button>
      </div>
    </div>
    <div class="card-actions"><div class="card-open-group">${openBtns}</div>${renderActions(p)}</div>
  </div>`;
}

// ===== 项目卡片：按集号快速检索该集剪辑师 =====
var _epSearchModal = null;
function searchEpisodeEditor(projectName){
  const p=projects.find(p=>p.name===projectName);
  const plan=window._episodeStatusCache?.[projectName]?.editor_plan || p?.episode_plan || p?.episodes_plan;
  if(plan && Object.keys(_parsePlan(plan)).length){
    _openEpSearchModal(projectName,plan);
    return;
  }
  api('GET','/api/project/'+encodeURIComponent(projectName)).then(d=>{
    const project=d.project||d;
    _openEpSearchModal(projectName,project.episode_plan||project.episodes_plan||{});
  }).catch(()=>toast('无法读取这个项目的分集，请稍后重试','error'));
}

function _parsePlan(plan){
  var out = {};
  try{
    if(!plan) return out;
    var p = (typeof plan === 'string') ? JSON.parse(plan) : plan;
    if(p && typeof p === 'object' && !Array.isArray(p)){
      Object.entries(p).forEach(function(kv){
        var ep = kv[0].trim();
        var ed = String(kv[1] || '').trim();
        if(ed) out[ep] = ed;
      });
    }
  }catch(_){}
  return out;
}

function _openEpSearchModal(projectName, plan){
  var parsed = _parsePlan(plan);
  var total = Object.keys(parsed).length;

  if(_epSearchModal){ _epSearchModal.remove(); _epSearchModal = null; }
  var overlay = document.createElement('div');
  overlay.className = 'modal-overlay active';
  overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.4);z-index:1000;display:flex;align-items:center;justify-content:center';

  var resultBoxId = 'ep-search-result';
  overlay.innerHTML = '<div style="background:#fff;border-radius:12px;width:440px;overflow:hidden;box-shadow:0 8px 30px rgba(0,0,0,.2)">'
    + '<div style="padding:14px 18px;background:linear-gradient(135deg,#e3f2fd,#bbdefb);font-weight:700;font-size:14px">🔍 检索集数剪辑师</div>'
    + '<div style="padding:16px 18px">'
      + '<div style="font-size:12px;color:#86868b;margin-bottom:6px;word-break:break-all">项目：<b>' + htm(projectName) + '</b>' + (total>0 ? '（已登记 '+total+' 集）' : '（未登记分集数据）') + '</div>'
      + '<div style="display:flex;gap:8px;align-items:center">'
        + '<input id="ep-search-input" type="number" min="1" placeholder="输入集号，如 12" '
        +   'style="flex:1;padding:8px 10px;border:1px solid #ccc;border-radius:6px;font-size:13px" '
        +   'onkeydown="if(event.key===\'Enter\')doEpSearch(\'' + jsq(projectName) + '\',this.value,\'' + resultBoxId + '\')">'
        + '<button class="btn btn-sm btn-primary" onclick="doEpSearch(\'' + jsq(projectName) + '\',document.getElementById(\'ep-search-input\').value,\'' + resultBoxId + '\')" style="padding:8px 14px">查询</button>'
      + '</div>'
      + '<div id="' + resultBoxId + '" style="margin-top:12px;min-height:20px"></div>'
      + (total>0 ? '<div style="margin-top:12px;border-top:1px solid #eee;padding-top:10px;font-size:11px;color:#86868b">也可直接按剪辑师查：<span id="ep-search-editor-hint" style="word-break:break-all"></span></div>' : '')
    + '</div>'
    + '<div style="padding:12px 18px;border-top:1px solid #eee;display:flex;justify-content:flex-end;gap:8px">'
      + '<button class="btn btn-sm" onclick="this.closest(\'.modal-overlay\').remove()">关闭</button>'
    + '</div>'
  + '</div>';

  // 将解析后的 plan 存到全局，供 doEpSearch 使用
  window.__epSearchPlan = parsed;
  window.__epSearchProject = projectName;

  document.body.appendChild(overlay);
  _epSearchModal = overlay;
  setTimeout(function(){
    var inp = document.getElementById('ep-search-input');
    if(inp) inp.focus();
    // 生成"剪辑师→集数"提示
    var byEditor = {};
    Object.entries(parsed).forEach(function(kv){ var ed=kv[1]; if(!byEditor[ed])byEditor[ed]=[]; byEditor[ed].push(kv[0]); });
    var hint = document.getElementById('ep-search-editor-hint');
    if(hint && Object.keys(byEditor).length){
      hint.innerHTML = Object.entries(byEditor)
        .map(function(e){ return '<span style="background:#f0f0f5;border-radius:4px;padding:1px 6px;margin-right:4px;cursor:pointer" onclick="doEpSearch(\'' + jsq(projectName) + '\',\'\',\'' + resultBoxId + '\',\'' + jsq(e[0]) + '\')">' + htm(e[0]) + ':' + e[1].join(',') + '</span>'; })
        .join('');
    }
  }, 50);
}

function doEpSearch(projectName, epNum, resultBoxId, editorName){
  var box = document.getElementById(resultBoxId);
  if(!box) return;
  var plan = window.__epSearchPlan || {};
  var n = String(epNum || '').trim();

  // 若给了剪辑师名，则按剪辑师反查集数
  if(editorName){
    var eps = [];
    Object.entries(plan).forEach(function(kv){ if(kv[1] === editorName) eps.push(kv[0]); });
    eps.sort(function(a,b){ return parseInt(a)-parseInt(b); });
    box.innerHTML = eps.length
      ? '<div style="padding:10px 12px;background:#e8f5e9;border-radius:6px;font-size:13px">剪辑师 <b>'+htm(editorName)+'</b> 负责：第 '+eps.map(htm).join('、')+' 集</div>'
      : '<div style="padding:10px 12px;background:#fff3cd;border-radius:6px;font-size:13px">未找到剪辑师 <b>'+htm(editorName)+'</b> 的分集记录</div>';
    return;
  }

  if(!n || isNaN(parseInt(n))){
    box.innerHTML = '<div style="color:#c5221f;font-size:12px">请输入有效的集号</div>';
    return;
  }
  var key = String(parseInt(n));
  var editor = plan[key];
  if(editor){
    box.innerHTML = '<div style="padding:12px;background:#e8f5e9;border-radius:6px;font-size:14px">第 <b>'+key+'</b> 集 → 剪辑师 <b style="color:#1d4ed8;font-size:15px">'+htm(editor)+'</b></div>';
  } else {
    box.innerHTML = '<div style="padding:12px;background:#fff3cd;border-radius:6px;font-size:13px">⚠️ 未找到第 <b>'+key+'</b> 集的剪辑师登记（可能未分配或该集无数据）</div>';
  }
}



// 优先级配置
var TODO_PRIORITY = {
  '2': {label:'高', cls:'priority-h'},
  '1': {label:'中', cls:'priority-m'},
  '0': {label:'低', cls:'priority-l'}
};

// 关闭所有已打开的待办模态框
function _ctCloseAll(){
  if(_ctModal){ _ctModal.remove(); _ctModal = null; }
}

// 打开项目待办居中模态框
var _ctModal = null;
function cardToggleTodo(name){
  try{
    if(_ctModal){ _ctModal.remove(); _ctModal = null; }
    const ov = document.createElement('div');
    ov.className = 'todo-modal-overlay';
    ov.id = 'todo-modal-overlay';
    ov.innerHTML = `
      <div class="todo-modal">
        <div class="todo-modal-head">
          <h3>📌 项目待办</h3>
          <span class="todo-modal-close" title="关闭" onclick="closeTodoModal()">✕</span>
        </div>
        <div class="todo-modal-body" id="todoModalBody">
          <div style="text-align:center;padding:32px 0;color:var(--text-sec)">⏳ 加载中...</div>
        </div>
        <div class="todo-form">
          <div class="todo-form-row">
            <input type="text" id="todoAddText" placeholder="添加待办..." onkeydown="if(event.key==='Enter')todoAdd('${jsq(name)}')">
          </div>
          <div class="todo-form-row">
            <select id="todoAddPriority" title="优先级">
              <option value="0">低优先级</option>
              <option value="1" selected>中优先级</option>
              <option value="2">高优先级</option>
            </select>
            <input type="date" id="todoAddDue" title="截止日期">
            <input type="text" id="todoAddAssignee" placeholder="负责人（可选）" style="min-width:110px;flex:1">
            <button class="btn-add" onclick="todoAdd('${jsq(name)}')">＋ 添加</button>
          </div>
        </div>
      </div>`;
    ov.addEventListener('mousedown', function(e){ if(e.target === ov) closeTodoModal(); });
    document.addEventListener('keydown', function _esc(e){
      if(e.key === 'Escape') closeTodoModal();
      document.removeEventListener('keydown', _esc);
    });
    document.body.appendChild(ov);
    _ctModal = ov;
    todoLoad(name);
    // 更新触发按钮计数（如果卡片已渲染）
    const trig = document.getElementById('ctodo-trigger-' + WB.projectKey(name));
    if(trig){ const cnt = trig.querySelector('.ctodo-count'); if(cnt) cnt.textContent = '…'; }
  }catch(err){
    console.error('[cardToggleTodo]', err);
    // 兜底：即使某一步出错也要让弹窗能打开，并把错误显示在内容区
    const body = document.getElementById('todoModalBody');
    if(body){
      body.innerHTML = '<div style="text-align:center;padding:32px;color:var(--red)">待办加载失败: '+htm(String(err&&err.message||err))+'</div>';
    }
  }
}

function closeTodoModal(){
  _ctCloseAll();
}

// 渲染单条待办 → HTML
function _todoItemHTML(name, t){
  const pr = TODO_PRIORITY[t.priority] || null;
  const prHtml = pr ? `<span class="todo-tag ${pr.cls}">${pr.label}优先</span>` : '';
  let dueHtml = '';
  if(t.due_date){
    const dd = String(t.due_date).slice(0,10);
    const today = new Date().toISOString().slice(0,10);
    const overdue = !t.done && dd < today;
    const soon = !t.done && !overdue && dd <= new Date(Date.now()+3*864e5).toISOString().slice(0,10);
    dueHtml = `<span class="todo-tag ${overdue?'due-overdue':(soon?'due-soon':'')}">📅 ${dd}${overdue?' ⚠️':''}</span>`;
  }
  const assigneeHtml = t.assignee ? `<span class="todo-tag assignee">👤 ${htm(t.assignee)}</span>` : '';
  const statusHtml = t.status && t.status !== 'todo' ? `<span class="todo-tag status">${htm(t.status)}</span>` : '';
  return `
    <div class="todo-item ${t.done?'done':''}" data-id="${t.id}">
      <div class="todo-check" title="切换完成" onclick="todoToggle('${jsq(name)}',${t.id},${t.done?0:1})">${t.done?'✓':''}</div>
      <div class="todo-main">
        <div class="todo-text">${htm(t.text)}</div>
        <div class="todo-meta">${prHtml}${dueHtml}${assigneeHtml}${statusHtml}</div>
      </div>
      <button class="todo-del" title="删除" onclick="todoDel('${jsq(name)}',${t.id})">🗑</button>
    </div>`;
}

// 加载并渲染待办列表
async function todoLoad(name){
  const body = document.getElementById('todoModalBody');
  if(!body) return;
  try{
    const d = await api('GET', `/api/project/${encodeURIComponent(name)}/todos`);
    const todos = (d && d.todos) || [];
    const doneCnt = todos.filter(t=>t.done).length;
    const total = todos.length;
    // 更新卡片触发按钮计数
    const trig = document.getElementById('ctodo-trigger-' + WB.projectKey(name));
    if(trig){ const cnt = trig.querySelector('.ctodo-count'); if(cnt) cnt.textContent = total ? `(${doneCnt}/${total})` : ''; }
    const pct = total ? Math.round(doneCnt/total*100) : 0;
    const listHtml = todos.length
      ? todos.map(t=>_todoItemHTML(name,t)).join('')
      : `<div class="todo-empty"><div class="e-ico">🗒️</div>暂无待办<br><span style="font-size:12px;color:var(--text-sec)">在下方输入框添加第一条待办</span></div>`;
    body.innerHTML = `
      <div class="todo-modal-summary">
        <div class="todo-sum-item"><div class="v">${total}</div><div class="l">全部</div></div>
        <div class="todo-sum-item"><div class="v" style="color:var(--green)">${doneCnt}</div><div class="l">已完成</div></div>
        <div class="todo-sum-item"><div class="v" style="color:var(--orange)">${total-doneCnt}</div><div class="l">进行中</div></div>
        <div class="todo-sum-item"><div class="v" style="color:var(--blue)">${pct}%</div><div class="l">完成率</div></div>
      </div>
      <div id="todoList">${listHtml}</div>`;
  }catch(e){
    body.innerHTML = '<div style="text-align:center;padding:32px;color:var(--red)">加载失败: '+htm(e.message)+'</div>';
  }
}

// 添加待办（支持优先级/截止日/负责人）
async function todoAdd(name){
  const inp = document.getElementById('todoAddText');
  const text = inp ? inp.value.trim() : '';
  if(!text){ toast('请输入待办内容','warning'); return; }
  const priority = parseInt(document.getElementById('todoAddPriority')?.value || '0', 10);
  const due_date = document.getElementById('todoAddDue')?.value || '';
  const assignee = (document.getElementById('todoAddAssignee')?.value || '').trim();
  try{
    const d = await api('POST', `/api/project/${encodeURIComponent(name)}/todos`, {
      text: text, priority: priority, due_date: due_date, assignee: assignee
    });
    if(d && d.ok){
      if(inp) inp.value='';
      if(document.getElementById('todoAddDue')) document.getElementById('todoAddDue').value='';
      if(document.getElementById('todoAddAssignee')) document.getElementById('todoAddAssignee').value='';
      todoLoad(name);
      toast('已添加待办','success');
    } else toast((d&&d.message)||'添加失败','error');
  }catch(e){ toast('添加失败: '+e.message,'error'); }
}

// 切换完成状态
async function todoToggle(name, id, done){
  try{
    await api('PUT', `/api/project/${encodeURIComponent(name)}/todos/${id}`, { done: !!done });
    todoLoad(name);
  }catch(e){ toast('更新失败: '+e.message,'error'); }
}
// 删除待办
async function todoDel(name, id){
  try{
    await api('DELETE', `/api/project/${encodeURIComponent(name)}/todos/${id}`);
    todoLoad(name);
  }catch(e){ toast('删除失败: '+e.message,'error'); }
}

function hasProjectActivity(p){
  const delivery=String(p.delivery_status||'').trim();
  return !['','待同步'].includes(String(p.custom_status||'').trim()) || !!(delivery && delivery!=='pending') || Number(p.total_episodes)>0;
}

function updateMonthFilter(){
  const months=[...new Set(projects.filter(hasProjectActivity).map(p=>p.project_month).filter(Boolean))].sort().reverse();
  const sel=$('filterMonth');
  if(!sel)return;
  const cur=sel.value;
  if(cur && !months.includes(cur))months.push(cur);
  sel.innerHTML='<option value="">全部月份</option>'+months.map(m=>`<option>${m}</option>`).join('');
  if(cur){const opts=Array.from(sel.options);for(const o of opts){if(o.value===cur){sel.value=cur;break}}}
}

// 清除所有筛选条件
function clearAllFilters(){
  try{
    if($('globalSearch'))$('globalSearch').value='';
    if($('filterDept'))$('filterDept').value='';
    if($('filterStatus'))$('filterStatus').value='';
    if($('filterMonth'))$('filterMonth').value='';
    renderDashboard();
    toast('已清除全部筛选', 'info');
  }catch(e){}
}

function updateDepartmentFilter(){
  const depts=[...new Set(projects.map(p=>p.department).filter(Boolean))];
  const sel=$('filterDept');
  if(!sel)return;
  const cur=sel.value;
  sel.innerHTML='<option value="">全部部门</option>'+depts.sort().map(d=>`<option>${d}</option>`).join('');
  if(cur){const opts=Array.from(sel.options);for(const o of opts){if(o.value===cur){sel.value=cur;break}}}
}

// ==== 首屏骨架屏（加载中显示整页框架轮廓 + 扫光动画）====
// 工作台冷启动时 /api/projects 要扫盘，先出完整骨架不让界面空白或只转 spinner。
// 覆盖统计卡片行、阶段筛选、已展开的图表、筛选栏和项目分区，加载完一次性揭开显示真实数据。

function _skProjectBlocks(blocks, perBlock){
  let h = '';
  for(let b=0;b<blocks;b++){
    h += '<div class="sk-block">'
       +   '<div class="sk-progress"></div>'
       +   '<div class="sk-head">'
       +     '<div class="sk-bar sk-title"></div>'
       +     '<div class="sk-bar sk-badge"></div>'
       +   '</div>'
       +   '<div class="sk-grid">';
    for(let i=0;i<perBlock;i++){
      h += '<div class="sk-card">'
         +   '<div class="sk-bar sk-l1"></div>'
         +   '<div class="sk-bar sk-l2"></div>'
         +   '<div class="sk-chips">'
         +     '<div class="sk-bar sk-chip"></div>'
         +     '<div class="sk-bar sk-chip"></div>'
         +     '<div class="sk-bar sk-chip"></div>'
         +   '</div>'
         +   '<div class="sk-bar sk-line"></div>'
         +   '<div class="sk-bar sk-line short"></div>'
         +   '<div class="sk-btns">'
         +     '<div class="sk-bar sk-btn"></div>'
         +     '<div class="sk-bar sk-btn"></div>'
         +     '<div class="sk-bar sk-btn"></div>'
         +   '</div>'
         + '</div>';
    }
    h += '</div></div>';
  }
  return h;
}

function showProjectsSkeleton(){
  const sk = $('dashSkeleton');
  if(!sk){
    // 没有遮罩容器时回退：至少给项目区填骨架
    const container = $('projectGrid');
    if(container) container.innerHTML = '<div class="sk-wrap">' + _skProjectBlocks(1, 8) + '</div>';
    window._skeletonShown = true;
    return;
  }
  if(sk.classList.contains('on')) return;   // 避免重复重建

  let h = '';
  // 1) 统计卡片行
  h += '<div class="dash-sk-stats">';
  for(let i=0;i<5;i++){
    h += '<div class="dash-sk-stat">'
       +   '<div class="sk-bar sk-ico"></div>'
       +   '<div><div class="sk-bar sk-num"></div><div class="sk-bar sk-tag"></div></div>'
       + '</div>';
  }
  h += '</div>';
  // 2) 和看板一致，默认只展示阶段筛选。图表展开时才保留图表高度。
  h += '<div class="dash-sk-flow">' + '<i class="sk-stage sk-bar"></i>'.repeat(8)
    + '<i class="sk-chart-switch sk-bar"></i></div>';
  if($('overviewCharts')?.hidden===false){
    h += '<div class="dash-sk-charts">';
    for(let i=0;i<2;i++){
      h += '<div class="dash-sk-chart">'
         +   '<div class="sk-bar sk-line" style="width:34%"></div>'
         +   '<div class="sk-bar dash-sk-area"></div>'
         + '</div>';
    }
    h += '</div>';
  }
  // 3) 筛选栏
  h += '<div class="dash-sk-filter">';
  for(let i=0;i<4;i++){
    h += '<div class="sk-bar sk-select"></div>';
  }
  h += '</div>';
  // 4) 项目分区块
  h += '<div class="sk-wrap">' + _skProjectBlocks(1, 8) + '</div>';

  sk.innerHTML = h;
  sk.classList.add('on');
  window._skeletonShown = true;
  window._skShownAt = Date.now();
}

// 真正移除遮罩
function _doHideSkeleton(){
  const sk = $('dashSkeleton');
  if(sk){
    sk.classList.remove('on');
    sk.innerHTML = '';
  }
  // 兼容旧逻辑：项目区里可能直接填过骨架
  const container = $('projectGrid');
  if(container){
    const old = container.querySelector('.sk-wrap');
    if(old) old.remove();
  }
  window._skeletonShown = false;
}

function hideProjectsSkeleton(){
  // 清除尚未触发的延迟定时器（快速加载时骨架屏根本没出现，也不该闪一下）
  if(window._skTimer){
    clearTimeout(window._skTimer);
    window._skTimer = null;
  }
  if(!window._skeletonShown) return;

  // 保持一个最短展示时长：扫光动画需要时间跑完一程，否则一闪而过看不见效果
  const MIN_SHOW = document.documentElement.dataset.wbMotion==='quiet'?0:420;
  const shown = window._skShownAt || 0;
  const elapsed = shown ? (Date.now() - shown) : MIN_SHOW;
  if(elapsed < MIN_SHOW){
    setTimeout(_doHideSkeleton, MIN_SHOW - elapsed);
    return;
  }
  _doHideSkeleton();
}

const sectionState = new Map(), sectionLimits = new Map();
function renderDashboard(filtersOnly){
  activeStatusPicker?.close();
  if(filtersOnly!==true){
    updateMonthFilter();
    updateDepartmentFilter();
    renderStats();
  }
  const container=$('projectGrid');
  if(!container)return;
  activeCardScope?.close();
  const opened=new Set([...container.querySelectorAll('.card-episodes-panel.open')].map(n=>panelKey(n)));
  function panelKey(node){
    return node.closest('[data-section-key]').dataset.sectionKey+'|'+node.id;
  }
  const expanded=[...container.querySelectorAll('.ep-fold-btn')].filter(b=>b.textContent.includes('收起')).map(panelKey);
  const checked=[...container.querySelectorAll('.bulk-card-chk:checked')].map(n=>n.dataset.pname);

  // 总筛选（搜索框的关键词对所有 section 生效）
  const q=($('globalSearch')?.value||'').toLowerCase().trim();
  const fd=$('filterDept')?.value||'';
  const fs=$('filterStatus')?.value||'';
  const fm=$('filterMonth')?.value||'';
  const sortKey=$('sortBy')?.value||'custom_status';
  const sortOrder=$('sortOrder')?.value||'asc';

  function matchesContext(p){
    return (!q||p.name.toLowerCase().includes(q)) && (!fd||p.department===fd) && (!fm||p.project_month===fm);
  }
  WB.flow.queue(projects.filter(matchesContext),fs);
  const seenProjects=new Set();
  function matchProject(p){
    if(!matchesContext(p))return false;
    if(fs==='@active' && (!p.custom_status||['待同步','已完成'].includes(p.custom_status)))return false;
    if(fs==='@left' && p.custom_status==='已完成')return false;
    if(fs.startsWith('@') && !hasProjectActivity(p))return false;
    if(fs.startsWith('@') && !['@qa','@fix'].includes(fs))return true;
    return WB.flow.matches(p,fs);
  }
  function sortList(list){
    return [...list].sort((a,b)=>{
      let va=a[sortKey]||'',vb=b[sortKey]||'';
      // 按状态排序：用工作流步数而非字符串
      if(sortKey==='custom_status'){
        const sa=WB.flow.rank(a),sb=WB.flow.rank(b);
        if(sa!==sb)return sortOrder==='asc'?sa-sb:sb-sa;
        return 0;
      }
      // 按交付状态排序：delivered 在后面
      if(sortKey==='delivery_status'){
        const order={pending:0,partial:1,delivered:2,done:3};
        let oa=order[String(va).toLowerCase()]??9,ob=order[String(vb).toLowerCase()]??9;
        if(oa!==ob)return sortOrder==='asc'?oa-ob:ob-oa;
        return 0;
      }
      // 按部门排序：组内NAS优先
      if(sortKey==='department'){
        const priority={'组内NAS':0};
        let pa=priority[va]??9,pb=priority[vb]??9;
        if(pa!==pb)return sortOrder==='asc'?pa-pb:pb-pa;
        va=String(va).toLowerCase();vb=String(vb).toLowerCase();
        return sortOrder==='asc'?(va<vb?-1:va>vb?1:0):(vb<va?-1:vb>va?1:0);
      }
      // 默认字符串比较
      if(typeof va==='string'){va=va.toLowerCase();vb=String(vb||'').toLowerCase();}
      if(va<vb)return sortOrder==='asc'?-1:1;
      if(va>vb)return sortOrder==='asc'?1:-1;
      return 0;
    });
  }

  // ===== 懒加载：默认只渲染组内NAS进行中的完整卡片，其他分页 =====
  const _LAZY_BATCH = 20;      // 非活跃 section 每批渲染的卡片数
  const filtered=!!(q||fd||fs||fm);

  let totalShown=0, locatedOnce=false;
  const sectionHTML=allSections.map(sec=>{
    let projs=(sec.projects||[]).filter(matchProject);
    projs=sortList(projs);
    if(projs.length===0)return '';

    if(filtered){
      projs=projs.filter(p=>!seenProjects.has(p.name) && seenProjects.add(p.name));
      if(!projs.length)return '';
    }
    const key=(filtered?'filtered:':'base:')+sec.key;
    const target=window._locateName || window._lastStatusChanged;
    const where=target && !locatedOnce ? projs.findIndex(p=>p.name===target) : -1;
    if(where>=0)locatedOnce=true;
    const closed=where<0 && (sectionState.get(key) ?? (!filtered && sec.collapsed));
    const collapsed=closed?'section-collapsed':'';
    const arrow=closed?'▶':'▼';
    totalShown+=projs.length;

    // 组内NAS section 高亮（本部门进行中，最常看）
    const isGroupActive = sec.key === 'group_active';
    const sectionHeaderStyle = isGroupActive
      ? 'background:linear-gradient(135deg,#f0f7ff,#e3eefb);'
      : '';
    const titlePrefix = isGroupActive ? '🎯 ' : (sec.type==='completed' ? '✅ ' : '');

    const sectionIcon=isGroupActive?'server':sec.type==='completed'?'done':'folder';
    const [symbol]=String(sec.name||'').match(/^(?:🟢|✅|🏢|📁|📂)\s*/u)||[''];
    const sectionText=String(sec.name||'').slice(symbol.length);

    const limit=sectionLimits.get(sec.key) || (isGroupActive ? 36 : _LAZY_BATCH);
    if(where>=limit){
      const [located]=projs.splice(where,1);
      projs.unshift(located);
    }
    const renderCount=closed?0:Math.min(projs.length,limit);
    const rendered = projs.slice(0, renderCount);
    const hasMore = !closed && projs.length > renderCount;

    // 只给组内NAS section 加批量刷新按钮
    const batchRefreshBtn = (sec.key === 'group_active' && projs.length > 0)
      ? `<button class="btn btn-sm section-refresh-btn"
                 onclick="event.stopPropagation(); batchRefreshSection('${sec.key}', this)"
                 title="批量扫描目录，刷新本组所有项目的输出进度"><span class="wb-home-label"><span class="wb-sun" aria-hidden="true">🔄 </span><svg class="wb-icon" aria-hidden="true"><use href="#wb-ic-refresh"/></svg><span class="section-refresh-label">一键刷新进度</span></span></button>`
      : '';
    const moreBtn = hasMore
      ? `<div style="text-align:center;padding:12px"><button class="btn btn-sm" onclick="expandSectionLazy('${sec.key}', this)">加载更多 · 还剩 ${projs.length - renderCount} 个项目</button></div>`
      : '';
    return `
    <div class="section-block ${collapsed}" data-section-key="${sec.key}" data-filtered="${filtered}">
      <div class="section-header" onclick="toggleSection('${sec.key}')" style="${sectionHeaderStyle}">
        <span class="section-arrow">${arrow}</span>
        <span class="section-title"><span class="wb-sun" aria-hidden="true">${titlePrefix}${WB.escHtml(symbol)}</span>${WB.icon(sectionIcon)}${WB.escHtml(sectionText)}</span>
        ${batchRefreshBtn}
        <span class="section-count">${projs.length} 个项目${hasMore?' (首次显示 '+renderCount+')':''}</span>
      </div>
      <div class="section-body" data-section-full="false">
        <div class="grid">
          ${rendered.map(projectCardHTML).join('')}
        </div>
        ${moreBtn}
      </div>
    </div>`;
  }).join('');

  window.expandSectionLazy=function(key,btn){
    const amount=btn.closest('.section-body').querySelectorAll('.card').length;
    sectionLimits.set(key,amount+36);
    renderDashboard(true);
  };

  const fc=$('filterCount');
  if(fc){
    fc.textContent=filtered ? `匹配 ${totalShown} 个项目` : `项目库 ${projects.length} 个`;
  }

  // 清除筛选按钮：有激活筛选时显示
  const clearBtn=$('clearFilterBtn');
  if(clearBtn){
    const hasFilter = q || fd || fs || fm;
    clearBtn.style.display = hasFilter ? 'inline-block' : 'none';
  }

  // 批量栏
  const bulkBar = $('bulkBar');
  if(window._bulkMode){
    if(!bulkBar){
      const bar = document.createElement("div");
      bar.id = "bulkBar";
      bar.style.cssText = "position:sticky;top:0;z-index:50;background:#007aff;color:#fff;padding:10px 16px;border-radius:8px;margin:12px 0;display:flex;align-items:center;gap:12px;box-shadow:0 2px 10px rgba(0,0,0,.15)";
      bar.innerHTML = `<span>已选 <b id="bulkCount">0</b> 个项目</span>
        <button class="btn btn-sm" style="background:#fff;color:#007aff" onclick="bulkSetMonth()">📅 批量改月份</button>
        <button class="btn btn-sm" style="background:#fff;color:#007aff" onclick="bulkSetStatus()">🏷️ 批量改状态</button>
        <button class="btn btn-sm" style="background:#fff;color:#007aff" onclick="bulkSetDeliveredDate()">🗓 批量交付日期</button>
        <button class="btn btn-sm" style="background:#fff;color:#007aff" onclick="bulkExport()">📥 批量导出</button>
        <button class="btn btn-sm" style="background:#fff;color:#007aff" onclick="bulkClear()">全部取消</button>
        <button class="btn btn-sm" style="background:rgba(255,255,255,.25);color:#fff" onclick="toggleBulkMode()">✕ 退出批量</button>`;
      container.parentElement.insertBefore(bar, container);
    }
  } else {
    if(bulkBar) bulkBar.remove();
  }

  if(totalShown===0){
    container.innerHTML=`<div class="empty-state"><div>📭 没有匹配的项目</div></div>`;
  }else{
    container.innerHTML=sectionHTML;
    if(opened.size)for(const panel of container.querySelectorAll('.card-episodes-panel')){
      if(opened.has(panelKey(panel)))panel.closest('.card').querySelector('.card-fenji-btn')?.click();
    }
    if(expanded.length)for(const btn of container.querySelectorAll('.ep-fold-btn')){
      if(expanded.includes(panelKey(btn)))btn.click();
    }
    if(window._bulkMode){
      const names=new Set(checked);
      for(const box of container.querySelectorAll('.bulk-card-chk')) box.checked=names.has(box.dataset.pname);
      updateBulkBar();
    }
    if(typeof observeEpisodeCards==='function')observeEpisodeCards();
  }


  // 状态变更后重排：若存在"刚修改状态的项目"，渲染完成后定位并高亮它（无需手动寻找）
  if(window._lastStatusChanged){
    var _name = window._lastStatusChanged;
    window._lastStatusChanged = null;   // 只高亮一次
    setTimeout(function(){ highlightProject(_name); }, 120);
  }
}

// 轻量定位 + 高亮项目卡片（状态变更后重排用；复用 jumpToProject 的 search-highlight 动画）
function highlightProject(name){
  var cards = document.querySelectorAll('.card');
  var target = null;
  for(var i=0;i<cards.length;i++){
    var tn = cards[i].querySelector('.card-title-name');
    if(tn && (tn.getAttribute('title') === name || tn.textContent === name)){ target = cards[i]; break; }
  }
  if(!target) return;
  // 滚动到卡片
  target.scrollIntoView({ behavior: 'smooth', block: 'center' });
  // 高亮动画（复用搜索定位动画）
  target.classList.add('search-highlight');
  document.querySelectorAll('.card.search-highlight').forEach(function(c){ if(c!==target) c.classList.remove('search-highlight'); });
  setTimeout(function(){ target.classList.remove('search-highlight'); }, 3000);
}

function toggleBulkMode(){
  window._bulkMode = !window._bulkMode;
  toast((window._bulkMode?'✅ 进入':'退出') + ' 批量选择模式' + (window._bulkMode?' — 每张卡片左上角出现 checkbox':'') , 'info');
  renderDashboard();
}
function updateBulkBar(){
  const lbl = document.getElementById('bulkCount');
  if(lbl) lbl.textContent = getBulkSelected().length;
}
function getBulkSelected(){
  return [...new Set(Array.from(document.querySelectorAll('.bulk-card-chk:checked'), c=>c.dataset.pname))];
}
function bulkClear(){
  document.querySelectorAll('.bulk-card-chk').forEach(c => c.checked = false);
  updateBulkBar();
}
async function bulkSetMonth(){
  const names = getBulkSelected();
  if(!names.length){ toast('请先选择项目','warning'); return; }
  const now = new Date();
  const months = [];
  for(let y=now.getFullYear()-1; y<=now.getFullYear()+1; y++){
    for(let m=1; m<=12; m++){
      months.push(y + '-' + String(m).padStart(2,'0'));
    }
  }
  const html = `<div class="modal-overlay active" onclick="if(event.target===this)this.remove()">
    <div class="modal" style="width:320px">
      <div class="modal-head">📅 批量设置月份 (${names.length} 个项目)</div>
      <div style="padding:15px">
        <select id="bulkMonth" style="width:100%;padding:8px">
          <option value="pick" disabled selected>选择月份</option><option value="">清空月份（不统计）</option>
          ${months.map(m=>`<option>${m}</option>`).join('')}
        </select>
      </div>
      <div class="modal-foot">
        <button class="btn" onclick="this.closest('.modal-overlay').remove()">取消</button>
        <button class="btn btn-primary" onclick="_bulkSetMonthGo('${jsq(names.join('||'))}')">确定</button>
      </div>
    </div></div>`;
  document.body.insertAdjacentHTML('beforeend', html);
}
async function _bulkSetMonthGo(namesStr){
  const names = namesStr.split('||').filter(Boolean);
  const month = document.getElementById('bulkMonth').value;
  if(month==='pick')return toast('请选择月份','warning');
  document.getElementById('bulkMonth').closest('.modal-overlay').remove();
  try{
    const r = await api('POST','/api/bulk/update_month', {names, month});
    if(typeof loadNotifications==='function') loadNotifications();
    const issue=r.warnings?.length ? '。请核对 '+r.warnings.join('，') : '';
    toast('已更新 '+r.updated+'/'+names.length+' 个项目'+issue,issue || r.updated!==names.length?'warning':'success');
    await loadProjects();
  }catch(e){ toast('❌ 批量设置失败: '+e.message,'error'); }
}
async function bulkSetStatus(){
  const names = getBulkSelected();
  if(!names.length){ toast('请先选择项目','warning'); return; }
  const STATUS_OPTS = ['分集中','剪辑中','审核中','修改中','交付中','待质检','质检中','已完成','已交付'];
  const html = `<div class="modal-overlay active" onclick="if(event.target===this)this.remove()">
    <div class="modal" style="width:320px">
      <div class="modal-head">🏷️ 批量设置状态 (${names.length} 个项目)</div>
      <div style="padding:15px">
        <select id="bulkStatus" style="width:100%;padding:8px">
          <option value="" selected disabled>选择状态</option>${STATUS_OPTS.map(s=>`<option>${s}</option>`).join('')}
        </select>
      </div>
      <div class="modal-foot">
        <button class="btn" onclick="this.closest('.modal-overlay').remove()">取消</button>
        <button class="btn btn-primary" onclick="_bulkSetStatusGo('${jsq(names.join('||'))}')">确定</button>
      </div>
    </div></div>`;
  document.body.insertAdjacentHTML('beforeend', html);
}
async function _bulkSetStatusGo(namesStr){
  const names = namesStr.split('||').filter(Boolean);
  const status = document.getElementById('bulkStatus').value;
  if(!status)return toast('请选择状态','warning');
  if(status==='修改中'&&!confirm('将 '+names.length+' 个项目设为修改中，并在各项目创建当天的修改文件夹。确认继续？'))return;
  document.getElementById('bulkStatus').closest('.modal-overlay').remove();
  try{
    const r = await api('POST','/api/bulk/update_status', {names, custom_status: status});
    const issue=r.warnings?.length ? '。请核对 '+r.warnings.join('，') : '';
    toast('已更新 '+r.updated+'/'+names.length+' 个项目'+issue,issue || r.updated!==names.length?'warning':'success');
    await loadProjects();
  }catch(e){ toast('❌ 批量设置失败: '+e.message,'error'); }
}

async function bulkSetDeliveredDate(){
  const names = getBulkSelected();
  if(!names.length){ toast('请先选择项目','warning'); return; }
  const today = new Date().toISOString().slice(0,10);
  const html = `<div class="modal-overlay active" onclick="if(event.target===this)this.remove()">
    <div class="modal" style="width:320px">
      <div class="modal-head">🗓 批量设置交付日期 (${names.length} 个项目)</div>
      <div style="padding:15px;display:flex;flex-direction:column;gap:8px">
        <input type="date" id="bulkDD" value="${today}" style="padding:8px;border:1px solid #d1d5db;border-radius:8px;font-size:14px">
        <label style="font-size:12px;color:#666;display:flex;align-items:center;gap:4px"><input type="checkbox" id="bulkDDClear"> 清除交付日期</label>
      </div>
      <div class="modal-foot">
        <button class="btn" onclick="this.closest('.modal-overlay').remove()">取消</button>
        <button class="btn btn-primary" onclick="_bulkDDGo('${jsq(names.join('||'))}')">确定</button>
      </div>
    </div></div>`;
  document.body.insertAdjacentHTML('beforeend', html);
  // 勾选清除时禁用日期输入
  const clearChk = document.getElementById('bulkDDClear');
  clearChk.addEventListener('change', function(){
    document.getElementById('bulkDD').disabled = this.checked;
  });
}
async function _bulkDDGo(namesStr){
  const names = namesStr.split('||').filter(Boolean);
  const clear = document.getElementById('bulkDDClear').checked;
  const date = clear ? '' : document.getElementById('bulkDD').value;
  document.getElementById('bulkDD').closest('.modal-overlay').remove();
  try{
    const r = await api('POST','/api/bulk/update_delivered_date', {names, date});
    toast('✅ 已更新 '+r.updated+' 个项目的交付日期','success');
    if(typeof loadInsightsCalendar==='function') loadInsightsCalendar();
  }catch(e){ toast('❌ 批量设置失败: '+e.message,'error'); }
}
function bulkExport(){
  const names = getBulkSelected();
  if(!names.length){ toast('请先选择项目','warning'); return; }
  // 用 fetch 直接下载后端生成的 CSV（带鉴权 body）
  const key = window.__API_KEY__ || '';
  fetch('/api/bulk/export', {
    method:'POST',
    headers:{'Content-Type':'application/json', ...(key?{'X-API-KEY':key}:{})},
    body: JSON.stringify({names: names})
  }).then(function(res){ return res.text(); }).then(function(text){
    const blob = new Blob([text], {type:'text/csv;charset=utf-8'});
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = '项目档案-批量-' + new Date().toISOString().slice(0,10) + '.csv';
    document.body.appendChild(a); a.click();
    setTimeout(function(){ URL.revokeObjectURL(a.href); a.remove(); }, 200);
    toast('✅ 已导出 '+names.length+' 个项目','success');
  }).catch(function(e){ toast('导出失败: '+e.message,'error'); });
}

function toggleSection(key){
  const block=document.querySelector(`[data-section-key="${key}"]`);
  if(!block)return;
  const willClose=!block.classList.contains('section-collapsed');
  sectionState.set((block.dataset.filtered==='true'?'filtered:':'base:')+key,willClose);
  if(!willClose&&!block.querySelector('.card')){renderDashboard(true);return;}
  block.classList.toggle('section-collapsed');
  const arrow=block.querySelector('.section-arrow');
  if(arrow)arrow.textContent=block.classList.contains('section-collapsed')?'▶':'▼';
}
