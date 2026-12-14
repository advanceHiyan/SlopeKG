(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const {escapeHtml:h, requestJson:request} = window.SlopeKGApi;
  const args = new URLSearchParams(location.search);
  const scope = args.get('snapshot_id') ? {snapshot_id:args.get('snapshot_id')} : {slope_id:args.get('slope_id') || ''};
  const endpoint = '/api/slope-library/batch';
  // Carry the assessment only on the return link. The batch API remains scoped to the dossier.
  const backParams = new URLSearchParams(scope);
  if (scope.slope_id && args.get('hybrid_case')) backParams.set('hybrid_case',args.get('hybrid_case'));
  const back = './slope-library.html?' + backParams;
  $('return').href = back;
  const single = !!scope.slope_id;
  let data, rows, values, shared, view, busy = false, group = '', field = '', term = '', checked = false, actor = '', reason = '';
  const str = v => v == null ? '' : typeof v === 'object' ? JSON.stringify(v) : String(v);
  const display = n => n == null || n === '' ? '' : 'K' + Math.floor(n/1000) + '+' + String(Math.floor(n)%1000).padStart(3,'0') + (String(n).includes('.') ? '.'+String(n).split('.')[1] : '');
  function metres(raw) {
    const text = raw.trim().normalize('NFKC');
    const m = text.match(/^K?(\d+)\+(\d{1,3}(?:\.\d+)?)$/i);
    return m ? Number(m[1])*1000 + Number(m[2]) : /^\d+(\.\d+)?$/.test(text) ? Number(text) : null;
  }
  function place(r) { return [r.route,r.start,r.end && '至 '+r.end,r.side].filter(Boolean).join(' ') || r.parts[0] || r.name; }
  function autoName(r) {
    const label = r.parts.length === 1 ? r.parts[0].match(/(?:填方|挖方|高)?边坡$/)?.[0] : '';
    return place(r) + (label || '边坡');
  }
  const archived = () => rows.every(r=>r.slope_id);
  let previousView='values';
  const defaultItems = items => items.some(x=>x.type==='adopted') ? 'adopted' : items.some(x=>x.type==='values') ? 'values' : 'raw';
  const nextTable = {adopted:'查看档案属性 →',values:'补充资料 →',raw:'查看原始资料 →'};
  function pick(v) {
    const names = {locations:'边坡位置',values:archived()?'补充资料':'核对属性',adopted:'档案属性',raw:'原始资料',shared:'路段公共信息',summary:'确认清单'};
    const size = v === 'locations' ? rows.length : v==='adopted'||v==='values'&&!archived() ? values.filter(x=>x.type===v).length : null;
    return names[v]+ (size == null ? '' : ' '+size);
  }
  function usable(x) { return x.row.selected && !x.blocked && !x.row.issues.length; }
  const blockedSheet = () => !single && rows.length > 0 && rows.every(r=>r.issues.length);
  const sourceLink = r => back + '&case=' + encodeURIComponent(r.id);
  const changed = x => x.edit !== str(x.value) || x.editUnit !== (x.unit || '');
  const marked = x => usable(x) && x.selected && (!x.record_id || changed(x));
  const chosen = () => values.filter(marked);
  const sharedFor = r => shared.filter(f=>f.enabled && r.selected && !r.items.some(x=>x.record_id && x.field_code===f.code));
  const selectedRows = () => rows.filter(r => r.selected && (!r.slope_id || r.items.some(marked) || sharedFor(r).length));
  const rawSelected = x => x.row.selected && x.can_classify && x.toClassify;
  function pageButton(r, label, i, j) {
    const pages = (r.references || r.evidence || []).filter(e=>e.physical_page && e.quote);
    const unique = [...new Set(pages.map(e=>e.physical_page))];
    return unique.map(n=>'<button class="page" data-scan="'+i+'" data-item="'+j+'" data-page="'+Number(n)+'">'+
      h(label)+ '第 '+h(n)+' 页 ↗</button>').join(' ');
  }
  function showScan(button) {
    const row = rows[button.dataset.scan];
    const x = button.dataset.item === '-' ? row : values[button.dataset.item];
    const page = Number(button.dataset.page);
    const quotes = (x.references || x.evidence || []).filter(e=>e.physical_page === page).map(e=>e.quote);
    $('quote').textContent = [...new Set(quotes)].join('  ');
    $('scanTitle').textContent = '第 '+page+' 页 · '+place(row);
    $('scan').classList.remove('zoom');
    $('zoom').textContent = '放大';
    $('scan').src = '/api/slope-library/page?' + new URLSearchParams({page,source:x.source_hash});
    $('scanDialog').showModal();
    $('sheet').scrollTo(0,0);
  }
  function init(result) {
    data = result; values = [];
    shared=(data.fields || []).filter(f=>f.shared).map(f=>({...f,enabled:false,raw_value:'',physical_page:'',quote:''}));
    rows = data.rows.map((r,i)=>{
      const a = r.identity;
      Object.assign(r,{i, route:a.route_code || '',start:display(a.start_station_m),end:display(a.end_station_m),side:a.side || '',
        selected:!r.issues.length, special:!r.slope_id && (r.extra.length>0 || r.parts.length>1), confirmed:false});
      r.customName = r.name || '';
      r.items.forEach(x=>{
        const type = x.record_id ? 'adopted' : x.blocked ? 'raw' : 'values';
        Object.assign(x,{j:values.length,row:r,type,edit:str(x.value),editUnit:x.unit||'',selected:false});
        values.push(x);
      });
      return r;
    });
    $('sourceName').textContent = data.name;
    if (!single && !rows.length) {
      $('title').textContent = '查看识别资料';
      $('loading').innerHTML = '这份资料没有可整表核对的工点。<a href="'+h(back)+'">返回资料库查看原文和其他对象 →</a>';
      return;
    }
    $('title').textContent = single ? '整表修改属性' : rows.some(r=>!r.slope_id) ? '整表核对入库' : '整表查看与修改';
    $('loading').hidden = true;
    $('workspace').hidden = false;
    render(single ? (args.get('view')==='add' ? values.some(x=>x.type==='values')?'values':'raw' : defaultItems(values)) : 'locations');
    const current = !single && rows.find(r=>r.id===args.get('case'));
    if (current) {
      $('return').href = sourceLink(current);
      const line = $('grid').querySelector('[data-row="'+current.i+'"]');
      line?.setAttribute('aria-current','true');
      line?.scrollIntoView?.({block:'center'});
    }
  }
  function update() {
    const n = rows.filter(r=>r.selected && !r.slope_id).length, a = chosen(), changes=a.filter(x=>x.record_id).length;
    const extra=rows.reduce((count,r)=>count+sharedFor(r).length,0);
    $('counts').textContent = '新建 '+n+' 处 · 采用 '+(a.length-changes+extra)+' 项 · 修改 '+changes+' 项';
    $('next').disabled = busy || (view==='summary' && (!checked || !(n+a.length+extra)));
    $('prev').hidden = view === 'locations' || (single && view!=='summary');
    $('next').textContent = view === 'summary' ? (n && !a.length && !extra ? '只建档并关联原文' : '确认保存') : view==='locations' ?
      (archived() ? nextTable[defaultItems(values)] : '一起核对属性 →') : '查看确认清单 →';
    if ($('chosenCount')) $('chosenCount').textContent = '已选 '+visible().filter(x=>view==='raw'?rawSelected(x):x.selected && usable(x)).length+' 项';
    if (blockedSheet()) {
      $('counts').textContent = rows.length+' 处工点均需先核对，当前只能查看原文。';
      $('next').disabled = busy;
      $('next').textContent = '去核对工点归属 →';
    } else if (view==='locations' && !rows.some(r=>r.selected)) {
      $('next').disabled = true;
      $('counts').textContent = '请先选择可处理的工点。';
    }
  }
  function resetCheck() { checked=false; $('notice').textContent=''; }
  function problem(message) { $('notice').textContent=message; }
  function locationRow(r) {
    const id = r.i, disabled = r.issues.length || r.slope_id ? ' disabled' : '';
    const saved = r.items.filter(x=>x.type==='adopted').length;
    const edit = (key,label)=>'<input aria-label="'+label+' '+(id+1)+'" data-loc="'+key+'" value="'+h(r[key])+'" '+disabled+'>';
    const partCheck = r.special ? '<label class="special"><input type="checkbox" data-part '+(r.confirmed?'checked':'')+'>'+ (r.parts.length>1 ?
      '已确认这些部位属于同一处，合为一档' : '已确认以上附属对象属于本坡')+'</label>' : '';
    const review = !r.slope_id && scope.snapshot_id ?
      '<a href="'+h(sourceLink(r))+'">核对已有档案 →</a>' : '';
    const matches = (r.matches || []).map(m=>
      '<details><summary><strong>'+h(m.position_status)+'</strong> · '+h(m.name)+'</summary>'+
      (m.conflicts.length?'<div class="warn">'+h(m.conflicts.join('，'))+'</div>':'')+
      '<small>'+h(m.reasons.join('，'))+'</small></details>').join('');
    const notes = r.issues.length ? '<div class="warn">'+h(r.issues.join('，'))+'</div>' :
      r.slope_id ? '<a href="./slope-library.html?slope_id='+encodeURIComponent(r.slope_id)+'">单独修改 ↗</a>' :
      (!r.side ? '<span class="warn">侧别不明可留空</span>':'');
    return '<tr data-row="'+id+'"><td><label><input type="checkbox" data-choose-row aria-label="选择第 '+(id+1)+' 处" '+(r.selected?'checked':'')+
      (r.issues.length?' disabled':'')+'> '+(id+1)+'</label></td><td><strong>'+r.parts.map(h).join('<br>')+'</strong>'+
      (r.extra.length?'<div>同时关联 '+r.extra.map(h).join('、')+'</div>':'')+partCheck+
      '<div class="source-parts">'+(r.slope_id?'<span>已建档 · '+(saved?'已采用 '+saved+' 项':'仅关联原文')+'</span>':'')+
      review+
      '<button class="page" data-attrs="'+id+'">'+(r.issues.length?'查看原文':saved?'修改属性':r.slope_id?'查看资料':'核对属性')+' ↗</button>'+
      '<details><summary>'+r.source_labels.length+' 个对象</summary>'+r.source_labels.map(h).join('<br>')+'</details></div>'+matches+'</td>'+
      '<td>'+edit('route','路线')+'</td><td>'+edit('start','起点')+'</td><td>'+edit('end','终点')+'</td><td><select aria-label="侧别 '+(id+1)+'" data-loc="side" '+disabled+'>'+
      ['','左侧','右侧'].map(s=>'<option value="'+s+'" '+(s===r.side?'selected':'')+'>'+(s||(r.side_conflict?'原文矛盾':'未注明'))+'</option>').join('')+'</select></td>'+
      '<td>'+notes+'<div>'+pageButton(r,'',id,'-')+'</div>'+
      (!disabled?'<details><summary>自定档名</summary>'+edit('customName','自定档名')+'</details>':'')+'</td></tr>';
  }
  function places() {
    $('tools').innerHTML = '<div class="toolrow"><h2>'+rows.length+' 处工点</h2><button class="light" data-all-rows="yes">选择全部可用工点</button><button class="light" data-all-rows="no">清空选择</button>'+
      (rows.some(r=>!r.slope_id)?'<input id="routeAll" aria-label="统一路线编号" placeholder="统一路线编号"><button class="light" id="applyRoute">填入所选新档</button>':'')+
      '<span>保留已有档案，只提交新档及选定属性。</span></div>';
    if (blockedSheet()) $('tools').innerHTML='<div class="toolrow"><h2>'+rows.length+' 处工点待核对</h2><span>暂时不能批量入库。请按下表提示逐处核对归属，避免重复建档。</span></div>';
    $('grid').innerHTML = '<table class="locations"><thead><tr><th>选择</th><th>原文名称与部位</th><th>路线</th><th>起点</th><th>终点</th><th>侧别</th><th>出处与操作</th></tr></thead><tbody>'+
      rows.map(locationRow).join('')+'</tbody></table>';
  }
  function visible() {
    return values.filter(x=>x.type===view && (!group || String(x.row.i)===group) && (!field || x.field_code===field) &&
      (!term || [place(x.row),x.original,x.label,x.edit,x.object,x.scope,...x.references.map(e=>e.quote)].join(' ').toLowerCase().includes(term.toLowerCase())));
  }
  function itemRow(x) {
    const disabled = !usable(x), j=x.j;
    const itemName = h(x.original || x.label);
    const ref = x.references.map(e=>h(e.quote)).join('<br>');
    const pickRaw=x.can_classify && x.row.selected?'<input type="checkbox" aria-label="选择资料 '+(j+1)+'" data-raw '+(x.toClassify?'checked':'')+'>':'原文';
    return '<tr data-index="'+j+'" class="'+((view==='raw'?rawSelected(x):x.selected)?'picked':'')+'"><td>'+
      (view==='raw' ? pickRaw:'<input type="checkbox" aria-label="选择属性 '+(j+1)+'" data-pick '+(disabled?'disabled ':'')+(x.selected?'checked':'')+'>')+
      '</td><td><strong>'+h(place(x.row))+'</strong><small>'+h(x.object)+'</small></td><td>'+itemName+
      (x.original!==x.label ? '<small>档案字段 · '+h(x.label)+'</small>' : '')+(x.scope?'<small>'+h(x.scope)+'</small>':'')+
      (x.part_note?'<small>补充部位 · '+h(x.part_note)+'</small>':'')+
      '</td><td>'+(disabled ? h(str(x.value))+' '+h(x.unit)+'<small>'+h(x.row.issues.join('，')||x.blocked||'未选该工点')+'</small>' :
      '<div class="edit-cell"><input aria-label="属性值 '+(j+1)+'" data-edit="edit" value="'+h(x.edit)+'"><input aria-label="单位 '+(j+1)+'" placeholder="单位" data-edit="editUnit" value="'+h(x.editUnit)+'"></div>'+
      '<small>原值 '+h(str(x.value))+' '+h(x.unit)+'</small>')+'</td><td>'+ref+'<div>'+pageButton(x,'',x.row.i,j)+'</div></td></tr>';
  }
  function table() {
    const items=visible();
    const available=items.some(x=>view==='raw' ? x.row.selected && x.can_classify : usable(x));
    for (const el of $('tools').querySelectorAll('[data-select],#unified,#applyValue,#classifyField,#classify')) el.disabled=!available;
    $('grid').innerHTML=items.length?'<table class="attrs"><thead><tr><th>选择</th><th>工点与对象</th><th>属性与部位</th><th>值与单位</th><th>原文依据</th></tr></thead><tbody>'+
      items.map(itemRow).join('')+'</tbody></table>':'<p class="empty">当前范围没有这类内容。可切换分类或清空筛选。</p>';
    update();
  }
  function attributes() {
    const opts = new Map(values.filter(x=>x.type===view && x.field_code).map(x=>[x.field_code,x.label]));
    const help = {raw:'这里的内容随原件保留。要补进档案，可筛选同类内容，指定档案字段后一起编辑。',
      values:'选中需要保存的资料，直接改值也会选中。未选的内容保留在原件中。',
      adopted:'直接修改表中的值或单位。只提交有改动的项目，原值和修改历史都会保留。'};
    $('tools').innerHTML = '<p>'+help[view]+'</p><div class="toolrow"><select id="group" aria-label="选择工点"><option value="">全部工点</option>'+
      rows.map(r=>'<option value="'+r.i+'">'+(r.i+1)+'. '+h(place(r))+'</option>').join('')+'</select>'+
      '<select id="field" aria-label="按字段筛选"><option value="">全部字段</option>'+
      [...opts].map(([key,name])=>'<option value="'+h(key)+'">'+h(name)+'</option>').join('')+'</select>'+
      '<input type="search" id="find" aria-label="搜索表格" placeholder="搜属性、部位或原文"><button class="light" data-clear>清空筛选</button></div>'+
      '<div class="toolrow"><button class="light" data-select="yes">选中筛选结果</button><button class="light" data-select="no">取消筛选内选择</button><span id="chosenCount"></span>'+
      (view==='raw'?'<select id="classifyField" aria-label="归入档案字段"><option value="">归入档案字段…</option>'+
        (data.fields||[]).map(f=>'<option value="'+h(f.code)+'">'+h(f.section+' · '+f.label)+'</option>').join('')+'</select>'+
        '<input id="partNote" maxlength="300" placeholder="补充部位（可选）" aria-label="补充部位"><input id="itemKey" placeholder="设施或记录名称" aria-label="设施或记录名称" hidden>'+
        '<button id="classify" class="light">加入编辑表</button>':
      '<input id="unified" placeholder="同一字段统一改值" aria-label="批量新值"><button id="applyValue" class="light">填入所选同类项</button>')+'</div>';
    if(view==='raw')$('classifyField').onchange=()=>{$('itemKey').hidden=!data.fields.find(f=>f.code===$('classifyField').value)?.repeat;};
    $('group').value=group; $('field').value=field; $('find').value=term;
    $('group').onchange=e=>{group=e.target.value;table();};
    $('field').onchange=e=>{field=e.target.value;table();};
    $('find').oninput=e=>{term=e.target.value.trim();table();};
    table();
  }
  function commonInfo() {
    const n=rows.filter(r=>r.selected).length;
    $('tools').innerHTML='<h2>给选中的 '+n+' 处边坡补充路段信息</h2>'+
      '<p>先在“边坡位置”选择适用范围。每个值都需出现在对应原文里，已有同名属性的档案自动跳过。</p>';
    $('grid').innerHTML='<div class="shared-info">'+shared.map((f,i)=>{
      const skipped=rows.filter(r=>r.selected && r.items.some(x=>x.record_id && x.field_code===f.code)).length;
      const name=h(f.label);
      return '<div data-common="'+i+'"><label><input type="checkbox" data-prop="enabled" '+(f.enabled?'checked':'')+'>'+name+
        '<small>可填 '+(n-skipped)+' 处</small></label>'+
        '<input data-prop="raw_value" aria-label="'+name+'的值" placeholder="填写原文中的名称" value="'+h(f.raw_value)+'">'+
        '<input type="number" min="1" data-prop="physical_page" aria-label="'+name+'的页码" placeholder="PDF 页码" value="'+h(f.physical_page)+'">'+
        '<input data-prop="quote" aria-label="'+name+'的原文" placeholder="粘贴原句，保留适用范围" value="'+h(f.quote)+'"></div>';
    }).join('')+'</div><details><summary>查看适用的工点</summary>'+rows.filter(r=>r.selected).map(r=>'<p>'+h(place(r))+'</p>').join('')+'</details>';
  }
  function summary() {
    const chosen=selectedRows();
    const empty=chosen.filter(r=>!r.slope_id&&!r.items.some(marked)&&!sharedFor(r).length).length;
    $('tools').innerHTML='<h2>提交前再看一遍</h2><p>一次保存下列位置及选定的属性。原文完整保留，不自动生成风险等级。</p>'+(empty?'<p class="warn">'+empty+' 处未选属性，只建档并关联原文。可返回核对属性后勾选。</p>':'');
    $('grid').innerHTML=(chosen.length ? chosen.map(r=>{
      const selected=r.items.filter(marked), common=sharedFor(r);
      return '<div class="review"><strong>'+h(r.customName || autoName(r))+'</strong> · '+(r.slope_id?'已有档案':'新建')+
        ' · '+(selected.length+common.length)+' 项属性'+(!r.slope_id&&!selected.length&&!common.length?' · 仅关联原文':'')+ (r.special && !r.confirmed?'<span class="warn"> 请先确认部位归属</span>':'')+
        '<div>'+common.map(x=>'<span class="tag">'+h(x.label)+' '+h(x.raw_value)+' · 第 '+h(x.physical_page)+' 页</span>').join('')+
        selected.map(x=>'<span class="tag">'+h(x.classified?x.label:x.original||x.label)+' '+h([x.scope,x.part_note].filter(Boolean).join(' · '))+' '+(changed(x)?h(str(x.value))+h(x.unit)+' → ':'')+h(x.edit)+h(x.editUnit)+'</span>').join('')+'</div></div>';
    }).join(''):'<p class="empty">未选择新档或属性，请回到上一步进行选择。</p>')+
      '<section class="sign"><label>整理人<input id="actor" maxlength="100" placeholder="填写姓名或实际整理者" value="'+h(actor)+'"></label>'+
      '<label>核对或修改依据<input id="reason" maxlength="4000" placeholder="例如，已按报告表格和对应原页核对" value="'+h(reason)+'"></label>'+
      '<label class="confirm"><input type="checkbox" id="confirm">已核对本次选择的位置、部位、原文和修改内容，同意保存以上清单。</label></section>';
    $('actor').oninput=e=>{actor=e.target.value;};
    $('reason').oninput=e=>{reason=e.target.value;};
    $('confirm').onchange=e=>{checked=e.target.checked;update();};
  }
  function render(next, index='') {
    if(next==='summary' && view!=='summary')previousView=view;
    view=next;term='';field='';group=index;resetCheck();
    for(const b of $('tabs').children) {
      b.disabled = blockedSheet() && ['shared','summary'].includes(b.dataset.view);
      b.hidden=(single && b.dataset.view==='locations') || (b.dataset.view==='shared'&&!shared.length) ||
        (b.dataset.view==='adopted'&&!values.some(x=>x.record_id));
      b.textContent=pick(b.dataset.view);
      b.setAttribute('aria-pressed',String(b.dataset.view===view));
    }
    if(view==='locations')places();
    else if(view==='shared')commonInfo();
    else if(view==='summary')summary();
    else attributes();
    update();
    $('grid').scrollTo(0,0);
  }
  function changes(r) {
    const name = r.customName.trim() || autoName(r);
    const identity={...r.identity,route_code:r.route.trim(),side:r.side,
      start_station_m:metres(r.start),end_station_m:metres(r.end)};
    if(!r.slope_id && (!identity.route_code || identity.start_station_m==null || identity.end_station_m==null ||
        identity.start_station_m > identity.end_station_m)) throw Error('请在边坡位置核对第 '+(r.i+1)+' 处的路线和桩号。');
    if(r.special && !r.confirmed)throw Error('请在边坡位置第 '+(r.i+1)+' 处确认关联部位。');
    const items=r.items.filter(marked).map(x=>{
      const out = x.record_id ? {record_id:x.record_id,record_revision:x.record_revision} : {candidate_id:x.candidate_id};
      if(x.classified) {
        out.field_code=x.field_code;
        if(x.item_key)out.item_key=x.item_key;
        if(x.part_note)out.part_note=x.part_note;
      }
      if(changed(x)){
        if(!x.edit.trim())throw Error('属性值不能为空，请核对 '+place(r)+' 的'+x.label);
        out.raw_value=x.edit===str(x.value)?x.value:x.edit.trim();
        out.unit=x.editUnit.trim();
      }
      return out;
    });
    const common=sharedFor(r).map(f=>{
      const page=Number(f.physical_page);
      if(!f.raw_value.trim() || !Number.isInteger(page) || page<1 || !f.quote.trim())throw Error('请到路段公共信息补全'+f.label+'的值、PDF 页码和原文。');
      return {field_code:f.code,raw_value:f.raw_value.trim(),physical_page:page,quote:f.quote.trim()};
    });
    return {id:r.id,name,identity,confirm_parts:r.confirmed,items,shared:common};
  }
  async function save() {
    if(busy || !checked)return;
    if(!actor.trim() || !reason.trim()){problem('请填写整理人和依据。');return;}
    try {
      const selected=selectedRows().map(changes);
      if(!selected.length)throw Error('请先选择要入库的内容。');
      busy=true;$('workspace').inert=true;$('next').textContent='正在保存…';problem('');
      const result=await request(endpoint,{method:'POST',body:{...scope,version:data.version,actor,reason,confirmed:true,rows:selected}});
      $('workspace').hidden=true;
      $('done').innerHTML='<h2>已保存 '+result.rows.length+' 处边坡</h2><p>新建 '+result.created+' 处，采用或修订 '+result.adopted_count+
        ' 项属性。其余资料保留在原文中。</p><div class="toolrow"><a class="button" href="'+h(back)+'">回资料库查看</a><button class="light" data-refresh>重新打开整表</button></div>'+
        result.rows.map(item=>'<p><a href="./field.html?slope_id='+encodeURIComponent(item.slope_id)+'">'+h(place(rows.find(r=>r.id===item.id)))+' · 查看边坡 →</a></p>').join('');
      $('done').hidden=false;
      window.scrollTo(0,0);
    } catch(e) {
      problem(e.payload?.error || (e.status ? '保存失败，请核对资料后重试。' : '未能确认保存结果，请刷新核对后再提交。') );
      if (!e.status && e instanceof Error && !/fetch|HTTP|JSON|network/i.test(e.message)) problem(e.message);
      if(e.status===409)$('notice').insertAdjacentHTML('beforeend',' <button class="page" data-refresh>重新读取</button>');
    } finally {busy=false;$('workspace').inert=false;update();}
  }
  $('workspace').addEventListener('input',e=>{
    const b=e.target;
    if(b.hasAttribute('data-prop')){
      const line=b.closest('[data-common]'),f=shared[line.dataset.common];
      if(b.dataset.prop==='enabled')f.enabled=b.checked;
      else {f[b.dataset.prop]=b.value;f.enabled=true;line.querySelector('[data-prop=enabled]').checked=true;}
    } else if(b.hasAttribute('data-loc')) {
      const r=rows[b.closest('tr').dataset.row];
      r[b.dataset.loc]=b.value;
    } else if(b.hasAttribute('data-edit')){
      const tr=b.closest('tr'),x=values[tr.dataset.index];
      x[b.dataset.edit]=b.value;
      x.selected=true;tr.querySelector('[data-pick]').checked=true;tr.classList.add('picked');
    } else return;
    resetCheck();update();
  });
  document.addEventListener('change',e=>{
    const b=e.target;
    if(b.hasAttribute('data-choose-row'))rows[b.closest('tr').dataset.row].selected=b.checked;
    else if(b.hasAttribute('data-part'))rows[b.closest('tr').dataset.row].confirmed=b.checked;
    else if(b.hasAttribute('data-raw')){
      const tr=b.closest('tr');values[tr.dataset.index].toClassify=b.checked;tr.classList.toggle('picked',b.checked);
    }
    else if(b.hasAttribute('data-pick')){
      const tr=b.closest('tr');values[tr.dataset.index].selected=b.checked;tr.classList.toggle('picked',b.checked);
    } else return;
    resetCheck();update();
  });
  document.addEventListener('click',e=>{
    const b=e.target.closest('button');
    if(!b || busy)return;
    const d=b.dataset;
    if('refresh' in d)return location.reload();
    if('scan' in d)return showScan(b);
    if('view' in d)return render(d.view);
    if('attrs' in d){
      const r=rows[d.attrs];
      return render(defaultItems(r.items),d.attrs);
    }
    if('clear' in d)return render(view);
    if(b.id==='next'){
      if(blockedSheet())return location.assign(sourceLink(rows.find(r=>String(r.i)===group)||rows.find(r=>r.id===args.get('case'))||rows[0]));
      if(view==='summary')return save();
      return render(view==='locations'?(archived()?defaultItems(values):'values'):'summary');
    }
    if(b.id==='prev')return render(view==='summary'?previousView:'locations');
    if('allRows' in d){
      rows.forEach(r=>r.selected=!r.issues.length && d.allRows==='yes');places();
    } else if(b.id==='applyRoute'){
      const code=$('routeAll').value.trim();
      if(!code)return problem('请填写路线编号。');
      rows.filter(r=>r.selected&&!r.slope_id).forEach(r=>r.route=code);
      places();
    } else if('select' in d){
      if(view==='raw')visible().filter(x=>x.row.selected&&x.can_classify).forEach(x=>x.toClassify=d.select==='yes');
      else visible().filter(usable).forEach(x=>x.selected=d.select==='yes');
      table();
    } else if(b.id==='classify'){
      const items=visible().filter(rawSelected), spec=data.fields.find(f=>f.code===$('classifyField').value);
      if(!spec || !items.length)return problem('请先选择原文和对应的档案字段。');
      const key=spec.repeat?$('itemKey').value.trim():'';
      if(spec.repeat&&!key)return problem('请填写这组资料对应的设施或记录名称。');
      const note=$('partNote').value.trim();
      for(const x of items)Object.assign(x,{type:'values',blocked:'',classified:true,selected:true,toClassify:false,
        field_code:spec.code,label:spec.label,item_key:key,part_note:note});
      render('values');field=spec.code;$('field').value=field;table();
      return;
    } else if(b.id==='applyValue'){
      const items=visible().filter(x=>usable(x)&&x.selected), val=$('unified').value.trim();
      if(!val || !items.length || new Set(items.map(x=>JSON.stringify([x.field_code,x.editUnit]))).size!==1)
        return problem('请先选择同一字段、同一单位的属性，再填写统一的新值。');
      items.forEach(x=>x.edit=val);
      table();
    } else return;
    resetCheck();update();
  });
  $('zoom').onclick=()=>{$('zoom').textContent=$('scan').classList.toggle('zoom')?'适应屏幕':'放大';};
  $('closeScan').onclick=()=>$('scanDialog').close();
  $('scan').onerror=()=>{$('quote').textContent='原页暂时无法打开，请回资料库核对原件。';};
  request(endpoint+'?'+new URLSearchParams(scope),{timeoutMs:60000}).then(init).catch(e=>{
    $('loading').innerHTML=h(e.payload?.error||'暂时读不到资料，请重试。')+' <button class="light" data-refresh>重新读取</button>';
  });
})();
