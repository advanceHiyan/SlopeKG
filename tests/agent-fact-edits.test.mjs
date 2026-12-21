// Uses the existing project SDK locally. No account, document, network or model needed.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {toolPrompts} from './agent_sdk_prompts.mjs';

if (!process.env.SLOPEKG_DSH_MODULES) {
  process.env.SLOPEKG_DSH_MODULES=JSON.parse(await fs.readFile('.private/agent-runtime/runtime.json','utf8')).modules;
}
process.env.SLOPEKG_TOOL_PROMPTS=JSON.stringify(toolPrompts());
const {replaceFacts,confined}=await import('../scripts/agent_sdk/workspace_tools.mjs');

test('correct only the requested SDK draft rows and preserve the rest exactly', async t=>{
  const dir=await fs.mkdtemp(path.join(os.tmpdir(),'slopekg-fact-'));
  t.after(()=>fs.rm(dir,{recursive:true,force:true}));
  const root=await fs.realpath(dir);
  await fs.mkdir(path.join(root,'outputs'));
  await assert.rejects(confined(root,'inputs/file.txt',true), /immutable/);
  const file=await confined(root,'outputs/facts.jsonl',true);
  const row={id:'a',document_id:'d',object:'s',value:'12',unit:'m',field_code:'slope_height_m',evidence:{quote:'12m'}};
  const second={...row,id:'b'};
  const text='  '+JSON.stringify(row)+'\r\n'+JSON.stringify(second)+'\r\n';
  await fs.writeFile(file,text);
  for (const changes of [[{...second,id:'missing'}],[{...row,document_id:'other'}],[row,row],
                         [row,{...second,unit:undefined,id:'x'}],[{id:'a'}]]) {
    await assert.rejects(replaceFacts(file,changes));
    assert.equal(await fs.readFile(file,'utf8'),text);
  }
  const corrected={...second,value:'约12',evidence:{quote:'约12m'}};
  assert.equal((await replaceFacts(file,[corrected])).replaced,1);
  assert.equal(await fs.readFile(file,'utf8'),text.replace(JSON.stringify(second),JSON.stringify(corrected)));
  await fs.writeFile(file,text+JSON.stringify(row));
  await assert.rejects(replaceFacts(file,[row]), /Ambiguous/);
  assert.deepEqual(await fs.readdir(path.dirname(file)), ['facts.jsonl']);
});
