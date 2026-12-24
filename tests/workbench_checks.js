// Node 18+。所有弹窗、时间、网络请求均在内存中模拟。
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const src=name=>fs.readFileSync(__dirname+'/../static/js/'+name+'.js','utf8');
const el={}, requests=[], storage={};
function node(){
  return {style:{},value:'',checked:false,querySelectorAll:()=>[],querySelector:()=>null,
    remove(){delete el[this.id]},setAttribute(){}};
}
const c={console,Date,Blob,atob,setInterval(){},setTimeout(){throw Error('不应靠超时完成保存')},
  document:{body:{appendChild(x){el[x.id]=x}},getElementById:id=>el[id],createElement:node,
    querySelectorAll:()=>[],querySelector:()=>null,addEventListener(){},removeEventListener(){}},
  $:id=>el[id],jsq:s=>s,toast(){},confirm:()=>true,
  localStorage:{getItem:k=>storage[k],setItem:(k,v)=>storage[k]=v}};
c.window=c;
for(const id of ['fjProject','fjTotal','fjValidation','fjFill','fjUndo','fjHeadTailOn','fjHeadTailNum','fjHeadTailPerson','fjPersonTplSelect','notifBadge','taskBadge']) el[id]=node();
const run=s=>vm.runInContext(s,c);
vm.createContext(c);
for(const f of ['fenji-core','fenji-init','fenji-assign','deliver-batch','notifications']) run(src(f));
const inspect=c.FenjiCore.inspect;
assert.equal(inspect({甲:'1-3，5、8 ~ 9',乙:'4；6-7'},9).error,'');
for(const range of ['0','99','3-2','a','2-100000000','1-3、3','1,01','2-3-4']) assert.ok(inspect({甲:range},5).error,range);
const dup=inspect({甲:'1-3,6-8',乙:'2,8-9'},10);
assert.equal(dup.conflicts.size,2);
assert.equal(dup.problems.size,2);
assert.equal(dup.missing.join(','),'4,5,10');
assert.ok(c.parsePasteEpisodes('甲：1-4\n乙：4-7').error);
assert.equal(c.parsePasteEpisodes('第1集 - 张三\n李四：2-6、12-15').assign[13],'李四');
console.log('PASS 多段、全角标点、重复、倒序、越界和粘贴校验');
el.fjProject.value='A';el.fjTotal.value='10';el.fjPersonTplSelect.value='T';
let resets=0;
Object.assign(c,{fjRenderTable(){c.fjUpdateValidation()},fjRenderChips(){},fjSaveSession(){},fjMaybeSaveHist(){},fjLoadTemplates:async()=>{},fjCopyResult(){},loadProjects:async()=>{},jumpToProject(){},fjResetAfterSync(){resets++}});
run("fjSelected=['甲','乙'];fjRanges={甲:'1-2',乙:'4-5'};fjPicker='甲'");
c.fjPickEpisode(3,false);
c.confirm=()=>{throw Error('转交不应弹窗')};
c.fjPickEpisode(6,true);
c.confirm=()=>true;
assert.equal(run('fjRanges.甲'),'1-6');
assert.equal(run('fjRanges.乙'),'');
c.fjUndo();
assert.equal(run('fjRanges.乙'),'4-5');
run("fjRanges={甲:'1-3,3',乙:'3-4'}");
c.fjPickEpisode(3,false);
assert.equal(c.fjUpdateValidation().error,'');
assert.equal(run('fjRanges.乙'),'4');
c.fjResetUndo();
run("fjPersons=['甲','乙'];fjSelected=['甲','乙'];fjRanges={甲:'1-2,9-10',乙:'3-8'};fjPersonTemplates={T:['甲','丙']}");
c.fjApplyPersonTemplate();
assert.equal(run('fjRanges.乙'),undefined);
c.fjAllocateMissing();
assert.equal(run('fjRanges.甲'),'1-2,9-10');
assert.equal(run('fjRanges.丙'),'3-8');
c.fjRemovePerson('丙');assert.equal(run('fjSelected.length'),1);
c.fjUndo();assert.equal(run('fjRanges.丙'),'3-8');
el.fjHeadTailOn.checked=true;el.fjHeadTailNum.value='6';el.fjHeadTailPerson.value='甲';
const prev=c.fjStamp();c.fjAssign();assert.equal(c.fjStamp(),prev);
console.log('PASS 模板换人、保留多段、补缺、移除、撤销、头尾越界不改原分配');
(async()=>{
  let reply={ok:true,file_b64:'YQ==',fileName:'a.xlsx'};
  c.api=async(method,path)=>{requests.push(path);return reply};
  run("fjExportState.selectedTemplate='t.xlsx';fjExportState.targetPath='out.xlsx';fjRanges.丙='2-8'");
  await c.fjSyncToWorkbench();assert.equal(requests.length,0);assert.equal(el.fjTimeModal,undefined);
  run("fjRanges.丙='3-8'");
  const settle=()=>new Promise(r=>setImmediate(r));
  let pending=c.fjSyncToWorkbench();await settle();
  assert.ok(el.fjTimeModal);assert.equal(requests.length,0);
  c.fjCloseTimeModal();await pending;assert.equal(resets,0);assert.equal(requests.length,0);
  pending=c.fjSyncToWorkbench();await settle();await c.fjDoExport(true,true);await pending;
  assert.deepEqual(requests,['/api/fenji/export_excel']);assert.equal(resets,0);
  reply.target_saved='out.xlsx';requests.length=0;
  pending=c.fjSyncToWorkbench();await settle();await c.fjDoExport(true,true);await pending;
  assert.deepEqual(requests,['/api/fenji/export_excel','/api/bulk/import_episodes','/api/project/A/custom_status']);
  assert.equal(resets,1);
  console.log('PASS 确认前不写盘，冲突、取消或目标未写入不提交，成功后仅重置一次');
  let date='2026-12-16',today='2026-12-19';
  c.api=async()=>({ok:true,today,overdue:[{name:'A',date}],todos:[{count:3}]});
  await c.loadNotifications();assert.equal(el.notifBadge.textContent,4);
  c.notifDismiss('overdue:A');await settle();assert.equal(el.notifBadge.textContent,3);
  date='2026-12-17';await c.loadNotifications();assert.equal(el.notifBadge.textContent,4);
  c.notifDismiss('overdue:A');await settle();today='2026-12-20';await c.loadNotifications();
  assert.equal(el.notifBadge.textContent,4);
  console.log('PASS 通知按待办条数计数，改期和跨天恢复提醒');

  run(src('tabs'));
  const project={name:'前段 & 合作',leader_partial_episodes:0};
  const scope={...node(),removeAttribute(){}}, cached={...project};
  c.projects=[cached]; c.allProjects={}; c.allSections=[];
  const calls=[];
  let done;
  c.api=(method,url,data)=>new Promise(resolve=>{calls.push({method,url,data}); done=resolve;});
  const change=c.saveLeaderScope(project,30,scope);
  await c.exportCommissionReport();
  await c.saveLeaderScope(project,40,scope);
  assert.equal(calls.length,1);
  assert.equal(calls[0].url,'/api/project/'+encodeURIComponent(project.name)+'/leader_scope');
  assert.equal(calls[0].data.previous,0);
  assert.equal(project.leader_partial_episodes,0);
  done({ok:true});await change;
  assert.equal(cached.leader_partial_episodes,30);
  assert.match(c.leaderScopeButtons(project),/data-limit="30" aria-pressed="true"/);
  const conflict=c.saveLeaderScope(project,0,scope);
  assert.equal(calls[1].data.previous,30);
  done({ok:false,message:'范围已变化'});await conflict;
  assert.equal(project.leader_partial_episodes,30);
  assert.equal(cached.leader_partial_episodes,30);
  console.log('PASS 组奖范围保存中不重复提交或导出，保存成功同步卡片，冲突时保留原值');
})().catch(e=>{console.error(e);process.exitCode=1});
