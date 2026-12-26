// 工作台外观保存在当前浏览器，和组内配置、手机主题相互独立。
function wbSetMotion(mode){
  document.documentElement.dataset.wbMotion=mode;
  try{localStorage.setItem('wbQuietMotion',mode==='quiet'?'1':'0');}catch(_){}
}
document.getElementById('wbMotion').value=document.documentElement.dataset.wbMotion||'full';

function wbThemeLabel(){
  const dark=document.documentElement.dataset.wbTheme==='dark', button=document.getElementById('wbTheme');
  button.title=dark?'切换浅色模式':'切换深色模式';
  button.setAttribute('aria-label',button.title);
  button.setAttribute('aria-pressed',String(dark));
}
function wbChangeTheme(){
  const root=document.documentElement;
  root.dataset.wbTheme=root.dataset.wbTheme==='dark'?'light':'dark';
  try{ localStorage.setItem('wbDesktopTheme',root.dataset.wbTheme); }catch(_){}
  wbThemeLabel();
  wbSettingsTheme();
  window.WB?.moveTabIndicator?.();
}
async function wbRefresh(button){
  if(!button || button.disabled) return;
  clearTimeout(button._reset);
  const label=button.querySelector('span');
  button.disabled=true;
  button.dataset.result='';
  button.setAttribute('aria-busy','true');
  label.textContent='刷新中';
  const current=document.querySelector('.tab.active')?.dataset.tab;
  const minimum=new Promise(resolve=>setTimeout(resolve,380));
  let ok=false;
  try{
    const actions=[loadProjects(true)];
    if(current==='activity') actions.push(loadActivityTab());
    else{
      actions.push(loadNotifications());
      if(current==='editor') actions.push(WB.editor.load());
      if(current==='report') actions.push(reportChangeMonth());
      if(current==='qa') actions.push(loadQASummary());
    }
    const results=await Promise.allSettled(actions);
    ok=results.every(r=>r.status==='fulfilled' && r.value!==false && r.value?.ok!==false);
  }finally{
    await minimum;
    button.disabled=false;
    button.removeAttribute('aria-busy');
    button.dataset.result=ok?'ok':'fail';
    label.textContent=ok?'已刷新':'重试';
    if(!ok) toast('部分数据刷新失败，请检查连接后重试','warning');
    button._reset=setTimeout(()=>{button.dataset.result='';label.textContent='刷新';},1900);
  }
}

function wbSkeletonLine(width='100%',height=12){
  return `<i class="sk-bar wb-placeholder" style="width:${width};height:${height}px"></i>`;
}
function wbSkeletonMetrics(n){
  return '<div class="wb-metrics" aria-hidden="true">'+
    `<div>${wbSkeletonLine('58%')}${wbSkeletonLine('36%',24)}</div>`.repeat(n)+'</div>';
}

// 设置分区只切换显隐，保留表单节点和未提交的修改。
let wbSettingsPage='delivery', wbSettingsReturnedTo='';
function wbShowSettings(id, scroll=false){
  const pane=document.getElementById('pref-'+id);
  if(!pane) return;
  wbSettingsPage=id;
  document.querySelectorAll('#tab-settings .pref-pane').forEach(el=>el.hidden=el!==pane);
  document.querySelectorAll('#wbSettingsGroups [data-pane]').forEach(el=>{
    if(el.dataset.pane===id) el.setAttribute('aria-current','page');
    else el.removeAttribute('aria-current');
  });
  document.getElementById('prefCompact').value=id;
  if(scroll && window.scrollY>0) window.scrollTo({top:0,behavior:'instant'});
  if(typeof wbLoadSettingsPart==='function') wbLoadSettingsPart(id);
}
function wbSettingsFilter(text){
  const terms=String(text||'').trim().toLowerCase().split(/\s+/).filter(Boolean);
  if(terms.length && !wbSettingsReturnedTo) wbSettingsReturnedTo=wbSettingsPage;
  const hits=[];
  for(const link of document.querySelectorAll('#wbSettingsGroups [data-pane]')){
    const id=link.dataset.pane, pane=document.getElementById('pref-'+id);
    const values=Array.from(pane.querySelectorAll('input,textarea')).map(el=>el.placeholder+' '+el.value);
    const index=[link.textContent,pane.dataset.tags,pane.textContent,...values].join(' ').toLowerCase();
    link.hidden=!terms.every(q=>index.includes(q));
    const option=document.querySelector('#prefCompact option[value="'+id+'"]');
    if(option) option.hidden=link.hidden;
    if(!link.hidden) hits.push(id);
  }
  document.querySelectorAll('#wbSettingsGroups .pref-caption').forEach(label=>{
    let visible=false;
    for(let el=label.nextElementSibling;el?.matches('[data-pane]');el=el.nextElementSibling) visible=visible||!el.hidden;
    label.hidden=!visible;
  });
  const empty=document.getElementById('wbSettingsEmpty');
  empty.hidden=!!hits.length;
  if(!hits.length){
    document.querySelectorAll('#tab-settings .pref-pane').forEach(el=>el.hidden=true);
    document.getElementById('prefCompact').selectedIndex=-1;
    return;
  }
  const back=!terms.length&&wbSettingsReturnedTo;
  if(!terms.length) wbSettingsReturnedTo='';
  wbShowSettings(back || (hits.includes(wbSettingsPage)?wbSettingsPage:hits[0]),true);
}
function wbClearSettingsSearch(){
  document.getElementById('wbSettingsQuery').value='';
  wbSettingsFilter('');
}
function wbSettingsTheme(){
  const current=document.documentElement.dataset.wbTheme==='dark'?'dark':'light';
  document.querySelectorAll('#pref-general [data-theme-choice]').forEach(el=>{
    el.setAttribute('aria-pressed',String(el.dataset.themeChoice===current));
  });
}
function wbChooseSettings(id){
  if(document.getElementById('wbSettingsQuery').value){
    wbSettingsReturnedTo=id;
    wbClearSettingsSearch();
  }else wbShowSettings(id,true);
}
wbThemeLabel();
wbSettingsTheme();
document.getElementById('wbSettingsGroups')?.addEventListener('click',event=>{
  const link=event.target.closest('[data-pane]');
  if(link) wbChooseSettings(link.dataset.pane);
});
document.getElementById('wbSettingsQuery')?.addEventListener('keydown',event=>{
  if(event.key==='Escape'){event.preventDefault();wbClearSettingsSearch();}
  if(event.key==='Enter' && document.getElementById('wbSettingsEmpty').hidden) wbChooseSettings(wbSettingsPage);
});
document.getElementById('prefCompact')?.addEventListener('change',event=>wbChooseSettings(event.target.value));
document.querySelectorAll('#pref-general [data-theme-choice]').forEach(btn=>{
  btn.addEventListener('click',()=>{ if(btn.getAttribute('aria-pressed')!=='true') wbChangeTheme(); });
});

// 只在切页和尺寸变化时读取导航尺寸，不在后台数据刷新时重复布局。
(function initWorkspaceTabs(WB) {
  const bar=document.querySelector('.tabs[role=tablist]');
  if(!bar || !WB)return;
  const tabs=Array.from(bar.querySelectorAll('[role=tab]'));
  const header=document.querySelector('.header');
  const indicator=document.createElement('i');
  indicator.className='tab-indicator';
  indicator.setAttribute('aria-hidden','true');
  bar.appendChild(indicator);
  function move(){
    const active=bar.querySelector('.tab.active');
    if(!active || !active.offsetWidth)return;
    const inset=document.documentElement.dataset.wbTheme==='dark'?10:0;
    const x=active.offsetLeft+inset, width=active.offsetWidth-inset*2;
    indicator.style.transform=`translateX(${x}px) scaleX(${Math.max(1,width)})`;
    if(!bar.classList.contains('has-indicator')){
      bar.classList.add('has-indicator');
      requestAnimationFrame(()=>bar.classList.add('ready'));
    }
  }
  function layout(){
    if(header){
      const h=header.offsetHeight;
      document.documentElement.style.setProperty('--header-height',h+'px');
      document.documentElement.style.setProperty('--wb-content-top',(h+bar.offsetHeight)+'px');
    }
    move();
  }
  WB.moveTabIndicator=move;
  layout();
  if(window.ResizeObserver){
    const observer=new ResizeObserver(layout);
    for(const el of [bar,header,...tabs])if(el)observer.observe(el);
  }else window.addEventListener('resize',layout);
  // 方向键只移动焦点，回车或空格才打开页面，避免掠过时加载多个工作区。
  bar.addEventListener('keydown',e=>{
    if(e.altKey || e.ctrlKey || e.metaKey)return;
    const index=tabs.indexOf(e.target);
    if(index<0)return;
    if(e.key==='Enter' || e.key===' '){
      e.preventDefault();
      if(!e.repeat)e.target.click();
      return;
    }
    const next={ArrowRight:index+1,ArrowLeft:index-1,Home:0,End:tabs.length-1}[e.key];
    if(typeof next!=='number')return;
    e.preventDefault();
    tabs[(next+tabs.length)%tabs.length].focus();
  });
  // DOM 重绘后再给刚选中的阶段做一次反馈，定时刷新不重复播放。
  document.getElementById('flowQueue')?.addEventListener('click',e=>{
    if(!e.target.closest('button[data-stage]') || document.documentElement.dataset.wbMotion==='quiet' ||
       window.matchMedia('(prefers-reduced-motion: reduce)').matches)return;
    requestAnimationFrame(()=>{
      const badge=bar.ownerDocument.querySelector('#flowQueue [aria-pressed=true] b');
      badge?.animate?.([{transform:'scale(.86)'},{transform:'scale(1.08)'},{transform:'scale(1)'}],{duration:230,easing:'ease-out'});
    });
  });
})(window.WB);
