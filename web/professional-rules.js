(() => {
  'use strict';
  const root = document.getElementById('assessmentRules');
  if (!root) return;
  const { requestJson: request, escapeHtml: esc } = window.SlopeKGApi;
  const groups = [];
  const methods = {
    stable:'“非常稳定、不会变形”依据核查',
    stability_gb:'滑坡稳定系数分档', stability_3334:'滑坡正常工况稳定状态',
    thrust_3334:'滑坡支挡设计推力与工况试算', bishop_d30:'简化毕肖普法（Bishop）',
    circular_project_20261127:'圆弧滑动法', planar_project_20261127:'平面滑动法',
  };
  // Keep the original identifiers for anchors, requests and searching.
  function plainNames(text) {
    return String(text||'').replace(/(?<!JTG\/T )(?<![A-Za-z0-9_/.])3334(?=\s*(?:的|表|正常|非正常|设计|稳定|安全|滑坡))/g,'《公路滑坡防治设计规范》')
      .replace(/GB\s*表4/g,'《地质灾害危险性评估规范》表4')
      .replace(/1127\s*(?:来件|条文)/g,'《边坡变形风险分级与识别判定条文》（11月27日）')
      .replace(/1110\s*版/g,'11月10日版').replace(/来件PPT/g,'《解析计算方法》')
      .replace(/(?:专家)?(?:思维)?导图/g,'专家评估思路图')
      .replace(/来件/g,'专家资料');
  }
  function present(r) {
    const source = r.source.replace(/\.docx/g,'').replace('解析计算方法.pptx','《解析计算方法》')
      .replace(/（2026-11-27来件）/g,'（2026-11-27）').replace('公路边坡风险评估方法2-su','公路边坡风险评估方法')
      .replace(/^GB\/T /,'《地质灾害危险性评估规范》 GB/T ')
      .replace(/^JTG D30/,'《公路路基设计规范》 JTG D30')
      .replace(/^JTG\/T 3334/,'《公路滑坡防治设计规范》 JTG/T 3334');
    return {...r, title:methods[r.method] || plainNames(r.title), source:plainNames(source),
      searchTerms:[r.title,r.source]};
  }
  root.plainNames = plainNames;
  const toolNames = {intersection:'结构面交线与出露核算',materials:'抗剪参数核对',warning:'预警',check_3334:'设计校核',dynamic:'动态评价'};
  const title = id => rules.find(rule=>rule.method===id)?.title || toolNames[id];
  const $ = selector => root.querySelector(selector);
  const pages = new Map();
  let rules = [], fields = [], selected = '';
  const prefixNames = {
    'cracks.':'裂缝', 'collapses.':'滑塌', 'vegetation_condition.':'植被情况',
    'facility_':'设施与功能', 'protection_engineering.':'防护工程', 'monitoring.':'监测',
    'stability.':'稳定性', 'disaster_history.':'灾害历史', 'plane.':'结构面', 'body.':'危岩体',
  };
  const labels = {
    ...prefixNames, measurement:'量测值', 'monitoring.content':'监测内容', 'plane.filling':'结构面充填',
    'cracks.items.filling_condition':'裂缝充填情况', 'collapses.exists':'有无实际滑塌',
    rockfall_evidence:'崩落及掉块迹象', max_iterations:'最大迭代次数', bracket:'反算区间',
    solver:'求解参数', m_alpha:'修正系数', fs:'稳定系数', fst:'要求值', ks:'设计安全系数',
  };
  function readable(text) {
    return plainNames(text).replace(/slices\[(\d+)\]\.?/g, (_,n) => '第'+(Number(n)+1)+'条 ')
      .replace(/[a-z][a-z_.]+/g, token => labels[token] || token)
      .replace(/R19\b/g, '正常工况设计推力法');
  }
  function fieldLabels(rule) {
    const names = new Set();
    for (const code of rule.fields || []) {
      const matches = fields.filter(f => f.code === code || (/[._]$/.test(code) && f.code.startsWith(code)));
      if (!matches.length && labels[code]) names.add(labels[code]);
      for (const f of matches) names.add(f.label_path || f.label);
    }
    return [...names];
  }
  function logic(text) {
    return readable(text).split('\n').map(line => {
      const cut = line.indexOf(' · ');
      return '<div>' + (cut < 0 ? esc(line) :
        '<b>'+esc(line.slice(0,cut))+'</b> '+esc(line.slice(cut+3))) + '</div>';
    }).join('');
  }
  const canTry = rule => !!rule.input_schema || rule.method === 'debris';
  const use = {
    bishop_d30:['求给定圆弧的稳定系数 Fs','从同一计算剖面的条分表填写条宽、重力、外力和抗剪参数。断面外宽度要与总力相符。'],
    imbalance_d30:['求指定位置剩余推力，或反算稳定系数 Fs','按传力顺序录入各条数据。指定位置取该条块出口推力。反算 Fs 时按全滑面求解，末条剩余推力为零。'],
    thrust_3334:['求支挡位置的设计推力','取每米宽重力、抗剪参数和初始推力。正常工况须选防治安全等级，其他工况按给定 Ks 试算。'],
    stability_gb:['查滑坡稳定系数列的分档','从同一滑坡的报告查实算 Fs 和适用要求值 Fst。仅用于表 4 的这一列。'],
    stability_3334:['查滑坡在正常工况下的稳定状态','先核实报告工况和实算 Fs。Fs ≥ 1.05 时还需从设计文件查防治安全等级和选用的 Ks。'],
    circular_project_20261127:['算给定圆弧各条块的合力比 Ks','根据计算剖面逐条输入重量、滑面参数和动水力。水位不能直接填作动水力。'],
    planar_project_20261127:['算单一滑体的抗滑力与下滑力之比 Ks','从滑面剖面和受力表取同一个滑体的参数。无水作用或附加荷载也要核实后填零。'],
    debris:['算泥石流沟表 8 的得分及发育程度','按同一沟域调查资料逐项选档。']
  };
  // Demonstration values are local to this form. They use the same endpoint as manual inputs.
  const examples = {
    bishop_d30:{width_m:1,slices:[{b_m:2,c_kpa:5,phi_deg:30,alpha_deg:20,w_kn:100,q_kn:10}]},
    imbalance_d30:{width_m:1,e0_kn:0,bracket:[0.5,4],slices:[{l_m:2,c_kpa:5,phi_deg:30,alpha_deg:20,wq_kn:110}]},
    thrust_3334:{grade:'Ⅱ级',ks:1.2,t0_kn_m:0,slices:[{l_m:2,c_kpa:5,phi_deg:10,alpha_deg:30,w_kn_m:100}]},
    stability_gb:{fs:1,fst:1.2},
    stability_3334:{fs:1,grade:'Ⅱ级',ks:1.2},
    circular_project_20261127:{slices:[
      {g_kn_m:100,gb_kn_m:10,pw_kn_m:0,c_kpa:5,phi_deg:25,l_m:2,base_angle_deg:15},
      {g_kn_m:150,gb_kn_m:0,pw_kn_m:0,c_kpa:8,phi_deg:30,l_m:3,base_angle_deg:40}]},
    planar_project_20261127:{g_kn_m:100,gb_kn_m:0,pw_kn_m:0,c_kpa:0,phi_deg:30,l_m:2,base_angle_deg:20},
    debris:{choices:[...'CCDCBABACABAABA']}
  };
  const badge = r => canTry(r) ? '自动计算 · 可试算' : r.tools.length ? '分析计算' : '条文研判';
  function renderList() {
    const term = $('#pr-search').value.trim().toLowerCase();
    const match = rule => rule.searchTerms.some(s=>s.toLowerCase().includes(term)) ||
      [rule.title, rule.source, rule.logic, rule.output, badge(rule), ...rule.tools.map(title), ...(use[rule.method]||[]), ...fieldLabels(rule),
      ...rule.criteria.flatMap(item => [item.title,item.logic])].some(v => readable(v).toLowerCase().includes(term));
    const html = groups.map(([label, ids]) => {
      const members = ids.map(id => rules.find(r => r.method === id)).filter(r => r && (label.includes(term) || match(r)));
      if (!members.length) return '';
      return '<section><h3>'+esc(label)+'</h3>'+members.map(r =>
        '<a href="#'+encodeURIComponent(r.method)+'" '+(r.method === selected ? 'aria-current="true"' : '')+
        '><span>'+esc(r.title)+'</span><small>'+esc(badge(r))+'</small></a>').join('')+'</section>';
    }).join('');
    $('#pr-list').innerHTML = html || '<p role="status">未找到匹配的规则，请换个关键词。</p>';
  }
  function show(id, focus=false) {
    const rule = rules.find(r => r.method === id);
    if (!rule) {
      selected = '';
      $('#pr-content').innerHTML = '<p role="alert">没有找到该方法，请从目录重新选择。</p>';
    } else {
      selected = id;
      if (!pages.has(id)) pages.set(id, makePage(rule));
      $('#pr-content').replaceChildren(pages.get(id));
    }
    renderList();
    if (focus) {
      $('#pr-content').focus({preventScroll:true});
      $('#pr-content').scrollIntoView?.({block:'start'});
    }
  }
  function makePage(r) {
    const page = document.createElement('article');
    const names = fieldLabels(r);
    const debris = r.method === 'debris';
    const guide = use[r.method];
    if (['stability_3334','thrust_3334'].includes(r.method) && !r.input_schema?.properties.grade) {
      page.innerHTML = '<h2>'+esc(r.title)+'</h2><p role="alert">服务尚未加载防治安全等级校验。请在主站更新后刷新，再使用本方法。</p>';
      return page;
    }
    const lines = r.criteria.map((item,i) => `<section class="pr-item">
      <h4>${esc(plainNames(item.title))}</h4><div>${logic(item.logic)}</div>
      ${debris && i < 15 ? `<label>第 ${i+1} 项
        <select name="choice" aria-label="${esc(item.title)}"><option value="">缺资料</option>
          ${Array.from('ABCD',(v,j)=>'<option value="'+v+'">'+v+' · '+esc(item.scores[j])+' 分</option>').join('')}</select></label>` : ''}
      </section>`);
    page.innerHTML = `<header><h2>${esc(r.title)}</h2><p class="pr-source">${esc(r.source)}</p>
      <a class="button ghost small" href="#analysis" data-choose-method="${esc(r.method)}">选用本方法分析边坡</a></header>
      <div class="pr-route">
        <span>${esc(r.route)}</span>
        ${r.tools.length ? '<span>分析可调用 · '+esc(r.tools.map(title).join('、'))+'</span>' : ''}
        ${r.related.length ? '<span>关联方法 '+r.related.map(id=>'<a href="#'+encodeURIComponent(id)+'">'+esc(title(id))+'</a>').join(' · ')+'</span>' : ''}
      </div>
      <div class="pr-lead">${guide?'<strong>'+esc(guide[0])+'</strong><div>'+esc(guide[1])+'</div>':''}
        ${canTry(r)?'<div>专业分析会自动取参调用此公式；下方表单供人工单独输入参数试算（不读取档案、不保存结果）。</div>':''}
        ${!guide?logic(r.logic)+'<div><strong>研判输出</strong> '+esc(readable(r.output))+'</div>':''}</div>
      ${guide?'<div class="pr-limit">'+logic(r.logic)+'</div>':''}
      ${r.fields?.length ? `<details class="pr-fields"><summary>可供对照的档案字段</summary>
        ${names.map(name=>'<span>'+esc(name)+'</span>').join('')}
        ${fields.length?'':'<p>字段字典未加载，刷新后可查看完整字段。</p>'}</details>`:''}
      ${(debris ? lines.slice(15) : lines).join('')}
      ${canTry(r) ? `<form class="pr-trial">
        <div class="pr-actions"><h3>${debris?'表 8 分项试算':'参数试算'}</h3>
          ${examples[r.method]?'<button type="button" class="button secondary" data-example>用示例试算</button>':''}
          <button type="reset" class="button ghost">清空输入</button></div>
        <p>${debris?'每项按原表从左到右选择 A、B、C 或 D。缺项留空，可查看已选分值。':'带 * 的项目为必填项。'}</p>
        <p class="pr-demo" hidden>演示数据，未关联任何边坡。可修改后再算，录入实际数据前请清空。</p>
        ${debris ? lines.slice(0,15).join('') : schemaForm(r.input_schema)}
        <button type="submit" class="button">开始试算</button>
        <div class="pr-receipt" role="status" aria-live="polite"></div></form>`:''}`;
    if (canTry(r)) setupTrial(page.querySelector('form'), r);
    return page;
  }

  function control(key, spec, required) {
    const label = spec.title || labels[key] || '数值';
    labels[key] = label;
    const unit = spec.unit && spec.unit !== '1' ? '（'+(spec.unit === 'deg'?'°':spec.unit)+'）' : '';
    const attr = 'name="'+esc(key)+'"'+(required?' required':'');
    const option = {normal:'正常工况',natural:'天然工况',rain:'降雨',storm:'暴雨',saturated:'饱和',water:'其他水作用',
      reduced:'输入值已按饱和条件折减',original:'原参数，未折减'};
    return `<label>${esc(label+unit)}${required?' *':''}${spec.enum ?
      '<select '+attr+'><option value="">请选择</option>'+spec.enum.map(v=>'<option value="'+esc(v)+'">'+esc(option[v]||v)+'</option>').join('')+'</select>'
      : `<input type="number" step="${spec.type==='integer'?1:'any'}" ${attr}
        ${spec.minimum != null?'min="'+esc(spec.minimum)+'"':''}
        ${spec.maximum != null?'max="'+esc(spec.maximum)+'"':''}
        placeholder="${spec.default==null?'':'默认 '+esc(spec.default)}">`}</label>`;
  }
  function inputs(spec) {
    return Object.entries(spec.properties).filter(([,p])=>!['array','object'].includes(p.type))
      .map(([k,p])=>control(k,p,spec.required.includes(k))).join('');
  }
  function schemaForm(schema) {
    const {slices, solver, bracket} = schema.properties;
    return `<div class="pr-grid pr-main">${inputs(schema)}</div>
      ${bracket?`<fieldset><legend>反算区间（与给定稳定系数二选一）</legend>
        <div class="pr-grid pr-bracket">${['下界','上界'].map((title,i)=>control('limit'+i,{title},false)).join('')}</div></fieldset>`:''}
      ${slices?`<div class="pr-slices"></div><button type="button" class="button secondary" data-add>＋ 添加条块</button>`:''}
      ${solver?`<details class="pr-solver"><summary>迭代设置（选填）</summary><div class="pr-grid">${inputs(solver)}</div></details>`:''}`;
  }
  function readGroup(group) {
    return Object.fromEntries([...group.querySelectorAll('input,select')].filter(el=>el.value!=='')
      .map(el=>[el.name,el.type==='number'?el.valueAsNumber:el.value]));
  }
  function collect(form) {
    const main = form.querySelector('.pr-main');
    if (!main) return {choices:[...form.querySelectorAll('[name=choice]')].map(s=>s.value)};
    const data = readGroup(main);
    const slices = form.querySelector('.pr-slices');
    if (slices) data.slices = [...slices.children].map(readGroup);
    const solver = form.querySelector('.pr-solver');
    if (solver) data.solver = readGroup(solver);
    if (form.querySelector('.pr-bracket')) {
      const {limit0,limit1} = readGroup(form.querySelector('.pr-bracket'));
      if (limit0 != null || limit1 != null) {
        if (data.fs != null) throw Error('请只填给定稳定系数或反算区间其中一项。');
        if (!(0 < limit0 && limit0 < limit1)) throw Error('请填写两个正数，上界应大于下界。');
        data.bracket = [limit0,limit1];
      } else if (data.fs == null) throw Error('请填写给定稳定系数或反算区间。');
    }
    return data;
  }
  function receipt(result, key) {
    const detail = result.intermediates || {};
    const unit = ['1','state'].includes(result.unit) ? '' : result.unit || '';
    const cols = {
      slice:'条块', m_alpha:'修正系数', resistance_term_kn:'抗滑项 kN',
      psi:'传递系数', incoming_kn:'传入 kN', driving_kn:'下滑 kN', resistance_kn:'抗滑 kN',
      remaining_kn:'剩余推力 kN', incoming_kn_m:'传入 kN/m', raw_thrust_kn_m:'未截零 kN/m',
      remaining_kn_m:'剩余推力 kN/m', n_kn_m:'法向力 kN/m', t_kn_m:'下滑力 kN/m', r_kn_m:'抗滑力 kN/m'
    };
    const missing = (result.missing || []).map(readable);
    const position=detail.target_slice?'第 '+detail.target_slice+' 条块出口':'末条';
    const measure = ({bishop_d30:'Fs',imbalance_d30:unit==='kN'?position+'剩余推力':'Fs',thrust_3334:position+'设计推力',
      circular_project_20261127:'实算 Ks',planar_project_20261127:'实算 Ks'})[key];
    const display = n=>typeof n==='number' ? Number(n.toPrecision(7)) : n;
    const value = display(result.value);
    const rounded = value!==result.value;
    let html = '<strong>'+esc(value==null?'未得出结果':(measure||'')+(rounded?' ≈ ':measure?' = ':'')+String(value)+' '+unit)+'</strong> '+
      esc(missing.length?'请补充'+missing.join('、'):readable(result.message));
    if (rounded) html+='<details><summary>查看未舍入的计算值</summary>'+esc(result.value)+' '+esc(unit)+'</details>';
    if (detail['各项得分']) html += '<p>'+detail['各项得分'].map((v,i)=>'第'+(i+1)+'项 '+(v==null?'缺资料':esc(v)+'分')).join(' · ')+'</p>';
    if (detail.target_slice && detail.target_slice!==detail.slices?.length && unit)
      html+='<p>末条出口推力 '+esc(display(detail.terminal_kn_m??detail.terminal_kn))+' '+esc(unit)+'</p>';
    if (detail.maximum_at_supplied_boundaries_kn_m != null)
      html += '<p>给定位置的最大推力 '+esc(display(detail.maximum_at_supplied_boundaries_kn_m))+' kN/m</p>';
    if (detail.iterations?.length) html += '<p>迭代 '+detail.iterations.length+' 次</p>';
    if (detail.slices?.length) {
      const keys = Object.keys(cols).filter(k=>k in detail.slices[0]);
      const rows = detail.totals && detail.slices.length>1 ? [...detail.slices,{slice:'合计', ...detail.totals}] : detail.slices;
      html += '<div class="pr-table"><table><thead><tr>'+keys.map(k=>'<th>'+cols[k]+'</th>').join('')+
        '</tr></thead><tbody>'+rows.map(r=>'<tr>'+keys.map(k=>'<td title="'+esc(r[k])+'">'+esc(display(r[k])??'—')+'</td>').join('')+'</tr>').join('')+
        '</tbody></table></div>';
    }
    return html;
  }

  function setupTrial(form, r) {
    const output = form.querySelector('.pr-receipt');
    const submit = form.querySelector('[type=submit]');
    const demo = form.querySelector('[data-example]');
    const flag = form.querySelector('.pr-demo');
    let revision = 0;
    function clear() {
      revision++;
      output.replaceChildren();
      if (demo) demo.disabled = [...form.querySelectorAll('input,select')].some(el=>el.value!=='');
    }
    form.addEventListener('input', clear);
    form.addEventListener('change', clear);
    const box = form.querySelector('.pr-slices');
    if (box) {
      const spec = r.input_schema.properties.slices;
      const add = form.querySelector('[data-add]');
      function refresh() {
        clear();
        add.disabled = box.children.length >= spec.maxItems;
        [...box.children].forEach((el,i)=>{
          el.querySelector('legend').textContent = '第 '+(i+1)+' 条';
          el.querySelector('button').disabled = box.children.length <= spec.minItems;
        });
      }
      function append() {
        const row = document.createElement('fieldset');
        row.innerHTML = '<legend></legend><div class="pr-grid">'+inputs(spec.items)+
          '</div><button class="button ghost" type="button">移除此条</button>';
        row.querySelector('button').onclick = () => { row.remove(); refresh(); };
        box.append(row);
        refresh();
      }
      add.onclick = append;
      append();
    }
    form.onreset = () => {
      if (box) while (box.children.length>1) box.lastElementChild.querySelector('button').click();
      flag.hidden = true;
      clear();
      if (demo) demo.disabled = false;
    };
    if (demo) demo.onclick = () => {
      const {slices,choices,bracket,...values}=examples[r.method];
      if (form.elements.scenario) values.scenario='normal';
      if (box) {
        while (box.children.length>slices.length) box.lastElementChild.querySelector('button').click();
        while (box.children.length<slices.length) form.querySelector('[data-add]').click();
        slices.forEach((row,i)=>Object.entries(row).forEach(([k,v])=>box.children[i].elements[k].value=v));
      }
      if (bracket) bracket.forEach((value,i)=>values['limit'+i]=value);
      if (choices) form.querySelectorAll('[name=choice]').forEach((el,i)=>el.value=choices[i]);
      Object.entries(values).forEach(([k,v])=>form.elements[k].value=v);
      flag.hidden=false;
      clear();
      form.requestSubmit();
      output.scrollIntoView?.({block:'nearest'});
    };
    form.onsubmit = async e => {
      e.preventDefault();
      if (submit.disabled) return;
      const current = revision;
      submit.disabled = true;
      output.textContent = '正在试算…';
      try {
        const result = await request('/api/professional/trial', {
          method:'POST', body:{method:r.method, inputs:collect(form)}, timeoutMs:30000
        });
        if (current === revision) output.innerHTML = (flag.hidden?'':'<p>演示数据试算 · 不用于现场评价</p>')+receipt(result,r.method);
      } catch (err) {
        if (current === revision) output.textContent = /[\u4e00-\u9fa5]/.test(err.message) ?
          readable(err.message) : '试算请求失败，请核对输入或稍后重试。';
      } finally {
        submit.disabled = false;
      }
    };
  }

  function fromHash(focus) {
    const hash = location.hash.slice(1);
    if (/^analysis(?:\?|$)/.test(hash)) return;
    show(hash && hash!=='rules' ? hash : selected || rules[0]?.method, focus && hash!=='rules');
  }
  async function load() {
    root.innerHTML = '<p role="status">正在读取规则…</p>';
    try {
      const [catalog,dictionary] = await Promise.all([request('/api/professional/rules').then(data=>{
          data.rules=data.rules.map(present);
          root.catalog=data.rules;
          root.dispatchEvent(new Event('catalog'));
          return data;
        }),
        request('/api/attribute-dictionary').catch(()=>null)]);
      rules = catalog.rules;
      fields = dictionary?.compiled_contract?.fields || [];
      root.fieldNames = new Map(fields.map(f=>[f.code, f.label || f.label_path]));
      root.dispatchEvent(new Event('fieldnames'));
      for (const field of fields) labels[field.code] = field.label;
      groups.length=0;
      for (const route of new Set(rules.map(rule=>rule.route))) {
        groups.push([route,rules.filter(rule=>rule.route===route).map(rule=>rule.method)]);
      }
      const changes = catalog.changes || [];
      root.innerHTML = `<div class="pr-layout"><aside>
        <label for="pr-search">查找规则</label>
        <input id="pr-search" type="search" placeholder="名称、条文、字段或阈值">
        <nav id="pr-list" aria-label="规则目录"></nav></aside>
        <div><div id="pr-content" tabindex="-1"></div>
        ${changes.length?`<details class="pr-changes"><summary>修改记录</summary>${changes.map(c=>
          '<p><b>'+esc(c.date)+' · '+esc(c.author)+'</b> '+esc(plainNames(c.summary))+
          (c.methods?.length?'<br>'+c.methods.map(id=>'<a href="#'+encodeURIComponent(id)+'">'+
            esc(rules.find(r=>r.method===id)?.title||id)+'</a>').join('、'):'')+'</p>').join('')}</details>`:''}
        </div></div>`;
      $('#pr-search').oninput = renderList;
      $('#pr-list').onclick = e => {
        const link = e.target.closest('a');
        if (!link || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
        e.preventDefault();
        if (link.hash !== location.hash) history.pushState(null,'',link.hash);
        fromHash(true);
      };
      window.addEventListener('hashchange',()=>fromHash(true));
      fromHash(!!location.hash);
    } catch (_) {
      root.innerHTML = '<p role="alert">规则读取失败，请检查服务后重试。</p><button class="button">重新读取</button>';
      $('button').onclick = load;
    }
  }
  load();
})();
