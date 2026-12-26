'use strict';
// Reproduce the 1223 review. A returned directory is only loaded through row 60.
// Its bottom observer missed a page, so assigning the same scroll position has no effect.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const code = fs.readFileSync(path.join(__dirname, '..', 'backend', 'fm_scan.js'), 'utf8')
  .replace('run().catch(', 'Object.assign(globalThis,{openRow});return;run().catch(');

async function exercise(mode) {
  let top = 1587, now = 0, edges = 0, opened = 0, detail = false;
  const target = {name: '82.mp4', index: 81, count: 1, folder: false, video: true};
  const list = {
    isConnected: true, parentElement: {
      firstElementChild: {innerText:'文件名称\n审阅状态\n批注数\n大小\n操作'},
      previousElementSibling: {textContent:'共99项'}
    },
    children: [], clientHeight: 1233,
    get scrollHeight() { return this.children.length * 70 + 21; },
    get scrollTop() { return top; },
    set scrollTop(value) {
      const end = this.scrollHeight - this.clientHeight;
      const previous = top;
      top = Math.max(0, Math.min(value, end));
      if (top !== end || top === previous) return;
      edges++;
      if (edges === 1 || mode === 'offline') return;
      populate(Math.min(99, this.children.length + 20));
    },
    getBoundingClientRect: () => ({top:225})
  };
  function populate(n) {
    while(list.children.length<n) {
      const i = list.children.length;
      const name = mode==='moved' && i===target.index ? 'changed.mp4' : (i+1)+'.mp4';
      const col = {querySelector:q=>q==='img[alt]' ? {alt:name} : null};
      const el = {
        classList:{contains:key=>key==='item'},
        children:[{children:[col,{}, {innerText:'1'}, {}, {}]}],
        getBoundingClientRect:()=>({top:225+i*70-top}),
        scrollIntoView:()=>{list.scrollTop=i*70-590;},
        querySelector:()=>null,
        dispatchEvent:event=>{
          assert.equal(event.type, 'dblclick');
          assert.equal(i, target.index);
          opened++;
          detail=true;
          list.isConnected=false;
        }
      };
      list.children.push(el);
    }
  }
  populate(60);
  const context = {
    Date: {now:()=>now}, setTimeout:(cb,ms)=>{now+=ms;cb();},
    document:{
      querySelector:selector=>selector==='.mt-table-layout' ? (detail ? null : list) :
        detail && selector.includes('显示文件列表') ? {} : null
    },
    location: {href:'https://example.test/'}, URL,
    MouseEvent:class {constructor(type){this.type=type;}}, window:{}
  };
  vm.runInNewContext(code,context);
  const lookup=context.openRow(target,99);
  if (mode==='normal') {
    assert.equal(await lookup,'detail');
    assert.equal(opened,1);
    assert(edges>=3 && now<18000);
  } else {
    await assert.rejects(lookup,mode==='moved'? /变化/ : /加载|定位/);
    assert.equal(opened,0);
    assert(now<30000);
  }
  console.log(mode, '模拟耗时',now,'毫秒，触底',edges,'次，打开',opened,'次');
}
(async()=>{for(const mode of ['normal','moved','offline'])await exercise(mode);})()
  .catch(e=>{console.error(e.message);process.exitCode=1;});
