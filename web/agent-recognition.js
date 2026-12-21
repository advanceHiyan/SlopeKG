(function(){
  'use strict';
  const {getJson,requestJson,escapeHtml:esc}=window.SlopeKGApi,$=id=>document.getElementById(id);
  const stateNames={queued:'排队中',interrupted:'已中断',preparing:'准备资料',running:'正在识别',stopping:'正在停止',cancelled:'已停止',prepared:'资料已准备',ready:'预检通过',completed:'已完成',partial:'部分完成',failed:'失败',not_generated:'新任务'};
  const toolNames={list_files:'查看工作区文件',read_text:'读取资料文字',search_text:'搜索证据',view_image:'查看原图或裁图',read_page:'OCR 读取原页',write_text:'写入识别报告',write_json:'保存结构化结果',check_outputs:'检查交付文件'};
  const query=new URLSearchParams(location.search);
  // A historical record link targets the sidebar. Do not overwrite it with the newest agent run.
  if(query.get('record_kind')==='task' && query.get('record_id') && !query.has('run')) query.set('new','1');
  if(!location.search){try{const saved=JSON.parse(sessionStorage.getItem('slopekg-agent-context')||'{}');if(saved.url){const u=new URL(saved.url,location.href);for(const [k,v] of u.searchParams)query.set(k,v);}}catch(_){}}
  const selected=new Set(query.getAll('file'));let profiles=[],files=[],runs=[],runId=query.get('run')||'',draft=query.get('new')==='1',tab=['chat','trace','results','calls','library'].includes(query.get('tab'))?query.get('tab'):'auto',resultStage=['facts','objects','coverage','errors'].includes(query.get('stage'))?query.get('stage'):'facts',documentId=query.get('document')||query.get('document_id')||'',offset=Math.max(0,Number(query.get('offset'))||0),traceOffset=-1;
  let sourceToRestore=query.get('source')||'',pageToRestore=Number(query.get('page'))||0,restoreScroll=true;
  function taskUrl(){const q=targetParams({run:runId,tab,stage:resultStage,document:documentId,offset:String(offset)});if($('pageSelect').value)q.set('source',$('pageSelect').value);if(!document.querySelector('.workspace').classList.contains('evidence-hidden'))q.set('evidence','1');return '/web/pdf-ingestion.html?'+q;}
  function remember() {
    if (draft || !runId) return;
    const url = taskUrl()+(jobId?'&job='+encodeURIComponent(jobId):'');
    const links = document.querySelectorAll('.app-nav a[aria-current="location"], .method-nav a:not(.active), .sidebar-bottom a[href*="recognition-debug.html"]');
    for (const a of links) a.href = window.SlopeKGNav.withReturn(a.href, url);
    historyReplace(url);
    try { sessionStorage.setItem('slopekg-agent-context', JSON.stringify({ url })); } catch (_) {}
  }
  function taskLink(url){return window.SlopeKGNav.withReturn(url,taskUrl());}
  function saveScroll(){if(!runId)return;try{sessionStorage.setItem('slopekg-agent-scroll:'+runId+':'+tab,String($('feed').scrollTop));}catch(_){}}
  let current={},workspace={},busy=false,sending=false,revision=0,detailRevision=0,timer,signature='',loadedImage='',globalJob={},blockingJob={};
  let jobId=query.get('job')||'',pendingStart=jobId&&runId?{jobId,runId}:null,resumeError='',jobWarning='';
  const active=s=>['preparing','running','stopping'].includes(s);
  const number=v=>Number(v||0).toLocaleString('zh-CN');
  const shortDate=v=>v?new Date(v).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}):'';
  const artifact=(p,id=runId)=>{
    const page=workspace.pages?.find(item=>item.archived_sheet&&item.path===p);
    if(page)return '/api/recognition-debug/page.png?'+new URLSearchParams({route:'agent',run:id,document:page.document_id,page:page.page});
    return '/api/agent-recognition/artifact?'+new URLSearchParams({run:id,path:p});
  };
  const archiveReady=()=>current.processing_status==='completed'&&current.summary?.archived_sheet_pages>0;
  const label=p=>p.split(/[\\/]/).pop();
  function error(message=''){ $('error').textContent=message;$('error').hidden=!message; }
  // Carry the chosen dossier through page selection, recognition and adoption.
  let targetSlope=query.get('slope_id')||'';
  function targetParams(values={}) {
    const q=new URLSearchParams(values);
    if(targetSlope)q.set('slope_id',targetSlope);
    return q;
  }
  function reviewLink(source=null) {
    const q=targetParams(source?.id?{snapshot_id:source.id}:{run:runId,route:'agent'});
    if(!source?.id && documentId)q.set('document_id',documentId);
    return taskLink('./slope-review.html?'+q);
  }
  function libraryEntry() {
    if(current.read_only)return {state:current.resume_issue};
    const receipt=current.slope_library,summary=current.summary || {};
    if(current.processing_status!=='completed')return {state:'完成识别后可核对填表结果'};
    if(receipt?.run_id && receipt.run_id!==runId || receipt?.route && receipt.route!=='agent')
      return {state:'保存记录与本任务不一致，请刷新后重新打开。'};
    const all=receipt?.snapshots || [];
    const docs=all.filter(doc=>!documentId || doc.document_id===documentId);
    const source=docs.length===1?docs[0]:null;
    const file=(current.documents || []).find(doc=>doc.id===documentId);
    const errors=(receipt?.errors || []).filter(e=>!documentId || e.document_id===documentId);
    if(documentId && !source && (!file || (all.length && (!errors.length || receipt.cleaned))))
      return {state:'没有找到所选资料，请重新选择文件。'};
    const retry=errors.length && !receipt.cleaned;
    const scope={docs,errors:retry?errors:[]};
    const count=key=>{
      if(source?.[key]!=null)return source[key];
      if(documentId)return undefined;
      if(receipt?.counts?.[key]!=null)return receipt.counts[key];
      if(docs.length && docs.every(doc=>doc[key]!=null))return docs.reduce((sum,doc)=>sum+doc[key],0);
    };
    const total=count('recognized_slopes'),linked=count('linked_slopes'),adopted=count('adopted_fields');
    const onlySheets=archiveReady() && !summary.facts && !summary.objects;
    const onlySources=onlySheets || summary.facts && summary.facts===summary.source_notes && !summary.objects;
    if(retry)return {...scope,state:'部分原件保存失败，可重试。',href:reviewLink(),label:'重试保存来源 →'};
    if(total===0){
      const state='没有明确的边坡，可查阅资料与图片。';
      if(source)return {...scope,state,original:true,href:sourceLink(source),label:'查看资料与图片 →'};
      if(docs.length)return {...scope,state,list:true,label:'查看资料与图片 →'};
    }
    const saved=source?.id;
    const state=total ? ['识别到 '+total+' 处候选边坡',linked!=null && '已关联 '+linked+' 处',
      adopted!=null && '已采用 '+adopted+' 项'].filter(Boolean).join(' · ') :
      onlySheets?'工程图仅归档，未提取图内数据。':
      onlySources?'本次只有背景资料，没有可采用的边坡属性。':
      summary.facts || summary.objects || docs.length?'识别结果已保存在任务。打开核对表会保存来源，确认采用后才写入档案。':'本次没有可核对的属性。';
    if(!summary.facts && !summary.objects && !archiveReady() && !docs.length)return {state};
    return {...scope,state,href:reviewLink(saved?source:null),label:onlySources?'保存并查看来源 →':
      adopted?'查看采用情况与差异 →':targetSlope?'与已有档案对照 →':'核对填表结果 →'};
  }
  function sourceLink(source){
    return taskLink('./slope-library.html?'+new URLSearchParams({snapshot_id:source.id}));
  }
  function libraryActions() {
    const {state,href,label,list}=libraryEntry();
    const status=$('finishedActions').querySelector('span');
    status.textContent=state;
    status.hidden=current.read_only||tab==='library';
    $('nextLibrary').hidden=(!href && !list)||tab==='library';
    $('nextLibrary').textContent=label||'核对填表结果 →';
  }
  function openLibrary(){
    const entry=libraryEntry();
    if(entry.list)document.querySelector('[data-tab="library"]').click();
    else if(entry.href)location.href=entry.href;
  }

  function rich(text){return esc(text).replace(/^#{1,6} (.+)$/gm,'<h3>$1</h3>').replace(/\*\*([^*\n]+)\*\*/g,'<strong>$1</strong>').replace(/`([^`\n]+)`/g,'<code>$1</code>');}
  // 后台忙时始终锁住提交，只有其他任务占用时才提示等待。
  function waitingForOtherJob(){
    return busy && (draft || !runId || blockingJob.run_id!==runId);
  }
  function updateActions(){
    const blocked=busy||sending,hasModel=profiles.some(p=>p.id===$('model').value);
    $('run').disabled=blocked||!selected.size||!hasModel;
    $('prepare').disabled=blocked||!selected.size||!hasModel;
    $('archiveSheets').disabled=$('instruction').disabled=$('model').disabled=$('chooseFiles').disabled=blocked;
    $('selectedCount').textContent=selected.size?`(${selected.size})`:'';$('dialogCount').textContent=`已选 ${selected.size} 份`;
    $('selectedChips').innerHTML=[...selected].map(p=>{const file=files.find(f=>(f.source_ref||f.path)===p);return `<span class="chip" title="${esc(file?.path||p)}">▤ ${esc(label(file?.path||p))}</span>`;}).join('');
    document.querySelectorAll('[data-choose]').forEach(button=>button.disabled=blocked);
    let hint=$('composerBusy');
    if(!hint){hint=document.createElement('p');hint.id='composerBusy';hint.className='error-banner';hint.setAttribute('role','status');$('taskComposer').prepend(hint);}
    const waiting=waitingForOtherJob();
    hint.hidden=!waiting;hint.innerHTML=waiting?busyMessage():'';
    const running=active(current.processing_status)&&!draft;$('runningBar').hidden=!running;
    $('stop').disabled=sending||!!pendingStart||!runId||current.processing_status==='stopping';
  }
  // Local receipts are tied to the exact managed file and content, never a basename.
  const uploads=new Map();
  function receiptFor(key){
    try {return uploads.get(key)||JSON.parse(localStorage.getItem('slopekg:upload:'+key));}
    catch {return uploads.get(key);}
  }
  function rememberUpload(f){
    if(!f.source_document_id || !f.source_sha256)return;
    const key=f.source_document_id+'@'+f.source_sha256;
    const receipt={original_name:f.original_name,time:new Date().toLocaleString()};
    uploads.set(key,receipt);
    try {localStorage.setItem('slopekg:upload:'+key,JSON.stringify(receipt));} catch {}
  }
  const family=f=>(f.name||label(f.path)).toLowerCase().replace(/_\d+(?=\.pdf$)/,'');
  function renderFiles(){
    const q=$('searchFiles').value.toLowerCase();
    const groups=new Map();
    for(const f of files) {
      if(!groups.has(family(f)))groups.set(family(f),[]);
      groups.get(family(f)).push(f);
    }
    $('files').innerHTML=files.filter(f=>f.path.toLowerCase().includes(q)).map(f=>{
      const key=f.source_ref||f.path, peers=groups.get(family(f)), hash=f.source_sha256;
      const equal=hash?peers.filter(x=>x!==f && x.source_sha256===hash).length:0;
      const different=hash && peers.some(x=>x.source_sha256 && x.source_sha256!==hash);
      const comparison=peers.length>1?[equal && '与另 '+equal+' 份内容相同',different && '有同名或近名文件内容不同',
        peers.some(x=>!x.source_sha256) && '部分指纹未知'].filter(Boolean).join(' · '):'';
      const directory=f.path.split(/[\\/]/).slice(0,-1).join('/') || '原件根目录';
      const receipt=receiptFor(key);
      return `<div class="pick-file"><div class="pick-info">
        <label><input type="checkbox" value="${esc(key)}" ${selected.has(key)?'checked':''}><span>${esc(f.name||label(f.path))}</span></label>
        <small>${esc(directory)} · ${f.pages?esc(f.pages)+' 页':'页数未知'}${hash?' · SHA-256 '+esc(hash.slice(0,12)):''}</small>
        ${comparison?`<strong>${esc(comparison)}</strong>`:''}
        <details><summary>上传与登记记录</summary>
          ${receipt?`<p>本浏览器上传 · ${esc(receipt.original_name)} · ${esc(receipt.time)}</p>`:'<p>本浏览器没有上传回执，以下为资料登记记录。</p>'}
          ${(f.versions||[{path:f.path,sha256:hash}]).map(v=>`<p>${v.sha256===hash?'当前':'历史'} · ${esc(v.path)}<br>SHA-256 ${esc(v.sha256||'未知')}</p>`).join('')}
        </details></div><button type="button" data-preview-pdf="${esc(f.path)}">预览</button></div>`;
    }).join('')||'<p class="muted">没有匹配的 PDF，可上传资料。</p>';
    updateActions();
  }
  function endpoint(){const p=profiles.find(p=>p.id===$('model').value);$('endpoint').textContent=p?`${p.model} · ${(p.input_modalities||['text','image']).includes('image')?'直接读图':'纯文本推理 + 设置中的 OCR 读页'} · ${p.endpoint}`:'模型列表暂不可读';updateActions();}
  async function catalog(){const [a,b]=await Promise.all([getJson('/api/recognition/profiles'),getJson('/api/recognition/documents')]);profiles=(a.profiles||[]).filter(p=>(p.tasks||(p.model==='deepseek-flash'&&p.endpoint==='https://api.deepseek.com'?['agent']:[])).includes('agent'));files=b.documents||[];const old=$('model').value;for(const p of selected)if(!files.some(f=>(f.source_ref||f.path)===p))selected.delete(p);$('model').innerHTML=profiles.map(p=>`<option value="${esc(p.id)}">${esc(p.name||p.id)} · ${esc(p.model)}</option>`).join('');$('model').value=profiles.some(p=>p.id===old)?old:profiles.some(p=>p.id===a.defaults?.agent)?a.defaults.agent:profiles[0]?.id||'';endpoint();renderFiles();}
  let historySignature='',runsLoaded=false;
  function history(){
    const html=runs.map(r=>{
      const recognized=r.summary?.recognized_slopes ?? r.library_counts?.recognized_slopes;
      const linked=r.library_counts?.linked_slopes ?? 0;
      return `<div class="task-history-row">
        <button data-run="${esc(r.run_id)}" class="${!draft&&r.run_id===runId?'active':''}" title="${esc(r.title)}">
          <strong>${esc(r.title)}</strong>
          <small><span>${shortDate(r.started_at)}</span><span>${esc(stateNames[r.processing_status]||r.processing_status)}</span></small>
          ${recognized!=null?`<small>识别 ${esc(recognized)} 处 · 已关联 ${esc(linked)} 处</small>`:''}
        </button>
        <button class="task-delete" data-remove-kind="task" data-remove-id="${esc(r.run_id)}" data-remove-route="agent" aria-label="删除任务 ${esc(r.title)}">删除</button>
      </div>`;
    }).join('')||`<p class="muted small">${runsLoaded?'暂无任务，添加资料开始。':'正在读取记录…'}</p>`;
    if(html!==historySignature){$('history').innerHTML=html;historySignature=html;}
  }
  function busyMessage(){
    const route=blockingJob.options?.recognizer||'basic';
    const routeNames={basic:'基础解析',agent:'智能识别',document:'整读'};
    const pages={basic:'basic-recognition.html',agent:'pdf-ingestion.html',document:'document-recognition.html'};
    const stages={queued:'等待执行',preparing:'准备资料',parsing:'逐页解析',ocr:'识别扫描页',extracting:'提取属性',writing:'保存结果',agent_prepare:'准备原页与辅助文字',agent_start:'启动识别会话',agent_reading:'读取资料',agent_repair:'核对与修复识别结果',document_reconstruct:'重建文档结构',document_repair_structure:'核对文档结构',document_zone:'划分语义区域',document_extract:'提取原文信息',document_cross_audit:'交叉核对原文',document_reconcile:'核对并整合结果'};
    const names=(blockingJob.options?.input_pdfs||[]).map(p=>files.find(f=>(f.source_ref||f.path)===p)?.name||label(p));
    const name=names.length?names.join('、'):(routeNames[route]||'资料处理')+'任务';
    const params=new URLSearchParams();
    if(blockingJob.run_id&&route==='agent')params.set('run',blockingJob.run_id);
    if(blockingJob.id)params.set('job',blockingJob.id);
    const url=Object.hasOwn(pages,route)?'./'+pages[route]+(params.toString()?'?'+params:''):'';
    const stage=stages[blockingJob.stage]||(blockingJob.status==='queued'?'等待执行':'处理中');
    return `正在等待后台任务「${esc(name)}」：${esc(stage)}。结束后即可继续本次操作。 ${url?'<a href="'+esc(url)+'">查看占用任务</a>':''}`;
  }
  function welcome(){
    if(waitingForOtherJob())return `<div class="welcome"><h2>正在等待后台任务</h2><p>${busyMessage()}</p><button class="primary" data-choose disabled>选择资料</button></div>`;
    if(busy)return `<p role="status">${esc(blockingJob.message||'正在准备所选资料…')}</p>`;
    if(selected.size)return `<div class="welcome"><div class="agent-avatar">▤</div><h2>已选 ${selected.size} 份资料</h2><p>本次处理整份所选 PDF。仅准备资料在本机完成，开始智能识别会向所选模型发送入模页面。</p><button class="primary" data-choose>查看或更换所选资料</button></div>`;
    return '<div class="welcome"><div class="agent-avatar">✦</div><h2>选择资料，开始识别</h2><p>上传或选择 PDF，再填写识别要求。</p><button class="primary" data-choose>选择资料</button></div>';
  }
  function dossierLink() {
    if(current.processing_status!=='completed')return '<p>识别完成后，从这里核对是否采用。</p>';
    const entry=libraryEntry(),snapshots=entry.docs || [];
    const errors=(entry.errors || []).map(e=>`<p role="alert">${esc(e.document)} 保存失败，${esc(e.reason)}</p>`).join('');
    const sources=entry.original?'':snapshots.map(s=>{
      const scope=snapshots.length>1 && s.recognized_slopes!=null?
        s.recognized_slopes?' · '+s.recognized_slopes+' 处候选边坡 · 已采用 '+(s.adopted_fields ?? 0)+' 项':' · 仅资料':'';
      return `<p><a href="${esc(sourceLink(s))}">${esc(s.name||s.document_id||'资料')} · 原文与图片</a>${esc(scope)}</p>`;
    }).join('');
    const unique=new Map(snapshots.flatMap(s=>s.slopes||[]).map(s=>[s.id,s]));
    const archives=[...unique.values()].map(s=>{
      const q=new URLSearchParams({slope_id:s.id});
      return `<p><a href="${esc(taskLink('./slope-library.html?'+q+'#attributes'))}">${esc(s.name)} · 查看或修改档案</a></p>`;
    }).join('');
    const file=(current.documents || []).find(doc=>doc.id===documentId);
    const selected=documentId?`<p>当前资料 · ${esc(file?.name||snapshots[0]?.name||'未找到')} <button type="button" data-all-documents>查看全部资料</button></p>`:'';
    const tip=entry.href && snapshots.length && !entry.original && !errors ?
      '<p class="muted">核对表中可查看每项的采用情况和未填原因。已采用的值可在档案中修改。</p>':'';
    return `${selected}<p>${esc(entry.state)}</p>${errors}${entry.href?`<a class="button" href="${esc(entry.href)}">${esc(entry.label)}</a>`:''}${tip}${archives}${sources}`;
  }

  function resumeNotice() {
    const verified=Number(current.summary?.checkpoint_pages)||0;
    return verified
      ? `新建关联记录，先校验 ${verified} 页阶段成果。其余页面和存疑处需重新读取，校验不通过的页也会重读。`
      : '新建关联记录，原记录保留。没有可核验的阶段成果，需重新读取全部选定的入模页。';
  }
  function recoveryAction() {
    if (!current.can_resume) return '';
    const waiting = sending;
    const facts = current.summary?.facts || 0;
    const hasDraft=facts && current.summary?.valid_facts!==0;
    return `<p>${hasDraft ? '沿用已有草稿。' : '沿用原资料和识别要求。'}${resumeNotice()}</p>
      <p class="small">重试或继续识别会再次调用模型。</p><button type="button" class="button secondary" data-resume ${waiting || busy || sending ? 'disabled' : ''}>${waiting ? '正在启动…' : hasDraft ? '继续识别' : '使用原资料重试'}</button>
      ${resumeError ? `<p role="alert">${esc(resumeError)}</p>` : ''}`;
  }
  function recoveryPanel(errors){
    const details=errors.length?`<details><summary>查看技术详情（${errors.length} 项）</summary><div>${errors.map(e=>`<p>${esc(e)}</p>`).join('')}</div></details>`:'';
    if(current.read_only)return `<section class="task-handoff" data-read-only>
      <h3>历史识别结果 · 只读</h3><p>${esc(current.resume_issue)}</p>
      <button type="button" class="button secondary" data-new-task>新建识别任务</button>${details}</section>`;
    const failed=['failed','partial','cancelled','interrupted'].includes(current.processing_status);
    if(!failed&&!errors.length&&!current.can_resume)return '';
    const facts=Number(current.summary?.facts)||0,raw=errors.map(String).join('\n');
    let reason='识别未通过完整性检查，请查看详情后重试。';
    if(/413|request.{0,20}too large|请求过大/i.test(raw))reason='模型服务拒绝了过大的请求。';
    else if(/max_tokens|length limit|truncat|截断|输出.*上限/i.test(raw))reason='模型输出达到长度限制，结果不完整。';
    else if(/次数上限|max.?calls/i.test(raw))reason='已达到本次模型请求次数上限。';
    else if(/timeout|timed out|超时/i.test(raw))reason='等待模型服务响应超时。';
    else if(current.usage?.incomplete_requests || /\btransport_error\b|HTTP 502/i.test(raw))reason='有模型请求未取得完整回执，当前结果无法交付。';
    else if(/Connection|disconnected|network|连接|断开/i.test(raw))reason='与模型服务的连接中断。';
    else if(current.processing_status==='cancelled')reason='任务已停止。';
    else if(current.processing_status==='interrupted')reason='任务执行已中断。';
    else if(!failed)reason='本次任务存在需要核对的问题。';
    return `<section class="task-handoff" data-task-recovery><h3>${failed?'识别未完成':'识别待处理'}</h3><p>${esc(reason)}</p>
      <p>${facts && current.summary?.valid_facts===0 ? `保留 ${number(facts)} 条未通过校验的草稿，暂无可采用的识别值。` : facts?`已保存 ${number(facts)} 条原文记录，完整性检查通过后可核对采用。`:'本次保存了 0 条识别值，没有可采用的记录。'}</p>
      ${current.can_resume?recoveryAction():`<p>${esc(current.resume_issue || '可新建识别任务，重新选择原资料。')}再次识别会调用模型。</p><button type="button" class="button secondary" data-new-task>新建识别任务</button>`}
      ${waitingForOtherJob()?`<p>${busyMessage()}</p>`:''}
      ${details}</section>`;
  }
  function errorLabel(error) {
    return String(error).replace(/^Fact\/object document mismatch:/, '事实和对象属于不同 PDF：')
      .replace(/^Fact\/evidence document mismatch:/, '原文引用属于另一份 PDF：')
      .replace(/^Unknown fact role:/, '事实类别未通过校验：');
  }
  function libraryHTML(){return `<section class="task-handoff"><h3>入库与档案</h3>${dossierLink()}</section>`;}
  function runErrors(){return (workspace.errors||[]).map(e=>`<p class="small">${esc(e)}</p>`).join('');}
  function summary(){
    const s=current.summary||{},sheet=visiblePages().find(p=>p.archived_sheet);
    const pending=active(current.processing_status);
    const conflicts=s.field_conflicts ?? current.field_conflicts;
    const unresolved=Object.entries(s.unresolved || {}).filter(([,count])=>count>0).map(([status,count])=>{
      const label={unclear:'原文不明确',partial:'信息不完整',inferred:'推断记录',unmapped:'未对应属性'}[status];
      return (label || '其他未确定记录')+' '+number(count)+' 条';
    });
    const values=pending
      ? [[s.model_pages ?? s.pages,'识别页'],[s.read_pages,'本轮已打开'],[s.checkpoint_pages,'已核验页']]
      : [[s.pages,'资料页'],[s.facts,'原文记录'],[s.filled,'对应属性']];
    const stats=values.map(([value,label])=>
      `<div><b>${value==null?'—':number(value)}</b><small>${label}</small></div>`).join('');
    const context=pending?(s.model_pages && s.read_pages===s.model_pages
      ? '已打开全部选页，正在整理和核验，尚未交付'
      : '正在处理资料，交付后显示识别值'):
      !s.facts?'本次没有可核对的识别值':
      [conflicts>0 && '有差异的填表记录 '+number(conflicts)+' 条',
       ...unresolved,
       s.quarantined_facts>0 && '未通过校验 '+number(s.quarantined_facts)+' 条',
       s.source_notes!=null && '背景资料 '+number(s.source_notes)+' 条',
       s.already_filled>0 && '已并入其他记录 '+number(s.already_filled)+' 条',
       s.field_gaps!=null && '表中缺项 '+number(s.field_gaps)+' 条'].filter(Boolean).join(' · ');
    return `<div class="run-summary compact-summary"><div class="stats">${stats}</div><div class="summary-context">
      <p>${documentId?'任务合计 · ':''}${esc(context)}</p>
      ${s.archived_sheet_pages?`<p>其中 ${number(s.archived_sheet_pages)} 页工程图在本地归档，未送模型。${sheet?`<button type="button" class="sheet-source" data-source="${esc(sheet.path)}">查看原页</button>`:''}</p>`:''}
      <details><summary>运行记录 · ${shortDate(current.started_at)}</summary><p>${esc(current.model?.model||'')} · ${current.elapsed_seconds!=null?`${(current.elapsed_seconds/60).toFixed(1)} 分钟`:''}</p>${runErrors()}${current.resumed_from?`<p>从中断任务接续。<a href="?run=${encodeURIComponent(current.resumed_from)}">查看原任务与用量</a></p>`:''}</details>
      </div></div>`;
  }

  function traceHTML(){let lastStep;const rows=workspace.rows||[];
    if(tab==='chat'){
      const messages=rows.filter(r=>r.kind==='assistant');
      const tools=rows.filter(r=>r.kind==='tool');
      const latestTools=(active(current.processing_status)?tools.slice(-6):tools).map(r=>`<div class="tool-row"><span class="tool-icon">${r.status==='complete'?'✓':'↳'}</span><div class="tool-main"><button data-event="${r.detail_seq}">${esc(toolNames[r.tool]||r.tool)}</button><code>${esc(r.path||r.tool)}</code></div><span class="tool-status ${esc(r.status)}">${r.status==='complete'?'完成':r.status==='error'?'失败':'执行中'}</span></div>`).join('');
      return (active(current.processing_status)?latestTools:'')+messages.map(r=>`<article class="message assistant"><div class="message-label">✦ Agent${r.streaming?' · 输出中':''}</div><div class="message-body">${rich(r.text)}</div></article>`).join('')+(!messages.length?`<p class="muted small">${active(current.processing_status)?'正在处理资料…':'本次没有保存对话内容。'}</p>`:'')+(!active(current.processing_status)?`<details><summary class="muted small">展开最近的工具操作</summary>${latestTools}</details>`:'')+`<button class="load-more" data-tab="trace">查看完整操作轨迹 · ${workspace.count||0} 条消息与操作</button>`;
    }
    let html=traceOffset===-1&&workspace.offset>0?`<button class="load-more" data-earlier="${Math.max(0,workspace.offset-40)}">查看更早步骤 · 共有 ${workspace.count} 条记录</button>`:'';
    for(const r of rows){
      if(r.kind==='tool'){
        if(r.step!==lastStep){html+=`<div class="group-heading">步骤 ${r.step??'—'}</div>`;lastStep=r.step;}
        html+=`<div class="tool-row"><span class="tool-icon">${r.tool==='view_image'?'▧':r.tool?.startsWith('write')?'↳':'⌕'}</span><div class="tool-main"><button data-event="${r.detail_seq}">${esc(toolNames[r.tool]||r.tool)} ↗</button><code title="${esc(r.path)}">${esc(r.path||r.tool)}</code></div><span class="tool-status ${esc(r.status)}">${r.status==='complete'?'✓ 完成':r.status==='error'?'失败':'执行中'}</span></div>`;
      }else if(tab!=='trace'||r.kind==='assistant'){
        const body=rich(r.text);html+=`<article class="message ${esc(r.kind)}"><div class="message-label">${r.kind==='user'?'任务要求':'✦ Agent'}${r.streaming?' · 输出中':''}</div>${r.kind==='user'?`<details><summary>查看完整任务要求</summary><div class="message-body">${body}</div></details>`:`<div class="message-body">${body}</div>`}</article>`;
      }
    }
    if(!rows.length)html+='<p class="muted">等待 Agent 产生消息和操作记录…</p>';
    if(traceOffset!==-1)html+=`<div class="pagination"><button data-earlier="${Math.max(0,workspace.offset-40)}" ${workspace.offset===0?'disabled':''}>更早</button><span>${workspace.offset+1}–${Math.min(workspace.offset+40,workspace.count)} / ${workspace.count}</span><button data-earlier="${workspace.offset+40<workspace.count?workspace.offset+40:-1}">较新 / 最新</button></div>`;
    return html;
  }
  function resultsHTML(){
    const help=current.read_only?'可查看这次识别的原始记录和证据。':'这里显示原文记录。同一属性的多条依据会合并对照，实际写入项以核对表和保存回执为准。';
    const controls=tab==='results'?`<div class="result-toolbar"><span data-help="识别值说明">${help}</span><select id="resultStage" aria-label="结果类型">${[['facts','原文记录'],['objects','对象与关系'],['coverage','逐页覆盖'],['errors','缺口与错误']].map(([k,l])=>`<option value="${k}" ${k===resultStage?'selected':''}>${l}</option>`).join('')}</select><select id="resultDocument" aria-label="筛选结果文档"><option value="">全部文档</option>${(current.documents||[]).map(d=>`<option value="${esc(d.id)}" ${d.id===documentId?'selected':''}>${esc(d.name)}</option>`).join('')}</select></div>`:'<p class="muted small">查看每次模型调用的用量、耗时和截断状态。新任务只保存调用回执。</p>';
    const records=(current.rows||[]).map(({document_id,record:r,artifacts:links})=>{
      if (tab === 'results' && resultStage === 'coverage') {
        const document = (current.documents || []).find(item => item.id === document_id);
        const source = (workspace.pages || []).find(item => item.document_id === document_id && item.page === r.physical_page);
        const remaining = Array.isArray(r.remaining) ? r.remaining : [];
        const status = r.status === 'archived_figure' ? '工程图仅归档，未送模型' : r.status === 'complete' && !remaining.length ? '覆盖检查通过' :
          r.status === 'unread' ? '未读' : r.status === 'partial' ? '有内容未读完' : '覆盖记录待核对';
        return `<article class="record-card"><h3>${esc(document?.name || document_id)} · 第 ${esc(r.physical_page)} 页</h3><p>${status}</p>
          ${remaining.length ? `<ul>${remaining.map(item => `<li>${esc(item)}</li>`).join('')}</ul>` : ''}
          ${source ? `<div class="record-links"><button data-source="${esc(source.path)}">核对原文 · 第 ${esc(r.physical_page)} 页</button></div>` : ''}</article>`;
      }
      if(tab==='calls')return `<article class="record-card"><div class="call-header"><b class="call-number">#${String(r.number).padStart(3,'0')}</b><span class="status">${r.status==='complete'?'调用完成':esc(r.status)}</span></div><p class="muted small">${shortDate(r.started_at)} · ${r.elapsed_seconds??'—'} 秒</p><p>输入 ${number(r.usage?.prompt_tokens)} · 输出 ${number(r.usage?.completion_tokens)}</p><div class="record-links">${(links||[]).map(p=>`<button data-file="${esc(p)}">${p.endsWith('request.json')?'查看完整请求':'查看原始响应'}</button><a href="${artifact(p)}" target="_blank" rel="noopener" download>下载</a>`).join('')}</div><details><summary>调用回执</summary><pre>${esc(JSON.stringify(r,null,2))}</pre></details></article>`;
      const evidence=Array.isArray(r.evidence)?r.evidence:[r.evidence].filter(Boolean),quote=evidence.map(v=>v.quote).filter(Boolean).join('\n');
      const object=(current.documents||[]).find(d=>d.id===document_id)?.objects?.find(o=>o.id===r.object);
      const title=[r.object_name||object?.name||r.name||r.object||r.id||document_id,r.field,typeof r.value==='object'?JSON.stringify(r.value):r.value,r.unit].filter(v=>v!==undefined&&v!==null&&v!=='').join(' · ');
      const context=window.SlopeKGApi.compactScope([r.calculation_unit && '计算单元 '+r.calculation_unit,
        Array.isArray(r.related_names) && r.related_names.length && '组合成员 '+r.related_names.join('、'),
        r.mode,r.condition || r.error],[r.object_name||object?.name||r.name],r.condition);
      const sourceButtons=(links||[]).map(p=>{
        const page=visiblePages().find(x=>x.path===p);
        if(!page)return '';
        const excerpts=evidence.filter(v=>v?.physical_page===page.page &&
          (v.document_id||document_id)===page.document_id).map(v=>v.quote).filter(Boolean).join('\n');
        return `<button data-source="${esc(p)}" data-quote="${esc(excerpts)}">核对原文 · ${esc(page.name)} 第 ${esc(page.page)} 页</button>`;
      }).join('');
      return `<article class="record-card"><h3>${esc(title)}</h3>${context?`<p class="muted">${esc(context)}</p>`:''}
        ${!current.read_only&&tab==='results'&&resultStage==='facts'?'<p class="muted">'+esc(r.field_code==='@source'?'原文资料':r.field_code==='@gap'?'表中缺项 · '+(r.gap_reason||'保留出处'):r.status==='ok'&&r.attribute_code?'已对应 · '+(r.attribute_label||r.field):'未形成可采用值 · '+(r.uncertainty||'查看校验说明'))+'</p>':''}
        ${r.validation_errors?.length?`<p>${r.validation_errors.map(errorLabel).map(esc).join('<br>')}</p>`:''}
        ${quote?`<p>${esc(window.SlopeKGApi.cellWording(r.value,r.condition,evidence))}</p><blockquote class="fact-quote">${esc(quote)}</blockquote>`:''}<details><summary>完整字段、归属与证据</summary><pre>${esc(JSON.stringify(r,null,2))}</pre></details><div class="record-links">${sourceButtons}
        </div></article>`;
    }).join('')||'<p class="muted">当前没有记录。运行中的产物可以先在右侧生成文件查看。</p>';
    return controls+records+`<div class="pagination"><button data-page="${Math.max(0,offset-30)}" ${offset===0?'disabled':''}>上一页</button><span>${current.count?offset+1:0}–${Math.min(offset+30,current.count||0)} / ${current.count||0}</span><button data-page="${offset+30}" ${offset+30>=(current.count||0)?'disabled':''}>下一页</button></div>`;
  }
  function render(){
    document.querySelector('.tabs [data-tab="library"]').hidden=!!current.read_only;
    if(current.read_only&&tab==='library')tab='results';
    $('taskTitle').textContent=draft?'新建智能识别任务':(current.documents||[]).map(d=>d.name.replace(/\.pdf$/i,'')).join('、')||(active(current.processing_status)?'正在准备所选资料':'选择资料，开始识别');$('taskTitle').title=$('taskTitle').textContent;
    $('runStatus').textContent=draft?'新任务':stateNames[current.processing_status]||'新任务';$('runStatus').className='status '+(current.processing_status||'');
    document.querySelectorAll('[data-tab]').forEach(b=>b.classList.toggle('active',b.dataset.tab===tab));document.querySelector('.task-more>summary').textContent=tab==='trace'?'执行轨迹 ▾':tab==='calls'?'模型调用 ▾':'过程详情';
    const transportErrors=[...new Set([...(current.errors||[]),...(workspace.errors||[]),...(globalJob.run_id===runId&&globalJob.error?[globalJob.error]:[])])];
    const html=pendingStart?`<p role="status">${esc(globalJob.run_id===runId?globalJob.message:'任务已启动，正在准备所选资料…')}</p>`:draft||!current.run_id?welcome():summary()+recoveryPanel(transportErrors)+(tab==='library'?libraryHTML():tab==='chat'||tab==='trace'?traceHTML():resultsHTML());
    if(signature!==html){const feed=$('feed'),wasBottom=feed.scrollHeight-feed.scrollTop-feed.clientHeight<70,oldTop=feed.scrollTop;const open=[...feed.querySelectorAll('details[open]')].map((d)=>d.parentElement?.querySelector('h3')?.textContent);feed.innerHTML=html;signature=html;for(const d of feed.querySelectorAll('details'))if(open.includes(d.parentElement?.querySelector('h3')?.textContent)&&d.parentElement?.querySelector('h3'))d.open=true;feed.scrollTop=active(current.processing_status)&&wasBottom?feed.scrollHeight:oldTop;}
    const u=current.usage||{};$('usage').textContent=current.run_id&&!draft?`输入 ${number(u.prompt_tokens)} · 输出 ${number(u.completion_tokens)}${u.ocr_requests?` · OCR ${number(u.ocr_requests)} 次`:""}`:'';$('usage').title=`缓存命中 ${number(u.prompt_cache_hit_tokens)} · 新输入 ${number(u.prompt_cache_miss_tokens)}`;
    $('activity').textContent=globalJob.run_id===runId&&globalJob.message?globalJob.message:workspace.active?`正在执行第 ${workspace.active.step} 步 · 已请求 ${current.summary?.calls||0} 次`:`正在处理资料 · 已请求 ${current.summary?.calls||0} 次`;
    history();updateActions();libraryActions();$('taskComposer').hidden=!draft&&!!current.run_id&&!active(current.processing_status);$('finishedActions').hidden=draft||!current.run_id||active(current.processing_status);document.querySelector('.tabs').hidden=draft||!current.run_id;remember();if(restoreScroll&&current.run_id){restoreScroll=false;try{$('feed').scrollTop=Number(sessionStorage.getItem('slopekg-agent-scroll:'+runId+':'+tab))||0;}catch(_){}}
  }
  function side(){
    const pages=visiblePages(),previous=$('pageSelect').value;
    $('pageSelect').innerHTML=pages.length?pages.map(p=>`<option value="${esc(p.path)}">${esc(p.name)} · 物理 ${p.page} 页${p.archived_sheet?' · 工程图仅归档':''}</option>`).join(''):'<option value="">暂无原页</option>';
    if(pages.some(p=>p.path===previous))$('pageSelect').value=previous;
    if(sourceToRestore&&pages.some(p=>p.path===sourceToRestore)){$('pageSelect').value=sourceToRestore;sourceToRestore='';}
    if(pageToRestore){const match=pages.find(p=>p.page===pageToRestore);if(match){$('pageSelect').value=match.path;pageToRestore=0;document.querySelector('.workspace').classList.remove('evidence-hidden');}}
    $('pageCount').textContent=pages.length?`${pages.length} 页`:'';image();
    $('outputFiles').innerHTML=(workspace.files||[]).map(f=>`<button data-file="${esc(f.path)}"><i class="file-icon">▤</i><span>${esc(f.name)}<small>${(f.bytes/1024).toFixed(1)} KB · ${f.path.includes('/scratch/')?'中间文件':'交付文件'}</small></span></button>`).join('')||'<p class="muted small">Agent 生成的报告、事实和裁图会显示在这里。</p>';
    const names={root:'本次任务目录',inputs:'原页与辅助文字',outputs:'识别结果',trace:'Agent 消息与操作',exchanges:'模型调用回执'};
    $('storagePaths').innerHTML=Object.entries(workspace.storage||{}).map(([k,v])=>`<dt>${names[k]||esc(k)}</dt><dd>${esc(v)}</dd>`).join('');
    $('auditLinks').innerHTML=(current.artifacts||[]).map(p=>`<a href="${artifact(p)}" target="_blank" rel="noopener">${esc(label(p))} ↗</a>`).join('');
  }
  function visiblePages(){
    return (workspace.pages || []).filter(page=>!documentId || page.document_id===documentId);
  }
  function image(){const p=$('pageSelect').value,items=visiblePages(),i=items.findIndex(x=>x.path===p),key=runId+':'+p;$('pagePosition').textContent=i<0?'—':`${i+1} / ${items.length}`;$('pagePrev').disabled=i<=0;$('pageNext').disabled=i<0||i>=items.length-1;if(key===loadedImage)return;loadedImage=key;$('fullImage').hidden=!p;$('fullImage').href=p?artifact(p):'#';$('imageBox').innerHTML=p?`<img src="${artifact(p)}" alt="${esc(items[i]?.name)} 物理第${items[i]?.page}页" data-file="${esc(p)}">`:'<p>选择任务后查看原图</p>';$('imageBox').querySelector('img')?.addEventListener('error',()=>{$('imageBox').innerHTML='<p>原页加载失败，请刷新或打开完整原图。</p>';});}
  async function refresh(){clearTimeout(timer);const seq=++revision;try{
    const [list,latest]=await Promise.all([getJson('/api/agent-recognition/runs').then(list=>{
      if(seq===revision){runs=list.runs||[];runsLoaded=true;history();}return list;
    }),getJson('/api/pipeline/jobs/latest')]);if(seq!==revision)return;
    runs=list.runs||[];blockingJob=latest;busy=['running','queued'].includes(latest.status);
    let job=latest;
    if(jobId&&latest.id!==jobId){
      updateActions();
      try{job=await getJson('/api/pipeline/jobs/'+encodeURIComponent(jobId));}
      catch(e){
        if(seq!==revision)return;
        if(e.status!==404)throw e;
        job={};jobId='';pendingStart=null;
        jobWarning=runId?'任务执行记录已不可用；本页显示的是本任务保存的识别资料。':'任务执行记录已不可用，请从历史列表选择任务。';
        if(!runId)draft=true;
        const url=new URL(location.href);url.searchParams.delete('job');historyReplace(url);
      }
    }
    if(seq!==revision)return;globalJob=job;
    if(pendingStart){
      const next=runs.find(r=>r.run_id===pendingStart.runId);
      if(next){runId=next.run_id;pendingStart=null;tab='chat';}
      else if(job.id===pendingStart.jobId&&!['queued','running'].includes(job.status)){
        pendingStart=null;current={run_id:runId,processing_status:job.status,errors:[job.error||job.message]};workspace={};render();return;
      }
    }
    if(!draft&&!runId&&!pendingStart)runId=list.latest_id||'';
    updateActions();
    if(!draft&&runId&&!pendingStart){if(job.run_id===runId&&!runs.some(r=>r.run_id===runId)){render();return;}const query=new URLSearchParams({run:runId,stage:tab==='calls'?'calls':resultStage,document:documentId,offset:String(offset),limit:'30'});const [data,trace]=await Promise.all([getJson('/api/agent-recognition?'+query),getJson('/api/agent-recognition/workspace?'+new URLSearchParams({run:runId,offset:String(traceOffset),limit:'40'}))]);if(seq!==revision)return;
      if(data.run_id!==runId || trace.run_id && trace.run_id!==runId)throw Error('任务编号不一致，请从历史记录重新选择任务。');
      current=data;workspace=trace;if(tab==='auto')tab=active(current.processing_status)?'chat':'library';side();}
    render();error(jobWarning);
  }catch(e){
      if(seq===revision){
        render();error('读取失败：'+e.message);
        if(documentId && runId && (e.status===400 || e.status===404)){
          const reset=document.createElement('button');
          reset.type='button';reset.textContent='查看本任务全部资料';
          reset.onclick=()=>{error();changeDocument('');};
          $('error').append(' ',reset);
        }
      }
    }finally{if(seq===revision)timer=setTimeout(refresh,busy?1600:6000);}
  }
  function choose(){if(busy||sending)return;if(!$('filesDialog').open)$('filesDialog').showModal();}
  let taskSelection=0;
  function resetTask(){
    taskSelection++;
    jobWarning='';resumeError='';jobId='';pendingStart=null;
    sourceToRestore='';pageToRestore=0;documentId='';offset=0;traceOffset=-1;
    workspace={};current={};loadedImage='';signature='';
    $('sourceQuote').textContent='';$('sourceQuote').hidden=true;
  }
  function pickRun(id){
    if(id!==runId){targetSlope='';}
    saveScroll();resetTask();draft=false;tab='auto';restoreScroll=true;runId=id;
    $('feed').textContent='正在读取任务…';side();$('finishedActions').hidden=true;$('feed').scrollTop=0;error();
    document.querySelector('.workspace').classList.remove('show-tasks');
    const url=new URL(location.href);url.search=targetParams({run:id}).toString();historyReplace(url);refresh();
  }
  function historyReplace(url) {
    window.history.replaceState(null, '', url);
    const activeLink=document.querySelector('.method-nav a.active');
    if(activeLink)activeLink.href=location.href;
  }
  function enterJob(job){
    if(!job.run_id)throw Error('服务未返回新任务编号，请刷新服务版本后再试');
    resetTask();jobId=job.id;runId=job.run_id;pendingStart={jobId,runId};draft=false;tab='chat';busy=true;current={run_id:runId,processing_status:'preparing',documents:(job.options?.input_pdfs||[...selected]).map(p=>({name:files.find(f=>(f.source_ref||f.path)===p)?.name||'所选资料'}))};globalJob=job;blockingJob=job;side();render();
  }
  async function start(prepareOnly){
    if(busy||sending)return;
    const selection=taskSelection;
    sending=true;updateActions();error();$('feed').textContent='正在提交本次任务…';
    try{
      const job=await requestJson('/api/pipeline/jobs',{method:'POST',body:{
        recognizer:'agent',input_pdfs:[...selected],model_profile:$('model').value,
        prepare_only:prepareOnly,allow_external:!prepareOnly,
        agent_settings:{task_instruction:$('instruction').value,...($('archiveSheets').checked?{}:{archive_sheets:false})}
      }});
      if(selection!==taskSelection)return;
      enterJob(job);await refresh();
    }catch(e){
      if(selection===taskSelection){signature='';render();error(e.message);}
    }finally{sending=false;updateActions();}
  }
  async function resume(){
    if(busy||sending||current.read_only||!current.can_resume)return;
    const source=runId,selection=taskSelection;
    const names=(current.documents||[]).map(d=>{
      const pages=d.selection?.selected_pages||[];
      return d.name+(pages.length ? `（原选定 ${pages.length} 页）` : '');
    }).join('\n');
    const action=current.summary?.facts?'继续核对旧任务的草稿，将把原选定页面及草稿':'本次没有识别结果，将把原资料和识别要求';
    if(!window.confirm(`${resumeNotice()}\n${action}再次发送到 ${current.model?.base_url||'https://api.deepseek.com'}。\n\n${names}\n\n确认后再次调用模型并产生用量？`))return;
    sending=true;resumeError='';render();
    try{
      const job=await requestJson('/api/pipeline/jobs',{method:'POST',
        body:{recognizer:'agent',resume_run:source,prepare_only:false,allow_external:true}});
      if(selection!==taskSelection)return;
      enterJob(job);
      await refresh();
    }catch(e){
      if(selection===taskSelection)resumeError=e.status===409?'已有任务正在处理，请完成或停止后再接续。':e.message;
    }finally{sending=false;render();}
  }
  async function detail(title,loader){const seq=++detailRevision;$('detailTitle').textContent=title;$('detailBody').textContent='正在读取…';if(!$('detailDialog').open)$('detailDialog').showModal();try{const html=await loader();if(seq===detailRevision)$('detailBody').innerHTML=html;}catch(e){if(seq===detailRevision)$('detailBody').textContent='读取失败：'+e.message;}}
  function previewFile(path){const id=runId,url=artifact(path,id);detail(label(path),async()=>{if(/\.(png|jpg|jpeg|webp)$/i.test(path))return `<img src="${url}" alt="${esc(label(path))}">`;const response=await fetch(url);if(!response.ok)throw Error('HTTP '+response.status);const size=Number(response.headers.get('Content-Length'));if(size>2*1024*1024){await response.body?.cancel();return `<p>完整文件 ${(size/1024/1024).toFixed(1)} MB，包含全部原始内容。</p><p><a href="${url}" target="_blank" rel="noopener" download>下载完整文件</a> · <a href="${url}" target="_blank" rel="noopener">在新页打开完整内容</a></p>`;}const text=await response.text();return `<p><a href="${url}" target="_blank" rel="noopener" download>下载完整文件</a></p>${path.endsWith('.md')?`<div class="message-body">${rich(text)}</div>`:`<pre>${esc(text)}</pre>`}`;});}
  document.addEventListener('click',e=>{const b=e.target.closest('button,a,img');if(!b)return;if(b.hasAttribute('data-all-documents'))changeDocument('');if(b.dataset.run)pickRun(b.dataset.run);if(b.hasAttribute('data-choose'))choose();if(b.hasAttribute('data-new-task'))$('newTask').click();if(b.dataset.tab){saveScroll();tab=b.dataset.tab;restoreScroll=false;document.querySelector('.task-more').open=false;offset=0;signature='';$('feed').scrollTop=0;refresh();}if(b.hasAttribute('data-earlier')){traceOffset=Number(b.dataset.earlier);signature='';refresh();}if(b.hasAttribute('data-page')){offset=Number(b.dataset.page);signature='';$('feed').scrollTop=0;refresh();}if(b.dataset.file)previewFile(b.dataset.file);if(b.dataset.event){const id=runId;detail('Agent 工具操作 · 完整输入与返回',async()=>`<pre>${esc(JSON.stringify((await getJson('/api/agent-recognition/workspace?'+new URLSearchParams({run:id,event:b.dataset.event}))).event,null,2))}</pre>`);}if(b.dataset.source){$('pageSelect').value=b.dataset.source;$('sourceQuote').textContent=b.dataset.quote||'';$('sourceQuote').hidden=!b.dataset.quote;showSide(false);document.querySelector('.workspace').classList.remove('evidence-hidden');document.querySelector('.workspace').classList.add('show-evidence');image();remember();}});
  $('feed').addEventListener('click',e=>{if(e.target.closest('[data-resume]'))resume();});
  function changeDocument(id){
    documentId=id;sourceToRestore='';pageToRestore=0;offset=0;
    current={...current,rows:[],count:0};signature='';
    $('sourceQuote').hidden=true;
    $('feed').textContent='正在读取资料…';
    $('finishedActions').hidden=true;
    side();remember();refresh();
  }
  $('feed').addEventListener('change',e=>{if(e.target.id==='resultStage'){resultStage=e.target.value;offset=0;refresh();}if(e.target.id==='resultDocument')changeDocument(e.target.value);});
  $('files').addEventListener('change',e=>{if(e.target.type==='checkbox'){if(e.target.checked)selected.add(e.target.value);else selected.delete(e.target.value);updateActions();}});
  $('chooseFiles').onclick=choose;$('confirmFiles').onclick=()=>{if(!selected.size){$('uploadStatus').textContent='请先选择至少一份 PDF';return;}resetTask();draft=true;runId='';side();historyReplace('/web/pdf-ingestion.html?'+targetParams({new:'1'}));$('filesDialog').close();render();$('instruction').focus();};$('searchFiles').oninput=renderFiles;$('model').onchange=()=>{endpoint();};
  $('newTask').onclick=()=>{targetSlope='';$('archiveSheets').checked=true;saveScroll();resetTask();draft=true;restoreScroll=false;clearTimeout(timer);revision++;tab='chat';runId='';selected.clear();$('instruction').value='';document.querySelector('.workspace').classList.remove('show-tasks');const url=new URL(location.href);url.search='?new=1';historyReplace(url);side();render();choose();refresh();};
  $('nextLibrary').onclick=openLibrary;
  $('deleteTask').onclick=()=>window.SlopeKGDeletion.open({kind:'task',id:runId,route:'agent'});
  document.addEventListener('record-deleted',e=>{
    const target=e.detail;if(target.kind!=='task'||target.route!=='agent')return;
    e.preventDefault();clearTimeout(timer);revision++;
    runs=runs.filter(r=>r.run_id!==target.id);runsLoaded=true;
    if(runId===target.id){targetSlope='';
      resetTask();runId='';draft=true;tab='chat';restoreScroll=false;
      selected.clear();$('instruction').value='';
      historyReplace('/web/pdf-ingestion.html?'+targetParams({new:'1'}));side();
    }
    render();error();refresh();
  });
  $('refresh').onclick=()=>{catalog().catch(e=>error(e.message));refresh();};$('run').onclick=()=>start(false);$('prepare').onclick=()=>start(true);
  $('stop').onclick=async()=>{sending=true;updateActions();try{await requestJson('/api/agent-recognition/stop',{method:'POST',body:{run_id:runId}});await refresh();}catch(e){error(e.message);}finally{sending=false;updateActions();}};
  $('pageSelect').onchange=()=>{$('sourceQuote').hidden=true;image();remember();};$('pagePrev').onclick=()=>{$('pageSelect').selectedIndex--;$('sourceQuote').hidden=true;image();remember();};$('pageNext').onclick=()=>{$('pageSelect').selectedIndex++;$('sourceQuote').hidden=true;image();remember();};
  function showSide(outputs){$('sourcePanel').hidden=outputs;$('outputPanel').hidden=!outputs;$('showSources').classList.toggle('active',!outputs);$('showOutputs').classList.toggle('active',outputs);}
  $('showSources').onclick=()=>showSide(false);$('showOutputs').onclick=()=>showSide(true);$('toggleEvidence').onclick=()=>{const w=document.querySelector('.workspace');if(innerWidth<=1100)w.classList.toggle('show-evidence');else w.classList.toggle('evidence-hidden');};
  $('detailDialog').addEventListener('close',()=>{detailRevision++;refresh();});
  $('toggleTasks').onclick=()=>document.querySelector('.workspace').classList.toggle('show-tasks');
  $('closeEvidence').onclick=()=>{const w=document.querySelector('.workspace');w.classList.remove('show-evidence');w.classList.add('evidence-hidden');remember();};
  $('upload').onclick=()=>$('uploadInput').click();$('uploadInput').onchange=async()=>{const chosen=[...$('uploadInput').files];if(!chosen.length)return;const data=new FormData();chosen.forEach(f=>data.append('files',f,f.name));$('upload').disabled=true;$('uploadStatus').textContent='正在上传并建立本地资料索引…';try{const response=await fetch('/api/documents/upload',{method:'POST',body:data}),result=await response.json();if(!response.ok)throw Error(result.error||response.status);for(const f of result.files||[]) rememberUpload(f);await catalog();for(const f of result.files||[])selected.add(f.source_document_id&&f.source_sha256?f.source_document_id+'@'+f.source_sha256:files.find(x=>x.name===f.file_name)?.source_ref||f.file_name);renderFiles();$('uploadStatus').textContent=result.message;refresh();}catch(e){$('uploadStatus').textContent=e.message;}finally{$('upload').disabled=false;$('uploadInput').value='';}};
  if(query.get('evidence')==='1'){document.querySelector('.workspace').classList.remove('evidence-hidden');document.querySelector('.workspace').classList.add('show-evidence');}
  $('feed').addEventListener('scroll',saveScroll,{passive:true});window.addEventListener('pagehide',saveScroll);
  render();
  catalog().then(()=>{if(draft){render();}}).catch(e=>error(e.message));refresh();
})();
