/* wb-shared.js — 全局共享工具与命名空间（唯一事实来源）
 *
 * 目的：
 *   1. 收敛分散在各文件里的 escHtml / htm / jsq 等转义工具，避免"三处定义不一致"漂移。
 *   2. 提供 window.WB 命名空间，新功能（排期看板 / 剪辑师视图 / 离线缓存）挂在其下，
 *      减少污染全局作用域。
 *   3. 兼容：仍把常用函数挂到 window 上（全局），让既有内联 onclick 不受影响。
 *
 * 加载顺序：必须位于所有其它 static/js 之前（index.html 顶部）。
 */
(function(){
  var WB = window.WB || (window.WB = {});

  // 每个 Unicode 字符对应唯一片段，避免同长度中文剧名共享 DOM 标识。
  WB.projectKey = name => String(name).replace(/[^a-zA-Z0-9]/gu,
    ch => '_' + ch.codePointAt(0).toString(16) + '_');

  // 仅在同一批次的所有文件都已校验后通知成功。轮询不触发项目列表扫盘。
  WB.watchBatch = function(name, id, progress, complete, fail){
    let stopped=false, timer, failures=0;
    const stop=()=>{stopped=true;clearTimeout(timer);};
    async function poll(){
      let task;
      try{
        const result=await api('GET','/api/deliver_status/'+encodeURIComponent(name));
        task=result?.task;
        failures=0;
      }catch(e){
        if(stopped)return;
        if(++failures<5){timer=setTimeout(poll,2000);return;}
        return fail('无法确认回传结果，请在任务中心核对');
      }
      if(stopped)return;
      if(!id || task?.batch_id!==id)return fail('本次回传状态已不可用，请核对任务记录');
      progress(task);
      if(task.status==='done' && task.current===task.total && task.total>0)return complete(task);
      if(!['starting','running'].includes(task.status))return fail(task.message||'回传未完成');
      timer=setTimeout(poll,1200);
    }
    timer=setTimeout(poll,300);
    return stop;
  };

  // ===== 转义工具（统一口径，最安全：含反引号） =====
  function escHtml(s){
    if(s === undefined || s === null) return '';
    return String(s)
      .replace(/&/g,'&amp;')
      .replace(/</g,'&lt;')
      .replace(/>/g,'&gt;')
      .replace(/"/g,'&quot;')
      .replace(/'/g,'&#39;')
      .replace(/`/g,'&#96;');
  }
  function htm(s){ return escHtml(s); }

  // 安全地把任意字符串嵌入 JS 单引号字符串（用于 onclick 属性等）
  function jsq(s){
    if(s === undefined || s === null) return '';
    return String(s)
      .replace(/\\/g,'\\\\')
      .replace(/'/g,"\\'")
      .replace(/"/g,'&quot;')
      .replace(/\r/g,'\\r')
      .replace(/\n/g,'\\n')
      .replace(/</g,'\\u003C')
      .replace(/>/g,'\\u003E');
  }

  // 统一 fetch 封装（兼容既有 api() 全局）
  function api(method, path, body){
    var opts = { method: method, headers: {} };
    if(body !== undefined){
      if(body instanceof FormData){ opts.body = body; }
      else {
        opts.headers['Content-Type'] = 'application/json';
        opts.body = JSON.stringify(body);
      }
    }
    return fetch(path, opts).then(function(r){
      if(!r.ok) throw new Error(r.status + ' ' + r.statusText);
      var ct = r.headers.get('content-type') || '';
      return ct.indexOf('application/json') >= 0 ? r.json() : r.text();
    });
  }

  // 小图标使用模板内同一份 SVG，状态提示只解释为文字。
  WB.icon = function(name){
    if(typeof name!=='string' || !/^[a-z][a-z0-9-]{0,30}$/.test(name))return '';
    return '<svg class="wb-icon" aria-hidden="true"><use href="#wb-ic-'+name+'"/></svg>';
  };
  function toast(msg,type='info',duration=3500){
    const container=document.getElementById('toastContainer');
    if(!container)return;
    if(!['success','error','info','warning'].includes(type))type='info';
    const t=document.createElement('div');
    t.className='toast '+type;
    t.setAttribute('role',type==='error'?'alert':'status');
    const icon=document.createElement('span');
    icon.className='toast-icon';
    icon.innerHTML=WB.icon(type);
    const message=document.createElement('span');
    message.className='toast-msg';
    message.textContent=String(msg??'');
    const close=document.createElement('button');
    close.className='toast-close';
    close.type='button';
    close.setAttribute('aria-label','关闭提示');
    close.innerHTML=WB.icon('close');
    for(const el of [icon,message,close])t.appendChild(el);
    let timer=null, hovered=false, focused=false, leaving=false;
    let remaining=Math.max(1200,Math.min(20000,Number(duration)||3500)), started=0;
    const dismiss=()=>{
      if(leaving)return;
      leaving=true;
      clearTimeout(timer);
      if(document.documentElement.dataset.wbMotion==='quiet' ||
          window.matchMedia?.('(prefers-reduced-motion: reduce)').matches){
        t.remove();return;
      }
      t.classList.add('is-leaving');
      setTimeout(()=>t.remove(),170);
    };
    const wait=()=>{
      if(leaving)return;
      if(hovered||focused){
        if(timer!==null){
          clearTimeout(timer);
          timer=null;
          remaining=Math.max(350,remaining-(Date.now()-started));
        }
      }else if(timer===null){
        started=Date.now();
        timer=setTimeout(dismiss,remaining);
      }
    };
    t.onmouseenter=()=>{hovered=true;wait()};
    t.onmouseleave=()=>{hovered=false;wait()};
    t.onfocusin=()=>{focused=true;wait()};
    t.onfocusout=()=>{focused=false;wait()};
    close.onclick=dismiss;
    container.appendChild(t);
    wait();
  }

  WB.copyText = async function(text,dlg){
    const bridge=window.pywebview?.api;
    if(bridge?.copy_clipboard){
      try{if((await bridge.copy_clipboard(text))?.ok)return;}catch(_){}
    }
    try{await navigator.clipboard.writeText(text);return;}catch(_){}
    const field=document.createElement('textarea');
    field.value=text;
    field.style.cssText='position:fixed;left:-9999px';
    dlg.append(field);
    try{
      field.select();
      if(!document.execCommand('copy'))throw new Error('复制失败，请检查剪贴板权限');
    }finally{field.remove();}
  };

  // 挂到命名空间
  WB.escHtml = escHtml;
  WB.htm = htm;
  WB.jsq = jsq;
  WB.api = api;
  WB.toast = toast;

  // 兼容：挂到全局（供既有内联 onclick / 老代码使用）
  if(typeof window.escHtml !== 'function') window.escHtml = escHtml;
  if(typeof window.htm !== 'function') window.htm = htm;
  if(typeof window.jsq !== 'function') window.jsq = jsq;
  if(typeof window.api !== 'function') window.api = api;
  if(typeof window.toast !== 'function') window.toast = toast;

  // 版本信息，便于排障
  WB.version = '1.0';
  window.WB = WB;
})();
