const assert = require('node:assert/strict');
const {readFile} = require('node:fs/promises');
const path = require('node:path');
const {before,after,test} = require('node:test');
const {chromium} = require('playwright');
let browser;
before(async()=>{browser=await chromium.launch({headless:true,channel:process.platform==='win32'?'msedge':undefined});});
after(async()=>{await browser?.close();});

async function workbench(t, name='risk', options={}) {
  const page=await browser.newPage({viewport:{width:1440,height:1000}});
  const state={...options}, requests=[], errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  t.after(async()=>{await page.close();assert.deepEqual(errors,[]);});
  const row={slope_id:'old-graph-id',slope_label:'G111 历史边坡',business_id:'K1',screening_priority_code:'P3',
    screening_priority:'常规复核',confidence:'待核',basis:[],critical_data_gaps:[],limitations:[]};
  const identity={slope_id:'current',name:'G111 当前档案',revision:1,attributes:{route_code:'G111'},history:[]};
  const slope={id:identity.slope_id,name:identity.name,identity};
  await page.route('**/*',async route=>{
    const req=route.request(),{pathname,searchParams}=new URL(req.url());
    if(pathname.startsWith('/api/manual/') || (pathname.startsWith('/api/') && req.method()!=='GET')){
      requests.push({method:req.method(),path:pathname});
      return route.fulfill({status:410,json:{error:'此入口不再使用'}});
    }
    if(pathname==='/api/slope-library/attributes' && state.failRead){
      return route.fulfill({status:503,json:{error:'档案暂不可读'}});
    }
    const payloads={
      '/api/status':{}, '/api/risk/screening':{summary:{priority_counts:{P3:1}},assessments:[row],boundary:{}},
      '/api/risk/evaluation':{}, '/api/standard-assessment/targets':{targets:[]},
      '/api/rules/library':{rules:[],documents:[],stats:{},publication_status:'candidate_not_approved'},
      '/api/rules/entries':{entries:[],stats:{}}, '/api/slope-assessment/methods':{methods:[]},
      '/api/slope-library':searchParams.has('slope_id')?{slope,identity,sources:[]}:{slopes:[slope],snapshots:[]},
      '/api/attribute-dictionary':{compiled_contract:{fields:[{code:'slope_height_m',label:'坡高',unit:'m',data_type:'number'}]}},
      '/api/slope-library/attributes':{slope_id:slope.id,version:'one',records:[],adopted_records:[],sources:[]}
    };
    if(payloads[pathname])return route.fulfill({json:payloads[pathname]});

    if(pathname.startsWith('/web/')) {
      const file=path.basename(pathname);
      return route.fulfill({contentType:file.endsWith('.js')?'text/javascript':file.endsWith('.css')?'text/css':'text/html',
        body:await readFile(path.join(__dirname,'../../web',file))});
    }
    return route.fulfill({status:404,json:{error:'not found'}});
  });
  await page.goto(`http://slopekg.test/web/${name}.html`);
  if(name==='risk') await page.locator('.legacy-screening > summary').click();
  await page.locator(name==='risk'?'#riskDetail h2':'#archive > summary').waitFor();
  return {page,state,requests};
}

test('historical risk screening stays read-only and leads to the current archive without reusing graph IDs',async t=>{
  const {page,requests}=await workbench(t);
  const history=page.locator('.legacy-screening');
  assert.match(await history.textContent(),/历史图谱，仅供查阅/);
  assert.equal(await history.locator('.manual-edit-toggle,.manual-slope-form').count(),0);
  const link=history.getByRole('link',{name:'边坡资料库'});
  assert.equal(await link.getAttribute('href'),'./slope-library.html');
  await link.click();
  await page.locator('#attributes [data-fill-field="slope_height_m"]').click();
  assert.equal(new URL(page.url()).searchParams.get('slope_id'),'current');
  assert.equal(await page.locator('[data-attribute-form]').count(),1);
  assert.deepEqual(requests,[]);
});

test('unreadable current archive exposes retry without an empty overwrite form or an old editor',async t=>{
  const {page,state,requests}=await workbench(t,'risk',{failRead:true});
  await page.locator('.legacy-screening').getByRole('link',{name:'边坡资料库'}).click();
  await page.getByText('档案暂不可读').waitFor();
  assert.equal(await page.locator('.manual-slope-form,[data-attribute-form],[data-fill-field]').count(),0);
  state.failRead=false;
  await page.locator('[data-reload-attributes]').click();
  await page.locator('#attributes [data-fill-field="slope_height_m"]').waitFor();
  assert.equal(await page.locator('[data-attribute-form]').count(),0);
  assert.deepEqual(requests,[]);
});

test('archived manual rules remain readable without edit or delete actions',async t=>{
  const {page,requests}=await workbench(t,'rules');
  await page.route('**/api/rules/library', route=>route.fulfill({json:{
    rules:[{id:'old',title:'现场核对',extraction_method:'manual_input',approval_status:'draft'}],
    documents:[],stats:{},publication_status:'candidate_not_approved'
  }}));
  await page.reload();
  await page.getByText('查看历史候选规则').click();
  await page.locator('#ruleDetail').getByRole('heading',{name:'现场核对'}).waitFor();
  assert.equal(await page.locator('#manualRuleForm, .delete-manual-rule').count(),0);
  assert.deepEqual(requests,[]);
});

test('read-only screening and the current archive entry fit mobile screens',async t=>{
  const {page}=await workbench(t);
  const link=page.locator('.legacy-screening').getByRole('link',{name:'边坡资料库'});
  await link.waitFor();
  if(process.env.SLOPEKG_MANUAL_SCREENSHOTS) await page.screenshot({path:path.join(process.env.SLOPEKG_MANUAL_SCREENSHOTS,'risk-desktop.png'),fullPage:true});
  await page.setViewportSize({width:390,height:844});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);
  if(process.env.SLOPEKG_MANUAL_SCREENSHOTS) await page.screenshot({path:path.join(process.env.SLOPEKG_MANUAL_SCREENSHOTS,'risk-mobile.png'),fullPage:true});
  await link.click();
  await page.locator('#attributes [data-fill-field="slope_height_m"]').waitFor();
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);
});
