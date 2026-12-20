/* fenji-core.js — 分集核心纯函数（手机端/桌面端共用，避免算法漂移）
 *
 * 挂载到 window.FenjiCore，提供：
 *   - splitEpisodes(total, persons)       : 把 [1..total] 均分给 persons，返回 {person: "start-end"}
 *   - rangeToAssign(rangeStr, person)     : 解析 "1-5,11-15" 等多段范围为 {集号: person}
 *   - rangeToNumbers(rangeStr)            : 解析范围字符串为集号数组 [1,2,3,...]
 *   - numbersToRanges(nums)               : 集号数组压缩为范围串 "1-3,7,9-12"
 *
 * 纯函数、无 DOM、无全局状态，两端直接 import/挂载使用。
 */
(function(){
  var FenjiCore = window.FenjiCore || (window.FenjiCore = {});

  // 把 [1..total] 平均分配给 persons，返回 { person: "start-end" }（每人一段，多的集数给前面的人）
  function splitEpisodes(total, persons){
    var out = {};
    if(!total || !persons || !persons.length) return out;
    var seg = total;
    var per = Math.floor(seg / persons.length);
    var rem = seg % persons.length;
    var cur = 1;
    persons.forEach(function(p, i){
      var sz = per + (i < rem ? 1 : 0);
      out[p] = sz ? cur + '-' + (cur + sz - 1) : '';
      cur += sz;
    });
    return out;
  }

  // 解析范围串 "1-5,11-15" 为集号数组
  function parseSegments(raw){
    const nums = [], invalid = [], segments = [];
    const input = String(raw || '').normalize('NFKC').trim()
      .replace(/\s*[-—–~至到]\s*/g,'-');
    if(input) for(const part of input.split(/[,、;+\s]+/)){
      const match = /^(\d+)(?:-(\d+))?$/.exec(part);
      const a = match && Number(match[1]), b = match && Number(match[2] || match[1]);
      if(!match || a < 1 || b < a || b > 100000 || nums.length + b - a >= 100000){
        invalid.push(part || '空段');
        continue;
      }
      segments.push(a === b ? String(a) : a+'-'+b);
      for(let i=a;i<=b;i++) nums.push(i);
    }
    return {nums,invalid,segments};
  }
  function rangeToNumbers(rangeStr){ return parseSegments(rangeStr).nums; }

  // 在压成按集号索引的对象之前检查每次出现，包括一个人自己的多段交叠。
  function inspect(ranges, total){
    const assign = {}, conflicts = new Map(), problems = new Map(), missing = [], errors = [];
    const count = Number(total);
    const valid = Number.isInteger(count) && count > 0 && count <= 100000;
    if(total != null && !valid) errors.push('请填写有效总集数（1 到 100000）');
    const flag = (name,why) => problems.set(name,why);
    for(const [p,raw] of Object.entries(ranges)){
      const {nums,invalid} = parseSegments(raw);
      if(invalid.length){
        const msg = p+' 的分段有误（'+invalid.slice(0,3).join('、')+'）';
        errors.push(msg); flag(p,msg);
      }
      const outside = [];
      for(const ep of nums){
        if(valid && ep > count){ outside.push(ep); continue; }
        if(Object.hasOwn(assign, ep)){
          if(!conflicts.has(ep)) conflicts.set(ep,new Set([assign[ep]]));
          conflicts.get(ep).add(p);
        }else assign[ep] = p;
      }
      if(outside.length){
        const msg = p+' 超出总集数（'+numbersToRanges(outside.slice(0,20))+'）';
        errors.push(msg); flag(p,msg);
      }
    }
    for(const [ep, owners] of conflicts){
      const msg = '第 '+ep+' 集重复（'+[...owners].join('、')+(owners.size===1?' 本人多段':'')+'）';
      for(const p of owners) flag(p,msg);
      if(errors.length<6) errors.push(msg);
    }
    if(valid) for(let i=1;i<=count;i++) if(!assign[i]) missing.push(i);
    return {assign,missing,problems,conflicts,error:errors.slice(0,6).join(' · ')};
  }

  function alignFollowing(ranges, order, person, total){
    const index=order.indexOf(person),limit=Number(total), result={...ranges};
    if(index<0||!Number.isInteger(limit)||limit<1)return {ranges:result,error:''};
    const parsed=order.map(p=>parseSegments(ranges[p]));
    if(parsed.some(p=>p.invalid.length))return {ranges:result,error:'请先修正分段格式'};
    const current=parsed[index];
    if(!current.nums.length)return {ranges:result,error:''};
    const occupied=new Set();
    for(let i=0;i<order.length;i++)if(i<=index||parsed[i].segments.length>1){
      for(const n of parsed[i].nums)occupied.add(n);
    }
    const first=current.segments[0].split('-').map(Number);
    let cursor=(first[1]||first[0])+1;
    for(let i=index+1;i<order.length;i++){
      if(parsed[i].segments.length>1)continue;
      const count=parsed[i].nums.length;
      if(!count)continue;
      const picks=[];
      while(picks.length<count && cursor<=limit){
        if(!occupied.has(cursor)){picks.push(cursor);occupied.add(cursor);}
        cursor++;
      }
      if(picks.length<count)return {ranges:{...ranges},error:order[i]+' 顺延后超出总集数，已保留后续分配'};
      result[order[i]]=numbersToRanges(picks);
    }
    return {ranges:result,error:''};
  }
  FenjiCore.alignFollowing=alignFollowing;

  FenjiCore.parseSegments = parseSegments;
  FenjiCore.inspect = inspect;

  // 解析范围串为 {集号: person}
  function rangeToAssign(rangeStr, person){
    var assign = {};
    rangeToNumbers(rangeStr).forEach(function(ep){ assign[ep] = person; });
    return assign;
  }

  // 集号数组压缩为范围串 "1-3,7,9-12"
  function numbersToRanges(nums){
    if(!nums || !nums.length) return '';
    var sorted = nums.slice().sort(function(a,b){ return a-b; });
    var parts = [];
    var start = sorted[0], prev = sorted[0];
    for(var i=1; i<sorted.length; i++){
      if(sorted[i] === prev+1){ prev = sorted[i]; }
      else {
        parts.push(start === prev ? String(start) : start + '-' + prev);
        start = prev = sorted[i];
      }
    }
    parts.push(start === prev ? String(start) : start + '-' + prev);
    return parts.join(',');
  }

  FenjiCore.splitEpisodes = splitEpisodes;
  FenjiCore.rangeToNumbers = rangeToNumbers;
  FenjiCore.rangeToAssign = rangeToAssign;
  FenjiCore.numbersToRanges = numbersToRanges;
  window.FenjiCore = FenjiCore;
})();
