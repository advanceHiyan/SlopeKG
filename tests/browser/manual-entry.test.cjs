const assert = require('node:assert/strict');
const {readFile} = require('node:fs/promises');
const path = require('node:path');
const {before,after,test} = require('node:test');
const {chromium} = require('playwright');
let browser;
before(async()=>{browser=await chromium.launch({headless:true,channel:process.platform==='win32'?'msedge':undefined});});
after(async()=>{await browser?.close();});

async function workbench(t, name='slope-library', options={}) {
  const page=await browser.newPage({viewport:{width:1440,height:1000}});
  const state={...options}, requests=[], errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  t.after(async()=>{await page.close();assert.deepEqual(errors,[]);});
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
      '/api/status':{},
      '/api/professional/rules':{rules:[{method:'movement',title:'现场核对',criteria:[],source:'示例',logic:'核对原文',
        route:'变形与宏观判断',tools:[],related:[],fields:[],output:'变形迹象'}]},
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
  return {page,state,requests};
}

test('the current archive opens the manual field editor without writing data',async t=>{
  const {page,requests}=await workbench(t);
  await page.locator('#attributes [data-fill-field="slope_height_m"]').click();
  assert.equal(new URL(page.url()).searchParams.get('slope_id'),'current');
  assert.equal(await page.locator('[data-attribute-form]').count(),1);
  assert.deepEqual(requests,[]);
});

test('unreadable current archive exposes retry without an empty overwrite form or an old editor',async t=>{
  const {page,state,requests}=await workbench(t,'slope-library',{failRead:true});
  await page.getByText('档案暂不可读').waitFor();
  assert.equal(await page.locator('.manual-slope-form,[data-attribute-form],[data-fill-field]').count(),0);
  state.failRead=false;
  await page.locator('[data-reload-attributes]').click();
  await page.locator('#attributes [data-fill-field="slope_height_m"]').waitFor();
  assert.equal(await page.locator('[data-attribute-form]').count(),0);
  assert.deepEqual(requests,[]);
});

test('the current reference rule has no edit or delete actions',async t=>{
  const {page,requests}=await workbench(t,'rules');
  await page.locator('#pr-content').getByRole('heading',{name:'现场核对'}).waitFor();
  assert.equal(await page.locator('#manualRuleForm, .delete-manual-rule').count(),0);
  assert.deepEqual(requests,[]);
});

test('the current archive entry fits a mobile screen',async t=>{
  const {page}=await workbench(t);
  await page.setViewportSize({width:390,height:844});
  await page.locator('#attributes [data-fill-field="slope_height_m"]').waitFor();
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);
});
