(() => {
  'use strict';
  const {requestJson, escapeHtml:esc} = window.SlopeKGApi;
  const request = (path, body) => requestJson('/api/professional/'+path,
    body ? {method:'POST', body, timeoutMs:30000} : {});
  const $ = id => document.getElementById(id);
  const root = $('analysis'), slope = $('ra-slope');
  let catalog = [], fieldNames = new Map();
  const selectedMethod = new URLSearchParams(location.search).get('method');
  const historyList = $('ra-history'), method = $('ra-method'), start = $('ra-start');
  const pane = $('ra-report'), dialog = $('ra-evidence');
  const statuses = {queued:'等待开始',running:'分析中',complete:'已完成',partial:'部分完成',failed:'分析失败',cancelled:'已取消'};
  const areas = {findings:'研判结论',receipts:'计算过程',sources:'材料索引',notes:'备注与更正'};
  const active = t => ['queued','running'].includes(t?.status);
  const rule = key => catalog.find(r=>r.method===key);
  const methodName = key => key ? rule(key)?.title || '其他发现' : '全部方法';
  const when = raw => raw ? new Date(raw).toLocaleString('zh-CN',{hour12:false}) : '';
  const label = t => [when(t.created),methodName(t.method),statuses[t.status]].join(' · ');
  const option = (key,name) => `<option value="${esc(key)}">${esc(name)}</option>`;
  let task, items=[], area='findings', busy=false, timer, generation=0, ready=false;
  const drafts = new Map();
  function setup(open) {
    $('ra-setup').hidden=!open;
    $('ra-new').setAttribute('aria-expanded',String(open));
    $('ra-new').textContent=open?'收起设置':'新建分析';
  }
  $('ra-new').onclick=()=>setup($('ra-setup').hidden);
  async function loadCatalog() {
    const error = $('ra-catalog-error');
    error.hidden=true;
    try {
      const data=await window.SlopeKGProfessional.load();
      catalog=data.rules;
      fieldNames=new Map(data.fields.map(f=>[f.code, f.label || f.label_path]));
    } catch {
      error.hidden=false;
      controls();
      return;
    }
    method.innerHTML = option('','全部方法')+catalog.map(r=>option(r.method,r.title)).join('');
    if (selectedMethod) {
      method.value=selectedMethod;
      if (!rule(selectedMethod)) {
        const missing=new Option('原方法已不可用，请重新选择','',true,true);
        missing.disabled=true;
        method.add(missing,0);
      }
      setup(true);
    }
    if (items.length) choices(task?.id);
    function addLabels(schema) {
      for (const [key,spec] of Object.entries(schema?.properties||{})) {
        if (!Object.hasOwn(names,key) && spec.title) names[key]=spec.title.split(/[（；]/)[0]+
          (spec.unit && spec.unit!=='1'?'（'+(spec.unit==='deg'?'°':spec.unit)+'）':'');
        addLabels(spec.items || spec);
      }
    }
    for (const r of catalog) addLabels(r.input_schema);
    if (task) showReport();
    controls();
  }
  function choices(id) {
    historyList.innerHTML = items.length ? items.map(t=>option(t.id,label(t))).join('') : option('','暂无报告');
    if (id) historyList.value = id;
    historyList.disabled = !items.length || busy;
    captions();
  }
  function captions() {
    for (const el of [slope,historyList]) {
      el.title=el.selectedOptions[0]?.textContent || '请选择';
      el.nextElementSibling.textContent=el.title;
    }
  }
  function controls() {
    captions();
    method.title=method.selectedOptions[0]?.textContent || '';
    slope.disabled = busy || !Array.from(slope.options).some(o=>o.value);
    historyList.disabled = busy || !items.length;
    $('ra-refresh').disabled = busy;
    const running = items.find(t=>active(t) && t.method===method.value);
    start.disabled = busy || !slope.value || !ready || !catalog.length || method.selectedOptions[0]?.disabled || !!(running && running.id===task?.id);
    method.disabled = busy || !catalog.length;
    start.textContent = running ? (start.disabled?'分析进行中':'查看进行中的分析') : method.value ? '分析所选方法' : '开始分析';
    pane.querySelectorAll('[data-run],[data-post],form button').forEach(b=>{
      b.disabled=busy || (b.hasAttribute('data-run') && items.some(t=>active(t)&&t.method===b.dataset.run));
    });
  }
  function remember() {
    const url = new URL(location.href);
    url.searchParams.delete('method');
    if (slope.value) url.searchParams.set('slope_id',slope.value);
    if (task) url.searchParams.set('id',task.id); else url.searchParams.delete('id');
    history.replaceState(null,'',url);
  }
  function problem(e) {
    $('ra-error').textContent = /[\u4e00-\u9fff]/.test(e.message) ? e.message : '读取失败，请刷新报告或检查服务。';
  }
  function follow() {
    clearTimeout(timer);
    if (!busy && active(task)) {
      timer = setTimeout(()=>loadTask(task.id,true),2500);
    }
  }
  function clearReport() {
    chat.detach();
    clearTimeout(timer);
    area='findings';
    task=null;
    pane.replaceChildren();
    if (pageDialog.open) pageDialog.close();
    if (dialog.open) dialog.close();
    $('ra-info').textContent='';
    $('ra-error').textContent='';
  }
  function update(t) {
    if (t.slope_id!==slope.value) throw Error('报告所属边坡与当前选择不符，请刷新。');
    const same=task?.id===t.id;
    if (!same) clearReport();
    task=t;
    chat.attach(slope.value,t);
    const index=items.findIndex(item=>item.id===t.id);
    if (index===-1) items.unshift(t); else items[index]=t;
    choices(t.id);
    remember();
    showReport();
    controls();
    follow();
  }
  async function loadTask(id, polling=false) {
    const stamp=++generation;
    if (!polling) {
      clearReport();
      captions();
      $('ra-info').textContent='正在读取报告…';
    }
    try {
      const t=await request('analysis?id='+encodeURIComponent(id));
      if (generation!==stamp) return;
      if (t.id!==id) throw Error('报告编号不一致，请刷新后重新选择。');
      $('ra-info').textContent='';
      $('ra-error').textContent='';
      update(t);
    } catch(e) {
      if (generation!==stamp) return;
      $('ra-info').textContent='';
      problem(e);
      controls();
    }
  }
  async function loadList(id) {
    const stamp=++generation;
    items=[];
    ready=false;
    $('ra-model').textContent='所选模型';
    clearReport();
    choices();
    controls();
    start.disabled=true;
    if (!slope.value) return;
    $('ra-info').textContent='正在读取历次分析…';
    try {
      const list=await request('analyses?slope_id='+encodeURIComponent(slope.value));
      if (stamp!==generation) return;
      ready=true;
      $('ra-model').textContent=list.model || '所选模型';
      items=list.items.filter(item=>item.slope_id===slope.value);
      choices();
      controls();
      if (id && !items.some(t=>t.id===id)) {
        chat.attach(slope.value);
        remember();
        historyList.selectedIndex=-1;
        captions();
        $('ra-info').textContent='该报告未在本坡找到，请从历次报告中重新选择。';
      } else if (items.length) {
        historyList.value=id || items.find(active)?.id || items[0].id;
        await loadTask(historyList.value);
      } else {
        setup(true);
        $('ra-info').textContent='本坡暂无分析。选择全部方法或一项方法后，点击上方按钮生成报告。';
        remember();
        chat.attach(slope.value);
      }
    } catch(e) {
      if (stamp===generation) { $('ra-info').textContent=''; problem(e); }
    }
  }
  async function init() {
    const params=new URLSearchParams(location.search);
    try {
      const {slopes}=await request('slopes');
      const sid=params.get('slope_id');
      const invalid=sid && !slopes.some(s=>s.id===sid);
      slope.innerHTML=(invalid ? option('','请选择边坡') : '')+slopes.map(s=>
        option(s.id, [s.route_code&&!s.name.includes(s.route_code)?s.route_code:'',s.name].filter(Boolean).join(' · '))).join('');
      if (!slopes.length) {
        slope.innerHTML=option('','暂无边坡');
        captions();
        $('ra-info').textContent='请先在边坡档案中建立边坡。';
        return;
      }
      if (invalid) {
        slope.disabled=false;
        captions();
        $('ra-info').textContent='链接中的边坡已不可用，请重新选择。';
        return;
      }
      if (sid) slope.value=sid;
      await loadList(params.get('id'));
    } catch(e) { problem(e); }
  }
  async function post(path,body) {
    if (busy) return;
    if (path==='analyze') {
      const running=items.find(t=>active(t) && t.method===(body.method||''));
      if (running) return loadTask(running.id);
    }
    busy=true;
    ++generation;
    clearTimeout(timer);
    controls();
    $('ra-error').textContent='';
    $('ra-info').textContent=({analyze:'正在提交分析…',remove:'正在删除…',cancel:'正在取消…',note:'正在保存…'})[path];
    try {
      const data=await request(path,body);
      $('ra-info').textContent='';
      if (path==='remove') {
        if (!data.removed) throw Error('报告未删除，请刷新查看。');
        drafts.delete(body.id);
        await loadList();
        $('ra-info').textContent='已删除指定报告和所附备注。';
      } else {
        if (path==='note') {
          drafts.delete(body.id);
          area='notes';
        }
        update(data);
        if (path==='note') $('ra-info').textContent='备注已保存。';
        if (path==='analyze') {
          setup(false);
          root.scrollIntoView?.({block:'start'});
        }
      }
    } catch(e) {
      $('ra-info').textContent='';
      problem(e);
    } finally {
      busy=false;
      controls();
      follow();
    }
  }

  function sourceName(key, doc, page, view) {
    if (doc?.temporary) return '临时附件·'+doc.label+(doc.pages>1 && page?' P.'+page:'');
    if (key.startsWith('D')) {
      const multiple=Object.keys(view.sources).filter(k=>k.startsWith('D')).length>1;
      return '原报告'+(multiple?' '+key.slice(1):'')+(page?' P.'+page:'');
    }
    return '条文·'+(doc?.label || '规则原件')+(page && doc?.pages>1?' P.'+page:'');
  }
  function original(key,page,caption,view=task) {
    const doc=view.sources?.[key];
    const name=caption || sourceName(key,doc,page,view);
    if (!doc?.url || (page && !(page>0 && page<=doc.pages))) return `<span class="ra-warning">${esc(name)}（无法定位）</span>`;
    const url=new URL(doc.url,location.href);
    if (url.origin!==location.origin || !/^https?:$/.test(url.protocol)) return esc(name);
    if (page && (key.startsWith('D') || /\.pdf$/i.test(doc.label))) url.hash='page='+page;
    const preview=page && /^[DT]\d+$/.test(key) ? ` data-original="${key}" data-physical="${Number(page)}"` : '';
    const title=doc.label+(page?' · 第 '+page+' 页':'')+(preview?' · 查看原页':' · 打开原件');
    return `<a class="ra-source"${preview} target="_blank" rel="noopener" title="${esc(title)}" href="${esc(url)}">${esc(name)}${preview?'':' ↗'}</a>`;
  }
  const pageDialog=$('ra-page');
  function openPage(key,page,view=task) {
    const doc=view.sources[key], img=pageDialog.querySelector('img'), info=pageDialog.querySelector('p');
    const url=new URL(doc.url,location.href);
    url.hash='page='+page;
    pageDialog.querySelector('a').href=url;
    const photo=doc.mime?.startsWith('image/');
    pageDialog.querySelector('a').textContent=photo?'打开图片 ↗':'打开 PDF ↗';
    pageDialog.querySelector('strong').textContent=(doc.temporary?'临时附件 · ':'')+
      (photo?'图片 '+page+' / '+doc.pages:'PDF 文件第 '+page+' / '+doc.pages+' 页');
    for(const button of pageDialog.querySelectorAll('[data-page-step]')){
      const next=page+Number(button.dataset.pageStep);
      button.disabled=next<1 || next>doc.pages;
      button.onclick=()=>openPage(key,next,view);
    }
    info.textContent='正在读取原页…';
    img.classList.remove('zoom');
    img.hidden=true;
    img.onclick=()=>img.classList.toggle('zoom');
    img.onload=()=>{img.hidden=false; info.textContent=doc.label+' · 点击图片放大或还原';};
    img.onerror=()=>{info.textContent='无法读取原页，请核对档案来源或打开 PDF。';};
    img.src=(doc.preview || '/api/slope-library/page?source='+encodeURIComponent(doc.id))+'&page='+page;
    if(!pageDialog.open) pageDialog.showModal();
    img.parentElement.scrollTo?.(0,0);
  }
  pageDialog.onclose=()=>pageDialog.querySelector('img').removeAttribute('src');
  const receipt = (code,view=task) => view.receipts?.find(r=>r.id===code);
  const short = (s,n=15) => s.length>n ? s.slice(0,n)+'…' : s;
  const fieldLabel = r => fieldNames.get(r.label) ||
    r.label || r.subject || '资料摘录';
  function calculationName(r) {
    const input=r.inputs || {};
    if (r.method==='monitor') {
      const series=input.samples?.length;
      return short(r.title||'监测')+(series?' · '+series+' 次':'');
    }
    const section=input.calculation_unit;
    if (r.method==='stability') return [section, input.mode, input.scenario, input.factor!=null?'系数 '+input.factor:
      input.requirement!=null?'要求值 '+input.requirement:input.before_scenario?'工况对照':'稳定性原判'].filter(Boolean).join('·');
    if (r.method==='gb_hazard') return ['表17',input.development && input.development+'发育',
      input.harm && '危害'+input.harm, r.result.value && '危险性'+r.result.value].filter(Boolean).join('·');
    if (r.method==='intersection') return '结构面交线'+(r.result.value?.trend_deg!=null?' '+number(r.result.value.trend_deg)+'°':'');
    if (/^annex/.test(r.method)) {
      const subtotal=r.result.intermediates?.['确定项小计'];
      const hint=r.result.value!=null?'得分 '+number(r.result.value)+' 分':
        subtotal?'小计 '+number(subtotal)+' 分':'档位待定';
      const scope=r.title||'';
      const entries=Object.entries(input.values||{});
      const [field,v]=entries[0]||[];
      const single=entries.length===1 ? labelFor(field)+(v?.range?v.range.join('～')+(v.unit||''):'') : '';
      return [r.method==='annex9'?'附表九':'附表十',short(scope,24),single,hint].filter(Boolean).join('·');
    }
    if (['imbalance_d30','thrust_3334','bishop_d30','stability_gb','check_3334'].includes(r.method)) {
      const measure=r.method==='thrust_3334'?'设计推力':r.result.unit==='kN'?'剩余推力':
        r.method==='check_3334'?'设计校核':r.method==='stability_gb'?'稳定分档':'稳定系数';
      const value=typeof r.result.value==='number'?number(r.result.value)+(r.result.unit==='1'?'':' '+r.result.unit):
        input.fs!=null?'Fs '+input.fs:'';
      return [measure,section,input.target_slice && '第'+input.target_slice+'条出口',value].filter(Boolean).join('·');
    }
    return short(rule(r.method)?.title || r.title || '计算详情');
  }
  function calculationLabel(r,view=task) {
    const name=calculationName(r);
    const group=view.receipts.filter(c=>c.method===r.method && calculationName(c)===name);
    if (group.length<2) return name;
    return name+'·'+r.id;
  }
  function cite(key,view=task) {
    const doc=key.match(/^([DNT]\d+)(?::(\d+)(?:[-–—～~](\d+))?)?$/);
    if (doc) {
      const [,id,first,last]=doc;
      if (last && +last>+first && +last<=view.sources?.[id]?.pages) {
        return original(id,first,null,view)+'–'+original(id,last,null,view);
      }
      if (last) return `<span class="ra-warning">${esc(key)}（页码范围待核对）</span>`;
      return original(id,first,null,view);
    }
    const calc=receipt(key,view), item=calc || view.references?.[key];
    if (!item) return `<span class="ra-warning">[${esc(key)}] 未找到依据</span>`;
    const type=({A:'档案',F:'识别',U:'未采用',B:'历史报告',H:'历史依据'})[key[0]]||'资料';
    const label=fieldLabel(item);
    const object=item.subject?.split(' / ').at(-1);
    const name=calc?(key.startsWith('K')?'复算·':'计算·')+calculationLabel(calc,view):type+'·'+
      (object && object!==label && object.length<=10 ? object+'·':'')+short(label);
    const sources=calc?(item.refs||[]).map(k=> {
      const [id,page]=k.split(':');
      return view.sources?.[id] ? view.sources[id].label+(page?' 第 '+page+' 页':'') :
        view.references?.[k] ? fieldLabel(view.references[k]) : k;
    }):[item.subject,fieldLabel(item),view.sources?.[item.document]?.label,item.page && '第 '+item.page+' 页',item.quote];
    const origin=item.report_slot?'报告 '+item.report_slot+' · ':'';
    const title=[item.report_created && when(item.report_created),item.title,...sources,key].filter(Boolean).join(' · ');
    return `<button type="button" class="ra-cite ${calc?'ra-calc':''}" data-cite="${esc(key)}" title="${esc(title)}">${esc(origin+name)}</button>`;
  }
  const citations = (refs,view=task) => refs?.length ? `<div class="ra-refs">${refs.map(k=>cite(k,view)).join('')}</div>` : '';
  // 与 analysis_engine.references 共用同一显式引用语法。普通正文中的编号原样保留。
  function inline(text, used,view=task) {
    const link=key=>{used?.add(key); return cite(key,view);};
    const tokens=view?.chat ? /\[(?<prefix>[DNT][1-9][0-9]*:|[BCH][1-9][0-9]*\.|[DNTFAUCBHKL])(?<start>[1-9][0-9]*)(?:[-～–—]\k<prefix>?(?<stop>[1-9][0-9]*))?\]/g :
      /\[(?<prefix>[DN][1-9][0-9]*:|[DNFAUC])(?<start>[1-9][0-9]*)(?:[-～–—]\k<prefix>?(?<stop>[1-9][0-9]*))?\]/g;
    return esc(text).replace(/\*\*([^*]+)\*\*/g,'<strong>$1</strong>').replace(/`([^`]+)`/g,'$1')
      .replace(tokens,(all,prefix,start,stop)=>{
        if (!stop) return link(prefix+start);
        const count=Number(stop)-Number(start)+1;
        if (Math.max(start.length,stop.length)>10 || count<1 || count>10000) return all;
        return Array.from({length:count},(_,i)=>link(prefix+(Number(start)+i))).join(' ');
      });
  }
  function markdown(text, refs,view=task) {
    const used=new Set(), decorate=value=>inline(value,used,view);
    const lines=String(text||'').split(/\r?\n/).map(s=>s.trim());
    const cells=s=>s.replace(/^\||\|$/g,'').split('|').map(c=>decorate(c.trim()));
    let html='';
    for (let n=0;n<lines.length;n++) {
      const line=lines[n];
      if (!line || /^[-*]{3,}$/.test(line)) continue;
      if (line.includes('|') && /^\|?\s*:?-{2,}:?\s*\|/.test(lines[n+1])) {
        html+='<div class="ra-table"><table><thead><tr>'+cells(line).map(s=>`<th>${s}</th>`).join('')+'</tr></thead><tbody>';
        n++;
        while (lines[n+1]?.includes('|')) html+='<tr>'+cells(lines[++n]).map(s=>`<td>${s}</td>`).join('')+'</tr>';
        html+='</tbody></table></div>';
      } else if (/^#+\s/.test(line)) html+='<h4>'+decorate(line.replace(/^#+\s+/,''))+'</h4>';
      else if (/^[-*+]\s/.test(line)) html+='<p class="ra-bullet">'+decorate(line.slice(2))+'</p>';
      else if (/^>\s/.test(line)) html+='<blockquote>'+decorate(line.slice(2))+'</blockquote>';
      else html+='<p>'+decorate(line)+'</p>';
    }
    return html+citations(refs?.filter(k=>!used.has(k)),view);
  }
  const names={
    before:'原工况系数',after:'对照工况系数',before_scenario:'原工况',after_scenario:'对照工况',
    method:'方法',mode:'破坏模式',factor:'稳定系数',requirement:'要求值',scenario:'工况',symbol:'符号',
    conclusion:'原判',grade:'防治安全等级',slices:'条块',iterations:'迭代过程',choices:'各项选档',unit:'单位',
    value:'数值',totals:'合计',threshold:'阈值',bracket:'反算区间',blockage:'堵塞程度',inputs:'输入',
    qualitative:'定性判断',rain:'降雨',saturated:'饱和',water:'其他水作用',natural:'天然工况',normal:'正常工况',
    storm:'暴雨',rainstorm:'暴雨',earthquake:'地震',seismic:'地震',rainfall:'降雨',other:'其他',unknown:'未注明',
    parameter_basis:'抗剪参数取值',reduced:'已按饱和条件折减',original:'原参数，未折减',target_slice:'取力条块序号（出口）',
    extra_kn:'另加竖向荷载（kN）',extra_kn_m:'另加竖向荷载（kN/m）',terminal_kn:'末条出口推力（kN）',
    terminal_kn_m:'末条出口推力（kN/m）',target_remaining_kn:'指定位置剩余推力（kN）',
    samples:'监测读数',time:'观测日期',start:'开始时间',end:'结束时间',start_value:'起始值',end_value:'结束值',
    intervals:'区间数',days:'天数',rate:'变化速率',rate_unit:'速率单位',change:'变化量',时长天:'时长（天）',
    series_id:'监测序列编号',batch:'批次',amount:'累计量',amount_unit:'累计量单位',amount_limit:'累计量预警值',
    rate_limit:'速率预警值',rate_limit_unit:'速率预警值单位',amount_limit_unit:'累计量预警值单位',existing:'已有预警',
    standard_applicable:'适用相关标准',persistent:'持续变形',material:'岩土类型',height_m:'高度（m）',dip_deg:'倾角（°）',
    orientation:'与坡向关系',erosion:'流土和掉块',deformation:'变形情况',development:'发育程度',trigger:'诱发因素',
    harm:'危害程度',deaths:'死亡人数',loss_wan:'直接损失（万元）',exposed:'受威胁人数',potential_loss_wan:'潜在损失（万元）',
    direct:'直接判高条款序号',factors:'单项因素',base:'基础风险等级',base_valid:'基础等级有效',judgement:'综合判断',
    combined:'组合影响',changed:'条件变化',persistent_damage:'持续性损伤',previous:'原等级',downgrade:'降级核查',
    controlled:'外力受控',trend:'趋势符合要求',facilities:'设施符合要求',
    plane1:'第一组结构面',plane2:'第二组结构面',slope:'坡面',direction_deg:'方位（°）',trend_deg:'倾伏向（°）',
    plunge_deg:'倾伏角（°）',apparent_dip_deg:'坡面视倾角（°）',relation:'出露关系',c_kpa:'黏聚力（kPa）',phi_deg:'内摩擦角（°）',
    values:'调查取值',input:'取值',title:'项目',options:'对应档位',band:'档位',score:'分值',weighted:'加权得分',
    weight:'权重',range:'范围',issue:'说明',code:'项目',slope_gradient:'坡度',slope_height_m:'坡高',
    free_face_height_m:'临空高度',engineering_geological_group:'工程地质岩组',slope_structure:'斜坡结构',
    geologic_structure:'岩土体结构',fault_distance_m:'距断层距离',fault_density:'断裂密度',valley_density:'地表沟谷密度',
    toe_erosion:'坡脚河流侵蚀',groundwater:'地下水',surface_deformation_grade:'地表变形',daily_rainfall_mm:'日降雨量',
    human_activity:'人类工程活动',facility_function:'斜坡防护',
    fs:'实算稳定系数 Fs',fst:'稳定安全系数 Fst',ks:'设计安全系数 Ks',solver:'求解设置',initial_fs:'迭代初值',
    iteration:'迭代次数',relative_tolerance:'相对容差',max_iterations:'最大迭代次数',delta:'变化量',fixed_point_residual:'迭代残差',
    force_tolerance_kn:'推力容差（kN）',terminal_residual_kn:'末条推力残差（kN）',endpoint_residuals_kn:'端点残差（kN）',
    negative_force_policy:'负推力处理',preserve:'保留负值',clamp_to_zero_each_slice:'各条负值按零计',
    slice:'条块序号',m_alpha:'修正系数',resistance_term_kn:'抗滑项（kN）',psi:'传递系数',incoming_kn:'传入（kN）',
    driving_kn:'下滑力（kN）',resistance_kn:'抗滑力（kN）',remaining_kn:'剩余推力（kN）',incoming_kn_m:'传入（kN/m）',
    raw_thrust_kn_m:'未截零推力（kN/m）',remaining_kn_m:'剩余推力（kN/m）',negative_clamped:'负值已截零',
    maximum_at_supplied_boundaries_kn_m:'给定位置最大推力（kN/m）',n_kn_m:'法向力（kN/m）',t_kn_m:'下滑力（kN/m）',
    r_kn_m:'抗滑力（kN/m）',water_normal_kn_m:'水作用法向分力（kN/m）',water_driving_kn_m:'水作用下滑分力（kN/m）',
    force_unit:'力的单位',source_symbol:'原符号',scope:'计算范围',supplied_ppt_static_forces:'给定参数下的静力计算',
    aggregation:'计算方法',sum_resistance_over_sum_driving:'总抗滑力与总下滑力之比',resistance_over_driving:'抗滑力与下滑力之比'
  };
  const labelFor = key=>Object.hasOwn(names,key)?names[key]:fieldNames.get(key)||key;
  function number(n) {
    if (!Number.isFinite(n)) return String(n);
    if (n && Math.abs(n)<0.001) return Number(n.toPrecision(3)).toString();
    return Number(n.toFixed(3)).toString();
  }
  function pretty(text) {
    return String(text).replace(/(\d{4}-\d\d-\d\d)T00:00:00(?=$|[^\d.])/g,'$1')
      .replace(/(\d{4}-\d\d-\d\d)T(?=\d\d:)/g,'$1 ')
      .replace(/(?<![\d.])\d+\.\d{5,}(?![\d.])/g,v=>number(Number(v)));
  }
  function calculationText(text) {
    return pretty(text||'');
  }
  function rowsTable(rows,key,unit) {
    const keys=[...new Set(rows.flatMap(row=>Object.keys(row)))].filter(k=>{
      if (k==='code') return !rows.every(r=>r.title);
      if (k==='unit' && unit) return !rows.every(r=>r.unit===unit && r.change!=null);
      if (k==='rate_unit' && unit) return !rows.every(r=>r.rate_unit===unit+'/d' && r.rate!=null);
      return true;
    });
    const heading=k=>{
      if (key==='samples' && k==='value') return '读数'+(unit?'（'+unit+'）':'');
      if (unit && ['start_value','end_value','change','rate'].includes(k))
        return labelFor(k)+'（'+unit+(k==='rate'?'/d':'')+'）';
      return labelFor(k);
    };
    return '<div class="ra-table"><table><thead><tr>'+keys.map(k=>'<th>'+esc(heading(k))+'</th>').join('')+
      '</tr></thead><tbody>'+rows.map(row=>'<tr>'+keys.map(k=>{
        const date=['time','start','end'].includes(k) || /^\d{4}-\d\d-\d\d/.test(row[k]);
        return `<td${date?' class="ra-date"':''}>${values(row[k],k,unit)}</td>`;
      }).join('')+'</tr>').join('')+'</tbody></table></div>';
  }
  function values(data,key='',unit='') {
    if (data==null || data==='') return '—';
    if (typeof data==='boolean') return data?'是':'否';
    if (typeof data==='number' || typeof data==='string' && /^-?\d+\.\d{5,}$/.test(data)) {
      const n=number(Number(data));
      return Number(n)===Number(data)?esc(n):`<span title="原值 ${esc(data)}">≈ ${esc(n)}</span>`;
    }
    if (typeof data!=='object') return esc(pretty(labelFor(data)));
    if (Array.isArray(data)) {
      if (!data.length) return '无';
      if (['plane1','plane2','slope'].includes(key) && data.length===2)
        return '倾向 '+values(data[0])+'°，倾角 '+values(data[1])+'°';
      if (key==='options') return data.map(v=>esc(v.band)+' 档 · '+values(v.score)+' 分'+
        (v.weighted!=null?'，加权 '+values(v.weighted)+' 分':'')).join('<br>');
      if (data.every(v=>v && typeof v==='object' && !Array.isArray(v))) return rowsTable(data,key,unit);
      return data.map(v=>values(v)).join(['range','bracket'].includes(key)?' ～ ':'、');
    }
    const entries=Object.entries(data);
    if (!entries.length) return '无';
    if (entries.length===2 && data.unit && (data.range || data.value!=null))
      return values(data.range??data.value,data.range?'range':'value')+' '+esc(data.unit);
    return '<dl>'+entries.map(([k,v])=>{
      const wide=Array.isArray(v) && v.length && typeof v[0]==='object';
      return `<dt${wide?' class="ra-wide"':''}>${esc(labelFor(k))}${wide?'（'+v.length+'）':''}</dt><dd>${values(v,k,data.unit||unit)}</dd>`;
    }).join('')+'</dl>';
  }
  function computation(r,view=task) {
    const result=r.result, unit=r.inputs?.unit || '';
    const scalar=result.value!=null && typeof result.value!=='object';
    return `<div class="ra-computation">
      ${scalar ? `<strong>${r.method==='monitor' && result.unit?.endsWith('/d')?'平均变化速率 ':''}${values(result.value)} ${esc(['1','state'].includes(result.unit)?'':result.unit)}</strong>` : ''}
      ${result.message?markdown(calculationText(result.message),null,view):''}
      ${result.missing?.length?'<p>需补充 '+esc(result.missing.map(calculationText).join('、'))+'</p>':''}
      ${result.source_issue?'<p class="ra-warning">'+esc(result.source_issue)+'</p>':''}
      ${r.locators?.length?'<p>'+inline(r.locators.join(' · '),null,view)+'</p>':''}
      ${citations(r.refs,view)}
      ${!scalar && result.value!=null?values(result.value):''}
      ${Object.keys(r.inputs||{}).length?'<h4>取值</h4>'+values(r.inputs):''}
      ${Object.keys(result.intermediates||{}).length?'<h4>计算与对照</h4>'+values(result.intermediates,'',unit):''}
    </div>`;
  }
  function evidence(key,r,view=task) {
    const type=({A:'档案已采用',F:'识别摘录',U:'未采用'})[key[0]] || '资料';
    const notes=(r.recognition||[]).filter(item=>item.uncertainty).map(item=>
      '<p>识别备注 · '+esc(item.key)+'　'+esc(item.uncertainty)+'</p>').join('');
    const excerpts=[r,...(r.supporting_sources||[])].map(source=>{
      const list=source.references?.length?source.references:[source];
      return list.map(item=>{
        const quote=item.quote||item.basis;
        const link=source.document?original(source.document,item.physical_page||item.page,null,view):'';
        return (quote?'<blockquote>'+esc(quote)+'</blockquote>':'')+link;
      }).join('');
    }).join('');
    return `<article data-ref="${esc(key)}"><small>${type}</small>
      <h3>${esc([...new Set([r.subject,fieldLabel(r)].filter(Boolean))].join(' · '))}</h3>
      ${r.value!=null?values(r.value)+' '+esc(r.unit==='1'?'':r.unit):''}
      ${notes}${excerpts}${(r.notes||[]).map(n=>'<p>人工勘误 · '+esc(n.text)+'</p>').join('')}</article>`;
  }
  function highlights(method) {
    const hits = (task.receipts||[]).filter(c=>c.method===method &&
      (c.inputs?.samples?.length>2 || c.inputs?.before_scenario && c.inputs?.after_scenario));
    return hits.length ? '<div class="ra-highlights">'+hits.map(c=>
      '<p>'+cite(c.id)+' '+esc(c.title)+'<br>'+esc(calculationText(c.result.message))+'</p>').join('')+'</div>' : '';
  }
  const findingTitle=f=>f.title || rule(f.method)?.title || '分析正文';
  function findings() {
    const summary=task.summary?.trim() || '';
    const blocks=(task.findings||[]).map((f,i)=>({...f,i}));
    const corrections=(task.notes||[]).map(n=>`<aside class="ra-correction"><b>复核与更正 · ${esc(n.method?methodName(n.method):'整份报告')}</b><div>${esc(n.text)}</div></aside>`).join('');
    const index=blocks.length>3 ? '<nav class="ra-index" aria-label="分项跳转">'+blocks.map(f=>
      `<button data-jump="${f.i}">${esc(findingTitle(f))}</button>`).join('')+'</nav>' : '';
    const article=f=>`<article id="ra-block-${f.i}" tabindex="-1">
        <div class="ra-row"><h3>${esc(findingTitle(f))}</h3>${rule(f.method)?`<a href="${esc(window.SlopeKGNav.withReturn('/web/rules.html#'+encodeURIComponent(f.method)))}">查看规则</a>
          <button class="ra-quiet" data-run="${esc(f.method)}">重算此项</button>`:''}</div>
        ${highlights(f.method)}${markdown(f.body,f.refs)}
      </article>`;
    const heading=summary?'<section class="ra-summary"><h3>报告摘要</h3>'+markdown(summary)+'</section>':'';
    return corrections+heading+(blocks.length?'<div class="ra-methods"><h3>分项分析</h3></div>'+index+blocks.map(article).join(''):
      heading?'':'<p>这份报告尚无研判正文。</p>');
  }
  function computations() {
    if (!task.receipts?.length) return '<p>本次没有计算记录。</p>';
    return task.receipts.map(r=>`<details><summary>${esc(r.title)}
      <span>${esc(calculationText(r.result.message))}</span></summary>${computation(r)}</details>`).join('');
  }
  function materials() {
    const files=Object.entries(task.sources||{});
    const quotes=Object.entries(task.references||{});
    return `<h3>工程原件和规则依据</h3>
      ${files.map(([k,doc])=>`<p>${original(k,null,doc.label)}</p>`).join('')||'<p>没有关联原件。</p>'}
      <h3>档案与识别摘录 · ${quotes.length} 条</h3>
      ${quotes.length?'<input type="search" id="ra-filter" aria-label="查找摘录" placeholder="查编号、对象、属性或引文">':''}
      <div id="ra-quotes">${quotes.map(([k,r])=>evidence(k,r)).join('')}</div>`;
  }
  function notes() {
    const draft=drafts.get(task.id) || {method:task.method||'',text:''};
    const methods=[...new Set([task.method,...(task.findings||[]).map(f=>f.method)])].filter(rule);
    return `<form id="ra-note">
      <label>备注位置<select name="method">${option('','整份报告')+methods.map(m=>option(m,methodName(m))).join('')}</select></label>
      <label>备注与更正<textarea name="text" rows="3" required placeholder="写明更正内容和依据，原报告保留。">${esc(draft.text)}</textarea></label>
      <button class="button">保存备注</button>
      </form>`+(task.notes||[]).map(n=>`<article><small>${esc(when(n.created))} · ${esc(n.method?methodName(n.method):'整份报告')}</small>
        <p class="ra-text">${esc(n.text)}</p></article>`).join('');
  }
  function showReport() {
    const pending=active(task);
    const problems=[task.error,...task.issues||[]].filter(Boolean);
    pane.innerHTML=`<div class="ra-paper">
      <header class="ra-row"><h2>${esc(task.slope_name)}${task.method?' · '+esc(methodName(task.method)):''}</h2>
        <b class="${task.status==='complete'?'':'ra-warning'}">${esc(statuses[task.status])}</b>
        ${pending?'<button class="button ghost small" data-post="cancel">取消分析</button>':''}
      </header>
      ${pending?`<p role="status">${esc(task.progress || '正在准备分析…')}</p>`:''}
      ${problems.map(v=>`<p class="ra-warning">${esc(v)}</p>`).join('')}
      ${pending?'':`<nav class="ra-areas" aria-label="报告内容">${Object.entries(areas).map(([key,title])=>
        `<button data-area="${key}" ${key===area?'aria-current="true"':''}>${title}${key==='notes'&&task.notes?.length?' · '+task.notes.length:''}</button>`).join('')}</nav>
        <div class="ra-body">${({findings,receipts:computations,sources:materials,notes})[area]()}</div>
        <footer class="ra-row"><small>${esc([when(task.created),task.model].filter(Boolean).join(' · '))}</small>
          <button class="ra-quiet" data-post="remove">删除本报告</button></footer>`}
      </div>`;
    const form=$('ra-note');
    if (form) {
      const {method:target,text}=form.elements;
      target.value=drafts.get(task.id)?.method || (drafts.has(task.id)?'':task.method||'');
      form.oninput=()=>drafts.set(task.id,{method:target.value,text:text.value});
      form.onsubmit=e=>{
        e.preventDefault();
        if (!text.value.trim()) { $('ra-error').textContent='请填写备注或更正内容。'; return; }
        post('note',{id:task.id, method:target.value,text:text.value.trim()});
      };
    }
    if ($('ra-filter')) $('ra-filter').oninput=e=>{
      const query=e.target.value.trim().toLowerCase();
      for (const el of $('ra-quotes').children) el.hidden=!(el.dataset.ref+' '+el.textContent).toLowerCase().includes(query);
    };
    controls();
  }

  const chat=window.SlopeDiscussion({markdown,cite,original,when,label});
  let dialogView;
  root.addEventListener('click',e=>{
    const view=dialog.contains(e.target)?dialogView:chat.view(e.target)||task;
    const source=e.target.closest('a[data-original]');
    if (source && !e.ctrlKey && !e.metaKey && !e.shiftKey) {
      e.preventDefault();
      openPage(source.dataset.original,Number(source.dataset.physical),view);
      return;
    }
    const button=e.target.closest('button');
    if (!button) return;
    const {area:key,run,cite:ref,post:action,jump}=button.dataset;
    if (key) {
      area=key;
      showReport();
      pane.querySelector('[aria-current]')?.focus({preventScroll:true});
    } else if (jump) {
      const block=$('ra-block-'+jump);
      block.focus({preventScroll:true});
      block.scrollIntoView?.({block:'start'});
    } else if (ref) {
      dialogView=view;
      const calc=receipt(ref,view);
      dialog.querySelector('div').innerHTML=calc?`<h3>${esc(calc.title)}</h3>`+computation(calc,view):
        evidence(ref,view.references[ref],view);
      if (!dialog.open) dialog.showModal();
      dialog.scrollTop=0;
    } else if (run && rule(run)) {
      if (confirm(`重新分析「${methodName(run)}」？\n将向 ${$('ra-model').textContent} 提交本坡关联原件、档案和规则，按量计费。原报告保留。`))
        post('analyze',{slope_id:slope.value,method:run,parent_id:task.id});
    } else if (action==='cancel') post('cancel',{id:task.id});
    else if (action==='remove' && confirm(`删除「${task.slope_name}」${label(task)}这份报告及其 ${task.notes?.length||0} 条备注？\n仅删除本报告和所附备注。原件、档案和其他报告均保留。删除后无法恢复。`)) {
      post('remove',{id:task.id});
    }
  });
  method.onchange=controls;
  slope.onchange=()=>{setup(!!method.value);loadList();};
  historyList.onchange=()=>loadTask(historyList.value);
  start.onclick=()=>post('analyze',{slope_id:slope.value,...(method.value?{method:method.value}:{})});
  $('ra-refresh').onclick=()=>!slope.value ? init() : loadList(task?.id);
  $('ra-catalog-error').querySelector('button').onclick=loadCatalog;
  loadCatalog();
  init();
})();
