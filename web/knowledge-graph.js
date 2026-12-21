(() => {
  'use strict';
  const {getJson,escapeHtml:esc}=window.SlopeKGApi;
  const enc=encodeURIComponent;
  const layers={object:'边坡与对象',metric:'关键指标',analysis:'专业分析',source:'资料原页'};
  const colors={object:'#126956',metric:'#255fa0',analysis:'#995416',source:'#6955a6'};
  const roleNames={slope:'边坡',subject:'局部对象',report:'分析报告',issue:'主要疑点',receipt:'复算回执',
    metric:'核心指标',document:'原始资料',route:'路线 / 区域',method:'专业方法',hazard:'灾害类型'};
  const graphURL=id=>'./knowledge-graph.html?slope_id='+enc(id);
  const dossier=(id,record)=>'./slope-library.html?slope_id='+enc(id)+(record?'&record='+enc(record):'')+'#attributes';
  const analysis=(id,report)=>'./rules.html?slope_id='+enc(id)+(report?'&id='+enc(report):'')+'#analysis';
  const byId=id=>document.getElementById(id);
  const W=820,H=492,NW=206,NH=76,step=94,limit=5;
  function showPage(source,page) {
    if(!byId('evidenceDialog')){
      document.body.insertAdjacentHTML('beforeend',`<dialog id="evidenceDialog" class="kg-dialog" aria-labelledby="pageTitle">
        <header><strong id="pageTitle"></strong><a id="fullEvidence" target="_blank" rel="noopener">打开 PDF 原页 ↗</a>
        <button id="closeEvidence" class="button secondary">关闭原页</button></header>
        <p role="alert" id="pageError"></p><img id="evidenceImage" alt="归档 PDF 原页"></dialog>`);
      byId('closeEvidence').onclick=()=>byId('evidenceDialog').close();
      byId('evidenceDialog').onclose=()=>byId('evidenceImage').removeAttribute('src');
      byId('evidenceImage').onerror=()=>{byId('pageError').textContent='暂时无法显示原页，请打开原件查看。';};
    }
    const dialog=byId('evidenceDialog');
    byId('pageTitle').textContent='归档原页 · 第 '+page+' 页';
    byId('pageError').textContent='';
    byId('fullEvidence').hidden=false;
    byId('fullEvidence').href='/api/slope-library/source?source='+enc(source)+'#page='+page;
    byId('evidenceImage').src='/api/slope-library/page?source='+enc(source)+'&page='+page;
    dialog.showModal();
    dialog.scrollTop=0;
  }

  function draw(host,data) {
    const {nodes,edges,slope_id:sid,report_id:rid}=data;
    const all=new Map(nodes.map(n=>[n.id,n]));
    const adjacent=new Map(nodes.map(n=>[n.id,[]]));
    edges.forEach((e,i)=>{
      adjacent.get(e.source).push({edge:i,id:e.target});
      adjacent.get(e.target).push({edge:i,id:e.source});
    });
    const slopes=nodes.filter(n=>n.role==='slope');
    const root=all.get(sid) || slopes[0];
    if(!root){host.innerHTML='<p class="kg-state">没有符合条件的边坡，请调整筛选条件。</p>';return;}
    const hidden=new Set(), offsets=new Map();
    const pairs=new Set(edges.filter(e=>e.label==='共同参与').map(e=>e.source));
    const visible=id=>all.has(id) && !hidden.has(all.get(id).layer);
    let focus=sid, selected=root.id, selectedEdge=-1, page=0, term='', zoom=1, x=0, y=0, drag;
    const searchText=new Map(nodes.map(n=>[n.id,[n.id,n.label,n.subtitle,n.risk,...(n.hazards||[]),
      ...n.details.flatMap(d=>[d.title,d.text])].join(' ').toLowerCase()]));
    const matches=id=>term && searchText.get(id).includes(term);
    const link=(href,text)=>`<a href="${esc(href)}">${esc(text)}</a>`;
    host.innerHTML=`<div class="kg-top"><div><strong>${sid?esc(root.label):'全库关联'}</strong>
      <span>${sid?(rid?'报告 '+esc(rid.slice(0,8)):'暂无专业分析'):slopes.length+' 处边坡'} · ${nodes.length} 个节点 · ${edges.length} 条关系</span></div>
      ${sid&&host.id!=='kgPage'?link(graphURL(sid),'独立查看 ↗'):''}</div>
      <div class="kg-bar">
        <div class="kg-layers">${Object.entries(layers).map(([k,name])=>`<label style="--ink:${colors[k]}"><input type="checkbox" data-layer="${k}" checked>${name}</label>`).join('')}</div>
        ${sid?'':`<select class="kg-relations" aria-label="关联重点"><option value="document">共享资料</option><option value="hazard">共性灾害</option><option value="method">专业方法</option><option value="high">高风险报告所用方法</option></select>`}
        <input type="search" class="kg-find" aria-label="高亮图谱关键词" placeholder="高亮节点或数值">
        <div class="kg-buttons"><button data-zoom="0.83" aria-label="缩小">−</button><button data-zoom="1.2" aria-label="放大">＋</button><button data-fit>适配居中</button></div>
      </div>
      <div class="kg-results" hidden></div>
      <div class="kg-body">
        <div class="kg-stage">
          <svg viewBox="0 0 ${W} ${H}" role="group" aria-label="有向工程关系，可拖动节点和背景">
            <defs><marker id="kgArrow" markerWidth="7" markerHeight="7" refX="6" refY="3" orient="auto"><path d="M0 0 L6 3 L0 6" fill="#66877f"/></marker></defs>
            <g class="kg-scene"></g>
          </svg>
          <div class="kg-foot"><button data-reset>返回总览</button><span class="kg-range"></span>
          <button data-prev>上一组</button><button data-next>下一组</button></div>
        </div>
        <aside class="kg-detail" aria-label="节点与关系详情"></aside>
      </div>`;
    const $=s=>host.querySelector(s), svg=$('svg'), scene=$('.kg-scene'), panel=$('.kg-detail');
    const ordered=ids=>[...new Set(ids.filter(visible))].sort((a,b)=>Number(!!matches(b))-Number(!!matches(a)));
    const neighbors=id=>adjacent.get(id).map(v=>v.id).filter(visible);
    const rank=n=>{
      if(n.role==='report')return 0;
      if(n.role==='issue')return 1;
      if(n.role==='document')return 2;
      if(pairs.has(n.id))return 2;
      if(n.kind==='body')return 3;
      if(n.kind==='section'||n.role==='receipt')return 4;
      if(n.kind==='plane'||n.role==='method')return 5;
      return n.role==='metric'?6:7;
    };
    function label(n){
      if(n.role==='slope' && !sid)return n.subtitle.includes('～')?n.subtitle:n.subtitle+' '+n.label;
      if(n.role==='metric'){
        const factors=n.details.filter(d=>d.field==='stability.factor');
        if(factors.length){
          const multi=new Set(factors.map(d=>d.mode)).size>1;
          return factors.map(d=>[multi&&d.mode,d.scenario?.replace(/^工况[一二三四五六七八九十0-9]+[：:]/,''),d.text].filter(Boolean).join(' ')).join(' / ');
        }
        return n.label+' · '+n.values.join(' / ');
      }
      return n.label;
    }
    function subtitle(n){
      if(n.role==='slope'){
        return (n.hazards.join('、')||'灾害未填')+' · '+(n.risk_label?'报告 '+n.risk_label:n.report_id?'有分析':'暂无专业分析');
      }
      if(n.role==='receipt')return n.subtitle.replace(/(-?\d+\.\d{5,})/,v=>'≈'+Number(v).toFixed(4));
      if(n.count)return (n.subtitle||roleNames[n.role])+' · 共 '+n.count+' 处';
      return n.subtitle || roleNames[n.role];
    }
    // Measure using the same font as the SVG. Full names remain in the title and detail card.
    const measure=document.createElement('canvas').getContext('2d');
    function wrap(text,size,maxLines){
      measure.font=(size===15?'600 ':'')+size+'px "Microsoft YaHei",sans-serif';
      const lines=[''];
      for(const ch of text.replace(/\s+/g,' ').match(/K\d+\+\d+|\d+(?:\.\d+)?|./gu)||[]){
        if(measure.measureText(lines.at(-1)+ch).width>NW-32){
          if(lines.length===maxLines){lines[maxLines-1]=lines.at(-1).slice(0,-1)+'…';break;}
          lines.push('');
        }
        lines[lines.length-1]+=ch;
      }
      return lines;
    }
    function nodeSVG(n,p){
      const active=n.id===selected || (selectedEdge>=0 && [edges[selectedEdge].source,edges[selectedEdge].target].includes(n.id));
      const lines=wrap(label(n),15,2);
      return `<g transform="translate(${p.x} ${p.y})" data-node="${esc(n.id)}" tabindex="0" role="button" aria-label="${esc(n.label)}"
          class="kg-node${active?' active':''}${matches(n.id)?' hit':''}" style="--ink:${colors[n.layer]}">
          <title>${esc(n.label+' · '+subtitle(n))}</title>
          <rect class="kg-box" width="${NW}" height="${NH}" rx="10"/>
          <rect x="12" y="12" width="7" height="7" rx="2" fill="currentColor"/>
          <text x="25" y="20" font-size="12">${esc(wrap(subtitle(n),12,1)[0])}</text>
          ${lines.map((line,i)=>`<text class="kg-caption" x="13" y="${lines.length===1?51:42+i*20}">${esc(line)}</text>`).join('')}
        </g>`;
    }
    const positions=new Map(), drawn=new Set();
    function place(id,col,row){
      if(!visible(id))return;
      const delta=offsets.get(id)||{x:0,y:0};
      positions.set(id,{x:14+col*293+delta.x,y:20+row*step+delta.y});
    }
    function connect(a,b){
      const refs=adjacent.get(a).filter(r=>r.id===b);
      const ref=refs.find(r=>r.edge===selectedEdge)||refs.find(r=>edges[r.edge].source===a)||refs[0];
      if(ref)drawn.add(ref.edge);
    }
    function layout(){
      positions.clear();drawn.clear();
      const center=visible(focus)?focus:null;
      const overview=!sid&&!center;
      const category=$('.kg-relations')?.value;
      const highOnly=overview&&category==='high';
      let list;
      if(center){
        const peers=neighbors(center).sort((a,b)=>rank(all.get(a))-rank(all.get(b)));
        list=ordered(peers);
        place(center,0,2);
      }else{
        list=ordered(slopes.filter(n=>!highOnly||n.risk_label==='高风险').map(n=>n.id));
      }
      if(!list.length&&!center&&!highOnly)list=ordered(nodes.map(n=>n.id));
      page=Math.min(page, Math.max(0,Math.ceil(list.length/limit)-1));
      const batch=list.slice(page*limit,(page+1)*limit);
      const start=(limit-batch.length)/2;
      batch.forEach((id,i)=>place(id,1,i+start));
      if(center)batch.forEach(id=>connect(center,id));
      else {
        const groups=new Map();
        batch.forEach((id,i)=>{
          const routes=neighbors(id).filter(k=>all.get(k).role==='route');
          const key=routes.find(k=>k.startsWith('路线:')) || routes[0];
          if(!key)return;
          if(!groups.has(key))groups.set(key,[]);
          groups.get(key).push(i);
        });
        groups.forEach((rows,id)=>{
          place(id,0,start+(rows[0]+rows.at(-1))/2);
          rows.forEach(i=>connect(id,batch[i]));
        });
      }
      // A single representative branch per row. All other links are accessible in the detail list.
      const choices=batch.map(id=>ordered(neighbors(id).filter(other=>{
        if(positions.has(other))return false;
        const n=all.get(other);
        if(overview)return n.role===(highOnly?'method':category);
        // A shared PDF must not take a metric away from its visible owning object.
        return !n.owner||n.owner===center||n.owner===id||!batch.includes(n.owner);
      })).sort((a,b)=>{
        const score=k=>{
          const n=all.get(k);
          if(matches(k))return -20;
          if(pairs.has(id)&&adjacent.get(id).some(r=>r.id===k&&edges[r.edge].label==='共同参与'))return -18;
          if(n.role==='issue' && n.label.includes('矛盾'))return -10;
          if(k===selected)return -15;
          if(overview)return -(n.count||0);
          if(n.role==='metric')return n.label==='稳定性与推力'?-3:-2;
          return rank(n);
        };
        return score(a)-score(b);
      }));
      batch.forEach((id,i)=>{
        const other=choices[i].find(k=>!positions.has(k));
        if(other){place(other,2,i+start);connect(id,other);}
      });
      if(!center)batch.forEach((id,i)=>{
        if(!choices[i].some(k=>drawnHas(id,k))){
          const neighbor=choices[i].find(k=>positions.has(k));
          if(neighbor)connect(id,neighbor);
        }
      });
      $('.kg-range').textContent=highOnly&&!list.length?'没有可显示的高风险报告':
        (center?'相邻节点':highOnly?'高风险报告':'边坡总览')+' '+(list.length?page*limit+1:0)+'–'+(page*limit+batch.length)+' / '+list.length;
      $('[data-prev]').disabled=!page;
      $('[data-next]').disabled=(page+1)*limit>=list.length;
    }
    function drawnHas(a,b){return adjacent.get(a).some(r=>r.id===b&&drawn.has(r.edge));}
    function edgeSVG(i){
      const e=edges[i],a=positions.get(e.source),b=positions.get(e.target);
      const right=a.x<b.x;
      const x1=a.x+(right?NW:0),x2=b.x+(right?0:NW),y1=a.y+NH/2,y2=b.y+NH/2;
      // Shared targets can be several rows away. Label each branch beside its own slope.
      const shared=!sid&&!focus&&all.get(e.source).role==='slope';
      const mid=shared?x1+(right?25:-25):(x1+x2)/2;
      const edgeY=shared?y1:(y1+y2)/2;
      const elbow=(mid+x2)/2;
      const path=shared?`M${x1} ${y1} H${mid} C${elbow} ${y1},${elbow} ${y2},${x2} ${y2}`:
        `M${x1} ${y1} C${mid} ${y1},${mid} ${y2},${x2} ${y2}`;
      const text=e.label, width=text.length*13+10;
      return `<g class="kg-edge${i===selectedEdge?' active':''}" data-edge="${i}" role="button" tabindex="0" aria-label="${esc(text)}">
        <title>${esc(all.get(e.source).label+' → '+text+' → '+all.get(e.target).label)}</title>
        <path d="${path}" marker-end="url(#kgArrow)"/>
        <rect x="${mid-width/2}" y="${edgeY-10}" rx="5" width="${width}" height="19"/>
        <text x="${mid}" y="${edgeY+4}" text-anchor="middle">${esc(text)}</text></g>`;
    }
    function transform(){scene.setAttribute('transform',`translate(${x} ${y}) scale(${zoom})`);}
    function paint(){
      layout();
      scene.innerHTML=[...drawn].map(edgeSVG).join('')+[...positions].map(([id,p])=>nodeSVG(all.get(id),p)).join('');
      transform();
    }

    function pages(items){
      const unique=new Map();
      for(const item of items||[])unique.set(item.source+':'+item.page,item);
      return [...unique.values()].sort((a,b)=>a.page-b.page).map(p=>`<button data-pdf-source="${esc(p.source)}" data-pdf-page="${p.page}"
        title="${esc(all.get(p.source)?.label || '')}">查看 PDF 原页 · ${p.page}</button>`).join('');
    }
    function block(d){
      const body=esc(d.text||'').replace(/\*\*([^*\n]+)\*\*/g,'<strong>$1</strong>');
      const content=`<p>${body}</p>
        ${(d.pages||[]).filter(p=>p.quote).map(p=>`<blockquote>${esc(p.quote)}</blockquote>`).join('')}
        <div class="kg-links">${pages(d.pages)}
          ${d.record?link(dossier(sid,d.record),'定位档案字段'):''}
          ${d.report_id?link(analysis(d.slope_id,d.report_id),'查看专业分析'):''}</div>`;
      return body.length>460?`<details><summary>${esc(d.title)}</summary>${content}</details>`:
        `<section><b>${esc(d.title)}</b>${content}</section>`;
    }
    const goto=(id,text)=>`<button data-focus="${esc(id)}">${esc(text)}</button>`;
    function details(){
      const e=edges[selectedEdge],n=all.get(selected);
      const item=e||n;
      if(!item){panel.innerHTML='<p>请选择节点或关系。</p>';return;}
      const slope=e?[all.get(e.source),all.get(e.target)].find(s=>s.role==='slope'):n;
      const archive=sid || slope?.slope_id;
      const report=rid || slope?.report_id;
      const links=e?`${goto(e.source,all.get(e.source).label)} → ${esc(e.label)} → ${goto(e.target,all.get(e.target).label)}`:
        `${goto(n.id,'展开相邻关系')}
        ${n.slope_id&&!sid?link(graphURL(n.id),'进入单坡图谱'):''}`;
      const refs=e?[]:adjacent.get(selected).filter(r=>visible(r.id));
      const records=item.details.length?item.details:e?all.get(e.target).details:[];
      const target=e?all.get(e.target):n;
      const pageLinks=pages(item.pages||target.pages);
      const showPages=target.role==='document'||target.pages.length<6;
      const pageSection=showPages?`<div class="kg-links">${pageLinks}</div>`:
        `<details><summary>查看 PDF 原页（${new Set(target.pages.map(p=>p.source+':'+p.page)).size} 页）</summary><div class="kg-links">${pageLinks}</div></details>`;
      const summary=target.role==='slope' || target.role==='report';
      const neighborsHTML=refs.map(r=>{
        const edge=edges[r.edge];
        return `<div class="kg-peer"><button data-edge="${r.edge}">${edge.source===selected?'→':'←'} ${esc(edge.label)}</button>
          ${goto(r.id,all.get(r.id).label)}</div>`;
      }).join('');
      panel.innerHTML=`<small>${e?'有向关系':roleNames[n.role]}</small>
        <h3>${esc(item.label)}</h3>
        <div class="kg-links">${links}</div>
        ${archive?`<div class="kg-links">${link(dossier(archive),'边坡档案')}
          ${report?link(analysis(archive,report),'查看专业分析'):'暂无专业分析'}</div>`:''}
        ${n?.subtitle&&!e?`<p>${esc(n.subtitle)}</p>`:''}
        ${refs.length?`<details class="kg-peers"><summary>全部相邻关系（${refs.length}）</summary>${neighborsHTML}</details>`:''}
        ${summary?records.map(block).join(''):''}
        ${pageSection}
        ${(item.pages||[]).filter(p=>p.quote).map(p=>`<blockquote>${esc(p.quote)}</blockquote>`).join('')}
        ${summary?'':records.map(block).join('')}`;
      panel.scrollTop=0;
    }
    function select(id,edge=-1){
      selected=id;selectedEdge=edge;paint();details();
    }
    function recenter(){
      zoom=1;x=0;y=0;offsets.clear();paint();
    }
    function center(id){
      page=0;focus=id;selectedEdge=-1;
      const highOnly=!sid&&!id&&$('.kg-relations').value==='high';
      selected=id||(highOnly?slopes.find(n=>visible(n.id)&&n.risk_label==='高风险')?.id:
        visible(root.id)?root.id:nodes.find(n=>visible(n.id))?.id);
      recenter();details();
    }
    function search(){
      term=$('.kg-find').value.trim().toLowerCase();
      const result=$('.kg-results');
      result.hidden=!term;
      const hits=nodes.filter(n=>visible(n.id)&&matches(n.id));
      result.innerHTML=term?`<span>匹配 ${hits.length} 项</span>`+hits.map(n=>goto(n.id,label(n))).join(''):'';
      page=0;paint();
    }
    function scale(factor,at={x:W/2,y:H/2}){
      const next=Math.min(3.5,Math.max(.55,zoom*factor));
      x=at.x-(at.x-x)*next/zoom;y=at.y-(at.y-y)*next/zoom;zoom=next;transform();
    }
    $('.kg-find').oninput=search;
    host.onchange=event=>{
      if(event.target.matches('.kg-relations')){center(null);return;}
      const layer=event.target.dataset.layer;
      if(!layer)return;
      if(event.target.checked)hidden.delete(layer);else hidden.add(layer);
      if(!visible(selected)||selectedEdge>=0){selected=visible(root.id)?root.id:nodes.find(n=>visible(n.id))?.id;selectedEdge=-1;}
      search();details();
    };
    host.onclick=event=>{
      const button=event.target.closest('button,[data-node],[data-edge]');
      if(!button)return;
      const d=button.dataset;
      if(d.pdfSource)showPage(d.pdfSource,d.pdfPage);
      else if(d.node)select(d.node);
      else if(d.edge!=null)select(null,Number(d.edge));
      else if(d.focus)center(d.focus);
      else if(d.zoom)scale(+d.zoom);
      else if(d.fit!=null)recenter();
      else if(d.reset!=null){
        hidden.clear();host.querySelectorAll('[data-layer]').forEach(el=>el.checked=true);
        if(!sid)$('.kg-relations').value='document';
        $('.kg-find').value='';search();center(sid);
      }else if(d.next!=null||d.prev!=null){
        page+=d.next!=null?1:-1;recenter();
        selectedEdge=-1;selected=visible(focus)?focus:positions.keys().next().value;
        paint();details();
      }
    };
    svg.onkeydown=event=>{
      if(['Enter',' '].includes(event.key)){
        event.preventDefault();
        event.target.dispatchEvent(new MouseEvent('click',{bubbles:true}));
      }
    };
    const point=e=>new DOMPoint(e.clientX,e.clientY).matrixTransform(svg.getScreenCTM().inverse());
    svg.onwheel=e=>{e.preventDefault();scale(e.deltaY<0?1.12:1/1.12,point(e));};
    svg.onpointerdown=e=>{
      if(e.button!==0)return;
      const id=e.target.closest('[data-node]')?.dataset.node;
      drag={start:point(e),id,origin:id?(offsets.get(id)||{x:0,y:0}):{x,y}};
    };
    svg.onpointermove=e=>{
      if(!drag || !(e.buttons&1))return;
      const p=point(e),dx=p.x-drag.start.x,dy=p.y-drag.start.y;
      if(!drag.moved && Math.hypot(dx,dy)<4)return;
      if(!drag.moved)svg.setPointerCapture(e.pointerId);
      drag.moved=true;
      if(drag.id){
        offsets.set(drag.id,{x:drag.origin.x+dx/zoom,y:drag.origin.y+dy/zoom});paint();
      }else{x=drag.origin.x+dx;y=drag.origin.y+dy;transform();}
    };
    svg.onpointerup=svg.onpointercancel=()=>{drag=null;};
    paint();details();
  }

  async function mount(host,id,filters) {
    const loading=document.createElement('p');
    loading.className='kg-state';loading.textContent='正在读取正式档案…';
    host.replaceChildren(loading);
    const path=id?'/api/library/slopes/'+enc(id)+'/graph':'/api/library/graph?'+filters;
    host.onclick=host.onchange=null;
    let data;
    try{
      data=await getJson(path);
      if(!loading.isConnected)return;
      if(id && id!==data.slope_id)throw Error('边坡已切换，请重新打开。');
      if(!id){
        const form=byId('kgFilters');
        for(const route of data.routes)form.elements.route.add(new Option(route,route));
        form.elements.route.value=filters.get('route')||'';
        form.elements.q.value=filters.get('q')||'';
      }
    }catch(error){
      if(!loading.isConnected)return;
      host.innerHTML=`<p role="alert">${esc(error.message)} <button type="button">重新读取</button></p>`;
      host.querySelector('button').onclick=()=>mount(host,id,filters);
      return;
    }
    draw(host,data);
  }
  window.SlopeKGGraph={mount};
  const host=byId('kgPage');
  if(host){
    const query=new URLSearchParams(location.search),id=query.get('slope_id');
    byId('kgFilters').hidden=!!id;byId('kgBack').hidden=!id;
    mount(host,id,query);
  }
})();
