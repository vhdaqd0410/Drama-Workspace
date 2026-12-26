'use strict';
// 页面图标、动效设置及提示。无真实剪贴板或用户数据。
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const read=name=>fs.readFileSync(__dirname+'/../'+name,'utf8');
const template=read('templates/index.html');
assert.ok(!template.includes('{#'),'CSS 中紧贴左花括号的 ID 选择器会变成模板注释');
const children=[],timeouts=[],doc={documentElement:{dataset:{}},getElementById:()=>({appendChild:x=>children.push(x)})};
const create=tag=>({tag,children:[],style:{},setAttribute(k,v){this[k]=v},
  appendChild(v){this.children.push(v);return v},classList:{add(){}},remove(){this.removed=true}});
doc.createElement=create;
const ctx=vm.createContext({window:{},document:doc,setTimeout:(fn,ms)=>{timeouts.push({fn,ms});return timeouts.length},clearTimeout(){}});
vm.runInContext(read('static/js/wb-shared.js'),ctx);
const wb=ctx.window.WB;
assert.equal(wb.icon('"><bad'),"");
const tags=[...template.matchAll(/<symbol id="wb-ic-([a-z0-9-]+)"/g)].map(m=>m[1]);
assert.ok(tags.length>=26);
assert.equal(tags.length,new Set(tags).size);
for (const m of template.matchAll(/href="#wb-ic-([^"]+)"/g)) assert.ok(tags.includes(m[1]),m[1]);
assert.match(wb.icon('folder'),/#wb-ic-folder/);
assert.match(wb.icon('folder'),/aria-hidden="true"/);
console.log('PASS shared icons and safe names');
const label='<strong>保留项目名原文</strong>';
wb.toast(label,'success',6500);
assert.ok(children[0].children.some(node=>node.textContent===label));
assert.ok(children[0].children.some(node=>node.tag==='button'&&node['aria-label']==='关闭提示'));
assert.equal(timeouts[0].ms,6500);
wb.toast('故障','error');
assert.equal(children[1].role,'alert');
console.log('PASS text-only messages, live announcements and duration');
const tabs=template.slice(template.indexOf('<div class="tabs"'),template.indexOf('id="wbTaskDock"'));
assert.equal((tabs.match(/class="tab(?: active)?"/g)||[]).length,8);
assert.equal((tabs.match(/role="tab"/g)||[]).length,8);
assert.match(template,/data-wb-motion=quiet/);
assert.match(template,/prefers-reduced-motion:\s*reduce/);
console.log('PASS keyboard navigation and motion preference hooks');

const core=read('static/js/core.js');
const sk={classList:{contains:()=>false,add(){}},innerHTML:''};
const charts={hidden:true};
ctx.$=k=>k==='dashSkeleton'?sk:k==='overviewCharts'?charts:null;
vm.runInContext(core.slice(core.indexOf('function _skProjectBlocks'),core.indexOf('// 真正移除遮罩')),ctx);
ctx.showProjectsSkeleton();
assert.ok(sk.innerHTML.includes('dash-sk-flow'),'缺少阶段筛选栏占位');
assert.ok(!sk.innerHTML.includes('dash-sk-charts'),'收起的图表不应占首屏');
assert.equal((sk.innerHTML.match(/class="dash-sk-stat"/g)||[]).length,5);
assert.equal((sk.innerHTML.match(/class="sk-stage sk-bar"/g)||[]).length,8);
charts.hidden=false;
ctx.showProjectsSkeleton();
assert.ok(sk.innerHTML.includes('dash-sk-charts'));
console.log('PASS loading layout matches chart visibility and stages');

const msg=children[0],close=msg.children[2];
msg.onmouseenter();
msg.onfocusin();
const pausedCount=timeouts.length;
msg.onmouseleave();
assert.equal(timeouts.length,pausedCount,'键盘焦点仍在时不能恢复定时器');
msg.onfocusout();
assert.equal(timeouts.length,pausedCount+1);
close.onclick();
const finish=timeouts.at(-1);
assert.ok(finish.ms<=200);
msg.onmouseleave();msg.onfocusout();close.onclick();
assert.equal(timeouts.at(-1),finish,'移出或重复点击不能打断关闭');
finish.fn();assert.ok(msg.removed);
doc.documentElement.dataset.wbMotion='quiet';
wb.toast('静态模式');children.at(-1).children[2].onclick();
assert.ok(children.at(-1).removed);
console.log('PASS pointer and keyboard pause, idempotent close, quiet mode');

const fj=template.slice(template.indexOf('id="tab-fenji"'),template.indexOf('id="tab-qa"'));
assert.equal((fj.match(/class="fj-actions-line"/g)||[]).length,2);
for(const action of ['fjAssign','fjAllocateMissing','fjUndo','fjAutoAlignAll','readFromProject','showPasteEpisodesModal','fjSyncFromExcel','fjSyncFromExcelExact','fjSyncMasterWorkload','fjPickTemplate','fjExportExcel','fjPickTargetPath','fjAppendToTarget','fjSyncToWorkbench','syncAssign']){
  assert.equal(fj.split('onclick="'+action+'()"').length,2,action);
}
assert.match(fj,/class="fj-headtail-fields"/);
console.log('PASS assignment groups and original actions');
const qa=read('static/js/qa.js');
ctx.WB=wb;
const summary={};
ctx.document.getElementById=id=>summary;
ctx.api=async()=>({ok:true,summary:{total_run:0,total_videos:0,pass_rate:0},
  by_status:{fail:[{project_name:'<a> & "标记"',last_fail:1}]}});
vm.runInContext(qa.slice(qa.indexOf('let qaOverviewRequest'),qa.indexOf('// 下载批量质检汇总报告')),ctx);
(async()=>{
 await ctx.loadQASummary();
 assert.ok(summary.innerHTML.includes('&lt;a&gt;'));
 assert.ok(!summary.innerHTML.includes('<a>'));
 assert.ok(!summary.innerHTML.includes('>0%</b>'));
 assert.ok(summary.innerHTML.includes('批量报告'));
 ctx.api=async()=>({ok:true,summary:{total_run:1,total_videos:10,pass_rate:0,total_fail:10}});
 await ctx.loadQASummary();
 assert.ok(summary.innerHTML.includes('>0%</b>'));
 const tabsJs=read('static/js/tabs.js');
 vm.runInContext(tabsJs.slice(tabsJs.indexOf('function _renderReportHTML'),tabsJs.indexOf('\n}',tabsJs.indexOf('function _renderReportHTML'))+2),ctx);
 assert.ok(!ctx._renderReportHTML({}).includes('undefined'));
 assert.ok(!ctx._renderReportHTML({month:'<img>'}).includes('<img>'));
 console.log('PASS QA rate, safe project names and monthly empty state');
})().catch(e=>{console.error(e);process.exitCode=1});

const row={querySelectorAll:()=>[]};
ctx.$=id=>id==='statsRow'?row:null;
ctx.window._overviewStats={total:561,this_month:50,this_month_done:41,producing:9,last_month_left:0};
ctx.renderOverviewCharts=()=>{};
vm.runInContext(core.slice(core.indexOf('function renderStats()'),core.indexOf('function renderOverviewCharts()')),ctx);
ctx.renderStats();
const cells=row.innerHTML.split('class="stat-card"').slice(1);
assert.equal(cells.length,5);
const expected=[['📁','561','有制作记录'],['📅','50','本月项目'],['✅','41','本月已完成'],['🎬','9','本月制作中'],['⏳','0','上月遗留未交']];
expected.forEach(([icon,count,desc],i)=>{
  assert.ok(cells[i].includes('>'+icon+'</div>'),desc+'保留原图标');
  assert.ok(cells[i].includes('class="stat-num">'+count+'</div><div class="stat-label">'+desc+'</div>'));
});
console.log('PASS original five dashboard counters, icons, labels and order');

const fjSrc=read('static/js/fenji-assign.js');
assert.ok(fjSrc.includes('function fjPersonColors('));
const fjEnv=vm.createContext({fjDisplayList:()=>['甲','乙','丙']});
vm.runInContext(fjSrc.slice(fjSrc.indexOf('function fjPersonColors('),fjSrc.indexOf('function fjRenderPreview()')),fjEnv);
const people=Array.from({length:18},(_,i)=>'剪辑'+i);
const hues=fjEnv.fjPersonColors(people);
assert.equal(hues.size,18);
assert.equal(new Set(hues.values()).size,18);
assert.ok([...hues.values()].every(hue=>hue>=28&&hue<=316),'红色只用于冲突');
assert.equal(fjEnv.fjPersonColors().get('乙'),hues.get('剪辑1'));
assert.match(fjSrc.slice(fjSrc.indexOf('function fjDrawMap(')),/fjPersonColors\(people\)/);
assert.match(fjSrc.slice(fjSrc.indexOf('function fjRenderPreview(')),/colors\.get\(name\)/);
console.log('PASS shared non-red hues for map, sorted preview and distribution');

const head=template.slice(template.indexOf('<div class="header">'),template.indexOf('id="wbTaskDock"'));
const board=template.slice(template.indexOf('id="tab-dashboard"'),template.indexOf('id="tab-fenji"'));
const labels=source=>source.replace(/<[^>]*>/g,'');
for(const text of ['📋 项目看板','📑 分集管理','🔍 质检中心','📊 月度报告','✂️ 剪辑师','🔗 分秒帧','📜 任务中心','⚙️ 设置'])assert.ok(labels(head).includes(text),text);
for(const text of ['📅 月份','📂 部门','🏷','📊 排序'])assert.ok(labels(board).includes(text),text);
assert.ok(core.includes('🎯 ')&&core.includes('sectionHeaderStyle')&&labels(core.slice(core.indexOf('const batchRefreshBtn ='),core.indexOf('const moreBtn = hasMore'))).includes('🔄 一键刷新进度'));
assert.ok(core.includes('background:#fff3cd;color:#856404;border:1px solid #ffe08a'));
assert.ok(template.includes('.card-progress-fill.missing { background: linear-gradient(90deg, #ff9500, #ff3b30); }'));
assert.ok(template.includes(':where([data-wb-theme=dark]) #projectGrid .card-progress-fill.missing{background:linear-gradient(92deg'));
assert.match(template,/:root\[data-wb-theme=dark\] \.wb-sun\{display:none\}/);
assert.match(template,/:root:not\(\[data-wb-theme=dark\]\) \.wb-sun\+svg\.wb-icon\{display:none\}/);
console.log('PASS classic colored dashboard, toolbar, month, group headings and output meter');

const source=core.slice(core.indexOf('let activeStatusPicker=null'),core.indexOf('function qaBadgeHTML'));
assert.match(source,/window\.scrollY!==startY/);
console.log('PASS ignore late scroll from a dialog without a page movement');

assert.ok(core.includes('<span class="wb-sun" aria-hidden="true">✅ </span>国内'));
assert.ok(template.includes(':where([data-wb-theme=dark]) #projectGrid .assign-person :is(.assign-done,.assign-unknown,.assign-missing){white-space:nowrap}'));
console.log('PASS dark domestic flag and assignment wrapping');
