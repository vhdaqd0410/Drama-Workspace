// 分集分配器 30+ fj* 函数
// ===== Chips =====
function fjRenderChips(){
  const wrap = $('fjChipWrap');
  if(!wrap) return;
  if(fjPersons.length === 0){
    wrap.innerHTML = '<div style="color:var(--text-sec);font-size:12px">暂无人员，在下方添加</div>';
  } else {
    // 按角色分组排版：组长 / 卡前 / 卡后（额外人员归“其他”）
    const roleMap = window._teamRole || {};
    const order = ['组长','卡前','卡后','其他'];
    const groups = {};
    fjPersons.forEach(function(p){
      const r = roleMap[p] || '其他';
      (groups[r] = groups[r] || []).push(p);
    });
    let html = '';
    order.forEach(function(r){
      const list = groups[r];
      if(!list || !list.length) return;
      var _cls = r === '组长' ? 'ld' : (r === '卡前' ? 'c1' : (r === '卡后' ? 'c2' : 'other'));
      html += '<div class="fj-chip-group">'
        + '<div class="fj-chip-group-label fj-role-' + _cls + '">' + r + '</div>'
        + '<div class="fj-chip-group-items">'
        + list.map(function(p){
            const sel = fjSelected.includes(p) ? 'selected' : '';
            return '<div class="fj-chip ' + sel + '" onclick="fjToggle(\'' + jsq(p) + '\')" title="' + p + '">' + p + '</div>';
          }).join('')
        + '</div></div>';
    });
    wrap.innerHTML = html;
  }
  $('fjSelCount').textContent = '(已选 ' + fjSelected.length + ' 人)';
}
// 剪辑范围使用项目保存的计奖标记。fjTotal 始终是整剧集数，已分配的后段只暂存于草稿。
let fjScopeProject='', fjScopeLimit=0, fjParked={};
function fjSetProjectTotal(value){
  const input=$('fjTotal');
  input.value=Number(value)>0?value:70;
  input.dataset.suggested=Number(value)>0?'':'1';
}
function fjEffectiveTotal(){
  const total=Number($('fjTotal').value);
  return fjScopeLimit && Number.isInteger(total) && total<=100000 ? Math.min(total,fjScopeLimit) : total;
}
function fjFullDraft(){
  const draft={...fjRanges};
  for(const [person,tail] of Object.entries(fjParked)){
    const combined=[draft[person],tail].filter(Boolean).join(',');
    const parsed=FenjiCore.parseSegments(combined);
    draft[person]=parsed.invalid.length?combined:FenjiCore.numbersToRanges(parsed.nums);
  }
  return draft;
}
function fjScopeDraft(project,limit,draft){
  fjScopeProject=project;
  fjScopeLimit=[30,40].includes(Number(limit)) ? Number(limit) : 0;
  fjParked={};
  fjRanges={...draft};
  if(fjScopeLimit){
    for(const [person,raw] of Object.entries(draft)){
      const parsed=FenjiCore.parseSegments(raw);
      // 格式错误仍交给原校验，不通过压缩范围掩盖错误或重复。
      if(parsed.invalid.length)continue;
      const tail=parsed.nums.filter(n=>n>fjScopeLimit);
      if(!tail.length)continue;
      fjParked[person]=FenjiCore.numbersToRanges(tail);
      fjRanges[person]=FenjiCore.numbersToRanges(parsed.nums.filter(n=>n<=fjScopeLimit));
    }
  }
  for(const [person,r] of Object.entries(fjRanges)){
    if(r && !fjSelected.includes(person))fjSelected.push(person);
  }
  fjAnchor=null;fjPage=0;
}
function fjRenderScope(total){
  const host=$('fjScope');
  if(!host)return;
  const name=$('fjProject').value;
  const ready=!!name && name===fjScopeProject;
  const key=String(ready)+':'+fjScopeLimit;
  if(host.dataset.key!==key){
    host.dataset.key=key;
    host.innerHTML=leaderScopeButtons({leader_partial_episodes:fjScopeLimit});
    if(!ready)host.querySelectorAll('button').forEach(b=>b.disabled=true);
  }
  const valid=Number.isInteger(total)&&total>0&&total<=100000;
  $('fjScopeInfo').innerHTML=!ready?'先选择项目':(valid?'本次分配 1–'+total+' 集 · ':'')+
    (fjScopeLimit?'<b>组长半提成</b>':'组长整剧提成')+' · 点击即保存';
  const note=$('fjParkedNote');
  const parked=new Set(Object.values(fjParked).flatMap(fjParseRange));
  note.hidden=!parked.size;
  note.textContent=parked.size?'已暂存范围外的 '+parked.size+' 集分配，切回整剧可恢复。同步前原分集不变。':'';
}
function fjChooseScope(e){
  const btn=e.target.closest('[data-limit]');
  const name=$('fjProject').value;
  if(!btn || !name || name!==fjScopeProject)return;
  return saveLeaderScope({name,leader_partial_episodes:fjScopeLimit}, Number(btn.dataset.limit),btn.closest('.leader-options'));
}
function fjScopeSaved(name,limit){
  if(typeof fenjiLight!=='undefined'){
    const entry=fenjiLight.find(p=>p.name===name);
    if(entry)entry.leader_partial_episodes=limit;
  }
  if($('fjProject')?.value!==name || fjScopeProject!==name || fjScopeLimit===limit)return;
  fjScopeDraft(name,limit,fjFullDraft());
  fjRenderChips(); fjRenderHeadTail(); fjRenderTable();
}
function fjScopeFor(name){
  return (typeof fenjiLight!=='undefined' && fenjiLight.find(p=>p.name===name)?.leader_partial_episodes) || 0;
}

const fjUndoStack = [];
function fjStamp(){
  return JSON.stringify([$('fjProject').value,$('fjTotal').value,fjSelected,fjFullDraft(),fjScopeLimit]);
}
function fjRemember(){
  const stamp = fjStamp();
  if(fjUndoStack.at(-1) !== stamp) fjUndoStack.push(stamp);
  if(fjUndoStack.length>25) fjUndoStack.shift();
  if($('fjUndo')) $('fjUndo').disabled = false;
}
function fjResetUndo(){
  fjUndoStack.length = 0;
  if($('fjUndo')) $('fjUndo').disabled = true;
}
function fjUndo(){
  while(fjUndoStack.length){
    const stamp = fjUndoStack.pop();
    if(stamp===fjStamp()) continue;
    const [project,total,people,ranges] = JSON.parse(stamp);
    if(project!==$('fjProject').value){ fjResetUndo(); break; }
    fjSelected=people; $('fjTotal').value=total;
    fjScopeDraft(project,fjScopeLimit,ranges);
    fjRenderChips(); fjRenderHeadTail(); fjRenderTable(); fjSaveSession();
    break;
  }
  $('fjUndo').disabled = !fjUndoStack.length;
}
function fjUseTeam(people){
  fjRemember();
  fjSelected = [...new Set(people)];
  fjRanges = Object.fromEntries(Object.entries(fjRanges).filter(([p])=>fjSelected.includes(p)));
  fjRenderChips(); fjRenderHeadTail(); fjRenderTable(); fjSaveSession();
}
function fjToggle(p){
  fjUseTeam(fjSelected.includes(p) ? fjSelected.filter(n=>n!==p) : fjSelected.concat(p));
}
function fjSelectAll(){ fjUseTeam(fjPersons); }
function fjClearAll(){ fjUseTeam([]); }

// 新成员优先接手空缺。没有新成员时每次补给当前集数最少的人。
function fjAllocateMissing(){
  const check = fjUpdateValidation();
  if(check.error) return toast(check.error,'error');
  if(!fjSelected.length || !check.missing.length) return toast('请先选人并确认有空缺集数','info');
  fjRemember();
  const all = fjSelected.map(p=>({p,eps:fjParseRange(fjRanges[p])}));
  const empty = all.filter(v=>!v.eps.length);
  const pool = empty.length ? empty : all;
  const counts = pool.map(v=>v.eps.length);
  for(const ep of check.missing) counts[counts.indexOf(Math.min(...counts))]++;
  let offset = 0;
  pool.forEach(({p,eps},i)=>{
    const n = counts[i]-eps.length;
    if(n) fjRanges[p] = fjEpsToRangeStr(eps.concat(check.missing.slice(offset,offset+n)));
    offset+=n;
  });
  fjRenderTable(); fjSaveSession();
  toast('已补齐 '+offset+' 集，原有集数归属已保留','success');
}

async function fjLoadPersonTemplates(){
  try{
    const d = await api('GET', '/api/fenji/person_templates');
    if(d && d.ok && d.templates) fjPersonTemplates = d.templates || {};
    fjRenderPersonTplSelect();
  }catch(_){ fjPersonTemplates = {}; }
}
function fjRenderPersonTplSelect(){
  const sel = $('fjPersonTplSelect');
  if(!sel) return;
  const names = Object.keys(fjPersonTemplates);
  sel.innerHTML = '<option value="">— 人员模板 —</option>' +
    names.map(n => `<option value="${n}">${n} (${(fjPersonTemplates[n]||[]).length}人)</option>`).join('');
  const count = $('fjPersonTplCount');
  if(count) count.textContent = `共 ${names.length} 个模板`;
}
function fjApplyPersonTemplate(){
  const sel = $('fjPersonTplSelect');
  if(!sel || !sel.value){ toast('请选择模板','warning'); return; }
  const persons = fjPersonTemplates[sel.value] || [];
  if(!persons.length){ toast('模板为空','warning'); return; }
  // 应用模板：把人员加入 fjPersons，并按模板顺序勾选
  persons.forEach(p => { if(!fjPersons.includes(p)) fjPersons.push(p); });
  fjSave(FJ_KEY_PERSONS, fjPersons);
  fjUseTeam(persons);
  toast(`👥 已应用人员模板「${sel.value}」(${fjSelected.length}人)`,'success');
}
async function fjSavePersonTemplate(){
  if(!fjSelected.length){ toast('请先勾选人员再保存模板','warning'); return; }
  const name = prompt('给这个人员模板起个名字：');
  if(!name || !name.trim()) return;
  const tplName = name.trim();
  try{
    const d = await api('POST', '/api/fenji/person_templates', { name: tplName, persons: fjSelected.slice() });
    if(d && d.ok){
      fjPersonTemplates = d.templates || {};
      fjRenderPersonTplSelect();
      toast(`✅ 已保存人员模板「${tplName}」(${fjSelected.length}人)`,'success');
    } else { toast(d && d.msg || '保存失败','error'); }
  }catch(e){ toast('保存失败: '+e.message,'error'); }
}
async function fjDeletePersonTemplate(){
  const sel = $('fjPersonTplSelect');
  if(!sel || !sel.value){ toast('请选择要删除的模板','warning'); return; }
  if(!confirm(`删除人员模板「${sel.value}」？`)) return;
  try{
    const d = await api('DELETE', '/api/fenji/person_templates', { name: sel.value });
    if(d && d.ok){ fjPersonTemplates = d.templates || {}; fjRenderPersonTplSelect(); toast('已删除','info'); }
  }catch(_){}
}
function fjAddPerson(){
  const input = $('fjNewPerson');
  const v = (input.value||'').trim();
  if(!v) return;
  if(fjPersons.includes(v)){ toast('已存在','warning'); input.value=''; return; }
  fjRemember();
  fjPersons.push(v);
  // 手动人员单独记录，团队重建时保留
  try{
    var _man = JSON.parse(localStorage.getItem('wb_fj_manual') || '[]');
    if(!Array.isArray(_man)) _man = [];
    if(_man.indexOf(v) < 0) _man.push(v);
    localStorage.setItem('wb_fj_manual', JSON.stringify(_man));
    window._fjManual = _man;
  }catch(e){}
  fjSave(FJ_KEY_PERSONS, fjPersons);
  input.value = '';
  // 新增人员默认自动勾选，直接进入分配顺序，避免"加了却没反应"
  if(!fjSelected.includes(v)) fjSelected.push(v);
  fjRenderChips();
  fjRenderHeadTail();
  fjRenderTable();
  fjUpdateValidation();
  fjSaveSession();
  toast('已添加并选中：'+v, 'success');
}

// ===== Head/Tail =====
function fjRenderHeadTail(){
  const on = $('fjHeadTailOn').checked;
  $('fjHeadTailPerson').style.display = on ? '' : 'none';
  $('fjHeadTailNum').style.display = on ? '' : 'none';
  const sel = $('fjHeadTailPerson');
  if(sel){
    const cur = sel.value;
    sel.innerHTML = '<option value="">选一位...</option>' + fjSelected.map(p => `<option value="${p}">${p}</option>`).join('');
    if(cur) sel.value = cur;
  }
}

// ===== Assign =====
function fjAssign(){
  const total = fjEffectiveTotal();
  if(!Number.isInteger(total) || total > 100000 || total <= 0){ toast('请填写总集数','warning'); return; }
  if(fjSelected.length === 0){ toast('请先选择剪辑师','warning'); return; }

  const htOn = $('fjHeadTailOn').checked;
  const htPerson = $('fjHeadTailPerson').value;
  const htNum = Number($('fjHeadTailNum').value);

  if(htOn && !htPerson){ toast('请选择头尾分的剪辑师','warning'); return; }

  // 按勾选顺序分配（fjSelected 顺序）；顺序可在下方表格用 ↑↓ 调整
  if(htOn && (!Number.isInteger(htNum) || htNum<1 || 2*htNum>=total || fjSelected.length<2)){
    return toast('头尾分配需要至少两人，并为中间集数留出空间','warning');
  }
  if(total-(htOn?2*htNum:0)<fjSelected.length-(htOn?1:0)) return toast('可分配的集数少于人数，请减少人员或头尾集数','warning');
  fjRemember();
  fjRanges = {};
  let persons = fjSelected.slice();
  let startEp = 1, endEp = total;

  if(htOn){
    // Head + tail go to htPerson
    fjRanges[htPerson] = `${startEp}-${htNum},${total-htNum+1}-${total}`;
    persons = persons.filter(p => p !== htPerson);
    startEp = htNum + 1;
    endEp = total - htNum;
    if(startEp > endEp){ toast('头尾集数过多，中间没有空间','error'); return; }
  } else {
    fjRanges = {};
  }

  // Remaining persons split middle
  if(persons.length > 0){
    const segLen = endEp - startEp + 1;
    const per = Math.floor(segLen / persons.length);
    const rem = segLen % persons.length;
    let cur = startEp;
    persons.forEach((p, i) => {
      const sz = per + (i < rem ? 1 : 0);
      fjRanges[p] = `${cur}-${cur + sz - 1}`;
      cur += sz;
    });
  }

  fjRenderTable();
  fjUpdateValidation();
  toast('⚡ 分配完成','success');
  fjSaveSession();
  fjMaybeSaveHist();
}

// ===== Table =====
function fjRenderTable(){
  const body = $('fjAllocBody');
  const empty = $('fjTableEmpty');
  // 表格显示列表 = 已勾选的人（按勾选顺序，含尚未分配集数的）+ 已分配但未勾选的人
  // 注意：fjOrderedPersons 只含已分配的人（供对齐/导出用），表格用 fjDisplayList
  const names = fjDisplayList();
  if(names.length === 0){
    body.innerHTML = ''; fjUpdateValidation();
    empty.style.display = '';
    $('fjPreview').innerHTML = '<div style="color:var(--text-sec);text-align:center;padding:40px">完成分配后将在此显示预览</div>';
    $('fjStats').innerHTML = '';
    return;
  }
  empty.style.display = 'none';
  body.innerHTML = names.map((name, i) => {
    const rng = fjRanges[name] || '';
    const len = fjRangeToCount(rng);
    const escaped = jsq(name);
    const upDis = i === 0 ? 'disabled' : '';
    const dnDis = i === names.length - 1 ? 'disabled' : '';
    return `<div class="fj-row">
      <div class="idx">${i+1}</div>
      <div>${escHtml(name)}</div>
      <input class="range-input" value="${escHtml(rng)}" data-person="${escHtml(name)}" onfocus="fjBeginEdit('${escaped}')"
             oninput="fjOnRangeLive('${escaped}', this.value)"
             onblur="fjOnRangeBlur('${escaped}')">
      <input type="number" value="${len}" min="0" data-person="${escHtml(name)}" onfocus="fjBeginEdit('${escaped}')" ${!fjIsSingleSegment(rng)?'disabled title="请直接编辑分段范围"':''}
             oninput="fjOnLenLive('${escaped}', this.value)"
             onblur="fjOnLenBlur('${escaped}')">
      <div class="row-actions">
        <button ${upDis} onclick="fjMoveRow('${escaped}',-1)" title="上移（与上一位交换分集）">↑</button>
        <button ${dnDis} onclick="fjMoveRow('${escaped}',1)" title="下移（与下一位交换分集）">↓</button>
        <button onclick="fjOpenSegModal('${escaped}')" title="多段编辑">⛓</button>
        <button onclick="fjAutoAlignFrom('${escaped}')" title="从此人起自动连续对齐">🔗</button>
        <button class="danger" onclick="fjRemovePerson('${escaped}')">✕</button>
      </div>
    </div>`;
  }).join('');
  fjRenderPreview();
  fjUpdateValidation();
}
function fjRangeToCount(rng){ return fjParseRange(rng).length; }
let fjEditingRange=null;
function fjBeginEdit(person){
  fjRemember();
  fjEditingRange={person,value:fjRanges[person]||''};
}
function fjOnRangeLive(person, val){
  fjRanges[person] = val;
  // 找到当前行（通过包含这个 input 的 row 元素），只更新同一行的"长度"数字，不重建 DOM
  fjUpdateRowLen(val);
  fjUpdateValidation();
  fjRenderPreview();
}
function fjUpdateRowLen(val){
  // 从事件对象获取当前焦点行 —— 用 document.activeElement 定位
  const el = document.activeElement;
  if(!el || !el.classList || !el.classList.contains('range-input')) return;
  const row = el.closest('.fj-row');
  if(!row) return;
  const numInput = row.querySelector('input[type="number"]');
  if(numInput) numInput.value = fjRangeToCount(val);
}
function fjOnRangeBlur(person){
  const edited=fjEditingRange;
  fjEditingRange=null;
  if(edited?.person===person && edited.value!==(fjRanges[person]||'')){
    const next=FenjiCore.alignFollowing(fjRanges,fjDisplayList(),person,fjEffectiveTotal());
    if(next.error) toast(next.error,'warning');
    else{
      fjRanges=next.ranges;
      for(const row of document.querySelectorAll('#fjAllocBody .range-input')){
        const value=fjRanges[row.dataset.person]||'';
        row.value=value;
        row.closest('.fj-row').querySelector('input[type=number]').value=fjRangeToCount(value);
      }
    }
    fjUpdateValidation();fjRenderPreview();
  }
  // 失焦不重排其他人的分段，也不替换 DOM 吞掉接下来的点击。
  const row = Array.from(document.querySelectorAll('#fjAllocBody .range-input')).find(el=>el.dataset.person===person);
  if(row) row.closest('.fj-row').querySelector('input[type=number]').disabled = !fjIsSingleSegment(fjRanges[person]);
  fjSaveSession();
}
function fjOnLenLive(person, lenStr){
  const len = parseInt(lenStr) || 0;
  let curStart = fjGetStartEpisode(fjRanges[person]) || 1;
  if(!(fjRanges[person]||'').trim()){
    const order=fjDisplayList(), occupied=new Set();
    curStart=1;
    for(const previous of order.slice(0,order.indexOf(person))){
      const parsed=FenjiCore.parseSegments(fjRanges[previous]);
      parsed.nums.forEach(n=>occupied.add(n));
      if(parsed.segments.length){
        const segment=parsed.segments[0].split('-').map(Number);
        curStart=Math.max(curStart,(segment[1]||segment[0])+1);
      }
    }
    while(occupied.has(curStart))curStart++;
  }
  fjRanges[person] = len ? `${curStart}-${curStart + len - 1}` : '';
  const row = document.activeElement?.closest('.fj-row');
  if(row) row.querySelector('.range-input').value=fjRanges[person];
  fjUpdateValidation();
  fjRenderPreview();
}
function fjOnLenBlur(person){ fjOnRangeBlur(person); }
function fjIsSingleSegment(rangeStr){
  const s = (rangeStr||'').trim();
  return /^(\d+-\d+|\d+)$/.test(s);
}
function fjRemovePerson(person){
  fjUseTeam(fjSelected.filter(n=>n!==person));
  toast('已移除 '+person+'，可补齐空缺或撤销','info');
}
function fjAutoAlignFrom(person){
  const ordered = fjOrderedPersons();
  const idx = ordered.indexOf(person);
  if(idx < 0) return;
  // 这个人自己保留原样，从他后面那个人开始对齐
  fjAutoAlignImpl(ordered, idx + 1);
}
// 把集号数组转为范围字符串（连续段合并）
function fjEpsToRangeStr(eps){
  eps = (eps||[]).slice().sort((a,b)=>a-b);
  if(eps.length === 0) return '';
  const parts = []; let st = eps[0], prev = eps[0];
  for(let i=1;i<eps.length;i++){
    if(eps[i] === prev+1){ prev = eps[i]; }
    else { parts.push(st===prev?`${st}`:`${st}-${prev}`); st = prev = eps[i]; }
  }
  parts.push(st===prev?`${st}`:`${st}-${prev}`);
  return parts.join(',');
}
// 对齐实现：前 startIdx 人保留不动，其余人保持长度，
// 依次填入"未被占用"的集号空隙（考虑多段已分集数）。
// startIdx=0 表示全部重排（从 1 开始连续）。
function fjFillGaps(ordered, startIdx){
  const total = fjEffectiveTotal();
  if(!Number.isInteger(total) || total<1 || total>100000) return false;
  if(ordered.some(p=>FenjiCore.parseSegments(fjRanges[p]).invalid.length)) return toast('请先修正分段格式','error');
  const next = {...fjRanges};
  const occupied = new Set();
  let cursor = 1;
  if(startIdx > 0){
    // 保留前 startIdx 人，其占用集号计入 occupied
    for(let i=0;i<startIdx;i++){
      fjParseRange(fjRanges[ordered[i]]).forEach(ep => occupied.add(ep));
    }
    // 起点：从保留的最后一人"起始集号"开始扫描，
    // 而非其末尾+1 —— 多段人段间的空隙会被后面人优先填补
    cursor = fjGetStartEpisode(fjRanges[ordered[startIdx-1]]);
    if(cursor < 1) cursor = 1;
  }
  for(let i=startIdx;i<ordered.length;i++){
    const p = ordered[i];
    const len = fjRangeToCount(fjRanges[p]);
    if(len <= 0) continue;
    const picked = [];
    let scan = cursor;
    while(picked.length < len && scan <= total){
      if(!occupied.has(scan)) picked.push(scan);
      scan++;
    }
    if(picked.length < len){
      toast(`对齐时 ${p} 找不到足够空位（需 ${len} 集）`, 'warning');
      return false;
    }
    next[p] = fjEpsToRangeStr(picked);
    picked.forEach(e => occupied.add(e));
    cursor = picked[picked.length-1] + 1;
  }
  fjRemember(); fjRanges=next; return true;
}
function fjAutoAlignAll(){
  const ordered = fjOrderedPersons();
  if(ordered.length === 0) return;
  if(!fjFillGaps(ordered, 0)) return;
  fjRenderTable();
  fjUpdateValidation();
  fjSaveSession();
  toast('🔗 全部已对齐为连续', 'success');
}
function fjAutoAlignImpl(ordered, startIdx){
  if(startIdx <= 0 || startIdx >= ordered.length) return;
  if(!fjFillGaps(ordered, startIdx)) return;
  fjRenderTable();
  fjUpdateValidation();
  fjSaveSession();
}
function fjGetEndEpisode(rangeStr){
  const eps = fjParseRange(rangeStr).sort((a,b)=>a-b);
  return eps[eps.length - 1] || 1;
}
function fjGetStartEpisode(rangeStr){
  const eps = fjParseRange(rangeStr).sort((a,b)=>a-b);
  return eps[0] || 1;
}
// 分配/对齐顺序 = 勾选顺序（fjSelected）。供对齐/导出用（只含已分配的人）。
function fjOrderedPersons(){
  const inRanges = Object.keys(fjRanges);
  const ordered = fjSelected.filter(p => inRanges.includes(p));
  return ordered.concat(inRanges.filter(p => !fjSelected.includes(p)));
}
// 表格显示顺序：已勾选的人（含尚未分配集数的，按勾选顺序）+ 已分配但未勾选的人
function fjDisplayList(){
  const sel = fjSelected.slice();
  const extra = Object.keys(fjRanges).filter(p => !sel.includes(p));
  return sel.concat(extra);
}
// 表格行上下移动：与相邻人员交换位置（有分集则一起交换），直观调整分配顺序
function fjMoveRow(person, dir){
  const list = fjDisplayList();
  const i = list.indexOf(person);
  if(i < 0) return;
  const j = i + dir;
  if(j < 0 || j >= list.length) return;
  fjRemember();
  const other = list[j];
  // 1) 交换两人的分集（任一方可能尚未分配）
  const tmp = fjRanges[person];
  if(Object.prototype.hasOwnProperty.call(fjRanges, other)) fjRanges[person] = fjRanges[other];
  else delete fjRanges[person];
  if(tmp !== undefined) fjRanges[other] = tmp;
  else delete fjRanges[other];
  // 2) 交换显示顺序，并让显示顺序 = 勾选顺序
  list[i] = other; list[j] = person;
  const listSet = new Set(list);
  const rest = fjSelected.filter(p => !listSet.has(p));
  fjSelected = list.concat(rest);
  fjSave(FJ_KEY_PERSONS, fjPersons);
  fjRenderChips();
  fjRenderTable();
  fjUpdateValidation();
  fjSaveSession();
}
function fjParseRange(s){ return FenjiCore.rangeToNumbers(s); }
function fjUpdateValidation(){
  const total = fjEffectiveTotal();
  fjRenderScope(total);
  const result = FenjiCore.inspect(fjRanges,total);
  const {assign,missing,error,problems} = result;
  if(document.getElementById('fjMap')) fjDrawMap(result,total);
  const box = $('fjValidation');
  const n = Object.keys(assign).length;
  const gaps = FenjiCore.numbersToRanges(missing);
  box.style.display = (fjSelected.length || n || error) ? 'block':'none';
  box.className = 'validation-box '+(error || missing.length?'err':'ok');
  box.textContent = [
    error, `已分配 ${n}/${total} 集`,missing.length ? `缺 ${missing.length} 集（${gaps}）` : error ? '' : '无遗漏或重叠'
  ].filter(Boolean).join(' · ');
  if($('fjFill')) $('fjFill').disabled = !!error || !missing.length || !fjSelected.length;
  document.querySelectorAll('#fjAllocBody .range-input').forEach(el=>{
    const msg = problems.get(el.dataset.person);
    el.setAttribute('aria-invalid',String(!!msg));
    el.title = msg || '支持多段，例如 1-4、9、15-19';
    el.closest('.fj-row').classList.toggle('fj-conflict',!!msg);
  });
  return result;
}
function fjCheckedPlan(allowPartial=false){
  if($('fjScope') && $('fjProject').value!==fjScopeProject){
    toast('请等待项目加载完成，或重新从项目读取','warning');return null;
  }
  if(typeof scopeSaving!=='undefined' && scopeSaving){
    toast('正在保存剪辑范围，请稍候','info');return null;
  }
  const {assign,error,missing} = fjUpdateValidation();
  if(error){
    toast(error,'error');
    document.querySelector('#fjAllocBody [aria-invalid=true]')?.focus();
    return null;
  }
  if(!Object.keys(assign).length){ toast('请先完成分配','warning'); return null; }
  if(!allowPartial && missing.length && !confirm('尚缺第 '+FenjiCore.numbersToRanges(missing)+' 集。继续使用不完整的分配？同步会替换原有分集。')) return null;
  return assign;
}

function fjRenderPreview(){
  const byEditor = Object.create(null);
  Object.entries(fjRanges).forEach(([p,r]) => {
    fjParseRange(r).forEach(ep => {
      if(!byEditor[p]) byEditor[p] = [];
      byEditor[p].push(ep);
    });
  });
  const names = Object.keys(byEditor);
  if(names.length === 0){ $('fjPreview').innerHTML = '<div style="color:var(--text-sec);text-align:center;padding:40px">完成分配后将在此显示预览</div>'; return; }

  let html = '<div style="display:grid;grid-template-columns:100px 1fr 60px;gap:10px;padding:8px;background:#f5f5f7;border-radius:6px;font-size:12px;font-weight:600;color:var(--text-sec);margin-bottom:6px">';
  html += '<div>剪辑师</div><div>集数</div><div>数量</div></div>';

  const total = fjEffectiveTotal();
  const maxPer = Math.max(...names.map(n => byEditor[n].length), 1);
  const colors = ['#0071e3','#34c759','#ff9f0a','#af52de','#ff2d55','#5ac8fa','#ffcc00','#ff3b30'];

  names.forEach((name, idx) => {
    const eps = byEditor[name].slice().sort((a,b)=>a-b);
    const ranges = []; let s = eps[0], prev = eps[0];
    for(let i=1;i<eps.length;i++){ if(eps[i]===prev+1) prev=eps[i]; else { ranges.push(s===prev?`${s}`:`${s}-${prev}`); s=prev=eps[i]; } }
    ranges.push(s===prev?`${s}`:`${s}-${prev}`);
    const pct = total > 0 ? (eps.length / total * 100) : 0;
    const color = colors[idx % colors.length];

    html += `<div style="display:grid;grid-template-columns:100px 1fr 60px;gap:10px;align-items:center;padding:8px 10px;border-bottom:1px solid #f0f0f0;font-size:13px">`;
    html += `<div style="font-weight:600;color:${color}">${escHtml(name)}</div>`;
    html += `<div style="font-family:Menlo,Consolas,monospace;color:var(--text-sec)">${ranges.join(', ')}</div>`;
    html += `<div style="text-align:right;font-weight:600">${eps.length}</div></div>`;

    // Stat bar
    const barW = Math.max(4, eps.length / total * 100);
  });

  $('fjPreview').innerHTML = html;

  // Stats bars
  let stats = '<div style="font-size:12px;font-weight:600;color:var(--text-sec);margin-bottom:6px">📊 工作量分布</div>';
  names.forEach((name, idx) => {
    const n = byEditor[name].length;
    const pct = total > 0 ? n / total * 100 : 0;
    const color = colors[idx % colors.length];
    stats += `<div class="fj-stat-bar"><div class="bar-label">${name}</div><div class="bar-track"><div class="bar-fill" style="width:${pct}%;background:${color}"></div></div><div class="bar-count">${n}集</div></div>`;
  });
  $('fjStats').innerHTML = stats;
}

// 过滤项目下拉（按名称/编号搜索）
function fjFilterProject(q){
  const kw = (q||'').trim().toLowerCase();
  const savedVal = $('fjProject').value;
  const list = (Array.isArray(fenjiLight) ? fenjiLight : []).filter(p => {
    if(!kw) return true;
    return (p.name||'').toLowerCase().includes(kw) || (p.id||p.project_id||'').toLowerCase().includes(kw);
  });
  $('fjProject').innerHTML = '<option value="">— 选择项目 —</option>' +
    list.map(p => `<option value="${p.name}">${p.name} (${p.total_episodes||'?'}集)</option>`).join('');
  // 搜索只过滤选项，直到真正选中别的项目才切换草稿。
  if(savedVal){
    if(!list.some(p=>p.name===savedVal))$('fjProject').add(new Option(savedVal,savedVal),1);
    $('fjProject').value=savedVal;
  }
  if(kw){
    const cnt = list.length;
    // 在下拉里给个计数提示（通过 title）
    $('fjProject').title = cnt ? `匹配 ${cnt} 个项目` : '无匹配项目';
  }
}

// 获取当前选中项目的完整路径（group_path 优先，其次 production_path）
async function fjGetProjectPath(){
  const name = $('fjProject').value;
  if(!name) return '';
  // 先从 fenjiLight 找已带的 path 字段
  if(Array.isArray(fenjiLight)){
    const hit = fenjiLight.find(p => p.name === name);
    if(hit && (hit.path || hit.group_path || hit.production_path)) return hit.path || hit.group_path || hit.production_path;
  }
  try{
    const d = await api('GET', `/api/project/${encodeURIComponent(name)}`);
    if(d && d.ok && d.project){
      const p = d.project;
      return p.group_path || p.production_path || name;
    }
  }catch(e){}
  return name;
}

function fjCopyResult(){
  if(!fjCheckedPlan(true)) return;
  const byEditor = Object.create(null);
  Object.entries(fjRanges).forEach(([p,r]) => {
    fjParseRange(r).forEach(ep => {
      if(!byEditor[p]) byEditor[p] = [];
      byEditor[p].push(ep);
    });
  });
  let txt = '';
  Object.entries(byEditor).forEach(([name, eps]) => {
    eps.sort((a,b)=>a-b);
    const ranges = []; let s = eps[0], prev = eps[0];
    for(let i=1;i<eps.length;i++){ if(eps[i]===prev+1) prev=eps[i]; else { ranges.push(s===prev?`${s}`:`${s}-${prev}`); s=prev=eps[i]; } }
    ranges.push(s===prev?`${s}`:`${s}-${prev}`);
    txt += `${name}：${ranges.join(', ')}\n`;
  });
  if(!txt){ toast('没有可复制的内容','warning'); return; }
  // 前置项目路径 + 名称
  fjGetProjectPath().then(function(path){
    const header = path ? `${path}\n` : '';
    const full = header + '\n' + txt;
    Promise.resolve().then(()=>navigator.clipboard.writeText(full.trim())).then(() => toast('📋 已复制到剪贴板','success')).catch(() => {
      const ta = document.createElement('textarea'); ta.value = full.trim(); document.body.appendChild(ta); ta.select();
      let copied=false;
      try{ copied=document.execCommand('copy'); }finally{ ta.remove(); }
      toast(copied?'已复制':'复制失败，请手动复制预览',copied?'success':'warning');
    });
  });
}

// ===== Seg Modal =====
let fjSegState = { person: '', ranges: [] };
function fjOpenSegModal(person){
  fjSegState.person = person;
  fjSegState.ranges = (fjRanges[person]||'').split(/[,，、;；+]/).map(s => s.trim()).filter(Boolean);
  if(fjSegState.ranges.length === 0) fjSegState.ranges.push('');
  $('fjSegPerson').textContent = person;
  fjRenderSegList();
  $('fjSegModal').style.display = 'flex';
}
function fjCloseSegModal(){ $('fjSegModal').style.display = 'none'; }
function fjRenderSegList(){
  $('fjSegList').innerHTML = fjSegState.ranges.map((r,i) => `<div class="fj-seg-row">
    <input placeholder="如 1-10 或 15" value="${escHtml(r)}" oninput="fjSegState.ranges[${i}]=this.value">
    <button onclick="fjDelSegRow(${i})">✕</button>
  </div>`).join('');
}
function fjAddSegRow(){ fjSegState.ranges.push(''); fjRenderSegList(); }
function fjDelSegRow(i){ fjSegState.ranges.splice(i,1); if(fjSegState.ranges.length===0) fjSegState.ranges.push(''); fjRenderSegList(); }
function fjConfirmSeg(){
  const clean = fjSegState.ranges.map(s => s.trim()).filter(Boolean);
  // Validate
  const raw = clean.join(',');
  const checked = FenjiCore.inspect({...fjRanges,[fjSegState.person]:raw},fjEffectiveTotal());
  if(checked.problems.has(fjSegState.person)) return toast(checked.problems.get(fjSegState.person),'error');
  fjRemember();
  fjRanges[fjSegState.person] = FenjiCore.parseSegments(raw).segments.join(',');
  fjCloseSegModal();
  fjRenderTable();
  fjUpdateValidation();
  fjSaveSession();
}

// ===== History =====
function fjRenderHistSelect(){
  const sel = $('fjHistSelect');
  if(!sel) return;
  sel.innerHTML = '<option value="">— 从历史载入 —</option>' +
    fjHist.slice(0,20).map((h,i) => {
      const label = (h.name || h.path || h.time || '?').substring(0,30);
      return `<option value="${i}">${label} (${h.total||'?'}集)</option>`;
    }).join('');
  const list = $('fjHistList');
  if(list) fjRenderHistList();
  const count = $('fjHistCount');
  if(count) count.textContent = `共 ${fjHist.length} 条记录`;
}
function fjOpenHistList(){ fjRenderHistList(); $('fjHistModal').style.display = 'flex'; }
function fjRenderHistList(){
  const q = ($('fjHistSearch')?.value || '').toLowerCase();
  const list = $('fjHistList');
  if(!list) return;
  const items = fjHist.map((h,i) => ({h,i})).filter(({h}) => {
    if(!q) return true;
    return (h.name||'').toLowerCase().includes(q) || (h.path||'').toLowerCase().includes(q);
  });
  list.innerHTML = items.length === 0
    ? '<div style="padding:30px;text-align:center;color:var(--text-sec)">暂无历史记录</div>'
    : items.map(({h,i}) => {
        const assignStr = Object.entries(h.assign||{}).map(([p,r]) => `${p}(${r})`).join(', ');
        return `<div class="fj-hist-item">
          <div class="hi-time">${h.time||''}</div>
          <div class="hi-name" onclick="document.getElementById('fjHistModal').style.display='none';fjRestoreHistEntry(fjHist[${i}])">
            ${h.name||h.path||'未命名'} <span style="color:var(--text-sec);font-size:11px">· ${h.total||'?'}集 · ${assignStr.substring(0,40)}</span>
          </div>
          <button class="hi-del" onclick="fjDelHist(${i})">✕</button>
        </div>`;
      }).join('');
}
function fjRestoreHist(idx){
  const h = fjHist[parseInt(idx)];
  if(!h) return;
  fjRestoreHistEntry(h);
  fjHistSelect = h;
}
function fjRestoreHistEntry(h){
  // 恢复历史分配；但不覆盖团队剪辑师列表（离职者不再带回来）
  const ranges = h.assign || {};
  const _known = (typeof fjPersons !== 'undefined' && fjPersons) ? fjPersons : [];
  const _keep = function(p){ return !_known.length || _known.indexOf(p) >= 0; };
  fjRanges = {};
  Object.keys(ranges).forEach(function(p){ if(_keep(p)) fjRanges[p] = ranges[p]; });
  // 勾选顺序按起始集号排序，表格/分配顺序直观
  fjSelected = Object.keys(fjRanges).sort(
    (a, b) => fjGetStartEpisode(fjRanges[a]) - fjGetStartEpisode(fjRanges[b]));
  const projSel = $('fjProject');
  if(projSel && h.path){
    // Try to match by name in select options
    for(const opt of projSel.options){
      if(opt.value === h.path || opt.value === h.name){ projSel.value = opt.value; break; }
    }
  }
  const project=projSel.value;
  if(fjAdjustMode.active && project!==fjAdjustMode.project){
    fjAdjustMode={active:false,project:''};fjRenderAdjustBar();
  }
  const entry=fenjiLight.find(p=>p.name===project);
  fjSetProjectTotal(entry?.total_episodes || (h.suggested ? 0 : h.total));
  fjResetUndo();
  fjScopeDraft(project,fjScopeFor(project),fjRanges);
  fjRenderChips();
  fjRenderHeadTail();
  fjRenderTable();
  fjUpdateValidation();
  toast(`📖 已载入历史记录: ${h.name||h.path}`,'success');
}
function fjDelHist(i){
  fjHist.splice(i,1);
  fjSave(FJ_KEY_HISTORY, fjHist);
  fjRenderHistSelect();
  fjRenderHistList();
}
function fjClearAllHist(){
  if(!confirm('确定要清空所有历史记录吗？')) return;
  fjHist = [];
  fjSave(FJ_KEY_HISTORY, fjHist);
  fjRenderHistSelect();
  fjRenderHistList();
}
function fjMaybeSaveHist(synced=false){
  if(fjSuppressSaveHist) return;
  const name = $('fjProject').value;
  const total = parseInt($('fjTotal').value) || 0;
  if(!name || total === 0) return;
  const rangesCopy = synced ? {...fjRanges} : fjFullDraft();
  const entry = {
    time: new Date().toLocaleString('zh-CN'),
    name: name,
    path: name,
    total: total,
    suggested: !!$('fjTotal').dataset?.suggested,
    assign: rangesCopy
  };
  // Remove duplicate for same project
  fjHist = fjHist.filter(h => !(h.path === name || h.name === name));
  fjHist.unshift(entry);
  // Keep max 200 entries
  if(fjHist.length > 200) fjHist = fjHist.slice(0,200);
  fjSave(FJ_KEY_HISTORY, fjHist);
  // 同步保存到后端（WebView 可能清空 localStorage）
  try{ api('PUT', '/api/settings', { fj_history: JSON.stringify(fjHist) }); }catch(_){}
  fjRenderHistSelect();
}

// 显式把当前分配保存为一条历史记录（保证入库+后端持久化）
function fjSaveHistNow(){
  const name = $('fjProject').value;
  if(!name){ toast('请先选择项目','warning'); return; }
  const total = parseInt($('fjTotal').value) || 0;
  if(Object.keys(fjRanges).length === 0){ toast('当前没有集数分配可保存','warning'); return; }
  if(total === 0){ toast('请先填写总集数','warning'); return; }
  fjMaybeSaveHist();
  // 确保后端同步成功
  api('PUT', '/api/settings', { fj_history: JSON.stringify(fjHist) }).then(() => {
    toast(`✅ 已保存历史：${name}（${Object.keys(fjRanges).length} 人）`, 'success');
  }).catch(() => {
    toast('⚠️ 已保存到本地，但后端同步失败', 'warning');
  });
  fjRenderHistSelect();
}

// ===== Session =====
function fjSaveSession(){
  try{
    const sess = {
      path: $('fjProject').value,
      total: parseInt($('fjTotal').value)||0,
      selected: fjSelected,
      ranges: fjFullDraft(),
      htOn: $('fjHeadTailOn')?.checked || false,
      htPerson: $('fjHeadTailPerson')?.value || '',
      htNum: parseInt($('fjHeadTailNum')?.value)||3,
    };
    localStorage.setItem(FJ_KEY_SESSION, JSON.stringify(sess));
    // 有分配内容时同步保存历史（手动调整也能保留）
    if(Object.keys(fjRanges).length > 0) fjMaybeSaveHist();
  }catch(e){}
}
function fjRestoreSession(){
  // 同步后的一段时间内禁止恢复：否则切回分集页时会把上一轮的分集又拉回来。
  // 上次只删了 localStorage，但只要任何一次 fjSaveSession 晚于删除执行就会复活，
  // 所以这里再加一道时间锁。
  try{
    if(window._fjNoRestoreUntil && Date.now() < window._fjNoRestoreUntil) return;
  }catch(_){}
  try{
    const raw = localStorage.getItem(FJ_KEY_SESSION);
    if(!raw) return;
    const s = JSON.parse(raw);
    if(s.path){
      const sel = $('fjProject');
      if(sel){
        // Try to match after options are loaded
        sel.value = s.path;
      }
    }
    if(s.total) $('fjTotal').value = s.total;
    if(Array.isArray(s.selected)) fjSelected = s.selected.filter(p => fjPersons.includes(p));
    if(s.ranges && typeof s.ranges === 'object'){
      // 恢复上次的集数分配；只保留仍在团队/手动名单内的人（离职者不再带回）
      fjRanges = {};
      const _allow = function(p){ return !fjPersons.length || fjPersons.indexOf(p) >= 0; };
      Object.entries(s.ranges).forEach(([p,r]) => { if(r && _allow(p)) fjRanges[p] = String(r); });
    }
    fjScopeDraft($('fjProject').value,fjScopeFor($('fjProject').value),fjRanges);
    if(s.htOn){ $('fjHeadTailOn').checked = true; fjRenderHeadTail(); }
    if(s.htPerson) setTimeout(() => { $('fjHeadTailPerson').value = s.htPerson; }, 50);
    if(s.htNum) $('fjHeadTailNum').value = s.htNum;
  }catch(e){}
}

// ===== buildAssignObj / parseRange kept from old =====
function parseRange(s){ return fjParseRange(s); }
function buildAssignObj(){ return fjCheckedPlan(); }
async function readFromProject(fromCard=false){
  const project=$('fjProject').value;if(!project){toast('请先选择项目','warning');return}
  try{
    const data=await api('GET',`/api/project/${encodeURIComponent(project)}/episodes_plan`);
    if(project!==$('fjProject').value || !data?.ok) return false;
    if(fromCard) fjResetUndo(); else fjRemember();
    const plan=data.plan||data||{};const summary=data.summary||{};
    const byEditor=Object.create(null);
    Object.entries(plan).forEach(([ep,name])=>{if(!name)return;if(!byEditor[name])byEditor[name]=[];byEditor[name].push(parseInt(ep))});
    fjRanges = {};
    // 合并团队成员到现有人员列表（不直接覆盖，避免丢掉用户手动添加的人员）
    const _team = (window._teamNames && window._teamNames.length ? window._teamNames : []);
    _team.forEach(function(n){ if(n && !fjPersons.includes(n)) fjPersons.push(n); });
    // 项目里已分配到、但已不在团队（如离职）的人：保留其分集用于查看，
    // 但不加入可选剪辑师列表（避免离职者被重新勾选）。
    const _teamSet = {};
    _team.forEach(function(n){ _teamSet[n] = 1; });
    Object.entries(byEditor).forEach(([name,eps]) => {
      if(_team.length === 0 || _teamSet[name]){
        if(!fjPersons.includes(name)) fjPersons.push(name);
      }
      eps.sort((a,b)=>a-b);
      let s=eps[0],prev=eps[0],parts=[];
      for(let i=1;i<eps.length;i++){ if(eps[i]===prev+1)prev=eps[i]; else{ parts.push(s===prev?`${s}`:`${s}-${prev}`); s=prev=eps[i]; } }
      parts.push(s===prev?`${s}`:`${s}-${prev}`);
      fjRanges[name] = parts.join(',');
    });
    // 勾选顺序按起始集号排序，表格/分配顺序直观
    fjSelected = Object.keys(fjRanges).sort(
      (a, b) => fjGetStartEpisode(fjRanges[a]) - fjGetStartEpisode(fjRanges[b]));
    fjSave(FJ_KEY_PERSONS, fjPersons);
    if(data.total_episodes || fromCard)fjSetProjectTotal(data.total_episodes);
    const entry=fenjiLight.find(p=>p.name===project);
    if(entry)entry.leader_partial_episodes=data.leader_partial_episodes||0;
    fjScopeDraft(project,data.leader_partial_episodes,fjRanges);
    fjRenderChips(); fjRenderHeadTail(); fjRenderTable(); fjUpdateValidation();
    fjSaveSession(); toast(`📥 已从 ${project} 读取分配`,'success'); return true;
  }catch(e){toast('读取失败: '+e.message,'error')}
}
// 在 Excel 追加和工作台整体替换之前核对范围和可能被替换的后段任务。
async function fjSyncPayload(project,assign,stamp,adjust=false){
  let removalConfirmed=false;
  const input=$('fjTotal'), limit=fjScopeLimit;
  const total=limit && input.dataset?.suggested ? 0 : Number(input.value);
  const body={project_name:project,total_episodes:total,assign,expected_scope:limit};
  if(limit){
    const data=await api('GET','/api/project/'+encodeURIComponent(project)+'/episodes_plan');
    if(!data?.ok || data.leader_partial_episodes!==limit || !data.plan){
      throw new Error('项目剪辑范围已变化，请重新读取后再同步');
    }
    if(stamp!==fjStamp())throw new Error('分集已变化，请重新核对');
    const tail=Object.keys(data.plan).map(Number).filter(ep=>ep>limit);
    if(tail.length && !confirm('「'+project+'」只剪前 '+limit+' 集。同步会移除原先第 '+
      FenjiCore.numbersToRanges(tail)+' 集的任务（共 '+tail.length+' 集），不删除素材。确认替换？'))return null;
    removalConfirmed=tail.length>0;
    body.previous_plan=data.plan;
  }
  if(stamp!==fjStamp())throw new Error('分集已变化，请重新核对');
  if(adjust && !removalConfirmed && !confirm('确认用当前分集替换「'+project+'」的分集，并同步到工作台？'))return null;
  return body;
}
async function syncAssign(){
  if(fjSyncBusy)return;
  const stamp=fjStamp();
  const project=$('fjProject').value;
  if(!project){toast('请先选择项目','warning');return}
  const assign=buildAssignObj(); if(!assign) return;
  if(Object.keys(assign).length===0){toast('请先分配集数','warning');return}
  fjSyncBusy=true;
  try{
    const body=await fjSyncPayload(project,assign,stamp);if(!body)return;
    toast('正在同步...','info');
    const result=await api('POST','/api/bulk/import_episodes',body);
    if(!result?.ok) throw new Error(result?.message||'未保存分配');
    if(stamp!==fjStamp()) return toast('已提交原分配，新改动尚未同步','warning');
    toast(`已同步 ${Object.keys(assign).length} 集到 ${project}`,'success');
    fjMaybeSaveHist(true);
  }catch(e){ toast('同步失败: '+e.message,'error'); return; }
  finally{fjSyncBusy=false;}
  // 同步后把分集页恢初始（用户要求：不同保留上一轮内容）
  fjResetAfterSync();
  // 问题2：同步后自动把项目状态改为"剪辑中"
  try{
    await api('POST','/api/project/'+encodeURIComponent(project)+'/custom_status',{custom_status:'剪辑中'});
  }catch(_){}
  // 问题2：跳转项目看板 + 高亮当前项目
  try{
    if(typeof jumpToProject === 'function') jumpToProject(project);
    else switchTab('dashboard');
  }catch(_){}
  await loadProjects();
}
async function openFenjiFor(name){
  // 防抖：同一项目 600ms 内只执行一次，避免轮询/多路径重复跳转导致反复弹窗
  var _key = String(name||'');
  var _now = Date.now();
  if(window._fjOpenLock && window._fjOpenLock.key === _key && (_now - window._fjOpenLock.ts) < 600){
    return;
  }
  window._fjOpenLock = { key: _key, ts: _now };
  await _openFenjiCore(name);
}
// 实际进入分集页的核心逻辑（不带防抖，供调整模式直接调用）
async function _openFenjiCore(name){
  // 标记待打开目标：让 switchTab('fenji') 跳过它的无参加载，避免覆盖目标项目
  const version=window._fjOpenVersion=(window._fjOpenVersion||0)+1;
  window._fjPendingTarget = name || '';
  fjAdjustMode = {active:false,project:''};
  fjRenderAdjustBar();
  try{
    switchTab('fenji');
    await loadFenjiProjects(name);
    if(version!==window._fjOpenVersion) return false;
    $('fjProject').value = name;
    if(!await readFromProject(true)) return false;
    fjUpdateTplBadge();
    fjUpdateTargetBadge();
    return true;
  } finally {
    if(version===window._fjOpenVersion) window._fjPendingTarget = '';
  }
}

// ===== 卡片「✏️ 调整分集」：进入分集页编辑该项目，完成后可替换并同步 =====
let fjAdjustMode = { active: false, project: '' };
async function adjustEpisodesFromCard(name){
  if(!name) return;
  // 绕过防抖，确保项目下拉与分集数据一定载入
  if(!await _openFenjiCore(name)) return;
  fjAdjustMode = { active: true, project: name };
  fjRenderAdjustBar();
  toast('✏️ 已进入调整模式，改完点「完成调整」替换并同步', 'info');
}
function fjRenderAdjustBar(){
  const bar = $('fjAdjustBar');
  if(!bar) return;
  if(fjAdjustMode.active){
    bar.style.display = 'flex';
    const el = $('fjAdjustProj');
    if(el) el.textContent = fjAdjustMode.project;
  } else {
    bar.style.display = 'none';
  }
}
function fjCancelAdjust(){
  fjAdjustMode = { active: false, project: '' };
  fjRenderAdjustBar();
  toast('已退出调整模式', 'info');
}
// 完成调整：用当前分集替换该项目分集，并同步到工作台 + 刷新卡片面板
async function fjFinishAdjust(){
  if(fjSyncBusy)return;
  const project = fjAdjustMode.project || $('fjProject').value;
  if(!project || project!==$('fjProject').value) return toast('项目已变更，请重新打开分集调整','warning');
  const stamp=fjStamp();
  const assign = buildAssignObj(); if(!assign) return;
  if(Object.keys(assign).length === 0){ toast('当前没有分集数据可替换','warning'); return; }

  fjSyncBusy=true;
  try{
    const body=await fjSyncPayload(project,assign,stamp,true);if(!body)return;
    toast('⏳ 正在替换并同步...', 'info');
    // 1) 覆盖式替换项目分集（import_episodes 为整体覆盖 episode_plan）
    const result=await api('POST','/api/bulk/import_episodes',body);
    if(!result?.ok) throw new Error(result?.message||'未保存分配');
    // 2) 清缓存 + 刷新卡片面板（分集网格与缺集汇总）
    try{ if(typeof _episodeStatusCache === 'object' && _episodeStatusCache) delete _episodeStatusCache[project]; }catch(_){}
    if(typeof refreshProjectStatus === 'function'){ try{ await refreshProjectStatus(project, null); }catch(_){} }
    // 2.5) 刷新已展开的卡片分集面板
    try{ if(typeof refreshEpisodesPanel === 'function') refreshEpisodesPanel(project); }catch(_){}
    // 3) 刷新分集页历史
    try{ if(stamp===fjStamp())fjMaybeSaveHist(true); }catch(_){}
    await loadProjects();
    if(stamp!==fjStamp()) return toast('已提交原分配，新改动尚未同步','warning');
    toast('已同步到工作台'+(result.file_synced===false?'，提成项目文件未同步':''),result.file_synced===false?'warning':'success');
    fjAdjustMode = { active: false, project: '' };
    fjRenderAdjustBar();
    // 同步完也把分集页恢复到初始状态（与另外两个同步入口一致）
    fjResetAfterSync();
    // 4) 返回项目看板并定位卡片
    try{
      if(typeof jumpToProject === 'function') jumpToProject(project);
      else switchTab('dashboard');
    }catch(_){ switchTab('dashboard'); }
  }catch(e){
    toast('替换/同步失败: '+e.message, 'error');
  }finally{fjSyncBusy=false;}
}

// ===== 自动获取总集数：从素材文件夹推断并填入 =====
async function fjDetectTotal(){
  const project = $('fjProject').value;
  if(!project){ toast('请先选择项目','warning'); return; }
  try{
    const r = await api('POST', '/api/project/' + encodeURIComponent(project) + '/detect_total_episodes', { fill: true });
    if(project!==$('fjProject').value)return;
    if(r && r.ok && r.detected){
      const totalInput = $('fjTotal');
      if(totalInput){ fjSetProjectTotal(r.detected); fjRenderTable(); fjSaveSession(); }
      toast('✅ ' + (r.message || ('已填入 ' + r.detected + ' 集')), 'success');
      // 刷新项目下拉框：让项目名后的"(N集)"更新为获取到的集数
      try{
        const savedVal = $('fjProject').value;
        if(Array.isArray(fenjiLight)){
          const hit = fenjiLight.find(p => p.name === project);
          if(hit) hit.total_episodes = r.detected;
        }
        // 重新拉取项目数据（含最新 total_episodes）并刷新下拉框
        if(typeof loadFenjiProjects === 'function'){
          await loadFenjiProjects();
          // 保留当前选中项
          if(savedVal) $('fjProject').value = savedVal;
        } else if(Array.isArray(fenjiLight)){
          $('fjProject').innerHTML = '<option value="">— 选择项目 —</option>' +
            fenjiLight.map(p => `<option value="${p.name}">${p.name} (${p.total_episodes||'?'}集)</option>`).join('');
          if(savedVal) $('fjProject').value = savedVal;
        }
      }catch(_){}
    } else {
      toast((r && r.message) || '未能自动推断总集数', 'warning');
    }
  }catch(e){ toast('自动获取失败: ' + e.message, 'error'); }
}

// ===== 同步完成后把分集页恢复到初始状态（不保留上一轮的分集内容）=====
// 用户要求：点完同步就回到干净页面，下次进来直接选新项目，不要看到上一轮的数据。
function fjResetAfterSync(){
  fjResetUndo();
  fjAdjustMode={active:false,project:''};
  try{
    // 项目选择与搜索
    var sel = document.getElementById('fjProject'); if(sel) sel.value = '';
    var search = document.getElementById('fjProjectSearch'); if(search) search.value = '';
    // 集数回默认
    var tot = document.getElementById('fjTotal'); if(tot) tot.value = 70;
    // 分配表与预览
    var body = document.getElementById('fjAllocBody'); if(body) body.innerHTML = '';
    var empty = document.getElementById('fjTableEmpty'); if(empty) empty.style.display = '';
    var prev = document.getElementById('fjPreview');
    if(prev) prev.innerHTML = '完成分配后将在此显示预览';
    var stats = document.getElementById('fjStats'); if(stats) stats.innerHTML = '';
    var val = document.getElementById('fjValidation');
    if(val){ val.style.display = 'none'; val.innerHTML = ''; }
    var adj = document.getElementById('fjAdjustBar'); if(adj) adj.style.display = 'none';
    // 头尾分
    var ht = document.getElementById('fjHeadTailOn'); if(ht) ht.checked = false;
    var htp = document.getElementById('fjHeadTailPerson'); if(htp) htp.value = '';
    // 内存状态（人员/区间）
    try{ if(typeof fjSelected !== 'undefined') fjSelected = []; }catch(_){}
    try{ if(typeof fjRanges !== 'undefined') fjRanges = {}; }catch(_){}
    fjScopeDraft('',0,{});
    // 人员 chip 全部取消
    fjRenderChips(); fjRenderHeadTail(); fjUpdateValidation();
    // 清掉会话记忆 + 5 分钟内禁止恢复（双保险，防止任何晚到的 fjSaveSession 把它复活）
    try{ localStorage.removeItem('wb_fj_session'); }catch(_){}
    window._fjNoRestoreUntil = Date.now() + 5 * 60 * 1000;
    // 强制下次进分集页重新拉一次项目列表
    window._fjLastSwitchLoad = 0;
    window._fjLastLoadTs = 0;
  }catch(_){}
}

// ===== 同步到工作台（一键三合一）：复制结果 → 追加到目标 → 同步到工作台 =====
let fjSyncBusy = false;
async function fjSyncToWorkbench(){
  if(fjSyncBusy) return toast('分集正在同步，请稍候','info');
  const project = $('fjProject').value;
  if(!project) return toast('请先选择项目','warning');
  const assign = buildAssignObj();
  if(!assign) return;
  const stamp = fjStamp();
  fjSyncBusy = true;
  let appended = false;
  try{
    const body=await fjSyncPayload(project,assign,stamp);if(!body)return;
    if(fjExportState.selectedTemplate && fjExportState.targetPath){
      appended = await fjAppendToTarget(true,body);
      if(!appended) return;
    }else if(!confirm('未设置模板或目标文件，仅复制并同步到工作台？本次将跳过 Excel 追加。')) return;
    if(stamp!==fjStamp()) return toast('分配已变动，未同步到工作台，请重新核对','warning');
    const result = await api('POST','/api/bulk/import_episodes',body);
    if(!result?.ok) throw new Error(result?.message || '分集未保存');
    let notice = '';
    try{
      await api('POST','/api/project/'+encodeURIComponent(project)+'/custom_status',{custom_status:'剪辑中'});
    }catch(_){ notice = '，项目状态未更新'; }
    if(result.file_synced===false) notice += '，提成项目文件未同步';
    toast(project+' 分集已同步'+notice,notice?'warning':'success');
    if(fjStamp()===stamp){
      fjMaybeSaveHist(true);
      fjCopyResult();
      fjResetAfterSync();
      if(typeof jumpToProject==='function') jumpToProject(project);
      else switchTab('dashboard');
    }
    await loadProjects();
  }catch(e){ toast((appended?'Excel 已写入，':'')+'同步未完成，请核对项目分集。'+e.message,'error'); }
  finally{ fjSyncBusy=false; }
}

let fjExportState = {
  templates: [],
  selectedTemplate: '',
  targetPath: '',
  templateB64: '',
  previewBlob: null,
  previewB64: '',
  previewFileName: '',
  previewProjectPath: '',
  lastBackup: null,
};

// ===== 用户设置持久化（改用后端存储，重开软件自动恢复）=====
async function fjLoadPersistedSettings(){
  try{
    const d = await api('GET', '/api/settings');
    if(d && d.ok && d.settings){
      const s = d.settings;
      // 从后端恢复模板选择/目标路径（localStorage 可能被 WebView 清空）
      if(s.fj_selected_template) fjExportState.selectedTemplate = s.fj_selected_template;
      if(s.fj_target_path) fjExportState.targetPath = s.fj_target_path;
      if(s.fj_selected_template) { try{ localStorage.setItem('fj_selected_template', s.fj_selected_template); }catch(_){} }
      if(s.fj_target_path) { try{ localStorage.setItem('fj_target_path', s.fj_target_path); }catch(_){} }
      // 从后端恢复历史记录
      if(s.fj_history && Array.isArray(JSON.parse(s.fj_history))){
        const hist = JSON.parse(s.fj_history);
        if(hist.length > 0){
          fjHist = hist;
          try{ localStorage.setItem(FJ_KEY_HISTORY, JSON.stringify(hist)); }catch(_){}
        }
      }
      fjUpdateTplBadge();
      fjUpdateTargetBadge();
      fjRenderHistSelect();
    }
  }catch(e){}
}
async function fjSaveSetting(key, value){
  // 同时写后端 + localStorage（双保险）
  try{ localStorage.setItem(key, value); }catch(_){}
  const body = {}; body[key] = value;
  try{ await api('PUT', '/api/settings', body); }catch(_){}
}

function fjUpdateTplBadge(){
  const b = document.getElementById('fjTplBadge');
  if(!b) return;
  const t = fjExportState.selectedTemplate || '';
  b.textContent = t ? t : '未选';
}

// ===== 从 Excel 分集表同步到项目（双向同步） =====
function fjSyncFromExcel(){
  // 弹出文件选择
  const input = document.createElement('input');
  input.type = 'file';
  input.accept = '.xlsx,.xls,.xlsm';
  input.onchange = async function(){
    if(!input.files[0]) return;
    if(!confirm('将解析所选 Excel 的分集数据并同步到项目（追加/更新，不删除已有分集）。\n如需"精确同步"（同步删除 Excel 里删掉的行），请用旁边的"🔄 精确同步"按钮。\n继续？')){
      return;
    }
    const fd = new FormData();
    fd.append('file', input.files[0]);
    fd.append('apply_removals', 'false');
    toast('📥 正在解析并同步分集...', 'info');
    try{
      const d = await api('POST', '/api/fenji/sync_from_excel', fd);
      if(d && d.ok){
        // 展示差异反馈
        const ds = d.diff_summary || {};
        let diffTxt = '';
        if(ds.added || ds.modified || ds.removed){
          diffTxt = '\n\n📊 本次变更：新增 ' + (ds.added||0) + ' 集，修改 ' + (ds.modified||0) + ' 集，删除 ' + (ds.removed||0) + ' 集';
        }
        toast('✅ ' + (d.message || '同步完成'), 'success');
        const synced = d.synced || [];
        const skipped = d.skipped || [];
        const lines = synced.slice(0, 10).map(function(s){ return '  ✓ ' + s.name + '（' + s.episodes + '集）'; }).join('\n');
        alert('同步完成：' + synced.length + ' 个项目，' + synced.reduce(function(a,s){return a+s.episodes;},0) + ' 集\n' + lines + (synced.length>10 ? '\n  ...' : '') + diffTxt + (skipped.length ? '\n\n跳过 ' + skipped.length + ' 个（' + skipped.map(function(s){return s.name;}).join(',') + '）' : ''));
        if(typeof loadProjects === 'function') loadProjects();
      } else {
        toast('❌ ' + (d && d.msg || '同步失败'), 'error');
      }
    }catch(e){
      toast('❌ 同步失败: ' + e.message, 'error');
    }
  };
  input.click();
}

// ===== 从 Excel 精确同步（含删除，双向） =====
function fjSyncFromExcelExact(){
  const input = document.createElement('input');
  input.type = 'file';
  input.accept = '.xlsx,.xls,.xlsm';
  input.onchange = async function(){
    if(!input.files[0]) return;
    if(!confirm('⚠️ 精确同步：将所选 Excel 的分集数据作为该项目的"权威分集"，Excel 里删掉的行会从工作台移除（不可撤销）。\n\n仅针对 Excel 中出现过的项目生效。继续？')){
      return;
    }
    const fd = new FormData();
    fd.append('file', input.files[0]);
    fd.append('apply_removals', 'true');
    toast('📥 正在精确同步分集（含删除）...', 'info');
    try{
      const d = await api('POST', '/api/fenji/sync_from_excel', fd);
      if(d && d.ok){
        const ds = d.diff_summary || {};
        let diffTxt = '\n\n📊 本次变更：新增 ' + (ds.added||0) + ' 集，修改 ' + (ds.modified||0) + ' 集，删除 ' + (ds.removed||0) + ' 集';
        if(ds.removed){
          diffTxt += '\n\n🗑️ 已删除的集号：';
          (d.diff_detail||[]).forEach(function(x){ if(x.removed) diffTxt += '\n  ' + x.name + '：第 ' + (x.removed_eps||[]).join('、') + ' 集'; });
        }
        toast('✅ 精确同步完成', 'success');
        alert('✅ 精确同步完成：' + (d.message||'') + diffTxt);
        if(typeof loadProjects === 'function') loadProjects();
      } else {
        toast('❌ ' + (d && d.msg || '同步失败'), 'error');
      }
    }catch(e){
      toast('❌ 精确同步失败: ' + e.message, 'error');
    }
  };
  input.click();
}

// ===== 以分集数据为准统一工作量统计 =====
async function fjSyncMasterWorkload(){
  if(!confirm('将以当前「分集数据」(episode_plan) 为准，统一各项目工作量统计（不会覆盖分集数据），继续？')){
    return;
  }
  toast('📥 正在按分集数据统一工作量...', 'info');
  try{
    const d = await api('POST', '/api/fenji/sync_episode_plan', {});
    if(d && d.ok){
      const synced = d.synced || [];
      const lines = synced.slice(0, 8).map(function(s){ return '  ✓ ' + s.name + '（' + s.episodes + '集，' + s.editor_count + '人）'; }).join('\n');
      toast('✅ 已按分集数据统一 ' + synced.length + ' 个项目工作量（' + (d.total_episodes||0) + ' 集）', 'success');
      alert('✅ 已按分集数据统一工作量：\n' + synced.length + ' 个项目 · ' + (d.total_episodes||0) + ' 集\n（统计以当前分集数据为准，未覆盖分集）\n' + lines + (synced.length>8 ? '\n  ...' : ''));
      if(typeof loadProjects === 'function') loadProjects();
    } else {
      toast('❌ ' + (d && d.msg || '同步失败'), 'error');
    }
  }catch(e){
    toast('❌ 同步失败: ' + e.message, 'error');
  }
}

function fjUpdateTargetBadge(){
  const b = document.getElementById('fjTargetBadge');
  if(!b) return;
  const p = fjExportState.targetPath || '';
  b.textContent = p ? (p.split(/[\\\/]/).pop() || p) : '未设';
  b.title = p || '点击设置目标文件路径';
}

async function fjLoadTemplates(){
  try{
    const data = await api('GET', '/api/fenji/templates');
    fjExportState.templates = data.templates || [];
  }catch(e){ fjExportState.templates = []; }
}

async function fjPickTemplate(){
  // 小弹窗：列出已有模板 + 上传新模板
  await fjLoadTemplates();
  const existing = fjExportState.templates.length
    ? `<div class="fj-tpl-row"><select id="fjTplSelect" style="flex:1">${
        fjExportState.templates.map(n => `<option value="${n}" ${n===fjExportState.selectedTemplate?'selected':''}>${n}</option>`).join('')
      }</select><button class="btn btn-sm danger" onclick="fjDeleteTemplate()" title="删除">✕</button></div>`
    : '<div style="color:var(--text-sec);padding:12px 0">还没有上传过模板</div>';
  const html = `
    <div class="fj-tpl-picker" style="display:flex;gap:10px;flex-direction:column">
      ${existing}
      <div class="fj-tpl-row"><input type="file" id="fjTplFile" accept=".xlsx,.xlsm"><button class="btn btn-sm" onclick="fjUploadTemplate()">📤 上传</button></div>
      <div class="fj-tpl-row">
        <button class="btn btn-sm btn-primary" onclick="fjConfirmTemplate()" style="flex:1">✓ 使用选中模板</button>
      </div>
    </div>`;
  fjModalBody(html, () => {
    if(fjExportState.selectedTemplate){
      toast('📄 当前模板: ' + fjExportState.selectedTemplate, 'info');
    }
  });
}
function fjModalBody(html, onClose){
  let modal = document.getElementById('fjTplModal');
  if(!modal){
    modal = document.createElement('div');
    modal.id = 'fjTplModal';
    modal.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.5);display:flex;align-items:center;justify-content:center;z-index:1000';
    document.body.appendChild(modal);
  }
  modal.innerHTML = `<div style="background:var(--bg-elev);padding:20px;border-radius:10px;min-width:420px;max-width:90vw;border:1px solid var(--border)">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px">
      <h3 style="margin:0">📄 选择模板</h3>
      <button class="btn btn-sm danger" onclick="document.getElementById('fjTplModal').remove()">✕</button>
    </div>${html}</div>`;
  modal.addEventListener('click', e => { if(e.target===modal) { modal.remove(); onClose && onClose(); } });
  modal.style.display = 'flex';
}

async function fjUploadTemplate(){
  const input = document.getElementById('fjTplFile');
  if(!input || !input.files[0]){ toast('请先选择文件','warning'); return; }
  const fd = new FormData();
  fd.append('file', input.files[0]);
  try{
    const data = await api('POST', '/api/fenji/upload_template', fd);
    toast(`✅ 已上传 ${data.name}`, 'success');
    fjExportState.selectedTemplate = data.name;
    await fjSaveSetting('fj_selected_template', data.name);
    await fjLoadTemplates();
    // 刷新 modal 内容
    fjPickTemplate();
  }catch(e){ toast('上传失败: '+e.message,'error'); }
}
function fjDeleteTemplate(){
  const sel = document.getElementById('fjTplSelect');
  if(!sel || !sel.value) return;
  if(!confirm(`删除模板 ${sel.value}？`)) return;
  const templates = fjExportState.templates.filter(t => t !== sel.value);
  fjExportState.templates = templates;
  if(fjExportState.selectedTemplate === sel.value){
    fjExportState.selectedTemplate = templates[0] || '';
    localStorage.setItem('fj_selected_template', fjExportState.selectedTemplate);
  }
  fjPickTemplate(); // 刷新
  toast('已删除', 'info');
}
function fjConfirmTemplate(){
  const sel = document.getElementById('fjTplSelect');
  if(!sel || !sel.value){ toast('请先选择模板','warning'); return; }
  fjExportState.selectedTemplate = sel.value;
  fjSaveSetting('fj_selected_template', sel.value);
  document.getElementById('fjTplModal')?.remove();
  fjUpdateTplBadge();
  toast('📄 已选模板: ' + sel.value, 'success');
}

// ===== 目标文件设置（支持手动输入 + 选择文件上传）=====
async function fjPickTargetPath(){
  const cur = fjExportState.targetPath || '';
  // 加载已上传的目标文件列表
  let uploaded = [];
  try{ const d = await api('GET', '/api/fenji/targets'); uploaded = (d && d.targets) || []; window._fjTargetDir = (d && d.dir) || ''; }catch(_){}
  const uploadedOpts = uploaded.length
    ? uploaded.map(n => {
        const active = cur && cur.replace(/\\/g,'/').split('/').pop() === n ? 'selected' : '';
        return `<option value="${n}" ${active}>${n}</option>`;
      }).join('')
    : '';
  const html = `
    <div style="display:flex;flex-direction:column;gap:14px;min-width:460px">
      <div style="color:var(--text-sec);font-size:13px">
        指定一个固定 Excel 文件，每次分集完数据会直接追加进去。<br>
        可手动输入网络路径，或用下方按钮上传本地文件作为累积目标。
      </div>
      ${uploaded.length ? `<div style="display:flex;gap:8px;align-items:center">
        <label style="min-width:70px">已上传</label>
        <select id="fjTargetUploaded" style="flex:1;padding:6px;border-radius:4px;border:1px solid var(--bg-border)">
          <option value="">— 选择已上传文件 —</option>${uploadedOpts}
        </select>
        <button class="btn btn-sm" onclick="fjPickUploadedTarget()">使用</button>
        <button class="btn btn-sm danger" onclick="fjDeleteUploadedTarget()" title="删除已上传文件">✕</button>
      </div>` : ''}
      <div style="display:flex;gap:8px;align-items:center">
        <label style="min-width:70px">上传文件</label>
        <input type="file" id="fjTargetFile" accept=".xlsx,.xlsm,.xls" style="flex:1">
        <button class="btn btn-sm" onclick="fjUploadTarget()">📤 上传为目标</button>
      </div>
      <div style="display:flex;gap:8px;align-items:center">
        <label style="min-width:70px">或手动路径</label>
        <input type="text" id="fjTargetInput" value="${cur.replace(/"/g,'&quot;')}" placeholder="例如 O:\\分集汇总\\8月汇总.xlsx" style="flex:1;padding:6px;border-radius:4px;border:1px solid var(--bg-border);background:var(--bg)">
      </div>
      ${cur ? `<div style="color:var(--text-sec);font-size:12px">当前: ${cur}</div>` : ''}
      <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:4px">
        ${cur ? `<button class="btn btn-sm danger" onclick="fjClearTarget()">清除</button>` : ''}
        <button class="btn btn-sm" onclick="document.getElementById('fjTargetModal')?.remove()">取消</button>
        <button class="btn btn-sm btn-primary" onclick="fjSaveTarget()">保存</button>
      </div>
    </div>`;
  let modal = document.getElementById('fjTargetModal');
  if(!modal){
    modal = document.createElement('div');
    modal.id = 'fjTargetModal';
    modal.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.5);display:flex;align-items:center;justify-content:center;z-index:1000';
    document.body.appendChild(modal);
  }
  modal.innerHTML = `<div style="background:var(--bg-elev);padding:20px;border-radius:10px;min-width:520px;border:1px solid var(--border)">
    <div style="margin-bottom:14px"><h3 style="margin:0">⚙️ 设置目标文件</h3></div>${html}</div>`;
  modal.style.display = 'flex';
  modal.onclick = e => { if(e.target === modal) modal.remove(); };
}
async function fjUploadTarget(){
  const input = document.getElementById('fjTargetFile');
  if(!input || !input.files[0]){ toast('请先选择文件','warning'); return; }
  const fd = new FormData();
  fd.append('file', input.files[0]);
  try{
    const d = await api('POST', '/api/fenji/upload_target', fd);
    fjExportState.targetPath = d.path;
    await fjSaveSetting('fj_target_path', d.path);
    document.getElementById('fjTargetModal')?.remove();
    fjUpdateTargetBadge();
    toast('✅ 已上传并设为目标: ' + d.name, 'success');
  }catch(e){ toast('上传失败: '+e.message,'error'); }
}
function fjPickUploadedTarget(){
  const sel = document.getElementById('fjTargetUploaded');
  if(!sel || !sel.value){ toast('请选择文件','warning'); return; }
  const name = sel.value;
  const path = window._fjTargetDir ? (window._fjTargetDir + '\\' + name) : name;
  fjExportState.targetPath = path;
  fjSaveSetting('fj_target_path', path);
  document.getElementById('fjTargetModal')?.remove();
  fjUpdateTargetBadge();
  toast('✅ 已设为目标: ' + name, 'success');
}
async function fjDeleteUploadedTarget(){
  const sel = document.getElementById('fjTargetUploaded');
  if(!sel || !sel.value){ toast('请选择文件','warning'); return; }
  if(!confirm('删除已上传的目标文件？')) return;
  try{ await api('DELETE', '/api/fenji/targets', { name: sel.value }); }catch(_){}
  fjPickTargetPath();
  toast('已删除', 'info');
}
function fjSaveTarget(){
  const v = document.getElementById('fjTargetInput')?.value?.trim() || '';
  if(!v){ toast('请输入完整的文件路径','warning'); return; }
  if(!/\.xlsx?$/i.test(v)){ toast('目标文件必须是 .xlsx 或 .xls','warning'); return; }
  fjExportState.targetPath = v;
  fjSaveSetting('fj_target_path', v);
  document.getElementById('fjTargetModal')?.remove();
  fjUpdateTargetBadge();
  toast('✅ 目标已设: ' + v.split(/[\\\/]/).pop(), 'success');
}
function fjClearTarget(){
  fjExportState.targetPath = '';
  fjSaveSetting('fj_target_path', '');
  document.getElementById('fjTargetModal')?.remove();
  fjUpdateTargetBadge();
  toast('已清除目标路径', 'info');
}

// ===== 一键追加到目标（跳过预览，直接追加 + 自动打开 Excel） =====
async function fjAppendToTarget(checked=false,sync=null){
  const stamp = fjStamp();
  const assignList = fjGetAssignList(checked);
  if(!assignList.length) return false;
  await fjLoadTemplates();
  if(!fjExportState.selectedTemplate){ toast('请先选模板','warning'); fjPickTemplate(); return; }
  if(!fjExportState.targetPath){ toast('请先设置目标文件','warning'); fjPickTargetPath(); return; }
  if(stamp!==fjStamp()) return toast('分配已变化，请重新追加','warning');
  return fjOpenTimeModal(assignList, { skip_preview: true, open_excel: true, sync });
}

// 点击"📊 导出预览"按钮
async function fjExportExcel(){
  const stamp=fjStamp();
  // 1. 检查有分配
  const assignList = fjGetAssignList();
  if(!assignList.length) return false;
  // 2. 检查模板
  await fjLoadTemplates();
  if(!fjExportState.selectedTemplate){
    toast('请先点「📄 模板」选择一个模板','warning');
    fjPickTemplate();
    return;
  }
  // 3. 打开交片时间 Modal
  if(stamp===fjStamp()) return fjOpenTimeModal(assignList);
}

function fjOpenTimeModal(assignList, options){
  const opts = options || {};
  const tmr = new Date(); tmr.setDate(tmr.getDate()+1);
  const m = tmr.getMonth()+1, d = tmr.getDate();
  const btnText = opts.skip_preview ? '确定并追加' : '确定并导出';
  const html = `
    <div style="display:flex;flex-direction:column;gap:14px;min-width:360px">
      <div id="fjTimeHint" style="color:var(--text-sec);font-size:13px">交片日期自动设为明天：${m}.${d}</div>
      <div style="display:flex;gap:12px;align-items:center">
        <label style="min-width:60px">交片日期</label>
        <input type="date" id="fjTimeDate" value="${new Date(tmr.getTime()-tmr.getTimezoneOffset()*60000).toISOString().slice(0,10)}" style="flex:1;padding:6px;border-radius:4px;border:1px solid var(--bg-border);background:var(--bg)">
      </div>
      <div style="display:flex;gap:12px;align-items:center">
        <label style="min-width:60px">上午/下午</label>
        <select id="fjTimePeriod" style="flex:1;padding:6px;border-radius:4px;border:1px solid var(--bg-border);background:var(--bg)">
          <option value="上午">上午</option>
          <option value="下午" selected>下午</option>
          <option value="晚上">晚上</option>
        </select>
      </div>
      <div style="display:flex;gap:12px;align-items:center">
        <label style="min-width:60px">几点</label>
        <select id="fjTimeHour" style="flex:1;padding:6px;border-radius:4px;border:1px solid var(--bg-border);background:var(--bg)">
          ${Array.from({length:24},(_,i)=>`<option value="${i}" ${i===18?'selected':''}>${i}点</option>`).join('')}
        </select>
      </div>
      <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:8px">
        <button class="btn btn-sm" onclick="fjCloseTimeModal()">取消</button>
        <button class="btn btn-sm btn-primary" onclick="fjDoExport(${opts.skip_preview?'true':'false'}, ${opts.open_excel?'true':'false'})">${btnText}</button>
      </div>
    </div>`;
  let modal = document.getElementById('fjTimeModal');
  if(modal) return false;
  {
    modal = document.createElement('div');
    modal.id = 'fjTimeModal';
    modal.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.5);display:flex;align-items:center;justify-content:center;z-index:1000';
    document.body.appendChild(modal);
  }
  modal.innerHTML = `<div style="background:var(--bg-elev);padding:20px;border-radius:10px;min-width:420px;border:1px solid var(--border)">
    <div style="margin-bottom:14px"><h3 style="margin:0">⏰ 设置交片时间</h3></div>${html}</div>`;
  modal.style.display = 'flex';
  modal._assignList = assignList;
  modal._sync = opts.sync;
  modal._stamp = fjStamp();
  modal.onclick = e => { if(e.target === modal) fjCloseTimeModal(); };
  modal._escape = e=>{ if(e.key==='Escape') fjCloseTimeModal(); };
  document.addEventListener('keydown',modal._escape);
  return new Promise(resolve=>{ modal._resolve=resolve; });
}
function fjCloseTimeModal(saved=false){
  const modal = $('fjTimeModal');
  if(!modal || modal._busy) return;
  document.removeEventListener('keydown',modal._escape);
  modal.remove();
  modal._resolve(saved);
}

async function fjDoExport(skipPreview, openExcel){
  const modal = $('fjTimeModal');
  if(!modal || modal._busy) return;
  if(modal._stamp!==fjStamp()){
    fjCloseTimeModal();
    return toast('分集或项目已变化，请重新确认','warning');
  }
  modal._busy = true;
  modal.querySelectorAll('button,input,select').forEach(el=>el.disabled=true);
  let success = false;
  try{
    success = await fjSendExport(modal,skipPreview,openExcel);
  }catch(e){ toast('导出失败，已保留分配。'+e.message,'error'); }
  finally{ modal._busy=false; fjCloseTimeModal(success); }
}
async function fjSendExport(modal,skipPreview,openExcel){
  const assignList = modal._assignList;
  skipPreview = !!skipPreview;
  openExcel = !!openExcel;

  const dateStr = modal?.querySelector('#fjTimeDate')?.value || new Date(Date.now()+24*3600*1000).toISOString().slice(0,10);
  const period = modal?.querySelector('#fjTimePeriod')?.value || '下午';
  const hour = modal?.querySelector('#fjTimeHour')?.value || '18';
  const dt = new Date(dateStr+'T12:00:00');
  const timeText = `${dt.getMonth()+1}.${dt.getDate()}${period}${hour}点交`;

  const project = $('fjProject').value || '未命名项目';
  let projectPath = project;
  const pOpt = $('fjProject')?.selectedOptions?.[0];
  if(pOpt && pOpt.value){
    try{
      const pdata = await api('GET', `/api/project/${encodeURIComponent(pOpt.value)}`);
      const _pp = (pdata && pdata.project) ? pdata.project : pdata;
      projectPath = _pp.group_path || _pp.production_path || _pp.path || project;
    }catch(e){}
  }

  if(modal._stamp!==fjStamp())throw new Error('分集或项目已变化，请重新确认');
  toast('⏳ 正在生成...');
  try{
    const payload = {
      total_episodes:fjEffectiveTotal(),
      template_name: fjExportState.selectedTemplate,
      originalTemplateName: fjExportState.selectedTemplate,
      projectName: project,
      path: projectPath,
      timeText: timeText,
      statusText: '已分集',
      assign: assignList,
    };
    if(modal._sync){
      payload.expected_scope=modal._sync.expected_scope;
      payload.previous_plan=modal._sync.previous_plan;
    }
    if(skipPreview && fjExportState.targetPath){
      payload.target_path = fjExportState.targetPath;
      payload.open_excel = openExcel;
    }
    const res = await api('POST', '/api/fenji/export_excel', payload);

    // 存 Blob（下载备用）
    if(!res?.ok || (skipPreview && !res.target_saved)) throw new Error(res?.msg || '未确认目标文件写入');
    const binary = atob(res.file_b64);
    const bytes = new Uint8Array(binary.length);
    for(let i=0;i<binary.length;i++) bytes[i]=binary.charCodeAt(i);
    fjExportState.previewBlob = new Blob([bytes],{type:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'});
    fjExportState.previewB64 = res.file_b64;
    fjExportState.previewFileName = res.fileName;
    fjExportState.previewProjectPath = projectPath;
    fjExportState.lastBackup = res.backup || null;

    if(skipPreview){
      toast('已写入 '+res.target_saved.split(/[\\/]/).pop(), 'success');
    }else fjBuildPreview(assignList, projectPath, timeText);
    return true;
  }catch(e){ toast('导出失败，已保留分配。'+e.message,'error'); return false; }
}
function fjBuildPreview(assignList, path, timeText){
  const projectName = path.split(/[\\\/]/).pop() || '未命名项目';

  let modal = document.getElementById('fjPreviewModal');
  if(!modal){
    modal = document.createElement('div');
    modal.id = 'fjPreviewModal';
    modal.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.5);display:flex;align-items:center;justify-content:center;z-index:1000';
    document.body.appendChild(modal);
  }
  modal.innerHTML = `<div style="background:var(--bg-elev);border-radius:10px;min-width:680px;max-width:92vw;max-height:88vh;border:1px solid var(--border);display:flex;flex-direction:column">
    <div style="padding:12px 16px;display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid var(--border)">
      <h3 style="margin:0">📊 导出预览（可直接保存）</h3>
      <button class="btn btn-sm danger" onclick="document.getElementById('fjPreviewModal').remove()">✕</button>
    </div>
    <div id="fjPreviewScroll" style="overflow:auto;padding:16px;flex:1"></div>
    <div id="fjBackupNote" style="padding:8px 16px;color:var(--text-sec);font-size:13px"></div>
    <div style="padding:12px 16px;display:flex;gap:8px;justify-content:flex-end;border-top:1px solid var(--border)">
      <button class="btn btn-sm" onclick="document.getElementById('fjPreviewModal').remove()">取消</button>
      <button class="btn btn-sm" onclick="fjSaveToProjectFolder()">📁 保存到项目文件夹</button>
      <button class="btn btn-sm btn-primary" onclick="fjDownloadPreview()">💾 下载 Excel 文件</button>
    </div>
  </div>`;
  modal.style.display = 'flex';
  modal.onclick = e => { if(e.target === modal) modal.remove(); };

  const scroll = document.getElementById('fjPreviewScroll');
  if(!scroll){ toast('预览区域创建失败','error'); return; }

  let html = `<table class="preview-table" style="border-collapse:collapse;width:100%;font-size:13px">`;
  html += `<tr><td class="pt-title" colspan="5" style="background:#4472C4;color:#fff;padding:12px;text-align:center;font-size:16px;font-weight:bold">八月份</td></tr>`;
  const first = assignList[0] || {person:'',range:''};
  html += `<tr>
    <td class="pt-block" style="background:#DDEBF7;color:#1F4E79;font-weight:bold;border:1px solid #BFBFBF;padding:8px;text-align:center">${escHtml(projectName)}</td>
    <td class="pt-block" style="background:#DDEBF7;color:#1F4E79;font-weight:bold;border:1px solid #BFBFBF;padding:8px;text-align:center">${escHtml(path)}</td>
    <td class="pt-body" style="border:1px solid #BFBFBF;padding:8px;text-align:center">${escHtml(first.person)}：${escHtml(first.range)}</td>
    <td class="pt-block" style="background:#DDEBF7;color:#1F4E79;font-weight:bold;border:1px solid #BFBFBF;padding:8px;text-align:center">${escHtml(timeText)}</td>
    <td class="pt-done" style="background:#E2EFDA;color:#006100;font-weight:bold;border:1px solid #BFBFBF;padding:8px;text-align:center">已分集</td>
  </tr>`;
  assignList.slice(1).forEach(d=>{
    html += `<tr>
      <td class="pt-empty" style="background:#DDEBF7;border:1px solid #BFBFBF"></td>
      <td class="pt-empty" style="background:#DDEBF7;border:1px solid #BFBFBF"></td>
      <td class="pt-body" style="border:1px solid #BFBFBF;padding:8px;text-align:center">${escHtml(d.person)}：${escHtml(d.range)}</td>
      <td class="pt-empty" style="background:#DDEBF7;border:1px solid #BFBFBF"></td>
      <td class="pt-empty" style="background:#DDEBF7;border:1px solid #BFBFBF"></td>
    </tr>`;
  });
  html += '</table>';
  scroll.innerHTML = html;

  const bk = document.getElementById('fjBackupNote');
  if(bk){
    if(fjExportState.lastBackup && fjExportState.lastBackup.name){
      bk.style.display = 'block';
      bk.innerHTML = '🛡️ 已自动备份原模板：<b>' + escHtml(fjExportState.lastBackup.name) + '</b>';
    } else {
      bk.style.display = 'none';
    }
  }
}

function fjDownloadPreview(){
  if(!fjExportState.previewBlob){ toast('没有可保存的文件','warning'); return; }
  const url = URL.createObjectURL(fjExportState.previewBlob);
  const a = document.createElement('a');
  a.href = url; a.download = fjExportState.previewFileName;
  document.body.appendChild(a); a.click(); document.body.removeChild(a);
  URL.revokeObjectURL(url);
  document.getElementById('fjPreviewModal')?.remove();
  toast('✅ 文件已下载', 'success');
}

async function fjSaveToProjectFolder(){
  if(!fjExportState.previewB64){ toast('没有可保存的文件','warning'); return; }
  const folder = fjExportState.previewProjectPath.replace(/[\\\/][^\\\/]*$/, '');
  if(!folder || folder === fjExportState.previewProjectPath){
    toast('无法识别项目文件夹路径','warning'); return;
  }
  try{
    const res = await api('POST', '/api/fenji/save_to_folder', {
      fileB64: fjExportState.previewB64,
      fileName: fjExportState.previewFileName,
      folder: folder,
      open: true,
    });
    toast(`✅ 已保存到 ${res.saved}，正在用 Excel 打开...`, 'success');
    document.getElementById('fjPreviewModal')?.remove();
  }catch(e){ toast('保存失败: '+e.message,'error'); }
}

// 返回 [{person, range}] —— 后端 /api/fenji/export_excel 需要的格式
function fjGetAssignList(checked=false){
  if(!checked && !fjCheckedPlan()) return [];
  const ordered = fjOrderedPersons();
  return ordered.map(name => ({ person: name, range: FenjiCore.parseSegments(fjRanges[name]).segments.join(',') }))
               .filter(d => d.range && fjRangeToCount(d.range) > 0);
}

function escHtml(s){ return window.WB && WB.escHtml ? WB.escHtml(s) : String(s==null?'':s); }
/* ============ QA Center ============ */


let fjPicker='', fjAnchor=null, fjMapProject='', fjPage=0;
function fjView(grid){
  $('fjMap').hidden=!grid;
  $('fjClassic').hidden=grid;
  $('fjGridBtn').classList.toggle('btn-primary',grid);
  $('fjListBtn').classList.toggle('btn-primary',!grid);
  fjAnchor=null;
  fjUpdateValidation();
}
function fjDrawMap(check,total){
  const box=$('fjMap');
  if(box.hidden) return;
  const people=fjDisplayList(), project=$('fjProject').value;
  if(project!==fjMapProject || !people.includes(fjPicker)){
    fjPicker=people[0]||''; fjAnchor=null; fjMapProject=project; fjPage=0;
  }
  if(!people.length || !Number.isInteger(total) || total<1 || total>100000){
    box.textContent=people.length?'请填写有效总集数':'先在上方选择剪辑师或套用人员模板';
    return;
  }
  const hue=i=>(211+i*137)%360;
  const start=Math.min(fjPage,Math.floor((total-1)/200)*200);
  fjPage=start;
  const tiles=[];
  for(let n=start+1;n<=Math.min(total,start+200);n++){
    const owner=check.assign[n], conflict=check.conflicts.get(n);
    const label=conflict?'重复':owner||'空缺';
    const cls=conflict?'bad':owner===fjPicker?'mine':owner?'taken':'';
    tiles.push('<button class="'+cls+'" style="--h:'+hue(people.indexOf(owner))+'" data-ep="'+n+'" title="'+
      escHtml(conflict?[...conflict].join('、'):label)+'"><b>'+n+'</b><small>'+escHtml(label)+'</small></button>');
  }
  const pos=box.querySelector('.fj-tiles')?.scrollTop||0;
  const left=box.querySelector('.fj-team')?.scrollTop||0;
  box.innerHTML='<div class="fj-guide">选择左侧人员，点击集号分配或取消 · Shift 连选 · 红色为重复</div>'+
    '<div class="fj-map-body"><div class="fj-team">'+people.map((p,i)=>
    '<button data-who="'+i+'" style="--h:'+hue(i)+'" aria-pressed="'+(fjPicker===p)+'"><span>'+escHtml(p)+'</span><b>'+new Set(fjParseRange(fjRanges[p])).size+'</b></button>').join('')+
    '</div><div class="fj-tiles">'+tiles.join('')+'</div></div>'+
    (total>200?'<button class="btn btn-sm" data-page="-200">上一页</button> '+(start+1)+'–'+Math.min(total,start+200)+' <button class="btn btn-sm" data-page="200">下一页</button>':'');
  box.querySelector('.fj-tiles').scrollTop=pos;
  box.querySelector('.fj-team').scrollTop=left;
  box.onclick=e=>{
    const btn=e.target.closest('button');
    if(!btn)return;
    const {who,ep,page}=btn.dataset;
    if(who!=null){fjPicker=people[who];fjAnchor=null;fjUpdateValidation();}
    if(page){fjPage=Math.max(0,start+Number(page));box.querySelector('.fj-tiles').scrollTop=0;fjUpdateValidation();}
    if(ep)fjPickEpisode(Number(ep),e.shiftKey);
  };
}
function fjPickEpisode(n,shift){
  const total=fjEffectiveTotal(), stamp=fjStamp();
  if(!fjPicker || !fjDisplayList().includes(fjPicker) || n<1 || n>total)return;
  const from=shift && fjAnchor?.stamp===stamp ? fjAnchor.n : n;
  const lo=Math.min(from,n), hi=Math.max(from,n);
  const rows=Object.entries(fjRanges).map(([p,v])=>[p,FenjiCore.parseSegments(v)]);
  if(rows.some(([,r])=>r.invalid.length || r.nums.some(k=>k>total))){
    fjView(false);return toast('请先在范围表修正格式或越界集数','warning');
  }
  const check=FenjiCore.inspect(fjRanges,total);
  const clear=!shift && check.assign[n]===fjPicker && !check.conflicts.has(n);
  const next={...fjRanges};
  for(const [p,r] of rows){
    const hits=r.nums.filter(k=>k>=lo && k<=hi);
    if(!hits.length)continue;
    next[p]=FenjiCore.numbersToRanges(r.nums.filter(k=>k<lo || k>hi));
  }
  if(!clear){
    const nums=fjParseRange(next[fjPicker]);
    for(let k=lo;k<=hi;k++)nums.push(k);
    next[fjPicker]=FenjiCore.numbersToRanges(nums);
  }
  fjRemember(); fjRanges=next;
  fjAnchor={stamp:fjStamp(),n};
  fjRenderTable(); fjSaveSession();
}
