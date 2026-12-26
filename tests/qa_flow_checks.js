'use strict';
// No network or filesystem effects. Simulate a slow folder API and a changed QA report.
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm');
const src=name=>fs.readFileSync(__dirname+'/../static/js/'+name+'.js','utf8');
const make=()=>{
  const calls=[],nodes={};
  const el=id=>nodes[id]??={style:{},value:'',classList:{add(){},remove(){},contains:()=>true}};
  const ctx=vm.createContext({
    console,window:{},document:{addEventListener(){},getElementById:el,querySelectorAll(){return[];}},
    $:el,toast(){},clearInterval(){},setTimeout(){throw Error('不能按定时器回传');},
    setInterval(){throw Error('不能按定时器判断目录已加载');},
    api:()=>{throw new Error('unexpected API call');}
  });
  for(const name of ['deliverables','qa'])vm.runInContext(src(name),ctx);
  ctx.qa2Log=ctx.renderDeliverablesModal=()=>{};
  const state=ctx._deliverablesState;
  ctx.deliverFolders=runId=>calls.push([runId,state.projectName,...Object.keys(state.selectedFolders)]);
  el('qa2ProjectName').value='A';el('qa2Dir').value='O:/A/000交付/';
  const report={run_id:18,project_path:'o:/a/000交付',status:'done',is_running:false,total:2,done:2,passed:2,failed:0,warnings:0,qa_result_file:'one'};
  Object.assign(ctx.qa2State,{lastReportReady:true,tmpProjectName:'A',tmpProjectPath:'O:/A/000交付/',lastResult:report});
  return {ctx,calls,nodes,el,report};
};
const tick=()=>new Promise(r=>setImmediate(r));
(async()=>{
 {
  const {ctx}=make();
  const selection=[];let release;
  ctx.qa2SetDir=(...v)=>selection.push(v);
  ctx.api=(_verb,url)=>new Promise(resolve=>{
    assert.match(url,/selected=O%3A%2FA/);
    release=resolve;
  });
  const first=ctx.qa2PickBrowse({name:'A',path:'O:/A'});
  ctx.qa2CloseBrowse();
  release({ok:true,project_path:'O:/A/旧版本'});
  await first;
  assert.deepEqual(selection,[]);
  const second=ctx.qa2PickBrowse({name:'A',path:'O:/A'});
  release({ok:true,project_path:'O:/A/成品'});
  await second;
  assert.deepEqual(selection,[['O:/A/成品','A']]);
 }
 for(const failed of [0,1]){
  const {ctx,el,report}=make();
  assert.equal(ctx.qa2Passed({...report,inspection_only:true}),false);
  report.failed=failed;report.passed=2-failed;
  ctx.qa2UpdateButtons();
  assert.equal(el('qa2DeliverBtn').hidden,!!failed,'报告有失败时隐藏回传');
  assert.equal(el('qa2RecheckBtn').hidden,!failed,'仅有失败时提供重检');
  assert.equal(el('qa2LocateBtn').hidden,!failed);
  el('qa2ProjectName').value='B';
  ctx.qa2UpdateButtons();
  assert.equal(el('qa2PassFailRow').style.display,'none');
 }
 for (const next of ['match','wrong-dir','absent-dir','extra-root','old-run','wrong-report-dir','changed','failed','closed','another','error','stale','incomplete','unconfirmed','running']) {
  const {ctx,el,report,calls}=make();
  let finish;
  ctx.api=async (method,path)=>{
    if(path.endsWith('/qa_status'))return {...report,project_path:next==='wrong-report-dir'?'O:/B':report.project_path,run_id:next==='old-run'?10:18,is_running:next==='running',failed:next==='failed'?1:0,
        done:next==='incomplete'?1:2,qa_result_file:next==='stale'?'other':'one'};
    if(path.startsWith('/api/output_files/A?'))return new Promise(r=>finish=r);
    return {files:[],folders:[{name:'other'}]};
  };
  Object.assign(ctx._deliverablesState,{folders:[{name:'old'}]});
  const task=ctx.qa2PassToDelivery();
  await tick();assert.deepEqual(calls,[]);
  if (['failed','stale','running','incomplete','old-run','wrong-report-dir'].includes(next)){
    assert.equal(finish,undefined);
  }else{
    assert.ok(finish,'等待本项目交付目录');
    if(next==='closed')ctx.closeDeliverablesModal();
    if(next==='another')await ctx.openDeliverablesModal('B','delivery');
    if(next==='changed')el('qa2ProjectName').value='B';
    finish(next==='error'?{ok:false,message:'未能加载'}:{files:[],folders:[{name:'000交付',path:'000交付',abs_path:next==='wrong-dir'?'O:/B/000交付':next==='absent-dir'?'':'O:\\A\\000交付'},...(next==='extra-root'?[{name:'other',abs_path:'o:/other'}]:[])],
      delivery_check:next==='unconfirmed'?{all_ok:false}:{all_ok:true}});
  }
  await task;await tick();
  assert.deepEqual(calls,next==='match'?[[18,'A','000交付']]:[],next);
 }
 console.log('PASS 质检结果分流、目录加载慢、项目切换、窗口关闭、缺件与过期报告');
})().catch(e=>{console.error(e);process.exitCode=1;});
