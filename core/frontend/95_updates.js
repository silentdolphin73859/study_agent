// Metadata is public. Only a confirmed local action downloads a release.
const dashboardUpdates = {busy:false, next:0, last:'', job:'', timer:0};
function dashboardUpdatePref(key,value){
  try{
    const name='study-updates:'+key;
    if(value===undefined) return localStorage.getItem(name);
    localStorage.setItem(name,value);
  }catch{}
}

function dashboardUpdateJob(value){
  try{
    const name='study-updates:install';
    if(value===undefined) return sessionStorage.getItem(name);
    if(value) sessionStorage.setItem(name,value);
    else sessionStorage.removeItem(name);
  }catch{}
}

function updateDialog(manual,version,title,detail){
  const old=document.getElementById('study-update');
  if(old) old.remove();
  const box=document.createElement('dialog');
  box.id='study-update';
  box.className=manual?'check-manual':'check-auto';
  box.setAttribute('aria-labelledby','study-update-title');
  box.setAttribute('aria-describedby','study-update-detail');
  box.innerHTML='<div class="row"><span class="small muted">学习看板 · '+esc(version)+'</span>'+
    '<button type="button" class="text-btn" data-close aria-label="关闭更新提醒">关闭</button></div>'+
    '<h3 id="study-update-title">'+esc(title)+'</h3>'+
    '<p id="study-update-detail" aria-live="polite">'+esc(detail)+'</p>'+
    '<div class="row update-actions"></div>';
  $('[data-close]',box).onclick=()=>box.close();
  box.onclose=()=>box.remove();
  document.body.append(box);
  if(manual) box.showModal();
  else box.open=true;
  return box;
}

function updateButton(box,label,kind,action){
  const button=document.createElement('button');
  button.type='button';
  button.className=kind;
  button.textContent=label;
  button.onclick=action;
  $('.update-actions',box).append(button);
  return button;
}

function showDashboardUpdate(data,manual){
  const release=data.kind==='release', source=data.kind==='source';
  const root='https://github.com/silentdolphin73859/study_agent';
  const title=release?'新版 '+data.latest+' 已发布':source?'主分支有新改动':
    data.kind==='current'?'已是最新版本':'暂时无法检查更新';
  const detail=release?(data.installable?
    '程序更新约 '+(data.size/1048576).toFixed(1)+' MB。看板将校验新版、备份数据库并自动重启，继续使用原来的学习资料和设置。':
    data.reason||'此版本暂未提供看板内更新。'):
    source?'最新正式版为 '+data.latest+'。可以查看源码改动，正式版发布后会再次提醒。':
    data.kind==='current'?'当前已安装最新正式版。':'请检查网络后再试。离线时仍可照常使用看板。';
  const box=updateDialog(manual,'v'+data.current,title,detail);
  if(release && data.installable){
    updateButton(box,'立即更新','act',()=>confirmDashboardUpdate(data));
  }
  if(release||source){
    const link=document.createElement('a');
    link.className='text-btn';
    link.href=root+(release?'/releases/tag/'+encodeURIComponent(data.latest):'/commits/main/');
    link.rel='noopener noreferrer';
    link.target='_blank';
    link.textContent=release?'版本说明 ↗':'查看改动 ↗';
    $('.update-actions',box).append(link);
    updateButton(box,release?'跳过此版本':'忽略本次改动','ghost',()=>{
      dashboardUpdatePref('skip',data.id);box.close();
    });
  }else if(data.kind==='offline'){
    updateButton(box,'重新检查','ghost',()=>void checkDashboardUpdate(true));
  }
  if(manual){
    const label=document.createElement('label');
    const input=document.createElement('input');
    input.type='checkbox'; input.checked=dashboardUpdatePref('automatic')!=='off';
    input.onchange=()=>dashboardUpdatePref('automatic',input.checked?'on':'off');
    label.append(input,' 自动检查正式版与主分支更新');
    box.append(label);
  }
}

function confirmDashboardUpdate(data){
  if(settingsView && (settingsView.busy || settingsView.relayDirty ||
      settingsView.values.size || settingsView.promptDrafts.size)){
    const pending=updateDialog(true,'v'+data.current,'请先完成设置',
      '还有未保存的设置或提示词。请保存或放弃修改，然后重新检查更新。');
    updateButton(pending,'返回设置','act',()=>pending.close());
    return;
  }
  const box=updateDialog(true,'v'+data.current,'更新到 '+data.latest+'？',
    '请先保存所有窗口里正在编辑的内容。更新期间请勿关闭启动窗口。新版启动检查失败时，看板会恢复原程序和备份的数据库。');
  updateButton(box,'暂不更新','ghost',()=>box.close()).focus();
  updateButton(box,'更新并重启','act',()=>void installDashboardUpdate(data));
}

function dashboardProgress(version){
  const box=updateDialog(true,version,'正在更新看板','正在确认更新信息…');
  box.oncancel=e=>e.preventDefault();
  $('[data-close]',box).hidden=true;
  const meter=document.createElement('progress');
  meter.max=100;
  meter.setAttribute('aria-label','更新进度');
  $('.update-actions',box).before(meter);
  return box;
}

function endDashboardUpdate(box,title,detail,reload=false){
  const state=dashboardUpdates;
  state.job='';
  clearTimeout(state.timer);
  dashboardUpdateJob('');
  if(!box.isConnected) return;
  box.oncancel=null;
  $('[data-close]',box).hidden=false;
  $('#study-update-title',box).textContent=title;
  $('#study-update-detail',box).textContent=detail;
  $('progress',box)?.remove();
  $('.update-actions',box).replaceChildren();
  if(reload){
    updateButton(box,'重新载入','act',()=>location.reload());
    setTimeout(()=>location.reload(),1300);
  }else{
    updateButton(box,'知道了','ghost',()=>box.close());
    updateButton(box,'重新检查','act',()=>void checkDashboardUpdate(true));
  }
}

async function installDashboardUpdate(data){
  if(dashboardUpdates.job) return;
  dashboardUpdates.job='starting';
  const box=dashboardProgress('v'+data.current);
  try{
    const status=await settingsPost('/api/updates/install',{id:data.id, confirmed:true});
    dashboardUpdates.job=status.job;
    dashboardUpdateJob(status.job);
    void followDashboardUpdate(box);
  }catch(error){
    endDashboardUpdate(box,'暂时无法更新',error.message||'请稍后再试。');
  }
}

async function followDashboardUpdate(box,offlineSince=0){
  const state=dashboardUpdates;
  if(!state.job) return;
  try{
    const data=await api('/api/updates/status',{cache:'no-store',signal:AbortSignal.timeout(4000)});
    if(data.job!==state.job){
      endDashboardUpdate(box,'更新已中断','当前运行 v'+data.current+'。请重新检查更新。');
      return;
    }
    if(data.phase==='done' || data.phase==='rolled_back' || data.phase==='failed'){
      const title=data.phase==='done'?'已更新至 v'+data.current:
        data.phase==='rolled_back'?'已回到 v'+data.current:'未能完成更新';
      endDashboardUpdate(box,title,data.message,data.phase==='done');
      return;
    }
    offlineSince=0;
    const progress=Number(data.progress)||0;
    $('progress',box).value=progress;
    $('#study-update-detail',box).textContent=data.message+'  '+progress+'%';
  }catch{
    offlineSince=offlineSince||Date.now();
    $('#study-update-detail',box).textContent='正在等待本机看板重新连接…';
    if(Date.now()-offlineSince>120000){
      endDashboardUpdate(box,'暂时无法重新连接','请查看启动窗口。若窗口已关闭，请用原来的 start.cmd 启动，再刷新页面。');
      return;
    }
  }
  state.timer=setTimeout(()=>void followDashboardUpdate(box,offlineSince),850);
}

async function checkDashboardUpdate(manual=false){
  const state=dashboardUpdates;
  if(state.busy && manual){
    state.manual=true;
    return;
  }
  if(state.job || state.busy || (!manual && (document.hidden || Date.now()<state.next ||
      dashboardUpdatePref('automatic')==='off' || document.getElementById('study-update')))) return;
  const button=manual && $('[data-settings-updates]',settingsBox);
  if(button){button.disabled=true; button.textContent='检查中…';}
  state.busy=true;
  state.manual=manual;
  try{
    const data=await api('/api/updates'+(manual?'?manual=1':''),{cache:'no-store'});
    manual=state.manual;
    state.next=Date.now()+(data.kind==='offline'?300000:3600000);
    if(!manual && (!data.id || state.last===data.id || dashboardUpdatePref('skip')===data.id ||
        dashboardUpdatePref('automatic')==='off')) return;
    state.last=data.id || '';
    showDashboardUpdate(data,manual);
  }catch{
    if(state.manual) toast('暂时无法连接更新服务，请稍后重试。');
  }finally{
    state.busy=false;
    if(button){button.disabled=false; button.textContent='检查更新';}
  }
}

function scheduleDashboardUpdates(){
  const check=()=>void checkDashboardUpdate();
  const job=dashboardUpdateJob();
  if(job){
    dashboardUpdates.job=job;
    void followDashboardUpdate(dashboardProgress('检查更新状态'));
  }
  setTimeout(check,1800);
  setInterval(check,300000);
  document.addEventListener('visibilitychange',check);
}
