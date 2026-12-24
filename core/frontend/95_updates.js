// Only the local server contacts GitHub. No assets are downloaded automatically.
const dashboardUpdates = {busy:false, next:0, last:''};
function dashboardUpdatePref(key,value){
  try{
    const name='study-updates:'+key;
    if(value===undefined) return localStorage.getItem(name);
    localStorage.setItem(name,value);
  }catch{}
}

function showDashboardUpdate(data,manual){
  const version='v'+data.current;
  const release=data.kind==='release', source=data.kind==='source';
  const root='https://github.com/silentdolphin73859/study_agent';
  const title=release?'新版 '+data.latest+' 已发布':source?'主分支有新改动':
    data.kind==='current'?'已是最新版本':'暂时无法检查更新';
  const detail=release?'下载 Windows x64 压缩包，关闭旧版后解压到新文件夹。依次运行 install.cmd 和 start.cmd，沿用原数据目录。':
    source?'GitHub 上的源码已有变化，最新正式包仍为 '+data.latest+'。可以先查看改动，等正式包发布时会再次提醒。':
    data.kind==='current'?'当前安装与 GitHub 上的版本一致。':'请稍后重试。离线时仍可照常使用看板。';
  const old=document.getElementById('study-update');
  if(old) old.remove();
  const box=document.createElement('dialog');
  box.id='study-update';
  box.className=manual?'check-manual':'check-auto';
  box.setAttribute('aria-labelledby','study-update-title');
  box.setAttribute('aria-live','polite');
  box.innerHTML='<div class="row"><span class="small muted">学习看板 · 当前 '+esc(version)+'</span>'+
    '<button type="button" class="text-btn" data-close aria-label="关闭更新提醒">关闭</button></div>'+
    '<h3 id="study-update-title">'+esc(title)+'</h3><p>'+esc(detail)+'</p>'+
    '<div class="row update-actions"></div>';
  const actions=$('.update-actions',box);
  if(release||source){
    const link=document.createElement('a');
    link.className='act';
    link.href=root+(release?'/releases/tag/'+encodeURIComponent(data.latest):'/commits/main/');
    link.rel='noopener noreferrer';
    link.target='_blank';
    link.textContent=release?'前往下载 ↗':'查看改动 ↗';
    actions.append(link);
    const skip=document.createElement('button');
    skip.type='button'; skip.className='ghost';
    skip.textContent=release?'跳过此版本':'忽略本次改动';
    skip.onclick=()=>{dashboardUpdatePref('skip',data.id);box.close();};
    actions.append(skip);
  }
  if(manual){
    const label=document.createElement('label');
    const input=document.createElement('input');
    input.type='checkbox'; input.checked=dashboardUpdatePref('automatic')!=='off';
    input.onchange=()=>dashboardUpdatePref('automatic',input.checked?'on':'off');
    label.append(input,' 自动检查正式版与主分支更新');
    box.append(label);
  }
  $('[data-close]',box).onclick=()=>box.close();
  box.onclose=()=>box.remove();
  document.body.append(box);
  if(manual) box.showModal();
  else box.open=true; // Non-modal. Do not take focus from the current input.
}

async function checkDashboardUpdate(manual=false){
  const state=dashboardUpdates;
  if(!manual && (state.busy || document.hidden || Date.now()<state.next ||
      dashboardUpdatePref('automatic')==='off')) return;
  const button=manual && $('[data-settings-updates]',settingsBox);
  if(button){button.disabled=true; button.textContent='检查中…';}
  state.busy=true;
  try{
    const data=await api('/api/updates'+(manual?'?manual=1':''),{cache:'no-store'});
    state.next=Date.now()+(data.kind==='offline'?300000:3600000);
    if(!manual && (!data.id || state.last===data.id || dashboardUpdatePref('skip')===data.id ||
        dashboardUpdatePref('automatic')==='off')) return;
    state.last=data.id || '';
    showDashboardUpdate(data,manual);
  }catch{
    if(manual) toast('暂时无法连接更新服务，请稍后重试。');
  }finally{
    state.busy=false;
    if(button){button.disabled=false; button.textContent='检查更新';}
  }
}

function scheduleDashboardUpdates(){
  const check=()=>void checkDashboardUpdate();
  setTimeout(check,1800);
  setInterval(check,300000);
  document.addEventListener('visibilitychange',check);
}
