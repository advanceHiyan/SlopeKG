(function(){
  'use strict';
  const {getJson,requestJson,escapeHtml:esc}=window.SlopeKGApi,$=id=>document.getElementById(id);
  const stateNames={queued:'排队中',interrupted:'已中断',preparing:'准备资料',running:'正在识别',stopping:'正在停止',cancelled:'已停止',prepared:'资料已准备',ready:'预检通过',completed:'已完成',partial:'部分完成',failed:'失败',not_generated:'新任务'};
  const toolNames={list_files:'查看工作区文件',read_text:'读取资料文字',search_text:'搜索证据',view_image:'查看原图或裁图',read_page:'OCR 读取原页',write_text:'写入识别报告',write_json:'保存结构化结果',check_outputs:'检查交付文件'};
  const query=new URLSearchParams(location.search);
  if(!query.size){try{const saved=JSON.parse(sessionStorage.getItem('slopekg-agent-context')||'{}');if(saved.url){const u=new URL(saved.url,location.href);for(const [k,v] of u.searchParams)query.set(k,v);}}catch(_){}}
  const selected=new Set(query.getAll('file'));let profiles=[],files=[],runs=[],runId=query.get('run')||'',draft=query.get('new')==='1',tab=['chat','trace','results','calls','assessment','library'].includes(query.get('tab'))?query.get('tab'):'auto',resultStage=['facts','objects','coverage','errors'].includes(query.get('stage'))?query.get('stage'):'facts',documentId=query.get('document')||'',offset=Math.max(0,Number(query.get('offset'))||0),traceOffset=-1;
  let sourceToRestore=query.get('source')||'',pageToRestore=Number(query.get('page'))||0,restoreScroll=true;
  function taskUrl(){const q=new URLSearchParams({run:runId,tab,stage:resultStage,document:documentId,offset:String(offset)});if($('pageSelect').value)q.set('source',$('pageSelect').value);if(!document.querySelector('.workspace').classList.contains('evidence-hidden'))q.set('evidence','1');return '/web/pdf-ingestion.html?'+q;}
  function remember() {
    if (draft || !runId) return;
    const url = taskUrl()+(jobId?'&job='+encodeURIComponent(jobId):'');
    const links = document.querySelectorAll('.app-nav a[aria-current="location"], .method-nav a:not(.active), .sidebar-bottom a[href*="recognition-debug.html"]');
    for (const a of links) a.href = window.SlopeKGNav.withReturn(a.href, url);
    historyReplace(url);
    try { sessionStorage.setItem('slopekg-agent-context', JSON.stringify({ url })); } catch (_) {}
  }
  function assessmentUrl(url){return window.SlopeKGNav.withReturn(url,taskUrl());}
  function saveScroll(){if(!runId)return;try{sessionStorage.setItem('slopekg-agent-scroll:'+runId+':'+tab,String($('feed').scrollTop));}catch(_){}}
  let current={},workspace={},busy=false,sending=false,revision=0,detailRevision=0,timer,signature='',loadedImage='',globalJob={},blockingJob={};
  let jobId=query.get('job')||'',pendingResume=null,pendingStart=jobId&&runId?{jobId,runId}:null,resumeError='',jobWarning='';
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
  let librarySaving=false;
  function libraryEntry(receipt,selectedSource){
    const params=new URLSearchParams({route:'agent',run:runId});
    const snapshots=receipt?.snapshots||[];
    if(!snapshots.length)return {label:'保存识别资料 →',state:current.summary?.facts?'保存后，可整表核对并入库':'工程图已归档，未提取图内数据'};
    if(!selectedSource&&!documentId){
      if(receipt.errors?.length)return {choose:true,label:'查看保存结果 →',state:`${receipt.errors.length} 份资料保存失败`};
      if(snapshots.length>1)return {choose:true,label:'选择资料 →',state:`共 ${snapshots.length} 份资料，请选择一份打开`};
    }
    const source=selectedSource||(documentId?snapshots.find(s=>s.document_id===documentId):snapshots[0]);
    const docId=source?.document_id||documentId;
    if(docId)params.set('document',docId);
    if(source?.id)params.set('snapshot_id',source.id);
    const library=assessmentUrl('./slope-library.html?'+params);
    if(!source?.id)return {href:library,label:'查看保存结果 →',state:'所选资料尚未保存'};
    const counts=snapshots.length===1?receipt.counts:null;
    const total=source.recognized_slopes??counts?.recognized_slopes;
    const linked=source.linked_slopes??counts?.linked_slopes??0;
    if(total===0||(total==null&&source.facts===0))return {href:library,label:'查看资料与图片 →',state:'未识别到明确边坡'};
    const complete=total>0&&total===linked;
    return {
      href:'./library-batch.html?'+new URLSearchParams({snapshot_id:source.id}),
      label:complete?'整表修改 →':'整表核对并入库 →',
      state:complete?`已关联全部 ${total} 项 · 已入库 ${source.adopted_fields??counts?.adopted_fields??0} 项属性`:total?`已关联 ${linked} 项，还有 ${total-linked} 项未关联边坡`:'识别资料已保存',
      library,secondary:linked?'查看档案与原文':'查看原文与图片'
    };
  }
  function libraryActions(){
    const entry=libraryEntry(current.slope_library);
    const available=!!current.summary?.facts||archiveReady()||!!current.slope_library?.snapshots?.length;
    const state=$('finishedActions').querySelector('span');
    state.textContent=available?entry.state:'本次没有可核对的识别值';
    state.hidden=tab==='library';
    $('nextLibrary').hidden=!available||tab==='library';
    for(const button of document.querySelectorAll('[data-store],#nextLibrary')){
      button.disabled=librarySaving;
      button.textContent=librarySaving?'正在保存识别资料…':entry.label;
    }
  }
  function openReceipt(receipt){
    const entry=libraryEntry(receipt);
    if(entry.choose)document.querySelector('[data-tab="library"]').click();
    else location.href=entry.href;
  }
  async function openLibrary(){
    if(librarySaving||!runId)return;
    const sourceRun=runId,sourceDocument=documentId;
    if(current.slope_library?.snapshots?.length){openReceipt(current.slope_library);return;}
    librarySaving=true;libraryActions();error();
    try{
      const receipt=await requestJson('/api/slope-library',{method:'POST',body:{operation:'ingest',route:'agent',run:sourceRun}});
      if(runId!==sourceRun||documentId!==sourceDocument)return;
      if(!receipt.snapshots?.length)throw Error(receipt.errors?.map(x=>x.document+'：'+x.reason).join('；')||receipt.message||'未保存识别资料');
      openReceipt(receipt);
    }catch(e){if(runId===sourceRun)error('保存识别资料失败：'+e.message+'。可再次点击重试。');}
    finally{librarySaving=false;libraryActions();}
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
  function renderFiles(){const q=$('searchFiles').value.toLowerCase();$('files').innerHTML=files.filter(f=>f.path.toLowerCase().includes(q)).map(f=>`<div class="pick-file"><label><input type="checkbox" value="${esc(f.source_ref||f.path)}" ${selected.has(f.source_ref||f.path)?'checked':''}><span>${esc(f.name||label(f.path))}</span></label><button type="button" data-preview-pdf="${esc(f.path)}">预览</button></div>`).join('')||'<p class="muted">没有匹配的 PDF，可上传资料。</p>';updateActions();}
  function endpoint(){const p=profiles.find(p=>p.id===$('model').value);$('endpoint').textContent=p?`${p.model} · ${(p.input_modalities||['text','image']).includes('image')?'直接读图':'纯文本推理 + 设置中的 OCR 读页'} · ${p.endpoint}`:'模型列表暂不可读';updateActions();}
  async function catalog(){const [a,b]=await Promise.all([getJson('/api/recognition/profiles'),getJson('/api/recognition/documents')]);profiles=(a.profiles||[]).filter(p=>(p.tasks||(p.model==='deepseek-flash'&&p.endpoint==='https://api.deepseek.com'?['agent']:[])).includes('agent'));files=b.documents||[];const old=$('model').value;for(const p of selected)if(!files.some(f=>(f.source_ref||f.path)===p))selected.delete(p);$('model').innerHTML=profiles.map(p=>`<option value="${esc(p.id)}">${esc(p.name||p.id)} · ${esc(p.model)}</option>`).join('');$('model').value=profiles.some(p=>p.id===old)?old:profiles.some(p=>p.id===a.defaults?.agent)?a.defaults.agent:profiles[0]?.id||'';endpoint();renderFiles();}
  let historySignature='',runsLoaded=false;
  function history(){ const html=runs.map(r=>`<div class="task-history-row"><button data-run="${esc(r.run_id)}" class="${!draft&&r.run_id===runId?'active':''}" title="${esc(r.title)}"><strong>${esc(r.title)}</strong><small><span>${shortDate(r.started_at)}</span><span>${esc(stateNames[r.processing_status]||r.processing_status)}</span></small>${r.library_counts?`<small>${r.library_counts.recognized_slopes??0} 个识别项 · 已关联 ${r.library_counts.linked_slopes??0} 项</small>`:""}</button><button class="task-delete" data-remove-kind="task" data-remove-id="${esc(r.run_id)}" data-remove-route="agent" aria-label="删除任务 ${esc(r.title)}">删除</button></div>`).join('')||`<p class="muted small">${runsLoaded?'暂无任务，添加资料开始。':'正在读取记录…'}</p>`;if(html!==historySignature){$('history').innerHTML=html;historySignature=html;} }
  function busyMessage(){
    const route=blockingJob.options?.recognizer||'basic';
    const routeNames={basic:'基础解析',agent:'智能识别',document:'整读',knowledge:'知联',visual:'视读',multimodal:'视读'};
    const pages={basic:'basic-recognition.html',agent:'pdf-ingestion.html',document:'document-recognition.html',knowledge:'knowledge-recognition.html',visual:'visual-recognition.html',multimodal:'visual-recognition.html'};
    const stages={queued:'等待执行',preparing:'准备资料',parsing:'逐页解析',ocr:'识别扫描页',extracting:'提取属性',graph:'更新图谱',writing:'保存结果',agent_prepare:'准备原页与辅助文字',agent_start:'启动识别会话',agent_reading:'读取资料',agent_repair:'核对与修复识别结果',document_reconstruct:'重建文档结构',document_repair_structure:'核对文档结构',document_zone:'划分语义区域',document_extract:'提取原文信息',document_cross_audit:'交叉核对原文',document_reconcile:'核对并整合结果'};
    const names=(blockingJob.options?.input_pdfs||[]).map(p=>files.find(f=>(f.source_ref||f.path)===p)?.name||label(p));
    const name=names.length?names.join('、'):(routeNames[route]||'资料处理')+'任务';
    const params=new URLSearchParams();
    if(blockingJob.run_id&&route==='agent')params.set('run',blockingJob.run_id);
    if(blockingJob.id)params.set('job',blockingJob.id);
    const url='./'+(pages[route]||'basic-recognition.html')+(params.size?'?'+params:'');
    const stage=stages[blockingJob.stage]||(blockingJob.status==='queued'?'等待执行':'处理中');
    return `正在等待后台任务「${esc(name)}」：${esc(stage)}。结束后即可继续本次操作。 <a href="${esc(url)}">查看占用任务</a>`;
  }
  function welcome(){
    if(waitingForOtherJob())return `<div class="welcome"><h2>正在等待后台任务</h2><p>${busyMessage()}</p><button class="primary" data-choose disabled>选择资料</button></div>`;
    if(busy)return `<p role="status">${esc(blockingJob.message||'正在准备所选资料…')}</p>`;
    if(selected.size)return `<div class="welcome"><div class="agent-avatar">▤</div><h2>已选 ${selected.size} 份资料</h2><p>填写识别要求，点击开始识别。</p><button class="primary" data-choose>核对资料与发送范围</button></div>`;
    return '<div class="welcome"><div class="agent-avatar">✦</div><h2>选择资料，开始识别</h2><p>上传或选择 PDF，再填写识别要求。</p><button class="primary" data-choose>选择资料</button></div>';
  }
  function dossierLink() {
    if (!['completed', 'partial', 'failed', 'cancelled','interrupted'].includes(current.processing_status)) return '';
    const receipt=current.slope_library,entry=libraryEntry(receipt);
    if(!receipt?.snapshots?.length){
      if(!current.summary?.facts&&!archiveReady())return '<p>本次没有可保存的识别结果。</p>';
      return `<p>${entry.state}</p><button class="button" data-store>${entry.label}</button>`;
    }
    function links(item,name=''){
      return `<p>${name?`<strong>${esc(name)}</strong> · `:''}${esc(item.state)}</p>
        <p><a class="button" href="${esc(item.href)}">${item.label}</a>${item.library?` <a class="button secondary" href="${esc(item.library)}">${item.secondary}</a>`:''}</p>`;
    }
    if(!entry.choose)return links(entry);
    const errors=(receipt.errors||[]).map(e=>`<p role="alert">${esc(e.document)} 保存失败，${esc(e.reason)}</p>`).join('');
    const retry=errors?`<a class="button secondary" href="${esc(assessmentUrl('./slope-library.html?'+new URLSearchParams({route:'agent',run:runId})))}">查看失败原因与重试</a>`:'';
    return errors+retry+receipt.snapshots.map((source,index)=>links(libraryEntry(receipt,source),
      source.name||current.documents?.find(d=>d.id===source.document_id)?.name||`资料 ${index+1}`)).join('');
  }
  function resumeNotice() {
    const verified=Number(current.summary?.checkpoint_pages)||0;
    return verified
      ? `新建关联记录，先校验 ${verified} 页阶段成果。其余页面和存疑处需重新读取，校验不通过的页也会重读。`
      : '新建关联记录，原记录保留。没有可核验的阶段成果，需重新读取全部选定的入模页。';
  }
  function recoveryAction() {
    if (!current.can_resume) return '';
    const waiting = pendingResume?.source === runId;
    const facts = current.summary?.facts || 0;
    return `<p>${facts ? '沿用已有草稿。' : '沿用原资料和识别要求。'}${resumeNotice()}</p>
      <p class="small">重试或继续识别会再次调用模型。</p><button type="button" class="button secondary" data-resume ${waiting || busy || sending ? 'disabled' : ''}>${waiting ? '正在启动…' : facts ? '继续识别' : '使用原资料重试'}</button>
      ${resumeError ? `<p role="alert">${esc(resumeError)}</p>` : ''}`;
  }
  function recoveryPanel(errors){
    const failed=['failed','partial','cancelled','interrupted'].includes(current.processing_status);
    if(!failed&&!errors.length&&!current.can_resume)return '';
    const facts=Number(current.summary?.facts)||0,raw=errors.map(String).join('\n');
    let reason='识别未通过完整性检查，请查看详情后重试。';
    if(/413|request.{0,20}too large|请求过大/i.test(raw))reason='模型服务拒绝了过大的请求。';
    else if(/max_tokens|length limit|truncat|截断|输出.*上限/i.test(raw))reason='模型输出达到长度限制，结果不完整。';
    else if(/次数上限|max.?calls/i.test(raw))reason='已达到本次模型请求次数上限。';
    else if(/timeout|timed out|超时/i.test(raw))reason='等待模型服务响应超时。';
    else if(/Connection|disconnected|network|连接|断开/i.test(raw))reason='与模型服务的连接中断。';
    else if(current.processing_status==='cancelled')reason='任务已停止。';
    else if(current.processing_status==='interrupted')reason='任务执行已中断。';
    else if(!failed)reason='本次任务存在需要核对的问题。';
    return `<section class="assessment-handoff" data-task-recovery><h3>${failed?'识别未完成':'识别待处理'}</h3><p>${esc(reason)}</p>
      <p>${facts?`已保存 ${number(facts)} 条识别值，待人工核对。`:'本次保存了 0 条识别值，没有可核对的识别结果。'}</p>
      ${current.can_resume?recoveryAction():'<p>可新建识别任务，重新选择原资料。再次识别会调用模型。</p><button type="button" class="button secondary" data-new-task>新建识别任务</button>'}
      ${waitingForOtherJob()?`<p>${busyMessage()}</p>`:''}
      ${errors.length?`<details><summary>查看技术详情（${errors.length} 项）</summary><div>${errors.map(e=>`<p>${esc(e)}</p>`).join('')}</div></details>`:''}</section>`;
  }
  function errorLabel(error) {
    return String(error).replace(/^Fact\/object document mismatch:/, '事实和对象属于不同 PDF：')
      .replace(/^Fact\/evidence document mismatch:/, '原文引用属于另一份 PDF：')
      .replace(/^Unknown fact role:/, '事实类别未通过校验：');
  }
  function reviewPanel() {
    if (!(current.summary?.facts > 0)) return '';
    if (!current.run_id || active(current.processing_status)) return '';
    const review=current.candidate_review, check=review?.validation;
    if(!review?.revision&&!ownershipIds(current.errors||[]).length)return '';
    return `<section class="assessment-handoff"><h3>识别内容归属纠错${review?.revision ? ` · 版本 ${review.revision}` : ''}</h3>
      <p>${check ? check.valid ? `本地校验通过；${check.deferred||0} 条暂不采用。原识别状态和记录保持不变。` : '更正已保存，仍有校验问题需要处理。' : '可逐条核对原页、更正所属对象；无法确认的记录可标为暂不采用。'}</p>
      ${current.handoff_ready ? '<button data-store-reviewed>保存已核对版本</button>' : ''}
      ${check&&!check.valid?`<p>${ownershipIds(check.errors).map(id=>`<button data-review-fact="${esc(id)}">定位并处理 ${esc(id)}</button>`).join(' ')}</p>`:''}
      ${review?.revision ? `<details><summary>核对记录与原始问题</summary>${review.history.map(h=>`<p>版本 ${h.revision} · ${esc(h.reviewer)} · ${esc(h.reason)}</p>`).join('')}
      <p>${(review.original_errors||[]).map(errorLabel).map(esc).join('<br>')}</p></details>` : ''}</section>`;
  }
  async function reviewFact(id) {
    clearTimeout(timer);
    const ownerRun=runId;
    try {
      const [review, rows] = await Promise.all([
        getJson('/api/agent-recognition/corrections?'+new URLSearchParams({run:ownerRun})), conflictRows(ownerRun,[id])]);
      const row=rows[0];if(!row)throw Error('这条识别值已变化，请刷新后重试');
      const fact=row.record, spans=Array.isArray(fact.evidence)?fact.evidence:[fact.evidence];
      const groups=[];
      spans.forEach((span,index)=>{if(!span)return;const doc=span.document_id||row.document_id;
        let group=groups.find(g=>g.doc===doc);if(!group){group={doc,indices:[]};groups.push(group);}group.indices.push(index);});
      $('detailTitle').textContent='核对归属 · '+id;
      $('detailBody').innerHTML=`<form id="candidateReviewForm"><p>原文引句和页码保持原样；保存后进行本地校验，不调用模型。</p>
        <label class="field-label">处理方式<select name="action"><option value="assign">更正所属对象${groups.length>1?'，按原件拆分':''}</option><option value="defer">暂不能确认，保留但不采用</option></select></label>
        ${groups.map((group,index)=>{const doc=review.documents.find(d=>d.id===group.doc),objects=review.objects.filter(o=>o.document_id===group.doc);
          return `<fieldset data-review-part="${index}"><legend>${esc(doc?.name||group.doc)}</legend>
            ${group.indices.map(i=>`<blockquote>${esc(spans[i].quote)}</blockquote><p>物理第 ${esc(spans[i].physical_page)} 页 · ${esc(spans[i].locator)}</p>`).join('')}
            <label class="field-label">所属对象<select name="object-${index}"><option value="">请选择原件中的对象</option>${objects.map(o=>`<option value="${esc(o.id)}" ${o.id===fact.object?'selected':''}>${esc(o.name||o.id)}</option>`).join('')}</select></label>
            ${groups.length>1?`<label class="field-label">本份原件支持的指标<input name="field-${index}" value="${esc(fact.field)}"></label><label class="field-label">本份原件支持的值<textarea name="value-${index}" rows="2">${esc(fact.value)}</textarea></label>`:''}</fieldset>`;}).join('')}
        <label class="field-label">核对人<input name="reviewer" required></label>
        <label class="field-label">更正依据 / 暂不采用的原因<textarea name="reason" required rows="2"></textarea></label>
        <p role="status" id="candidateReviewStatus"></p><button type="submit" class="primary">保存更正并校验</button></form>`;
      if(!$('detailDialog').open)$('detailDialog').showModal();
      const form=$('candidateReviewForm');
      form.elements.action.onchange=()=>form.querySelectorAll('fieldset').forEach(f=>f.disabled=form.elements.action.value==='defer');
      form.onsubmit=async event=>{event.preventDefault();const button=form.querySelector('[type=submit]');button.disabled=true;
        try {const action=form.elements.action.value;
          const change={fact_id:id,action};
          if(action==='assign')change.parts=groups.map((g,i)=>({evidence_indices:g.indices,object:form.elements['object-'+i].value,parent_object:'',
            ...(groups.length>1?{field:form.elements['field-'+i].value,value:form.elements['value-'+i].value}:{})}));
          const saved=await requestJson('/api/agent-recognition/corrections',{method:'POST',body:{run_id:ownerRun,
            expected_revision:review.revision,reviewer:form.elements.reviewer.value,reason:form.elements.reason.value,changes:[change]}});
          $('detailBody').innerHTML=`<p role="status">已保存核对版本 ${saved.revision}。${saved.validation.valid?'本地校验通过，可以保存到资料库。':'仍有问题需处理，原始记录已保留。'}</p>
            ${saved.validation.errors.length?`<ul>${saved.validation.errors.map(e=>`<li>${esc(errorLabel(e))}</li>`).join('')}</ul>`:''}<button data-close-review>返回识别结果</button>`;
          $('detailBody').querySelector('[data-close-review]').onclick=()=>$('detailDialog').close();
          await refresh();
        }catch(e){$('candidateReviewStatus').textContent=e.message;button.disabled=false;}};
    }catch(e){error(e.message);refresh();}
  }
  function libraryHTML(){return `<section class="assessment-handoff"><h3>入库与档案</h3>${dossierLink()}</section>`;}
  function ownershipIds(errors) {
    return [...new Set(errors.filter(item => typeof item === 'string')
      .map(item => /^(?:Fact\/object document mismatch|Fact\/evidence document mismatch|Unknown fact object|Invalid evidence): (.+)$/.exec(item)?.[1]).filter(Boolean))];
  }

  async function conflictRows(run, ids) {
    const wanted = new Set(ids), rows = [];
    for (let start = 0; wanted.size; ) {
      const params = new URLSearchParams({run, stage:'facts', limit:'100', offset:String(start)});
      const page = await getJson('/api/agent-recognition?' + params);
      for (const row of page.rows) {
        if (wanted.delete(row.record.id)) rows.push(row);
      }
      start += page.rows.length;
      if (!page.rows.length || start >= page.count) break;
    }
    return rows;
  }

  function ownershipDetails(rows) {
    return rows.map(({record,document_id}) => {
      const spans = Array.isArray(record.evidence) ? record.evidence : [record.evidence];
      const evidence = spans.filter(Boolean).map(span => {
        const page = workspace.pages.find(p => p.document_id === (span.document_id || document_id) && p.page === span.physical_page);
        return `<blockquote>${esc(span.quote)}</blockquote>${page ? `<button data-source="${esc(page.path)}" data-quote="${esc(span.quote)}">核对原页 · ${esc(page.name)} 第 ${esc(page.page)} 页</button>` : '原页定位待核对'}`;
      }).join('');
      return `<article class="record-card"><strong>${esc(record.field)} · ${esc(record.id)}</strong>
        <p>当前归到：${esc(record.object_name || record.object)}</p>${evidence}<p><button data-review-fact="${esc(record.id)}">更正归属 / 暂不采用</button></p></article>`;
    }).join('');
  }

  function assessmentHTML(){
    return `<section class="assessment-handoff"><h3>风险研判</h3><p>边坡入库后，可查看风险研判结果和依据。</p><a class="button secondary" href="${esc(assessmentUrl('./slope-assessment.html'))}">打开风险研判</a></section>`;
  }
  function runErrors(){return (workspace.errors||[]).map(e=>`<p class="small">${esc(e)}</p>`).join('');}
  function summary(){const s=current.summary||{};return `<div class="run-summary compact-summary"><div class="stats">${[['pages','资料页'],['facts','识别值'],['objects','识别对象']].map(([k,l])=>`<div><b>${number(s[k])}</b><small>${l}</small></div>`).join('')}</div><div class="summary-context"><p>${active(current.processing_status)?'正在处理资料，结果持续保存':s.facts?'识别内容已保存':'本次没有可核对的识别值'}</p>${s.archived_sheet_pages?`<p>其中 ${number(s.archived_sheet_pages)} 页工程图在本地归档，未送模型。<button class="text-button" data-source="${esc(workspace.pages?.find(p=>p.archived_sheet)?.path||'')}">查看原页</button></p>`:''}<details><summary>运行记录 · ${shortDate(current.started_at)}</summary><p>${esc(current.model?.model||'')} · ${current.elapsed_seconds!=null?`${(current.elapsed_seconds/60).toFixed(1)} 分钟`:''}</p>${runErrors()}${current.resumed_from?`<p>从中断任务接续。<a href="?run=${encodeURIComponent(current.resumed_from)}">查看原任务与用量</a></p>`:''}</details></div></div>`;}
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
    const controls=tab==='results'?`<div class="result-toolbar"><span data-help="识别值说明">这里显示从原文提取的识别值。入库前，可在整表中核对所属边坡、数值和原文。</span><select id="resultStage" aria-label="结果类型">${[['facts','识别值'],['objects','对象与关系'],['coverage','逐页覆盖'],['errors','缺口与错误']].map(([k,l])=>`<option value="${k}" ${k===resultStage?'selected':''}>${l}</option>`).join('')}</select><select id="resultDocument" aria-label="筛选结果文档"><option value="">全部文档</option>${(current.documents||[]).map(d=>`<option value="${esc(d.id)}" ${d.id===documentId?'selected':''}>${esc(d.name)}</option>`).join('')}</select></div>`:'<p class="muted small">查看每次模型调用的用量、耗时和截断状态。新任务只保存调用回执。</p>';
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
      const object=(current.documents||[]).flatMap(d=>d.objects||[]).find(o=>o.id===r.object);
      const title=[r.object_name||object?.name||r.name||r.object||r.id||document_id,r.field,typeof r.value==='object'?JSON.stringify(r.value):r.value,r.unit].filter(v=>v!==undefined&&v!==null&&v!=='').join(' · ');
      const sourceButtons=(links||[]).map(p=>{
        const page=(workspace.pages||[]).find(x=>x.path===p);
        if(!page)return '';
        const excerpts=evidence.filter(v=>v?.physical_page===page.page &&
          (v.document_id||document_id)===page.document_id).map(v=>v.quote).filter(Boolean).join('\n');
        return `<button data-source="${esc(p)}" data-quote="${esc(excerpts)}">核对原文 · ${esc(page.name)} 第 ${esc(page.page)} 页</button>`;
      }).join('');
      return `<article class="record-card"><h3>${esc(title)}</h3>${r.condition||r.error?`<p class="muted">${esc(r.condition||r.error)}</p>`:''}
        ${r.review_disposition==='deferred'?'<p>人工核对后暂不采用，原文保留。</p>':''}
        ${r.attribute_mapping_review==='conflict'?'<p class="library-warning">识别出的属性名称与字典不一致，需要对照原文重新选择。</p>':''}
        ${r.validation_errors?.length?`<p>${r.validation_errors.map(errorLabel).map(esc).join('<br>')}</p>`:''}
        ${quote?`<blockquote class="fact-quote">${esc(quote)}</blockquote>`:''}<details><summary>完整字段、归属与证据</summary><pre>${esc(JSON.stringify(r,null,2))}</pre></details><div class="record-links">${sourceButtons}
        ${tab==='results'&&resultStage==='facts'&&r.id&&!active(current.processing_status)?`<button data-review-fact="${esc(r.id)}">更正归属 / 暂不采用</button>`:''}</div></article>`;
    }).join('')||'<p class="muted">当前没有记录。运行中的产物可以先在右侧生成文件查看。</p>';
    return controls+records+`<div class="pagination"><button data-page="${Math.max(0,offset-30)}" ${offset===0?'disabled':''}>上一页</button><span>${current.count?offset+1:0}–${Math.min(offset+30,current.count||0)} / ${current.count||0}</span><button data-page="${offset+30}" ${offset+30>=(current.count||0)?'disabled':''}>下一页</button></div>`;
  }
  function render(){
    $('taskTitle').textContent=draft?'新建智能识别任务':(current.documents||[]).map(d=>d.name.replace(/\.pdf$/i,'')).join('、')||(active(current.processing_status)?'正在准备所选资料':'选择资料，开始识别');$('taskTitle').title=$('taskTitle').textContent;
    $('runStatus').textContent=draft?'新任务':stateNames[current.processing_status]||'新任务';$('runStatus').className='status '+(current.processing_status||'');
    document.querySelectorAll('[data-tab]').forEach(b=>b.classList.toggle('active',b.dataset.tab===tab));document.querySelector('.task-more>summary').textContent=tab==='trace'?'执行轨迹 ▾':tab==='calls'?'模型调用 ▾':'过程详情';
    const transportErrors=[...new Set([...(current.errors||[]),...(workspace.errors||[]),...(globalJob.run_id===runId&&globalJob.error?[globalJob.error]:[])])];
    const html=pendingStart?`<p role="status">${esc(globalJob.run_id===runId?globalJob.message:'任务已启动，正在准备所选资料…')}</p>`:draft||!current.run_id?welcome():summary()+recoveryPanel(transportErrors)+reviewPanel()+(tab==='library'?libraryHTML():tab==='assessment'?assessmentHTML():tab==='chat'||tab==='trace'?traceHTML():resultsHTML());
    if(signature!==html){const feed=$('feed'),wasBottom=feed.scrollHeight-feed.scrollTop-feed.clientHeight<70,oldTop=feed.scrollTop;const open=[...feed.querySelectorAll('details[open]')].map((d)=>d.parentElement?.querySelector('h3')?.textContent);feed.innerHTML=html;signature=html;for(const d of feed.querySelectorAll('details'))if(open.includes(d.parentElement?.querySelector('h3')?.textContent)&&d.parentElement?.querySelector('h3'))d.open=true;feed.scrollTop=active(current.processing_status)&&wasBottom?feed.scrollHeight:oldTop;}
    const u=current.usage||{};$('usage').textContent=current.run_id&&!draft?`输入 ${number(u.prompt_tokens)} · 输出 ${number(u.completion_tokens)}${u.ocr_requests?` · OCR ${number(u.ocr_requests)} 次`:""}`:'';$('usage').title=`缓存命中 ${number(u.prompt_cache_hit_tokens)} · 新输入 ${number(u.prompt_cache_miss_tokens)}`;
    $('activity').textContent=globalJob.run_id===runId&&globalJob.message?globalJob.message:workspace.active?`正在执行第 ${workspace.active.step} 步 · 已请求 ${current.summary?.calls||0} 次`:`正在处理资料 · 已请求 ${current.summary?.calls||0} 次`;
    history();updateActions();libraryActions();$('taskComposer').hidden=!draft&&!!current.run_id&&!active(current.processing_status);$('finishedActions').hidden=draft||!current.run_id||active(current.processing_status);document.querySelector('.tabs').hidden=draft||!current.run_id;remember();if(restoreScroll&&current.run_id){restoreScroll=false;try{$('feed').scrollTop=Number(sessionStorage.getItem('slopekg-agent-scroll:'+runId+':'+tab))||0;}catch(_){}}
  }
  function side(){
    const pages=workspace.pages||[],previous=$('pageSelect').value;
    $('pageSelect').innerHTML=pages.length?pages.map(p=>`<option value="${esc(p.path)}">${esc(p.name)} · 物理 ${p.page} 页${p.archived_sheet?' · 工程图仅归档':''}</option>`).join(''):'<option value="">暂无原页</option>';
    if(pages.some(p=>p.path===previous))$('pageSelect').value=previous;
    if(sourceToRestore&&pages.some(p=>p.path===sourceToRestore)){$('pageSelect').value=sourceToRestore;sourceToRestore='';}
    if(pageToRestore){const match=pages.find(p=>p.page===pageToRestore&&(!documentId||p.path.includes(documentId)));if(match){$('pageSelect').value=match.path;pageToRestore=0;document.querySelector('.workspace').classList.remove('evidence-hidden');}}
    $('pageCount').textContent=pages.length?`${pages.length} 页`:'';image();
    $('outputFiles').innerHTML=(workspace.files||[]).map(f=>`<button data-file="${esc(f.path)}"><i class="file-icon">▤</i><span>${esc(f.name)}<small>${(f.bytes/1024).toFixed(1)} KB · ${f.path.includes('/scratch/')?'中间文件':'交付文件'}</small></span></button>`).join('')||'<p class="muted small">Agent 生成的报告、事实和裁图会显示在这里。</p>';
    const names={root:'本次任务目录',inputs:'原页与辅助文字',outputs:'识别结果',trace:'Agent 消息与操作',exchanges:'模型调用回执'};
    $('storagePaths').innerHTML=Object.entries(workspace.storage||{}).map(([k,v])=>`<dt>${names[k]||esc(k)}</dt><dd>${esc(v)}</dd>`).join('');
    $('auditLinks').innerHTML=(current.artifacts||[]).map(p=>`<a href="${artifact(p)}" target="_blank" rel="noopener">${esc(label(p))} ↗</a>`).join('');
  }
  function image(){const p=$('pageSelect').value,items=workspace.pages||[],i=items.findIndex(x=>x.path===p),key=runId+':'+p;$('pagePosition').textContent=i<0?'—':`${i+1} / ${items.length}`;$('pagePrev').disabled=i<=0;$('pageNext').disabled=i<0||i>=items.length-1;if(key===loadedImage)return;loadedImage=key;$('fullImage').hidden=!p;$('fullImage').href=p?artifact(p):'#';$('imageBox').innerHTML=p?`<img src="${artifact(p)}" alt="${esc(items[i]?.name)} 物理第${items[i]?.page}页" data-file="${esc(p)}">`:'<p>选择任务后查看原图</p>';$('imageBox').querySelector('img')?.addEventListener('error',()=>{$('imageBox').innerHTML='<p>原页加载失败，请刷新或打开完整原图。</p>';});}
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
      const conflicts = ownershipIds(trace.errors || []);
      if(tab === 'assessment' && conflicts.length) {
        const key = JSON.stringify([runId, conflicts, data.finished_at, data.summary?.facts, data.candidate_review?.revision]);
        if(key === current.conflictKey) data.conflictRows = current.conflictRows;
        else data.conflictRows = await conflictRows(runId, conflicts);
        data.conflictKey = key;
        if(seq!==revision)return;
      }
      current=data;workspace=trace;if(tab==='auto')tab=active(current.processing_status)?'chat':'library';side();}
    render();error(jobWarning);
  }catch(e){if(seq===revision){render();error('读取失败：'+e.message);}}finally{if(seq===revision)timer=setTimeout(refresh,busy?1600:6000);}}
  function choose(){if(busy||sending)return;if(!$('filesDialog').open)$('filesDialog').showModal();}
  function pickRun(id){jobWarning='';jobId='';pendingStart=null;saveScroll();$('sourceQuote').hidden=true;$('feed').textContent='正在读取任务…';sourceToRestore='';pageToRestore=0;draft=false;tab='auto';restoreScroll=true;runId=id;offset=0;traceOffset=-1;documentId='';workspace={};current={};loadedImage='';signature='';$('feed').scrollTop=0;error();document.querySelector('.workspace').classList.remove('show-tasks');const url=new URL(location.href);url.searchParams.set('run',id);historyReplace(url);refresh();}
  function historyReplace(url) {
    window.history.replaceState(null, '', url);
    const activeLink=document.querySelector('.method-nav a.active');
    if(activeLink)activeLink.href=location.href;
  }
  function enterJob(job){
    if(!job.run_id)throw Error('服务未返回新任务编号，请刷新服务版本后再试');
    jobWarning='';jobId=job.id;runId=job.run_id;pendingStart={jobId,runId};pendingResume=null;draft=false;tab='chat';offset=0;traceOffset=-1;documentId='';signature='';busy=true;current={run_id:runId,processing_status:'preparing',documents:(job.options?.input_pdfs||[...selected]).map(p=>({name:files.find(f=>(f.source_ref||f.path)===p)?.name||'所选资料'}))};globalJob=job;blockingJob=job;workspace={};render();
  }
  async function start(prepareOnly){if(busy||sending)return;sending=true;updateActions();error();$('feed').textContent='正在提交本次任务…';try{const j=await requestJson('/api/pipeline/jobs',{method:'POST',body:{recognizer:'agent',input_pdfs:[...selected],model_profile:$('model').value,prepare_only:prepareOnly,allow_external:!prepareOnly,agent_settings:{task_instruction:$('instruction').value,...($('archiveSheets').checked?{}:{archive_sheets:false})}}});enterJob(j);await refresh();}catch(e){signature='';render();error(e.message);}finally{sending=false;updateActions();}}
  async function resume(){
    if(busy||sending||pendingResume||!current.can_resume)return;
    const source=runId,known=new Set(runs.map(r=>r.run_id));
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
      enterJob(job);
      await refresh();
    }catch(e){
      if(runId===source)resumeError=e.status===409?'已有任务正在处理，请完成或停止后再接续。':e.message;
    }finally{sending=false;render();}
  }
  async function detail(title,loader){const seq=++detailRevision;$('detailTitle').textContent=title;$('detailBody').textContent='正在读取…';if(!$('detailDialog').open)$('detailDialog').showModal();try{const html=await loader();if(seq===detailRevision)$('detailBody').innerHTML=html;}catch(e){if(seq===detailRevision)$('detailBody').textContent='读取失败：'+e.message;}}
  function previewFile(path){const id=runId,url=artifact(path,id);detail(label(path),async()=>{if(/\.(png|jpg|jpeg|webp)$/i.test(path))return `<img src="${url}" alt="${esc(label(path))}">`;const response=await fetch(url);if(!response.ok)throw Error('HTTP '+response.status);const size=Number(response.headers.get('Content-Length'));if(size>2*1024*1024){await response.body?.cancel();return `<p>完整文件 ${(size/1024/1024).toFixed(1)} MB，包含全部原始内容。</p><p><a href="${url}" target="_blank" rel="noopener" download>下载完整文件</a> · <a href="${url}" target="_blank" rel="noopener">在新页打开完整内容</a></p>`;}const text=await response.text();return `<p><a href="${url}" target="_blank" rel="noopener" download>下载完整文件</a></p>${path.endsWith('.md')?`<div class="message-body">${rich(text)}</div>`:`<pre>${esc(text)}</pre>`}`;});}
  document.addEventListener('click',e=>{const b=e.target.closest('button,a,img');if(!b)return;if(b.dataset.run)pickRun(b.dataset.run);if(b.hasAttribute('data-choose'))choose();if(b.hasAttribute('data-new-task'))$('newTask').click();if(b.dataset.tab){saveScroll();tab=b.dataset.tab;restoreScroll=false;document.querySelector('.task-more').open=false;offset=0;signature='';$('feed').scrollTop=0;refresh();}if(b.hasAttribute('data-earlier')){traceOffset=Number(b.dataset.earlier);signature='';refresh();}if(b.hasAttribute('data-page')){offset=Number(b.dataset.page);signature='';$('feed').scrollTop=0;refresh();}if(b.dataset.file)previewFile(b.dataset.file);if(b.dataset.event){const id=runId;detail('Agent 工具操作 · 完整输入与返回',async()=>`<pre>${esc(JSON.stringify((await getJson('/api/agent-recognition/workspace?'+new URLSearchParams({run:id,event:b.dataset.event}))).event,null,2))}</pre>`);}if(b.dataset.source){$('pageSelect').value=b.dataset.source;$('sourceQuote').textContent=b.dataset.quote||'';$('sourceQuote').hidden=!b.dataset.quote;showSide(false);document.querySelector('.workspace').classList.remove('evidence-hidden');document.querySelector('.workspace').classList.add('show-evidence');image();remember();}});
  $('feed').addEventListener('click',async e=>{const b=e.target.closest('[data-store-reviewed]');if(!b)return;b.disabled=true;try{await requestJson('/api/agent-recognition/store',{method:'POST',body:{run_id:runId,candidate_revision:current.candidate_review?.revision||0}});await refresh();}catch(err){error(err.message);}finally{b.disabled=false;}});
  $('feed').addEventListener('click',e=>{const b=e.target.closest('[data-review-fact]');if(b)reviewFact(b.dataset.reviewFact);});
  $('feed').addEventListener('click',e=>{if(e.target.closest('[data-resume]'))resume();});
  $('feed').addEventListener('click',e=>{
    if(e.target.closest('[data-store]'))openLibrary();
  });
  $('feed').addEventListener('change',e=>{if(e.target.id==='resultStage'){resultStage=e.target.value;offset=0;refresh();}if(e.target.id==='resultDocument'){documentId=e.target.value;offset=0;refresh();}});
  $('files').addEventListener('change',e=>{if(e.target.type==='checkbox'){if(e.target.checked)selected.add(e.target.value);else selected.delete(e.target.value);updateActions();}});
  $('chooseFiles').onclick=choose;$('confirmFiles').onclick=()=>{if(!selected.size){$('uploadStatus').textContent='请先选择至少一份 PDF';return;}draft=true;runId='';jobId='';pendingStart=null;current={};workspace={};signature='';historyReplace('/web/pdf-ingestion.html?new=1');$('filesDialog').close();render();$('instruction').focus();};$('searchFiles').oninput=renderFiles;$('model').onchange=()=>{endpoint();};
  $('newTask').onclick=()=>{$('archiveSheets').checked=true;jobWarning='';jobId='';pendingStart=null;saveScroll();$('sourceQuote').hidden=true;draft=true;restoreScroll=false;clearTimeout(timer);revision++;tab='chat';runId='';current={};workspace={};selected.clear();$('instruction').value='';signature='';document.querySelector('.workspace').classList.remove('show-tasks');const url=new URL(location.href);url.search='?new=1';historyReplace(url);side();render();choose();refresh();};
  $('nextLibrary').onclick=openLibrary;
  $('deleteTask').onclick=()=>window.SlopeKGDeletion.open({kind:'task',id:runId,route:'agent'});
  document.addEventListener('record-deleted',e=>{
    const target=e.detail;if(target.kind!=='task'||target.route!=='agent')return;
    e.preventDefault();clearTimeout(timer);revision++;
    runs=runs.filter(r=>r.run_id!==target.id);runsLoaded=true;
    if(runId===target.id){
      runId='';jobId='';jobWarning='';pendingStart=null;pendingResume=null;draft=true;tab='chat';
      current={};workspace={};signature='';loadedImage='';restoreScroll=false;
      sourceToRestore='';pageToRestore=0;documentId='';offset=0;traceOffset=-1;
      selected.clear();$('instruction').value='';
      historyReplace('/web/pdf-ingestion.html?new=1');side();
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
  $('upload').onclick=()=>$('uploadInput').click();$('uploadInput').onchange=async()=>{const chosen=[...$('uploadInput').files];if(!chosen.length)return;const data=new FormData();chosen.forEach(f=>data.append('files',f,f.name));$('upload').disabled=true;$('uploadStatus').textContent='正在上传并建立本地资料索引…';try{const response=await fetch('/api/documents/upload',{method:'POST',body:data}),result=await response.json();if(!response.ok)throw Error(result.error||response.status);await catalog();for(const f of result.files||[])selected.add(f.source_document_id&&f.source_sha256?f.source_document_id+'@'+f.source_sha256:files.find(x=>x.name===f.file_name)?.source_ref||f.file_name);renderFiles();$('uploadStatus').textContent=result.message;refresh();}catch(e){$('uploadStatus').textContent=e.message;}finally{$('upload').disabled=false;$('uploadInput').value='';}};
  if(query.get('evidence')==='1'){document.querySelector('.workspace').classList.remove('evidence-hidden');document.querySelector('.workspace').classList.add('show-evidence');}
  $('feed').addEventListener('scroll',saveScroll,{passive:true});window.addEventListener('pagehide',saveScroll);
  render();
  catalog().then(()=>{if(draft){render();}}).catch(e=>error(e.message));refresh();
})();
