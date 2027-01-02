import './lecture_json.mjs';
import {createRequire} from 'node:module';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';

const require = createRequire(resolve(process.env.STUDY_DSH_RUNTIME, 'package.json'));
const clientModule = require.resolve('@modelcontextprotocol/client').replace(/\.cjs$/, '.mjs');
const {Protocol} = await import(pathToFileURL(clientModule));
const {Agent, fetch: localFetch} = require('undici');

// The pinned MCP SDK unconditionally calls setTimeout, including for zero.
// Leave cancellation and normal startup deadlines to the SDK.
const setupTimeout = Protocol?.prototype._setupTimeout;
if (typeof setupTimeout !== 'function') throw new Error('Unsupported study console MCP SDK version');
Protocol.prototype._setupTimeout = function (id, timeout, ...rest) {
  if (timeout !== 0) return setupTimeout.call(this, id, timeout, ...rest);
};

// Disable HTTP response timers on the dashboard connection only.
const mcp = new URL(process.env.STUDY_CONSOLE_MCP_URL);
const worker = new URL('worker', mcp);
const dispatcher = new Agent({headersTimeout: 0, bodyTimeout: 0});
// Undici's default 10 s TCP/TLS connection timer can terminate an entire
// study session before response/stream limits take effect. This is only
// for the configured relay. Preserve an explicit transport and cancellation,
// never redirect or replay a model request that might have been received.
const relayTransport = new Agent({connectTimeout: 45000});
const fetch = globalThis.fetch;
globalThis.fetch = (input, init) => {
  const url = new URL(input?.url ?? input);
  const local = url.origin === mcp.origin && (url.pathname === mcp.pathname || url.pathname === worker.pathname);
  if (local) return localFetch(input, {...init, dispatcher});
  const protocol=process.env.STUDY_RELAY_PROTOCOL;
  if(protocol && url.origin===new URL(process.env.STUDY_CONSOLE_BASE_URL).origin){
    // The SDK may expand an unspecified cap to the entire context window.
    // OpenAI-compatible relays commonly reject that value before generation.
    const opts={...init,redirect:'error'};
    if(process.env.STUDY_RELAY_LIMIT==='0' && protocol!=='messages' &&
       /\/(?:chat\/completions|responses)$/.test(url.pathname) && typeof opts.body==='string'){
      const payload=JSON.parse(opts.body);
      delete payload.max_tokens;
      delete payload.max_completion_tokens;
      delete payload.max_output_tokens;
      opts.body=JSON.stringify(payload);
    }
    // Use the same undici package for both fetch and its dispatcher. Node's
    // built-in fetch may use another major version. An SDK-owned Request or
    // dispatcher keeps its own transport.
    if (opts.dispatcher || (typeof input !== 'string' && !(input instanceof URL))) return fetch(input,opts);
    return localFetch(input,{...opts,dispatcher:relayTransport});
  }
  return fetch(input,init);
};
