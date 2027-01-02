// Real local HTTP with the bundled Node and the harness's own undici.
// Uses no key, model or network service. Point STUDY_DSH_RUNTIME at the installed harness.
import {once} from 'node:events';
import {createServer} from 'node:http';
import {strict as assert} from 'node:assert';
import {resolve} from 'node:path';
import {existsSync} from 'node:fs';
const runtime=process.env.STUDY_DSH_RUNTIME || resolve('.runtime/harness');
if(!existsSync(resolve(runtime,'node_modules/undici/package.json'))){
  console.log('SKIP: set STUDY_DSH_RUNTIME to run with the installed harness.');
  process.exit(0);
}
const got=[];
const srv=createServer(async (req,res)=>{
  const buf=[];
  for await(const part of req)buf.push(part);
  got.push({path:req.url,body:Buffer.concat(buf).toString(),header:req.headers['x-test']});
  if(req.url==='/redirect'){res.writeHead(307,{location:'/never'});res.end();return;}
  if(req.url==='/slow')return;
  res.setHeader('Content-Type','text/event-stream');
  res.write('data: {"value":1}\n\n');
  setTimeout(()=>res.end('data: [DONE]\n\n'),15);
});
srv.listen(0,'127.0.0.1');await once(srv,'listening');
const url='http://127.0.0.1:'+srv.address().port;
Object.assign(process.env,{STUDY_DSH_RUNTIME:runtime,STUDY_CONSOLE_BASE_URL:url,
  STUDY_CONSOLE_MCP_URL:url+'/mcp',STUDY_RELAY_PROTOCOL:'chat',STUDY_RELAY_LIMIT:'0'});
try{
  await import('./study_console/mcp_unlimited.mjs');
  const request={method:'POST',headers:new Headers({'X-Test':'checked','content-type':'application/json'}),
    body:JSON.stringify({max_tokens:200,max_output_tokens:100,max_completion_tokens:30,name:'trial'})};
  const r=await fetch(url+'/v1/chat/completions',request);
  assert.match(await r.text(),/\[DONE\]/);
  assert.deepEqual(JSON.parse(got[0].body),{name:'trial'});assert.equal(got[0].header,'checked');
  process.env.STUDY_RELAY_LIMIT='200';
  const standard=await fetch(new URL(url+'/v1/responses'),request);await standard.text();
  assert.equal(got[1].body,request.body);
  await assert.rejects(fetch(url+'/redirect',request));
  assert.equal(got.length,3);
  const c=new AbortController();
  const p=fetch(url+'/slow',{...request,signal:c.signal});
  setTimeout(()=>c.abort(),60);
  await assert.rejects(p,e=>e.name==='AbortError');
  const local=await fetch(url+'/mcp',request);assert.ok(local.ok);await local.text();
  assert.equal(got.filter(q=>q.path==='/never').length,0);
  assert.equal(got.filter(q=>q.path==='/v1/chat/completions').length,1);
  console.log('OK: installed dispatcher, streaming, both token policies, cancellation, local tools, no redirect or replay');
}finally{
  srv.close(); srv.closeAllConnections();
}
