// A bounded tool set for the DSH agent. No shell, arbitrary code, network or
// personal-session tools are exposed. Reading/cropping/search strategy is the agent's.
import fs from 'node:fs/promises';
import path from 'node:path';
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';
import {createHash,randomUUID} from 'node:crypto';
import {checkDelivery} from './delivery_check.mjs';

const requireRuntime = createRequire(path.join(process.env.SLOPEKG_DSH_MODULES, '..', 'package.json'));
const {defineTool} = await import(pathToFileURL(requireRuntime.resolve('@deepseek-ai/dsh-tools')).href);
const {default: sharp} = await import(pathToFileURL(requireRuntime.resolve('sharp')).href);
export const name = 'slopekg-document-tools';
export const inject = ['tools', 'attachments'];
const textOnly=process.env.SLOPEKG_READING_MODE==='ocr';
export const ALLOWED = ['list_files','read_text','search_text',textOnly?'read_page':'view_image','write_text','write_json','check_outputs'];

export async function confined(root, name, write=false) {
  if(typeof name!=='string' || !name || name.includes('\0'))throw Error('Invalid workspace path');
  const absolute=path.resolve(root,name);
  const inside=p=>p===root || p.startsWith(root+path.sep);
  if(!inside(absolute))throw Error('Path is outside this task workspace');
  let probe=absolute;
  while(true){
    try{if(!inside(await fs.realpath(probe)))throw Error('Link escapes this task workspace');break;}
    catch(e){if(e.code!=='ENOENT')throw e;const up=path.dirname(probe);if(up===probe)throw e;probe=up;}
  }
  if(write && !['outputs','scratch'].some(d=>absolute.startsWith(path.join(root,d)+path.sep)))
    throw Error('Writes are limited to outputs/ and scratch/; inputs are immutable');
  return absolute;
}

// Retain every unrelated row byte-for-byte. A failed correction cannot partially
// overwrite a long running task or silently append a second copy of a fact.
export async function replaceFacts(file, rows) {
  if (!Array.isArray(rows) || !rows.length) throw Error('Supply complete replacement facts in an array');
  const replacements=new Map();
  for (const row of rows) {
    if (typeof row?.id !== 'string' || !row.id || replacements.has(row.id) ||
        !row.document_id || !row.object || !row.field_code || !('value' in row) || !row.evidence)
      throw Error('Complete facts and unique existing ids are required');
    replacements.set(row.id,row);
  }
  const original=await fs.readFile(file,'utf8');
  const found=new Set();
  const result=original.split(/(\r?\n)/).map(line=>{
    if (!line.trim()) return line;
    const saved=JSON.parse(line);
    if (!replacements.has(saved.id)) return line;
    if (found.has(saved.id)) throw Error('Ambiguous existing fact id: '+saved.id);
    const next=replacements.get(saved.id);
    if (next.document_id !== saved.document_id) throw Error('Cannot change the source document of '+saved.id);
    if (Object.keys(saved).some(key=>!(key in next))) throw Error('Supply the complete fact, including all original fields: '+saved.id);
    found.add(saved.id);
    return JSON.stringify(next);
  }).join('');
  if (found.size!==replacements.size) throw Error('Unknown fact id in correction');
  const temp=file+'.'+randomUUID()+'.tmp';
  try {
    await fs.writeFile(temp,result,{encoding:'utf8',flag:'wx'});
    if (original!==await fs.readFile(file,'utf8')) throw Error('Facts have changed. Read them again before correcting.');
    await fs.rename(temp,file);
  } finally {
    await fs.rm(temp,{force:true});
  }
  return {path:'outputs/facts.jsonl',replaced:found.size,bytes:Buffer.byteLength(result)};
}

// The host supplies the same required keys, roles and statuses as the final
// verifier. Reject malformed batches before overwriting or appending to a
// usable draft. Partial working notes belong in scratch/ and remain unrestricted.
export function validateDeliveryWrite(schema, root, file, text, append=false) {
  if (!schema) return;
  const target = path.relative(path.join(root,'outputs'), file);
  const name = process.platform === 'win32' ? target.toLowerCase() : target;
  if (!['objects.json','facts.jsonl'].includes(name)) return;
  const isFacts = name === 'facts.jsonl';
  const keys = isFacts ? schema.facts : schema.objects;
  function invalid(message, index) {
    const where = index === undefined ? '' : ' 第'+(index+1)+'条';
    const hint = isFacts
      ? 'facts.jsonl 每行一条完整事实，write_json 时 jsonl=true。evidence 用 {physical_page,quote,locator} 或同件数组。role='
          +schema.roles.join('/')+'，status='+schema.statuses.join('/')
      : 'objects.json 用 {"objects":[...]}。source 写明 physical_page、locator';
    throw Error(name+where+' 未写入，'+message+'。必需键 '+keys.join(', ')+'。'+hint+'。请按原件修正，勿猜值或删除其他行。');
  }
  if (!isFacts && append) invalid('完整对象表不可分段追加');
  let rows;
  try {
    if (isFacts) rows=text.split(/\r?\n/).filter(x=>x.trim()).map(x=>JSON.parse(x));
    else {
      const data=JSON.parse(text);
      rows=Array.isArray(data) ? data : data?.objects;
    }
  } catch { invalid('JSON 格式错误'); }
  if (!Array.isArray(rows)) invalid('缺少对象数组');
  for (const [index,row] of rows.entries()) {
    const missing=keys.filter(k=>!Object.hasOwn(row??{},k));
    if (missing.length) invalid('缺少 '+missing.join(', '),index);
    if (isFacts && (!schema.roles.includes(row.role) || !schema.statuses.includes(row.status)))
      invalid('role 或 status 取值不正确',index);
    const refs=isFacts ? row.evidence : row.source;
    const list=Array.isArray(refs) ? refs : [refs];
    if (!list.length || list.some(r=>!r || typeof r.locator!=='string' || !r.locator.trim()
        || (!Number.isInteger(r.physical_page) && (isFacts || !r.physical_pages?.length))
        || (isFacts && (typeof r.quote!=='string' || !r.quote.trim()))))
      invalid('原页定位或逐字引文不完整',index);
  }
}

export async function apply(ctx) {
  const root=path.resolve(process.env.SLOPEKG_AGENT_WORKSPACE);
  const shape=JSON.parse(process.env.SLOPEKG_DELIVERY_SHAPE||'null');
  const audit=process.env.SLOPEKG_AGENT_TOOL_AUDIT;
  const record=entry=>fs.appendFile(audit,JSON.stringify({time:new Date().toISOString(),...entry})+'\n');
  ctx.tools.guard(exec=>ALLOWED.includes(exec.name)?undefined:'This recognition agent only has task-scoped document tools');
  const jsonOutput={schema:{type:'json'},render:(_args,value)=>[{type:'text',text:JSON.stringify(value)}]};
  function register(name,description,parameters,execute,output=jsonOutput,readOnly=true){
    ctx.tools.register(defineTool({name,description,parameters,output,isConcurrencySafe:()=>readOnly,
      async execute(args,exec){
        const callSeq=name==='view_image' ? exec.agent?.session?.events?.findLast(
          e=>e.type==='tool/call' && e.data.name===name && e.data.callId===exec.callId)?.seq : undefined;
        try{
          const result=await execute(args,exec);
          const page=name==='view_image'||name==='read_page';
          await record({tool:name,args,status:'ok',...(page ? {
            reading_mode:name==='read_page'?'ocr':'image',full_page:!result.crop,
            image_sha256:result.image_sha256, call_id:exec.callId,call_seq:callSeq,
            attachment_id:result.image?.attachmentId
          } : {})});
          if(page)delete result.image_sha256;
          return result;
        }
        catch(e){await record({tool:name,args,status:'error',error:String(e.message)});throw e;}
      }}));
  }
  const str=(description,required=true)=>({type:'string',...(required?{required:true}:{}),description});
  const integer=(description,required=false)=>({type:'integer',...(required?{required:true}:{}),description});
  register('list_files','List files in this task workspace. No access to other projects or personal DSH state.',
    {path:str('Relative directory; use . for root',false)},async a=>{
      const p=await confined(root,a.path||'.');
      return (await fs.readdir(p,{withFileTypes:true})).map(d=>({name:d.name,type:d.isSymbolicLink()?'link':d.isDirectory()?'directory':'file'}));
    });
  register('read_text','Read a UTF-8 text or JSON file with explicit line pagination. Original text is auxiliary; inspect page images for layout and tables.',
    {path:str('Workspace-relative file'),start_line:integer('1-based first line'),line_count:integer('Number of lines, at most 400')},async a=>{
      const p=await confined(root,a.path);const lines=(await fs.readFile(p,'utf8')).split(/\r?\n/);
      const start=a.start_line??1,count=a.line_count??200;
      if(start<1||count<1||count>400)throw Error('Invalid line range');
      return {path:a.path,total_lines:lines.length,start_line:start,lines:lines.slice(start-1,start-1+count),
        next_line:start-1+count<lines.length?start+count:null};
    });
  register('search_text','Literal search across the provided text files; returns matching lines and locations. Choose files from the manifest.',
    {query:str('Nonempty literal text'),paths:{type:'array',required:true,items:{type:'string'}},offset:integer('Result offset')},async a=>{
      if(!a.query||a.paths.length>100)throw Error('Invalid search');const matches=[];
      for(const file of a.paths){const p=await confined(root,file);const lines=(await fs.readFile(p,'utf8')).split(/\r?\n/);
        lines.forEach((line,i)=>{if(line.includes(a.query))matches.push({path:file,line:i+1,text:line});});}
      const offset=a.offset??0;if(offset<0)throw Error('Invalid offset');
      return {total:matches.length,matches:matches.slice(offset,offset+100),next_offset:offset+100<matches.length?offset+100:null};
    });
  register(textOnly?'read_page':'view_image',textOnly?'Read an original page through OCR. Returns text, not an image. OCR can misread tables, formulas and checkboxes; preserve uncertainty. Read each full selected page before crops.':'View an original page or a precise crop. Coordinates are pixels of the original file. Crop and enlarge as needed for dense tables, graph legends and formulas; no fixed reading order.',
    {path:str('Workspace-relative PNG/JPEG/WebP'),left:integer('Crop left pixel'),top:integer('Crop top pixel'),width:integer('Crop width'),height:integer('Crop height'),scale:{type:'number',description:'Optional crop enlargement, 1 to 4'}},async a=>{
      const p=await confined(root,a.path);const info=await sharp(p).metadata();let im=sharp(p);let renderedPath=a.path;
      const hasCrop=['left','top','width','height'].some(k=>a[k]!==undefined);
      if(hasCrop){if(!['left','top','width','height'].every(k=>Number.isInteger(a[k]))||a.left<0||a.top<0||a.width<1||a.height<1||a.left+a.width>info.width||a.top+a.height>info.height)throw Error('Invalid original-image crop rectangle');im=im.extract({left:a.left,top:a.top,width:a.width,height:a.height});}
      const scale=a.scale??1;if(scale<1||scale>4)throw Error('Scale must be 1 to 4');
      if(scale!==1)im=im.resize({width:Math.round((a.width??info.width)*scale)});
      const data=await im.png().toBuffer();
      const image_sha256=createHash('sha256').update(data).digest('hex');
      if(textOnly){
        const response=await fetch(process.env.DEEPSEEK_BASE_URL+'/ocr',{method:'POST',
          headers:{'Content-Type':'application/json',Authorization:'Bearer '+process.env.DEEPSEEK_API_KEY},
          body:JSON.stringify({png:data.toString('base64')}),signal:AbortSignal.timeout(610000)});
        const result=await response.json();if(!response.ok)throw Error(result.error?.message||'OCR failed');
        return {...result,image_sha256,path:a.path,original_width:info.width,original_height:info.height,
          crop:hasCrop?{left:a.left,top:a.top,width:a.width,height:a.height}:null};
      }
      if(hasCrop||scale!==1){renderedPath='scratch/crop-'+randomUUID()+'.png';const target=await confined(root,renderedPath,true);await fs.mkdir(path.dirname(target),{recursive:true});await fs.writeFile(target,data);}
      const ref=await ctx.attachments.saveImage({data,mediaType:'image/png',name:renderedPath});
      return {image_sha256,path:a.path,rendered_path:renderedPath,original_width:info.width,original_height:info.height,
        crop:hasCrop?{left:a.left,top:a.top,width:a.width,height:a.height}:null,image:ref};
    },textOnly?jsonOutput:{schema:{type:'json'},render:(_a,v)=>[{type:'text',text:JSON.stringify({...v,image:{...v.image}})},
      {type:'image',attachment:v.image}]});
  register('write_text','Write or append a complete text file under outputs/ or scratch/. Split large deliverables into explicit batches instead of truncating them.',
    {path:str('Output path'),text:str('Complete text for this write'),append:{type:'boolean'}},async a=>{
      const p=await confined(root,a.path,true);await fs.mkdir(path.dirname(p),{recursive:true});
      validateDeliveryWrite(shape,root,p,a.text,a.append);
      await fs.writeFile(p,a.text,{encoding:'utf8',flag:a.append?'a':'w'});return {path:a.path,bytes:Buffer.byteLength(a.text),append:!!a.append};
    },jsonOutput,false);
  register('write_json','Write a JSON artifact, or append records to JSONL. For facts.jsonl use jsonl=true and supply an array of complete facts; append=true retains previous batches. replace_ids=true corrects only the supplied existing ids without rewriting unrelated rows.',
    {path:str('Output path'),value:{type:'json',required:true},jsonl:{type:'boolean'},append:{type:'boolean'},replace_ids:{type:'boolean'}},async a=>{
      if(a.append&&!a.jsonl)throw Error('Append is only supported for JSONL');
      const p=await confined(root,a.path,true);await fs.mkdir(path.dirname(p),{recursive:true});
      const text=a.jsonl?(Array.isArray(a.value)?a.value:[a.value]).map(v=>JSON.stringify(v)).join('\n')+'\n':JSON.stringify(a.value,null,2)+'\n';
      validateDeliveryWrite(shape,root,p,text,a.append);
      if(a.replace_ids){
        if(a.append||!a.jsonl||p!==path.join(root,'outputs','facts.jsonl'))
          throw Error('replace_ids requires outputs/facts.jsonl, jsonl=true and append=false');
        return replaceFacts(p,a.value);
      }
      await fs.writeFile(p,text,{encoding:'utf8',flag:a.append?'a':'w'});
      const result={path:a.path,bytes:Buffer.byteLength(text),append:!!a.append};
      if(p===path.join(root,'outputs','coverage.json') && process.env.SLOPEKG_DELIVERY_CHECK_SCRIPT){
        const checked=await checkDelivery({python:process.env.SLOPEKG_RECOGNITION_PYTHON,
          script:process.env.SLOPEKG_DELIVERY_CHECK_SCRIPT,workspace:root,audit});
        if(checked.recognition?.checkpoint)result.checkpoint=checked.recognition.checkpoint;
      }
      return result;
    },jsonOutput,false);
  register('check_outputs','Check recognition deliverables and figure locations before storage in the slope library. Fix only issues supported by the original pages. Missing evidence and conflicts must remain explicit.',{},async()=>{
    const checked=await checkDelivery({python:process.env.SLOPEKG_RECOGNITION_PYTHON,
      script:process.env.SLOPEKG_DELIVERY_CHECK_SCRIPT,workspace:root,audit});
    await fs.writeFile(path.join(path.dirname(audit),'delivery-check.json'),JSON.stringify(checked,null,2)+'\n');
    return {...checked,receipt:'control/delivery-check.json'};
  },jsonOutput,false);
  const tools=ctx.tools.schemas().map(t=>t.name);
  if(ALLOWED.some(name=>!tools.includes(name)))throw Error('Required document tools are unavailable');
  await record({event:'registered',workspace:root,tools,allowed:ALLOWED,isolation:'curated tools; canonical-path checks; no arbitrary shell or code'});
}
