// 分集初始化: FJ 变量, fjLoad, fjSave, loadFenjiProjects
/* ============ Fenji v2 (借鉴分集程序) ============ */
const FJ_KEY_PERSONS = 'wb_fj_persons';
const FJ_KEY_TEMPLATES = 'wb_fj_templates';
const FJ_KEY_HISTORY = 'wb_fj_history';
const FJ_KEY_SESSION = 'wb_fj_session';
const FJ_DEFAULTS = ["张大强","陈陆杰","任显翔","陈春阳","程梦","张靖杰","金文龙","刘梦真","张淯升","杨倩","袁绍杰","陈浩博","王田田","王傲雪","李钊琦"];

let fjPersons = fjLoad(FJ_KEY_PERSONS, FJ_DEFAULTS.slice());
let fjSelected = [];
let fjRanges = {};      // { personName: "1-10,68-70" }
let fjHist = fjLoad(FJ_KEY_HISTORY, []);
let fjSuppressSaveHist = false;

function fjLoad(k, def){ try{ const s = localStorage.getItem(k); if(s) return JSON.parse(s); } catch(e){} return def; }
function fjSave(k, v){ try{ localStorage.setItem(k, JSON.stringify(v)); } catch(e){} }

async function loadFenjiProjects(targetName){
  // 序列守卫：并发调用时只有「最新一次」允许写 DOM。
  // 否则一个较慢的旧的无参调用会在稍后完成，把指定打开的目标项目覆盖掉。
  var _seq = (window._fjLoadSeq || 0) + 1;
  window._fjLoadSeq = _seq;
  var _isLatest = function(){ return window._fjLoadSeq === _seq; };
  // 并行发两个请求：团队成员 + 项目轻列表
  // （原来串行 await，白白多等一个网络往返；打开分集页时会明显卡一下）
  var _teamP = api('GET','/api/team/members').catch(function(){ return null; });
  var _lightP = api('GET','/api/projects/light').catch(function(){ return null; });
  // 以「团队成员配置」为准重建剪辑师列表：离职移除、新人加入、按角色排序（组长→卡前→卡后）
  try{
    const td = await _teamP;
    if(!_isLatest()) return;
    if(td){
    const _roleOf = function(m){
      var t = (m && m.title) || '';
      if(t.indexOf('组长') >= 0) return '组长';
      if(t.indexOf('卡前') >= 0 || t.indexOf('一卡') >= 0) return '卡前';
      return '卡后';
    };
    // 已离职的不进列表：精确到日则到期即移除；只填到月则当月视为离职
    var _curYM = (function(){ var d = new Date(); return d.getFullYear() + '-' + String(d.getMonth()+1).padStart(2,'0'); })();
    var _today = (function(){ var d = new Date(); return d.getFullYear() + '-' + String(d.getMonth()+1).padStart(2,'0') + '-' + String(d.getDate()).padStart(2,'0'); })();
    const _isResigned = function(m){
      var rd = String((m && m.resign_date) || '').trim();
      if(!rd) return false;
      if(rd.length <= 7) return rd <= _curYM;
      return rd <= _today;
    };
    const _ROLE_ORDER = {'组长':0, '卡前':1, '卡后':2};
    const team = ((td && td.members) || []).filter(function(m){ return m && m.name && !_isResigned(m); }).map(function(m){
      return { name: m.name, role: _roleOf(m) };
    });
    team.sort(function(a,b){
      var d = (_ROLE_ORDER[a.role]??9) - (_ROLE_ORDER[b.role]??9);
      if(d) return d;
      return a.name > b.name ? 1 : (a.name < b.name ? -1 : 0);
    });
    window._teamRole = {};
    team.forEach(function(x){ window._teamRole[x.name] = x.role; });
    var teamNames = team.map(function(x){ return x.name; });
    window._teamNames = teamNames;
    // 手动新增的额外人员（不在团队里）单独记录，避免每次重建被冲掉
    var manual = [];
    try{ manual = JSON.parse(localStorage.getItem('wb_fj_manual') || '[]'); }catch(e){ manual = []; }
    if(!Array.isArray(manual)) manual = [];
    manual = manual.filter(function(n){ return n && teamNames.indexOf(n) < 0; });
    window._fjManual = manual;
    fjPersons = teamNames.concat(manual);
    fjSelected = fjSelected.filter(p => fjPersons.includes(p) || !!fjRanges[p]);
    fjSave(FJ_KEY_PERSONS, fjPersons);
    }   // end if(td)
  }catch(_){}
  try{
    const data = await _lightP;
    if(!_isLatest()) return;   // 已被更新的调用取代，放弃写 DOM
    if (!data) throw new Error('项目列表暂不可用');
    fenjiLight = Array.isArray(data) ? data : (data.projects || []);
    // 目标项目可能不在 light 列表里（如已完成项目只在 group_completed 桶）：
    // 动态补进去，否则下拉选不中、后续 readFromProject 会拿到空项目名
    if(targetName && !fenjiLight.some(p => p && p.name === targetName)){
      let _te = 0, _scope = 0;
      try{
        const _pd = await api('GET','/api/project/'+encodeURIComponent(targetName)+'/episodes_plan');
        _te = (_pd && _pd.total_episodes) || 0;
        _scope = _pd?.leader_partial_episodes || 0;
      }catch(_){}
      if(!_isLatest()) return;
      fenjiLight.unshift({ name: targetName, total_episodes: _te, leader_partial_episodes:_scope, custom_status: '', department: '' });
    }
    if(!targetName && fjScopeProject && !fenjiLight.some(p=>p.name===fjScopeProject)){
      // 已归档项目不在轻量列表中，后台刷新时仍保留正在编辑的选项。
      const input=$('fjTotal');
      fenjiLight.unshift({name:fjScopeProject,total_episodes:input.dataset.suggested?0:Number(input.value),leader_partial_episodes:fjScopeLimit});
    }
    if(fenjiLight.length > 0){
      const savedVal = targetName || $('fjProject').value;
      const _opts = fenjiLight.map(function(p){
        const name=WB.escHtml(p.name);
        return '<option value="' + name + '">' + name + ' (' + (Number(p.total_episodes) || '?') + '集)</option>';
      }).join('');
      $('fjProject').innerHTML = '<option value="">— 选择项目 —</option>' + _opts;
      if(savedVal) $('fjProject').value = savedVal;
      if(!targetName && savedVal){
        const limit=fjScopeFor(savedVal);
        const knownTotal=fenjiLight.find(p=>p.name===savedVal)?.total_episodes;
        if(fjScopeProject!==savedVal){
          fjSetProjectTotal(knownTotal);
          fjScopeDraft(savedVal,limit,{});
        }else{
          if(knownTotal && $('fjTotal').dataset.suggested)fjSetProjectTotal(knownTotal);
          if(limit!==fjScopeLimit)fjScopeSaved(savedVal,limit);
        }
      }
      // Also update headTailPerson dropdown
      const sel = $('fjHeadTailPerson');
      if(sel){
        sel.innerHTML = '<option value="">选一位...</option>' + fjPersons.map(function(p){
          return '<option value="' + WB.escHtml(p) + '">' + WB.escHtml(p) + '</option>';
        }).join('');
      }
    }
  }catch(e){ if(!_isLatest()) return; updateLightLists(); }
  if(!_isLatest()) return;
  // 从后端恢复模板/目标路径（重开软件自动恢复）
  try{ if(typeof fjLoadPersistedSettings === 'function') await fjLoadPersistedSettings(); }catch(_){}
  // 加载人员模板
  try{ if(typeof fjLoadPersonTemplates === 'function') await fjLoadPersonTemplates(); }catch(_){}
  if(!_isLatest()) return;
  fjRenderChips();
  fjRenderHeadTail();
  fjRenderHistSelect();
  // 问题1：指定了目标项目时跳过 session 恢复，避免 setTimeout 覆盖跳转目标
  // 2026-12 用户第二次反馈仍会带出上一轮分集：现彻底关闭自动恢复。
  // 同步后本就不应保留旧内容；仅在用户主动「从历史载入」时才恢复。
  // if(!targetName) fjRestoreSession();
  fjRenderTable();
  fjUpdateValidation();
}
async function loadQAProjects(){ await loadFenjiProjects(); }

function fjOnProjectChange(){
  window._fjOpenVersion=(window._fjOpenVersion||0)+1;
  window._fjPendingTarget='';
  const name=$('fjProject').value;
  if(name===fjScopeProject)return;
  fjResetUndo();
  const entry=fenjiLight.find(p=>p.name===name) ||
    (typeof projects!=='undefined' && projects.find(p=>p.name===name));
  fjSetProjectTotal(entry?.total_episodes);
  // 切项目时不将上个项目的集号和后段草稿带入新项目。
  fjScopeDraft(name,entry?.leader_partial_episodes,{});
  fjRenderTable();
  // 手动切换项目 → 退出调整模式
  try{ if(typeof fjAdjustMode !== 'undefined' && fjAdjustMode.active){ fjAdjustMode = { active:false, project:'' }; if(typeof fjRenderAdjustBar==='function') fjRenderAdjustBar(); } }catch(_){}
  if(!name){ fjClearAll(); fjResetUndo(); return; }
  fjUpdateValidation();
  // Check reuse from history
  const hit = fjHist.find(h => h.path === name || h.name === name);
  if(hit && confirm(`检测到项目 "${name}" 有历史分集记录，是否沿用上次的人员分配？`)){
    fjSuppressSaveHist = true;
    fjRestoreHistEntry(hit);
    setTimeout(() => { fjSuppressSaveHist = false; }, 100);
    return;
  }
  fjSaveSession();
}

