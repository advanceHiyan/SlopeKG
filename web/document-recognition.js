(function () {
  'use strict';
  const {getJson, escapeHtml:esc}=window.SlopeKGApi, el=id=>document.getElementById(id), selected=new Set();
  let profiles=[], files=[], busy=false, sending=false, offset=0, generation=0, timer;
  let pinnedJob=new URL(location.href).searchParams.get('job')||'';
  let pollFlight=false,pollAgain=false,pollRevision=0;
  const stateNames={not_generated:'尚未生成',running:'执行中',prepared:'本地准备完成',completed:'处理结束',partial:'部分完成',failed:'失败',reconstructed:'原页已读取',archived_without_interpretation:'图纸已按整页归档，未发送给模型'};
  const factNames={pending:'待核对',rejected:'已拒绝',source_aligned:'原文匹配 · 待人工核对',model_supported:'页面识别 · 待人工核对'};
  function error(message=''){el('error').textContent=message;el('error').hidden=!message;}
  function actions(){const blocked=busy||sending;el('prepare').disabled=blocked||!selected.size||!profiles.some(p=>p.id===el('model').value);el('run').disabled=el('prepare').disabled;for(const i of el('files').querySelectorAll('input'))i.disabled=blocked;el('model').disabled=el('maxCalls').disabled=blocked;}
  function renderFiles(){const q=el('searchFiles').value.toLowerCase();el('files').innerHTML=files.filter(f=>f.path.toLowerCase().includes(q)).map(f=>`<label class="recognition-file"><input type="checkbox" value="${esc(f.source_ref||f.path)}" ${selected.has(f.source_ref||f.path)?'checked':''}><span>${esc(f.path)}</span></label>`).join('')||'没有匹配的PDF';actions();}
  function endpoint(){const p=profiles.find(p=>p.id===el('model').value);el('endpoint').textContent=p?`${p.model} · ${p.endpoint}`:'模型列表暂不可读';actions();}
  async function catalog(){try{const [a,b]=await Promise.all([getJson('/api/recognition/profiles'),getJson('/api/recognition/documents')]);profiles=(a.profiles||[]).filter(p=>(p.tasks||['document']).includes('document'));files=b.documents||[];const old=el('model').value;for(const p of selected)if(!files.some(f=>(f.source_ref||f.path)===p))selected.delete(p);el('model').innerHTML=profiles.map(p=>`<option value="${esc(p.id)}">${esc(p.name)} · ${esc(p.model)}</option>`).join('');el('model').value=profiles.some(p=>p.id===old)?old:profiles.some(p=>p.id===a.defaults?.document)?a.defaults.document:profiles[0]?.id||'';endpoint();renderFiles();}catch(e){profiles=[];files=[];el('model').innerHTML='';renderFiles();endpoint();error(e.message);}}
  function renderSummary(data){
    const summary=data.summary||{}, archived=Number(summary.archived_sheet_pages||0);
    const onlySheets=archived>0&&archived===summary.pages;
    const status=data.processing_status==='prepared'&&!onlySheets?'资料已准备，点击“开始整读”进行识别。':stateNames[data.processing_status]||'尚未生成';
    el('note').textContent=archived?`${status} 本次共 ${summary.pages} 页，其中 ${archived} 页图纸只归档，不发送给模型。可在“原始页面”中查看。`:status;
    el('metrics').innerHTML=[['facts','条识别结果'],['pending','条待核对']].map(([k,n])=>`<div class="metric-card"><strong>${esc(summary[k]||0)}</strong><span>${n}</span></div>`).join('');
  }
  function renderRecord({document_id,record}){
    const r=typeof record==='object'&&record!==null?record:{error:record};
    const stage=el('stage').value, isPage=stage==='pages'&&Number.isInteger(r.page);
    const title=isPage?[`第 ${r.page} 页`,r.caption,r.bookmark&&`PDF 书签 ${r.bookmark}`]:
      [r.subject||r.name||r.id||r.stage||'记录',r.field,r.value,r.unit];
    const query={route:'document',run:'live',document:document_id};
    const preview=isPage?`<a class="button ghost" target="_blank" rel="noopener" href="/api/recognition-debug/page.png?${new URLSearchParams({...query,page:r.page})}">查看原页</a>`:'';
    const debug=new URLSearchParams({...query,stage:['facts','claims','blocks','groups'].includes(stage)?stage:'input',q:r.id||''});
    return `<article><strong>${esc(title.filter(Boolean).join(' · '))}</strong><p>${esc(factNames[r.status]||stateNames[r.status]||r.status||'')}</p>${preview}${r.text?`<div class="source">${esc(r.text)}</div>`:''}<details><summary>完整记录与来源</summary><a class="button ghost" href="./recognition-debug.html?${debug}">查看处理过程</a><pre>${esc(JSON.stringify(r,null,2))}</pre></details></article>`;
  }
  async function results(){if(pinnedJob){el('note').textContent='当前定位指定任务；识别结果请从上方识别任务列表打开。';el('metrics').textContent='';el('records').textContent='';el('pageInfo').textContent='';el('prev').disabled=el('next').disabled=true;return;}const seq=++generation;try{const d=await getJson(`/api/document-recognition?document=${encodeURIComponent(el('document').value)}&stage=${el('stage').value}&offset=${offset}&limit=30`);if(seq!==generation)return;const old=el('document').value;el('document').innerHTML='<option value="">全部文档</option>'+(d.documents||[]).map(v=>`<option value="${esc(v.id)}">${esc(v.name)} · ${esc(stateNames[v.status]||v.status)}</option>`).join('');el('document').value=old;renderSummary(d);el('records').innerHTML=(d.rows||[]).map(renderRecord).join('')||'<p>当前没有符合筛选条件的记录。</p>';el('pageInfo').textContent=`${d.count?offset+1:0}～${Math.min(offset+30,d.count||0)} / ${d.count||0}`;el('prev').disabled=!offset;el('next').disabled=offset+30>=(d.count||0);}catch(e){if(seq!==generation)return;el('records').textContent='结果暂不可读';el('metrics').textContent='';el('prev').disabled=el('next').disabled=true;error(e.message);}}
  async function poll(){
    if(pollFlight){pollAgain=true;return;}
    clearTimeout(timer);pollFlight=true;const seq=pollRevision;
    try{
      const latest=await getJson('/api/pipeline/jobs/latest');if(seq!==pollRevision)return;
      busy=['running','queued'].includes(latest.status);actions();
      let j=latest;
      if(pinnedJob){
        try{j=await getJson('/api/pipeline/jobs/'+encodeURIComponent(pinnedJob));}
        catch(e){if(seq!==pollRevision)return;if(e.status!==404)throw e;el('job').textContent='指定任务已不存在，请从任务列表选择其他记录。';await results();if(busy)timer=setTimeout(poll,1500);return;}
        if(seq!==pollRevision)return;
      }
      busy=busy||['running','queued'].includes(j.status);
      const own=j.options?.recognizer==='document';
      el('job').textContent=j.status==='none'?'暂无任务':own?(j.error||j.message||j.status):pinnedJob?'该链接不是整读任务，请从对应路线打开。':busy?'其他识别任务正在运行':'暂无整读任务在运行';
      actions();if(busy)timer=setTimeout(poll,1500);
      if(pinnedJob||!busy||!own)await results();
    }catch(e){if(seq===pollRevision){error(e.message);timer=setTimeout(poll,5000);}}
    finally{pollFlight=false;if(pollAgain){pollAgain=false;poll();}}
  }
  async function start(prepareOnly){if(busy||sending)return;sending=true;pollRevision++;actions();error();try{const cap=Number(el('maxCalls').value);if(!Number.isInteger(cap)||cap<1||cap>10000)throw Error('调用上限须为1～10000的整数');const response=await fetch('/api/pipeline/jobs',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({recognizer:'document',input_pdfs:[...selected],model_profile:el('model').value,prepare_only:prepareOnly,allow_external:!prepareOnly,document_settings:{max_calls:cap,record_model_inputs:true}})});const job=await response.json();if(!response.ok&&response.status!==409)throw Error(job.error||`HTTP ${response.status}`);if(response.status===409)error('已有任务运行，正在显示其进度。');pinnedJob='';const url=new URL(location.href);url.searchParams.delete('job');history.replaceState(null,'',url);await poll();}catch(e){error(e.message);}finally{sending=false;actions();}}
  el('files').addEventListener('change',e=>{if(e.target.type==='checkbox'){if(e.target.checked)selected.add(e.target.value);else selected.delete(e.target.value);actions();}});
  el('searchFiles').addEventListener('input',renderFiles);el('model').addEventListener('change',()=>{endpoint();});
  el('prepare').onclick=()=>start(true);el('run').onclick=()=>start(false);el('refresh').onclick=()=>{catalog();poll();};
  for(const id of ['stage','document'])el(id).onchange=()=>{offset=0;results();};el('prev').onclick=()=>{offset=Math.max(0,offset-30);results();};el('next').onclick=()=>{offset+=30;results();};
  catalog();poll();
})();
