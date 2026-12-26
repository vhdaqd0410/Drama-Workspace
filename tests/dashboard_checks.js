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
 await check("状态面板保留所有阶段，质检退回单独提示，完成归档独立",async()=>{
   const c=sandbox(); c.document.addEventListener=()=>{};c.window.addEventListener=()=>{};
   vm.runInContext(src('wb-shared'),c); c.WB=c.window.WB;
   const core=src('core');
   vm.runInContext(core.slice(core.indexOf("const WF_STATUS_OPTIONS"),core.indexOf("function qaBadgeHTML")),c);
   const html=c.statusPickerHTML("剪辑中","剪辑中");
   assert.equal((html.match(/data-choice=/g)||[]).length,11);
   assert.equal((html.match(/aria-pressed="true"/g)||[]).length,1);
   assert.match(html,/待送审/);assert.match(html,/待回传/);assert.match(html,/完成并归档/);
   assert.match(c.statusPickerHTML("修改中","质检待修复"),/质检待修复/);
   assert.doesNotMatch(c.statusPickerHTML("老状态","<script>"),/<script>/);
 });
 await check("相同长度的中文剧名使用独立面板",async()=>{
   const c=sandbox();vm.runInContext(src('wb-shared'),c);
   const key=c.window.WB.projectKey;
   assert.notEqual(key('云归'),key('山河'));
   assert.notEqual(key('山'),key('_5c71_'));
 });
 await check("流程筛选合并复审，区分制作部修改与质检修复，交付回传排在质检后",async()=>{
   const c=sandbox();c.document.addEventListener=()=>{};
   vm.runInContext(src('wb-shared'),c);vm.runInContext(src('workflow'),c);
   const f=c.window.WB.flow;
   for(const [custom_status,key] of [['二审中','审核中'],['修改中','修改中'],['待交付','待交付'],['待质检','@qa'],['已完成','已完成']])
     assert.ok(f.matches({custom_status},key));
   assert.equal(f.label({custom_status:'修改中',sync_progress:'质检未通过，自动流转到修改中'}),'质检待修复');
   assert.ok(f.rank({custom_status:'交付中'})>f.rank({custom_status:'质检中'}));
 });
 await check("按阶段筛选时顺着卡片推进，组合筛选保留，质检待修复单列",async()=>{
   const c=sandbox();c.document.addEventListener=()=>{};
   vm.runInContext(src('wb-shared'),c);vm.runInContext(src('workflow'),c);
   const f=c.window.WB.flow;
   const p=custom_status=>({custom_status});
   assert.equal(f.follow('审核中',p('二审中'),'修改中'),'修改中');
   assert.equal(f.follow('修改中',p('修改中'),'审核中'),'审核中');
   assert.equal(f.follow('待交付',p('待交付'),'待质检'),'@qa');
   assert.equal(f.follow('@active',p('修改中'),'审核中'),'@active');
   assert.equal(f.follow('分集中',p('修改中'),'审核中'),'分集中');
   assert.equal(f.follow('审核中',p('审核中'),''),'');
 });
 await check("正在质检时不覆盖当前任务，快速切换只打开最后选择的项目",async()=>{
   const c=sandbox(),opened=[];let resolveA;
   c.qa2State={running:true};c.switchTab=()=>{};c.qa2SetDir=(dir)=>opened.push(dir);
   c.api=async(_,url)=>url.endsWith('A')?new Promise(res=>resolveA=res):{ok:true,project_path:'B'};
   await c.qaStartFor('B');assert.deepEqual(opened,[]);
   c.qa2State.running=false;
   const first=c.qaStartFor('A');await c.qaStartFor('B');
   resolveA({ok:true,project_path:'A'});await first;
   assert.deepEqual(opened,['B']);
 });
 await check("初版未交齐只能复制本次核对的缺集，按首集排序，导出中不催",async()=>{
   const c=sandbox();c.document.addEventListener=()=>{};
   vm.runInContext(src('wb-shared'),c);vm.runInContext(src('workflow'),c);
   c.WB=c.window.WB;vm.runInContext(src('episode'),c);
   const d={ok:true,total:9,missing:[1,2,4,5,6,7],editor_plan:{2:'乙',1:'甲',4:'甲',5:'甲',6:'甲'}};
   assert.equal(c.initialMissingText('A',d),'《A》初版待交回\n甲　01, 04-06 集\n乙　02 集\n未分配　07 集');
   assert.match(c.WB.flow.next(c.projects[0],d),/复制缺集/);
   assert.doesNotMatch(c.WB.flow.next(c.projects[0],d),/送审|上传初版/);
   for(const extra of [{pending_count:1},{ok:false},{unnamed:['预告']},{missing:[]}]){
     assert.equal(c.initialMissingText('A',{...d,...extra}),'');
   }
 });
 await check("分集保存返回看板，阶段跟随新数据，保留月份、搜索与部门",async()=>{
    const c=sandbox(); c.document.addEventListener=()=>{};
    vm.runInContext(src('wb-shared'),c);vm.runInContext(src('workflow'),c);
    c.projects=[{name:'A',custom_status:'分集中'}];
    c.window._lastStatusChanged='A';
    const controls={filterStatus:{value:'分集中'},filterMonth:{value:'2026-12'},filterDept:{value:'一部'},globalSearch:{value:'A'}};
    c.$=id=>controls[id];
    c.api=async()=>({ok:true,sections:[{key:'group_active',projects:[{name:'A',custom_status:'剪辑中'}]}]});
    assert.equal(await c.loadProjects(),true);
    assert.deepEqual(Object.values(controls).map(it=>it.value),['剪辑中','2026-12','一部','A']);
    assert.equal(c.window.WB.flow.stage({custom_status:'修改中',qa_rework:true,sync_progress:''}),'@qa');
 });
 await check("慢盘分集同步只在原项目载入且仍在分集页时执行",async()=>{
   for(const [name,active,ready,count] of [['A',true,true,1],['B',true,true,0],['A',false,true,0],['A',true,false,0]]){
     const c=sandbox(),core=src('core');let finish, synced=0;
     c._openFenjiCore=()=>new Promise(resolve=>finish=resolve);
     c.$=id=>id==='fjProject'?{value:name}:{classList:{contains:()=>active}};
     c.fjSyncToWorkbench=()=>synced++;
     vm.runInContext(core.slice(core.indexOf('async function goFenjiSync'),core.indexOf('async function openInitialUpload')),c);
     const request=c.goFenjiSync('A');
     assert.equal(synced,0);finish(ready);await request;
     assert.equal(synced,count);
   }
 });
 await check("修改与交付只标初版，首次展开时生成分组，交付预览只有一个入口",async()=>{
   const c=sandbox();c.document.addEventListener=()=>{};c.window.addEventListener=()=>{};
   vm.runInContext(src('wb-shared'),c);
   c.WB=c.window.WB;vm.runInContext(src('episode'),c);
   const data={ok:true,total:3,present:[1,2,3],missing:[],current_count:3,editor_plan:{1:"顾",2:"齐",3:"齐"}};
   c._episodeStatusCache.A=data;
   const result=c.buildEpSummaryHtml(data,'A',null,'修改中');
   assert.match(result.html,/初版 3\/3/);
   assert.doesNotMatch(result.html,/全部输出完成|ep-person-grid/);
   const node={style:{display:'none'},dataset:{epDetail:'A'}};
   c.document.getElementById=()=>node;
   c.toggleEpMissingDetail("test",null);
   assert.match(node.innerHTML,/ep-person-grid/);
   assert.match(node.innerHTML,/齐/);
   assert.doesNotMatch(c.episodeActions('A','交付中'),/ep-delivery"/);
   assert.match(c.episodeActions('A','已完成'),/ep-delivery"/);
   assert.match(c.buildEpSummaryHtml({...data,missing:[2],present:[1,3],current_count:2,editor_plan:{2:'constructor'}},'A',null,'修改中').html,/初版缺 1/);
 });
 await check("待送审只保存阶段，不擅自启动回传或打开分秒帧",async()=>{
   const c=sandbox();let n=0;
   c.api=async()=>({ok:true});c.loadProjects=async()=>true;c.submitReview=()=>n++;
   await c.updateStatus('A','待提交审核');
   assert.equal(n,0);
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
 await check("审核下拉与快捷按钮只提示本轮链接，待交付快捷按钮保留模板选择",async()=>{
 const c=sandbox(),opens=[],requests=[];
 c.window.WB={fmReview:{open:(name,mode)=>opens.push([name,mode]),seed(){}}};
 c.api=async(m,p,b)=>{if(m==='GET')return {ok:true,sections:[]};requests.push(b);return {ok:true,prompt_review:b.custom_status==='审核中'}};
 c.getBadge=()=>({cls:'review'});c.refreshProjectStatus=()=>{};
 await c.onStatusChange("A",{value:'审核中',getAttribute:()=>'剪辑中',setAttribute(){}});
 await c.updateStatus("A","审核中");await c.updateStatus("A","修改中");
 assert.deepEqual(opens,[["A","link"],["A","link"]]);
 c.pickDeliveryTemplate=async()=>null;
 assert.equal(await c.updateStatus("A","待交付"),false);assert.equal(requests.length,3);
 c.pickDeliveryTemplate=async()=>"demo-tpl";await c.updateStatus("A","待交付");
 assert.equal(requests.at(-1).delivery_template,"demo-tpl");
 });
 await check("紧凑响应按索引还原完整列表，制作部与组内顺序不变",async()=>{
 const c=sandbox();let received;c.updateLightLists=()=>{};
 c.window.WB={fmReview:{seed:x=>{received=x}}};
 c.api=async()=>({ok:true,sections:[{key:'group_active',projects:[{name:'A'}]},{key:'prod',projects:[{name:'C'},{name:'B'}]}],
 board_indices:{production:[2,1],group_all:[0],group_completed:[]},reviews:{A:{number:3}}});
 assert.equal(await c.loadProjects(),true);assert.equal(c.allProjects.production.map(p=>p.name).join(','),'B,C');
 assert.equal(c.allProjects.group_all[0].name,'A');assert.equal(received.A.number,3);
 });
})();
