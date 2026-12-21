// Read the same static strings as the Python host. No gateway or model setup.
import {execFileSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';

export function toolPrompts(python=process.env.PYTHON || 'python') {
  return JSON.parse(execFileSync(python, ['-X','utf8','-B','-c',
    "import json,sys;sys.path.insert(0,'src');from slopekg.models.prompts import AGENT_TOOLS;print(json.dumps(AGENT_TOOLS))"],
    {cwd:fileURLToPath(new URL('../',import.meta.url)),encoding:'utf8',windowsHide:true}));
}
