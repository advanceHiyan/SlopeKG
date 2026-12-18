const assert=require('node:assert/strict');
const {readFile}=require('node:fs/promises');
const path=require('node:path');
const {before,after,test}=require('node:test');
const {chromium}=require('playwright');

let browser;
before(async()=>{browser=await chromium.launch({headless:true,channel:process.platform==='win32'?'msedge':undefined});});
after(async()=>{await browser?.close();});

async function fixture(t,viewport,{figures=[],review}={}) {
  const page=await browser.newPage({viewport});
  const errors=[],writes=[];
  page.on('pageerror',e=>errors.push(e.message));
  t.after(async()=>{await page.close();assert.deepEqual(errors,[]);});
  const archive={id:'s1',name:'工程边坡一',identity_status:'confirmed'};
  const identity={name:archive.name,revision:1,slope_id:'s1',attributes:{route_code:'G209',side:'右侧'},history:[]};
  const document={id:'d',name:'勘察报告.pdf',source_hash:'abc',slopes:[archive],route:'agent',run_id:'t',
    slope_groups:[{id:'g',label:'工点甲',slope_id:'s1',member_ids:['g']}],adopted_fields:1};
  const sources=[{id:'g',snapshot:{id:'d',document:document.name,pdf_url:'/api/slope-library/source?source=abc',figures,
    object:{facts:[{raw:{field:'坡高',value:'最大约28',unit:'m'},evidence:[{physical_page:5,image_url:'/api/slope-library/page?source=abc&page=5'}]}]}}}];
  const row={field_code:'height',raw_value:'最大约28',unit:'m',record_id:'h1',revision:1,status:'adopted',
    source:{kind:'manual',basis:'调查记录'},changes:[]};
  await page.route('**/*',async route=>{
    const request=route.request(),url=new URL(request.url()),query=url.searchParams;
    if(request.method()==='POST')writes.push(request.postDataJSON());
    if(url.pathname.startsWith('/web/')) {
      const filename=path.basename(url.pathname);
      try {
        return await route.fulfill({body:await readFile(path.join(__dirname,'../../web',filename)),
          contentType:filename.endsWith('js')?'text/javascript':filename.endsWith('css')?'text/css':'text/html; charset=utf-8'});
      } catch {return route.fulfill({status:404});}
    }
    if(url.pathname==='/api/slope-library/form' && review) return route.fulfill({json:review});
    if(url.pathname==='/api/slope-library') {
      const json=query.get('slope_id')?{slope:archive,identity,sources}:query.get('snapshot_id')?{document,sources}:{slopes:[archive],snapshots:[document]};
      return route.fulfill({json});
    }
    if(url.pathname==='/api/attribute-dictionary') return route.fulfill({json:{compiled_contract:{fields:[
      {code:'height',label:'坡高',unit:'m',data_type:'number',description:'整坡高度'},
      {code:'length',label:'坡长',unit:'m',data_type:'number',description:'沿线长度'}
    ]}}});
    if(url.pathname==='/api/slope-library/attributes') {
      if(request.method()==='POST') {
        const entry=writes.at(-1);
        row.changes=[{actor:entry.actor,reason:entry.reason,unit:'m',changes:{raw_value:{before:row.raw_value,after:entry.raw_value}}}];
        row.raw_value=entry.raw_value;row.source=entry.source;row.revision++;
      }
      return route.fulfill({json:{version:'v'+row.revision,slope_id:'s1',records:[row],adopted_records:[row],sources:[]}});
    }
    return route.fulfill({json:{}});
  });
  return {page,writes};
}

test('figure catalog and review disclosure trees indent at each level and retain keyboard behavior',async t=>{
  const review={version:'v1',documents:[{id:'d',name:'勘察报告.pdf'}],errors:[],groups:[{
    id:'g',name:'工点甲',slope_id:'s1',slope_name:'工程边坡一',gaps:[],source_count:1,
    subject_matches:[{id:'m1',name:'主控裂隙 L1',choices:[{id:'c',label:'后壁裂隙 L1'}]}],
    rows:[{id:'r',field_code:'height',state:'new',label:'坡高',value:'28 m',description:'实测高度'}]
  }]};
  const figures=[{kind:'embedded_visual_unclassified',page:5,image_url:'/api/slope-library/page?source=abc&page=5'}];
  const {page,writes}=await fixture(t,{width:1440,height:900},{figures,review});
  page.setDefaultTimeout(5000);
  await page.goto('http://slope.test/web/slope-library.html?snapshot_id=d');
  const catalog=page.locator('[data-figure-catalog]>summary');
  const other=page.locator('[data-embedded-figures]>summary');
  const left=async loc=>(await loc.boundingBox()).x;
  await catalog.press('Enter');
  assert.ok(await left(other)>await left(catalog));
  await other.press('Space');
  assert.ok(await left(page.locator('[data-embedded-figures] a').first())>await left(other));
  await catalog.press('Enter');
  assert.equal(await other.isVisible(),false);
  assert.equal(writes.length,0);

  await page.goto('http://slope.test/web/slope-review.html?snapshot_id=d');
  const top=page.locator('.group-body>summary'), mid=page.locator('.local-match>summary');
  const leaf=page.locator('.local-match .resolve>summary');
  await mid.press('Enter');
  await leaf.press('Space');
  const desktopStep=await left(mid)-await left(top);
  for (const width of [1440,390,320]) {
    await page.setViewportSize({width,height:860});
    const indent=await left(mid)-await left(top);
    assert.ok(indent>0 && (width>640 || indent<desktopStep));
    assert.ok(await left(leaf)>await left(mid));
    assert.ok(await left(page.locator('[data-local]'))>await left(leaf));
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
    assert.equal(await page.locator('.review-help summary').evaluate(el=>getComputedStyle(el,'::before').content),'none');
  }
  assert.deepEqual(writes.map(x=>x.operation),['preview']);
});

test('desktop archive opens a direct correction, preserves the typed value and exposes its log',async t=>{
  const {page,writes}=await fixture(t,{width:1440,height:960});
  await page.goto('http://slope.test/web/slope-library.html?slope_id=s1#attributes');
  await page.locator('[data-edit-record=h1]').click();
  await page.locator('[name=raw_value]').fill('最大约28.600');
  await page.locator('[name=actor]').fill('甲');
  await page.locator('[name=reason]').fill('现场复测');
  await page.locator('[data-attribute-form] [type=submit]').click();
  await page.locator('.attribute-log summary').click();
  assert.match(await page.locator('.attribute-log').innerText(),/最大约28 m → 最大约28.600 m/);
  assert.equal(writes.length,1);
  assert.deepEqual(writes[0].source,{kind:'manual',basis:'现场复测'});
  await page.reload();
  await page.locator('[data-view-mode=blank]').click();
  assert.equal(await page.locator('[data-fill-field=length]').count(),1);
  assert.equal(await page.locator('[data-field=height]').count(),0);
});

test('a mobile source deep link stays read-only until the user enters the shared review page',async t=>{
  const {page,writes}=await fixture(t,{width:390,height:844});
  await page.goto('http://slope.test/web/slope-library.html?snapshot_id=d');
  const href=await page.locator('[data-review]').getAttribute('href');
  const next=new URL(href,page.url());
  assert.equal(next.pathname,'/web/slope-review.html');
  assert.equal(next.searchParams.get('snapshot_id'),'d');
  assert.ok(await page.locator('[data-pdf]').isVisible());
  assert.match(await page.locator('.source-values').innerText(),/坡高[\s\S]*最大约28 m[\s\S]*原页 5/);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await page.locator('[data-dossier]').click();
  await page.locator('[data-supplement]').waitFor();
  assert.equal(new URL(page.url()).searchParams.get('slope_id'),'s1');
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  assert.equal(writes.length,0);
});

test('withdrawing requires an explicit choice, reason and a fresh review token',async t=>{
  const {page,writes}=await fixture(t,{width:390,height:844});
  page.setDefaultTimeout(5000);
  await page.goto('http://slope.test/web/slope-library.html?slope_id=s1');
  const box=page.locator('#archiveCorrection');
  await box.locator('summary').click();
  await box.locator('[name=operation]').selectOption('withdraw');
  await box.locator('[name=entry]').selectOption('0');
  assert.match(await box.locator('[data-impact]').innerText(),/最大约28/);
  await box.locator('[name=actor]').fill('乙');
  await box.locator('[name=reason]').fill('原件归属已核实有误');
  await box.locator('[type=submit]').click();
  assert.equal(writes.length,0);
  await box.locator('[name=accepted]').check();
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await box.locator('[type=submit]').click();
  await page.locator('#message').filter({hasText:'已保存更正'}).waitFor();
  assert.deepEqual(writes,[{operation:'withdraw',slope_id:'s1',version:'v1',record_id:'h1',record_revision:1,
    actor:'乙',reason:'原件归属已核实有误',confirmed:true}]);
});
