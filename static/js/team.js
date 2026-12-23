// Config + Team 管理

// ===== NAS 路径列表管理 =====
async function loadNasPaths(){
  try{
    const d = await api('GET', '/api/config/paths');
    if(!d || !d.ok) return;
    // 组内路径
    const gr = document.getElementById('cfgGroupRoot');
    // 组盘输入以 /api/config 的快照为准，异步状态检查不能回填旧路径。
    if(gr && !settingsLoading && !settingsSnapshot && d.group_root) gr.value=d.group_root;
    const grStatus = document.getElementById('groupRootStatus');
    if(grStatus){
      const exists = await _pathExists(d.group_root);
      grStatus.innerHTML = d.group_root
        ? (exists ? '<span style="color:#2E7D32">✅ 路径可用</span>' : '<span style="color:#c5221f">⚠️ 路径不存在或不可访问</span>')
        : '';
    }
    // 制作部路径列表
    const list = document.getElementById('prodRootsList');
    if(list){
      const roots = d.production_roots || [];
      const labels = d.production_labels || {};
      const rootsCfg = d.production_roots_config || {};
      if(roots.length === 0){
        list.innerHTML = '<div style="color:#86868b;font-size:12px;padding:4px">暂无制作部路径</div>';
      } else {
        list.innerHTML = roots.map(function(path){
          const label = labels[path] || '';
          const safe = jsq(path);
          const rd = (rootsCfg[path] && rootsCfg[path].recursive_depth) || 0;
          const recBadge = rd > 0
            ? `<span style="font-size:11px;color:#2E7D32;background:#e8f5e9;padding:1px 6px;border-radius:4px" title="递归扫描子文件夹(深度${rd})">🔍递归${rd}</span>`
            : '';
          return `<div style="display:flex;align-items:center;gap:6px;background:#f8fafc;border:1px solid #e5e8ee;border-radius:6px;padding:6px 8px">
            <span style="flex:1;font-size:12px;font-family:monospace;word-break:break-all">${htm(path)}</span>
            ${label ? `<span style="font-size:11px;color:#666;background:#eef2ff;padding:1px 6px;border-radius:4px">${htm(label)}</span>` : ''}
            ${recBadge}
            <button class="btn btn-sm danger" onclick="delProdRoot('${safe}')" title="删除">✕</button>
          </div>`;
        }).join('');
      }
    }
  }catch(_){}
}
async function _pathExists(path){
  if(!path) return false;
  // 前端无法直接检测网络路径，用后端接口检测
  try{
    const d = await api('POST', '/api/config/path_check', { path: path });
    return !!(d && d.ok && d.exists);
  }catch(_){ return true; }
}
// ===== 已忽略项目（误删恢复）面板 =====
async function loadIgnoredProjects(){
  var box = document.getElementById('ignoredProjList');
  var status = document.getElementById('ignoredProjStatus');
  if(!box) return;
  box.innerHTML = '加载中...';
  try{
    var d = await api('GET', '/api/ignored_projects');
    if(!d || !d.ok){
      box.innerHTML = '<div style="color:var(--red)">加载失败: ' + htm((d && d.message) || '') + '</div>';
      return;
    }
    var items = d.items || [];
    if(!items.length){
      box.innerHTML = '<div style="color:var(--text-sec);padding:8px 0">✅ 没有已忽略的项目</div>';
      if(status) status.textContent = '';
      return;
    }
    var html = '<table style="width:100%;border-collapse:collapse;font-size:12px">'
      + '<thead><tr style="background:var(--bg);border-bottom:1px solid var(--border)">'
      + '<th style="text-align:left;padding:6px 8px;font-weight:600">项目名</th>'
      + '<th style="width:110px;padding:6px 8px;font-weight:600">状态 / NAS</th>'
      + '<th style="width:90px;padding:6px 8px;font-weight:600">操作</th>'
      + '</tr></thead><tbody>';
    for(var i=0;i<items.length;i++){
      var it = items[i];
      var onNas = it.on_nas === true;
      var badge = it.voided ? '<b style="color:var(--orange)">已作废 · 分集保留</b>' : onNas
        ? '<span class="tb-tag" style="background:var(--orange);color:#fff">是（可恢复）</span>'
        : '<span class="tb-tag" style="background:var(--bg);color:var(--text-sec)">否（已删除）</span>';
      html += '<tr style="border-bottom:1px solid var(--border)">'
        + '<td style="padding:6px 8px;word-break:break-all">' + htm(it.name) + '</td>'
        + '<td style="padding:6px 8px;text-align:center">' + badge + '</td>'
        + '<td style="padding:6px 8px;text-align:center">'
        + '<button class="btn btn-sm btn-primary" onclick="unignoreProject(\'' + jsq(it.name) + '\')">恢复</button>'
        + '</td></tr>';
    }
    html += '</tbody></table>';
    box.innerHTML = html;
    if(status) status.textContent = '共 ' + items.length + ' 个已忽略项目';
  }catch(e){
    box.innerHTML = '<div style="color:var(--red)">加载失败: ' + htm(e.message||'') + '</div>';
  }
}

async function unignoreProject(name){
  if(!name) return;
  if(!confirm('将从忽略清单移除：\n\n' + name + '\n\n恢复后重新显示项目，作废项目的原分集也会重新计入绩效。继续吗？')) return;
  try{
    var d = await api('POST', '/api/project/' + encodeURIComponent(name) + '/unignore', {});
    if(d && d.ok){
      if(typeof toast === 'function') toast(d.message || '已恢复，刷新后可见', 'success');
      await loadIgnoredProjects();
      // 项目列表也刷新一下，让恢复的项目尽快出现
      try{ if(typeof loadProjects === 'function') await loadProjects(); }catch(_){}
    }else{
      if(typeof toast === 'function') toast('恢复失败: ' + ((d && d.message) || ''), 'error');
    }
  }catch(e){
    if(typeof toast === 'function') toast('恢复失败: ' + e.message, 'error');
  }
}

async function saveGroupRoot(){
  const input = document.getElementById('cfgGroupRoot');
  const path = (input.value||'').trim();
  if(!path){ toast('请输入组内NAS路径','warning'); return; }
  try{
    const d = await api('POST', '/api/config/paths', { type: 'group', path: path });
    toast(d.message || '已保存', d.ok ? 'success' : 'error');
    if(d.ok){ loadNasPaths(); loadConfig(); }
  }catch(e){ toast('保存失败: '+e.message,'error'); }
}
async function addProdRoot(){
  const input = document.getElementById('newProdRoot');
  const labelInput = document.getElementById('newProdLabel');
  const recCheck = document.getElementById('newProdRecursive');
  const depthInput = document.getElementById('newProdDepth');
  const path = (input.value||'').trim();
  if(!path){ toast('请输入制作部路径','warning'); return; }
  const body = { type: 'production', path: path, label: (labelInput.value||'').trim() };
  // 递归扫描：勾选则传深度（默认3）；不勾选传0（只扫第一层）
  const recursive = recCheck && recCheck.checked;
  body.recursive_depth = recursive ? parseInt((depthInput&&depthInput.value)||'3', 10) : 0;
  try{
    const d = await api('POST', '/api/config/paths', body);
    toast(d.message || '已添加', d.ok ? 'success' : 'error');
    if(d.ok){ input.value=''; labelInput.value=''; if(recCheck) recCheck.checked=false; loadNasPaths(); loadConfig(); }
  }catch(e){ toast('添加失败: '+e.message,'error'); }
}
async function delProdRoot(path){
  if(!confirm('删除制作部路径 ' + path + '？')) return;
  try{
    const d = await api('DELETE', '/api/config/paths', { type: 'production', path: path });
    toast(d.message || '已删除', d.ok ? 'success' : 'error');
    if(d.ok){ loadNasPaths(); loadConfig(); }
  }catch(e){ toast('删除失败: '+e.message,'error'); }
}
// 快捷键显示格式化：'ctrl+alt+z' → 'Ctrl+Alt+Z'
function _fmtShortcut(s){
  if(!s) return '';
  return String(s).toLowerCase().split('+').map(function(p){
    p = p.trim();
    if(p==='ctrl') return 'Ctrl';
    if(p==='control') return 'Ctrl';
    if(p==='alt') return 'Alt';
    if(p==='shift') return 'Shift';
    if(p==='meta') return 'Win';
    if(p==='space') return 'Space';
    return p.toUpperCase();
  }).join('+');
}
// 当前录制状态
var _keyRecording = null;  // 'global' | 'page' | 'wakeup'

function startKeyRecord(type){
  if(_keyRecording){
    toast('请先完成当前录制', 'warning');
    return;
  }
  _keyRecording = type;
  var inputId = type === 'global' ? 'cfgGlobalSearchShortcut'
    : type === 'wakeup' ? 'cfgWakeupShortcut' : 'cfgSearchShortcut';
  var input = document.getElementById(inputId);
  if(input){
    input.value = '按下组合键...';
    input.style.color = '#0071e3';
    input.style.fontWeight = '600';
  }
  toast('🎹 按下你想要的组合键（如 Ctrl+Alt+Z）', 'info');

  // 一次性监听 keydown
  window._keyRecorder = function(e){
    e.preventDefault();
    e.stopPropagation();
    // Esc 取消录制
    if(e.key === 'Escape'){
      _cancelKeyRecord(type);
      return;
    }
    var mods = [];
    if(e.ctrlKey||e.metaKey) mods.push('ctrl');
    if(e.altKey) mods.push('alt');
    if(e.shiftKey) mods.push('shift');
    // 主键
    var key = (e.key||'').toLowerCase();
    if(key==='control'||key==='alt'||key==='shift'||key==='meta') return; // 只按修饰键不记录
    if(key===' ') key='space';
    // 数字键/字母键/功能键
    var valid = /^[a-z0-9]$/.test(key) || /^f\d{1,2}$/.test(key) || key==='space' || key==='enter' || key==='tab';
    if(!valid){
      toast('请使用字母/数字/功能键组合，Esc 取消', 'warning');
      return;
    }
    if(mods.length === 0){
      toast('请至少包含一个修饰键（Ctrl/Alt/Shift），Esc 取消', 'warning');
      return;
    }
    var shortcut = mods.concat([key]).join('+');
    _finishKeyRecord(type, shortcut);
  };
  window.addEventListener('keydown', window._keyRecorder);
}

// 结束录制并保存
function _finishKeyRecord(type, shortcut){
  if(window._keyRecorder){
    window.removeEventListener('keydown', window._keyRecorder);
    window._keyRecorder = null;
  }
  _keyRecording = null;
  _saveRecordedShortcut(type, shortcut);
}

// 取消录制（Esc 或超时）
function _cancelKeyRecord(type){
  if(window._keyRecorder){
    window.removeEventListener('keydown', window._keyRecorder);
    window._keyRecorder = null;
  }
  _keyRecording = null;
  var inputId = type === 'global' ? 'cfgGlobalSearchShortcut'
    : type === 'wakeup' ? 'cfgWakeupShortcut' : 'cfgSearchShortcut';
  var input = document.getElementById(inputId);
  if(input){
    input.value = '';
    input.style.color = '';
    input.style.fontWeight = '';
  }
  toast('已取消录制', 'info');
}

function _saveRecordedShortcut(type, shortcut){
  var inputId = type === 'global' ? 'cfgGlobalSearchShortcut'
    : type === 'wakeup' ? 'cfgWakeupShortcut' : 'cfgSearchShortcut';
  var input = document.getElementById(inputId);
  var settingKey = type === 'global' ? 'global_search_shortcut'
    : type === 'wakeup' ? 'wakeup_shortcut' : 'search_shortcut';
  var label = type === 'global' ? '全局搜索' : type === 'wakeup' ? '全局唤醒' : '页面内搜索';

  if(input){
    input.value = _fmtShortcut(shortcut);
    input.style.color = '';
    input.style.fontWeight = '';
  }

  // 保存到后端
  var body = {}; body[settingKey] = shortcut;
  api('PUT', '/api/settings', body).then(function(){
    // 更新前端生效的配置
    if(type === 'global'){
      // 页面内也支持全局搜索快捷键（作为补充）
    } else if(type === 'page'){
      window._shortcutConfig = window._shortcutConfig || {};
      window._shortcutConfig.search = shortcut;
    }
    toast('✅ ' + label + '快捷键已设置: ' + _fmtShortcut(shortcut) + (type==='page' ? '（已生效）' : '（重启软件生效）'),
      type==='page' ? 'success' : 'info');
  }).catch(function(){
    toast('保存失败', 'error');
  });
}

function clearKeyRecord(type){
  var inputId = type === 'global' ? 'cfgGlobalSearchShortcut'
    : type === 'wakeup' ? 'cfgWakeupShortcut'
    : type === 'fm' ? 'cfgFmShortcut' : 'cfgSearchShortcut';
  var settingKey = type === 'global' ? 'global_search_shortcut'
    : type === 'wakeup' ? 'wakeup_shortcut'
    : type === 'fm' ? 'fenmiaozhen_shortcut' : 'search_shortcut';
  var label = type === 'global' ? '全局搜索'
    : type === 'wakeup' ? '全局唤醒'
    : type === 'fm' ? '分秒帧窗口' : '页面内搜索';
  var input = document.getElementById(inputId);
  if(input) input.value = '';
  var body = {}; body[settingKey] = '';
  api('PUT', '/api/settings', body).then(function(){
    if(type === 'page'){
      window._shortcutConfig = window._shortcutConfig || {};
      window._shortcutConfig.search = '';
    }
    toast(label + '快捷键已恢复默认', 'info');
  }).catch(function(){});
}

let settingsSnapshot=null,settingsLoading=false,settingsSaving=false;
function settingsValues(){
  const cfg={
    group_root:$('cfgGroupRoot').value,qa_workers:Number($('cfgWorkers').value),
    ffmpeg_path:$('cfgFfmpeg').value,ffprobe_path:$('cfgFfprobe').value,
    suggested_names:$('cfgNames').value.split('\n').map(s=>s.trim()).filter(Boolean)
  };
  const settings={};
  for(const [key,id] of Object.entries({
    min_to_tray:'cfgMinToTray',auto_scan:'cfgAutoScan',local_project_root:'cfgLocalRoot',
    local_project_template:'cfgLocalTemplate',my_editor_name:'cfgMyEditor',pr_template_path:'cfgPrTemplate',pr_exe_path:'cfgPrExe'
  })){
    const input=$(id);
    if(input) settings[key]=input.type==='checkbox'?(input.checked?'1':'0'):input.value.trim();
  }
  return {cfg,settings};
}
function settingsBusy(busy){
  document.querySelectorAll('#tab-settings [onclick="saveConfig()"],#cfgAutoScan,#cfgMinToTray').forEach(el=>el.disabled=busy);
}
async function loadConfig(){
  if(settingsLoading||settingsSaving) return;
  settingsLoading=true;
  settingsBusy(true);
  settingsSnapshot=null;
  let baseReady=false;
  const userSettings=api('GET','/api/settings').catch(()=>null);
  try{
    // /api/config 返回的是 {ok, config:{...}}，以前直接当扁平对象用，
    // 所以 group_root / delivery_templates 全部读成 undefined，
    // 交付模板才会总显示“还没有配置”。这里解包。
    const _res = await api('GET','/api/config');
    if(!_res?.ok || !_res.config) throw new Error('未取得基础配置');
    const cfg=_res.config;
    $('cfgGroupRoot').value=cfg.group_root||'';
    $('cfgWorkers').value=cfg.qa_workers||cfg.workers||4;
    $('cfgFfmpeg').value=cfg.ffmpeg_path||cfg.ffmpeg||'';
    $('cfgFfprobe').value=cfg.ffprobe_path||cfg.ffprobe||'';
    $('cfgNames').value=(cfg.suggested_names||cfg.fenji_names||[]).join('\n');
    baseReady=settingsValues().cfg;
    // 部门交付模板：结构化 + 部门下拉选项
    try{
      var _deptsResp = await api('GET','/api/departments');
      var _depts = (_deptsResp && _deptsResp.departments) || [];
      await loadDeliveryTemplates(cfg.delivery_templates || [], _depts);
    }catch(_e){ await loadDeliveryTemplates(cfg.delivery_templates || [], []); }
  }catch(e){}
  // 加载提示音配置（音型映射 + 音量）
  try{ await loadSoundConfig(); }catch(_){}
  // 加载 NAS 路径列表（组内 + 制作部）
  try{ await loadNasPaths(); }catch(_){}
  // 加载「已忽略项目」清单（误删恢复）
  try{ await loadIgnoredProjects(); }catch(_){}
  // 加载快捷键配置 + 启动设置
  try{
    const d = await userSettings;
    if(d && d.ok && d.settings){
      var cfg = d.settings;
      if(cfg.search_shortcut){
        var s1 = document.getElementById('cfgSearchShortcut');
        if(s1) s1.value = _fmtShortcut(cfg.search_shortcut);
      }
      if(cfg.wakeup_shortcut){
        var s2 = document.getElementById('cfgWakeupShortcut');
        if(s2) s2.value = _fmtShortcut(cfg.wakeup_shortcut);
      }
      if(cfg.global_search_shortcut){
        var s3 = document.getElementById('cfgGlobalSearchShortcut');
        if(s3) s3.value = _fmtShortcut(cfg.global_search_shortcut);
      }
      // 启动行为
      var mt = document.getElementById('cfgMinToTray');
      if(mt) mt.checked = cfg.min_to_tray === '1' || cfg.min_to_tray === true;
      var as = document.getElementById('cfgAutoScan');
      if(as) as.checked = cfg.auto_scan === '1' || cfg.auto_scan === true;
      // 本地剪辑项目
      var lr = document.getElementById('cfgLocalRoot');
      if(lr) lr.value = cfg.local_project_root || '';
      var lt = document.getElementById('cfgLocalTemplate');
      if(lt) lt.value = cfg.local_project_template || '';
      var me = document.getElementById('cfgMyEditor');
      if(me) me.value = cfg.my_editor_name || '';
      var pt = document.getElementById('cfgPrTemplate');
      if(pt) pt.value = cfg.pr_template_path || '';
      var pe = document.getElementById('cfgPrExe');
      if(pe) pe.value = cfg.pr_exe_path || '';
      if(baseReady) settingsSnapshot={cfg:baseReady,settings:settingsValues().settings};
    }
  }catch(_){}
  // 加载开机自启状态
  settingsLoading=false;
  settingsBusy(!settingsSnapshot);
  const msg=$('wbSettingsWarning');
  if(msg) msg.hidden=!!settingsSnapshot;
  try{ await loadAutostartStatus(); }catch(_){}
  // 加载提成规则（卡前/卡后/助理/组长）
  try{ await loadCommissionRules(); }catch(_){}
}

/* ============ 提成规则（卡前/卡后/组长 三种口径）============ */
// 后端角色 -> 界面显示名（卡前=一卡剪辑，卡后=二卡剪辑）
const COMMISSION_ROLE_META = [
  {key:'一卡剪辑', label:'卡前', fields:[
    {k:'基准集数', t:'基准集数', hint:'达到此集数后才算超额'},
    {k:'超额每集', t:'超额/集（元）', hint:'超出基准后每集奖励'},
    {k:'缺集每集扣', t:'缺集/集（元）', hint:'未达基准每集扣款'}]},
  {key:'二卡剪辑', label:'卡后', fields:[
    {k:'基准集数', t:'基准集数', hint:''},
    {k:'超额每集', t:'超额/集（元）', hint:''},
    {k:'缺集每集扣', t:'缺集/集（元）', hint:''}]},
  {key:'剪辑组长', label:'组长', fields:[
    {k:'每集单价', t:'每集单价（元）', hint:''},
    {k:'组内每部提成', t:'组内每部提成（元）', hint:''}]}
];

async function loadCommissionRules(){
  const box = document.getElementById('commissionRulesBox');
  if(!box) return;
  const st = document.getElementById('commissionRulesStatus');
  try{
    const d = await api('GET','/api/commission/rules');
    const rules = (d && d.rules) || {};
    box.innerHTML = COMMISSION_ROLE_META.map(function(meta){
      const r = rules[meta.key] || {};
      const inputs = meta.fields.map(function(f){
        const v = (r[f.k] !== undefined && r[f.k] !== null) ? r[f.k] : '';
        return '<label style="display:flex;flex-direction:column;gap:3px;font-size:12px">'
          + '<span style="color:var(--text-sec)" title="'+(f.hint||'')+'">'+f.t+'</span>'
          + '<input type="number" min="0" class="cr-input" data-role="'+meta.key+'" data-field="'+f.k+'" value="'+v+'" style="width:110px;padding:5px 8px;border:1px solid var(--bg-border);border-radius:6px">'
          + '</label>';
      }).join('');
      return '<div style="display:flex;flex-wrap:wrap;gap:14px;align-items:flex-end;padding:10px 12px;background:#fafafa;border:1px solid var(--bg-border);border-radius:8px">'
        + '<div style="min-width:120px;font-weight:600;font-size:13px">'+meta.label+'</div>'
        + inputs + '</div>';
    }).join('');
    if(st) st.textContent = '已载入';
  }catch(e){
    box.innerHTML = '<div style="color:#c5221f;font-size:12px">载入提成规则失败: '+e.message+'</div>';
  }
}

async function saveCommissionRules(){
  const box = document.getElementById('commissionRulesBox');
  const st = document.getElementById('commissionRulesStatus');
  if(!box) return;
  const rules = {};
  box.querySelectorAll('input.cr-input').forEach(function(inp){
    const role = inp.getAttribute('data-role');
    const field = inp.getAttribute('data-field');
    const val = parseInt(inp.value);
    if(!rules[role]) rules[role] = {};
    if(!isNaN(val)) rules[role][field] = val;
  });
  try{
    const d = await api('PUT','/api/commission/rules',{rules:rules});
    if(d && d.ok){
      if(st) st.textContent = '✅ 已保存，两边同时生效';
      toast('提成规则已保存（工作台+提成工具同时生效）','success');
      // 若提成/绩效面板已打开，刷新
      if(typeof showCommissionReport === 'function' && document.getElementById('commissionBoard')){
        try{ showCommissionReport(); }catch(_){}
      }
    } else {
      if(st) st.textContent = '❌ '+((d&&d.message)||'保存失败');
      toast('保存失败: '+((d&&d.message)||''),'error');
    }
  }catch(e){
    if(st) st.textContent = '❌ '+e.message;
    toast('保存失败: '+e.message,'error');
  }
}

// 读取开机自启状态
async function loadAutostartStatus(){
  const box = document.getElementById('autostartStatus');
  const chk = document.getElementById('cfgAutostart');
  if(!chk) return;
  try{
    const d = await api('GET', '/api/autostart/status');
    if(d && d.ok){
      chk.checked = !!d.enabled;
      if(box) box.textContent = d.enabled ? '✅ 已开启开机自启' : '尚未开启开机自启';
    }
  }catch(e){
    if(box) box.textContent = '⚠️ 无法读取自启状态';
  }
}

// 切换开机自启
async function toggleAutostart(){
  const chk = document.getElementById('cfgAutostart');
  const box = document.getElementById('autostartStatus');
  if(!chk) return;
  const enabled = chk.checked;
  try{
    const d = await api('POST', '/api/autostart/set', { enabled });
    if(d && d.ok){
      if(box){ box.textContent = d.message || (enabled ? '✅ 已开启开机自启' : '已关闭开机自启'); }
      toast(enabled ? '✅ 已开启开机自启' : '已关闭开机自启', 'success');
    } else {
      chk.checked = !enabled;
      if(box) box.textContent = '❌ ' + ((d && d.message) || '设置失败');
      toast('开机自启设置失败', 'error');
    }
  }catch(e){
    chk.checked = !enabled;
    if(box) box.textContent = '❌ ' + e.message;
    toast('开机自启设置失败: ' + e.message, 'error');
  }
}
async function saveConfig(){
  if(!settingsSnapshot||settingsSaving) return toast('设置尚未完整加载，未提交','warning');
  const current=settingsValues();
  const changes=area=>Object.fromEntries(Object.entries(current[area]).filter(([key,val])=>
    JSON.stringify(val)!==JSON.stringify(settingsSnapshot[area][key])));
  const cfg=changes('cfg'), settings=changes('settings');
  if(!Object.keys(cfg).length&&!Object.keys(settings).length) return toast('设置没有变化','info');
  if('qa_workers' in cfg && (!Number.isInteger(cfg.qa_workers)||cfg.qa_workers<1||!$('cfgWorkers').checkValidity()))
    return toast('请检查质检线程数','warning');
  if('group_root' in cfg && !cfg.group_root.trim()) return toast('请先填写组盘路径','warning');
  settingsSaving=true; settingsBusy(true);
  let baseSaved=false;
  try{
    if(Object.keys(cfg).length){
      const r=await api('POST','/api/config',cfg);
      if(!r?.ok) throw new Error(r?.message||'基础配置未保存');
      settingsSnapshot.cfg=current.cfg; baseSaved=true;
    }
    if(Object.keys(settings).length){
      const r=await api('PUT','/api/settings',settings);
      if(!r?.ok) throw new Error(r?.message||'个人设置未保存');
      settingsSnapshot.settings=current.settings;
    }
    toast('设置已保存','success');
  }catch(e){
    toast((baseSaved?'基础配置已保存，个人设置保存失败。':'设置未保存。')+e.message,'error');
  }finally{settingsSaving=false;settingsBusy(false);}
}

// 部门交付模板
window._dtRows = [];      // [{departments:[...], source:"..."}]
window._dtDepts = [];

async function loadDeliveryTemplates(struct, depts){
  window._dtRows = Array.isArray(struct) ? struct.map(function(x){
    return {
      departments: (x.departments || []).slice(),
      source: x.source || '',
      exists: (x.exists !== false && !!x.source),
      suggest: x.suggest || ''
    };
  }) : [];
  window._dtDepts = Array.isArray(depts) ? depts.slice() : [];
  renderDeliveryTemplateRows();
}

function renderDeliveryTemplateRows(){
  var box = document.getElementById('cfgDtList');
  if(!box){ return; }
  if(!window._dtRows.length){
    box.innerHTML = '<div style="font-size:12px;color:var(--text-sec);padding:8px 0">还没有配置，点下方「＋ 添加一行」</div>';
    return;
  }
  var opts = ['<option value="">（通用 / 兜底）</option>'];
  (window._dtDepts || []).forEach(function(d){
    opts.push('<option value="' + escAttr(d) + '">' + escHtml(d) + '</option>');
  });
  var html = '';
  window._dtRows.forEach(function(row, i){
    var dept = (row.departments && row.departments[0]) || '';
    var sel = opts.slice();
    // 当前值不在部门列表里（比如手工填过关键词），也把它作为一个选项，避免选不住
    var has = (window._dtDepts || []).some(function(d){ return d === dept; });
    var extra = '';
    var selHtml = '<option value="">（通用 / 兜底）</option>';
    (window._dtDepts || []).forEach(function(d){
      selHtml += '<option value="' + escAttr(d) + '"' + (d === dept ? ' selected' : '') + '>' + escHtml(d) + '</option>';
    });
    if(dept && !has){
      selHtml += '<option value="' + escAttr(dept) + '" selected>' + escHtml(dept) + '（自定义）</option>';
    }
    html += '<div class="dt-row">'
      +   '<select class="dt-dept" onchange="dtSetDept(' + i + ', this.value)">' + selHtml + '</select>'
      +   '<input class="dt-path" id="dtPath' + i + '" value="' + escAttr(row.source || '') + '" placeholder="模板文件夹路径" oninput="dtSetPath(' + i + ', this.value)">'
      +   (row.source
            ? '<span class="dt-flag ' + (row.exists ? 'ok' : 'bad') + '">'
              + (row.exists ? '✓ 可用' : '✕ 不存在') + '</span>'
            : '')
      +   '<button class="btn btn-sm" onclick="dtBrowse(' + i + ')" title="选择文件夹">📁 浏览</button>'
      +   '<button class="btn btn-sm danger" onclick="dtRemove(' + i + ')" title="删除这一行">✕</button>'
      + '</div>';
    if(row.source && !row.exists && row.suggest){
      html += '<div class="dt-sug">这个路径已不存在，是不是改成了 <b>' + escHtml(row.suggest) + '</b>？'
        + '<button class="dt-sug-btn" onclick="dtUseSuggest(' + i + ')">↻ 用这个</button></div>';
    }
  });
  box.innerHTML = html;
}

function escAttr(s){
  return String(s == null ? '' : s).replace(/&/g,'&amp;').replace(/</g,'&lt;')
    .replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
}
function escHtml(s){ return escAttr(s); }

function dtSetDept(i, v){
  if(!window._dtRows[i]) return;
  window._dtRows[i].departments = v ? [v] : [];
}
function dtSetPath(i, v){
  if(!window._dtRows[i]) return;
  window._dtRows[i].source = v;
}
function dtRemove(i){
  window._dtRows.splice(i, 1);
  renderDeliveryTemplateRows();
}
function dtUseSuggest(i){
  var row = window._dtRows[i];
  if(!row || !row.suggest) return;
  row.source = row.suggest;
  row.exists = true;
  row.suggest = '';
  var inp = document.getElementById('dtPath' + i);
  if(inp) inp.value = row.source;
  renderDeliveryTemplateRows();
  toast('已填入新路径，记得点「💾 保存交付模板」', 'info', 4000);
}
function addDeliveryTemplateRow(){
  window._dtRows.push({ departments: [], source: '' });
  renderDeliveryTemplateRows();
}

async function dtBrowse(i){
  var row = window._dtRows[i];
  if(!row) return;
  try{
    var d = await api('POST','/api/dialog/pick_folder', {
      initial: row.source || '',
      title: '选择交付模板文件夹（' + ((row.departments && row.departments[0]) || '通用') + '）'
    });
    if(d && d.ok && d.path){
      row.source = d.path;
      var inp = document.getElementById('dtPath' + i);
      if(inp) inp.value = d.path;
      toast('已选择: ' + d.path, 'success', 4000);
    } else if(d && d.cancelled){
      // 取消，不提示
    } else {
      toast((d && d.message) || '选择失败', 'error');
    }
  }catch(e){
    toast('选择失败: ' + e.message, 'error');
  }
}

async function saveDeliveryTemplates(){
  var rows = (window._dtRows || []).filter(function(r){
    return (r.source || '').trim();
  }).map(function(r){
    return { departments: r.departments || [], source: (r.source || '').trim() };
  });
  try{
    await api('POST','/api/config',{ delivery_templates: rows });
    toast('✅ 交付模板已保存（下次改成待交付时生效）','success',5000);
    // 保存后重新从磁盘读一遍，保证界面 = 实际存储（也能尽早发现没存进去的情况）
    try{ await loadConfig(); }catch(_e){}
  }catch(e){
    toast('保存失败: '+e.message,'error');
  }
}

async function migrateOld(){
  try{toast('正在迁移...','info');const r=await api('POST','/api/migrate');toast((r&&r.message)||'迁移完成','success')}catch(e){toast('迁移失败: '+e.message,'error')}
}
/* ============ Team Modal ============ */
async function showTeam(){
  $('teamModal').classList.add('active');
  $('teamModalBody').innerHTML = '<div style="text-align:center;padding:30px;color:var(--text-sec)">加载中...</div>';
  loadTeamList();
}

async function loadTeamList(){
  let members = [];
  try{
    const data = await api('GET','/api/team/members');
    members = (data && data.members) || (Array.isArray(data) ? data : []);
  }catch(e){}
  renderTeamList(members);
}

function renderTeamList(members){
  const body = $('teamModalBody');
  if(!members || members.length === 0){
    body.innerHTML = `
      <div style="text-align:center;padding:30px;color:var(--text-sec)">暂无成员，点击下方按钮添加</div>
      <div style="text-align:center;margin-top:10px">
        <button class="btn btn-sm btn-primary" onclick="teamOpenAdd()">＋ 添加成员</button>
      </div>`;
    return;
  }

  const roleMap = {editor:'剪辑师', reviewer:'审核师', pm:'项目经理'};
  const roleColor = {editor:'#0071e3', reviewer:'#af52de', pm:'#ff9f0a'};

  const titleOrder = {'组长':0,'卡前':1,'卡后':2};
  const sorted = [...members].sort((a,b) => {
    const ta = titleOrder[a.title] !== undefined ? titleOrder[a.title] : 99;
    const tb = titleOrder[b.title] !== undefined ? titleOrder[b.title] : 99;
    if(ta !== tb) return ta - tb;
    return (a.name||'').localeCompare(b.name||'', 'zh-Hans-CN');
  });
  body.innerHTML = `
    <div style="margin-bottom:12px;display:flex;gap:8px;align-items:center">
      <input type="text" id="teamSearch" placeholder="🔍 搜索姓名/称号..." style="flex:1;padding:8px 12px;border:1px solid var(--border);border-radius:6px;font-size:13px" oninput="teamFilterMembers(this.value)">
      <button class="btn btn-sm btn-primary" onclick="teamOpenAdd()">＋ 添加</button>
    </div>
    <div id="teamGrid" style="display:grid;grid-template-columns:repeat(2,1fr);gap:10px">
      ${sorted.map(m => teamCardHTML(m, roleMap, roleColor)).join('')}
    </div>
  `;
  window._teamMembers = members;
}

// 角色徽章配色（与自定义项目选择器保持一致：组长橙 / 卡前蓝 / 卡后绿）
var TEAM_TITLE_STYLE = {
  '组长': { bg: '#fff3e0', fg: '#e65100', bd: '#ffd7a8', bar: '#ff9f0a',
           grad: 'linear-gradient(135deg,#ff9f0a,#ffcc80)', icon: '🟠' },
  '卡前': { bg: '#e3f2fd', fg: '#1565c0', bd: '#b6dcff', bar: '#0071e3',
           grad: 'linear-gradient(135deg,#0071e3,#5ac8fa)', icon: '🔵' },
  '卡后': { bg: '#e8f5e9', fg: '#2e7d32', bd: '#c3e6c8', bar: '#34c759',
           grad: 'linear-gradient(135deg,#34c759,#7ee08a)', icon: '🟢' },
  '小组长': { bg: '#e3f2fd', fg: '#1565c0', bd: '#b6dcff', bar: '#0071e3',
           grad: 'linear-gradient(135deg,#0071e3,#5ac8fa)', icon: '🔵' },
  '助理': { bg: '#e8f5e9', fg: '#2e7d32', bd: '#c3e6c8', bar: '#34c759',
           grad: 'linear-gradient(135deg,#34c759,#7ee08a)', icon: '🟢' }
};
var TEAM_TITLE_FALLBACK = { bg: '#f0f0f5', fg: '#6b7280', bd: '#e0e0e6', bar: '#c7c7cc',
                           grad: 'linear-gradient(135deg,#9ca3af,#d1d5db)', icon: '⚪' };

function teamCardHTML(m, roleMap, roleColor){
  const role = m.role || 'editor';
  const initial = (m.name||'?').charAt(0);
  const title = m.title || '';
  const dept = m.department || '';
  const ts = TEAM_TITLE_STYLE[title] || TEAM_TITLE_FALLBACK;
  // 称号徽章：不同角色不同颜色 + 左侧实心色条，一眼区分
  const titleBadge = title
    ? `<span style="background:${ts.bg};color:${ts.fg};border:1px solid ${ts.bd};padding:1px 8px;border-radius:10px;font-size:10.5px;font-weight:600;margin-left:6px;white-space:nowrap">${ts.icon} ${title}</span>`
    : `<span style="background:${TEAM_TITLE_FALLBACK.bg};color:${TEAM_TITLE_FALLBACK.fg};border:1px solid ${TEAM_TITLE_FALLBACK.bd};padding:1px 8px;border-radius:10px;font-size:10.5px;margin-left:6px;white-space:nowrap">未设称号</span>`;
  const deptBadge = dept ? `<span style="background:#f0f1f3;color:var(--text-sec);padding:1px 8px;border-radius:10px;font-size:10px;margin-left:4px">${dept}</span>` : '';
  return `<div style="display:flex;align-items:center;gap:10px;padding:12px 12px 12px 10px;background:#fafafa;border-radius:10px;border:1px solid #f0f0f0;border-left:4px solid ${ts.bar};transition:all .15s" class="team-card" data-name="${m.name}">
    <div style="width:38px;height:38px;border-radius:50%;background:${ts.grad};color:#fff;display:flex;align-items:center;justify-content:center;font-weight:600;font-size:15px;flex-shrink:0">${initial}</div>
    <div style="flex:1;min-width:0">
      <div style="font-weight:600;font-size:14px;display:flex;align-items:center;gap:2px;flex-wrap:wrap">
        <span>${m.name}</span>${titleBadge}${deptBadge}
      </div>
      <div style="font-size:11px;color:${roleColor[role]||'var(--text-sec)'};margin-top:2px">${roleMap[role]||role}${m.skills && m.skills.length ? ' · ' + (Array.isArray(m.skills)?m.skills.join('/'):m.skills) : ''}</div>
    </div>
    <div style="display:flex;flex-direction:column;gap:4px">
      <button class="btn btn-sm" onclick="teamOpenEdit(${m.id})" title="编辑" style="padding:2px 8px;font-size:11px">✏️</button>
      <button class="btn btn-sm" onclick="teamConfirmDelete(${m.id},'${jsq(m.name)}')" title="删除" style="padding:2px 8px;font-size:11px;color:#c5221f">🗑</button>
    </div>
  </div>`;
}

function teamFilterMembers(q){
  const all = window._teamMembers || [];
  if(!q){ renderTeamList(all); return; }
  const filtered = all.filter(m =>
    (m.name||'').includes(q) ||
    (m.title||'').includes(q) ||
    (m.department||'').includes(q)
  );
  // Re-render just the grid
  const body = $('teamModalBody');
  const roleMap = {editor:'剪辑师', reviewer:'审核师', pm:'项目经理'};
  const roleColor = {editor:'#0071e3', reviewer:'#af52de', pm:'#ff9f0a'};
  const grid = body.querySelector('#teamGrid');
  if(grid){
    const titleOrder = {'组长':0,'卡前':1,'卡后':2};
    const sortedF = [...filtered].sort((a,b) => {
      const ta = titleOrder[a.title] !== undefined ? titleOrder[a.title] : 99;
      const tb = titleOrder[b.title] !== undefined ? titleOrder[b.title] : 99;
      if(ta !== tb) return ta - tb;
      return (a.name||'').localeCompare(b.name||'', 'zh-Hans-CN');
    });
    if(sortedF.length === 0){
      grid.innerHTML = '<div style="grid-column:span 2;text-align:center;padding:30px;color:var(--text-sec)">没有匹配的成员</div>';
    } else {
      grid.innerHTML = sortedF.map(m => teamCardHTML(m, roleMap, roleColor)).join('');
    }
  }
}

function teamOpenAdd(){ teamOpenEdit(null); }

function teamOpenEdit(id){
  const m = id ? (window._teamMembers||[]).find(x => x.id === id) : null;
  const isEdit = !!m;
  const modalId = 'teamEditModal';
  const existing = document.getElementById(modalId);
  if(existing) existing.remove();

  const modal = document.createElement('div');
  modal.id = modalId;
  modal.className = 'modal-overlay active';
  modal.innerHTML = `
    <div class="modal" style="min-width:400px">
      <div class="modal-head"><h3>${isEdit ? '✏️ 编辑成员' : '＋ 添加成员'}</h3><span class="modal-close" onclick="document.getElementById('${modalId}').remove()">×</span></div>
      <div class="modal-body" style="padding:16px">
        <div style="display:grid;grid-template-columns:100px 1fr;gap:10px;align-items:center">
          <label style="font-size:13px;color:var(--text-sec)">姓名 *</label>
          <input type="text" id="te_name" value="${m?m.name:''}" placeholder="输入姓名" style="padding:7px 10px;border:1px solid var(--border);border-radius:6px;font-size:13px">
          <label style="font-size:13px;color:var(--text-sec)">角色</label>
          <select id="te_role" style="padding:7px 10px;border:1px solid var(--border);border-radius:6px;font-size:13px;background:#fff">
            <option value="editor" ${(!m||m.role==='editor')?'selected':''}>🎬 剪辑师</option>
            <option value="reviewer" ${m&&m.role==='reviewer'?'selected':''}>🔍 审核师</option>
            <option value="pm" ${m&&m.role==='pm'?'selected':''}>📋 项目经理</option>
          </select>
          <label style="font-size:13px;color:var(--text-sec)">称号</label>
          <select id="te_title" style="padding:7px 10px;border:1px solid var(--border);border-radius:6px;font-size:13px;background:#fff">
            <option value="" ${(!m||!m.title)?'selected':''}>— 请选择 —</option>
            <option value="组长" ${m&&m.title==='组长'?'selected':''}>组长</option>
            <option value="卡前" ${m&&m.title==='卡前'?'selected':''}>卡前</option>
            <option value="卡后" ${m&&m.title==='卡后'?'selected':''}>卡后</option>
          </select>
          <label style="font-size:13px;color:var(--text-sec)">部门</label>
          <input type="text" id="te_dept" value="${m?(m.department||'').replace(/"/g,'&quot;'):''}" placeholder="如：AI漫剧一部 / 海外组" style="padding:7px 10px;border:1px solid var(--border);border-radius:6px;font-size:13px">
          <label style="font-size:13px;color:var(--text-sec)">入职时间</label>
          <input type="date" id="te_hire" value="${m?(m.hire_date||''):''}" style="padding:7px 10px;border:1px solid var(--border);border-radius:6px;font-size:13px">
          <label style="font-size:13px;color:var(--text-sec)">离职时间</label>
          <input type="date" id="te_resign" value="${m?(m.resign_date||''):''}" style="padding:7px 10px;border:1px solid var(--border);border-radius:6px;font-size:13px">
          <div style="grid-column:span 2;font-size:11px;color:var(--text-sec)">💡 填写离职时间后，下次启动软件会自动删除该成员</div>
        </div>
      </div>
      <div class="modal-foot" style="padding:12px 16px;border-top:1px solid var(--border);display:flex;gap:8px;justify-content:flex-end">
        <button class="btn btn-sm" onclick="document.getElementById('${modalId}').remove()">取消</button>
        <button class="btn btn-sm btn-primary" onclick="teamSaveMember(${id||'null'})">保存</button>
      </div>
    </div>
  `;
  document.body.appendChild(modal);
}

async function teamSaveMember(id){
  const name = $('te_name').value.trim();
  const role = $('te_role').value;
  const title = $('te_title').value.trim();
  const dept = $('te_dept').value.trim();
  const hire = ($('te_hire') && $('te_hire').value || '').trim();
  const resign = ($('te_resign') && $('te_resign').value || '').trim();
  if(!name){ toast('请填写姓名','warning'); return; }

  try{
    if(id){
      await api('PUT', `/api/team/members/${id}`, { name, role, title, department: dept, hire_date: hire, resign_date: resign });
      toast(`✅ 已更新 ${name}`, 'success');
    } else {
      await api('POST', '/api/team/members', { name, role, title, department: dept, hire_date: hire, resign_date: resign });
      toast(`✅ 已添加 ${name}`, 'success');
    }
    document.getElementById('teamEditModal').remove();
    await loadTeamList();
  } catch(e){
    toast('保存失败: '+ (e.message||e),'error');
  }
}

function teamConfirmDelete(id, name){
  if(!confirm(`确定要删除 "${name}" 吗？`)) return;
  teamDeleteMember(id);
}

async function teamDeleteMember(id){
  try{
    await api('DELETE', `/api/team/members/${id}`);
    toast('🗑 已删除','success');
    await loadTeamList();
  } catch(e){
    toast('删除失败: '+(e.message||e),'error');
  }
}

/* ============ 通知测试 ============ */
var _NOTIFY_KIND_SAMPLES = {
  qa:       ['🔍 质检完成', '通过 68 / 警告 2 / 失败 0'],
  deliver:  ['📦 回传完成', '已回传 70 个文件'],
  delivery: ['🎬 交付完成', '已交付到制作部 000交付'],
  done:     ['✂️ 项目已剪辑完成', '已产出 70/70 集'],
  error:    ['⚠️ 质检失败', '失败 3 项，需返修']
};

async function testNotifyKind(kind){
  var s = _NOTIFY_KIND_SAMPLES[kind] || ['通知', ''];
  var box = document.getElementById('notifyTestResult');
  try{
    var r = await fetch('/api/_self/notify_event', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        type: kind,
        project: '测试项目 · ' + s[0],
        title: s[0],
        detail: s[1]
      })
    });
    var d = await r.json();
    var msg = (d && d.ok)
      ? ('已发送「' + s[0] + '」（' + new Date().toLocaleTimeString() + '）' + (d.fallback ? ' [fallback]' : ''))
      : ('发送失败：' + ((d && d.message) || '未知'));
    if(box) box.textContent = msg;
    if(typeof toast === 'function') toast(msg, (d && d.ok) ? 'success' : 'error');
  }catch(e){
    if(box) box.textContent = '发送失败: ' + (e.message || e);
    if(typeof toast === 'function') toast('发送失败: ' + (e.message || e), 'error');
  }
}

async function pickFolderInto(inputId, title){
  try{
    var inp = document.getElementById(inputId);
    var init = inp ? (inp.value || '') : '';
    var d = await api('POST', '/api/dialog/pick_folder', {
      initial: init, title: title || '选择文件夹'
    });
    if(d && d.ok && d.path){
      if(inp) inp.value = d.path;
      if(typeof toast === 'function') toast('已选择：' + d.path, 'success');
    } else if(d && d.cancelled){
      // 用户取消，静默
    } else if(d && d.message){
      if(typeof toast === 'function') toast(d.message, 'warning');
    }
  }catch(e){
    if(typeof toast === 'function') toast('选择失败: ' + (e.message || e), 'error');
  }
}

async function testSound(kind){
  try{
    await fetch('/api/_self/sound_test?kind=' + encodeURIComponent(kind), { method:'POST' });
  }catch(e){}
}

var _sndPatterns = [];
var _bubbleStyles = [];
var _pickedBubbleStyle = '';
let soundPresets={}, previewGeneration=0, soundLoadId=0, soundReady=false;

async function loadSoundConfig(){
  const load=++soundLoadId;
  soundReady=false;
  var box = document.getElementById('sndRows');
  try{
    var d = await api('GET', '/api/_self/notify_sound');
    if(load!==soundLoadId)return;
    if(!d || !d.ok){ if(box) box.textContent = '提示音配置加载失败'; return; }
    soundPresets=d.sound_sets||{};
    _sndPatterns = d.patterns || [];
    _bubbleStyles = d.bubble_styles || [];
    var cfg = d.config || {};
    var map = cfg.map || {};
    _pickedBubbleStyle = cfg.style || 'light';
    // 历史配置里可能存着已下线的样式名（如 dark），那样一个都不会高亮
    if(_bubbleStyles.length && !_bubbleStyles.some(function(s){ return s.id === _pickedBubbleStyle; })){
      _pickedBubbleStyle = _bubbleStyles[0].id;
    }
    var en = document.getElementById('sndEnabled');
    if(en) en.checked = cfg.enabled !== false;
    var vol = document.getElementById('sndVolume');
    var vv = document.getElementById('sndVolumeVal');
    var v = Math.round(((cfg.volume == null) ? 0.7 : cfg.volume) * 100);
    if(vol) vol.value = v;
    if(vv) vv.textContent = v + '%';
    var rows = (d.kinds || []).map(function(k){
      var opts = _sndPatterns.map(function(p){
        return '<option value="' + p.id + '"' + (map[k.id] === p.id ? ' selected' : '') + '>' + p.label + '</option>';
      }).join('');
      return '<div style="display:flex;align-items:center;gap:8px;margin-bottom:6px">'
        + '<span style="width:104px;flex:0 0 104px">' + k.label + '</span>'
        + '<select class="snd-sel" data-kind="' + k.id + '" style="flex:1;padding:5px 8px;border:1px solid var(--border,#e5e5ea);border-radius:6px;font-size:12px">' + opts + '</select>'
        + '<button class="btn btn-sm" onclick="previewSound(this)">▶ 试听</button>'
        + '</div>';
    }).join('');
    if(box) box.innerHTML = rows || '无可用音型';
    soundReady=true;
    renderBubbleStyles();
    if($('bubblePreview'))$('bubblePreview').hidden=true;
    ++previewGeneration;
    if($('soundDraft'))$('soundDraft').textContent='选择后点保存生效';
  }catch(e){
    if(load!==soundLoadId)return;
    if(box) box.textContent = '提示音配置加载失败: ' + (e.message || e);
  }
}

function renderBubbleStyles(){
  const box=$('bubbleStyleRows');
  if(!box) return;
  box.innerHTML=_bubbleStyles.map(style=>{
    const key=escHtml(style.id);
    return `<button type="button" class="bubble-option" data-style="${key}" aria-pressed="${style.id===_pickedBubbleStyle}" onclick="pickBubbleStyle(this.dataset.style)">
      <span class="bubble-sample" aria-hidden="true"><i></i><b></b><b></b></span>
      <span>${escHtml(style.label)}</span>
    </button>`;
  }).join('');
}
function applySoundSet(id){
  const set=soundPresets[id];
  if(!soundReady || !set)return;
  document.querySelectorAll('.snd-sel').forEach(s=>{
    if(set[s.dataset.kind])s.value=set[s.dataset.kind];
  });
  $('soundDraft').textContent='已选'+(id==='mist'?'清响':'经典')+' · 尚未保存';
}
function pickBubbleStyle(id){
  _pickedBubbleStyle=id;
  for(const b of document.querySelectorAll('.bubble-option')){
    b.setAttribute('aria-pressed',String(b.dataset.style===id));
  }
  $('soundDraft').textContent='已选择气泡 · 尚未保存';
  previewBubbleStyle(id);
}
async function previewBubbleStyle(id){
  const panel=$('bubblePreview'), image=$('bubblePreviewImg');
  const seq=++previewGeneration;
  const samples={
    qa:['质检完成','《夏日来信》 · 共 68 集，全部通过','goto_qa'],
    deliver:['回传完成','《夏日来信》 · 68 个文件','copy,open'],
    done:['剪辑完成','《夏日来信》 · 成片 68 / 68 集','open_deliver,fm'],
    error:['质检失败','第 19、27 集需要检查','goto_qa']
  };
  const [title,message,actions]=samples[$('bubblePreviewKind').value]||samples.qa;
  panel.hidden=false;
  image.hidden=true;
  panel.setAttribute('aria-busy','true');
  try{
    const args=new URLSearchParams({style:id,inline:'1',progress:'0.72',project:'《夏日来信》',title,message,actions});
    const d=await api('GET','/api/_self/bubble_render?'+args);
    if(seq!==previewGeneration)return;
    if(!d?.ok||!d.image?.startsWith('data:image/png;base64,'))throw new Error('请在桌面版预览');
    image.src=d.image;image.hidden=false;
  }catch(e){
    if(seq===previewGeneration)toast('气泡预览未能加载 · '+e.message,'warning');
  }finally{
    if(seq===previewGeneration)panel.removeAttribute('aria-busy');
  }
}
async function previewSound(btn){
  const p=btn.parentNode.querySelector('.snd-sel')?.value;
  const volume=Number($('sndVolume').value)/100;
  if(!volume){toast('当前音量为零','info');return;}
  btn.disabled=true;btn.textContent='试听中';
  try{
    const r=await api('POST','/api/_self/sound_test?'+new URLSearchParams({pattern:p,volume}));
    if(!r?.ok) throw new Error('播放失败');
    await new Promise(resolve=>setTimeout(resolve,550));
  }catch(e){toast('无法试听 · '+e.message,'warning');}
  finally{btn.disabled=false;btn.textContent='▶ 试听';}
}
async function saveSoundConfig(){
  if(!soundReady || !document.querySelector('.snd-sel')){toast('请先重新载入提示音配置','warning');return;}
  var map = {};
  document.querySelectorAll('.snd-sel').forEach(function(s){
    map[s.getAttribute('data-kind')] = s.value;
  });
  var en = document.getElementById('sndEnabled');
  var vol = document.getElementById('sndVolume');
  try{
    var d = await api('POST', '/api/_self/notify_sound', {
      enabled: en ? !!en.checked : true,
      volume: vol ? Number(vol.value)/100 : 0.7,
      map: map,
      style: _pickedBubbleStyle || (_bubbleStyles[0] && _bubbleStyles[0].id) || 'light'
    });
    if(d?.ok){$('soundDraft').textContent='已保存';toast('气泡和提示音已保存','success');}
    else if(typeof toast === 'function') toast('保存失败', 'error');
  }catch(e){
    if(typeof toast === 'function') toast('保存失败: ' + e.message, 'error');
  }
}

async function testNotify(kind){
  var urls = kind === 'both'
      ? ['/api/_self/tray_test', '/api/_self/bubble_test']
      : (kind === 'toast' ? ['/api/_self/tray_test'] : ['/api/_self/bubble_test']);
  var box = document.getElementById('notifyTestResult');
  if(box) box.textContent = '正在发送...';
  var okCount = 0;
  var errs = [];
  for(var i = 0; i < urls.length; i++){
    try{
      var r = await fetch(urls[i], { method:'POST' });
      var d = await r.json();
      if(d && d.ok){ okCount++; }
      else { errs.push((d && d.message) || '未知'); }
      if(urls.length > 1 && i === 0){
        await new Promise(function(res){ setTimeout(res, 900); });
      }
    }catch(e){ errs.push(e.message || String(e)); }
  }
  var msg = '已发 ' + okCount + '/' + urls.length + ' 条（' + new Date().toLocaleTimeString() + '）'
          + (errs.length ? ' · 错误：' + errs.join('; ') : '');
  if(box) box.textContent = msg;
  if(typeof toast === 'function') toast(msg, okCount ? 'success' : 'error');
}

/* ============ Init ============ */
