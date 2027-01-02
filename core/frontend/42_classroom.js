// Optional on-device speech. Only numeric evidence can be shared with new tasks.
const CLASS_FILES = new Map();
async function viewClassroom(subject, tabs){
  const host = $('#view');
  host.innerHTML = tabs + `<div id="cl-root" class="card">
    <header class="cl-heading"><div><h2>课堂录音 <span class="cl-pill">本机识别</span></h2>
    <p class="muted">把讲授片段与课件页对应起来，为下一次学习提供线索。</p></div>
    <button class="ghost" id="cl-refresh">刷新</button></header>
    <div id="cl-error" role="alert" aria-live="polite"></div>
    <div class="cl-grid">
      <label>对应课件<select id="cl-file"></select></label>
      <button type="button" id="cl-select">拖入录音，或点击选择
        <span class="small muted">M4A、MP3、WAV、AAC、FLAC、OGG · 最多 256 MB / 3 小时</span></button>
      <input type="file" id="cl-audio" hidden accept=".m4a,.mp3,.wav,.aac,.flac,.ogg">
    </div>
    <p class="small muted">请仅使用获准处理的录音。本机完成识别，正常结束后清理临时音频和转写。仅保留页码、区间、数值及文件指纹，默认不启用。</p>
    <div id="cl-progress" aria-live="polite"></div>
    <div id="cl-results"></div>
    <details class="cl-help"><summary>怎样理解这份结果？</summary>
    <p>匹配时长是与该页文字相符的发声片段时长，无法测出投影停留时间。静音、事务、否定提示和证据不足的片段不计入。相似课件可能匹配错误，请先看页码和录音时间。</p>
    <p>启用后仅在新任务里提供弱提示。自测仍先排除背景和例题数字，精讲用来安排解释重点，考点聚焦优先采用题库证据。停用不会重写已有结果。下方分值用于同一课件内排序，不代表考试概率。</p></details>
    </div>`;
  const root = $('#cl-root'), select = $('#cl-file',root), choose = $('#cl-select',root), audio=$('#cl-audio',root);
  const active = ()=>root.isConnected && CURRENT==='docs' && DOCS_TAB==='classroom' && SUBJ.cur===subject;
  const endpoint=(k,params={})=>'/api/classroom/'+k+'?'+new URLSearchParams({subject,...params});
  let timer, busy=true, requesting=false, revision=0, ready=false, installing=false, picked=null;
  const error = text=>{if(active())$('#cl-error',root).textContent=text};
  const time = n=>[Math.floor(n/60),Math.floor(n%60)].map(x=>(''+x).padStart(2,'0')).join(':');
  const label = sec=>sec>=60?Math.floor(sec/60)+' 分 '+Math.floor(sec%60)+' 秒':Math.round(sec)+' 秒';
  const refreshButtons = ()=>{
    choose.disabled=busy||requesting||!select.value||!ready;
    select.disabled=busy||requesting||!select.value;
    root.querySelectorAll('[data-cl-op]').forEach(b=>b.disabled=requesting);
  };
  const soundById = new Map(), awaiting = new Map();
  let playing = null, boundary = null;
  const pause=()=>{
    if(playing)playing.pause();
    playing=null;boundary=null;
  };
  const dropSound=(id)=>{
    const saved=soundById.get(id);
    if(saved)URL.revokeObjectURL(saved);
    soundById.delete(id);awaiting.delete(id);
  };
  const leave = new MutationObserver(()=>{
    if(root.isConnected)return;
    clearTimeout(timer);pause();leave.disconnect();
    for(const id of soundById.keys())dropSound(id);
  });
  leave.observe(host,{childList:true});
  const connect=(card,id,url)=>{
    const player=$('audio',card);
    if(!player||!url)return;
    player.hidden=false;
    player.src=url;
    $('.cl-prompt',card).textContent='已在本机选中原录音，可点某段试听。';
    player.onerror=()=>{if(active()&&player.isConnected)error('浏览器无法播放这个格式，请在播放器中按照时间段收听。')};
    player.onplay=()=>{
      if(playing && playing!==player)pause();
      playing=player;
    };
    player.onseeked=()=>{
      if(playing===player && boundary && (player.currentTime<boundary[0]-.25 || player.currentTime>boundary[1]+.25))boundary=null;
    };
    player.ontimeupdate=()=>{
      if(playing===player && boundary && player.currentTime>=boundary[1])pause();
    };
  };
  const listen=async(card,range)=>{
    const id=card.dataset.clRecord;
    if(!soundById.has(id)){
      awaiting.set(id,range);
      $('.cl-local',card).click();return;
    }
    pause();error('');
    const player=$('audio',card);
    playing=player;boundary=range;
    try{
      player.currentTime=range[0];
      await player.play();
    }catch(e){if(playing===player)error('未能直接播放，请用本机播放器按起止时间试听。')}
  };
  root.addEventListener('change',async e=>{
    const picker=e.target;
    if(!picker.matches('.cl-local'))return;
    const file=picker.files[0],card=picker.closest('article');
    picker.value='';
    if(!file || !card)return;
    const id=card.dataset.clRecord,range=awaiting.get(id);
    awaiting.delete(id);error('');
    if(file.size>256*1024*1024||!file.size)return error('请选择匹配时的原录音，大小不超过 256 MB。');
    const button=$('[data-local-sound]',card);
    button.disabled=true;button.textContent='核对原录音…';
    try{
      const digest=await crypto.subtle.digest('SHA-256',await file.arrayBuffer());
      const key=Array.from(new Uint8Array(digest),b=>b.toString(16).padStart(2,'0')).join('');
      if(!active()||!card.isConnected)return;
      if(key!==card.dataset.fingerprint)return error('这份文件与当前记录不一致。请重选当时使用的原录音。');
      pause();dropSound(id);
      const url=URL.createObjectURL(file);
      soundById.set(id,url);connect(card,id,url);
      if(range)await listen(card,range);
    }catch(e){error('本机无法核对原录音，请核对文件是否可读。')}
    finally{button.disabled=false;button.textContent='选原录音试听'}
  });
  const result = row=>{
    const action=row.enabled?'disable':'enable';
    const status=!row.valid?'已失效':row.enabled?'已启用':row.pages.length?'待启用':'未匹配';
    return `<article class="cl-record" data-cl-record="${esc(row.id)}" data-fingerprint="${esc(row.fingerprint||'')}" data-revision="${esc(row.revision||'')}">
      <header class="cl-heading"><div><div class="small muted">录音 ${esc(row.track)} · ${esc(fmtTime(row.updated))}</div>
      <h3>${esc(row.file.replace(/^课件\//,''))} <span class="cl-pill ${row.enabled?'on':''}">${status}</span></h3></div>
      <div class="row">${row.valid&&row.pages.some(s=>s.score>0)?`<button class="${row.enabled?'ghost':'act'}" data-cl-op="${action}">${row.enabled?'停用':'启用课堂权重'}</button>`:''}
      <button class="ghost" data-cl-op="remove">删除记录</button></div></header>
      ${!row.valid?'<p>原课件、页码对应表或识别版本已变化。这条记录不会影响学习任务。</p>':`
      <div class="cl-numbers"><div>录音 <b>${label(row.duration)}</b></div><div>匹配发声 <b>${label(row.matched)}</b></div><div>未匹配发声 <b>${label(Math.max(0,row.speech-row.matched))}</b></div><div>涉及 <b>${row.pages.length} 页</b></div></div>
      ${row.valid && row.pages.length?`<div class="cl-listen">
        <div class="row"><button class="ghost" type="button" data-local-sound>选原录音试听</button>
        <input type="file" hidden class="cl-local" accept=".m4a,.mp3,.wav,.aac,.flac,.ogg">
        <span class="small muted cl-prompt">可选。只在浏览器播放，离开本页后需重选。</span></div>
        <audio controls preload="metadata" hidden></audio></div>`:''}
      ${row.ignored?`<p class="small muted">已排除 ${row.ignored} 段，本条可用 ${label(row.retained)}。已开始的任务和旧试卷不变。</p>`:''}
      ${row.pages.length?`<p class="small muted">按讲授证据排序 · 点击各页查看录音时间</p>
      <div class="cl-page-list">${row.pages.map((s,i)=>`<details data-page="${s.page}" ${i>=5?'class="cl-more"':''}>
      <summary><strong>第 ${s.page} 页</strong><i><i style="width:${Math.round(100*s.score)}%"></i></i>
      <span>${label(s.seconds)}</span><span class="small">${!s.seconds?'已排除':s.emphasis?'有强调':'匹配'}</span></summary>
      <div class="small muted">匹配系数 ${s.confidence.toFixed(2)} · 权重 ${s.score.toFixed(2)} · 跨页讲授可能对到相邻页</div>
      <div class="cl-spans">${s.parts.map(part=>`<div class="cl-part${part.ignored?' skipped':''}">
      <span>${time(part.start)}–${time(part.end)}</span>
      <span class="small muted">${part.ignored?'已排除':label(part.seconds)}</span>
      <button class="ghost" data-local-play="${part.start}" data-until="${part.end}" type="button">试听</button>
      <button class="ghost" data-cl-op="${part.ignored?'restore':'ignore'}" data-slot="${part.slot}" type="button">${part.ignored?'恢复计入':'这段不算'}</button>
      </div>`).join('')}</div>
      </details>`).join('')}</div>
      ${row.pages.length>5?`<button class="ghost cl-toggle" type="button">展开其余 ${row.pages.length-5} 页</button>`:''}`:'<p>缺少连续、可靠的匹配，未参与加权。请核对是否选对课件或使用带文字的原件。</p>'}`}
    </article>`;
  };
  const reload=async()=>{
    clearTimeout(timer);
    const seq=++revision;
    if(!active()||requesting)return;
    try{
      const st=await api(endpoint('state'));
      if(!active()||seq!==revision)return;
      error('');busy=!!st.job.active;ready=!!st.ready;
      const selected=CLASS_FILES.get(subject)||st.job.file;
      select.innerHTML=st.files.length?st.files.map(f=>`<option value="${esc(f)}">${esc(f.replace(/^课件\//,''))}</option>`).join(''):'<option value="">先到资料上传课件</option>';
      if(st.files.includes(selected))select.value=selected;
      const progress=$('#cl-progress',root), j=st.job;
      installing=Boolean(busy&&j.installing);
      const offer=st.can_install ? `<div class="row">
        <button type="button" class="act" data-cl-op="install">安装本地语音组件</button>
        <span class="small muted">首次联网下载约 292 MB，之后在本机处理。其他功能无需安装。</span></div>` :
        '<p>未检测到本地语音组件。请使用 Windows x64 发行版安装，或检查自定义语音目录。</p>';
      progress.innerHTML=`<div class="row"><span>${esc(j.note||'')}</span>
        ${busy&&j.total?`<progress value="${j.done}" max="${j.total}"></progress> ${j.done} / ${j.total}${installing?' MB':''}`:''}
        ${busy?'<button class="ghost" data-cl-op="stop">停止</button>':''}</div>
        ${ready||busy?'':offer}`;
      const box=$('#cl-results',root);
      const signature=JSON.stringify(st.records);
      if(picked!==signature){
        const open=new Map([...box.querySelectorAll('article')].map(a=>[a.dataset.clRecord,{
          pages:new Set([...a.querySelectorAll('details[open]')].map(d=>d.dataset.page)),
          expanded:!!a.querySelector('.cl-page-list.expanded')
        }]));
        pause();picked=signature;
        box.innerHTML=st.records.length?st.records.map(result).join(''):'<div class="empty">暂无录音记录，现有自测、精讲和考点功能可以照常使用。</div>';
        for(const id of soundById.keys()){
          if(!st.records.some(r=>r.valid && r.id===id))dropSound(id);
        }
        box.querySelectorAll('article').forEach(a=>{
          const id=a.dataset.clRecord,old=open.get(id);
          if(old){
            let expand=old.expanded;
            a.querySelectorAll('details').forEach(d=>{
              if(old.pages.has(d.dataset.page)){
                d.open=true;
                if(d.classList.contains('cl-more'))expand=true;
              }
            });
            if(expand){
              a.querySelector('.cl-page-list')?.classList.add('expanded');
              const tog=a.querySelector('.cl-toggle');
              if(tog)tog.textContent='收起其余页面';
            }
          }
          connect(a,id,soundById.get(id));
        });
      }
      refreshButtons();
      if(busy)timer=setTimeout(reload,2400);
    }catch(e){error(e.message);timer=setTimeout(reload,8000)}
  };
  const send=async(action,params,body)=>{
    if(requesting||!active())return;
    clearTimeout(timer);revision++;requesting=true;refreshButtons();error('');
    try{
      await api(endpoint(action,params),{method:'POST',headers:{'Content-Type':body?'application/octet-stream':'application/json'},body});
    }catch(e){
      if(active()){error(e.message);$('#cl-progress',root).textContent='';}
      return;
    }finally{requesting=false;refreshButtons()}
    await reload();
  };
  root.onclick=async e=>{
    const sound=e.target.closest('[data-local-sound],[data-local-play]');
    if(sound){
      const card=sound.closest('article');
      if(sound.hasAttribute('data-local-sound')){
        awaiting.delete(card.dataset.clRecord);
        $('.cl-local',card).click();
      }else await listen(card,[Number(sound.dataset.localPlay),Number(sound.dataset.until)]);
      return;
    }
    const fold=e.target.closest('.cl-toggle');
    if(fold){
      const list=fold.previousElementSibling;
      const all=list.classList.toggle('expanded');
      fold.textContent=all?'收起其余页面':('展开其余 '+list.querySelectorAll('.cl-more').length+' 页');
      return;
    }
    const b=e.target.closest('[data-cl-op]');
    if(!b||b.disabled)return;
    const action=b.dataset.clOp;
    if(action==='remove'&&!window.confirm('删除这条课堂记录并撤销它的权重？不会删除课件或原始录音。'))return;
    if(action==='install'){
      if(!window.confirm('从 Hugging Face、GitHub 和 PyPI 下载 SenseVoiceSmall、Silero VAD 和运行组件，约 292 MB。请预留 850 MB 空间。安装过程不会上传录音或课件。继续安装？'))return;
      return send('install',{confirmed:'1'});
    }
    if(action==='stop'&&!window.confirm(installing?'停止安装并丢弃本次下载？':'停止这次匹配并丢弃进度？'))return;
    const meta=b.closest('article')?.dataset;
    const params={id:meta?.clRecord||''};
    if(meta?.revision)params.revision=meta.revision;
    if(b.dataset.slot!=null)params.slot=b.dataset.slot;
    await send(action,params);
  };
  select.onchange=()=>{CLASS_FILES.set(subject,select.value);refreshButtons()};
  $('#cl-refresh',root).onclick=reload;
  const upload=async files=>{
    if(choose.disabled)return;
    if(files.length!==1)return error('请一次选择一段录音。');
    const f=files[0];
    if(!f.size)return error('该录音为空，请重新选择。');
    if(f.size>256*1024*1024||!/\.(m4a|ogg|flac|aac|wav|mp3)$/i.test(f.name))return error('请选择支持的音频格式，大小不超过 256 MB。');
    $('#cl-progress',root).textContent='正在接收本机录音…';
    CLASS_FILES.set(subject,select.value);
    await send('import',{file:select.value,format:f.name.split('.').pop().toLowerCase()},f);
  };
  choose.onclick=()=>audio.click();
  audio.onchange=()=>{if(audio.files.length)upload([...audio.files]);audio.value=''};
  choose.ondragover=e=>{e.preventDefault();e.stopPropagation();choose.classList.add('hover')};
  choose.ondragleave=()=>choose.classList.remove('hover');
  choose.ondrop=e=>{e.preventDefault();e.stopPropagation();choose.classList.remove('hover');upload([...e.dataTransfer.files])};
  refreshButtons();await reload();
}
