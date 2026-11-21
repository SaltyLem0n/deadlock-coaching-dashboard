// Pure presentation and asynchronous-action regressions; no browser/provider I/O.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync('web/app.js', 'utf8');
const section = (start, end) => source.slice(source.indexOf(start), source.indexOf(end, source.indexOf(start)));
const context = vm.createContext({Date, console});
vm.runInContext(section('function connectionPresentation(', 'function updateConnectionFeedback('), context);
const local = {since: 0};
const presentation = (state, extra = {}, now = 1000) => context.connectionPresentation(state, {...local, ...extra}, now);
assert.equal(presentation({status:'idle'}, {awaitingConnection:true}).busy, true);
assert.match(presentation({mode:'live',status:'connecting'}, {}, 16000).text, /Still waiting/);
assert.equal(presentation({mode:'live',status:'buffering'}).phase, 'Waiting for telemetry');
assert.equal(presentation({mode:'live',status:'reconnecting'}).busy, true);
assert.equal(presentation({mode:'live',status:'rate_limited',cooldown:{retry_at:12345}}).busy, false);
assert.match(presentation({mode:'live',status:'error',message:'Provider unavailable'}).text, /Provider unavailable/);
assert.equal(presentation({mode:'live',status:'live',live_prediction:{available:false}}).busy, false);
assert.match(presentation({mode:'live',status:'live',live_prediction:{available:false}}).text, /gated/);
assert.equal(presentation({mode:'live',status:'live',stale:true}).phase, 'Stale telemetry');
assert.equal(presentation({mode:'recorded',playback:{state:'paused'}}).visible, false);
assert.equal(presentation({}, {offline:true,awaitingConnection:true}).busy, false);

const nodes = new Map();
function node(id) {
  if (!nodes.has(id)) nodes.set(id, {textContent:'',hidden:false,disabled:false,value:'',classList:{toggle(){}},setAttribute(){},focus(){}});
  return nodes.get(id);
}
Object.assign(context, {
  $:node, playbackAction:'pause', playbackWritePending:false, stopWritePending:false,
  matchRequestPromise:null, playbackStartPending:false,
  setText:(el,value)=>{if(el)el.textContent=value;},
});
vm.runInContext(section('function syncReplayControls(', 'function initializeUsability('), context);
const recorded = {session_id:'session-one',mode:'recorded',playback:{state:'running'}};
context.syncReplayControls(recorded);
assert.equal(node('floating-replay').hidden, false);
assert.equal(node('floating-replay-label').textContent, node('replay-toggle').textContent);
context.playbackWritePending = true;
context.syncReplayControls(recorded);
assert.equal(node('floating-replay').disabled, true);
assert.equal(node('replay-toggle').disabled, true);
context.playbackWritePending = false;
context.syncReplayControls({mode:'live'});
assert.equal(node('floating-replay').hidden, true);
context.syncReplayControls({mode:'recorded',playback:{state:'finished'}});
assert.equal(node('floating-replay').hidden, true);

function deferred() {
  let resolve, reject;
  const promise = new Promise((yes,no)=>{resolve=yes;reject=no;});
  return {promise,resolve,reject};
}
function handler(id, next, name) {
  const start = `$("${id}").addEventListener(`;
  let block = section(start, next);
  block = block.slice(block.indexOf('async (') + 'async '.length);
  const body = block.slice(block.indexOf('{') + 1, block.lastIndexOf('});'));
  return `async function ${name}(e) {${body}}`;
}

async function actions() {
  let request = deferred();
  Object.assign(context, {currentResultSession:'session-one',latestState:recorded,matchActionVersion:0,
    connectAttempt:null, connectionError:'',dashboardOffline:false,
    refresh:async()=>{},toast:()=>{},
    updateConnectionFeedback:()=>context.syncReplayControls(context.latestState),
    post:()=>request.promise,
  });
  vm.runInContext(section('async function toggleReplay(', '$("replay-toggle").addEventListener'), context);
  context.syncReplayControls(recorded);
  let pending = context.toggleReplay();
  assert.equal(node('floating-replay').disabled, true);
  request.resolve(); await pending;
  assert.equal(context.latestState.playback.state, 'paused');
  assert.equal(node('floating-replay-label').textContent, 'Resume replay');
  assert.equal(node('replay-toggle').textContent, 'Resume replay');

  request = deferred(); pending = context.toggleReplay();
  context.latestState = {session_id:'session-two',mode:'recorded',playback:{state:'running'}};
  context.currentResultSession = 'session-two'; context.matchActionVersion++;
  request.resolve(); await pending;
  assert.equal(context.latestState.playback.state, 'running');

  const calls = []; request = deferred();
  Object.assign(context, {connectAttempt:null,matchRequestPromise:null,stopWritePending:false,
    latestState:{session_id:'old',mode:'recorded'},
    post:(path)=>{calls.push(path);return path==='/api/connect'?request.promise:Promise.resolve();},
  });
  node('match-id').value = '1007'; node('broadcast-url').value = '';
  vm.runInContext(handler('connect-form','$("stop").addEventListener','connectHandler'), context);
  vm.runInContext(handler('stop','async function startPlayback','stopHandler'), context);
  const connecting = context.connectHandler({preventDefault(){}});
  await context.connectHandler({preventDefault(){}});
  assert.deepEqual(calls, ['/api/connect']);
  const stopping = context.stopHandler();
  assert.deepEqual(calls, ['/api/connect']);
  request.resolve(); await connecting; await stopping;
  assert.deepEqual(calls, ['/api/connect','/api/stop']);
  assert.equal(context.connectAttempt, null);
  assert.equal(context.stopWritePending, false);
}

function reducedMotion() {
  const listeners = {};
  const top = {hidden:true,addEventListener:(event,fn)=>{listeners[event]=fn;}};
  const desk = {focus(){}};
  let scrolled;
  const ctx = vm.createContext({
    $:(id)=>id==='back-to-top'?top:id==='desk-top'?desk:null,
    window:{scrollY:500,addEventListener(){},matchMedia:()=>({matches:true}),scrollTo:(opts)=>{scrolled=opts;}},
    document:{querySelector:()=>({getBoundingClientRect:()=>({height:80})}),documentElement:{style:{setProperty(){}}}},
  });
  vm.runInContext(section('function initializeUsability(', '// Scoped role-editor'), ctx);
  ctx.initializeUsability(); listeners.click();
  assert.equal(scrolled.behavior, 'auto');
  assert.equal(top.hidden, false);
}

actions().then(()=>{reducedMotion();console.log('UI presentation, session races, cancel ordering and reduced-motion checks passed.');})
  .catch(error=>{console.error(error);process.exitCode=1;});
