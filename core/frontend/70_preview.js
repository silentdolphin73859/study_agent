// ---------------- 预习（task-24：替换原「知识图谱」页签） ----------------
// 用户要求：教材入库后按章显示；每章可让外接大模型生成预习；预习先细分小节、
// 再按小节给内容；查看方式沿用"知识点小窗"的左树 + 右文。
//
// 后端契约（core/preview.py，另一位智能体并行重写；这里防御式调用）：
//   GET  /api/preview/options            教材列表 + 开关状态
//   GET  /api/preview/chapters?doc_id=   章列表（含每章产物状态）
//   GET  /api/preview/estimate?...       dry-run 估价（0 调用 0 写盘）
//   POST /api/preview/start              起后台任务
//   GET  /api/preview/progress           后台进度（必须不进写锁）
//   GET  /api/preview/doc?...            读某章产物（查看器数据）
// 生成前必须先看估价再确认——不替用户花钱。
const PV = {docs:[], docId:0, title:'', enabled:null, chapters:[], err:'',
            open:{}, sel:{ch:0, sec:null}, arts:{}, prog:null, timer:null,
            mobile:false, busy:{}, loading:false};

let textbookBatchTimer = null;
async function chapterQuestionsManage(mode){
  const docId = mode === 'preview' ? PV.docId : BOOKKP.docId;
  const chapter = mode === 'preview' ? PV.sel.ch : BOOKKP.chapter;
  if (!docId || !chapter) return toast('请先选择教材章节');
  try {
    const body = {mode, doc_id:docId, chapter, expected_subject: mode === 'preview' ? PV.subject : BOOKKP.subject};
    const result = await api('/api/chapter-questions', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
    if (!result.items.length) return toast('本章没有可删除的题目');
    const hint = mode === 'preview' ? '只删除选中的预习回忆题，保留预习正文、题库和自测。' : '教材知识点须至少保留一道回忆题。';
    modal(`<h2>批量删除本章题目</h2><p class="small muted">${hint}删除前会备份章节结果。</p>
      <div style="max-height:50vh;overflow:auto">${result.items.map(x => `<label style="display:block;padding:6px"><input type="checkbox" class="chapter-question-ck" value="${esc(x.id)}"> <span class="muted">${esc(x.group)}：</span>${esc(x.question)}</label>`).join('')}</div>
      <div class="row"><button class="ghost" id="cq-all">全选</button><button class="ghost" id="cq-delete">删除所选</button><button class="ghost" onclick="closeModal()">取消</button></div>`);
    $('#cq-all').onclick = () => document.querySelectorAll('.chapter-question-ck').forEach(x => x.checked = true);
    $('#cq-delete').onclick = async () => {
      const ids = Array.from(document.querySelectorAll('.chapter-question-ck:checked')).map(x => x.value);
      if (!ids.length) return toast('请先选择题目');
      if (!await confirmBox('删除选中题目？', `将删除 ${ids.length} 道题，保留章节正文和删除前备份。重新生成章节可能重新产生题目。`)) return;
      try {
        const r = await api('/api/chapter-questions', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({...body,delete:true,confirm:true,revision:result.revision,scope:result.scope,ids})});
        toast(`已删除 ${r.deleted} 道题，原结果已备份`);
        if (mode === 'preview') { PV.arts = {}; await viewPreview(); }
        else { BOOKKP.artifact = null; await viewKps(); }
      } catch(e) { toast('删除失败：' + e.message); }
    };
  } catch(e) { toast('无法读取题目：' + e.message); }
}
function textbookBatchChoose(){
  const chapters = PV.chapters || [];
  if (!chapters.length) return toast('请先选择有章节的教材');
  modal(`<h2>批量预习</h2>
    <p>选择章节。已有完整产物会复用，未完成部分继续整理。</p>
    <div style="max-height:45vh;overflow:auto">${chapters.map(c =>
      `<label style="display:block;padding:4px"><input type="checkbox" class="tb-batch-ch" value="${Number(c.no)}" checked> 第${Number(c.no)}章 ${esc(c.name || '')}</label>`).join('')}</div>
    <p><button class="ghost" onclick="document.querySelectorAll('.tb-batch-ch').forEach(x=>x.checked=true)">全选</button>
    <button class="ghost" onclick="document.querySelectorAll('.tb-batch-ch').forEach(x=>x.checked=false)">全不选</button></p>
    <button class="act" onclick="textbookBatchPlan()">估算并继续</button>
    <button class="ghost" onclick="textbookBatchDelete('preview')">删除所选产物</button>
    <button class="ghost" onclick="closeModal()">取消</button>`);
}
function textbookBatchSelection(){
  return Array.from(document.querySelectorAll('.tb-batch-ch:checked')).map(x => Number(x.value));
}
function textbookBatchDelete(mode){
  const chapters = textbookBatchSelection(), docId = mode === 'preview' ? PV.docId : BOOKKP.docId;
  if (!chapters.length) return toast('请先选择章节');
  if (typeof batchDeleteTextbookArtifacts !== 'function') return toast('删除功能暂不可用');
  closeModal();
  batchDeleteTextbookArtifacts(mode, docId, chapters);
}
async function textbookBatchPlan(){
  const chapters = textbookBatchSelection(), docId = PV.docId;
  if (!chapters.length) return toast('请先选择章节');
  try {
    const plan = await api('/api/textbook-batch/plan', {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({mode:'preview', doc_id:docId, chapters})});
    if (!plan || !plan.ok || !plan.token) throw new Error((plan && plan.error) || '估算未完成');
    let calls = 0, cost = 0;
    for (const {estimate} of plan.items){
      if (estimate.skip_would_happen) continue;
      calls += Number(estimate.calls || 0);
      cost += Number(estimate.cost_cny_max || 0);
    }
    const estimateText = plan.items.some(item=>item.estimate?.uses_relay)
      ? '费用按中转站实际用量结算' : '预估 ¥'+cost.toFixed(4)+'，费用按实际用量结算';
    const msg = `共 ${chapters.length} 章，预计调用 ${calls} 次，${estimateText}。已有完整结果会复用。`;
    closeModal();
    if (!await confirmBox('确认批量处理？', msg)) return;
    const started = await api('/api/textbook-batch/start', {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({token:plan.token, confirmed:true})});
    if (!started || !started.started) throw new Error((started && started.error) || '任务未启动');
    toast('批量任务已开始'); textbookBatchWatch(true);
  } catch(e){ toast('批量任务未启动：' + e.message); }
}
async function textbookBatchWatch(watching=false){
  if (textbookBatchTimer) return;
  const subject = PV.subject;
  try {
    const s = await api('/api/textbook-batch/progress');
    if (!pvCurrent(subject) || (!s.active && !watching)) return;
    const current = s.mode === 'preview' && Number(s.doc_id) === PV.docId;
    if (current && !s.active){
      // 保留所在章节，刷新后再放回本次处理回执。
      for (const item of s.items || []) delete PV.arts[pvKeyOf(item.chapter)];
      PV.prog = null;
      await pvLoadChapters();
      if (!pvCurrent(subject, Number(s.doc_id))) return;
    }
    const el = current && document.querySelector('#textbook-batch-progress-preview');
    if (el && s.total){
      const failures = (s.items || []).filter(x => x.status === 'failed');
      el.innerHTML = `<div class="small" style="padding:10px">${s.active ? '批量处理中' : '批量处理结束'}：${s.done}/${s.total} 章${s.active ? ' · 当前第' + s.chapter + '章' : ''}${failures.length ? ' · 失败 ' + failures.length + ' 章：' + failures.map(x => '第' + x.chapter + '章 ' + esc(x.error)).join('；') : ''}</div>`;
    }
    if (s.active) textbookBatchTimer = setTimeout(() => { textbookBatchTimer = null; textbookBatchWatch(true); }, 1500);
  } catch(e){ /* 页面关闭时无需提示 */ }
}

function pvText(s){
  return mdToHtml(String(s == null ? '' : s));
}
function pvList(v, fmt){
  if (v == null || v === '') return '';
  const arr = Array.isArray(v) ? v : [v];
  return arr.map(x => (typeof x === 'string') ? pvText(x) : (fmt ? fmt(x) : pvText(x)))
    .filter(x => x !== '').join('');
}
function pvPageLabel(ch){
  if (!ch) return '';
  if (ch.page_label) return ch.page_label;
  const a = ch.page_start, b = ch.page_end;
  if (a && b && a !== b) return 'p.' + a + '–p.' + b;
  if (a) return 'p.' + a;
  return '';
}
function pvChapKey(ch){ return 'ch' + (ch && ch.no || 0); }

function pvCurrent(subject, doc=PV.docId){
  return CURRENT === 'preview' && SUBJ.cur === subject && subject === PV.subject && doc === PV.docId;
}

// 生成任务的 error 描述任务结果。HTTP 请求本身仍然成功，须保留失败状态和重试信息。
async function pvReadProgress(){
  const response = await fetch('/api/preview/progress', {cache:'no-store'});
  if (!response.ok) throw new Error('HTTP ' + response.status);
  const data = await response.json();
  if (!data || data.kind !== 'preview') throw new Error('预习状态不可用');
  if (data.status === 'skipped') return {...data, status:'done', percent:100, note:'已复用上次预习'};
  return data;
}

async function viewPreview(){
  if (PV.subject !== SUBJ.cur){
    Object.assign(PV, {docId:0, title:'', chapters:[], sel:{ch:0, sec:null}, open:{}, busy:{}, mobile:false});
  }
  const subject = PV.subject = SUBJ.cur;
  PV.prog = null;
  PV.arts = {};
  clearTimeout(textbookBatchTimer); textbookBatchTimer = null;
  const box = $('#view');
  if (!box) return;
  if (PV.timer){ clearInterval(PV.timer); PV.timer = null; }
  box.innerHTML = `<div class="pv-top"><div><h2>📖 预习</h2>
      <div class="pdesc">选择章节，查看预习重点与自测题。</div></div></div>
    <div class="empty" id="pv-loading">正在读取教材与章节…</div>`;
  PV.loading = true;
  await pvLoadOptions();
  if (!pvCurrent(subject)) return;
  textbookBatchWatch();
  PV.loading = false;
  // 窗口尺寸变化时重渲染一次，保证窄屏单栏/宽屏两栏切换正确（用 matchMedia，
  // 它比 resize 事件更可靠：headless 截图工具可能在页面加载后才改视口）
  if (!PV._mq){
    PV._mq = window.matchMedia('(max-width: 900px)');
    PV._mqH = () => { if (document.querySelector('.pv-wrap')) pvRender(); };
    if (PV._mq.addEventListener) PV._mq.addEventListener('change', PV._mqH);
    else if (PV._mq.addListener) PV._mq.addListener(PV._mqH);
  }
  // 若后台已经有预习任务在跑（例如刚刷新页面），把进度条接回来
  try {
    const p = await pvReadProgress();
    if (p.active && pvCurrent(subject, Number(p.doc_id))){
      PV.prog = p;
      pvWatchProgress();
    }
  } catch(e){ /* 进度接口不可用不影响页面 */ }
}

async function pvLoadOptions(){
  const subject = PV.subject;
  try {
    const d = await api('/api/preview/options');
    if (!pvCurrent(subject)) return;
    PV.enabled = d.enabled || {enabled:false, hint:'', switch:'PREVIEW_ENABLED'};
    PV.docs = d.textbooks || [];
    if (!PV.docs.length){ pvRenderNoTextbook(); return; }
    if (!PV.docs.some(t => t.doc_id === PV.docId)){
      const withPv = PV.docs.find(t => t.has_preview);
      PV.docId = (withPv || PV.docs[0]).doc_id;
    }
    await pvLoadChapters();
  } catch(e){
    if (!pvCurrent(subject)) return;
    $('#view').innerHTML = `<div class="pv-top"><div><h2>📖 预习</h2></div></div>
      <div class="empty">读不到预习数据：${esc(e.message)}<br>
      <button class="ghost" onclick="viewPreview()">刷新</button></div>`;
  }
}

function pvRenderNoTextbook(){
  $('#view').innerHTML = `<div class="pv-top"><div><h2>📖 预习</h2>
      <div class="pdesc">选择章节，查看预习重点与自测题。</div></div></div>
    <div class="empty">还没有教材入库，所以没有可预习的章节。<br>
      <button class="act" onclick="go('docs')">导入教材</button></div>`;
}

async function pvLoadChapters(){
  const subject = PV.subject, doc = PV.docId;
  try {
    const d = await api('/api/preview/chapters?doc_id=' + encodeURIComponent(doc));
    if (!pvCurrent(subject, doc)) return;
    if (d.ok === false){
      PV.chapters = [];
      PV.err = d.error || '这份教材未见章节结构（可能是扫描版或还没做完章级切块）。';
      pvRender();
      return;
    }
    PV.err = '';
    PV.title = d.title || (PV.docs.find(t => t.doc_id === PV.docId) || {}).title || '';
    PV.chapters = d.chapters || [];
    if (d.enabled) PV.enabled = d.enabled;
    const ready = c => c?.preview?.exists && c.preview.status !== 'failed';
    let selected = PV.chapters.find(c => c.no === PV.sel.ch);
    if (!selected){
      selected = PV.chapters.find(ready) || PV.chapters[0];
      PV.sel = {ch:selected?.no || 0, sec:null};
    }
    if (selected?.preview?.exists) PV.open[selected.no] ??= true;
    // 未选中的已展开章也不能保持“正在读取”或展示失效内容。
    const opened = PV.chapters.filter(c => ready(c) && (PV.open[c.no] || c === selected));
    await Promise.all(opened.map(c => pvEnsureArt(c.no)));
    if (!pvCurrent(subject, doc)) return;
    if (PV.sel.sec != null && !PV.arts[pvKeyOf(PV.sel.ch)]?.sections?.[PV.sel.sec]) PV.sel.sec = null;
    pvRender();
  } catch(e){
    if (!pvCurrent(subject, doc)) return;
    PV.chapters = []; PV.err = '读不到章节：' + e.message;
    pvRender();
  }
}

function pvKeyOf(chNo){ return String(PV.docId) + ':' + String(chNo); }

// 章级状态徽标
function pvBadge(ch){
  const p = ch.preview || {};
  const running = PV.prog && PV.prog.active &&
    Number(PV.prog.doc_id) === Number(PV.docId) &&
    Number(String(PV.prog.chapter || '').match(/\d+/)?.[0]) === Number(ch.no);
  if (running) return {cls:'run', text:'⏳ 生成中'};
  if (p.status === 'failed') return {cls:'bad', text:'✗ 失败'};
  if (p.exists) return {cls:'ok', text:'✓ 已预习' + (p.n_subsections ? ' · ' + p.n_subsections + ' 小节' : '')};
  return {cls:'', text:'未预习'};
}

function pvRender(){
  if (!pvCurrent(PV.subject)) return;
  const box = $('#view');
  if (!box) return;
  const chs = PV.chapters || [];
  const cur = chs.find(c => c.no === PV.sel.ch) || null;
  const art = PV.arts[pvKeyOf(PV.sel.ch)];
  const banner = (PV.enabled && PV.enabled.enabled === false) ? `
    <div class="pv-banner">
      <div><b>预习功能当前已关闭</b></div>
    </div>` : '';
  const sel = PV.docs.length > 1
    ? `<select id="pv-doc">${PV.docs.map(t => `<option value="${t.doc_id}"${t.doc_id === PV.docId ? ' selected' : ''}>${esc(t.title)}（${t.n_chapters || 0} 章）</option>`).join('')}</select>`
    : `<span class="pv-docname">📚 ${esc(PV.title || (PV.docs[0] || {}).title || '')}</span>`;
  const narrow = PV._mq ? PV._mq.matches : (window.innerWidth <= 900);
  const wrapCls = 'pv-wrap' + (narrow ? (PV.mobile ? ' pv-mob-hide-side' : ' pv-mob-hide-main') : '');
  box.innerHTML = `
    <div class="pv-top">
      <div><h2>📖 预习</h2>
        <div class="pdesc">选择章节，查看预习重点与自测题。</div></div>
      <div class="pv-tools">${sel}
        <button class="ghost" onclick="textbookBatchChoose()">批量预习</button>
        <button class="ghost" onclick="chapterQuestionsManage('preview')">管理本章题目</button>
        <button class="ghost" onclick="pvReload()" title="重新读取章节与产物状态">刷新</button></div>
    </div>
    ${banner}
    <div id="pv-progress"></div>
    <div id="textbook-batch-progress-preview"></div>
    ${PV.err ? `<div class="empty">${esc(PV.err)}<br>
      <span class="small">请先在「资料」页重新导入教材。</span></div>` : ''}
    ${(!PV.err && !chs.length) ? '<div class="empty">这份教材没有列出任何章。</div>' : ''}
    ${chs.length ? `<div class="${wrapCls}">
      <aside class="pv-side">
        <div class="pv-side-h"><b>章节目录</b><span class="muted">${chs.length} 章</span></div>
        <div class="pv-chaps">${chs.map(c => pvChapHtml(c)).join('')}</div>
      </aside>
      <div class="pv-main">${pvViewerHtml(cur, art)}</div>
    </div>` : ''}`;
  pvBind();
  if (PV.prog) renderProgress(PV.prog, '#pv-progress');
}

function pvChapHtml(ch){
  const open = !!PV.open[ch.no];
  const b = pvBadge(ch);
  const p = ch.preview || {};
  const book = ch.textbook_summary || {};
  const selCls = (ch.no === PV.sel.ch) ? ' on' : '';
  let body = '';
  if (open){
    if (p.status === 'failed'){
      body = `<div class="pv-hint" style="color:var(--bad)">上一轮生成失败：${esc(p.error || '模型调用或输出解析失败')}
        <br><span class="small muted">点「重新预习」可再次估算并重试。</span></div>`;
    } else if (p.exists){
      const art = PV.arts[pvKeyOf(ch.no)];
      if (!art) body = '<div class="pv-hint">正在读取小节…</div>';
      else if (art.ok === false) body = `<div class="pv-hint">读不到这一章的预习产物：${esc(art.error || '')}</div>`;
      else {
        body = `<div class="pv-secs">
          <button class="pv-sec${PV.sel.ch === ch.no && PV.sel.sec === null ? ' on' : ''}"
            data-pvact="overview" data-ch="${ch.no}">章概览 · ${art.sections.length} 小节</button>
          ${art.sections.map((s, i) => `<button class="pv-sec${PV.sel.ch === ch.no && PV.sel.sec === i ? ' on' : ''}"
            data-pvact="sec" data-ch="${ch.no}" data-i="${i}">
            <span class="pv-sec-no">${esc(s.no || (i + 1))}</span>
            <span class="pv-sec-name">${esc(s.title || ('第' + (i + 1) + '小节'))}</span>
            <span class="pv-sec-pg">${esc(s.page_label || '')}</span></button>`).join('')}
        </div>`;
      }
    } else {
      body = `<div class="pv-hint">还没预习。点右侧「预习本章」生成（先看费用预估再确认）。</div>`;
    }
  }
  return `<div class="pv-chap${selCls}" data-ch="${ch.no}">
    <div class="pv-chap-head" data-pvact="toggle" data-ch="${ch.no}">
      <span class="pv-caret">${open ? '▾' : '▸'}</span>
      <span class="pv-ch-title">第${ch.no}章 ${esc(ch.name || '')}</span>
      <span class="pv-ch-meta">${esc(pvPageLabel(ch))}${ch.n_sections ? ' · ' + ch.n_sections + ' 小节' : ''}</span>
      <span class="pv-badge ${b.cls}">${b.text}</span>
      <span class="pv-ch-act">
        ${book.exists ? `<button class="ghost" data-pvact="book" data-ch="${ch.no}">查看教材总结</button>` : ''}
        ${p.status === 'failed'
          ? `<button class="act" data-pvact="regen" data-ch="${ch.no}">重新预习（上次失败）</button>`
          : (p.exists
              ? `<button class="ghost" data-pvact="view" data-ch="${ch.no}">查看预习</button>
                 <button class="ghost" data-pvact="regen" data-ch="${ch.no}">重新预习</button>`
              : `<button class="act" data-pvact="gen" data-ch="${ch.no}"
                   ${PV.busy[ch.no] || (PV.prog && PV.prog.active) ? 'disabled' : ''}>
                   ${PV.busy[ch.no] ? '估算中…' : '预习本章'}</button>`)}
      </span>
    </div>
    ${open ? `<div class="pv-ch-body">${body}</div>` : ''}
  </div>`;
}

// 产物归一：兼容后端 v2（artifact:{meta,chapter,summary,subsections,terms,sources}）
// 与旧版/其它字段名；前端只看归一后的 {overview, sections, terms, legacy, warnings}。
function pvNormArtifact(raw){
  const env = (raw && (raw.artifact || raw.preview)) ? (raw.artifact || raw.preview) : (raw || {});
  const r = (env && typeof env === 'object') ? env : {};
  const meta = (r.meta && typeof r.meta === 'object') ? r.meta : {};
  const sm = (r.summary && typeof r.summary === 'object') ? r.summary : {};
  const chInfo = (r.chapter && typeof r.chapter === 'object') ? r.chapter : {};
  const str = v => (v == null) ? '' : String(v);
  const list = v => {
    if (v == null || v === '') return [];
    return (Array.isArray(v) ? v : [v]).map(x => {
      if (typeof x === 'string') return x;
      if (x && typeof x === 'object') return str(x.text || x.name || x.title || x.point || x.desc || '');
      return str(x);
    }).filter(Boolean);
  };
  const coreOf = v => (Array.isArray(v) ? v : []).map(x => {
    if (typeof x === 'string') return {term: '', desc: x};
    return {term: str(x.name || x.term || ''),
            desc: str(x.explain || x.desc || x.text || x.detail || '')};
  }).filter(x => x.term || x.desc);
  const scOf = v => (Array.isArray(v) ? v : []).map(x => {
    if (typeof x === 'string') return {q: x, a: ''};
    return {q: str(x.q || x.question || x.text || ''),
            a: str(x.a || x.answer || x.explain || '')};
  }).filter(x => x.q || x.a);
  // 章节页段和原文块页段可以不同。一块可能跨两页，不能把整节首尾页套在每个出处上。
  const sourcePages = new Map();
  for (const src of Array.isArray(r.sources) ? r.sources : []){
    if (!src?.chunk_id) continue;
    const key = String(src.chunk_id);
    if (!sourcePages.has(key)) sourcePages.set(key, new Set());
    for (const page of Array.isArray(src.pages) && src.pages.length ? src.pages : [src.page]){
      const n = Number(page);
      if (Number.isSafeInteger(n) && n > 0) sourcePages.get(key).add(n);
    }
  }
  const sourcePage = (id, fallback) => {
    const nums = Array.from(sourcePages.get(String(id)) || []).sort((a,b)=>a-b);
    if (!nums.length) return fallback;
    if (nums.length > 1 && nums.at(-1) - nums[0] + 1 === nums.length) return nums[0] + '–' + nums.at(-1);
    return nums.join('、');
  };
  const secs = (Array.isArray(r.subsections) ? r.subsections
    : (Array.isArray(r.sections) ? r.sections
    : (Array.isArray(sm.sections) ? sm.sections : []))).map((s, i) => {
    const pages = Array.isArray(s.pages) ? s.pages : [];
    const pgLabel = str(s.page_label) || (pages.length
      ? (pages.length > 1 ? 'p.' + pages[0] + '–p.' + pages[pages.length - 1]
                          : 'p.' + pages[0]) : '');
    const ids = Array.isArray(s.chunk_ids) ? s.chunk_ids
      : (Array.isArray(s.material_block_ids) ? s.material_block_ids : []);
    const sources = (Array.isArray(s.sources) && s.sources.length)
      ? s.sources.filter(Boolean).flatMap(x => {
          const chunks = x.chunk_ids || x.blocks || (x.chunk_id ? [x.chunk_id] : []);
          if (!Array.isArray(chunks) || !chunks.length) return [x];
          return chunks.map(id => ({page:sourcePage(id, x.page || x.page_no || ''), chunk_ids:[id]}));
        })
      : ids.map(id => ({page:sourcePage(id, pages.length === 1 ? pages[0] : ''), chunk_ids:[id]}));
    return {
      no: s.no || (i + 1),
      title: str(s.title || s.name || ('第' + (i + 1) + '小节')),
      page_label: pgLabel,
      why: str(s.why || s.why_text || s.position || ''),
      core: coreOf(s.core || s.concepts || s.key_terms || []),
      pitfalls: list(s.pitfalls || s.common_mistakes || []),
      self_check: scOf(s.self_check || s.questions || []),
      sources,
    };
  });
  const warnings = Array.isArray(raw && raw.warnings) ? raw.warnings
    : (Array.isArray(meta.warnings) ? meta.warnings : []);
  return {
    ok: true, sections: secs,
    legacy: !!(raw && raw.legacy),
    warnings,
    meta, chapter: chInfo,
    overview: {
      summary: str(sm.overview || sm.summary
        || (typeof r.overview === 'string' ? r.overview : '')),
      study_order: list(sm.study_order || sm.order),
      difficulties: list(sm.difficulties),
      prerequisites: list(sm.prerequisites),
    },
  };
}

async function pvEnsureArt(chNo){
  const key = pvKeyOf(chNo), cache = PV.arts;
  if (cache[key]) return cache[key];
  try {
    const d = await api('/api/preview/doc?doc_id=' + encodeURIComponent(PV.docId) +
                        '&chapter=' + encodeURIComponent(chNo));
    cache[key] = (d && d.ok === false) ? {ok:false, error:d.error || '读不到产物'} : pvNormArtifact(d, chNo);
  } catch(e){
    cache[key] = {ok:false, error:e.message};
  }
  return cache[key];
}

function pvViewerHtml(ch, art){
  if (!ch) return '<div class="empty">从左侧选一章开始。</div>';
  const p = ch.preview || {};
  const secIdx = (PV.sel.ch === ch.no) ? PV.sel.sec : null;
  const crumb = `<div class="pv-crumb">
    <button class="ghost pv-back" data-pvact="back">← 返回章节</button>
    <span class="muted">${esc(PV.title || '')}</span> ›
    <b>第${ch.no}章 ${esc(ch.name || '')}</b>
    ${secIdx != null && art?.sections?.[secIdx] ? ` › ${esc(art.sections[secIdx].title)}` : ''}
    <span class="pv-crumb-pg">${esc(pvPageLabel(ch))}</span></div>`;
  if (p.status === 'failed'){
    return crumb + `<div class="empty pv-empty">本章预习未完成。<br>${esc(p.error || '请重新预习。')}</div>`;
  }
  if (!p.exists){
    return crumb + `<div class="empty pv-empty">这一章还没预习。<br>
      <span class="small">点左侧「预习本章」：先看费用预估，确认后由外接大模型生成；生成完这里按小节显示。</span></div>`;
  }
  if (!art) return crumb + '<div class="empty">正在读取这一章的预习产物…</div>';
  if (art.ok === false) return crumb + `<div class="empty">读不到这一章产物：${esc(art.error || '')}</div>`;
  const ov = art.overview || {};
  const warnHtml = (art.legacy || (art.warnings || []).length)
    ? `<div class="pv-banner"><div><b>⚠ ${art.legacy ? '旧版产物（只读显示）' : '产物提示'}</b>
        <div class="pv-banner-hint">${(art.warnings || []).slice(0, 3).map(w => esc(w)).join('<br>')
          || '这一章是旧版产物；重新预习后会升级为 v2 按小节产物。'}</div></div></div>`
    : '';
  const ovHtml = `
    <div class="pv-card">
      <h3>第${ch.no}章 章概览</h3>
      ${ov.summary ? `<div class="pv-text">${pvText(ov.summary)}</div>` : '<div class="muted small">（这一章没有单独的章概览，直接看小节即可。）</div>'}
      ${ov.study_order.length ? `<div class="pv-sub"><b>学习顺序</b><ol>${ov.study_order.map(x => `<li>${pvText(x)}</li>`).join('')}</ol></div>` : ''}
      <details class="pv-sub"><summary>查看难点与前置知识</summary><div class="pv-cols">
        ${ov.difficulties.length ? `<div><b>难点</b><ul>${ov.difficulties.map(x => `<li>${pvText(x)}</li>`).join('')}</ul></div>` : ''}
        ${ov.prerequisites.length ? `<div><b>前置知识</b><ul>${ov.prerequisites.map(x => `<li>${pvText(x)}</li>`).join('')}</ul></div>` : ''}
      </div></details>
      ${art.sections.length ? `<div class="row" style="margin-top:10px">
        <button class="act" data-pvact="sec" data-ch="${ch.no}" data-i="0">从第一节开始</button>
      </div>` : ''}
    </div>`;
  if (secIdx == null) return crumb + warnHtml + ovHtml;
  const s = art.sections[secIdx];
  if (!s) return crumb + ovHtml;
  const coreHtml = s.core.length ? `
    <div class="pv-card"><h3>核心概念</h3>
      <div class="pv-core">${s.core.map(x => `<div class="pv-core-row">
        ${x.term ? `<b>${mdInline(x.term)}</b>` : ''}<div>${pvText(x.desc)}</div></div>`).join('')}</div>
    </div>` : '';
  const pitHtml = s.pitfalls.length ? `
    <details class="pv-card"><summary>容易混淆的地方</summary>
      <ul class="pv-pit">${s.pitfalls.map(x => `<li>${pvText(x)}</li>`).join('')}</ul>
    </details>` : '';
  const scHtml = s.self_check.length ? `
    <details class="pv-card"><summary>试着回忆</summary>
      ${s.self_check.map(x => `<details class="pv-qa"><summary>${mdInline(x.q)}</summary>
        <div class="pv-ans">${pvText(x.a || '（本题没有给答案）')}</div></details>`).join('')}
    </details>` : '';
  const srcs = [];
  (s.sources || []).forEach(x => {
    const page = (typeof x === 'object') ? (x.page || x.page_no || '') : x;
    const ids = (typeof x === 'object') ? (x.chunk_ids || x.blocks || []) : [];
    if (ids && ids.length){
      ids.forEach(id => srcs.push(`<a class="pv-chip" href="#" onclick="openChunk(${Number(id)});return false">p.${esc(page || '?')} · 块 ${Number(id)}</a>`));
    } else if (page){
      srcs.push(`<span class="pv-chip">p.${esc(page)}</span>`);
    }
  });
  return crumb + warnHtml + `
    <div class="pv-card pv-sec-head">
      <h3>${mdInline(s.title)}</h3>
      <div class="pv-sec-meta">${esc(s.page_label || '')}
        <span class="muted">· 小节 ${secIdx + 1} / ${art.sections.length}</span></div>
      ${s.why ? `<div class="pv-why"><b>这一小节要解决什么</b><div>${pvText(s.why)}</div></div>` : ''}
    </div>` + coreHtml + pitHtml + scHtml +
    (srcs.length ? `<details class="pv-card"><summary>查看出处</summary><div class="pv-srcs">${srcs.join('')}</div></details>` : '');
}

function pvBind(){
  const root = $('#view');
  if (!root) return;
  const sel = $('#pv-doc');
  if (sel) sel.onchange = async () => {
    PV.docId = parseInt(sel.value, 10) || 0; PV.prog = null;
    PV.chapters = []; PV.sel = {ch:0, sec:null}; PV.arts = {}; PV.open = {};
    await pvLoadChapters();
  };
  root.onclick = async (e) => {
    const el = e.target.closest('[data-pvact]');
    if (!el) return;
    const act = el.getAttribute('data-pvact');
    const chNo = parseInt(el.getAttribute('data-ch') || '0', 10);
    const ch = PV.chapters.find(c => c.no === chNo);
    if (act === 'toggle'){
      if (!ch) return;
      PV.open[chNo] = !PV.open[chNo];
      if (ch.no !== PV.sel.ch){ PV.sel = {ch:ch.no, sec:null}; }
      if (PV.open[chNo] && ch.preview?.exists && ch.preview.status !== 'failed' && !PV.arts[pvKeyOf(chNo)]){
        await pvEnsureArt(chNo);
        const art = PV.arts[pvKeyOf(chNo)];
      }
      pvRender();
    } else if (act === 'view'){
      if (!ch) return;
      PV.open[chNo] = true;
      if (!PV.arts[pvKeyOf(chNo)]) await pvEnsureArt(chNo);
      const art = PV.arts[pvKeyOf(chNo)];
      PV.sel = {ch:chNo, sec:null};
      PV.mobile = true;
      pvRender();
    } else if (act === 'overview'){
      PV.sel = {ch:chNo, sec:null};
      PV.open[chNo] = true;
      if (!PV.arts[pvKeyOf(chNo)]) await pvEnsureArt(chNo);
      PV.mobile = true;
      pvRender();
    } else if (act === 'sec'){
      const i = parseInt(el.getAttribute('data-i') || '0', 10);
      PV.sel = {ch:chNo, sec:i};
      PV.open[chNo] = true;
      PV.mobile = true;
      if (!PV.arts[pvKeyOf(chNo)]) await pvEnsureArt(chNo);
      pvRender();
    } else if (act === 'back'){
      PV.mobile = false;
      pvRender();
    } else if (act === 'gen'){
      await pvStart(chNo, false);
    } else if (act === 'book'){
      openTextbookReview(PV.docId, chNo);
    } else if (act === 'regen'){
      await pvStart(chNo, true);
    }
  };
}

// 生成：先 estimate（dry-run，0 调用 0 写盘）→ 确认框（先看钱）→ 启动 → 轮询进度
async function pvStart(chNo, force){
  if (PV.busy[chNo]) return;
  PV.busy[chNo] = true;
  pvRender();
  try {
    const est = await api('/api/preview/estimate?doc_id=' + encodeURIComponent(PV.docId) +
                          '&chapter=' + encodeURIComponent(chNo));
    if (est.ok === false){
      toast('估算失败：' + (est.error || '未知原因'));
      return;
    }
    const reusePreview = !force && !!est.skip_would_happen;
    const calls = reusePreview ? 0 : Number(est.calls ?? est.est_calls ?? 1);
    const cost = reusePreview ? 0 : Number(est.cost_cny_max != null ? est.cost_cny_max : (est.est_cost_cny || 0));
    const pages = Number(est.n_pages || est.pages || 0);
    const costTxt = reusePreview ? '¥0（复用已有预习）' : est.uses_relay ? '按中转站实际用量结算' : (cost > 0 ? ('约 ¥' + cost.toFixed(4)) : '无法估算（按实际计）');
    const lines = [
      '预计 ' + calls + ' 次调用｜成本上界 ' + costTxt + '｜章 ' + (pages ? (pages + ' 页') : '若干页'),
      '模型：' + (est.model || '默认配置') + (est.page_label ? '｜' + est.page_label : ''),
      force ? '重新预习会先备份原结果。生成失败时保留上一份可阅读的预习。' : '',
      reusePreview ? '产物与材料都没变，后端可能直接跳过（0 调用、0 花费）。' : '',
      '确认后才开始调用外接大模型。'
    ].filter(Boolean);
    const ok = await confirmBox(force ? '重新预习这一章？' : '现在预习这一章？', lines.join('\n'));
    if (!ok) return;
    const r = await api('/api/preview/start', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({doc_id: PV.docId, chapter: chNo, force: !!force})});
    if (!r.started){
      toast('没能开始：' + (r.error || '未知原因'));
      if (r.hint) toast(r.hint);
      return;
    }
    toast('已开始预习…');
    pvWatchProgress();
  } catch(e){
    toast('启动失败：' + e.message);
  } finally {
    PV.busy[chNo] = false;
    pvRender();
  }
}

function pvRetryFromProgress(){
  const p = (typeof PV !== 'undefined' && PV.prog) ? PV.prog : {};
  const m = String(p.chapter || '').match(/(\d+)/);
  if (!m || !pvCurrent(PV.subject, Number(p.doc_id))){ toast('没有可重试的章节'); return; }
  const ch = parseInt(m[1], 10);
  if (ch) pvStart(ch, true);
}

function pvWatchProgress(){
  if (PV.timer) return;
  const subject = PV.subject;
  let busy = false, failures = 0;
  const stop = () => { clearInterval(timer); if (PV.timer === timer) PV.timer = null; };
  const tick = async () => {
    if (!pvCurrent(subject) || !document.querySelector('.pv-wrap')){ stop(); return; }
    if (busy) return;
    busy = true;
    try {
      const p = await pvReadProgress();
      if (PV.timer !== timer || !pvCurrent(subject)) return;
      failures = 0;
      const current = Number(p.doc_id) === PV.docId;
      if (current) PV.prog = p;
      if (!p.active){
        stop();
        if (!current) return;
        const ch = Number(String(p.chapter || '').match(/\d+/)?.[0]);
        if (p.status === 'done') toast('预习完成：' + (p.chapter || ''));
        else if (p.status === 'failed') toast('预习未完成：' + (p.error || '未知原因'));
        if (ch && PV.chapters.some(c => c.no === ch)){
          PV.sel = {ch, sec:null};
          PV.open[ch] = true;
          delete PV.arts[pvKeyOf(ch)];
        }
        await pvLoadChapters();
      } else if (current) {
        renderProgress(p, '#pv-progress');
        if (!document.querySelector('.pv-badge.run')) pvRender();
      }
    } catch(e){
      if (PV.timer !== timer || !pvCurrent(subject)) return;
      if (++failures < 3) return;
      stop();
      PV.prog = null;
      toast('暂时无法读取预习进度，请刷新查看结果。');
      await pvLoadChapters();
    } finally { busy = false; }
  };
  const timer = PV.timer = setInterval(tick, 800);
  tick();
}

async function pvReload(){
  PV.arts = {};
  await pvLoadOptions();
  toast('已刷新章节与产物状态');
}


