// Link only page references in the rendered reading view. Exported Markdown stays portable.
// A complete parenthetical citation followed by a change of clause does
// not set the source of every later bare page number in that sentence.
function coachCitationScope(before){
  const clean=before.replace(/[（(][^（）()\n]*?(?:教材|课本|原书|印刷页|课件|幻灯片|PPTX?|PDF|试卷|习题集|考试资料)[^（）()\n]*[）)](?=\s*(?:[—–，,：:]|--))/gi,' ');
  const split = /[。！？；;\n]/u;
  const text = clean.split(split).at(-1);
  return {text, detached:text!==before.split(split).at(-1)};
}
function coachTextbookPageMatches(text, before='', hasBookRef=false, slideContext=false, examContext=false){
  const page = /(?<tag>(?:教材|课本|原书)\s*(?:第|页(?:码)?)?|(?:印刷|纸质)页(?:码)?|书页(?:码)?|PDF\s*(?:物理页(?:码)?|页码|第|pp?\.?)?|pp?\.|第)\s*[:：]?\s*(?<start>\d{1,5})(?:\s*(?:[-–—−~～至到]|\bto\b)\s*(?:pp?\.\s*)?(?<end>\d{1,5}))?\s*(?<unit>页)?/gi;
  const source = /教材|课本|原书|课件|幻灯片|PPTX?|试卷|习题集|习题册|练习册|题册|题库|考试资料|参考答案/gi;
  const isBook = label=>/^(教材|课本|原书)$/.test(label);
  const matches = [];
  for(const m of text.matchAll(page)){
    const {tag,start,end,unit} = m.groups;
    const first = Number(start), last = Number(end || start);
    if(!first || last<first || last-first>=50 || (tag==='第' && !unit)) continue;
    if((/^p/i.test(tag) && !/^pdf/i.test(tag)) && /[A-Za-z0-9]/.test(text[m.index-1] || '')) continue;
    const clause = coachCitationScope(before+text.slice(0,m.index)).text;
    // A bare "第 N 页" in a lecture often returns to the slide after a book
    // citation. Do not turn it into a textbook link based on a distant noun.
    if (slideContext && tag==='第' && !/(?:教材|课本|原书)(?:中|的|中的)?\s*$/u.test(clause)) continue;
    const named = [...clause.matchAll(source)].at(-1)?.[0];
    const printed = /^(印刷|纸质|书页)/.test(tag);
    const direct = /^(教材|课本|原书)/.test(tag);
    const pdf = /^PDF/i.test(tag);
    // In exam analysis, unqualified PDF/printed numbers and "原书" most
    // often refer to the workbook. A section may cite BOTH books. Require
    // an explicit textbook in this clause, even with textbook refs nearby.
    if(examContext && !/^(教材|课本)/.test(tag)){
      const local=clause.split(/[，,]/u).at(-1);
      const owner=[...local.matchAll(source)].at(-1)?.[0];
      if(!/^(教材|课本)$/.test(owner || '')) continue;
    }
    const scoped = named ? isBook(named) : (printed || (hasBookRef && tag!=='第'));
    if(!direct && !scoped) continue;
    if(direct && !unit && !tag.includes('页')) continue;
    const numbering = pdf ? 'pdf' : /^pp?\.$/i.test(tag) || tag==='第' ? 'auto' : 'printed';
    const label = m[0].trimEnd();
    matches.push({at:m.index,label,start:first,end:last,numbering});
    if(!unit){
      const remainder = text.slice(m.index+label.length);
      const at=m.index+label.length;
      for(const entry of remainder.match(/^\s*(?:、\s*\d{1,5})+/)?.[0].matchAll(/、\s*(\d{1,5})/g) || []){
        const value=Number(entry[1]);
        if(value) matches.push({at:at+entry.index+entry[0].lastIndexOf(entry[1]),label:entry[1],start:value,end:value,numbering});
      }
    }
  }
  return matches;
}

function coachLessonText(section){
  const book = section.refs?.filter(ref=>ref.source==='book' || ref.source==='book_original') || [];
  const ranges = book.flatMap(ref=>{
    if (ref.source==='book_original' && Number.isInteger(ref.start) && Number.isInteger(ref.end))
      return [ref.start+':'+ref.end];
    // Plain book.start/end are chunk indices, never PDF page numbers.
    return Array.from(String(ref.label || '').matchAll(/p\.\s*(\d+)(?:\s*[-–—]\s*(\d+))?/gi),
      ([,start,end])=>start+':'+(end || start));
  });
  const slideContext=section.section_kind==='memory' ? ' data-slide-context data-summary-refs' :
    section.slide ? ' data-slide-context' : '';
  const examContext=section.section_kind==='exam' ? ' data-exam-context' : '';
  return `<div class="coach-text"${slideContext}${examContext}${book.length?` data-coach-book="${esc(ranges.join(','))}"`:''}>${coachMarkdown(section.body)}</div>`;
}

function coachTextbookPageConvention(sections){
  return sections.some(({body})=>/所有教材页码[^。\n]{0,20}(?:均为|统一用|均指)[^。\n]{0,30}PDF\s*(?:物理)?页码/i.test(body)) ? 'pdf' : '';
}

function coachLinkTextbookPages(host,chapter,convention=''){
  const docId = Number(/^([1-9]\d*):\d+$/.exec(chapter || '')?.[1]);
  if(!docId) return;
  for(const content of host.querySelectorAll('.coach-text')){
    const nodes = [];
    const walk = document.createTreeWalker(content,NodeFilter.SHOW_TEXT);
    while(walk.nextNode()) nodes.push(walk.currentNode);
    for(const node of nodes){
      if(node.parentElement.closest('a, button, pre, code, .katex, .katex-error')) continue;
      const block = node.parentElement.closest('p, li, th, td, h1, h2, h3, h4, h5, h6') || content;
      const preceding = document.createRange();
      preceding.setStart(block,0);
      preceding.setEnd(node,0);
      const citations = coachTextbookPageMatches(node.data,preceding.toString(),content.hasAttribute('data-coach-book'),
        content.hasAttribute('data-slide-context'),content.hasAttribute('data-exam-context'));
      if(!citations.length) continue;
      const children = [];
      let offset=0;
      for(const item of citations){
        const button=document.createElement('button');
        button.type='button';
        button.className='coach-book-page-link';
        button.textContent=item.label;
        button.setAttribute('aria-label','查看教材原页 '+item.label);
        const citation = item.numbering==='auto' && convention ? {...item,numbering:convention} : item;
        button.addEventListener('click',()=>coachTextbookPopup(button,docId,citation,content.dataset.coachBook || ''));
        children.push(node.data.slice(offset,item.at),button);
        offset=item.at+item.label.length;
      }
      node.replaceWith(...children,node.data.slice(offset));
    }
  }
}

function coachTextbookPageChoice(candidates,ranges){
  if(candidates.length===1) return candidates[0]; // checked against refs below
  if(candidates.length===2 && candidates[0].pages.length===candidates[1].pages.length &&
      candidates[0].pages.every((row,i)=>row.page===candidates[1].pages[i]?.page)) return candidates[0];
  const overlap = candidates.filter(candidate=>!coachBookConflict(candidate,ranges));
  return overlap.length===1 ? overlap[0] : null;
}

function coachBookConflict(candidate,ranges,summary=false){
  const spans=coachReferencedPageRanges(ranges);
  const headers=candidate.evidence==='page_headers';
  if(!spans.length) return headers?'unconfirmed':'';
  if(!candidate.pages.every(({page})=>spans.some(([lo,hi])=>lo<=page && page<=hi))) return 'conflict';
  // Memory sections cite the entire summary. Its other entries may be the
  // only reason a page occurs in the refs (e.g. neighbouring textbook topics).
  if(headers && summary && spans.reduce((total,[lo,hi])=>total+hi-lo+1,0)>candidate.pages.length)
    return 'summary';
  // A broad section citation alone does not verify a running header. Check
  // the individual source chunks, before adjacent ranges were merged for UI.
  if(headers && !candidate.pages.every(({page})=>ranges.split(',').some(range=>{
    if(!/^\d{1,5}:\d{1,5}$/.test(range)) return false;
    const [lo,hi]=range.split(':').map(Number);
    return lo>0 && hi-lo<=1 && lo<=page && page<=hi;
  }))) return 'unconfirmed';
  return '';
}

// Return only PDF page ranges explicitly recorded in this section's refs.
// A scanned textbook can lack PDF page labels. Never guess a fixed offset.
function coachReferencedPageRanges(ranges){
  const spans = String(ranges || '').split(',').filter(r=>/^\d{1,5}:\d{1,5}$/.test(r))
    .map(r=>r.split(':').map(Number)).filter(([a,b])=>a>0 && b>=a && b-a<50)
    .sort(([a],[b])=>a-b);
  const merged=[];
  for(const [a,b] of spans){
    const last=merged.at(-1);
    if(last && a<=last[1]+1 && b-last[0]<50) last[1]=Math.max(last[1],b);
    else merged.push([a,b]);
  }
  return merged;
}

async function coachTextbookPopup(button,docId,citation,ranges){
  const dialog = document.createElement('dialog');
  dialog.className='coach-textbook-dialog';
  dialog.setAttribute('aria-labelledby','coach-textbook-title');
  dialog.innerHTML=`<div class="coach-book-head">
    <div><h2 id="coach-textbook-title">教材原页</h2><p class="small muted" data-book-title></p></div>
    <button type="button" class="ghost" data-book-close>关闭</button>
  </div><div class="coach-book-toolbar" hidden>
    <button type="button" class="ghost" data-book-prev>‹ 上一页</button>
    <span data-book-page aria-live="polite"></span>
    <button type="button" class="ghost" data-book-next>下一页 ›</button>
  </div><div class="coach-book-body"><p role="status">正在查找教材原页…</p></div>`;
  (button.closest('.evpop') || document.body).append(dialog);
  const get = s=>$(s,dialog);
  const body = get('.coach-book-body'), prev=get('[data-book-prev]'), next=get('[data-book-next]');
  get('[data-book-close]').onclick=()=>dialog.close();
  dialog.addEventListener('close',()=>dialog.remove());
  dialog.addEventListener('keydown',event=>{ if(event.key==='Escape') event.stopPropagation(); });
  dialog.showModal();
  try{
    const subject=SUBJ.cur;
    const resolve=async (numbering,start=citation.start,end=citation.end)=>{
      const query=new URLSearchParams({subject,doc_id:docId,start,end,numbering});
      return {...await api('/api/study-coach/textbook-pages?'+query),numbering};
    };
    const spans=coachReferencedPageRanges(ranges);
    const sourceOptions=()=>spans.map(([start,end])=>({start,end,numbering:'ref'}));
    const target=citation.start===citation.end ? citation.start : citation.start+'–'+citation.end;
    let candidates, note='';
    try {
      candidates=citation.numbering==='auto'
        ? (await Promise.allSettled(['printed','pdf'].map(v=>resolve(v)))).flatMap(row=>row.status==='fulfilled'?[row.value]:[])
        : [await resolve(citation.numbering)];
    } catch(error){
      if(!dialog.open) return;
      if(citation.numbering!=='printed' || !spans.length ||
         !/没有印刷页码标签|无法在教材中唯一定位印刷页/.test(error.message)) throw error;
      note='印刷页 '+target+' 无法精确定位。以下为本段引用的 PDF 页，请核对页眉。';
      candidates=sourceOptions();
    }
    if(!dialog.open) return;
    if(!candidates.length) throw new Error('没有可定位的教材页。');
    let selected=note ? null : citation.numbering==='auto'
      ? coachTextbookPageChoice(candidates,ranges) : candidates[0];
    const warning=selected && coachBookConflict(selected,ranges,!!button.closest('[data-summary-refs]'));
    if(warning){
      const labels=selected.pages.map(p=>p.page).join('、');
      const named=selected.numbering==='printed'?'印刷页 '+target+' 对应 PDF 第 '+labels+' 页':'正文标注 PDF 第 '+target+' 页';
      if(warning==='conflict') note=named+'，与本段引用范围不一致。请选择原页核对。';
      else if(warning==='summary') note=named+'。这份清单只有整体引用，请核对该条结论的原页。';
      else note=named+'，本段缺少能印证该页眉的精确引用，请核对原页。';
      candidates=[selected,...sourceOptions()];
      selected=null;
    }
    const openPages=({title,pages,numbering,evidence})=>{
      get('[data-book-title]').textContent=note || title+(evidence==='page_headers'?' · 已对照入库页眉记录与引用范围':'');
      get('.coach-book-toolbar').hidden=false;
      const isPrinted=numbering==='printed';
      let current=0;
      function paint(index){
        current=index;
        const {label,page,url}=pages[index];
        const display=isPrinted?`印刷页 ${label} · PDF 第 ${page} 页`:`PDF 第 ${page} 页`;
        get('[data-book-page]').textContent=display;
        prev.hidden=next.hidden=pages.length===1;
        prev.disabled=index===0;
        next.disabled=index===pages.length-1;
        const status=document.createElement('p'), image=document.createElement('img');
        status.setAttribute('role','status');
        status.textContent='正在加载原页…';
        image.alt=title+' · '+display;
        image.decoding='async';
        image.hidden=true;
        image.onload=()=>{status.hidden=true;image.hidden=false;};
        image.onerror=()=>{status.textContent='教材原页暂时无法加载。';};
        body.replaceChildren(status,image);
        body.scrollTop=0;
        image.src=url;
      }
      prev.onclick=()=>paint(current-1);
      next.onclick=()=>paint(current+1);
      paint(0);
    };
    if(selected) return openPages(selected);
    body.replaceChildren(document.createElement('p'));
    body.firstChild.textContent=note || '这条引用没有标明页码口径，请选择要对照的页。';
    const options=document.createElement('div');
    options.className='coach-book-choices row';
    for(const candidate of candidates){
      const choose=document.createElement('button');
      choose.type='button';
      choose.className='ghost';
      if(candidate.numbering==='ref'){
        const {start,end}=candidate;
        choose.textContent='本段引用 · PDF 第 '+start+(end>start?'–'+end:'')+' 页';
        choose.onclick=async()=>{
          options.querySelectorAll('button').forEach(b=>b.disabled=true);
          try{
            const original=await resolve('pdf',start,end);
            if(dialog.open)openPages(original);
          }catch(error){
            if(dialog.open)body.firstChild.textContent=error.message;
            options.querySelectorAll('button').forEach(b=>b.disabled=false);
          }
        };
      }else{
        choose.textContent=candidate.numbering==='printed'?'按正文印刷页 '+target:'按正文 PDF 物理页 '+target;
        choose.onclick=()=>openPages(candidate);
      }
      options.append(choose);
    }
    body.append(options);
  }catch(error){
    if(dialog.open) get('[role=status]').textContent=error.message;
  }
}
