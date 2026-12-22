const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const {JSDOM} = require('jsdom');
const read = file => readFileSync(path.resolve(__dirname, '../../web', file), 'utf8');

async function openDocument(t, {noCases=false}={}) {
  const dom = new JSDOM(read('slope-library.html'), {
    url:'http://library.test/web/slope-library.html?snapshot_id=current', runScripts:'outside-only'
  });
  const w = dom.window;
  t.after(()=>w.close());
  const figures = [
    {kind:'embedded_visual_unclassified',page:3},
    {kind:'photo',page:4,caption:'K1+100~K1+200 现场照片'},
    {kind:'drawing',page:5,bookmark:'K1+100~K1+200 图纸<script>bad()</script>'},
    {kind:'photo',page:6,caption:'已确认照片',slope_binding:'confirmed'},
    {kind:'drawing',page:7,caption:'K3+100~K3+200 剖面图'}
  ].map((f,i)=>({...f,image_url:'/figure?snapshot=current&index='+i}));
  const version={id:'current',figures,pdf_url:'/source/abc',object:{facts:[]},errors:[]};
  const cases=noCases?[]:['one','two'].map((id,i)=>({
    id,label:id,member_ids:[id],slope_id:id,figure_indices:i?[4]:[0,1,2,3]
  }));
  const sources=(noCases?[{id:'doc'}]:cases).map(c=>({
    ...c,history:[],identity_ready:true,snapshot:version
  }));
  const writes=[];
  w.eval(read('api.js'));
  w.SlopeKGNav={withReturn:url=>url};
  w.SlopeKGApi.requestJson=async url=>writes.push(url);
  w.SlopeKGApi.getJson=async url=>url.includes('snapshot_id=')?
    {document:{id:'current',name:'勘察报告',slope_groups:cases,facts:0},sources}:
    {snapshots:[{id:'current',name:'勘察报告'}],slopes:[]};
  w.eval(read('slope-library.js'));
  await new Promise(resolve=>setImmediate(resolve));
  t.after(()=>assert.deepEqual(writes,[]));
  return selector=>w.document.querySelector(selector);
}

test('captions and legacy suggestions never assign images to slopes',async t=>{
  const $=await openDocument(t);
  for(const id of ['two','one']){
    $('[data-case="'+id+'"]').click();
    assert.equal($('[data-case-figures]'),null);
    assert.ok($('[data-figure-catalog] a[href="/figure?snapshot=current&index=1"]'));
    assert.ok($('[data-figure-catalog] a[href="/source/abc#page=4"]'));
    assert.ok($('[data-figure-catalog] a[href="/figure?snapshot=current&index=4"]'));
  }
});

test('bookmarks, confirmed figures and raw fragments stay in the document gallery',async t=>{
  const $=await openDocument(t);
  const gallery=$('[data-figure-catalog]');
  assert.match(gallery.textContent,/PDF 书签「K1\+100~K1\+200 图纸/);
  assert.equal(gallery.querySelector('script'),null);
  assert.match(gallery.textContent,/已确认照片/);
  assert.equal($('[data-case-figures]'),null);
  assert.equal($('[data-embedded-figures]').open,false);
  assert.equal($('[data-embedded-figures] a').getAttribute('href'),'/figure?snapshot=current&index=0');
});

test('a drawing-only file remains navigable without inventing a slope',async t=>{
  const $=await openDocument(t,{noCases:true});
  assert.equal($('[data-case-figures]'),null);
  assert.ok($('[data-figure-catalog]'));
  assert.ok($('[data-figure-catalog] a[href="/source/abc#page=5"]'));
});
