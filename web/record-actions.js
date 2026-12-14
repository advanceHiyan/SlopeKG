/* Business-owned record lists and recovery, shared by their existing pages. */
(function () {
  'use strict';
  const {getJson, escapeHtml: esc} = window.SlopeKGApi;
  const q = new URLSearchParams(location.search), hosts = [...document.querySelectorAll('[data-record-kinds]')];
  const states = {completed:'已完成', failed:'失败', partial:'部分完成', running:'识别中', preparing:'准备中',
    queued:'排队中', interrupted:'已中断', cancelled:'已停止', saved:'已保存', prepared:'准备完成'};
  let generation = 0, flight = null, refreshAgain = false;
  const views = new WeakMap(), pageSize = 10;
  const removed = new Set();
  const targetKey = target => JSON.stringify([target.kind,target.id,target.route||'']);
  const categories = [['business','日常评估'],['test','测试评估'],['debug','调试与测试'],['pilot','历史试算'],['execution','执行过程'],['all','全部']];
  const dateText = value => value && !Number.isNaN(Date.parse(value)) ? new Date(value).toLocaleString('zh-CN',{hour12:false}) : '时间未记录';
  function rowHTML(x, i, selected) {
    const title = /^(source-object:|(?:agentcase|debugcase|workspacecase|hybrid|fact|attr)_)/.test(x.label || '') ? '名称未记录的记录' : x.label;
    const sourceNames = x.source_names || [];
    const caption = [x.category_label, x.test_label].filter(Boolean).join(' · ');
    const status = states[x.status] || x.status;
    const removal = x.target.kind === 'assessment' ? '删除评估记录' : '删除';
    const meta = [x.created_at ? '创建于 '+dateText(x.created_at) : '', x.version_label].filter(Boolean).join(' · ');
    return `<article class="record-row ${selected ? 'record-selected' : ''}"><div class="record-description"><div class="record-title"><strong>${esc(title)}</strong>${status?`<span class="record-status ${x.tone==='error'?'record-error':''}">${esc(status)}</span>`:''}</div>
      ${caption?`<small class="record-category">${esc(caption)}</small>`:''}
      ${x.period||x.scenario?`<p class="record-scope">${esc([x.period?'资料时期：'+x.period:'',x.scenario].filter(Boolean).join(' · '))}</p>`:''}
      ${sourceNames.length?`<p class="record-source">来源：${esc(sourceNames.length>1?sourceNames[0]+` 等 ${sourceNames.length} 份资料`:sourceNames[0])}</p>`:''}
      ${x.issue?`<p class="record-issue">${esc(x.issue.length>80?x.issue.slice(0,80)+'…':x.issue)}</p>`:''}
      ${x.target.kind==='task'?`<p class="record-scope">已保存 ${(x.drafts||0)+(x.linked_sources||0)} 份识别资料</p>`:''}
      ${meta?`<small>${esc(meta)}</small>`:''}
      ${x.result_summary&&x.result_summary!=='尚未形成确定等级'?`<p class="record-result-summary">${esc(x.result_summary.length>80?x.result_summary.slice(0,80)+'…':x.result_summary)}</p>`:''}
      ${(x.errors||[]).length?`<p role="alert">${esc(x.errors.map(e=>typeof e==='string'?e:e.reason||e.message||'任务执行出错').join('；'))}</p>`:''}
      <details class="record-meta"><summary>记录详情</summary>${x.issue?`<p>${esc(x.issue)}</p>`:''}${x.result_summary?`<p>${esc(x.result_summary)}</p>`:''}${x.next_action?`<p>下一步：${esc(x.next_action)}</p>`:''}${sourceNames.length>1?`<ul>${sourceNames.map(s=>`<li>${esc(s)}</li>`).join('')}</ul>`:''}<small>记录编号：${esc(x.target.id)}</small></details></div>
      <div class="record-buttons">${x.target.kind==='task'&&x.target.route!=='agent'?`<button data-view-index="${i}">查看结果</button>`:x.target.kind==='assessment_run'&&!x.parent_url?`<button data-info-index="${i}">查看执行信息</button>`:`<a href="${esc(window.SlopeKGNav?.withReturn(x.parent_url||x.url)||x.parent_url||x.url)}">${esc(x.view_label||'查看')}</a>`}<button data-delete-index="${i}" aria-label="${removal} ${esc(title)}">${removal}…</button></div></article>`;
  }
  function renderRecords(host, items, pending, selected) {
    items=items.filter(x=>!removed.has(targetKey(x.target)));
    pending=pending.filter(x=>!removed.has(targetKey(x.target)));
    let view=views.get(host);
    if(!view){
      const chosen=items.find(selected);
      view={filter:chosen?.category||'business',search:'',page:0,locate:true};views.set(host,view);
      const tools=document.createElement('div');tools.className='record-tools';
      tools.innerHTML=(host.dataset.recordKinds.includes('assessment')?'<label>记录类型<select data-record-filter aria-label="评估记录类型"></select></label>':'')+'<label class="record-search">搜索<input type="search" data-record-search placeholder="名称、资料或日期" aria-label="搜索记录"></label><span data-record-count role="status"></span>';
      host.querySelector('[data-record-list]').before(tools);
    }
    const tools=host.querySelector('.record-tools'), body=host.querySelector('[data-record-list]');
    view.items=items;view.pending=pending;view.selected=selected;
    const filter=tools.querySelector('[data-record-filter]');
    if(filter){filter.innerHTML=categories.map(([id,label])=>`<option value="${id}">${label}（${id==='all'?items.length:items.filter(x=>(x.category||'business')===id).length}）</option>`).join('');filter.value=view.filter;}
    const search=tools.querySelector('[data-record-search]');search.value=view.search;
    function paint(){
      const query=view.search.trim().toLowerCase();
      const matches=items.filter(x=>(!filter||view.filter==='all'||(x.category||'business')===view.filter)&&(!query||[x.label,x.status,x.period,x.scenario,x.created_at,...(x.source_names||[])].join(' ').toLowerCase().includes(query)))
        .sort((a,b)=>(b.created_at||'').localeCompare(a.created_at||''));
      if(view.locate){const index=matches.findIndex(selected);if(index>=0)view.page=Math.floor(index/pageSize);view.locate=false;}
      view.page=Math.min(view.page,Math.max(0,Math.ceil(matches.length/pageSize)-1));
      const visible=matches.slice(view.page*pageSize,(view.page+1)*pageSize);
      tools.querySelector('[data-record-count]').textContent=`${matches.length} 条记录`;
      const summary=host.querySelector(':scope > summary');
      if(!summary.dataset.title)summary.dataset.title=summary.textContent;
      const logs = filter ? items.filter(x => x.category === 'execution').length : 0;
      summary.textContent=summary.dataset.title+(logs ? `（${items.length - logs} 条评估，${logs} 条执行记录）` : `（${items.length}）`);
      body.innerHTML=pending.map((p,i)=>`<div class="record-row" role="alert"><div><strong>删除未完成 · ${esc(p.label||'待清理记录')}</strong>${window.SlopeKGDeletion.failureHTML(p)}</div><button data-retry-index="${i}">重试清理</button></div>`).join('')+
        (visible.map((x,i)=>rowHTML(x,i,selected(x))).join('')||'<p class="record-empty">'+(items.length?'此分类下没有符合条件的记录。':'暂无记录。')+'</p>')+
        (matches.length>pageSize?`<nav class="record-pagination" aria-label="记录分页"><button data-record-page="${view.page-1}" ${view.page?'':'disabled'}>上一页</button><span>第 ${view.page+1} / ${Math.ceil(matches.length/pageSize)} 页</span><button data-record-page="${view.page+1}" ${(view.page+1)*pageSize>=matches.length?'disabled':''}>下一页</button></nav>`:'');
      body.onclick=e=>{
        const b=e.target.closest('button');if(!b)return;
        if(b.dataset.retryIndex!==undefined)window.SlopeKGDeletion.resume(pending[Number(b.dataset.retryIndex)]);
        if(b.dataset.deleteIndex!==undefined)window.SlopeKGDeletion.open(visible[Number(b.dataset.deleteIndex)].target);
        if(b.dataset.viewIndex!==undefined)viewTask(visible[Number(b.dataset.viewIndex)]);
        if(b.dataset.infoIndex!==undefined){const x=visible[Number(b.dataset.infoIndex)], d=document.createElement('dialog');d.className='record-dialog';d.innerHTML=`<form method="dialog" class="dialog-heading"><h2>${esc(x.label)}</h2><button>关闭</button></form><p>${esc(x.status)}</p><p>${esc(x.result_summary||'')}</p><small>执行编号：${esc(x.target.id)}</small>`;document.body.append(d);d.addEventListener('close',()=>d.remove());d.showModal();}
        if(b.dataset.recordPage!==undefined){view.page=Number(b.dataset.recordPage);paint();body.scrollTop=0;}
      };
    }
    if(filter)filter.onchange=()=>{view.filter=filter.value;view.page=0;paint();};
    search.oninput=()=>{view.search=search.value;view.page=0;paint();};
    paint();
  }
  function refresh(invalidate = false) {
    if (flight) { if (invalidate === true) refreshAgain = true; return flight; }
    flight = load().finally(() => {
      flight = null;
      if (refreshAgain) { refreshAgain = false; refresh(); }
    });
    return flight;
  }
  async function load() {
    const revision = ++generation;
    try {
      const data = await getJson('/api/deletions/catalog');
      if (revision !== generation) return;
      for (const host of hosts) {
        const kinds = host.dataset.recordKinds.split(','), route = host.dataset.recordRoute;
        const owns = target => kinds.includes(target.kind) && (!route || route === target.route);
        const selected = x => x.target.kind === q.get('record_kind') && x.target.id === q.get('record_id') &&
          (!q.get('record_route') || x.target.route === q.get('record_route'));
        const listKinds = (host.dataset.listKinds || host.dataset.recordKinds).split(',');
        const items = data.items.filter(x => owns(x.target) && listKinds.includes(x.target.kind) &&
          (selected(x) || !host.hasAttribute('data-unlisted-only') || x.target.id.startsWith('job-')));
        const pending = (data.pending || []).filter(x => owns(x.target));
        const body = host.querySelector('[data-record-list]');
        renderRecords(host,items,pending,selected);
        if (host.hasAttribute('data-unlisted-only')||host.hasAttribute('data-hide-empty')) host.hidden = !pending.length && !items.length;
        const match = items.find(selected);
        if ((match || pending.length) && !host.dataset.located) {
          host.dataset.located = '1'; host.open = true;
          if (match) body.querySelector('.record-selected')?.scrollIntoView({block:'nearest'});
        }
      }
    } catch (e) {
      for (const host of hosts) { host.hidden = false; host.querySelector('[data-record-list]').textContent = '记录读取失败：' + e.message; }
    }
  }
  async function viewTask(item) {
    const dialog = document.createElement('dialog'); dialog.className = 'record-dialog';
    dialog.innerHTML = `<form method="dialog" class="dialog-heading"><h2>${esc(item.label)}</h2><button>关闭</button></form><p role="status">读取结果…</p><div data-result></div>`;
    document.body.append(dialog); dialog.addEventListener('close', () => dialog.remove()); dialog.showModal();
    try {
      const params = new URLSearchParams({route:item.target.route, run:item.target.id});
      const catalog = await getJson('/api/recognition-debug/catalog?' + params);
      if(!dialog.open)return;
      dialog.querySelector('[role=status]').textContent = states[catalog.status] || catalog.status || '已保存';
      const result = dialog.querySelector('[data-result]');
      if (!catalog.documents.length) { result.textContent = '该任务没有产生可查看的资料结果。'; return; }
      result.innerHTML = `<div class="action-row"><label>内容 <select data-stage>${catalog.stages.map(s => `<option value="${esc(s.id)}">${esc(s.id==='facts'?'识别结果':s.id==='errors'?'失败与未完成项':s.label)}</option>`).join('')}</select></label><button data-prev>上一页</button><button data-next>下一页</button><span data-count></span></div><div data-rows></div><p><a href="./slope-library.html?${esc(params)}">打开资料库 →</a></p>`;
      let offset = 0, version = 0;
      const select = result.querySelector('select');
      const documents = document.createElement('select'); documents.setAttribute('aria-label', '结果资料');
      documents.innerHTML = catalog.documents.map(d => `<option value="${esc(d.id)}">${esc(d.name)}</option>`).join('');
      result.querySelector('.action-row').prepend(documents);
      if (catalog.stages.some(s => s.id === 'facts')) select.value = 'facts';
      async function rows() {
        const current = ++version; params.set('document', documents.value); params.set('stage', select.value); params.set('offset', offset); params.set('limit', 25);
        try {
          const data = await getJson('/api/recognition-debug?' + params); if (current !== version || !dialog.open) return;
          result.querySelector('[data-rows]').innerHTML = (data.rows || []).map(row => {
            const r = row.record || row;
            return `<article class="record-result"><strong>${esc([r.subject || r.name || r.field || r.stage || '记录', r.value, r.unit].filter(v => v !== undefined).join(' · '))}</strong>${r.text ? `<p>${esc(r.text)}</p>` : ''}<details><summary>记录详情</summary><pre>${esc(JSON.stringify(r, null, 2))}</pre></details></article>`;
          }).join('') || '<p>本阶段没有记录。</p>';
          const count = data.count ?? data.total ?? 0;
          result.querySelector('[data-count]').textContent = `${count ? offset + 1 : 0}–${Math.min(offset + 25, count)} / ${count}`;
          result.querySelector('[data-prev]').disabled = !offset; result.querySelector('[data-next]').disabled = offset + 25 >= count;
        } catch (e) { if(current===version&&dialog.open)dialog.querySelector('[role=status]').textContent = '结果读取失败：' + e.message; }
      }
      select.onchange = () => {offset = 0; rows();};
      documents.onchange = () => {offset = 0; rows();};
      result.querySelector('[data-prev]').onclick = () => {offset = Math.max(0, offset - 25); rows();};
      result.querySelector('[data-next]').onclick = () => {offset += 25; rows();};
      await rows();
    } catch (e) { dialog.querySelector('[role=status]').textContent = '结果读取失败：' + e.message; }
  }
  document.addEventListener('records-changed', () => refresh(true));
  document.addEventListener('record-deleted', e => {
    const target=e.detail;
    const owned=hosts.some(h=>h.dataset.recordKinds.split(',').includes(target.kind)&&(!h.dataset.recordRoute||h.dataset.recordRoute===target.route));
    if(!owned)return;
    removed.add(targetKey(target));
    for(const host of hosts){const view=views.get(host);if(view)renderRecords(host,view.items,view.pending,view.selected);}
    const params=new URLSearchParams(location.search);
    const isOpen=['record_id','case_id','hybrid_case','run','slope_id','snapshot_id'].some(k=>params.get(k)===target.id);
    if(!isOpen&&['assessment','assessment_run'].includes(target.kind))e.preventDefault();
    if(target.kind==='task'&&target.route!=='agent'){
      const refreshButton=document.querySelector('#refresh, #refreshBtn');
      if(refreshButton){
        e.preventDefault();
        if(params.get('record_id')===target.id){for(const key of ['record_kind','record_id','record_route'])params.delete(key);history.replaceState(null,'',location.pathname+'?'+params);}
        refreshButton.click();
      }
    }
  });
  document.addEventListener('click', e => { if (e.target.closest('#refresh, #refreshBtn')) refresh(); });
  for (const host of hosts) host.addEventListener('toggle', () => { if (host.open && !flight) refresh(); });
  document.addEventListener('visibilitychange', () => {if (!document.hidden) refresh();});
  refresh();
})();
