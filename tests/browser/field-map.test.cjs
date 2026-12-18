const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {JSDOM} = require('jsdom');
const read = file => readFileSync(path.resolve(__dirname,'../../web',file),'utf8');
const tick = () => new Promise(resolve => setImmediate(resolve));
const slope = (id,route) => ({id,name:'测试边坡 '+id,
  identity:{revision:2,attributes:{route_code:route,start_station_m:2000,end_station_m:2100}}});
const start = {kind:'start',lng:110,lat:31,crs:'GCJ02'};
const end = {kind:'end',lng:111,lat:32,crs:'WGS84'};
const rows = [{id:'a',revision:2,points:[start,end]}, {id:'b',revision:2,points:[start]},
  {id:'c',revision:1,points:[end]}, {id:'d',revision:2,points:[],reason:'incomplete'}];

async function page(t, open=true, mapRows=rows) {
  const dom = new JSDOM(read('field.html'),{runScripts:'outside-only',
    url:'http://127.0.0.1:8766/web/field.html'+(open?'?map=1':'')});
  const w = dom.window;
  t.after(()=>w.close());
  const $ = id => w.document.getElementById(id);
  const config = {configured:open,key:open?'public-test-key':'',can_edit:true};
  const calls = [], pins = [], conversions = [];
  w.eval(read('api.js'));
  w.SlopeKGApi.requestJson = async url => {
    calls.push(url);
    if (url === '/api/slope-library') return {slopes:[slope('a','G209'),slope('b','G347'),
      slope('c','G347'),slope('d','G347')]};
    if (url === '/api/slope-library/map') return {slopes:mapRows};
    if (url === '/api/amap/config') return config;
    throw Error(url);
  };
  const sdk = {
    Map:class {
      on(event,done){if(event==='complete')queueMicrotask(done);}
      add(markers){pins.push(...markers);}
      remove(){pins.length=0;}
      setZoomAndCenter(){}
      setFitView(){}
    },
    Marker:class {
      constructor(options){Object.assign(this,options);}
      on(event,fn){this[event]=fn;}
    },
    Pixel:class {},
    InfoWindow:class {
      constructor({content}){this.content=content;}
      open(){$('mapCanvas').append(this.content);}
      close(){this.content.remove();}
    },
    convertFrom(points,type,done) {
      conversions.push([points,type]);
      done('complete',{info:'ok',locations:[{lng:111.01,lat:32.01}]});
    }
  };
  for (const js of ['field-lookup.js','field-map.js','field.js']) w.eval(read(js));
  await tick();
  const script = () => w.document.querySelector('script[src^="https://webapi.amap.com/"]');
  async function load() {
    const url = new URL(script().src);
    assert.equal(url.searchParams.get('key'),config.key);
    assert.equal(w._AMapSecurityConfig.serviceHost,w.location.origin+'/_AMapService');
    w.AMap = sdk;
    w[url.searchParams.get('callback')]();
    await tick();
  }
  const filter = async route => {
    $('routes').querySelector('[data-route="'+route+'"]').click();
    await tick();
  };
  return {w,$,calls,pins,config,script,sdk,conversions,load,filter};
}

test('no SDK or map requests before opt-in, missing credentials leave the list usable',async t => {
  const {w,$,calls,script,filter} = await page(t,false);
  assert.deepEqual(calls,['/api/slope-library']);
  $('mapToggle').click();
  await tick();
  assert.equal(script(),null);
  assert.match($('mapMessage').textContent,/尚未配置/);
  assert.equal($('mapCount').textContent,'有坐标 2 处 · 待定位 2 处');
  const guide=$('slopeMap').querySelector('.map-help').textContent;
  assert.match(guide,/全部字段.*填写/);
  assert.match(guide,/录入人.*依据/);
  assert.doesNotMatch(guide,/手动添加属性|记录标识/);
  assert.match($('places').textContent,/档案已变化/);
  assert.match($('places').textContent,/同一来源缺少/);
  await filter('G209');
  assert.match($('mapLibrary').href,/slope_id=a#attributes/);
  assert.match($('places').querySelector('a').href,/q=G209&map=1&slope_id=a/);
  $('mapToggle').click();
  assert.ok($('slopeMap').hidden);
  assert.equal(w.location.search,'?q=G209');
  assert.equal(calls.length,3);
});

test('one shared pin links to both slopes, WGS84 is converted once and filters replace old pins',async t => {
  const {$,load,pins,conversions,filter,config} = await page(t);
  await load();
  assert.equal(pins.length,2);
  assert.equal(pins[0].content.textContent,'2');
  pins[0].click();
  assert.deepEqual([...$('mapCanvas').querySelectorAll('a')].map(a=>a.search),['?map=1&slope_id=a','?map=1&slope_id=b']);
  assert.deepEqual([...pins[1].position],[111.01,32.01]);
  assert.equal(pins[1].content.textContent,'止');
  await filter('G209');
  assert.equal($('mapCanvas').querySelector('a'),null);
  assert.equal(pins[0].content.textContent,'起');
  assert.equal(JSON.stringify(conversions),'[[[[111,32]],"gps"]]');
  await filter('G347');
  assert.equal(pins.length,1);
  assert.equal($('mapCount').textContent,'有坐标 1 处 · 待定位 2 处');
  $('mapToggle').click();
  config.configured=false;
  $('mapToggle').click();
  await tick();
  assert.ok($('mapCanvas').hidden);
  assert.equal(pins.length,0);
});

test('a failed conversion never plots raw GPS and a late result cannot restore stale pins', async t => {
  const {$,load,sdk,pins,filter} = await page(t);
  let finish;
  sdk.convertFrom = (points,type,done) => {finish=done;};
  await load();
  finish('error',{});
  await tick();
  assert.match($('mapMessage').textContent,/1 个端点转换失败/);
  assert.equal(pins.length,1);
  assert.deepEqual([...pins[0].position],[110,31]);
  await filter('G209');
  await filter('G347');
  finish('complete',{info:'ok',locations:[{lng:111.01,lat:32.01}]});
  await tick();
  assert.equal(pins.length,1);
  assert.equal(pins[0].title,'起点 · 测试边坡 b →');
});

test('network failure retains location counts and a retry action', async t => {
  const {$,script} = await page(t);
  script().onerror();
  await tick();
  assert.match($('mapMessage').textContent,/底图加载失败/);
  assert.equal($('mapRetry').hidden,false);
  assert.equal($('mapCount').textContent,'有坐标 2 处 · 待定位 2 处');
  assert.equal($('places').querySelectorAll('a').length,4);
});

test('reference marker shows its source and never treats an ambiguous location as an endpoint',async t=>{
  const ref={kind:'reference',address:'某县东镇南村',basis:'按地名查询',quote:'路线经某县东镇南村',source:'abc',page:6};
  const {load,$,pins,sdk}=await page(t,true,[rows[0],{id:'b',revision:2,points:[],references:[ref]},
    {id:'d',revision:2,points:[],references:[{...ref,address:'南村',source:null},{...ref,address:'北村',source:null}]}]);
  sdk.plugin=(_,cb)=>cb();
  sdk.Geocoder=class {getLocation(address,cb){
    cb('complete',{geocodes:[{formattedAddress:address,location:{lng:112,lat:32}}]});
  }};
  await load();
  assert.equal(pins.length,3);
  const pin=pins.find(p=>p.content.textContent==='参考');
  assert.ok(pin.content.classList.contains('reference'));
  pin.click();
  assert.match($('mapCanvas').textContent,/参考位置.*路线经某县东镇南村/);
  assert.match($('mapHint').textContent,/未写入端点/);
  assert.equal($('mapClues').querySelectorAll('a').length,1);
  assert.equal($('mapClues').querySelector('a').hash,'#page=6');
});
