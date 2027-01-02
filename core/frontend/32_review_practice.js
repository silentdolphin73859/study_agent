function reviewPracticeMarkup(){
  return `<section class="card rvp-card" aria-labelledby="rvp-title" hidden>
    <h2 id="rvp-title">题库练习</h2>
    <p class="rvt-muted small" data-rvp-scope hidden></p>
    <div class="rvp-filters" hidden>
      <label>题型 <select data-rvp-type></select></label>
      <label hidden>考点 <select data-rvp-tag></select></label>
      <button type="button" class="ghost" data-rvp-again aria-pressed="false" hidden>只练需再练的题</button>
    </div>
    <div class="rvp-actions" data-rvp-session hidden>
      <small class="rvt-muted" data-rvp-progress role="status"></small>
      <button type="button" class="text-btn" data-rvp-clear>清除本轮暂存</button>
    </div>
    <p class="rvt-muted" data-rvp-status role="status"></p>
    <button type="button" class="ghost" data-rvp-retry hidden>重新读取</button>
    <div data-rvp-question></div>
    <div class="rvp-pages" aria-label="题目切换" hidden>
      <button type="button" class="ghost" data-rvp-prev>上一题</button>
      <button type="button" class="ghost" data-rvp-next>下一题</button>
    </div>
  </section>`;
}

// Isolated by subject and course. Never persist answer text, source content or temporary
// self-assessments to disk. A full reload ends the practice session.
const REVIEW_PRACTICE_SESSIONS = new Map();
function reviewPracticeSession(subject, course){
  const key = JSON.stringify([subject,course]);
  if (!REVIEW_PRACTICE_SESSIONS.has(key)){
    REVIEW_PRACTICE_SESSIONS.set(key,{type:'',tag:'',offset:0,token:'',again:false,drafts:new Map()});
  }
  return REVIEW_PRACTICE_SESSIONS.get(key);
}

function reviewPracticeChoices(item){
  const group = item.coach_group;
  const structured = Object.keys(item.option_pieces || {});
  const options = item.options || [];
  const groupOptions = group?.options || [];
  const matchesGroup = groupOptions.length === options.length && groupOptions.every((text,i)=>text===options[i]);
  const groupKeys = groupOptions.length ? questionBankTextOptionEntries(groupOptions,group.keys || []).map(row=>row.key) :
    (group?.keys || []).flatMap(key=>/^[A-Z]+$/.test(key) ? [...key] : [key]);
  const individual = structured.length || matchesGroup ? structured : questionBankTextOptionEntries(options).map(row=>row.key);
  return [...new Set([...groupKeys,...individual].filter(Boolean))];
}

function reviewPracticeScope(data){
  const {chapters=[],source_only=0} = data.practice_scope || {};
  const {labels=[],total=0} = data.exam_distribution;
  if (!total) return '';
  const tagged=labels.reduce((n,row)=>n+row.count,0);
  const parts=[];
  if (chapters.length) parts.push(chapters.join('、')+'（同章题目共用）');
  if (source_only) parts.push((chapters.length?'另含':'')+`本课件原题 ${source_only} 道`);
  parts.push(`已标考点 ${tagged}/${total} 题`);
  return parts.join(' · ');
}

function reviewPracticeBlanks(item,draft){
  // Number explicit plain-text gaps only. Do not alter formulae, rich pieces or
  // a legacy draft whose single string cannot safely be split into answers.
  if (item.practice_kind!=='blank' || item.pieces?.length || typeof item.stem!=='string' ||
      (typeof draft.value==='string' && draft.value)) return null;
  const text=item.stem, parts=text.split(/[_＿]{3,}/u);
  if (parts.length<3 || !parts.some(part=>part.trim())) return null;
  if (/(?:^|\n)[ \t]*[_＿]{3,}[ \t]*(?=\n|$)|\\[_＿]|[a-zA-Z0-9][_＿]{3,}[a-zA-Z0-9]/.test(text)) return null;
  if (/(?:^|\s)___[\p{L}\p{N}]+___(?=\s|$)/u.test(text)) return null;
  if (/[_＿]{2}|\x60|https?:\/\/|\]\(|<\/?[a-zA-Z]/i.test(parts.join(' '))) return null;
  const nonMath=text.replace(/\$\$[\s\S]*?\$\$|\$[^$\n]*\$|\\\([\s\S]*?\\\)|\\\[[\s\S]*?\\\]/g,'');
  if (nonMath.includes('$') || nonMath.split(/[_＿]{3,}/u).length!==parts.length) return null;
  return {count:parts.length-1,stem:parts.map((part,i)=>i?`【空 ${i}】${part}`:part).join('')};
}

function reviewPracticeFields(item, draft, keys, blanks){
  if (keys.length){
    const multi = !['single','judgment'].includes(item.practice_kind);
    const answered = Array.isArray(draft.value) ? draft.value : [];
    return `<fieldset class="rvp-choices"><legend>${multi ? '选择答案（可多选）' : '选择答案'}</legend><div>
      ${keys.map(key=>`<label><input type="${multi?'checkbox':'radio'}" name="rvp-answer" value="${esc(key)}"
        ${answered.includes(key)?'checked':''}><span>${esc(key)}</span></label>`).join('')}
    </div></fieldset>`;
  }
  if (blanks){
    const values=Array.isArray(draft.value)?draft.value:[];
    return `<div class="rvp-text" role="group" aria-label="按题干编号作答，共 ${blanks.count} 空"
        style="grid-template-columns:repeat(auto-fit,minmax(min(100%,220px),1fr));gap:10px 16px">
      ${Array.from({length:blanks.count},(_,i)=>`<label style="display:grid;grid-template-columns:auto minmax(0,1fr);gap:8px;align-items:center">
        <span class="rvt-muted">第 ${i+1} 空</span>
        <input type="text" data-rvp-blank="${i+1}" name="rvp-answer-${i+1}" maxlength="8000" autocomplete="off" value="${esc(values[i] || '')}">
      </label>`).join('')}
    </div>`;
  }
  const value = esc(typeof draft.value==='string' ? draft.value : '');
  return `<label class="rvp-text">你的答案
    ${item.practice_kind==='blank' ? `<input name="rvp-answer" type="text" maxlength="8000" autocomplete="off" value="${value}">` :
      `<textarea name="rvp-answer" rows="3" maxlength="8000">${value}</textarea>`}
  </label>`;
}

function mountReviewPractice(card, subject, current){
  const filters = $('.rvp-filters',card), typeSelect = $('[data-rvp-type]',card), tagSelect = $('[data-rvp-tag]',card);
  const questionHost = $('[data-rvp-question]',card), status = $('[data-rvp-status]',card);
  const pages = $('.rvp-pages',card), prev = $('[data-rvp-prev]',card), next = $('[data-rvp-next]',card);
  const retry = $('[data-rvp-retry]',card), again = $('[data-rvp-again]',card);
  const session = $('[data-rvp-session]',card), progress = $('[data-rvp-progress]',card);
  const clear = $('[data-rvp-clear]',card), scope = $('[data-rvp-scope]',card);
  let course='', request=0, state=null, tokens=[], position=0, moves=[], changed=0;
  const flagged = ()=>tokens.flatMap((key,i)=>state.drafts.get(key)?.mark==='retry'?[i]:[]);
  function paintProgress(){
    const drafts = [...state.drafts.values()], count = flagged().length;
    const answered = drafts.filter(d=>d.checked).length, correct = drafts.filter(d=>d.mark==='correct').length;
    const marked = drafts.filter(d=>d.mark==='retry').length;
    progress.textContent = `本课件已核对 ${answered} 题 · 答对 ${correct} · 需再练 ${marked}` +
      (changed ? ` · 已移除 ${changed} 道已更改或删除的题目暂存` : '') +
      '。切换页签会保留本轮进度，刷新或关闭页面后清空。';
    clear.hidden=!drafts.length && !state.again && !state.type && !state.tag && !state.offset;
    again.hidden=!marked && !state.again;
    again.disabled=!state.again && !count;
    again.textContent=state.again?'返回全部练习':`只看需再练 · ${count}`;
    again.setAttribute('aria-pressed',String(state.again));
  }

  function paintQuestion(item, typeLabel){
    const key = tokens[state.offset];
    const record = state.drafts.get(key) || {value:'',checked:false,mark:''};
    const draft = state.again ? (record.redo || {value:'',checked:false,mark:''}) : record;
    function save(){
      if (state.again) record.redo=draft;
      else delete record.redo;
      state.drafts.set(key,record);
      paintProgress();
    }
    const keys = item.practice_kind==='judgment' ? ['正确','错误'] : reviewPracticeChoices(item);
    const blanks = keys.length ? null : reviewPracticeBlanks(item,draft);
    const stem = blanks ? {...item,stem:blanks.stem} : item;
    const answer = questionBankAnswerMarkup(item);
    const tag = item.exam_tag?.status==='done' ? item.exam_tag.tag : '';
    const refTitle = answer?.label || '';
    questionHost.innerHTML = `<article class="rvp-question">
      <p class="rvp-metadata">${[typeLabel,item.chapter_name,tag].filter(Boolean).map(esc).join(' · ')}
        ${item.incomplete ? '<span class="badge warn">原题待核对</span>' : ''}</p>
      ${questionBankSourceAlert(item)}${questionBankPromptMarkup(stem)}${questionBankOptionMarkup(item)}
      <div class="rvp-response">${reviewPracticeFields(item,draft,keys,blanks)}</div>
      <div class="rvp-actions">
        <button type="button" class="act" data-rvp-check>${answer ? '核对答案' : '记录作答'}</button>
        <span class="rvt-muted" data-rvp-feedback role="status" tabindex="-1"></span>
      </div>
      ${answer ? `<div class="rvp-answer" data-rvp-answer hidden><h3 tabindex="-1">${esc(refTitle)}</h3>${answer.body}
        <div class="rvp-marks" role="group" aria-label="自评结果">
          <button type="button" class="ghost" data-rvp-mark="correct">答对了</button>
          <button type="button" class="ghost" data-rvp-mark="retry">需要再练</button>
        </div></div>` : ''}
      <p class="rvp-origins rvt-muted"><button type="button" class="text-btn" data-qb-source="${Number(item.doc_id)}">来源 · ${esc(item.title)}</button>
        ${(item.refs || []).map(ref=>`<button type="button" class="text-btn" data-qb-chunk="${Number(ref.chunk_id)}">${esc(ref.ref || '查看出处')}</button>`).join(' ')}
        ${coachSourceMarkup(item.coach_refs)}</p>
    </article>`;
    bindQuestionBankSources(questionHost);
    const response = $('.rvp-response',questionHost), check = $('[data-rvp-check]',questionHost);
    const feedback = $('[data-rvp-feedback]',questionHost), reference = $('[data-rvp-answer]',questionHost);
    const marks = [...questionHost.querySelectorAll('[data-rvp-mark]')];
    const fields = [...response.querySelectorAll('textarea,input[type="text"]')];
    function paintResponse(){
      const filled = fields.length ? fields.filter(input=>input.value.trim()).length : response.querySelectorAll('input:checked').length;
      check.disabled = !filled || draft.checked;
      feedback.textContent = draft.checked ?
        (answer ? ({correct:'已标记答对',retry:'已标记需要再练'})[draft.mark] || '请核对后自评' : '已记录作答 · 暂无可核对的答案') :
        [blanks ? `已填 ${filled}/${blanks.count} 空` : '',answer ? '' : '暂无可核对的答案'].filter(Boolean).join(' · ');
      if (reference) reference.hidden = !draft.checked;
      marks.forEach(mark=>mark.setAttribute('aria-pressed',String(mark.dataset.rvpMark===draft.mark)));
    }
    function updateDraft(){
      draft.value = blanks ? fields.map(input=>input.value) :
        fields.length ? fields[0].value : [...response.querySelectorAll('input:checked')].map(input=>input.value);
      draft.checked=false;
      draft.mark='';
      save();
      paintResponse();
    }
    response.addEventListener(fields.length ? 'input' : 'change',updateDraft);
    check.onclick=()=>{
      draft.checked=true;
      save();
      paintResponse();
      (reference ? $('h3',reference) : feedback).focus();
    };
    marks.forEach(mark=>mark.onclick=()=>{
      if (state.again){
        const result=mark.dataset.rvpMark;
        state.drafts.set(key,{value:draft.value,checked:true,mark:result});
        if (result==='correct'){
          const remaining=flagged();
          state.offset=remaining[Math.min(position,remaining.length-1)] ?? 0;
          void load(true);
        } else {
          draft.mark=result;
          paintResponse();
          paintProgress();
        }
        return;
      }
      draft.mark = draft.mark===mark.dataset.rvpMark ? '' : mark.dataset.rvpMark;
      save();
      paintResponse();
    });
    paintResponse();
  }

  async function load(focusQuestion=false, restore=false){
    const version=++request;
    if (!course) return;
    const {type,tag,offset}=state;
    status.classList.remove('rvt-error');
    status.textContent='正在读取练习题…';
    questionHost.replaceChildren();
    prev.disabled=next.disabled=again.disabled=clear.disabled=true;
    retry.hidden=true;
    try {
      const data=await reviewTestRequest('practice',subject,{course,offset,question_type:type,tag});
      if (version!==request || !current()) return;
      const types=data.question_types, tags=data.exam_distribution.labels;
      typeSelect.replaceChildren(new Option('全部题型',''),...types.map(row=>new Option(`${row.label} · ${row.count}`,row.key)));
      tagSelect.replaceChildren(new Option('全部考点',''),...tags.map(row=>new Option(`${row.tag} · ${row.count}`,row.tag)));
      typeSelect.value=type;
      if (tag && !tags.some(row=>row.tag===tag)){
        Object.assign(state,{offset:0,tag:'',token:''});
        return load(focusQuestion);
      }
      tagSelect.value=tag;
      tagSelect.parentElement.hidden=!tags.length;
      scope.textContent=reviewPracticeScope(data);
      filters.hidden=session.hidden=scope.hidden=!data.exam_distribution.total;
      const index = data.practice_index || [];
      const valid=new Set(index.map(row=>row[0]));
      tokens=[];
      for(const [key,slot] of index) if(slot>=0) tokens[slot]=key;
      for(const key of state.drafts.keys()) if(!valid.has(key)){state.drafts.delete(key);changed++;}
      moves=state.again?flagged():tokens.map((_,i)=>i);
      let slot=data.offset;
      if (restore && state.token && tokens.includes(state.token)) slot=tokens.indexOf(state.token);
      if (state.again && moves.length && !moves.includes(slot)) slot=moves[0];
      if (slot!==data.offset){
        state.offset=slot;
        return load(focusQuestion);
      }
      state.offset=slot;
      state.token=tokens[slot] || '';
      position=moves.indexOf(slot);
      const count=moves.length;
      pages.hidden=count<=1;
      prev.disabled=position<=0;
      next.disabled=position+1>=count;
      clear.disabled=false;
      paintProgress();
      status.textContent=count ? `${state.again?'重练 · ':''}第 ${position+1} / ${count} 题` :
        !data.exam_distribution.total ? '这份课件及关联章节暂无题目，可在资料的题库中摘取或归章。' :
        state.again ? '当前筛选下没有待重练的题目。可以返回全部练习或调整筛选。' : '当前筛选范围内没有题目。';
      const item=data.items[0];
      if (!count || !item) return;
      paintQuestion(item, types.find(row=>row.key===item.question_type)?.label);
      if (focusQuestion){
        const article=$('.rvp-question',questionHost);
        article.tabIndex=-1;
        article.focus();
      }
    } catch (error){
      if (version!==request || !current()) return;
      status.classList.add('rvt-error');
      status.textContent=error.message;
      pages.hidden=true;
      retry.hidden=false;
      clear.disabled=false;
    }
  }

  prev.onclick=()=>{state.offset=moves[position-1];void load(true);};
  next.onclick=()=>{state.offset=moves[position+1];void load(true);};
  typeSelect.onchange=tagSelect.onchange=()=>{
    Object.assign(state,{type:typeSelect.value,tag:tagSelect.value,offset:0,token:''});
    void load();
  };
  again.onclick=()=>{
    state.again=!state.again;
    if (state.again) state.offset=flagged()[0] ?? 0;
    void load();
  };
  clear.onclick=async()=>{
    const selected=course,version=request;
    const title=$('#rvt-course-picker')?.selectedOptions[0]?.textContent || '本课件';
    if (!await confirmBox('清除本轮练习暂存？',
      `仅清除「${subject}」中《${title}》本轮练习的作答、自评和筛选。保留题库、自测和错题记录。`)) return;
    if(!current() || version!==request || selected!==course) return;
    REVIEW_PRACTICE_SESSIONS.delete(JSON.stringify([subject,course]));
    state=reviewPracticeSession(subject,course);
    changed=0;
    await load();
  };
  retry.onclick=()=>load();
  return selected=>{
    course=selected;
    changed=0;
    state=course?reviewPracticeSession(subject,course):null;
    typeSelect.replaceChildren();
    tagSelect.replaceChildren();
    filters.hidden=pages.hidden=session.hidden=scope.hidden=true;
    card.hidden=!course;
    void load(false,true);
  };
}
