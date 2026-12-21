(() => {
  'use strict';
  const {requestJson, escapeHtml:esc} = window.SlopeKGApi;
  const request = (path, body) => requestJson('/api/professional/'+path,
    body ? {method:'POST', body, timeoutMs:30000} : {});
  const $ = id => document.getElementById(id);
  const rules = $('assessmentRules'), root = $('analysis'), slope = $('ra-slope');
  const historyList = $('ra-history'), method = $('ra-method'), start = $('ra-start');
  const pane = $('ra-report'), dialog = $('ra-evidence');
  const statuses = {queued:'等待开始',running:'分析中',complete:'已完成',partial:'部分完成',failed:'分析失败',cancelled:'已取消'};
  const areas = {findings:'研判结论',receipts:'计算过程',sources:'材料索引',notes:'备注与更正'};
  const active = t => ['queued','running'].includes(t?.status);
  const rule = key => rules.catalog?.find(r=>r.method===key);
  const methodName = key => key ? rule(key)?.title || '其他发现' : '全部方法';
  const when = raw => raw ? new Date(raw).toLocaleString('zh-CN',{hour12:false}) : '';
  const label = t => [when(t.created),methodName(t.method),statuses[t.status]].join(' · ');
  const option = (key,name) => `<option value="${esc(key)}">${esc(name)}</option>`;
  let task, items=[], area='findings', busy=false, timer, generation=0, initialized=false, ready=false;
  const drafts = new Map();
  function setup(open) {
    $('ra-setup').hidden=!open;
    $('ra-new').setAttribute('aria-expanded',String(open));
    $('ra-new').textContent=open?'收起设置':'新建分析';
  }
  $('ra-new').onclick=()=>setup($('ra-setup').hidden);
  function catalog() {
    const old = method.value;
    method.innerHTML = option('','全部方法')+(rules.catalog || []).map(r=>option(r.method,r.title)).join('');
    method.value = old;
    choices(task?.id);
    function addLabels(schema) {
      for (const [key,spec] of Object.entries(schema?.properties||{})) {
        if (!Object.hasOwn(names,key) && spec.title) names[key]=spec.title.split(/[（；]/)[0]+
          (spec.unit && spec.unit!=='1'?'（'+(spec.unit==='deg'?'°':spec.unit)+'）':'');
        addLabels(spec.items || spec);
      }
    }
    for (const r of rules.catalog||[]) addLabels(r.input_schema);
    if (task) showReport();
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
    start.disabled = busy || !slope.value || !ready || !!(running && running.id===task?.id);
    method.disabled = busy;
    start.textContent = running ? (start.disabled?'分析进行中':'查看进行中的分析') : method.value ? '分析所选方法' : '开始分析';
    pane.querySelectorAll('[data-run],[data-post],form button').forEach(b=>{
      b.disabled=busy || (b.hasAttribute('data-run') && items.some(t=>active(t)&&t.method===b.dataset.run));
    });
  }
  function locate() {
    const url = new URL(location.href);
    const opts = new URLSearchParams(url.hash.split('?')[1]);
    for (const k of ['slope_id','id']) if (opts.has(k)) url.searchParams.set(k,opts.get(k));
    return url;
  }
  function remember() {
    const url = locate();
    if (!root.hidden) url.hash='analysis';
    if (slope.value) url.searchParams.set('slope_id',slope.value);
    if (task) url.searchParams.set('id',task.id); else url.searchParams.delete('id');
    history.replaceState(null,'',url);
  }
  function problem(e) {
    $('ra-error').textContent = /[\u4e00-\u9fff]/.test(e.message) ? e.message : '读取失败，请刷新报告或检查服务。';
  }
  function follow() {
    clearTimeout(timer);
    if (!busy && !root.hidden && active(task)) {
      timer = setTimeout(()=>loadTask(task.id,true),2500);
    }
  }
  function clearReport() {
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
      }
    } catch(e) {
      if (stamp===generation) { $('ra-info').textContent=''; problem(e); }
    }
  }
  async function init() {
    initialized=true;
    const params=locate().searchParams;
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
    } catch(e) { initialized=false;problem(e); }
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

  function sourceName(key, doc, page) {
    if (key.startsWith('D')) {
      const multiple=Object.keys(task.sources).filter(k=>k.startsWith('D')).length>1;
      return '原报告'+(multiple?' '+key.slice(1):'')+(page?' P.'+page:'');
    }
    const file=doc?.label || '';
    const name=file.match(/《(.+?)》/)?.[1] || file.replace(/\.[^.]+$/,'').replace(/-国标$/,'')
      .replace(/^slope_risk_original_text.*$/,'专家评估思路图')
      .replace(/（\d+来件）$/,'').replace(/^1110版/,'').replace(/附表(九|十).+评价表/,'附表$1');
    const label=name.replace('边坡变形风险分级与识别判定条文','变形风险判据')
      .replace('地质灾害危险性评估规范','地灾评估规范').replace('公路边坡监测试点技术指南','边坡监测指南');
    const edition=file.includes('1110版')?'（11月10日）':file.includes('1127来件')?'（11月27日）':'';
    return '条文·'+rules.plainNames(label || '规则原件')+edition+(page && doc?.pages>1?' P.'+page:'');
  }
  function original(key,page,caption) {
    const doc=task.sources?.[key];
    const name=caption || sourceName(key,doc,page);
    if (!doc?.url || (page && !(page>0 && page<=doc.pages))) return `<span class="ra-warning">${esc(name)}（无法定位）</span>`;
    const url=new URL(doc.url,location.href);
    if (url.origin!==location.origin || !/^https?:$/.test(url.protocol)) return esc(name);
    if (page && (key.startsWith('D') || /\.pdf$/i.test(doc.label))) url.hash='page='+page;
    const preview=page && /^D\d+$/.test(key) ? ` data-original="${key}" data-physical="${Number(page)}"` : '';
    const title=doc.label+(page?' · 第 '+page+' 页':'')+(preview?' · 查看原页':' · 打开原件');
    return `<a class="ra-source"${preview} target="_blank" rel="noopener" title="${esc(title)}" href="${esc(url)}">${esc(name)}${preview?'':' ↗'}</a>`;
  }
  const pageDialog=$('ra-page');
  function openPage(key,page) {
    const doc=task.sources[key], img=pageDialog.querySelector('img'), info=pageDialog.querySelector('p');
    const url=new URL(doc.url,location.href);
    url.hash='page='+page;
    pageDialog.querySelector('a').href=url;
    pageDialog.querySelector('strong').textContent='PDF 文件第 '+page+' / '+doc.pages+' 页';
    for(const button of pageDialog.querySelectorAll('[data-page-step]')){
      const next=page+Number(button.dataset.pageStep);
      button.disabled=next<1 || next>doc.pages;
      button.onclick=()=>openPage(key,next);
    }
    info.textContent='正在读取原页…';
    img.classList.remove('zoom');
    img.hidden=true;
    img.onclick=()=>img.classList.toggle('zoom');
    img.onload=()=>{img.hidden=false; info.textContent=doc.label+' · 点击图片放大或还原';};
    img.onerror=()=>{info.textContent='无法读取原页，请核对档案来源或打开 PDF。';};
    img.src='/api/slope-library/page?source='+encodeURIComponent(doc.id)+'&page='+page;
    if(!pageDialog.open) pageDialog.showModal();
    img.parentElement.scrollTo?.(0,0);
  }
  pageDialog.onclose=()=>pageDialog.querySelector('img').removeAttribute('src');
  const receipt = code => task.receipts?.find(r=>r.id===code);
  const short = (s,n=15) => s.length>n ? s.slice(0,n)+'…' : s;
  const fieldLabel = r => rules.fieldNames?.get(r.label) ||
    (/^[a-z][\w.]+$/.test(r.label) ? r.subject || '资料摘录' : r.label) || '资料摘录';
  function calculationName(r) {
    const input=r.inputs || {};
    if (r.method==='monitor') {
      const context=[r.title,...(r.refs||[]).map(k=>task.references?.[k]?.quote)].join(' ');
      const series=input.samples?.length;
      const label=/缝宽|裂缝|裂隙/.test(context)?'裂缝监测':series?'监测序列':short(r.title||'监测速率');
      return label+(series?' · '+series+' 次':'');
    }
    const section=r.title?.match(/\d+\s*[-–]\s*\d+[′’']?/)?.[0];
    if (r.method==='stability') return [section, input.mode, input.scenario, input.factor!=null?'系数 '+input.factor:
      input.requirement!=null?'要求值 '+input.requirement:input.before_scenario?'工况对照':'稳定性原判'].filter(Boolean).join('·');
    if (r.method==='gb_hazard') return ['表17',input.development && input.development+'发育',
      input.harm && '危害'+input.harm, r.result.value && '危险性'+r.result.value].filter(Boolean).join('·');
    if (r.method==='intersection') return '结构面交线'+(r.result.value?.trend_deg!=null?' '+number(r.result.value.trend_deg)+'°':'');
    if (/^annex/.test(r.method)) {
      const subtotal=r.result.intermediates?.['确定项小计'];
      const hint=r.result.value!=null?'得分 '+number(r.result.value)+' 分':
        subtotal?'小计 '+number(subtotal)+' 分':'档位待定';
      const scope=(r.title||'').replace(/附表[九十](?:[斜滑]坡危险性评价表)?/,'')
        .replace(/(?:已确定分项的)?条件试算$/,'').replace(/^[\s·：]+|[\s·：]+$/g,'').trim();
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
  function calculationLabel(r) {
    const name=calculationName(r);
    const group=task.receipts.filter(c=>c.method===r.method && calculationName(c)===name);
    if (group.length<2) return name;
    const qualifier=c=>short(prose(c.title).split(/[（\[]/)[0],20);
    return name+'·'+(group.filter(c=>qualifier(c)===qualifier(r)).length===1?
      qualifier(r):'分支 '+(group.indexOf(r)+1));
  }
  function cite(key) {
    const doc=key.match(/^([DN]\d+)(?::(\d+)(?:[-–—～~](\d+))?)?$/);
    if (doc) {
      const [,id,first,last]=doc;
      if (last && +last>+first && +last<=task.sources?.[id]?.pages) {
        return original(id,first)+'–'+original(id,last);
      }
      if (last) return `<span class="ra-warning">${esc(key)}（页码范围待核对）</span>`;
      return original(id,first);
    }
    const calc=receipt(key), item=calc || task.references?.[key];
    if (!item) return `<span class="ra-warning">[${esc(key)}] 未找到依据</span>`;
    const type=({A:'档案',F:'识别',U:'未采用'})[key[0]]||'资料';
    const label=fieldLabel(item);
    const object=item.subject?.split(' / ').at(-1);
    const name=calc?'计算·'+calculationLabel(calc):type+'·'+
      (object && object!==label && object.length<=10 ? object+'·':'')+short(label);
    const sources=calc?(item.refs||[]).map(k=> {
      const [id,page]=k.split(':');
      return task.sources?.[id] ? task.sources[id].label+(page?' 第 '+page+' 页':'') :
        task.references?.[k] ? fieldLabel(task.references[k]) : k;
    }):[item.subject,fieldLabel(item),task.sources?.[item.document]?.label,item.page && '第 '+item.page+' 页',item.quote];
    const title=[item.title,...sources,key].filter(Boolean).join(' · ');
    return `<button type="button" class="ra-cite ${calc?'ra-calc':''}" data-cite="${esc(key)}" title="${esc(title)}">${esc(name)}</button>`;
  }
  const citations = refs => refs?.length ? `<div class="ra-refs">${refs.map(cite).join('')}</div>` : '';
  function prose(text) {
    // Translate known method keys in saved prose. Never substitute inside URLs or generated markup.
    return rules.plainNames(text).replace(/\b[a-z][a-z0-9_]*\b/g, word=>rule(word)?.title || word);
  }
  function inline(text) {
    const tokens=/\[((?:[DN]\d+(?::\d+(?:[-–—～~]\d+)?)?|[FAUC]\d+))\]|(?<![a-zA-Z0-9_])([DN]\d+:\d+(?:[-–—～~]\d+)?|N\d+(?=\s*(?:[§表第“/？?]|仅有|导图|圆弧|风险|框架|双控|规则))|D\d+(?=原文)|C\d+(?![a-zA-Z0-9]))/g;
    return esc(prose(text)).replace(/\*\*([^*]+)\*\*/g,'<strong>$1</strong>').replace(/`([^`]+)`/g,'$1')
      .replace(tokens,(all,bracket,bare)=>bracket || task.sources?.[bare.split(':')[0]] || receipt(bare) ?
        cite(bracket||bare) : all);
  }
  function markdown(text) {
    const lines=String(text||'').split(/\r?\n/).map(s=>s.trim());
    const cells=s=>s.replace(/^\||\|$/g,'').split('|').map(c=>inline(c.trim()));
    let html='';
    for (let n=0;n<lines.length;n++) {
      const line=lines[n];
      if (!line || /^[-*]{3,}$/.test(line)) continue;
      if (line.includes('|') && /^\|?\s*:?-{2,}:?\s*\|/.test(lines[n+1])) {
        html+='<div class="ra-table"><table><thead><tr>'+cells(line).map(s=>`<th>${s}</th>`).join('')+'</tr></thead><tbody>';
        n++;
        while (lines[n+1]?.includes('|')) html+='<tr>'+cells(lines[++n]).map(s=>`<td>${s}</td>`).join('')+'</tr>';
        html+='</tbody></table></div>';
      } else if (/^#+\s/.test(line)) html+='<h4>'+inline(line.replace(/^#+\s+/,''))+'</h4>';
      else if (/^[-*+]\s/.test(line)) html+='<p class="ra-bullet">'+inline(line.slice(2))+'</p>';
      else if (/^>\s/.test(line)) html+='<blockquote>'+inline(line.slice(2))+'</blockquote>';
      else html+='<p>'+inline(line)+'</p>';
    }
    return html;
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
  const labelFor = key=>Object.hasOwn(names,key)?names[key]:rules.fieldNames?.get(key)||key;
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
    return pretty(rules.plainNames(text||'')).replace(/slices\[(\d+)\]\.?/g,(_,i)=>'第'+(+i+1)+'条 ')
      .replace(/\b[a-z][a-z0-9_]*\b/g,labelFor);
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
  function computation(r) {
    const result=r.result, unit=r.inputs?.unit || '';
    const scalar=result.value!=null && typeof result.value!=='object';
    return `<div class="ra-computation">
      ${scalar ? `<strong>${r.method==='monitor' && result.unit?.endsWith('/d')?'平均变化速率 ':''}${values(result.value)} ${esc(['1','state'].includes(result.unit)?'':result.unit)}</strong>` : ''}
      ${result.message?markdown(calculationText(result.message)):''}
      ${result.missing?.length?'<p>需补充 '+esc(result.missing.map(calculationText).join('、'))+'</p>':''}
      ${result.source_issue?'<p class="ra-warning">'+esc(result.source_issue)+'</p>':''}
      ${r.locators?.length?'<p>'+inline(r.locators.join(' · '))+'</p>':''}
      ${citations(r.refs)}
      ${!scalar && result.value!=null?values(result.value):''}
      ${Object.keys(r.inputs||{}).length?'<h4>取值</h4>'+values(r.inputs):''}
      ${Object.keys(result.intermediates||{}).length?'<h4>计算与对照</h4>'+values(result.intermediates,'',unit):''}
    </div>`;
  }
  function evidence(key,r) {
    const type=({A:'档案已采用',F:'识别摘录',U:'未采用'})[key[0]] || '资料';
    return `<article data-ref="${esc(key)}"><small>${type}</small>
      <h3>${esc([...new Set([r.subject,fieldLabel(r)].filter(Boolean))].join(' · '))}</h3>
      ${r.value!=null?values(r.value)+' '+esc(r.unit==='1'?'':r.unit):''}
      ${r.quote?`<blockquote>${esc(r.quote)}</blockquote>`:''}
      ${r.document?original(r.document,r.page):''}</article>`;
  }
  function highlights(method) {
    const hits = (task.receipts||[]).filter(c=>c.method===method &&
      (c.inputs?.samples?.length>2 || c.inputs?.before_scenario && c.inputs?.after_scenario));
    return hits.length ? '<div class="ra-highlights">'+hits.map(c=>
      '<p>'+cite(c.id)+' '+esc(c.title)+'<br>'+esc(calculationText(c.result.message))+'</p>').join('')+'</div>' : '';
  }
  // Use dates explicitly tied to the field investigation or report. Creation and monitoring dates are different.
  function evidencePeriod(text) {
    const body=[text,...(task.findings||[]).map(f=>f.body)].join('\n').replaceAll('**','');
    const date=/(?:19|20)\d{2}(?:年(?:\d{1,2}月(?:\d{1,2}日)?)?|[-.]\d{1,2}(?:[-.]\d{1,2})?)?/;
    const field='(?:现场调查|现场勘察|勘察|外业|调查)';
    const report='(?:报告成文|成文|报告编制|报告)';
    const pair=body.match(new RegExp(date.source+'\\s*'+field+'[、，,\\s]+'+date.source+'\\s*'+report));
    if (pair) return pair[0];
    const stated=body.match(new RegExp('(?:勘察时点|调查时点|资料时点|报告时点|勘察时间|调查时间)[为：:（\\s]*'+date.source+'(?:[—～至]'+date.source+')?'));
    if (stated) return stated[0].replace('（',' ');
    const survey=body.match(new RegExp(date.source+'\\s*'+field+'(?:时点)?'));
    return survey?.[0] || '本次分析未标明调查日期';
  }
  function summaryView(text,toggle) {
    // Preserve dates/qualifiers in the opening line. Long summaries have a headline per point.
    const lines=text.trim().split(/\r?\n/);
    const lead=lines[0].match(/^[#*\s]*(?:结论先行|结论摘要|核心结论|主要发现|摘要|主要判断)(（[^）]+）)?[*\s]*$/);
    if (lead) lines.shift();
    const items=lines.map(line=>line.match(/^\s*(?:\d+[.、]|[-*+])\s+\*\*(.+?)\*\*(.*)$/));
    let content='';
    if (items.filter(Boolean).length>=2) {
      const start=items.findIndex(Boolean);
      let end=start;
      while (end<lines.length && (items[end] || !lines[end].trim())) end++;
      const mainPoint=head=>/^(?:现状判断|主要判断|综合判断|总体判断|风险等级|结论)$/.test(head);
      const points=items.slice(start,end).filter(Boolean);
      points.sort((a,b)=>Number(mainPoint(b[1]))-Number(mainPoint(a[1])));
      const sections=points.map(([,head,rest],i)=>{
        // A generic heading such as "现状判断" needs its actual statement beside it.
        if (mainPoint(head)) {
          const stop=rest.indexOf('。');
          if (stop!==-1) {
            head+=rest.slice(0,stop+1).replaceAll('**','');
            rest=rest.slice(stop+1);
          }
        }
        if (!rest.trim()) return `<p><strong>${inline(head)}</strong></p>`;
        return `<details class="ra-point"${i===0?' open':''}><summary>${inline(head)}</summary>${markdown(rest.replace(/^[:：]\s*/,''))}</details>`;
      });
      content=markdown(lines.slice(0,start).join('\n'))+sections.join('');
      const tail=lines.slice(end).join('\n').replace(/^\s*---\s*/,'').trim();
      if (tail) content+=/^[#*\s]*对象/.test(tail)?
        `<details class="ra-point ra-context"><summary>查看对象、时段与背景</summary>${markdown(tail)}</details>`:markdown(tail);
    } else content=markdown(lines.join('\n'));
    const qualifier=lead?.[1]?.slice(1,-1);
    const dated=qualifier && /(?:19|20)\d{2}/.test(qualifier);
    const period=dated ? qualifier.replace(/^按/,'') : evidencePeriod(text);
    return `<section class="ra-summary"><div class="ra-row"><h3>核心结论与主要矛盾
      <span class="ra-period">资料时点 · ${esc(period)}</span></h3>${toggle}</div>${qualifier&&!dated?markdown(qualifier):''}${content}</section>`;
  }
  function limited(f) {
    // Presentation only. Keep partial calculations and substantive negative findings in the main text.
    const text=(f.body||'').replace(/[*#>]/g,'').replace(/^[\s-]+/,'');
    if (!text) return true;
    if (/(?:已确定|已算出|仍可|据此判|可判为).{0,25}(?:分项|得分|小计|[高中低]风险|失效)/.test(text)) return false;
    if (/^(?:不适用|资料不足|缺少资料|未能开展)/.test(f.title)) return true;
    if (/^(?:不适用|无输入|有条件但不足，不能实算|(?:资料|数据|证据|参数)不足(?:$|[。；，、/])|缺少必要参数)/.test(text)) return true;
    if (f.method==='numerical') return /(?:无|没有|未提供)[^。；\n]{0,22}(?:有限元|数值模拟|数值模型)/.test(text);
    if (f.method==='monitor') return /(?:没有监测点|无监测资料|未提供监测数据)/.test(text) && /不能算|无法|不能计算/.test(text);
    if (['slide','phase','debris','annex10'].includes(f.method))
      return /(?:分档不适用|不套表|不应使用附表|表[0-9～~]+不适用|^本坡不是滑坡)/.test(text);
    return false;
  }
  function findingTitle(f) {
    const r=rule(f.method);
    return r?.searchTerms?.includes(f.title) ? r.title : prose(f.title);
  }
  function findings() {
    let summary=task.summary?.trim() || '';
    const blocks=[], deferred=[];
    (task.findings||[]).forEach((f,i)=>{
      // The summary may contain only the survey dates, with the actual conclusions in the first section.
      if (i===0 && (f.title==='首屏结论' || (!summary && /^(结论先行|核心结论|主要发现|摘要|主要判断)/.test(f.title)))) {
        const lead=(f.title.includes('（')?'**'+f.title+'**\n':'')+(f.body||'').trim();
        if (lead && !summary.includes(lead)) summary=[summary,lead].filter(Boolean).join('\n\n');
        return;
      }
      if (!limited(f)) { blocks.push({...f,i}); return; }
      // Markdown reports can append a report-wide discussion after the last method.
      const parts=(f.body||'').split(/\n\s*---+\s*\n/);
      deferred.push({...f,i,body:parts.shift()});
      if (parts.length) blocks.push({method:'other',title:'补充分析',body:parts.join('\n\n'),i:'extra-'+i});
    });
    const corrections=(task.notes||[]).map(n=>`<aside class="ra-correction"><b>复核与更正 · ${esc(n.method?methodName(n.method):'整份报告')}</b><div>${esc(n.text)}</div></aside>`).join('');
    const index=blocks.length>3 ? '<nav class="ra-index" aria-label="分项跳转">'+blocks.map(f=>
      `<button data-jump="${f.i}">${esc(findingTitle(f))}</button>`).join('')+'</nav>' : '';
    const article=f=>`<article id="ra-block-${f.i}" tabindex="-1">
        <div class="ra-row"><h3>${esc(findingTitle(f))}</h3>${rule(f.method)?`<a href="#${encodeURIComponent(f.method)}">查看规则</a>
          <button class="ra-quiet" data-run="${esc(f.method)}">重算此项</button>`:''}</div>
        ${highlights(f.method)}${markdown(f.body)}${citations(f.refs?.filter(k=>!f.body?.includes('['+k+']')))}
      </article>`;
    const more=deferred.length?`<details id="ra-limited"><summary>不适用或资料不足的方法<span>（点击展开）</span></summary>
      ${deferred.map(article).join('')}</details>`:'';
    const intro=summary || blocks[0]?.body?.split(/\n\s*\n/)[0];
    const toggle='<button class="ra-toggle" data-expand aria-expanded="false">全部展开</button>';
    const heading=intro?summaryView(intro,toggle):'';
    return corrections+heading+
      (blocks.length||more?`<div class="ra-row ra-methods"><h3>${blocks.length?'分项分析':'方法说明'}</h3>${heading?'':toggle}</div>`:'')+
      index+blocks.map(article).join('')+more+
      (!intro && !more?'<p>这份报告尚无研判正文。</p>':'');
  }
  function computations() {
    if (!task.receipts?.length) return '<p>本次没有计算记录。</p>';
    return task.receipts.map(r=>`<details><summary>${esc(prose(r.title))}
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
    const expand=pane.querySelector('[data-expand]');
    if (expand) {
      const sections=[...pane.querySelectorAll('.ra-point,#ra-limited')];
      const primary=pane.querySelector('.ra-summary > .ra-point[open]');
      expand.hidden=!sections.some(s=>s!==primary);
      const updateSwitch=()=>{
        const expanded=sections.every(s=>s.open) || !!$('ra-limited')?.open;
        expand.textContent=expanded?'只看有结论项':'全部展开';
        expand.setAttribute('aria-expanded',String(expanded));
      };
      sections.forEach(s=>s.ontoggle=updateSwitch);
      expand.onclick=()=>{
        const open=expand.getAttribute('aria-expanded')!=='true';
        sections.forEach(s=>s.open=open || s===primary);
        updateSwitch();
      };
      updateSwitch();
    }
    controls();
  }

  root.addEventListener('click',e=>{
    const source=e.target.closest('a[data-original]');
    if (source && !e.ctrlKey && !e.metaKey && !e.shiftKey) {
      e.preventDefault();
      openPage(source.dataset.original,Number(source.dataset.physical));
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
      const calc=receipt(ref);
      dialog.querySelector('div').innerHTML=calc?`<h3>${esc(prose(calc.title))}</h3>`+computation(calc):
        evidence(ref,task.references[ref]);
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
  slope.onchange=()=>{setup(false);loadList();};
  historyList.onchange=()=>loadTask(historyList.value);
  start.onclick=()=>post('analyze',{slope_id:slope.value,...(method.value?{method:method.value}:{})});
  $('ra-refresh').onclick=()=>!slope.value ? init() : loadList(task?.id);
  function route() {
    const analyzing=/^#analysis(?:\?|$)/.test(location.hash);
    root.hidden=!analyzing;
    rules.hidden=analyzing;
    document.querySelector('.page-heading h1').textContent=analyzing?'专业分析':'规则库';
    for (const [tab,selected] of [[$('rulesTab'),!analyzing],[$('analysisTab'),analyzing]]) {
      if (selected) tab.setAttribute('aria-current','page'); else tab.removeAttribute('aria-current');
    }
    if (analyzing && !initialized) init();
    else follow();
  }
  rules.addEventListener('click',event=>{
    const link=event.target.closest('[data-choose-method]');
    if (!link || event.ctrlKey || event.metaKey || event.shiftKey) return;
    method.value=link.dataset.chooseMethod;
    setup(true);
    controls();
  });
  rules.addEventListener('catalog', catalog);
  rules.addEventListener('fieldnames',()=>{if(task && area==='findings') showReport();});
  if (rules.catalog) catalog();
  window.addEventListener('hashchange',route);
  route();
})();
