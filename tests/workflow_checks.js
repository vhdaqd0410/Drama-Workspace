'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const c=vm.createContext({console,window:{},document:{addEventListener(){}}});
for (const file of ['wb-shared','workflow']) vm.runInContext(fs.readFileSync(path.join(__dirname,'../static/js',file+'.js'),'utf8'),c);
const flow=c.window.WB.flow;
function row(status,overrides={}){return {name:'样例',department:'一部',custom_status:status,...overrides}}
for(const [status,step,label] of [
  ['分集中','分集中','继续分集'],['剪辑中','剪辑中','初版送审'],['待提交审核','待提交审核','上传初版'],
  ['审核中','审核中','审核通过'],['二审中','审核中','转修改'],['修改中','修改中','提交复审'],
  ['待交付','待交付','转待质检'],['质检中','@qa','查看进度'],['待质检','@qa','开始质检'],
  ['交付中','交付中','回传预览'],['已完成','已完成','']]){
 const rec=row(status);
 assert.equal(flow.stage(rec),step);
 assert.ok(flow.next(rec).includes(label),status+' '+flow.next(rec));
}
const fix=row('修改中',{sync_progress:'质检未通过，自动流转到修改中'});
assert.equal(flow.stage(fix),'@qa');
assert.ok(flow.matches(fix,'@fix')&&!flow.matches(fix,'修改中'));
assert.match(flow.next(fix),/重新质检/);
assert.doesNotMatch(flow.next(fix),/提交复审|分秒帧/);
assert.doesNotMatch(flow.next(row('交付中')),/转待质检/);
assert.match(flow.next(row('待提交审核',{department:'AI漫剧二部'})),/回传初版/);
assert.doesNotMatch(flow.next(row('修改中',{department:'AI漫剧二部'})),/上传到分秒帧|提交复审/);
assert.match(flow.next(row('修改中',{department:'AI漫剧二部'})),/回传修改/);
assert.ok(flow.rank(row('待交付'))<flow.rank(row('待质检')));
assert.ok(flow.rank(row('质检中'))<flow.rank(row('交付中')));
assert.ok(flow.rank(row('交付中'))<flow.rank(row('已完成')));
assert.ok(flow.matches(row('三审中'),'审核中'));
assert.ok(flow.matches(row('',{on_group:false,production_path:'prod'}),'待同步'));
assert.ok(!flow.matches(row('剪辑中'),'待同步'));
assert.equal(flow.stage(row('审核中',{sync_progress:'质检未通过，自动流转到修改中'})),'审核中');
assert.doesNotMatch(flow.next(row('审核中',{name:'<bad>"'})),/<bad>/);
console.log('通过 · 送审双路径、审核循环、质检待修复、回传和筛选顺序');
