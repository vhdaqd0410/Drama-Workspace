'use strict';
const assert=require('node:assert/strict');
const vm=require('node:vm'),fs=require('node:fs'),path=require('node:path');
const run=(ctx,file)=>vm.runInContext(fs.readFileSync(path.resolve(__dirname,'../static/js',file+'.js'),'utf8'),ctx);
const ctx=vm.createContext({console,URL,AbortController,setTimeout,clearTimeout,
  document:{addEventListener(){},getElementById:()=>null,querySelectorAll:()=>[]},
  window:{addEventListener(){}}});
run(ctx,'wb-shared');ctx.WB=ctx.window.WB;
run(ctx,'fm-review');
const fm=ctx.WB.fmReview;
let p={name:'雾港<甲>"',department:'一部',custom_status:'修改中'};
const row={number:2,folder:'1226二次修改',link:'https://mdl.ink/DE_mO',status:'修改中',
  result:{total:4,received:[1,2],missing:[5,9],groups:[
  {editor:'林',episodes:[1,9]},{editor:'乔',episodes:[2,5]}],outside:[],uncertain:[]}};
fm.seed({[p.name]:{number:2,linked:true,bound:true,scanned:true,checked:true,count:2,total:4}});
const html=fm.card(p);
assert.match(html,/第 2 轮/);assert.match(html,/刷新批注/);assert.match(html,/2\/4/);assert.match(html,/缺 2 集/);
assert.ok(!html.includes(p.name)&&!html.includes('https:'));
assert.equal(fm.card({...p,custom_status:'已完成'}),'');
assert.equal(fm.card({...p,custom_status:'剪辑中'}),'');
assert.equal(fm.card({...p,name:'测试',department:'二部'}),'');
assert.equal(fm.card({...p,custom_status:'审核中'}),'');
assert.match(fm.linkButton(p.name,'审核中'),/审阅链接/);
const all=fm.compose('雾港',row,false),missing=fm.compose('雾港',row,true);
assert.ok(all.includes('林　01、09') && all.includes('乔　02、05') && all.includes('1226二次修改'));
assert.ok(missing.includes('乔　05') && missing.includes('林　09') && missing.indexOf('乔')<missing.indexOf('林'));
assert.ok(!missing.includes('01、') && !missing.includes('02、'));
assert.ok(!all.includes('https:')&&!missing.includes('https:'));
console.log('通过 · 紧凑卡片、分组与缺件排序');

const hasFile={...row,result:{...row.result,writing:[5],duplicates:[9]}};
assert.equal(fm.compose('雾港',hasFile,true),'');
assert.ok(fm.compose('雾港',hasFile,false).includes('乔　02、05'));
