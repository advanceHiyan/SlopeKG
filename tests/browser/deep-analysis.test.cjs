const {test}=require('node:test');
const assert=require('node:assert/strict');
const {join,basename}=require('node:path');
const {existsSync}=require('node:fs');
const {chromium}=require('playwright');

// Real DOM, native dialogs, file inputs and navigation. No provider or business server involved.
test('深入分析 · 原报告、跨坡、刷新、附件、停止与证据弹窗',async t=>{
  const channel=existsSync('C:/Program Files/Google/Chrome/Application/chrome.exe')?'chrome':undefined;
  const browser=await chromium.launch({channel,headless:true});
  t.after(()=>browser.close());
  const page=await browser.newPage({viewport:{width:1280,height:850}});
  page.setDefaultTimeout(6000);
  const errors=[], calls=[];
  page.on('pageerror',e=>errors.push(e.message));
  const saved={id:'old',slope_id:'one',slope_name:'鹰嘴崖',status:'complete',created:'2026-12-18',
    summary:'历史报告，混凝土 C10',notes:[],issues:[],findings:[],receipts:[],sources:{},references:{},counts:{}};
  const sessions=new Map();
  let session,seq=0;
  let reports=[saved,{...saved,id:'other',created:'2026-12-19'}];
  const pixel=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=','base64');
  await page.route('http://local.test/**',async route=>{
    const req=route.request(),url=new URL(req.url()),path=url.pathname;
    if (path.startsWith('/web/')) return route.fulfill({path:join(__dirname,'../../web',basename(path))});
    if (path==='/api/slope-library/page'||path.endsWith('/chat/page'))
      return route.fulfill({contentType:'image/png',body:pixel});
    const action=path.split('/').pop(), sid=url.searchParams.get('slope_id');
    const reply=json=>route.fulfill({json});
    if (action==='rules') return reply({rules:[],changes:[]});
    if (action==='attribute-dictionary') return reply({compiled_contract:{fields:[]}});
    if (action==='slopes') return reply({slopes:[{id:'one',name:'鹰嘴崖'},{id:'two',name:'未生成报告的工点'}]});
    if (action==='analyses') return reply({items:sid==='one'?reports:[],model:'test'});
    if (action==='analysis') return reply(reports.find(r=>r.id===url.searchParams.get('id')));
    if (!path.includes('/chat/')) return route.fulfill({status:404});
    calls.push(action);
    const b=req.method()==='POST' && action!=='upload'?req.postDataJSON():{};
    if (action==='list') return reply({items:[...sessions.values()].filter(s=>s.slope_id===sid),reports:sid==='one'?reports:[]});
    if (action==='create') {
      session={...b,id:'s'+(++seq),title:'新会话',turns:[],attachments:[],report_slots:{}};
      sessions.set(session.id,session);
    } else session=sessions.get(b.id||url.searchParams.get('id'));
    if (action==='rename') session.title=b.title;
    if (action==='reports') session.report_ids=b.report_ids;
    for (const id of session.report_ids) session.report_slots[id]??={number:Object.keys(session.report_slots).length+1,created:reports.find(r=>r.id===id).created};
    session.missing_report_ids=Object.keys(session.report_slots).filter(id=>!reports.some(r=>r.id===id));
    if (action==='upload') {
      assert.deepEqual(req.postDataBuffer(),pixel);
      session.attachments.push({label:url.searchParams.get('name'),key:'T1',temporary:true,mime:'image/png',pages:1});
    }
    if (action==='ask') {
      const sources={D1:{id:'original',url:'/source',label:'档案.pdf',pages:6}};
      session.turns.push({id:'turn'+session.turns.length,question:b.question,events:[{tool:'read_pages',label:'档案',pages:[2]}],
        answer:'C10 为普通编号。归档[D1:2]，附件[T1:1]，推力[K1]。历史计算[C2.1]。',refs:['D1:2','T1:1','K1','C2.1'],
        report_ids:[...session.report_ids],
        related:[{id:'C2.1',report_slot:2,title:'第二份报告的原参数',method:'monitor',inputs:{},refs:[],result:{value:5,unit:'mm'}}],
        receipts:[{id:'K1',method:'thrust_3334',title:'试算推力',inputs:{target_slice:1},refs:['D1:2'],result:{value:492.63,unit:'kN/m'}}],
        status:session.turns.length===1?'running':'complete',sources,progress:'正在复算'});
    }
    if (action==='stop') {assert.equal(b.turn_id,'turn1');session.turns.at(-1).status='cancelled';}
    if (action==='delete') {sessions.delete(session.id);session=null;return reply({removed:true});}
    return reply(session);
  });
  const el=s=>page.locator(s);
  await page.goto('http://local.test/web/analysis.html?slope_id=one&id=old');
  await el('#ra-report h2').first().waitFor();
  await el('#da-chat').click();
  await el('#da-upload:enabled').waitFor();
  await el('#da-file').setInputFiles({name:'新照片.png',buffer:pixel,mimeType:'image/png'});
  await el('#da-side [data-original=T1]').waitFor();
  assert.deepEqual(session.report_ids,['old']);
  await el('#da-refs').click();
  assert.ok(await el('#da-checks [value=old]').isChecked());
  await el('#da-checks [value=other]').check();
  await el('#da-done').click();
  assert.deepEqual(session.report_ids,['old','other']);
  page.once('dialog',d=>d.accept('桩位对照 <C10>'));
  await el('#da-rename').click();
  await el('#da-history').getByText('桩位对照 <C10>').waitFor();
  assert.match(await el('#da-history').innerText(),/2 份报告/);
  await el('#da-question').fill('看照片');await el('#da-send').click();
  await el('.da-answer [data-cite=K1]').click();
  assert.match(await el('#ra-evidence').innerText(),/492.63/);
  await el('#ra-evidence [data-original=D1]').click();
  assert.match(await el('#ra-page strong').innerText(),/2 \/ 6/);
  await el('#ra-page [data-page-step="1"]').click();
  assert.match(await el('#ra-page strong').innerText(),/3 \/ 6/);
  await page.keyboard.press('Escape');await page.keyboard.press('Escape');
  assert.match(await el('.da-answer').innerText(),/C10 为普通编号/);
  assert.equal(await el('[data-cite=C10]').count(),0);
  await el('.da-answer [data-cite="C2.1"]').click();
  assert.match(await el('#ra-evidence').innerText(),/第二份报告的原参数/);
  await page.keyboard.press('Escape');
  await el('.da-answer [data-original=T1]').click();
  assert.match(await el('#ra-page strong').innerText(),/临时附件/);
  await page.keyboard.press('Escape');
  await el('#da-new').click();
  await el('#da-history [data-session=s2]').waitFor();
  assert.deepEqual(session.report_ids,[]);
  assert.equal(await el('#da-history button').count(),2);
  await el('#da-refs').click();
  await el('#da-checks [value=other]').check();
  await el('#da-none').click();await el('#da-done').click();
  assert.deepEqual(session.report_ids,[]);
  await el('#da-history [data-session=s1]').click();
  await el('.da-answer').waitFor();
  reports=reports.filter(r=>r.id!=='old');
  await page.reload();await el('.da-answer').waitFor();
  assert.match(await el('#da-missing').innerText(),/原报告已删除/);
  assert.match(await el('#da-history').innerText(),/桩位对照/);
  await el('.da-turn summary').click();
  assert.match(await el('.da-turn ol').innerText(),/第 2 页/);
  await el('#da-question').fill('再问一次');await el('#da-send').click();
  await el('#da-stop').click();await el('.da-answer .da-alert').waitFor();
  await el('#da-question').fill('删除原报告后继续');await el('#da-send').click();
  await el('.da-turn').nth(2).waitFor();
  assert.equal(session.turns[2].status,'complete');
  await el('#ra-slope').selectOption('two');
  await el('.da-welcome').waitFor();
  assert.match(await el('#da-side').innerText(),/仅基于档案/);
  assert.equal(await el('#da-history button').count(),0);
  assert.equal(await el('#da-side [data-original=T1]').count(),0);
  for (const width of [1440,1280,1024,768,390]) {
    await page.setViewportSize({width,height:820});
    await page.waitForFunction(w=>document.querySelector('#da-left').hidden===(w<850)
      && document.querySelector('#da-side').hidden===(w<1150),width);
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    assert.ok((await el('.da-main').boundingBox()).width>=Math.min(width-45,550));
    const feed=await el('#da-feed').boundingBox(), form=await el('#da-form').boundingBox();
    assert.ok(feed.height>180 && form.y>=feed.y+feed.height && form.x+form.width<=width);
  }
  await el('#da-toggle-right').click();await el('#da-side').waitFor();
  await el('#da-toggle-left').click();await el('#da-left').waitFor();
  assert.ok(await el('#da-side').isHidden());
  await el('#ra-slope').selectOption('one');await el('.da-turn').first().waitFor();
  page.once('dialog',d=>d.accept());
  await el('#da-delete').click();await el('.da-welcome').waitFor();
  assert.equal(sessions.has('s1'),false);
  assert.equal(sessions.size,1);
  assert.equal(calls.filter(a=>a==='ask').length,3);
  assert.deepEqual(errors,[]);
});
