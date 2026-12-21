// Replay the SDK boundary without a model, network transport, or real runtime process.
import assert from 'node:assert/strict';
import {execFile} from 'node:child_process';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {promisify} from 'node:util';
import {fileURLToPath} from 'node:url';
import test from 'node:test';

const script = fileURLToPath(new URL('./run.mjs', import.meta.url));
// From the frozen open-document regression: recognition-sdk-limit-events.json.
const limitEvents = [
  {type: 'assistant/chunk', seq: 41808, time: 1796229553503, data: {turn: 1, step: 25,
    chunk: {type: 'finish', reason: {kind: 'error', failure: {
      message: 'Run generation-call limit reached; task remains incomplete', code: 'INVALID_REQUEST', status: 400}}}}},
  {type: 'turn/end', seq: 41810, time: 1796229553504, data: {turn: 1, reason: {kind: 'error', error: {
    message: 'Run generation-call limit reached; task remains incomplete', code: 'INVALID_REQUEST', status: 400}}}},
];
const ended = reason => [{type: 'turn/end', seq: 1, data: {turn: 1, reason}}];

async function replay(t, {events, cancelled = false, timeout = false, checks = [], repairEvents,
    idle = true, throwError = false, cleanupError = false, responseSession = 'agent-replay'}) {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'slopekg-sdk-completion-'));
  t.after(() => fs.rm(root, {recursive: true, force: true}));
  const modules = path.join(root, 'node_modules');
  for (const name of ['dsh', 'dsh-sdk-client']) {
    const folder = path.join(modules, '@deepseek-ai', name);
    await fs.mkdir(folder, {recursive: true});
    await fs.writeFile(path.join(folder, 'package.json'), JSON.stringify({name: '@deepseek-ai/' + name,
      version: 'test', type: 'module', main: 'index.mjs'}));
  }
  const control = path.join(root, 'control');
  const workspace = path.join(root, 'workspace');
  await fs.mkdir(control); await fs.mkdir(path.join(workspace, 'outputs'), {recursive: true});
  await fs.writeFile(path.join(workspace, 'outputs', 'facts.jsonl'), 'retained candidate\n');
  const scenario = {events, cancelled, timeout, checks, repairEvents, idle, throwError, cleanupError, responseSession};
  await fs.writeFile(path.join(control, 'scenario.json'), JSON.stringify(scenario));
  await fs.writeFile(path.join(modules, '@deepseek-ai', 'dsh-sdk-client', 'index.mjs'), `
    import fs from 'node:fs/promises';
    import path from 'node:path';
    export class DeepSeekHarness {
      constructor(options) { this.control=path.dirname(options.patches[0]); this.calls=0; }
      async start() {
        this.scenario=JSON.parse(await fs.readFile(path.join(this.control,'scenario.json'),'utf8'));
        await fs.writeFile(path.join(this.control,'tool_calls.jsonl'),JSON.stringify({event:'registered',allowed:Array(7).fill('test')})+'\\n');
      }
      async run(prompt, {sessionId,onNotification}) {
        this.calls++;
        await fs.writeFile(path.join(this.control,'calls.json'),JSON.stringify(this.calls));
        if(this.scenario.timeout) await new Promise(resolve=>{this.unblock=resolve;});
        if(this.scenario.cancelled) await fs.writeFile(path.join(this.control,'stop.request.json'),'{}');
        const events=this.calls===1 ? this.scenario.events : (this.scenario.repairEvents ?? this.scenario.events);
        const notifications=events.map(event=>({method:'session.event',params:{sessionId,event}}));
        if(this.scenario.idle)notifications.push({method:'session.status',params:{sessionId,status:'idle'}});
        notifications.forEach(onNotification);
        if(this.scenario.throwError)throw Error('transport closed fixture');
        return {sessionId:this.scenario.responseSession,events,notifications,finalResponse:''};
      }
      async close() { this.unblock?.(); if(this.scenario.cleanupError)throw Error('close fixture'); }
    }
  `);
  const checkScript = path.join(root, 'check.mjs');
  // Using the actual project Python keeps process argument behavior cross-platform.
  const python = process.argv.find(arg => arg.startsWith('--python='))?.slice(9);
  assert.ok(python, 'Supply --python=<existing project Python>');
  await fs.writeFile(checkScript + '.py', `import json, pathlib, sys\np=pathlib.Path(sys.argv[2]).parent\ns=json.loads((p/'scenario.json').read_text())\nn=p/'checks.json'\ni=int(n.read_text()) if n.exists() else 0\nn.write_text(str(i+1))\nprint(json.dumps(s['checks'][min(i,len(s['checks'])-1)] if s['checks'] else {'ok':True,'stage':'recognition','errors':[]}))\n`);
  const spec = {modules, control_dir: control, workspace, dsh_home: path.join(control, 'dsh'),
    user_home: path.join(control, 'user'), model: 'deepseek-flash', max_tokens: 393216,
    reasoning_effort: 'high', expected_version: 'test', gateway_url: 'http://127.0.0.1:1',
    recognition_python: python, delivery_check_script: checkScript + '.py',
    system_prompt: 'fixture', task_prompt: 'first', delivery_repair_prompt: 'repair',
    tool_prompts: {diagnostics_prefix:'[fixture diagnostics]'},
    session_id: 'agent-replay', timeout_seconds: timeout ? 0.1 : null};
  const launch = path.join(control, 'launch.json');
  await fs.writeFile(launch, JSON.stringify(spec));
  let code = 0, stdout = '', stderr = '';
  try { ({stdout, stderr} = await promisify(execFile)(process.execPath, [script, launch], {timeout: 15000})); }
  catch (error) { code = error.code; stdout = error.stdout; stderr = error.stderr; }
  const read = async name => {try{return JSON.parse(await fs.readFile(path.join(control, name), 'utf8'));}
    catch(error){if(error.code === 'ENOENT')return null; throw error;}};
  assert.equal(await fs.readFile(path.join(workspace, 'outputs', 'facts.jsonl'), 'utf8'), 'retained candidate\n');
  return {code, stdout, stderr, completion: await read('sdk-completion.json'),
    provider: (await read('profile.patch.json')).find(p => p.id === 'llm-deepseek').config,
    calls: await read('calls.json'), checks: await read('checks.json'), repair: await read('delivery-repair.json')};
}

test('real call-limit error followed by idle fails, preserving drafts without repair', async t => {
  const result = await replay(t, {events: limitEvents});
  assert.equal(result.code, 1);
  assert.equal(result.calls, 1);
  assert.equal(result.checks, null);
  assert.equal(result.completion.status, 'failed');
  assert.equal(result.completion.turns[0].reason.error.code, 'INVALID_REQUEST');
  assert.doesNotMatch(result.stdout, /"status":"idle"/);
});

test('normal completion remains successful', async t => {
  const result = await replay(t, {events: ended({kind: 'completed'})});
  assert.equal(result.code, 0, result.stderr);
  assert.equal(result.completion.status, 'completed');
  assert.equal(result.calls, 1);
  assert.equal(result.checks, 1);
  // Long sessions must not re-upload their entire first hour of images.
  const {fileExpiresAfterSeconds, fileRefreshMarginSeconds, filesApiTimeoutMs} = result.provider;
  assert.ok(fileExpiresAfterSeconds - fileRefreshMarginSeconds > 3600);
  assert.ok(fileExpiresAfterSeconds <= 7200);
  assert.ok(filesApiTimeoutMs > 120000);
  assert.deepEqual(result.provider.retryPolicy,{mode:'normal',maxRetries:0});
});

for (const [name, events] of [
  ['missing terminal event', []],
  ['unknown ending', ended({kind: 'future_unknown'})],
  ['aborted session', ended({kind: 'aborted', reason: {kind: 'disposed'}})],
  ['blocked session', ended({kind: 'blocked'})],
  ['token limit', ended({kind: 'max-tokens'})],
  ['interrupted session', ended({kind: 'interrupted'})],
  ['error followed by a later complete', [...limitEvents, ...ended({kind: 'completed'})]],
]) test(name + ' cannot become completed at idle', async t => {
  const result = await replay(t, {events});
  assert.equal(result.code, 1);
  assert.equal(result.completion.status, 'failed');
  assert.equal(result.checks, null);
});

test('a retried request error is not a terminal turn error', async t => {
  const result = await replay(t, {events: [limitEvents[0], ...ended({kind: 'completed'})]});
  assert.equal(result.code, 0, result.stderr);
  assert.equal(result.completion.status, 'completed');
});

for (const [name, options] of [
  ['missing idle', {idle: false}], ['wrong returned session', {responseSession: 'foreign'}],
  ['transport closed', {throwError: true}], ['cleanup failure', {cleanupError: true}],
]) test(name + ' cannot leave a successful completion receipt', async t => {
  const result = await replay(t, {events: ended({kind: 'completed'}), ...options});
  assert.equal(result.code, 1);
  assert.equal(result.completion.status, 'failed');
});

test('abnormal turn never receives a delivery-repair request', async t => {
  const result = await replay(t, {events: limitEvents, checks: [{ok: false, stage: 'recognition', errors: ['draft']}]});
  assert.equal(result.code, 1);
  assert.equal(result.calls, 1);
  assert.equal(result.repair, null);
});

test('user cancellation remains distinct from SDK failure', async t => {
  const result = await replay(t, {events: ended({kind: 'aborted', reason: {kind: 'user'}}), cancelled: true});
  assert.equal(result.completion.status, 'cancelled');
  assert.equal(result.checks, null);
  assert.equal(result.calls, 1);
});

test('SDK user abort is cancellation without a stop file', async t => {
  const result = await replay(t, {events: ended({kind: 'aborted', reason: {kind: 'user'}})});
  assert.equal(result.completion.status, 'cancelled');
  assert.equal(result.checks, null);
});

test('deadline still fails if SDK returns a completed turn while closing', async t => {
  const result = await replay(t, {events: ended({kind: 'completed'}), timeout: true});
  assert.equal(result.code, 1);
  assert.equal(result.completion.code, 'timeout');
  assert.equal(result.checks, null);
});

test('one delivery repair remains available after a normally completed turn', async t => {
  const result = await replay(t, {events: ended({kind: 'completed'}), repairEvents: ended({kind: 'completed'}),
    checks: [{ok: false, stage: 'recognition', errors: ['draft']}, {ok: true, stage: 'recognition', errors: []}]});
  assert.equal(result.code, 0, result.stderr);
  assert.equal(result.calls, 2);
  assert.equal(result.checks, 2);
  assert.equal(result.repair.status, 'verified');
  assert.equal(result.completion.status, 'completed');
});

test('repair turn failure cannot reuse first-turn success', async t => {
  const result = await replay(t, {events: ended({kind: 'completed'}), repairEvents: limitEvents,
    checks: [{ok: false, stage: 'recognition', errors: ['draft']}]});
  assert.equal(result.code, 1);
  assert.equal(result.calls, 2);
  assert.equal(result.checks, 1);
  assert.equal(result.completion.status, 'failed');
});

test('failed structural repair is not retried again', async t => {
  const result = await replay(t, {events: ended({kind: 'completed'}), repairEvents: ended({kind: 'completed'}),
    checks: [{ok: false, stage: 'recognition', errors: ['draft']}]});
  assert.equal(result.calls, 2);
  assert.equal(result.checks, 2);
  assert.equal(result.repair.status, 'still_blocked');
});
