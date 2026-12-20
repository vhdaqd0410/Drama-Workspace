const fs=require("node:fs"),vm=require("node:vm"),assert=require("node:assert/strict");
const path=require("node:path"),base=path.join(__dirname,"..");
const {createUploadTracker}=require(path.join(base,"static/js/fm-inject.js"));
let n=0;
function check(name,work){work();n++;console.log("PASS",name)}
check("整批三个文件均由服务端确认后才完成",()=>{
 const t=createUploadTracker();
 t.select([{name:"1.mp4",size:100},{name:"2.mp4",size:200},{name:"3.srt",size:30}]);
 assert.equal(t.snapshot().queue.pending,3);
 for(let i=1;i<=3;i++){
  t.begin(""+i,"https://bucket.cos.ap/a/"+i,"PUT",[100,200,30][i-1]);
  t.progress(""+i,[100,200,30][i-1],[100,200,30][i-1]);
  assert.equal(t.snapshot().queue.complete,false);
  t.end(""+i,200);
  assert.equal(t.snapshot().queue.complete,i===3);
 }
});
check("分片、失败重试和重复响应不会冒充整批完成",()=>{
 const t=createUploadTracker();
 t.select([{name:"1.mp4",size:20},{name:"2.mp4",size:10}]);
 for(let i=1;i<3;i++){
  t.begin("part"+i,"https://a.cos.ap/one?uploadId=A&partNumber="+i,"PUT",10);
  t.end("part"+i,200);
 }
 assert.equal(t.snapshot().queue.done,0);
 t.begin("commit","https://a.cos.ap/one?uploadId=A","POST",0);t.end("commit",200);
 assert.equal(t.snapshot().queue.done,1);
 assert.equal(t.snapshot().queue.complete,false);
 t.begin("second","https://a.cos.ap/two","PUT",10);t.end("second",403);
 assert.equal(t.snapshot().queue.failed,1);
 assert.equal(t.snapshot().queue.complete,false);
 t.begin("retry","https://a.cos.ap/two","PUT",10);t.end("retry",200);t.end("retry",200);
 assert.equal(t.snapshot().queue.done,2);
 assert.equal(t.snapshot().queue.complete,true);
 assert.equal(t.snapshot().loaded,30);
});
check("文件夹尚未枚举完时不能提前确认完成",()=>{
 const t=createUploadTracker();
 t.beginSelection();
 t.select([{name:"1.mp4",size:100}]);
 t.begin("1","https://a.cos.ap/one","PUT",100);t.end("1",200);
 assert.equal(t.snapshot().queue.complete,false);
 t.select([{name:"2.mp4",size:100}]);
 t.endSelection();
 assert.equal(t.snapshot().queue.done,1);
 assert.equal(t.snapshot().queue.complete,false);
 t.begin("2","https://a.cos.ap/two","PUT",100);t.end("2",200);
 assert.equal(t.snapshot().queue.complete,true);
});
const ctx={window:{}};vm.createContext(ctx);vm.runInContext(fs.readFileSync(path.join(base,'static/js/fenji-core.js'),'utf8'),ctx);
const core=ctx.window.FenjiCore;
check("修改首位集数，保留后续长度并自动顺延",()=>{
 const r=core.alignFollowing({甲:"1-12",乙:"11-20",丙:"21-30"},["甲","乙","丙"],"甲",50);
 assert.equal(r.ranges.乙,"13-22");assert.equal(r.ranges.丙,"23-32");
});
check("顺延保留头尾多段和手动预留",()=>{
 const r=core.alignFollowing({甲:"1-8,37-40",乙:"9-14",丙:"15-20"},["甲","乙","丙"],"甲",40);
 assert.equal(r.ranges.甲,"1-8,37-40");assert.equal(r.ranges.乙,"9-14");
 const multi=core.alignFollowing({甲:"1-16",乙:"20-22,38-40",丙:"23-27"},["甲","乙","丙"],"甲",40);
 assert.equal(multi.ranges.乙,"20-22,38-40");assert.equal(multi.ranges.丙,"17-19,23-24");
});
check("顺延越界时保留原分配",()=>{
 const input={甲:"1-15",乙:"11-20",丙:"21-30"};
 const r=core.alignFollowing(input,["甲","乙","丙"],"甲",30);
 assert.ok(r.error);assert.equal(JSON.stringify(r.ranges),JSON.stringify(input));
});
console.log(n,"checks passed");
