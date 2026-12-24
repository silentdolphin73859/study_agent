// File transfer is user-initiated. A phone never needs access to the local server.
async function openMobileExport(subject){
  const names={question:'题库原题',lecture:'课件精讲',textbook:'教材精讲',term:'重点名词',memory:'章末速记',
    exam_focus:'考点聚焦',preview:'教材预习',selftest:'已批改自测',note:'个人笔记',excerpt:'本次问答'};
  const types={choice:'选择题',single:'单选题',multiple:'多选题',judgment:'判断题',definition:'名词解释',
    blank:'填空题',short:'简答题',written:'论述题',calculation:'计算题',case:'案例题',other:'其他'};
  const chats=[];
  for(let i=1;i<CHAT.msgs.length;i++){
    if(CHAT.msgs[i].role==='assistant' && CHAT.msgs[i-1].role==='user')
      chats.push({title:CHAT.msgs[i-1].content,body:CHAT.msgs[i].content});
  }
  const post=(action,data={})=>api('/api/mobile-export/'+action,{method:'POST',
    headers:{'Content-Type':'application/json'},body:JSON.stringify({subject,...data})});
  modal(`<div id="uni"><div class="uni-head"><h2>导出到 UniSchedule</h2>
    <button id="uni-close" class="ghost">关闭</button></div>
    <div id="uni-main" aria-live="polite">正在读取当前学科的内容…</div></div>`);
  const host=$('#uni-main');
  const alive=()=>shareMounted(host) && SUBJ.cur===subject;
  let token='', busy=false;
  $('#uni-close').onclick=()=>{if(busy&&token)post('cancel',{token}).catch(()=>{});closeModal();};
  let rows;
  try { ({rows}=await post('catalog',{chats})); }
  catch(e){host.textContent=e.message;return;}
  if(!alive())return;
  if(!rows.length){host.textContent='当前学科还没有可导出的题目或讲义。请先在操作台整理学习内容。';return;}
  const opts=(k,label,dict={})=>`<select id="uni-${k}" aria-label="${label}"><option value="">${label}</option>`+
    [...new Set(rows.map(r=>r[k]).filter(Boolean))].sort((a,b)=>a.localeCompare(b,'zh',{numeric:true}))
      .map(v=>`<option value="${esc(v)}">${esc(dict[v]||v)}</option>`).join('')+'</select>';
  host.innerHTML=`<div id="uni-setup">
    <div class="uni-settings"><label>手机课表中的课程名（请与课表一致）<input id="uni-course" maxlength="120" value="${esc(subjCurName())}" required></label>
      <label>文件格式<select id="uni-format"><option value="zip">完整学习包 · ZIP</option><option value="json">兼容题库 · JSON</option></select></label></div>
    <p id="uni-hint" class="sub"></p>
    <div class="uni-filters"><input type="search" id="uni-search" placeholder="搜索题干、标题或来源" aria-label="搜索学习内容">
    ${opts('chapter','全部章节')}${opts('deck','全部课件及同章资料')}${opts('kind','全部内容',names)}${opts('qtype','全部题型',types)}${opts('tag','全部考点')}</div>
    <div class="row uni-checks">
      <label><input type="checkbox" id="uni-wrong">仅自测错题</label>
      <label><input type="checkbox" id="uni-private">显示笔记和本次问答</label>
      <label><input type="checkbox" id="uni-chosen">仅看已选</label></div>
    <div class="row uni-tools">
      <button class="ghost" id="uni-all">选中筛选结果</button><button class="ghost" id="uni-none">取消筛选结果</button>
      <button class="ghost" id="uni-clear">清空已选</button><span class="sub" id="uni-count"></span>
    </div>
    <div id="uni-list"></div>
    <div class="row uni-checks">
      <label><input id="uni-ai" type="checkbox">允许 AI 参考答案作自评</label>
      <label><input id="uni-images" type="checkbox" checked>附课件页图</label>
      <label><input id="uni-cards" type="checkbox">阅读资料另制卡</label>
      <label title="兼容部分安卓版本首次导入纯阅读包失败的问题"><input id="uni-compat" type="checkbox" checked>纯阅读包附一张回顾卡</label>
    </div>
    <div class="sub">本机生成，不调用模型。不会附带自测作答和成绩。超大文件自动分包。</div>
  </div>
  <div class="uni-foot"><strong id="uni-total"></strong><button class="act" id="uni-build">生成并预览</button></div>
  <div id="uni-result" role="status"></div>`;
  const el=k=>$('#uni-'+k,host);
  const chosen=new Set(), filters=['chapter','deck','kind','qtype','tag'];
  let visible=[];
  const personal=r=>r.kind==='note'||r.kind==='excerpt';
  function count(){
    const extra=rows.filter(r=>personal(r)&&chosen.has(r.id)).length;
    el('total').textContent=`共选 ${chosen.size} 项`+(extra?` · 含 ${extra} 项个人内容`:'');
    el('build').disabled=!chosen.size||!el('course').value.trim()||busy;
  }
  function render(){
    const needle=el('search').value.trim().toLowerCase();
    visible=rows.filter(r=>(!personal(r)||el('private').checked)
      &&(!el('chosen').checked||chosen.has(r.id))&&(!el('wrong').checked||r.wrong)
      &&filters.every(k=>!el(k).value||(k==='deck'?r.decks.includes(el(k).value):r[k]===el(k).value))
      &&[r.title,r.source,r.chapter,r.tag].join(' ').toLowerCase().includes(needle));
    const oldScroll=el('list').scrollTop;
    el('list').innerHTML=visible.map(r=>`<label class="uni-item"><input type="checkbox" value="${esc(r.id)}" ${chosen.has(r.id)?'checked':''}>
       <span><b>${esc(r.title)}</b><small>${esc([r.chapter,r.source,r.page?'第 '+r.page+' 页':'',r.tag].filter(Boolean).join(' · '))}</small></span>
       <span class="uni-kind">${esc(types[r.qtype]||names[r.kind]||r.kind)}</span></label>`).join('')||'<p class="sub">没有符合条件的内容，试试清除筛选。</p>';
    el('count').textContent=`筛到 ${visible.length} 项`;
    el('list').scrollTop=el('chosen').checked?oldScroll:0;
    const zip=el('format').value==='zip';
    for(const k of ['images','cards','compat'])el(k).parentElement.hidden=!zip;
    el('hint').textContent=zip?'保留讲义、题图和出处。选择题可判分，主观题、名词转为自评卡，缺答案或需看图的题目仅供阅读。':'适用于原版题库。文字资料转为自评卡，依赖图片和无法核对的题目会列入未导出清单。';
    count();
  }
  function invalidate(){el('result').replaceChildren();}
  el('setup').oninput=e=>{
    if(el('list').contains(e.target))return;
    if(e.target===el('private')&&!e.target.checked)rows.filter(personal).forEach(r=>chosen.delete(r.id));
    invalidate();
    if(e.target===el('course'))count();else render();
  };
  el('list').onchange=e=>{
    const box=e.target;
    if(box.checked)chosen.add(box.value);else chosen.delete(box.value);
    invalidate();
    if(el('chosen').checked)render();else count();
  };
  for (const action of ['all','none','clear'])el(action).onclick=()=>{
    if(action==='clear')chosen.clear();
    else for(const r of visible)action==='all'?chosen.add(r.id):chosen.delete(r.id);
    invalidate();render();
  };
  render();
  function finish(info){
    const counts=info.counts;
    const files=info.files;
    const safe=info.course.replace(/[\\/:*?"<>|]/g,'_');
    el('result').innerHTML=`<div class="uni-ready"><h3>${files.length?'文件已生成':'没有可导出的题目'}</h3>
      <p>${counts.single_choice||0} 单选 · ${counts.multiple_choice||0} 多选 · ${counts.knowledge_card||0} 知识卡 · ${counts.resources||0} 阅读内容 · ${counts.images||0} 图片</p>
      ${files.length?'<p class="sub">文件保留 30 分钟。传到手机后用 UniSchedule 打开，多个文件请逐个导入。</p>':''}
      ${info.warnings.length?`<details><summary>转换提示与未导出原因（${info.warnings.length}）</summary><ul>${info.warnings.map(v=>`<li>${esc(v)}</li>`).join('')}</ul></details>`:''}
      ${files.map(f=>`<div class="uni-file"><span>${esc(f.title)}<small>${f.questions} 条练习 · ${f.resources} 条阅读 · ${fmtSize(f.bytes)}</small></span>
        <button class="act" data-index="${f.index}">下载${files.length>1?'第 '+f.index+' 包 ':''}${info.format.toUpperCase()}</button></div>`).join('')}</div>`;
    el('result').querySelectorAll('[data-index]').forEach(btn=>btn.onclick=async()=>{
      btn.disabled=true;
      try{
        const index=Number(btn.dataset.index);
        const response=await fetch('/api/mobile-export/download',{method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({subject,token,index})});
        if(!response.ok)throw new Error((await response.json()).error);
        const url=URL.createObjectURL(await response.blob());
        const a=document.createElement('a');a.href=url;a.download=`${safe}-UniSchedule-${index}.${info.format}`;
        a.click();setTimeout(()=>URL.revokeObjectURL(url),30000);
      }catch(e){toast(e.message);}finally{btn.disabled=false;}
    });
  }
  el('build').onclick=async()=>{
    if(busy)return;
    busy=true;token='';count();el('setup').inert=true;
    const result=el('result');
    result.textContent='正在核对所选内容…';result.scrollIntoView({block:'nearest'});
    try{
      const selected=Object.fromEntries(rows.filter(r=>chosen.has(r.id)).map(r=>[r.id,r.fingerprint]));
      const flags=Object.fromEntries(['ai','images','cards','compat'].map(k=>[k,el(k).checked]));
      ({token}=await post('prepare',{chats,selected,course:el('course').value.trim(),format:el('format').value,...flags}));
      while(alive()){
        const info=await post('status',{token});
        if(info.state==='error')throw new Error(info.message);
        if(info.state==='ready'){finish(info);return;}
        result.textContent=`正在生成 ${info.done} / ${info.total}　${info.title||''}`;
        await new Promise(resolve=>setTimeout(resolve,600));
      }
      await post('cancel',{token});
    }catch(e){result.textContent=e.message;}
    finally{
      busy=false;el('setup').inert=false;count();
      if(alive())result.scrollIntoView({block:'nearest'});
    }
  };
}
