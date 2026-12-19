// 工作台外观保存在当前浏览器，和组内配置、手机主题相互独立。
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
}
async function wbRefresh(button){
  if(button.disabled) return;
  button.disabled=true;
  try{
    await loadProjects();
    const current=document.querySelector('.tab.active')?.dataset.tab;
    if(current==='activity') await loadActivityTab();
    if(current==='editor') await WB.editor.load();
    if(current==='report') reportChangeMonth();
    if(typeof loadNotifications==='function') await loadNotifications();
  }finally{ button.disabled=false; }
}
function wbScanMenu(button){
  const menu=document.getElementById('wbScanMenu');
  menu.hidden=!button || !menu.hidden;
  menu.previousElementSibling.setAttribute('aria-expanded',String(!menu.hidden));
}
document.addEventListener('click',e=>{ if(!e.target.closest('.wb-refresh') && !document.getElementById('wbScanMenu').hidden) wbScanMenu(); });
document.addEventListener('keydown',e=>{ if(e.key==='Escape') wbScanMenu(); });

function wbSettingsFilter(text){
  const q=text.trim().toLowerCase();
  const groups=document.querySelectorAll('#tab-settings .settings-group-title');
  let any=false;
  for(const title of groups){
    let count=0;
    for(let row=title.nextElementSibling;row&&!row.classList.contains('settings-group-title');row=row.nextElementSibling){
      if(row.querySelector('[onclick="saveConfig()"]')) continue;
      const content=title.textContent+' '+row.textContent+' '+Array.from(row.querySelectorAll('input')).map(el=>el.placeholder).join(' ');
      row.hidden=!!q && !content.toLowerCase().includes(q);
      if(!row.hidden) count++;
      if(row.tagName==='DETAILS'){
        if(q && !row.hasAttribute('data-open-before-search')) row.dataset.openBeforeSearch=String(row.open);
        if(q && !row.hidden) row.open=true;
        if(!q && row.hasAttribute('data-open-before-search')){
          row.open=row.dataset.openBeforeSearch==='true';
          delete row.dataset.openBeforeSearch;
        }
      }
    }
    title.hidden=!!q && !count;
    any=any || !!count;
  }
  document.getElementById('wbSettingsEmpty').hidden=any || !q;
}
wbThemeLabel();
document.querySelectorAll('#tab-settings .settings-group-title').forEach(title=>{
  const btn=document.createElement('button');
  btn.className='btn btn-sm'; btn.textContent=title.textContent;
  btn.onclick=()=>{
    document.getElementById('wbSettingsQuery').value='';
    wbSettingsFilter('');
    title.scrollIntoView({block:'start'});
  };
  document.getElementById('wbSettingsGroups').appendChild(btn);
});
