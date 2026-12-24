// Node 18+，模拟并发请求与保存失败。无网络、无真实项目。
const fs=require("node:fs"),vm=require("node:vm"),assert=require("node:assert/strict");
const src=f=>fs.readFileSync(__dirname+"/../static/js/"+f+".js","utf8");
async function check(name,run){
  try{await run();console.log('PASS',name)}catch(e){console.error('FAIL',name,e.message);process.exitCode=1}
}
const sandbox=()=>{
 const log=[],ctx={console,projects:[{name:'A',custom_status:'剪辑中'}],allSections:[],window:{},document:{getElementById:()=>null,querySelectorAll:()=>[],querySelector:()=>null},setTimeout:()=>0,clearTimeout(){},localStorage:{setItem(){},getItem(){return null}},log,toast:(msg,type)=>log.push(type),api:async()=>({ok:false,message:'拒绝保存'}),hideProjectsSkeleton(){},updateLightLists(){},updateDepartmentFilter(){},renderDashboard(){},loadAllEpisodeSummary(){},$(){return {}}};
 vm.createContext(ctx);
 vm.runInContext(src('project'),ctx);
 return ctx
};
(async()=>{
 await check("相同长度的中文剧名使用独立面板",async()=>{
   const c=sandbox();vm.runInContext(src('wb-shared'),c);
   const key=c.window.WB.projectKey;
   assert.notEqual(key('云归'),key('山河'));
   assert.notEqual(key('山'),key('_5c71_'));
 });
 await check("流程条与审核、修改、交付、质检状态一致",async()=>{
   const c=sandbox(),s=src('core');
   vm.runInContext(s.match(/const WF_STEPS=.*?;/)[0]+s.slice(s.indexOf('function getStepIndex'),s.indexOf('function qaBadgeHTML')),c);
   for(const [status,label] of [['二审中','审核'],['修改中','修改'],['待交付','交付'],['待质检','质检'],['已完成','完成']])
     assert.ok(c.workflowHTML(status).includes('wf-dot active">')&&c.workflowHTML(status).split('wf-dot active">')[1].split('</div></div>')[0].endsWith(label));
 });
 await check("空进度、旧任务、失败或数量不足不能推进审核",async()=>{
   for(const task of [null,{batch_id:'old',status:'done',current:1,total:1},{batch_id:'new',status:'error'},{batch_id:'new',status:'done',current:0,total:1},{batch_id:'new',status:'done',current:1,total:1}]){
     const c=sandbox();let timer,result='';
     c.setTimeout=fn=>timer=fn;
     c.fetch=async path=>{assert.match(path,/^\/api\/deliver_status\//);return {ok:true,headers:{get:()=>'application/json'},json:async()=>({task})}};
     vm.runInContext(src('wb-shared'),c);
     c.window.WB.watchBatch('A','new',()=>{},()=>result='done',()=>result='failed');
     await timer();assert.equal(result,task?.batch_id==='new'&&task?.current===1?'done':'failed');
   }
 });
 await check("切换回传目录清空原来的勾选，迟到响应不能切回旧目录",async()=>{
   const c=sandbox();vm.runInContext(src('deliverables'),c);
   const state=vm.runInContext('_deliverablesState',c);
   Object.assign(state,{projectName:'A',mode:'revising',subpath:'',selected:{'01.mp4':true},selectedFolders:{old:true}});
   let resolveFirst;
   c.renderDeliverablesModal=()=>{};
   c.api=async(_,path)=>path.endsWith('=old')?new Promise(r=>resolveFirst=r):[{name:'new.mp4'}];
   const prev=c.navDelivFolder('old');
   await c.navDelivTo('new');
   resolveFirst([{name:'old.mp4'}]);await prev;
   assert.equal(state.files[0].name,'new.mp4');
   assert.equal(Object.keys(state.selected).length+Object.keys(state.selectedFolders).length,0);
 });
 await check("修改列表无目录也可一键续建，等待期间防重，切换项目不回刷",async()=>{
   const c=sandbox();vm.runInContext(src('deliverables'),c);
   const state=c._deliverablesState, box={};
   Object.assign(state,{projectName:'A',mode:'revising',subpath:'',session:{},nextRevision:'1224修改'});
   c.htm=c.jsq=String;c.$=()=>box;
   c.renderDeliverablesModal();
   assert.match(box.innerHTML,/新建 1224修改/);
   let posted=0,finish;
   c.api=async(method,url,data)=>{
     assert.equal(method,'POST');assert.equal(data.action,'mkdir_revision');
     posted++;return new Promise(done=>finish=done);
   };
   const prev=c.delivNewTodayRevFolder();
   assert.match(c.todayRevisionButton(),/disabled/);
   await c.delivNewTodayRevFolder();assert.equal(posted,1);
   state.projectName='B';finish({ok:true,name:'1224修改'});await prev;
   assert.equal(posted,1);state.projectName='A';
   assert.doesNotMatch(c.todayRevisionButton(),/disabled/);
   state.subpath='1224修改';assert.equal(c.todayRevisionButton(),'');
   state.subpath='';c.renderDeliverablesModal=()=>{};
   c.api=async method=>method==='POST'?{ok:true,name:'1224二次修改'}:
     {folders:[{name:'1224二次修改'}],files:[],next_revision_folder:'1224三次修改'};
   await c.delivNewTodayRevFolder();
   assert.match(c.todayRevisionButton(),/新建 1224三次修改/);
   assert.equal(state.folders[0].name,'1224二次修改');
 });
 await check("个人卡片点开保留正常集号和自定义数量，同名不合并，补录不生成假集号",async()=>{
   const c=sandbox();c.setInterval=()=>0;vm.runInContext(src('tabs'),c);
   const button={},dialog={setAttribute(){},querySelector(){return {}},showModal(){}};
   c.escHtml=s=>String(s).replace(/</g,'&lt;');
   c.FenjiCore={numbersToRanges:nums=>nums.join('、')};
   c.document.body={append(){}};c.document.createElement=()=>dialog;
   const panel={querySelector:()=>null,querySelectorAll:()=>[button]};
   const card={name:'甲',role:'二卡剪辑',annual_total:7,custom_episodes:5,details:[
     {project:'同名',episodes:['3','7']},
     {project:'同名',is_custom:true,count:3,detail:'<说明>'},
     {project:'补录',is_custom:true,count:2,detail:''}]};
   c.renderPersonCards(panel,{cards:[card]},'2026-12');
   assert.match(panel.innerHTML,/含自定义 5 集/);
   button.onclick();
   assert.match(dialog.innerHTML,/合计 7 集.*分集 2 集 · 自定义 5 集/);
   assert.match(dialog.innerHTML,/3、7/);
   assert.equal((dialog.innerHTML.match(/同名/g)||[]).length,2);
   assert.match(dialog.innerHTML,/&lt;说明/);
   assert.doesNotMatch(dialog.innerHTML,/1、2、3|<说明/);
 });
 await check("同步轮询只查当前项目，失败时不跳到分集页",async()=>{
   const c=sandbox(),calls=[],queue=[];
   c.confirm=()=>true;c.WB={projectKey:x=>x};c.loadProjects=async()=>{};
   c.setTimeout=fn=>queue.push(fn);
   c.api=async(_,path)=>{
     calls.push(path);
     if(path.includes('check_on_group'))return {ok:true,on_group:false};
     if(path.includes('sync_status'))return {ok:true,alive:false,sync_status:'pending',sync_progress:'同步失败'};
     return {ok:true};
   };
   await c.syncMaterial('A');
   await queue.shift()();
   assert.equal(calls.includes('/api/projects'),false);
   assert.ok(calls.includes('/api/sync_status/A'));
   assert.ok(c.log.includes('error'));
   assert.equal(queue.length,0);
 });
 await check("状态保存失败后恢复原值且允许重试",async()=>{
 const c=sandbox(),sel={value:"审核中",getAttribute:()=>"剪辑中",querySelectorAll:()=>[{value:""}]};
 await c.onStatusChange("A",sel);assert.equal(sel.value,"剪辑中");assert.equal(sel.disabled,false)
 });
 await check("快捷按钮不能将业务失败提示为成功",async()=>{
 const c=sandbox();await c.updateStatus("A","修改中");assert.ok(!c.log.includes("success")&&c.log.includes("error"),JSON.stringify(c.log))
 });
 await check("扫描被拒绝时不显示成功",async()=>{
 const c=sandbox();await c.scanProjects();assert.equal(c.log.includes("success"),false)
 });
 await check("服务异常保留上次成功的项目列表",async()=>{
 const c=sandbox();await c.loadProjects();assert.equal(c.projects.length,1)
 });
 await check("保存与刷新重叠时最后一次刷新生效",async()=>{
 const c=sandbox();let count=0,release;
 c.api=async(m,p)=>{if(!p.startsWith('/api/projects'))return {};const n=++count;if(n===1)await new Promise(r=>release=r);return {ok:true,sections:[{key:"group_active",projects:[{name:"A",custom_status:n===1?"剪辑中":"审核中"}]}]}};
 const a=c.loadProjects();const b=c.loadProjects();release();await Promise.all([a,b]);assert.equal(c.projects[0].custom_status,'审核中');assert.equal(count,2)
 });
 await check("分集刷新失败不提示已刷新",async()=>{
 const c=sandbox();vm.runInContext(src('episode'),c);
 c.fetchEpisodeStatus=async()=>({ok:false,message:'离线'});c.updateCardEpisodeSummary=()=>{};
 await c.refreshProjectStatus("A");assert.ok(c.log.includes("error")&&!c.log.includes("success"),JSON.stringify(c.log))
 })
})();
