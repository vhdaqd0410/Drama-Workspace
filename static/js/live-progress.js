/* 实时任务条与桌面浮窗共用任务快照，不读取项目/NAS 列表。 */
(function(){
  let timer,pending=false,failures=0,stopped=false;
  const rows=new Map();
  function paint(tasks){
    const dock=document.getElementById('wbTaskDock');
    if(!dock)return;
    const body=document.getElementById('wbTaskRows'), keep=new Set();
    for(const task of tasks){
      const key=task.id||[task.type,task.project].join('|');
      keep.add(key);
      let row=rows.get(key);
      if(!row){
        row=document.createElement('div');row.className='live-task';
        row.innerHTML='<span class="live-kind"></span><b class="live-name"></b><span class="live-detail"></span><span class="live-count"></span><strong class="live-pct"></strong><div class="live-track"><i></i></div>';
        rows.set(key,row);body.appendChild(row);
      }
      row.querySelector('.live-kind').textContent=task.kind||'任务';
      row.querySelector('.live-name').textContent=task.project||'未命名项目';
      row.querySelector('.live-name').title=task.project||'';
      row.querySelector('.live-detail').textContent=task.detail||'正在准备';
      row.querySelector('.live-count').textContent=task.total?task.current+' / '+task.total+' '+(task.unit||'文件'):'正在准备';
      const pct=Math.max(0,Math.min(99,Number(task.pct)||0));
      row.querySelector('.live-pct').textContent=pct+'%';
      row.querySelector('.live-track i').style.width=pct+'%';
      row.dataset.type=task.type||'';
    }
    for(const [key,row] of rows)if(!keep.has(key)){row.remove();rows.delete(key);}
    if(tasks.length){
      dock.hidden=false;
      document.getElementById('wbTaskHeading').textContent='进行中 '+tasks.length+' 项';
      document.getElementById('wbTaskConnection').textContent='';
    }else dock.hidden=true;
  }
  async function poll(){
    clearTimeout(timer);
    if(stopped||pending)return;
    pending=true;
    try{
      const response=await api('GET','/api/tasks/active');
      if(!response?.ok)throw new Error('暂时无法读取任务');
      failures=0;
      paint((response.tasks||[]).filter(t=>t.live));
    }catch(error){
      failures++;
      // 连接中断时保留最后一次状态，不把任务当成已完成。
      if(rows.size)document.getElementById('wbTaskConnection').textContent='连接中断，正在重试';
    }finally{
      pending=false;
      if(!stopped)timer=setTimeout(poll,failures?5000:1800);
    }
  }
  WB.liveProgress={paint,refresh:poll};
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)poll();});
  window.addEventListener('pagehide',()=>{stopped=true;clearTimeout(timer);});
  poll();
})();
