const assert=require('node:assert/strict');
const {before,after,test}=require('node:test');
const {readFile}=require('node:fs/promises');
const path=require('node:path');
const {chromium}=require('playwright');

let browser;
before(async()=>{browser=await chromium.launch({headless:true,channel:process.platform==='win32'?'msedge':undefined});});
after(async()=>browser?.close());
const node=(id,layer,role,label,extra={})=>({id,layer,role,label,subtitle:'',details:[],pages:[],...extra});
const edge=(source,target,label)=>({source,target,label,details:[]});
const slope=id=>node(id,'object','slope','边坡 '+id,{slope_id:id,hazards:['崩塌'],risk:'暂无专业分析',subtitle:'G100 K0+010'});
const pdf=node('doc','source','document','勘察 <图片>.pdf',{pages:[{source:'doc',page:7}],count:2});
const overview={routes:['G100'], nodes:[node('route','object','route','G100'),slope('s1'),{...slope('s2'),risk_label:'高风险',report_id:'risk'},pdf,
  node('danger','metric','hazard','崩塌'),node('stability','analysis','method','稳定性复核')],
  edges:['s1','s2'].flatMap(id=>[edge('route',id,'沿线'),edge(id,'doc','依据'),edge(id,'danger','灾害'),edge(id,'stability','核查')])};
const detail={slope_id:'s1',report_id:'saved',
  nodes:[slope('s1'),pdf,node('body','object','subject','危岩体',{kind:'body'}),
    node('plane','object','subject','控制面',{kind:'plane'}),
    node('metric','metric','metric','稳定性与推力',{owner:'body',values:['1.26'],details:[
      {title:'稳定性系数',field:'stability.factor',scenario:'暴雨',text:'1.26',record:'r1',pages:[{source:'doc',page:7,quote:'系数为1.26'}]}]}),
    node('saved','analysis','report','专业分析'),node('C1','analysis','receipt','不平衡推力法')],
  edges:[edge('s1','saved','研判'),edge('saved','C1','复算'),edge('s1','doc','依据'),edge('s1','body','包含'),
    edge('s1','plane','包含'),edge('body','plane','共同参与'),edge('body','metric','指标'),edge('metric','doc','见原页')]};

async function open(t,url,library=overview){
  const page=await browser.newPage({viewport:{width:1440,height:960}}), errors=[],requests=[];
  page.setDefaultTimeout(4000);
  t.after(async()=>{await page.close();assert.deepEqual(errors,[]);});
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',async route=>{
    const req=route.request(),u=new URL(req.url()),p=u.pathname;
    if(req.method()!=='GET'||u.origin!=='http://slopekg.test'){errors.push(req.url());return route.abort();}
    if(p.startsWith('/web/')){
      const body=await readFile(path.resolve(__dirname,'../../web',path.basename(p)));
      return route.fulfill({body,contentType:p.endsWith('.css')?'text/css':p.endsWith('.js')?'text/javascript':'text/html'});
    }
    requests.push(p+u.search);
    if(p==='/api/library/graph')return route.fulfill({json:library});
    if(p==='/api/library/slopes/s1/graph')return route.fulfill({json:detail});
    if(p==='/api/slope-library/page')return route.fulfill({contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="40" height="20"/>'});
    return route.fulfill({status:404,json:{error:'未找到档案'}});
  });
  await page.goto('http://slopekg.test/web/knowledge-graph.html'+url);
  await page.locator('.kg-node').first().waitFor();
  return {page,requests};
}

test('全库共享文档、共性灾害、分析方法和下钻沿用四项主导航',async t=>{
  const {page,requests}=await open(t,'?route=G100&q=勘察');
  assert.deepEqual(await page.locator('.app-nav > a').allTextContents(),['查边坡','识别任务','边坡资料库','规则库']);
  assert.equal(await page.locator('.app-more a[href="./knowledge-graph.html"]').count(),1);
  assert.equal(await page.locator('.kg-edge[aria-label="依据"]').count(),2);
  assert.equal(await page.locator('[data-node=doc]').count(),1);
  assert.ok(requests.some(url=>decodeURIComponent(url).includes('?route=G100&q=勘察')));
  await page.selectOption('.kg-relations','hazard');
  assert.equal(await page.locator('[data-node=danger]').count(),1);
  await page.selectOption('.kg-relations','method');
  assert.equal(await page.locator('[data-node=stability]').count(),1);
  await page.selectOption('.kg-relations','high');
  assert.equal(await page.locator('[data-node=s1]').count(),0);
  assert.equal(await page.locator('[data-node=s2]').count(),1);
  assert.equal(await page.locator('[data-node=stability]').count(),1);
  await page.click('[data-reset]');
  await page.click('[data-node=s1]');
  await page.getByText('进入单坡图谱',{exact:true}).click();
  await page.locator('[data-node=body]').waitFor();
  assert.ok(page.url().endsWith('?slope_id=s1'));
  assert.ok(await page.locator('#kgBack').isVisible());
});

test('共性灾害跨行汇合时，各坡的关系标签仍可分别点击',async t=>{
  const {page}=await open(t,'',{
    routes:[],
    nodes:[slope('s1'),slope('s2'),slope('s3'),node('a','metric','hazard','崩塌'),node('b','metric','hazard','沉陷')],
    edges:[edge('s1','a','灾害'),edge('s2','b','灾害'),edge('s3','a','灾害')]
  });
  await page.selectOption('.kg-relations','hazard');
  const labels=page.locator('.kg-edge rect');
  const rows=await labels.evaluateAll(items=>items.map(el=>el.getBoundingClientRect().top));
  assert.equal(new Set(rows).size,3);
  for(let i=0;i<3;i++){
    await page.locator('.kg-edge text').nth(i).click();
    assert.ok((await page.locator('.kg-detail').innerText()).includes('边坡 s'+(i+1)));
  }
});

test('单坡图层、关键词、引文、档案定位、报告跳转和组合方向',async t=>{
  const {page,requests}=await open(t,'?slope_id=s1');
  assert.equal(await page.locator('.kg-edge[aria-label="指标"]').count(),1);
  for(const layer of ['metric','analysis','source','object']){
    const toggle=page.locator('[data-layer='+layer+']');
    await toggle.uncheck();
    assert.equal(await page.locator('[data-node='+({metric:'metric',analysis:'saved',source:'doc',object:'body'}[layer])+']').count(),0);
    await toggle.check();
  }
  await page.fill('.kg-find','1.26');
  assert.ok(await page.locator('.kg-node.hit[data-node=metric]').isVisible());
  await page.click('[data-node=metric]');
  const card=page.locator('.kg-detail');
  assert.match(await card.textContent(),/系数为1.26/);
  assert.match(await card.locator('[href*="record="]').getAttribute('href'),/slope_id=s1&record=r1#attributes/);
  assert.match(await card.locator('[href*="rules.html"]').getAttribute('href'),/slope_id=s1&id=saved#analysis/);
  await card.locator('[data-pdf-page]').first().click();
  await page.waitForFunction(()=>document.querySelector('#evidenceImage').naturalWidth>0);
  assert.ok(requests.includes('/api/slope-library/page?source=doc&page=7'));
  assert.match(await page.locator('#fullEvidence').getAttribute('href'),/source=doc#page=7$/);
  await page.keyboard.press('Escape');
  await page.click('[data-reset]');
  await page.click('[data-node=body]');
  await card.locator('[data-focus=body]').click();
  await page.click('.kg-edge[aria-label="共同参与"]');
  assert.match(await card.textContent(),/危岩体 → 共同参与 → 控制面/);
});

test('微调节点、背景平移、缩放、居中复位和窄屏边界',async t=>{
  const {page}=await open(t,'?slope_id=s1');
  const node=page.locator('[data-node=s1]'),scene=page.locator('.kg-scene');
  const initial=await node.getAttribute('transform');
  async function drag(x,y){
    await page.mouse.move(x,y);await page.mouse.down();
    await page.mouse.move(x+36,y+24,{steps:5});await page.mouse.up();
  }
  const box=await node.boundingBox(),svg=await page.locator('.kg-stage svg').boundingBox();
  await drag(box.x+21,box.y+33);
  assert.notEqual(await node.getAttribute('transform'),initial);
  const pos=await scene.getAttribute('transform');
  await drag(svg.x+12,svg.y+12);
  assert.notEqual(await scene.getAttribute('transform'),pos);
  await page.click('[data-zoom="1.2"]');
  assert.match(await scene.getAttribute('transform'),/scale\(1.2\)/);
  await page.click('[data-fit]');
  assert.equal(await node.getAttribute('transform'),initial);
  assert.equal(await scene.getAttribute('transform'),pos);
  await page.setViewportSize({width:390,height:844});
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
});
