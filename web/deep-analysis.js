// Conversations are scoped to a slope and its optional reference reports.
'use strict';
window.SlopeDiscussion = function({markdown,cite,original,when,label}) {
  const $=id=>document.getElementById('da-'+id);
  const {requestJson,escapeHtml:esc}=window.SlopeKGApi;
  const root=document.getElementById('da'), feed=$('feed'), side=$('materials');
  const prefix='/api/professional/chat/';
  const question=$('question'), historyList=$('history');
  const params=() => new URL(location.href);
  const api=(action,body)=>requestJson(prefix+action,body?{method:'POST',body,timeoutMs:30000}:{});
  let sid='', report, session, items=[], timer, epoch=0, pending=false, loaded=false;
  let visible=location.hash==='#deep', restoring=params().searchParams.get('conversation');
  let views=[], reports=[], selected=[], missing=[];
  const initialReport=params().searchParams.get('id');
  let firstAttach=true;
  const model=()=>document.getElementById('ra-model').textContent;
  const active=()=>session?.turns.at(-1)?.status==='running';
  const identity=()=>({slope_id:sid,id:session?.id});
  const query=obj=>new URLSearchParams(obj).toString();

  function address() {
    const url=params();
    url.hash=visible?'deep':'';
    if (visible && session) url.searchParams.set('conversation',session.id);
    else url.searchParams.delete('conversation');
    history.replaceState(null,'',url);
  }
  function controls() {
    const running=active();
    const blocked=!sid || !loaded || pending;
    $('send').hidden=!!running;
    $('stop').hidden=!running;
    $('stop').disabled=!!pending;
    $('send').disabled=blocked || !question.value.trim() || running;
    $('upload').disabled=blocked || running;
    $('delete').disabled=blocked || running || !session;
    $('rename').disabled=blocked || running || !session;
    $('new').disabled=blocked;
    $('refs').disabled=blocked || running;
    for (const el of historyList.querySelectorAll('button')) el.disabled=blocked;
    for (const el of $('options').querySelectorAll('button,input')) el.disabled=blocked || running;
    question.disabled=blocked;
    $('hint').textContent=model()+' · 按量计费 · Ctrl + Enter 发送';
  }
  function selectMode(chat) {
    const entering=chat && !visible;
    visible=chat;
    picker(false);
    root.hidden=!visible;
    document.body.classList.toggle('deep-open',visible);
    document.getElementById('ra-work').hidden=visible;
    document.getElementById('ra-new').hidden=visible;
    $('chat').setAttribute('aria-pressed',String(visible));
    $('report').setAttribute('aria-pressed',String(!visible));
    if (entering && sid && !pending) {
      const reuse=session && (!report || selected.includes(report.id));
      load(reuse?session.id:null, reuse?'':report?.id);
    }
    if (!visible) clearTimeout(timer);
    else if (active()) follow();
    if (sid) address();
  }
  function detach() {
    epoch++;
    clearTimeout(timer);
    session=report=null;
    sid='';
    views=[]; items=[]; reports=[]; selected=[]; missing=[];
    $('missing').hidden=true;
    picker(false);$('checks').replaceChildren();
    $('refs').textContent='参考报告';
    pending=loaded=false;
    question.value='';
    feed.replaceChildren();side.replaceChildren();
    $('message').textContent='';
    historyList.replaceChildren();
    controls();
  }
  function attach(id,task) {
    if (sid===id && task?.id===report?.id) return;
    detach();
    sid=id;
    report=task;
    if (visible) {
      const url=params().searchParams;
      const resume=restoring || (url.get('slope_id')===sid ? url.get('conversation') : null);
      load(resume,firstAttach && initialReport===task?.id ? task?.id : '');
    }
    restoring=null; firstAttach=false;
    controls();
  }
  function message(s) { $('message').textContent=s; }
  function choices() {
    historyList.innerHTML=items.map(t=>{
      const ids=t.report_ids||[];
      const n=ids.filter(id=>reports.some(r=>r.id===id)).length;
      const text=(n?n+' 份报告':'仅基于档案')+(n<ids.length?' · 原报告已删除':'');
      const stamp=when(t.updated).split(' ')[0];
      return `<button type="button" data-session="${esc(t.id)}" aria-current="${t.id===session?.id}"
        title="${esc(t.title)}"><b>${esc(t.title)}</b><span>${t.status==='running'?'回答中 · ':''}${text}</span>
        <time>${esc(stamp)}</time></button>`;
    }).join('')||'<p>暂无历史会话</p>';
  }
  function picker(open) {
    $('options').hidden=!open;
    $('refs').setAttribute('aria-expanded',String(open));
  }
  function reportLabel(id) {
    const r=reports.find(r=>r.id===id);
    if (r) return label(r);
    const slot=session?.report_slots?.[id];
    return [when(slot?.created),'原报告已删除'].filter(Boolean).join(' · ');
  }
  function referenceList() {
    const ids=[...reports.map(r=>r.id),...selected.filter(id=>!reports.some(r=>r.id===id))];
    const count=selected.filter(id=>!missing.includes(id)).length;
    $('refs').textContent='参考报告 · '+(count?count+' 份':'未选择');
    const scroll=$('checks').scrollTop;
    $('checks').innerHTML=ids.map(id=>`<label><input type="checkbox" value="${esc(id)}"
      ${selected.includes(id)?'checked':''}><span>${esc(reportLabel(id))}</span></label>`).join('')||
      '<p>本坡暂无报告，可直接查阅档案与原件。</p>';
    $('checks').scrollTop=scroll;
    const gone=selected.filter(id=>missing.includes(id));
    $('missing').hidden=!gone.length;
    $('missing').textContent=gone.length?'原报告已删除 · '+gone.map(id=>when(session.report_slots?.[id]?.created)||'未注明时间').join('、')+
      '。历史问答仍保留，可继续查阅档案及其他资料。':'';
  }
  function accept(data) {
    if (data.slope_id!==sid) throw Error('会话所属边坡与当前选择不符。');
    const fresh=session?.id!==data.id;
    const completed=active() && data.turns.at(-1)?.status==='complete';
    session=data;
    selected=data.report_ids||[];
    missing=data.missing_report_ids||[];
    reports=reports.filter(r=>!missing.includes(r.id));
    const info={id:data.id,title:data.title||data.turns[0]?.question||'新会话',updated:data.updated,
      report_ids:selected,status:data.turns.at(-1)?.status};
    items=[info,...items.filter(t=>t.id!==data.id)].sort((a,b)=>String(b.updated).localeCompare(String(a.updated)));
    choices(); address(); render(fresh,completed); follow();
  }
  async function load(id,preselect='') {
    const token=++epoch;
    clearTimeout(timer);
    picker(false);
    loaded=false; controls();
    message('正在读取会话…');
    try {
      const list=await api('list?'+query({slope_id:sid}));
      if (epoch!==token) return;
      if (!Array.isArray(list.reports)) throw Error('主站尚未加载新版会话管理，请先重载服务。');
      items=list.items;
      reports=list.reports;
      const target=items.find(t=>t.id===id)||(!preselect && !id ? items[0] : null);
      if (target) {
        const data=await api('get?'+query({slope_id:sid,id:target.id}));
        if (epoch!==token) return;
        accept(data);
      } else {
        session=null; missing=[];
        selected=reports.some(r=>r.id===preselect)?[preselect]:[];
        choices(); address(); render(true);
      }
      loaded=true; message(id && !target?'未找到本坡的这条会话，可选择其他会话或重新提问。':'');
    } catch(e) { if (epoch===token) message(e.message+' 请点击上方刷新。'); }
    finally { if (epoch===token) controls(); }
  }
  function follow() {
    clearTimeout(timer);
    if (!visible || !active()) return;
    const token=epoch;
    timer=setTimeout(async()=>{
      try {
        const data=await api('get?'+query(identity()));
        if (token===epoch) {
          message('');
          if (data.updated && data.updated===session?.updated && data.turns.at(-1)?.status==='running') follow();
          else accept(data);
        }
      } catch(e) {
        if (token===epoch) {message('连接中断，正在重连…');follow();}
      }
    },1000);
  }
  async function action(work) {
    if (pending || !sid || !loaded) return;
    const token=++epoch;
    clearTimeout(timer);
    pending=true; controls(); message('');
    try {
      const ok=()=>token===epoch;
      const ensure=async()=>{
        if (!session) {
          const data=await api('create',{slope_id:sid,report_ids:selected});
          if (!ok()) return false;
          accept(data);
        }
        return ok();
      };
      await work(ensure,ok);
    } catch(e) { if (epoch===token) message(e.message); }
    finally { if (epoch===token) {pending=false;controls();follow();} }
  }

  function eventText(event) {
    if (!event) return '';
    if (event.tool==='read_pages') return '查阅 '+(event.document?.startsWith('T')?'临时附件 · ':'')+
      event.label+' · 第 '+(event.pages||[]).join('、')+' 页'+(event.box?' · 局部放大':'');
    if (event.tool==='read_material') return '调阅 '+(event.labels||[]).join('、');
    return '复算 '+(event.label||event.method||'参数');
  }
  function turnCard(t,i,opened) {
    const running=t.status==='running';
    const events=t.events||[];
    const state=t.current?eventText(t.current):t.progress;
    const process=events.length?`<details data-process="${i}" ${opened.has(i)?'open':''}>
      <summary>查证过程 · ${events.length} 步</summary>
      <ol>${events.map(e=>`<li>${esc(eventText(e))}${e.error?' · '+esc(e.error):''}</li>`).join('')}</ol></details>`:'';
    const answer=running?`<div class="da-wait" role="status">${esc(state)}</div>`:
      t.status==='complete'?markdown(t.answer,t.refs,views[i]):
        `<p class="da-alert">${esc(t.error || '已停止回答。可继续提问。')}</p>`;
    return `<section class="da-turn" data-turn="${i}">
      <p class="da-user">${esc(t.question)}</p>
      <div class="da-byline"><b>深入分析</b> ${esc(t.model)} · ${esc(when(t.created))}${t.elapsed!=null?' · '+t.elapsed+' 秒':''}</div>
      ${t.report_ids?.some(k=>missing.includes(k))?'<small class="da-alert">本轮引用的原报告已删除，以下为当时记录。</small>':''}
      ${process}<div class="da-answer">${answer}</div>
    </section>`;
  }
  function render(fresh=false,completed=false) {
    const bottom=fresh || feed.scrollHeight-feed.scrollTop-feed.clientHeight<84;
    const opened=new Set([...feed.querySelectorAll('details[open]')].map(el=>Number(el.dataset.process)));
    const scrolls=Array.from(feed.querySelectorAll('details ol'),el=>el.scrollTop);
    const turns=session?.turns||[], files=session?.attachments||[];
    const sources=Object.fromEntries(files.map(f=>{
      const args=query({...identity(),key:f.key});
      return [f.key,{...f,url:prefix+'file?'+args,preview:prefix+'page?'+args}];
    }));
    views=turns.map(t=>({chat:true,sources:{...t.sources,...sources},references:t.references||{},
                         receipts:[...t.receipts||[],...t.related||[]]}));
    views.push({chat:true,sources,receipts:[],references:{}});
    referenceList();
    const count=selected.filter(id=>!missing.includes(id)).length;
    const welcome=count>1?'想对比这些报告的哪些结论？':count?'想核对这份报告的哪一处？':'想了解这处边坡的什么情况？';
    feed.innerHTML=turns.length?turns.map((t,i)=>turnCard(t,i,opened)).join(''):
      `<div class="da-welcome"><svg viewBox="0 0 100 64" width="96" fill="none" stroke="currentColor" stroke-linejoin="round" aria-hidden="true">
      <path d="M4 50 32 22 45 35 66 9 96 50Z" fill="var(--accent-soft)" stroke-width="2.4"/>
      <path d="m15 50 17-17 13 12 22-25 20 30M27 50l6-6 6 6m14 0 14-16 12 16" stroke-width="1.6"/>
      <circle cx="27" cy="10" r="5" fill="var(--sun)" stroke="none"/><path d="M4 57h92" stroke-width="2"/></svg>
      <h2>${welcome}</h2><p>查原页、比对条文，或换一组参数重新计算。</p></div>`;
    if (!fresh) feed.querySelectorAll('details ol').forEach((el,i)=>{el.scrollTop=scrolls[i]||0;});
    if (bottom && turns.length) {
      const last=feed.lastElementChild;
      // Start at the question for a long answer, keeping the latest progress visible while waiting.
      if (completed || (fresh && !active())) feed.scrollTop+=last.getBoundingClientRect().top-feed.getBoundingClientRect().top-12;
      else feed.scrollTop=feed.scrollHeight;
    }
    const chips=files.map(f=>original(f.key,1,null,views.at(-1))).join('');
    const groups=turns.map((t,i)=>{
      const receipts=(t.receipts||[]).map(r=>cite(r.id,views[i]));
      const refs=(t.refs||[]).filter(k=>!t.receipts?.some(r=>r.id===k)).map(k=>cite(k,views[i]));
      return receipts.length+refs.length?`<div data-turn="${i}"><small>第 ${i+1} 轮</small><div class="ra-refs">${receipts.join('')}${refs.join('')}</div></div>`:'';
    }).reverse().join('');
    side.innerHTML=`
      <strong>${esc(document.getElementById('ra-slope').selectedOptions[0]?.textContent)}</strong>
      <p>当前档案 · 归档原件 · 规则原文</p>
      ${selected.map(id=>`<p class="da-selected">${session?.report_slots?.[id]?'报告 '+session.report_slots[id].number+' · ':''}${esc(reportLabel(id))}</p>`).join('')||'<p>仅基于档案</p>'}
      <section data-turn="${turns.length}"><h3>临时附件 <small>${files.length}</small></h3>${chips}
        <p>PDF 或图片，每份不超过 40 MB。仅本会话可用，删除会话时一并清除。</p></section>
      <section><h3>引用与复算</h3>${groups||'<p>回答后，可在这里打开原页和计算过程。</p>'}</section>`;
    controls();
  }

  $('chat').onclick=()=>selectMode(true);
  $('report').onclick=()=>selectMode(false);
  $('new').onclick=()=>action(async(_,ok)=>{
    const data=await api('create',{slope_id:sid,report_ids:session?[]:selected});
    if (!ok()) return;
    question.value='';picker(false);accept(data);
    if (innerWidth<850) collapse('left',true);
    historyList.scrollTop=0;
  });
  historyList.onclick=e=>{
    const button=e.target.closest('[data-session]');
    if (!button || button.disabled) return;
    question.value='';
    if (innerWidth<850) collapse('left',true);
    load(button.dataset.session);
  };
  $('rename').onclick=()=>{
    if (!session) return;
    const title=prompt('会话名称',session.title||session.turns[0]?.question||'新会话');
    if (title===null) return;
    if (!title.trim()) return message('会话名称不能为空。');
    action(async(_,ok)=>{
      const data=await api('rename',{...identity(),title:title.trim()});
      if (ok()) accept(data);
    });
  };
  function choose(ids) {
    if (!session) {
      selected=ids;
      render();
      return;
    }
    action(async(_,ok)=>{
      const data=await api('reports',{...identity(),report_ids:ids});
      if (ok()) accept(data);
    }).finally(()=>{if (sid && loaded) referenceList();});
  }
  $('refs').onclick=()=>picker($('options').hidden);
  $('none').onclick=()=>choose([]);
  $('checks').onchange=()=>choose(Array.from($('checks').querySelectorAll('input:checked'),el=>el.value));
  $('done').onclick=()=>picker(false);
  document.addEventListener('click',e=>{if (!e.target.closest('.da-picker')) picker(false);});
  document.addEventListener('keydown',e=>{if (e.key==='Escape') picker(false);});
  function collapse(which,hide) {
    const pane=$(which==='left'?'left':'side');
    pane.hidden=hide;
    root.classList.toggle('without-'+which,hide);
    $('toggle-'+which).setAttribute('aria-expanded',String(!hide));
  }
  const layout=()=>innerWidth<850?1:innerWidth<1150?2:3;
  let columns;
  function arrange() {
    if (columns===layout()) return;
    columns=layout();
    collapse('left',columns===1);
    collapse('right',columns!==3);
  }
  for (const which of ['left','right']) {
    $('hide-'+which).onclick=()=>collapse(which,true);
    $('toggle-'+which).onclick=()=>{
      const opening=root.classList.contains('without-'+which);
      if (opening && columns<3) collapse(which==='left'?'right':'left',true);
      collapse(which,!opening);
    };
  }
  window.addEventListener('resize',arrange);
  arrange();
  $('delete').onclick=()=>{
    if (!session || !confirm(`删除本会话的 ${session.turns.length} 轮问答、计算记录和 ${session.attachments.length} 份临时附件？\n档案、原件和专业报告均保留。删除后无法恢复。`)) return;
    action(async(_,ok)=>{
      await api('delete',identity());
      if (ok()) {pending=false; session=null; question.value=''; await load();}
    });
  };
  $('upload').onclick=()=>$('file').click();
  $('file').onchange=()=>{
    const file=$('file').files[0]; $('file').value='';
    if (!file) return;
    if (!file.size || file.size>40*1024*1024) return message('请选择非空文件，单份不超过 40 MB。');
    action(async(ensure,ok)=>{
      if (!await ensure()) return;
      message('正在上传 '+file.name+'…');
      const response=await fetch(prefix+'upload?'+query({...identity(),name:file.name}),{method:'POST',body:file});
      const data=await response.json();
      if (!response.ok) throw Error(data.error||'上传失败');
      if (ok()) {accept(data);message('已加入本会话 · '+file.name);}
    });
  };
  $('form').onsubmit=e=>{
    e.preventDefault();
    const text=question.value.trim();
    if (!text || active()) return;
    action(async(ensure,ok)=>{
      if (!await ensure()) return;
      const data=await api('ask',{...identity(),question:text});
      if (ok()) {question.value='';accept(data);feed.scrollTop=feed.scrollHeight;}
    });
  };
  $('stop').onclick=()=>action(async(_,ok)=>{
    const data=await api('stop',{...identity(),turn_id:session.turns.at(-1).id});
    if (ok()) accept(data);
  });
  question.oninput=controls;
  question.onkeydown=e=>{
    if ((e.ctrlKey || e.metaKey) && e.key==='Enter' && !e.isComposing && !active()) $('form').requestSubmit();
  };
  selectMode(visible); controls();
  return {attach,detach,view:el=>views[el.closest('[data-turn]')?.dataset.turn]};
};
