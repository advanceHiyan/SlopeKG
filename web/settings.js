(()=>{'use strict';
const $=id=>document.getElementById(id),{getJson,requestJson,escapeHtml:esc}=window.SlopeKGApi;
let state,editing;
function status(text,error=false){$('status').textContent=text;$('status').className=error?'error':'';}
function render(){
 renderKeys();
 $('tasks').innerHTML=state.tasks.map(t=>`<label>${esc(t.name)}<select id="task-${esc(t.id)}" data-task="${esc(t.id)}">${state.models.filter(m=>m.enabled&&!m.error&&m.tasks.includes(t.id)).map(m=>`<option value="${esc(m.id)}" ${m.id===t.model?'selected':''}>${esc(m.name)}</option>`).join('')}</select><small>${t.requires==='ocr'?'OCR 仅负责转写原页':t.requires==='vision_tools'?'需要 LLM + 图像输入和工具调用':t.requires==='vision'?'需要 LLM + 图像输入':t.requires==='tools'?'需要 LLM + 工具调用':'需要 LLM'}</small></label>`).join('');
 renderModels();
}
function renderModels(){
 const keys=state.deepseek_keys;
 const active=keys?.items.find(item=>item.id===keys.active);
 $('models').innerHTML=state.models.map(m=>`<article class="model-row"><div><strong>${esc(m.name||m.id)}</strong><span class="badge ${m.enabled?'':'off'}">${m.enabled?'已启用':'未启用'}</span><div class="model-meta">${esc(m.model)} · ${m.kind==='ocr'?'OCR':m.input_modalities.includes('image')?'图文 LLM':'纯文本 LLM'}${m.supports_tools?' · 工具调用':''}</div><div class="model-meta">${esc(m.base_url)} · ${m.deepseek_shared&&active?'使用 '+esc(active.name):m.credential_configured?'密钥已配置':'缺少密钥'}${m.error?' · '+esc(m.error):''}</div></div><button class="button secondary" data-edit="${esc(m.id)}">编辑</button></article>`).join('');
}
let renameId=null, keyBusy=false;
function keyNotice(text,error=false){
 $('keyNotice').textContent=text;
 $('keyNotice').classList.toggle('error',error);
}
function renderKeys(){
 const keys=state.deepseek_keys;
 if(!keys)return;
 $('deepseekKeys').hidden=false;
 $('keyList').innerHTML=keys.items.map(item=>`<div class="key-actions">
   <strong>${esc(item.name)}${item.id===keys.active?'<span class="badge">使用中</span>':''}</strong>
   <button class="button secondary small" type="button" data-rename="${esc(item.id)}">改名</button>
   ${item.id===keys.active?'':`<button class="button small" type="button" data-switch="${esc(item.id)}">切换使用</button>`}
   <button class="button danger small" type="button" data-delete="${esc(item.id)}">删除</button>
 </div>`).join('') || '<p>还没有密钥，首把密钥保存后自动启用。</p>';
}
function closeKeyForm(){
 $('keyForm').reset();
 $('keyForm').hidden=true;
 $('keyAdd').hidden=false;
 $('keyList').hidden=false;
 renameId=null;
}
function editKey(item){
 closeKeyForm();
 keyNotice('');
 renameId=item?.id||null;
 $('keyAdd').hidden=true;
 $('keyList').hidden=true;
 $('keyForm').hidden=false;
 $('keyName').value=item?.name||'';
 $('keyValueLabel').hidden=!!item;
 $('keyValue').disabled=!!item;
 $('keyValue').required=!item;
 $('keySave').textContent=item?'保存名称':'保存密钥';
 $('keyHint').textContent=item?'只修改名称，密钥保持不变。':
   (state.deepseek_keys.items.length?'保存后按名称切换，当前密钥保持不变。':'首把密钥保存后自动启用。');
 $('keyName').focus();
}
async function changeKey(body){
 if(keyBusy)return;
 keyBusy=true;
 const lock=busy=>{
   for(const el of $('deepseekKeys').querySelectorAll('button,input'))el.disabled=busy;
   $('keyValue').disabled=busy||!!renameId;
 };
 lock(true);
 keyNotice('正在保存…');
 try{
   const next=await requestJson('/api/settings/models',{method:'POST',body});
   state=next;
   closeKeyForm();
   renderKeys();
   renderModels();
   const keys=next.deepseek_keys, active=keys.items.find(k=>k.id===keys.active);
   const result=body.operation==='deepseek_delete'?'已从本项目删除密钥':body.operation==='deepseek_switch'?'已切换':body.operation==='deepseek_add'?'密钥已保存':'名称已保存';
   keyNotice(result+'。'+(active?'当前使用「'+active.name+'」。':'请切换到可用密钥。'));
 }catch(e){
   const known=/^(名称已使用|请填写|这把密钥已保存|未找到该密钥|请在运行服务的本机|Windows 无法保护|无法读写模型设置|无法读取已保存的 DeepSeek)/;
   keyNotice(known.test(e.message)&&!/sk-/i.test(e.message)?e.message:'操作未确认，请刷新查看当前使用的密钥。',true);
 }finally{
   lock(false);
   keyBusy=false;
 }
}
$('keyAdd').onclick=()=>editKey(null);
$('keyCancel').onclick=()=>{closeKeyForm();keyNotice('');};
$('keyList').onclick=e=>{
 const button=e.target.closest('button');
 if(!button||keyBusy)return;
 if(button.dataset.delete){
   const keys=state.deepseek_keys,item=keys.items.find(k=>k.id===button.dataset.delete);
   if(item.id===keys.active)return keyNotice('请先切换到其他密钥，再删除当前密钥。',true);
   if(window.confirm('确定从本项目删除「'+item.name+'」？\n本地密钥将被永久删除，仍使用它的任务可能中断。此操作不会在 DeepSeek 平台撤销密钥。')){
     changeKey({operation:'deepseek_delete',id:item.id,confirm_name:item.name});
   }
   return;
 }
 if(button.dataset.rename)editKey(state.deepseek_keys.items.find(k=>k.id===button.dataset.rename));
 if(button.dataset.switch)changeKey({operation:'deepseek_switch',id:button.dataset.switch});
};
$('keyForm').onsubmit=e=>{
 e.preventDefault();
 const name=$('keyName').value.trim();
 if(renameId)return changeKey({operation:'deepseek_rename',id:renameId,name});
 const api_key=$('keyValue').value.trim();
 $('keyValue').value='';
 return changeKey({operation:'deepseek_add',name,api_key});
};
window.addEventListener('pagehide',()=>{$('keyValue').value='';$('apiKey').value='';});
function updateModelKey(){
 const url=$('baseUrl').value.trim().replace(/\/+$/,'').toLowerCase();
 const shared=['https://api.deepseek.com','https://api.deepseek.com/v1'].includes(url);
 if(shared)$('apiKey').value='';
 $('modelKeyLabel').hidden=shared;
 $('sharedKeyNote').hidden=!shared;
 $('apiKey').disabled=shared;
 $('apiKey').required=!shared&&(!editing?.credential_configured||url!==editing.base_url.toLowerCase().replace(/\/+$/,''));
}
$('baseUrl').oninput=updateModelKey;
function open(id){editing=state.models.find(m=>m.id===id);const m=editing||{enabled:true,kind:'llm',input_modalities:['text'],supports_tools:false,context_window:'',max_output_tokens:'',output_budget:'fixed',token_parameter:'max_tokens'};
 $('editorTitle').textContent=editing?'编辑模型':'添加模型';$('modelId').value=id||'';$('modelId').disabled=!!editing;
 for(const [element,key] of Object.entries({modelName:'name',providerModel:'model',baseUrl:'base_url',kind:'kind',contextWindow:'context_window',budget:'output_budget',maxTokens:'max_output_tokens',tokenParameter:'token_parameter'}))$(element).value=m[key]??'';
 $('enabled').checked=m.enabled;$('imageInput').checked=m.input_modalities.includes('image');$('toolsInput').checked=m.supports_tools;$('privateHttp').checked=m.allow_private_http;
 $('requestOptions').value=JSON.stringify(m.request_options||{},null,2);$('apiKey').value='';updateModelKey();$('editorError').textContent='';$('advanced').open=!editing;$('editor').showModal();
}
async function load(){state=await getJson('/api/settings/models');render();}
$('models').onclick=e=>{const b=e.target.closest('[data-edit]');if(b)open(b.dataset.edit);};$('addModel').onclick=()=>open('');$('closeEditor').onclick=()=>{$('apiKey').value='';$('editor').close();};
$('kind').onchange=()=>{if($('kind').value==='ocr'){$('imageInput').checked=true;$('toolsInput').checked=false;}};
$('saveTasks').onclick=async()=>{const b=$('saveTasks');b.disabled=true;try{const bindings=Object.fromEntries([...document.querySelectorAll('[data-task]')].map(s=>[s.dataset.task,s.value]));state=await requestJson('/api/settings/models',{method:'POST',body:{operation:'bindings',bindings}});render();status('任务模型已保存。新任务将使用这些配置。');}catch(e){status(e.message,true);}finally{b.disabled=false;}};
$('modelForm').onsubmit=async e=>{e.preventDefault();$('saveModel').disabled=true;try{const m={name:$('modelName').value.trim(),model:$('providerModel').value.trim(),base_url:$('baseUrl').value.trim().replace(/\/$/,''),kind:$('kind').value,enabled:$('enabled').checked,input_modalities:$('imageInput').checked?['text','image']:['text'],supports_tools:$('toolsInput').checked,context_window:Number($('contextWindow').value),output_budget:$('budget').value,max_output_tokens:Number($('maxTokens').value),token_parameter:$('tokenParameter').value,allow_private_http:$('privateHttp').checked,request_options:JSON.parse($('requestOptions').value)};
 state=await requestJson('/api/settings/models',{method:'POST',body:{operation:'model',id:$('modelId').value.trim(),model:m,api_key:$('apiKey').value}});$('apiKey').value='';$('editor').close();render();status('模型配置已保存。');}catch(e){$('editorError').textContent=e.message;}finally{$('saveModel').disabled=false;}};
load().catch(e=>status('加载失败：'+e.message,true));})();

(function () {
  'use strict';
  const $=id=>document.getElementById(id);
  const {getJson,requestJson,escapeHtml:esc}=window.SlopeKGApi;
  const panel=$('attribute-descriptions'), form=$('descriptionForm'), select=$('descriptionField');
  const edit=$('descriptionText'), search=$('descriptionSearch'), actor=$('descriptionActor');
  const retry=$('descriptionRetry'), save=$('descriptionSave'), reset=$('descriptionReset');
  const drafts=new Map();
  let contract, field, busy=false, conflict=false;

  function status(message,error=false) {
    $('descriptionStatus').textContent=message;
    $('descriptionStatus').classList.toggle('error',error);
  }
  function lock(value) {
    busy=value;
    panel.setAttribute('aria-busy',String(value));
    for (const input of [search,select,edit,actor,retry]) input.disabled=value;
    actions();
  }
  function actions() {
    const dirty=field && edit.value.trim()!==(field.description || '');
    save.disabled=busy || conflict || !dirty || !edit.value.trim();
    reset.disabled=busy || !dirty;
  }
  function preview() {
    const description=edit.value.trim();
    $('descriptionHuman').innerHTML=window.SlopeKGAttributes.fieldHelp({...field,description});
    $('descriptionModel').textContent=description || '未填写';
    $('descriptionCurrent').hidden=description===(field.description || '');
    $('descriptionCurrent').textContent='当前已保存　'+(field.description || '未填写');
    $('descriptionLimit').textContent=edit.value.length+' / 500 字';
    actions();
  }
  function choose() {
    field=contract.fields.find(f=>f.code===select.value);
    form.hidden=!field;
    if (!field) { status('没有找到匹配的属性，请更换关键词。');return; }
    const code=field.code;
    edit.value=drafts.get(code) ?? field.description ?? '';
    $('descriptionTitle').textContent=[field.section_label,field.label_path || field.label].filter(Boolean).join(' · ');
    preview();
    const changes=(contract.description_changes || []).filter(entry=>entry.field_code===code);
    $('descriptionLog').hidden=!changes.length;
    $('descriptionChanges').innerHTML=changes.map(entry=>`<article><strong>${esc(entry.actor)}</strong> · ${esc(new Date(entry.at).toLocaleString('zh-CN'))}
      <p>修改前　${esc(entry.before || '未填写')}</p><p>修改后　${esc(entry.after || '未填写')}</p></article>`).join('');
    if (!conflict) status(drafts.size ? '本页保留了 '+drafts.size+' 项未保存的编辑。' : '');
  }
  function options(preferred) {
    const term=search.value.trim().toLowerCase();
    const groups=new Map();
    for (const spec of contract.fields) {
      const group=spec.section_label || '其他属性';
      const title=spec.label_path || spec.label;
      if (!`${group} ${title} ${spec.code}`.toLowerCase().includes(term)) continue;
      if (!groups.has(group)) groups.set(group,[]);
      groups.get(group).push(`<option value="${esc(spec.code)}"${spec.code===preferred?' selected':''}>${esc(title)}${drafts.has(spec.code)?' · 未保存':''}</option>`);
    }
    select.innerHTML=[...groups].map(([key,items])=>`<optgroup label="${esc(key)}">${items.join('')}</optgroup>`).join('');
    choose();
  }
  function render(result,preferred) {
    const next=result.compiled_contract;
    if (!next?.fields?.length) throw new Error('未读取到属性定义，请重试。');
    contract=next;
    $('descriptionEditor').hidden=false;
    $('descriptionCount').textContent=contract.fields.length+' 个字段';
    $('descriptionCount').hidden=false;
    retry.hidden=true;
    options(preferred);
  }
  async function load() {
    if (busy) return;
    lock(true);
    status('正在读取属性说明…');
    try {
      const latest=await getJson('/api/attribute-dictionary');
      const restored=drafts.size>0;
      render(latest,field?.code || new URLSearchParams(location.search).get('field'));
      conflict=false;
      if (restored) {
        status('已刷新并保留输入。请与当前说明对照后再保存。');
      }
    } catch (e) {
      status(e.message,true);
      retry.hidden=false;
    } finally {lock(false);}
  }
  panel.addEventListener('toggle',()=>{if (panel.open && !contract) load();});
  const reveal=()=>{
    if (location.hash==='#attribute-descriptions') {
      panel.open=true;
      panel.scrollIntoView?.({block:'start'});
    }
  };
  window.addEventListener('hashchange',reveal);
  reveal();
  retry.onclick=load;
  select.onchange=choose;
  search.oninput=()=>options(field?.code);
  edit.oninput=()=>{
    if (edit.value.trim()===(field.description || '')) drafts.delete(field.code);
    else drafts.set(field.code,edit.value);
    select.selectedOptions[0].textContent=(field.label_path || field.label)+(drafts.has(field.code)?' · 未保存':'');
    if (!conflict) status(drafts.size ? '本页保留了 '+drafts.size+' 项未保存的编辑。' : '');
    preview();
  };
  reset.onclick=()=>{ drafts.delete(field.code);options(field.code); };
  form.onsubmit=async event=>{
    event.preventDefault();
    if (!field || save.disabled || !form.reportValidity()) return;
    if (!actor.value.trim()) { status('请填写修改人。',true);return; }
    const body={field_code:field.code,description:edit.value.trim(),revision:field.description_revision,actor:actor.value.trim()};
    lock(true);
    status('正在保存说明…');
    try {
      const result=await requestJson('/api/settings/attribute-descriptions',{method:'POST',body});
      drafts.delete(body.field_code);
      render(result,body.field_code);
      status('说明已保存，重新打开档案和新启动的识别任务将使用这份说明。');
    } catch (e) {
      conflict=e.status===409;
      retry.hidden=!conflict;
      retry.textContent='刷新并保留输入';
      status(conflict?'说明已有更新，请刷新后对照最新内容。':e.message,true);
    } finally { lock(false); }
  };
})();
