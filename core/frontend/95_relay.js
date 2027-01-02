// 中转站的草稿只存留在本次设置窗口，后端从不回传已保存的密钥。
function renderRelaySettings(view,pane){
  const saved=view.relay, draft=view.relayDraft ??= {...saved,key:''};
  const scopes=[['console','操作台与自测'],['chat','问答'],['preview','教材预习'],['knowledge_links','跨课件知识联系']];
  const names=scopes.filter(([k])=>saved.scopes.includes(k)).map(([,name])=>name);
  pane.innerHTML=`
    <div class="relay-heading">
      <h3>API 中转站</h3>
      <span class="small muted">关闭设置后入口会隐藏，已保存的配置继续生效。</span>
      <span class="relay-state ${saved.enabled?'on':''}">${saved.enabled?'已启用':'使用原配置'}</span>
    </div>
    <div class="settings-status relay-desc">${saved.enabled?
      esc(names.join('、')+' 正在使用 '+saved.model+'。') :
      '填写服务商提供的地址和密钥，选定模型后测试连接。原有配置会保留。'}</div>
    <form class="settings-form relay-form" autocomplete="off" novalidate>
      <fieldset><legend>连接设置</legend>
        <div class="settings-fields">
          <div class="settings-field relay-wide">
            <label for="relay-base">API 地址</label>
            <input id="relay-base" placeholder="https://api.example.com/v1" spellcheck="false" autocapitalize="none" inputmode="url">
            <small data-address-help>支持 HTTPS 根地址、带 /v1 的地址或完整接口地址。本机可用 HTTP。</small>
          </div>
          <div class="settings-field">
            <label for="relay-key">中转站密钥</label>
            <input id="relay-key" type="password" autocomplete="new-password" spellcheck="false">
          </div>
          <div class="settings-field">
            <label for="relay-protocol">接口协议</label>
            <select id="relay-protocol">
              <option value="auto">自动检测（推荐）</option>
              <option value="chat">OpenAI · Chat Completions</option>
              <option value="responses">OpenAI · Responses</option>
              <option value="messages">Anthropic · Messages</option>
            </select>
          </div>
          <div class="settings-field relay-wide">
            <label for="relay-model">模型 ID</label>
            <div class="relay-model-line">
              <input id="relay-model" list="relay-list" placeholder="手动填写，或点击获取模型" spellcheck="false" autocapitalize="none">
              <datalist id="relay-list"></datalist>
              <button type="button" class="ghost" data-relay="models">获取模型</button>
            </div>
            <select data-model-picker aria-label="从可用模型中选择" hidden></select>
          </div>
        </div>
        <div class="relay-check">
          <button type="button" class="ghost" data-relay="test">测试连接</button>
          <span class="settings-status">仅发送固定测试请求，不含学习资料。自动检测可能尝试多个接口，服务商可能计费。</span>
        </div>
        <div data-relay-result aria-live="polite" hidden></div>
      </fieldset>
      <fieldset><legend>使用范围</legend>
        <div class="relay-scopes">${scopes.map(([key,name])=>`<label>
          <input type="checkbox" data-scope="${key}" ${draft.scopes.includes(key)?'checked':''}>${name}</label>`).join('')}</div>
        <p class="settings-status">只向信任的服务商发送对话和资料。启用操作台后，中转站模型可调用看板工具并派发子代理，需要支持流式输出和工具调用。</p>
      </fieldset>
      <details class="settings-prompt" data-relay-more>
        <summary>高级参数</summary>
        <div class="settings-fields settings-prompt-content">
          <div class="settings-field">
            <label for="relay-worker">子代理模型 ID</label>
            <input id="relay-worker" list="relay-list" placeholder="留空跟随主代理" spellcheck="false">
            <small>使用相同的接口和密钥，连接测试只检查主模型。</small>
          </div>
          <div class="settings-field">
            <label for="relay-effort">推理强度</label>
            <select id="relay-effort">
              <option value="">跟随模型默认值</option>
              <option value="low">低</option><option value="medium">中</option><option value="high">高</option>
            </select>
            <small>仅在服务商支持时调整。部分协议下只对操作台生效。</small>
          </div>
          <div class="settings-field">
            <label for="relay-context">操作台上下文长度（tokens）</label>
            <input type="number" min="8192" max="4194304" id="relay-context">
            <small>按中转站实际提供的上下文窗口填写。</small>
          </div>
          <div class="settings-field">
            <label for="relay-limit">单次最大输出（tokens）</label>
            <input type="number" min="0" id="relay-limit">
            <small data-relay-limit-note></small>
          </div>
          <div data-completion-limit class="settings-field relay-wide">
            <label><input type="checkbox" id="relay-completion"> 使用 max_completion_tokens 控制输出</label>
            <small>仅用于 Chat Completions。中转站明确要求此参数时，连接检测会自动勾选。</small>
          </div>
          <div class="settings-field relay-wide">
            <label><input type="checkbox" id="relay-images"> 允许操作台向模型发送图片</label>
            <small>仅当该模型与中转站都支持图片输入时开启。</small>
          </div>
        </div>
      </details>
      <div class="settings-actions">
        <button type="submit" class="act" data-relay="save">${saved.enabled?'保存更改':'保存并启用'}</button>
        ${saved.enabled?'<button type="button" class="ghost" data-relay="disable">切回原配置</button>':''}
        ${saved.has_key?'<button type="button" class="text-btn relay-clear" data-relay="clear">清除中转站配置</button>':''}
        <span class="settings-status" role="status" aria-live="polite"></span>
      </div>
    </form>`;
  const form=$('form',pane), status=$('[role="status"]',form);
  const input=key=>$('#relay-'+key,form);
  const result=$('[data-relay-result]',form), picker=$('[data-model-picker]',form);
  const more=$('[data-relay-more]',form);
  for(const key of ['base','key','model','protocol','worker','context','limit','effort']){
    input(key).value=draft[key];
  }
  input('images').checked=draft.images;
  input('completion').checked=draft.completion_tokens;
  more.open=Boolean(view.relayMore);
  more.ontoggle=()=>{view.relayMore=more.open;};
  function hints(){
    $('[data-completion-limit]',form).hidden=!['chat','auto'].includes(input('protocol').value);
    const changed=saved.has_key && input('base').value.trim().replace(/\/+$/,'')!==saved.base;
    input('key').placeholder= !saved.has_key?'输入中转站提供的密钥':
      changed?'地址已修改，请重新输入密钥':'已保存，留空继续使用';
    $('[data-address-help]',form).textContent=changed?'原密钥只用于已保存的地址。更换中转站需要重新填写密钥。':
      '支持 HTTPS 根地址、带 /v1 的地址或完整接口地址。本机可用 HTTP。';
    $('[data-relay-limit-note]',form).textContent=input('protocol').value==='messages'?
      '填 0 时自动分配，最多 16384。也可填写 256 及以上的值。':
      '填 0 跟随服务商限制，或指定 256 及以上的值。';
  }
  function models(list){
    view.relayModels=list;
    picker.replaceChildren(new Option('选择可用模型（'+list.length+'）',''));
    $('#relay-list',form).replaceChildren(...list.map(id=>new Option(id,id)));
    for(const id of list) picker.append(new Option(id,id));
    picker.hidden=!list.length;
    picker.value='';
  }
  function showTest(test){
    view.relayTest=test;
    result.hidden=!test;
    if(!test){result.replaceChildren();return;}
    const ok=test.tools && test.streaming;
    result.className='relay-result'+(ok?'':' limited');
    result.innerHTML=`<strong>${esc(test.label)} · 已连接并收到响应</strong>
      <div>${test.streaming?'已确认流式输出':'未确认流式输出'}　${test.tools?'已确认工具调用':'未确认工具调用'}</div>`;
    if(!ok) result.append('建议仅勾选问答或教材预习，或更换模型再测试。');
  }
  function sync(){
    for(const key of ['base','key','model','protocol','worker','context','limit','effort']){
      draft[key]=input(key).value;
    }
    draft.images=input('images').checked;
    draft.completion_tokens=input('completion').checked;
    draft.scopes=[...form.querySelectorAll('[data-scope]:checked')].map(el=>el.dataset.scope);
    view.relayDirty=Boolean(draft.key) || ['base','model','protocol','worker','context','limit','effort','images','completion_tokens','scopes']
      .some(k=>String(draft[k])!==String(saved[k]));
    hints();
  }
  models(view.relayModels||[]);
  showTest(view.relayTest);
  hints();
  form.oninput=event=>{
    if(event.target===picker && picker.value){input('model').value=picker.value;picker.value='';}
    if(event.target===input('base') && draft.base!==input('base').value){
      input('key').value='';
      input('completion').checked=false;
      if(saved.has_key || view.relayTest) input('protocol').value='auto';
    }
    if(['relay-base','relay-key','relay-protocol'].includes(event.target.id)) models([]);
    if(!event.target.hasAttribute('data-scope')) showTest(null);
    sync();
    settingsStatus(status,'');
  };
  async function run(action){
    if(view.busy) return;
    sync();
    const reset=action==='clear'||action==='disable';
    if(action==='clear' && !window.confirm('清除本机保存的中转站地址、密钥和模型设置，并切回原配置？')) return;
    if(action==='disable' && view.relayDirty && !window.confirm('放弃尚未保存的更改并切回原配置？')) return;
    if(action==='save' && view.relayTest && !(view.relayTest.streaming && view.relayTest.tools)
       && draft.scopes.includes('console') && !window.confirm('未确认流式输出和工具调用均可用，操作台任务可能失败。仍要为操作台启用吗？')) return;
    const controls=[...form.querySelectorAll('input,select,button')];
    view.busy=true;
    for(const el of controls) el.disabled=true;
    settingsStatus(status,action==='test'?'正在检测协议和模型…':action==='models'?'正在获取模型…':'正在保存…');
    if(action==='test') showTest(null);
    try{
      const data=await settingsPost('/api/relay/'+action,reset?{revision:saved.revision}:draft);
      if(action==='models'){
        models(data.models);
        if(data.models.length===1 && !input('model').value){
          input('model').value=data.models[0];
          sync();
        }
        settingsStatus(status,'已获取 '+data.models.length+' 个模型。');
      } else if(action==='test'){
        input('protocol').value=data.protocol;
        input('completion').checked=data.completion_tokens;
        sync();
        showTest(data);
        settingsStatus(status,'已完成检测。'+(!saved.enabled || view.relayDirty ? '保存后生效。':''));
      } else {
        view.relay=data.relay;
        view.relayDraft=null;
        view.relayDirty=false;
        if(reset){
          view.relayTest=null;
          view.relayModels=[];
          view.relayMore=false;
        }
        renderRelaySettings(view,pane);
        settingsStatus($('[role="status"]',pane),action==='clear'?'已清除中转站配置。':
          action==='disable'?'已切回原配置。':'已保存，新请求将使用中转站。');
        await Promise.allSettled([refreshChatAvailability(),loadFirstrun(true)]);
      }
    }catch(error){
      settingsStatus(status,error.message,true);
    }finally{
      view.busy=false;
      for(const el of controls) el.disabled=false;
    }
  }
  form.onsubmit=event=>{event.preventDefault();void run('save');};
  for(const button of form.querySelectorAll('button[type="button"][data-relay]')){
    button.onclick=()=>void run(button.dataset.relay);
  }
}
