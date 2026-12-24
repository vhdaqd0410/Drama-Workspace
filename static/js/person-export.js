// 仅筛选本次个人集数名单。预览和文件生成共用服务端统计。
(function(){
  const endpoint='/api/commission/person_cards/export';
  const desktop=()=>!!(window.__IS_DESKTOP__ && (window.pywebview || window.chrome?.webview));

  async function copyList(text,dlg){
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
  }

  window.openPersonExport=function(month){
    const previous=document.getElementById('personExport');
    if(previous?.open)return;
    previous?.remove();
    const dlg=document.createElement('dialog');
    dlg.id='personExport';
    dlg.setAttribute('aria-labelledby','peTitle');
    dlg.innerHTML=`<header><div><h3 id="peTitle">导出个人集数 <span>${escHtml(month)}</span></h3>
        <p class="wb-muted">默认排除剪辑中的项目，仅影响本次导出。</p></div>
        <button class="btn btn-sm" data-close>关闭</button></header>
      <div class="pe-body">
        <section class="pe-left">
          <div class="pe-line"><b>排除项目 <span class="pe-count"></span></b>
            <button data-default>恢复默认</button><button data-none>全部计入</button></div>
          <div class="pe-line"><input type="search" aria-label="搜索项目" placeholder="搜索剧名或项目编号" autocomplete="off">
            <label><input type="checkbox" data-only>只看已排除</label></div>
          <div class="pe-list" aria-label="勾选要排除的项目"></div>
        </section>
        <section class="pe-right">
          <div class="pe-line"><b>名单预览</b><label><input type="checkbox" data-leader>列出组长并置顶</label></div>
          <div class="pe-total" aria-live="polite">正在核对集数…</div>
          <div class="pe-preview"></div>
        </section>
      </div>
      <footer><div class="pe-notice" role="status"></div><div class="pe-actions">
        <button data-format="xlsx" class="btn">导出 Excel</button>
        <button data-format="png" class="btn" title="保存后自动将图片放入剪贴板">保存并复制图片</button>
        <button data-format="copy" class="btn btn-primary">复制名单</button></div>
      </footer>`;
    const q=sel=>dlg.querySelector(sel), list=q('.pe-list'), preview=q('.pe-preview');
    const search=q('[type=search]'), only=q('[data-only]'), leader=q('[data-leader]');
    const buttons=Array.from(dlg.querySelectorAll('[data-format]'));
    const excluded=new Set();
    let projects=[], data=null, seq=0, timer, busy=false, initialized=false;
    function notice(msg,err=false){
      q('.pe-notice').textContent=msg;
      q('.pe-notice').classList.toggle('pe-error',err);
    }
    function toggle(){
      buttons.forEach(b=>b.disabled=busy || !data?.people);
      q('[data-default]').disabled=busy;
      q('[data-none]').disabled=busy || !initialized || excluded.size===0;
      leader.disabled=busy || !initialized;
      list.inert=busy;
    }
    function renderList(){
      const term=search.value.trim().toLowerCase();
      q('.pe-count').textContent=initialized?`${excluded.size} / ${projects.length}`:'';
      list.innerHTML=projects.map((p,i)=>{
        const checked=excluded.has(p.key);
        if((only.checked&&!checked)||!p.name.toLowerCase().includes(term))return '';
        const tone=p.custom?'custom':p.status==='剪辑中'?'editing':'';
        return `<label class="pe-project"><input type="checkbox" data-i="${i}" ${checked?'checked':''}>
          <span>${escHtml(p.name)}</span><small class="${tone}">${escHtml(p.status||'未标记')}</small>
          <span class="pe-number">${p.episodes} 集</span></label>`;
      }).join('') || `<p class="wb-empty">${!initialized?'正在加载项目…':!projects.length?'该月没有分集记录':term?'没有匹配的项目':'没有排除项目'}</p>`;
    }
    function renderResult(result){
      q('.pe-total').textContent=`${result.people} 人 · ${result.total} 集　已排除 ${result.removed} 集`;
      preview.innerHTML=result.groups.map(g=>`<div class="pe-group" data-role="${escHtml(g.label)}"><b>${escHtml(g.label)}</b>
        ${g.rows.map(r=>`<div><span>${escHtml(r.name)}</span><i></i><strong>${r.episodes}</strong></div>`).join('')}</div>`).join('')||
        '<p class="wb-empty">没有可导出的集数，请调整排除范围。</p>';
    }
    function parameters(){
      return {month, excluded:[...excluded], include_leader:leader.checked};
    }
    function refresh(useDefaults=false, warning=''){
      const ticket=++seq;
      clearTimeout(timer);
      data=null;
      toggle();
      preview.setAttribute('aria-busy','true');
      q('.pe-total').textContent='正在核对集数…';
      notice(warning,!!warning);
      const body=parameters();
      if(useDefaults)delete body.excluded;
      timer=setTimeout(async()=>{
        try{
          const result=await api('POST',endpoint,body);
          if(ticket!==seq || !dlg.open)return;
          if(!result?.ok)throw new Error(result?.message||'读取失败');
          data=result;projects=result.projects;initialized=true;
          excluded.clear();
          result.excluded.forEach(key=>excluded.add(key));
          renderList();renderResult(result);
          if(!warning)notice('按集数从高到低排列，零集人员不列出。');
        }catch(e){
          if(ticket!==seq || !dlg.open)return;
          q('.pe-total').textContent='读取失败';
          preview.replaceChildren();
          list.innerHTML='<p class="wb-empty">点击「恢复默认」重新读取项目</p>';
          notice(e.message,true);
        }finally{
          if(ticket===seq){preview.removeAttribute('aria-busy');toggle();}
        }
      },useDefaults?0:90);
    }
    search.oninput=only.onchange=()=>{list.scrollTop=0;renderList();};
    leader.onchange=()=>refresh();
    list.onchange=e=>{
      const p=projects[e.target.dataset.i];
      if(!p || busy)return;
      if(e.target.checked)excluded.add(p.key);else excluded.delete(p.key);
      q('.pe-count').textContent=`${excluded.size} / ${projects.length}`;
      refresh();
    };
    function reset(defaults){
      excluded.clear();
      only.checked=false;search.value='';list.scrollTop=0;
      if(defaults)projects.forEach(p=>{if(p.status==='剪辑中')excluded.add(p.key);});
      renderList();refresh(defaults);
    }
    q('[data-default]').onclick=()=>reset(true);
    q('[data-none]').onclick=()=>reset(false);
    async function output(button){
      if(busy || !data?.people)return;
      const fmt=button.dataset.format, original=button.textContent;
      busy=true;toggle();
      button.textContent=fmt==='copy'?'复制中…':'生成中…';
      try{
        if(fmt==='copy'){
          await copyList(data.text,dlg);
          notice(`名单已复制 · ${data.people} 人，${data.total} 集`);
          return;
        }
        const local=desktop();
        const response=await fetch(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({...parameters(),format:fmt,version:data.version,desktop:local})});
        if(!response.ok){
          const error=await response.json().catch(()=>({}));
          if(response.status===409){refresh(false,error.message);return;}
          throw new Error(error.message||'文件生成失败');
        }
        if(local){
          const saved=await response.json();
          if(!saved?.ok)throw new Error(saved?.message||'保存失败');
          if(fmt==='png'){
            notice(saved.copied?'已保存到桌面并复制图片，可直接粘贴':'图片已保存到桌面，未能复制到剪贴板', !saved.copied);
          }else notice('已保存到桌面 · '+saved.filename);
        }else{
          const blob=await response.blob();
          let copied=false;
          if(fmt==='png' && window.isSecureContext && window.ClipboardItem && navigator.clipboard?.write){
            try{
              await navigator.clipboard.write([new ClipboardItem({'image/png':blob})]);
              copied=true;
            }catch(_){ /* 浏览器拒绝剪贴板权限时仍允许下载 */ }
          }
          const a=document.createElement('a');
          a.href=URL.createObjectURL(blob);a.download=`个人集数明细-${month}.${fmt}`;
          dlg.append(a);a.click();a.remove();
          setTimeout(()=>URL.revokeObjectURL(a.href),60000);
          if(fmt==='png'){
            notice(copied?'已下载并复制图片，可直接粘贴':'已发起下载，浏览器未能复制图片', !copied);
          }else notice('已发起下载 · '+a.download);
        }
      }catch(e){notice(e.message,true);}
      finally{busy=false;button.textContent=original;toggle();}
    }
    buttons.forEach(b=>b.onclick=()=>output(b));
    q('[data-close]').onclick=()=>dlg.close();
    dlg.onclose=()=>{seq++;clearTimeout(timer);dlg.remove();};
    document.body.append(dlg);
    dlg.showModal();
    renderList();refresh(true);
  };
})();
