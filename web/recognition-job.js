/* Progress shared by the Basic and Visual pages. */
(function () {
  'use strict';
  const {getJson, escapeHtml: esc} = window.SlopeKGApi, el = id => document.getElementById(id);
  const route = window.SlopeKGNav.currentMethod;
  const states = {queued:'排队中', running:'处理中', completed:'已完成', failed:'失败', partial:'部分完成', prepared:'准备完成', interrupted:'已中断', cancelled:'已停止'};
  const stages = {queued:'等待执行', preparing:'准备资料', parsing:'逐页解析', ocr:'识别扫描页', extracting:'提取属性', graph:'更新图谱', writing:'保存结果', completed:'已完成', failed:'处理失败', upload:'上传文件'};
  let pinnedId = new URL(location.href).searchParams.get('job') || '', occupying = false;
  let activeId = pinnedId, busy = false, timer, finished = '', version=0, flight=false;
  function setProgress(percent, stage, message, status = 'running') {
    const value = Math.max(0, Math.min(100, Number(percent || 0)));
    const indeterminate = stage?.startsWith('visual_') && status === 'running';
    el('jobPercent').textContent = indeterminate ? '执行中' : `${Math.round(value)}%`;
    el('jobProgressBar').style.width = `${value}%`;
    const track = document.querySelector('.job-progress-track');
    track.classList.toggle('indeterminate', indeterminate); track.setAttribute('aria-valuenow', Math.round(value));
    el('jobStage').textContent = stages[stage] || (stage?.startsWith('visual_') ? '读取页面' : stage) || '等待开始';
    el('jobMessage').textContent = message || '正在处理';
    el('jobStatus').textContent = states[status] || status;
    el('jobStatus').className = `badge ${status === 'completed' ? 'available' : status === 'failed' ? 'missing' : 'pending'}`;
  }
  function render(job) {
    if(!job)return;
    if(job.status==='none'){
      version++;activeId='';busy=false;finished='';clearTimeout(timer);
      setProgress(0,'queued','暂无任务','none');el('jobStatus').textContent='暂无任务';
      el('jobDetails').replaceChildren();el('jobError').hidden=true;el('jobError').textContent='';
      window.dispatchEvent(new CustomEvent('pipeline:busy',{detail:false}));return;
    }
    const options = job.options || {}, jobRoute = options.recognizer || (job.id === activeId ? route : 'basic');
    if ((jobRoute === 'multimodal' ? 'visual' : jobRoute) !== route) {
      version++;busy=false;clearTimeout(timer);
      const blocked=occupying||['running','queued'].includes(job.status);
      window.dispatchEvent(new CustomEvent('pipeline:busy',{detail:blocked}));
      if(pinnedId){activeId=pinnedId;el('jobStatus').textContent='任务路线不匹配';el('jobMessage').textContent='该链接不是本识别路线的任务，请从对应路线打开。';el('jobDetails').replaceChildren();el('jobError').hidden=true;if(blocked)timer=setTimeout(poll,900);}
      return;
    }
    version++;
    activeId = job.id;
    setProgress(job.progress, job.stage, job.message, job.status);
    const result = job.result || {}, parsed = result.parsed || {}, limits = options.visual_settings;
    el('jobDetails').innerHTML = [
      ['任务编号', job.id], ['开始时间', job.started_at || job.created_at || '等待中'],
      ['处理设置', route === 'visual'
        ? `${options.input_pdfs?.length || 0} 份 PDF / 上限 ${limits?.max_calls ?? 200} 次调用 / 并发 ${limits?.model_concurrency ?? 1}`
        : `OCR 最多 ${options.ocr_pages ?? 0} 页 / ${String(options.ocr_device || 'auto').toUpperCase()} / 渲染并发 ${options.ocr_workers ?? 4} / 批量 ${options.ocr_batch_size || '自动'}`],
      route === 'visual' && result.summary ? ['识别结果', `${result.summary.facts ?? 0} 条 / 已核验 ${result.summary.verified_model ?? 0} 条 / 待核对 ${result.summary.pending ?? 0} 条`] : null,
      parsed.documents != null ? ['已解析', `${parsed.documents} 份 PDF / ${parsed.pages} 页`] : null,
    ].filter(Boolean).map(([label, value]) => `<div class="detail-row"><small>${esc(label)}</small>${esc(value)}</div>`).join('');
    el('jobError').hidden = !job.error; el('jobError').textContent = job.error || '';
    busy = ['running', 'queued'].includes(job.status);
    window.dispatchEvent(new CustomEvent('pipeline:busy', {detail:busy||occupying}));
    clearTimeout(timer);
    if (busy) timer = setTimeout(poll, 900);
    else if (finished !== `${job.id}:${job.updated_at}:${job.status}`) {
      finished = `${job.id}:${job.updated_at}:${job.status}`;
      window.dispatchEvent(new CustomEvent('pipeline:finished', {detail:job}));
    }
  }
  async function poll() {
    if (!activeId) return;
    if(flight){clearTimeout(timer);timer=setTimeout(poll,900);return;}
    flight=true;const seq=version,id=activeId;
    try {
      if(pinnedId){const latest=await getJson('/api/pipeline/jobs/latest');if(seq!==version)return;occupying=['running','queued'].includes(latest.status);window.dispatchEvent(new CustomEvent('pipeline:busy',{detail:busy||occupying}));}
      const job=await getJson('/api/pipeline/jobs/' + encodeURIComponent(id));if(seq===version)render(job);
    }
    catch (error) {
      if(seq!==version)return;
      if (error.status === 404) render({id, options:{recognizer:route}, status:'interrupted', stage:'failed', message:'指定任务已不存在，请从任务列表选择其他记录。', error:'任务记录已不存在：' + error.message});
      else {el('jobMessage').textContent = '任务状态读取失败：' + error.message; timer = setTimeout(poll, 1500);}
    } finally {flight=false;}
  }
  async function refresh() {
    const refreshVersion=version;
    try {
      if (busy || pinnedId) await poll();
      else {if(flight)return;flight=true;const seq=version;try{const job=await getJson('/api/pipeline/jobs/latest');if(seq===version)render(job);}finally{flight=false;}}
    } catch (error) {if(refreshVersion===version){el('jobError').hidden = false; el('jobError').textContent = '任务状态读取失败：' + error.message;}}
  }
  function selectJob(job){
    if(pinnedId&&job?.id&&job.id!==pinnedId){pinnedId=job.id;const url=new URL(location.href);url.searchParams.set('job',pinnedId);history.replaceState(null,'',url);}
    render(job);
  }
  window.SlopeKGJob = {render:selectJob, setProgress};
  window.addEventListener('pipeline:job', event => selectJob(event.detail));
  el('refreshBtn').addEventListener('click', refresh);
  refresh();
  setInterval(() => {if (!busy && !document.hidden) refresh();}, 5000);
})();
