(()=>{'use strict';
const $=id=>document.getElementById(id),{getJson,requestJson,escapeHtml:esc}=window.SlopeKGApi;
let state,editing;
function status(text,error=false){$('status').textContent=text;$('status').className=error?'error':'';}
function render(){
 $('tasks').innerHTML=state.tasks.map(t=>`<label>${esc(t.name)}<select id="task-${esc(t.id)}" data-task="${esc(t.id)}">${state.models.filter(m=>m.enabled&&!m.error&&m.tasks.includes(t.id)).map(m=>`<option value="${esc(m.id)}" ${m.id===t.model?'selected':''}>${esc(m.name)}</option>`).join('')}</select><small>${t.requires==='ocr'?'OCR 仅负责转写原页':t.requires==='vision'?'需要 LLM + 图像输入':t.requires==='tools'?'需要 LLM + 工具调用':'需要 LLM'}</small></label>`).join('');
 $('models').innerHTML=state.models.map(m=>`<article class="model-row"><div><strong>${esc(m.name||m.id)}</strong><span class="badge ${m.enabled?'':'off'}">${m.enabled?'已启用':'未启用'}</span><div class="model-meta">${esc(m.model)} · ${m.kind==='ocr'?'OCR':m.input_modalities.includes('image')?'图文 LLM':'纯文本 LLM'}${m.supports_tools?' · 工具调用':''}</div><div class="model-meta">${esc(m.base_url)} · ${m.credential_configured?'密钥已配置':'缺少密钥'}${m.error?' · '+esc(m.error):''}</div></div><button class="button secondary" data-edit="${esc(m.id)}">编辑</button></article>`).join('');
}
function open(id){editing=state.models.find(m=>m.id===id);const m=editing||{enabled:true,kind:'llm',input_modalities:['text'],supports_tools:false,context_window:'',max_output_tokens:'',output_budget:'fixed',token_parameter:'max_tokens'};
 $('editorTitle').textContent=editing?'编辑模型':'添加模型';$('modelId').value=id||'';$('modelId').disabled=!!editing;
 for(const [element,key] of Object.entries({modelName:'name',providerModel:'model',baseUrl:'base_url',kind:'kind',contextWindow:'context_window',budget:'output_budget',maxTokens:'max_output_tokens',tokenParameter:'token_parameter'}))$(element).value=m[key]??'';
 $('enabled').checked=m.enabled;$('imageInput').checked=m.input_modalities.includes('image');$('toolsInput').checked=m.supports_tools;$('privateHttp').checked=m.allow_private_http;
 $('requestOptions').value=JSON.stringify(m.request_options||{},null,2);$('apiKey').value='';$('apiKey').required=!m.credential_configured;$('editorError').textContent='';$('advanced').open=!editing;$('editor').showModal();
}
async function load(){state=await getJson('/api/settings/models');render();}
$('models').onclick=e=>{const b=e.target.closest('[data-edit]');if(b)open(b.dataset.edit);};$('addModel').onclick=()=>open('');$('closeEditor').onclick=()=>{$('apiKey').value='';$('editor').close();};
$('kind').onchange=()=>{if($('kind').value==='ocr'){$('imageInput').checked=true;$('toolsInput').checked=false;}};
$('saveTasks').onclick=async()=>{const b=$('saveTasks');b.disabled=true;try{const bindings=Object.fromEntries([...document.querySelectorAll('[data-task]')].map(s=>[s.dataset.task,s.value]));state=await requestJson('/api/settings/models',{method:'POST',body:{operation:'bindings',bindings}});render();status('任务模型已保存。新任务将使用这些配置。');}catch(e){status(e.message,true);}finally{b.disabled=false;}};
$('modelForm').onsubmit=async e=>{e.preventDefault();$('saveModel').disabled=true;try{const m={name:$('modelName').value.trim(),model:$('providerModel').value.trim(),base_url:$('baseUrl').value.trim().replace(/\/$/,''),kind:$('kind').value,enabled:$('enabled').checked,input_modalities:$('imageInput').checked?['text','image']:['text'],supports_tools:$('toolsInput').checked,context_window:Number($('contextWindow').value),output_budget:$('budget').value,max_output_tokens:Number($('maxTokens').value),token_parameter:$('tokenParameter').value,allow_private_http:$('privateHttp').checked,request_options:JSON.parse($('requestOptions').value)};
 state=await requestJson('/api/settings/models',{method:'POST',body:{operation:'model',id:$('modelId').value.trim(),model:m,api_key:$('apiKey').value}});$('apiKey').value='';$('editor').close();render();status('模型配置已保存。');}catch(e){$('editorError').textContent=e.message;}finally{$('saveModel').disabled=false;}};
load().catch(e=>status('加载失败：'+e.message,true));})();
