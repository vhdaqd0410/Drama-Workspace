// 项目级操作: batchRefresh, openFolder, syncMaterial
// === 批量刷新某个 section 下所有项目的输出进度 ===
async function batchRefreshSection(sectionKey, btn){
  const sec = (allSections || []).find(s => s.key === sectionKey);
  if (!sec) return;
  const names = (sec.projects || []).map(p => p.name);
  if (names.length === 0) { toast('没有可刷新的项目', 'warning'); return; }

  const oldText = btn.textContent;
  btn.disabled = true;
  const CONCURRENCY = 6;
  let done = 0;
  let idx = 0;
  let success = 0;

  function updateBtn(){
    btn.textContent = `⏳ ${done}/${names.length}`;
  }
  updateBtn();

  async function worker(){
    const i = idx++;
    if (i >= names.length) return;
    const name = names[i];
    try {
      const data = await fetchEpisodeStatus(name);
      updateCardEpisodeSummary(name, data);
      if (data && data.ok) success++;
    } catch(e) {}
    done++;
    updateBtn();
    await worker();
  }

  await Promise.all(Array.from({length: Math.min(CONCURRENCY, names.length)}, worker));

  btn.disabled = false;
  btn.textContent = oldText;
  toast(`✅ 批量刷新完成：${success}/${names.length} 个项目成功`, success === names.length ? 'success' : 'info');
}

let _projectsLoading = false;
async function loadProjects(){
  if(_projectsLoading) return;
  _projectsLoading = true;
  // 冷启动时 /api/projects 要全量扫盘（几秒），先出骨架屏+扫光，避免空白转圈。
  // 只在首次加载（还没有数据）时显示；延迟 200ms 触发，避免快加载时闪一下。
  try{
    if(!projects || !projects.length){
      if(window._skTimer){ clearTimeout(window._skTimer); }
      window._skTimer = setTimeout(function(){
        window._skTimer = null;
        try{ showProjectsSkeleton(); }catch(_){}
      }, 120);
    }
  }catch(_){}
  try{
    const d = await api('GET','/api/projects');
    allSections=d.sections||[];
    // 按项目名称去重：同一项目出现在多个section时只保留一条（优先保留有实际状态的那条）
    let _nameMap = {};
    if(d.sections)d.sections.forEach(s=>(s.projects||[]).forEach(p=>{
      var ex = _nameMap[p.name];
      if(!ex){ _nameMap[p.name]=p; return; }
      // 已有记录时，优先保留"有实际制作痕迹"的那条
      var _isSh = function(x){var _s=String(x.custom_status||'').trim(),_d=String(x.delivery_status||'').trim(),_t=Number(x.total_episodes||0);return !_s&&(!_d||_d==='pending')&&_t===0;};
      if(_isSh(ex) && !_isSh(p)) _nameMap[p.name]=p;
    }));
    let flat = Object.values(_nameMap);
    if(flat.length===0&&Array.isArray(d))flat=d;
    if(flat.length===0&&d.projects)flat=d.projects;
    if(flat.length===0&&d.data)flat=d.data;
    projects=flat;
    allSections=d.sections||[];
    allProjects={production:d.production||[],group_all:d.group_all||[],group_completed:d.group_completed||[]};
    // 后端统一计算的概览统计（总/本月/已完成/制作中），供首页统计卡片使用
    window._overviewStats = (d && d.overview_stats) || null;
    // 月份合并：等专门接口回来再 merge（绕开 scan.py dict 缺失，也避免 localStorage 脏数据）
    function _isShell(p){var s=String(p.custom_status||'').trim(),d=String(p.delivery_status||'').trim(),t=Number(p.total_episodes||0);return !s&&(!d||d==='pending')&&t===0;}
    try{
      // await 等 API 回来，不用 localStorage 做初始 merge（localStorage 里可能留着清理前的脏数据）
      var monthsMap = await api('GET','/api/project_months');
      if(monthsMap && typeof monthsMap==='object'){
        localStorage.setItem('wb_project_months', JSON.stringify(monthsMap));
        (allSections||[]).forEach(function(sec){(sec.projects||[]).forEach(function(p){if(!_isShell(p)&&monthsMap[p.name])p.project_month=monthsMap[p.name];});});
        (projects||[]).forEach(function(p){if(!_isShell(p)&&monthsMap[p.name])p.project_month=monthsMap[p.name];});
      }
    }catch(e){
      // API 挂了才回退到 localStorage
      try{
        var saved = JSON.parse(localStorage.getItem('wb_project_months')||'{}');
        (allSections||[]).forEach(function(sec){(sec.projects||[]).forEach(function(p){if(!_isShell(p)&&saved[p.name])p.project_month=saved[p.name];});});
        (projects||[]).forEach(function(p){if(!_isShell(p)&&saved[p.name])p.project_month=saved[p.name];});
      }catch(e2){}
    }
    updateDepartmentFilter();
    // 先渲染真实数据，再揭开骨架遮罩，避免中间闪一下空白
    renderDashboard();
    hideProjectsSkeleton();
    updateLightLists();
    // 预填查剪辑缓存（searchEpisodeEditor 复用，避免每次点击都重复请求 /api/projects）
    window.__projectsCache = flat;
    await loadAllEpisodeSummary();
  }catch(e){
    hideProjectsSkeleton();
    $('statsRow').innerHTML='<div style="color:var(--red);padding:20px;">加载失败: '+e.message+'</div>';
  }finally{ _projectsLoading = false; }
}
async function scanProjects(){try{toast('正在扫描...','info');const r=await api('POST','/api/scan');toast((r&&r.message)||'扫描完成','success');await loadProjects()}catch(e){toast('扫描失败: '+e.message,'error')}}

// 模拟点一下卡片上的「刷新进度」按钮（按项目名定位卡片，再找那个按钮）
// 返回 true 表示真的点到了；找不到时调用方回退到直接调函数。
function simulateRefreshButton(projectName){
  try{
    var cards = document.querySelectorAll('.card');
    for(var i=0;i<cards.length;i++){
      var tn = cards[i].querySelector('.card-title-name');
      if(!tn) continue;
      var nm = tn.getAttribute('data-project-name') || tn.textContent;
      if(nm !== projectName) continue;
      var btns = cards[i].querySelectorAll('button');
      for(var j=0;j<btns.length;j++){
        var oc = btns[j].getAttribute('onclick') || '';
        if(oc.indexOf('refreshProjectStatus') >= 0){
          btns[j].click();
          return true;
        }
      }
    }
  }catch(_){}
  return false;
}
async function onStatusChange(pname, sel){
  const newStatus = sel.value;
  const pnameEsc = pname.replace(/'/g,"\\'");
  const _oldStatus = sel.getAttribute('data-prev') || '';

  // 改成「修改中」：弹出集数选择 + 修改链接，取消则不改状态
  if(newStatus === '修改中' && typeof window.revOpenRevisionPicker === 'function'){
    sel.disabled = true;
    var _okPick = false;
    try{ _okPick = await window.revOpenRevisionPicker(pname); }catch(_e){ _okPick = false; }
    sel.disabled = false;
    if(!_okPick){
      try{ sel.value = _oldStatus; }catch(_e2){}
      toast('已取消，状态未修改', 'info');
      return;
    }
  }

  // 改为「待交付」：先让用户选交付模板（不同部门/项目模板不一样），
  // 用户取消则不改状态（回退下拉选中值）。
  var _deliveryTpl = null;
  if(newStatus === '待交付' && typeof pickDeliveryTemplate === 'function'){
    sel.disabled = true;
    try{
      _deliveryTpl = await pickDeliveryTemplate(pname);
    }catch(_e){ _deliveryTpl = null; }
    sel.disabled = false;
    if(!_deliveryTpl){
      // 取消：恢复原选中值，不提交
      try{ sel.value = _oldStatus; }catch(_e2){}
      toast('已取消交付，状态未修改', 'info');
      return;
    }
  }

  sel.disabled = true;
  sel.title = '保存中...';
  try{
    var _body = { custom_status: newStatus };
    if(_deliveryTpl) _body.delivery_template = _deliveryTpl;
    const r = await api('POST', `/api/project/${encodeURIComponent(pname)}/custom_status`, _body);
    if(r.ok){
      toast('✅ 状态已更新为: ' + (newStatus||'未设置'), 'success');
      const newCls = getBadge(newStatus).cls;
      sel.className = 'badge editable-badge ' + newCls;
      sel.disabled = (newStatus === '已完成') ? true : false;
      sel.title = '点击修改项目状态';
      // 改成"已完成"时，后端会把项目移动到 00已完成 目录并归入已完成分组，
      // 前端必须重新拉取全量数据才能让项目出现在"已完成"分组（而不是停留在原分组）
      if(newStatus === '已完成'){
        window._lastStatusChanged = pname;   // 重排后高亮该项目
        await loadProjects();
        // 已完成项目也刷一次（确认最终集数），同样用模拟点按钮
        setTimeout(function(){
          try{
            if(!simulateRefreshButton(pname)){
              if(typeof refreshProjectStatus === 'function') refreshProjectStatus(pname, null, true);
            }
          }catch(_){}
        }, 420);
        return;
      }
      // 其它状态：同步更新内存中的状态值，然后重渲染（自动排序）
      window._lastStatusChanged = pname;   // 重排后高亮该项目
      const target = (projects||[]).find(x => x.name === pname);
      if(target) target.custom_status = newStatus;
      (allSections||[]).forEach(sec => (sec.projects||[]).forEach(p => { if(p.name===pname) p.custom_status=newStatus; }));
      renderDashboard();
      // 手动改完状态：模拟点一下卡片上的「🔄 刷新进度」按钮
      // 为什么不直接调 refreshProjectStatus：那张卡片的分集摘要重绘依赖按钮点击后的完整链路，
      // 直接调函数偶尔会出现“修改预览按钮没出来”的情况（用户实际遇到）。
      // 点真实按钮走完全相同的代码路径，行为最一致。
      setTimeout(function(){
        try{
          if(!simulateRefreshButton(pname)){
            if(typeof refreshProjectStatus === 'function') refreshProjectStatus(pname, null, true);
          }
        }catch(_){}
      }, 420);
      // 状态变为"待提交审核"：自动进入审核流程（二部批量回传 / 其他部门打开成片目录+分秒帧）
      if(newStatus === '待提交审核' && typeof submitReview === 'function'){
        setTimeout(function(){ submitReview(pname); }, 300);
      }
      // 状态进入审核环节（审核中/二审中/三审中…）：除二部外的项目都要传分秒帧，
      // 没填链接就提示补填。"待提交审核"走上面的 submitReview 流程，不重复提示。
      if(newStatus.indexOf('审') >= 0 && newStatus !== '待提交审核'){
        var _p = (projects||[]).find(function(x){ return x.name === pname; });
        var _dept = _p ? (_p.department || '') : '';
        var _excluded = (typeof fmDeptExcluded === 'function')
          ? fmDeptExcluded(_dept)
          : (_dept.indexOf('二部') >= 0);   // 回退：与默认配置一致
        if(!_excluded && typeof fmEnsureLink === 'function'){
          setTimeout(function(){
            fmEnsureLink(pname).then(function(had){
              if(!had){
                toast('⚠️ 该项目还没填分秒帧链接，可以稍后在「🔗 分秒帧」板块里补', 'warning', 6000);
              }
            });
          }, 350);
        }
      }
    }else{
      toast('❌ 更新失败: ' + (r.message||''), 'error');
      // 失败回滚
      sel.value = (sel.querySelectorAll('option')[0].value);
    }
  }catch(e){
    toast('❌ 网络错误: ' + e.message, 'error');
    sel.disabled = false;
    sel.title = '点击修改项目状态';
  }
}
async function updateStatus(name,status){try{await api('POST',`/api/project/${encodeURIComponent(name)}/custom_status`,{custom_status:status});toast(`已更新 ${name} → ${status}`,'success');window._lastStatusChanged = name;await loadProjects();if(status==='待提交审核'&&typeof submitReview==='function')submitReview(name)}catch(e){toast('更新失败: '+e.message,'error')}}
async function syncMaterial(name){
  // 已在组盘上 → 只刷新状态，不重复同步
  try{
    const check = await api('POST', `/api/project/${encodeURIComponent(name)}/check_on_group`);
    if (check && check.on_group) {
      toast(`✅ "${name}" 已在组盘上，状态已刷新`, 'success');
      await loadProjects();
      return;
    }
  }catch(e){}

  if(!confirm(`确认要将 "${name}" 从制作部NAS同步到组内NAS吗？\n（首次同步可能耗时较长）`)) return;

  // 防重：同一项目已有轮询在跑则不重复启动
  window._syncPolling = window._syncPolling || {};
  window._syncPollingAt = window._syncPollingAt || {};
  // 旧锁超过 6 分钟视为失效（上次同步异常退出不会永久卡住按钮）
  if(window._syncPolling[name]){
    var _at = window._syncPollingAt[name] || 0;
    if(Date.now() - _at < 360000){
      toast('该项目正在同步中...','info');
      return;
    }
    delete window._syncPolling[name];
  }

  toast(`正在同步: ${name}...`,'info');
  window._syncPolling[name] = true;
  window._syncPollingAt[name] = Date.now();

  try{
    const r = await api('POST', `/api/sync/${encodeURIComponent(name)}`);
    if(!r || !r.ok){
      delete window._syncPolling[name];
      toast('同步失败: ' + ((r && r.message) || ''), 'error');
      return;
    }
    toast('同步已启动，请关注进度','success');
    await loadProjects();

    const syncProgId = 'sync-prog-' + name.replace(/[^a-zA-Z0-9_]/g,'_');
    let _syncDone = false;
    const _syncStart = Date.now();

    const _finish = async function(){
      if(_syncDone) return;
      _syncDone = true;
      delete window._syncPolling[name];
      toast(`✅ 同步完成: ${name}，自动进入分集`,'success');
      try{ await loadProjects(); }catch(_){}
      setTimeout(function(){ if(typeof openFenjiFor === 'function') openFenjiFor(name); }, 300);
    };

    const _pollOnce = async () => {
      if(_syncDone) return;
      try {
        const d = await api('GET', '/api/projects');
        if(_syncDone) return;
        const flat = (d.production || []).concat(d.group_all || []).concat(d.group_completed || []);
        const target = flat.find(x => x.name === name);
        if(target){
          const sp = target.sync_progress || '';
          const m = sp.match(/^(\d+)%\s*(.*)$/);
          const pct = m ? parseInt(m[1]) : 0;
          const label = m ? m[2] : sp;
          const bar = document.getElementById(syncProgId);
          if (bar) {
            const fill = bar.querySelector('.sync-fill');
            const pctEl = bar.querySelector('.sync-pct');
            const lblEl = bar.querySelector('.card-progress-text span');
            if (fill) fill.style.width = pct + '%';
            if (pctEl) pctEl.textContent = pct + '%';
            if (lblEl) lblEl.textContent = '📦 ' + (label || '同步中...');
          }
          // 只有真正 synced 才算完成（避免首次同步前 pending 被误判）
          if(target.sync_status === 'synced'){
            await _finish();
            return;
          }
          // 同步失败/中断 → 停止轮询并提示，不再空等
          if(target.sync_status === 'pending' && sp && sp.indexOf('失败') >= 0){
            _syncDone = true;
            delete window._syncPolling[name];
            toast('❌ 同步未完成: ' + sp, 'error');
            return;
          }
          // 项目还在列表里但一直 syncing：靠 /api/sync_status 的 alive 判断任务是否已死
          if(target.sync_status === 'syncing'){
            try{
              const st = await api('GET', '/api/sync_status/' + encodeURIComponent(name));
              if(st && st.ok){
                if(st.sync_status === 'synced'){ await _finish(); return; }
                if(st.alive === false){
                  _syncDone = true;
                  delete window._syncPolling[name];
                  toast('⚠️ 同步已中断（任务已停止），请重新点同步', 'warning');
                  try{ await loadProjects(); }catch(_){}
                  return;
                }
              }
            }catch(_){}
          }
        } else {
          // 项目不在列表里：直接问同步任务状态，避免列表口径变化导致永远不跳转
          try{
            const st = await api('GET', '/api/sync_status/' + encodeURIComponent(name));
            if(st && st.ok){
              if(st.sync_status === 'synced' || st.status === 'done'){
                await _finish();
                return;
              }
              // 状态还是 syncing 但后端已无活跃任务 → 同步静默死亡，立即停止
              if(st.sync_status === 'pending' && st.sync_progress && st.sync_progress.indexOf('中断') >= 0){
                _syncDone = true;
                delete window._syncPolling[name];
                toast('⚠️ 上次同步已中断，请重新点同步', 'warning');
                return;
              }
            }
          }catch(_){}
        }
      } catch(e){}
      if(_syncDone) return;
      // 超 10 分钟停止（首次同步大项目可能很久）
      if(Date.now() - _syncStart > 600000){
        delete window._syncPolling[name];
        toast('同步仍在进行中，可稍后手动刷新查看','warning');
        return;
      }
      setTimeout(_pollOnce, 2000);
    };
    setTimeout(_pollOnce, 2000);
  }catch(e){
    delete window._syncPolling[name];
    toast('同步请求失败: ' + e.message,'error');
  }
}
// 打开分秒帧：桌面版在软件内开独立窗口（登录态持久、不跳浏览器）；
// 浏览器访问时仍走新标签页。项目传进去让后端把成片目录复制到剪贴板，
// 方便在分秒帧的上传对话框里直接 Ctrl+V 定位目录。
function openFenmiaozhenWindow(url, title, project){
  if(window.__IS_DESKTOP__){
    return fetch('/api/_self/fenmiaozhen', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({url: url, title: title || '分秒帧', project: project || ''})
    }).then(function(r){ return r.json(); });
  }
  window.open(url, '_blank');
  return Promise.resolve({ok: true, external: true});
}

async function openFenmiaozhen(name){
  // 桌面版：直接切到「分秒帧」板块并定位到该项目（板块内可再开独立窗口）
  if(window.__IS_DESKTOP__ && typeof fmOpenForProject === 'function'){
    try{ await fmOpenForProject(name); return; }catch(_){}
  }
  const enc = encodeURIComponent(name);
  const setBtn = (txt, disabled) => {
    const b = document.querySelector(`button[data-fm-proj="${CSS.escape(name)}"]`);
    if(b){ b.textContent = txt; b.disabled = disabled; }
  };
  setBtn('⏳ 读取中...', true);
  try {
    let d = await fetch(`/api/fenmiaozhen/link/${enc}`).then(r => r.json());
    if (d.ok && d.has_link) {
      const _r = await openFenmiaozhenWindow(d.url, '分秒帧 - ' + name, name);
      setBtn('🔗 分秒帧', false);
      if(_r && _r.ok){
        if(_r.path_copied) toast('✅ 已打开分秒帧，成片目录路径已复制（上传时可直接 Ctrl+V 粘贴）', 'success', 5000);
        else toast('✅ 已在软件内打开分秒帧', 'success');
      }else{
        window.open(d.url, '_blank');
        toast('已在浏览器打开分秒帧', 'info');
      }
      return;
    }
    const entered = prompt('🔗 请输入该项目的分秒帧审核链接：', 'https://www.mediatrack.cn/');
    if (!entered) { setBtn('🔗 分秒帧', false); return; }
    setBtn('⏳ 保存中...', true);
    const saved = await fetch(`/api/fenmiaozhen/link/${enc}`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({url: entered})
    }).then(r => r.json());
    if (saved.ok) {
      const _r2 = await openFenmiaozhenWindow(saved.url, '分秒帧 - ' + name, name);
      setBtn('🔗 分秒帧', false);
      if(_r2 && _r2.ok){
        if(_r2.path_copied) toast('✅ 链接已保存，成片目录路径已复制（上传时可直接 Ctrl+V 粘贴）', 'success', 5000);
        else toast('✅ 链接已保存，已在软件内打开分秒帧', 'success', 4000);
      }else{
        window.open(saved.url, '_blank');
        toast('✅ 链接已保存，已在浏览器打开', 'success', 4000);
      }
    } else {
      setBtn('🔗 分秒帧', false);
      toast('❌ 保存失败: ' + (saved.msg || ''), 'error');
    }
  } catch (e) {
    setBtn('🔗 分秒帧', false);
    toast('❌ 操作失败: ' + e.message, 'error');
  }
}

// 打开分集页并定位到指定项目
// 优化：直接传 name（避免目标项目不在列表时再发一次 episodes_plan 请求），
// 并先把 Tab 切过去让页面立即有反馈，再等数据回来填下拉。
async function openFenjiFor(name){
  // 告诉 switchTab 不要自己再发一次无参加载（否则两次串行请求 → 打开卡很久）
  window._fjSkipAutoLoadUntil = Date.now() + 4000;
  switchTab('fenji');
  try{
    await loadFenjiProjects(name);
    var sel = $('fjProject');
    if(sel){ sel.value = name; }
    readFromProject();
  }catch(e){
    if(typeof toast === 'function') toast('打开分集失败: ' + (e && e.message || e), 'error');
  } finally {
    window._fjSkipAutoLoadUntil = 0;
  }
}
async function qaStartFor(name){
  switchTab('qa');
  // 调用后端获取项目目录（优先 000交付 文件夹）
  try {
    var d = await api('GET', '/api/qa/project_dir?name=' + encodeURIComponent(name));
    if (d && d.ok && d.project_path) {
      // 自动填入目录并触发扫描
      qa2SetDir(d.project_path);
      // 项目名称自动填
      if (d.project_name) $('qa2ProjectName').value = d.project_name;
      if (d.source === 'delivery') {
        toast('已自动定位到 000交付 文件夹', 'success');
      }
    } else {
      toast(d && d.message ? d.message : '未找到项目目录，请手动选择', 'warning');
    }
  } catch(e) {
    toast('获取项目目录失败: ' + e.message, 'error');
  }
}
async function editFenmiaozhenLink(name){
  const enc = encodeURIComponent(name);
  try {
    const d = await fetch(`/api/fenmiaozhen/link/${enc}`).then(r => r.json());
    const curUrl = (d.ok && d.url) ? d.url : '';
    const entered = prompt('🔗 修改分秒帧审核链接：', curUrl || 'https://www.mediatrack.cn/');
    if(!entered) return;
    const saved = await fetch(`/api/fenmiaozhen/link/${enc}`, {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({url: entered})
    }).then(r => r.json());
    if(saved.ok){
      toast('✅ 链接已更新', 'success');
    } else {
      toast('❌ 保存失败: '+(saved.msg||''), 'error');
    }
  } catch(e){
    toast('❌ 操作失败: '+e.message, 'error');
  }
}

function updateLightLists(){
  const fj=$('fjProject'),qa=$('qaProject');
  const opts='<option value="">— 选择项目 —</option>'+projects.map(p=>`<option value="${p.name}">${p.name}</option>`).join('');
  if(fj)fj.innerHTML=opts;
  if(qa)qa.innerHTML=opts;
}

/* ============ Project Detail Modal ============ */
