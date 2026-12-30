// The SDK ships a provider-neutral adapter. Keep the dashboard's tools,
// skills, attachments and agent runtime unchanged when switching providers.
export function relayPatches({protocol, images, completionTokens}, {baseURL, model, workerModel,
    contextWindow, maxTokens, reasoningEffort, streamIdleTimeoutMs}){
  const api = {chat:'openai-completions', responses:'openai-responses',
    messages:'anthropic-messages'}[protocol];
  if(!api) throw new Error('Unknown relay protocol');
  const ids = [...new Set([model,workerModel].filter(Boolean))];
  const profile = {
    api, baseURL, apiKeyEnv:'STUDY_RELAY_KEY', displayName:'Study Agent Relay',
    streamIdleTimeoutMs, transport:'sse', cacheRetention:'none',
    models: ids.map(id=>({
      id, contextWindow, ...(maxTokens ? {maxTokens} : {}),
      input:images ? ['text','image'] : ['text'],
      reasoningEfforts: reasoningEffort ? {off:null,low:'low',medium:'medium',high:'high'} : false,
    })),
  };
  if(protocol==='chat') profile.compat = {
    supportsStore:false, supportsDeveloperRole:false, supportsStrictMode:false,
    supportsReasoningEffort:Boolean(reasoningEffort), maxTokensField:completionTokens?'max_completion_tokens':'max_tokens',
  };
  return [
    {id:'llm-deepseek', disabled:true},
    {insert:[{id:'llm-pi-ai',name:'@deepseek-ai/dsh-llm-pi-ai',
      config:{providers:{'study-relay':profile}}}]},
  ];
}
