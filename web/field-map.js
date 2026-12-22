/* Loaded only by 查边坡. The external SDK and coordinate requests are opt-in. */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const request = window.SlopeKGApi.requestJson;
  const pending = {
    missing:'待定位 · 暂无可靠位置依据',
    unsupported:'待定位 · 请核对坐标格式和坐标系',
    incomplete:'待定位 · 同一来源缺少经度、纬度或坐标系',
    conflict:'待定位 · 坐标存在冲突或来源待复核',
    stale:'档案已变化，请刷新页面'
  };
  const canvas = $('mapCanvas');
  let generation = 0, snapshot, sdk, sdkKey, mapReady, map, popup, markers = [];
  const converted = new Map();

  function message(text, retry = false) {
    $('mapMessage').textContent = text;
    $('mapMessage').hidden = !text;
    $('mapMessage').classList.toggle('error', retry);
    $('mapRetry').hidden = !retry;
  }

  function loadSDK(key) {
    if (!sdk) {
      sdkKey = key;
      window._AMapSecurityConfig = {serviceHost: location.origin + '/_AMapService'};
      sdk = new Promise((resolve, reject) => {
        const script = document.createElement('script');
        const timeout = setTimeout(() => reject(new Error('timeout')), 15000);
        // AMap's async callback runs after all SDK dependencies are ready.
        window.onSlopeMapReady = () => {
          clearTimeout(timeout);
          if (window.AMap?.Map) resolve(window.AMap);
          else reject(new Error('sdk'));
        };
        script.onerror = () => { clearTimeout(timeout); reject(new Error('network')); };
        script.referrerPolicy = 'origin';
        script.src = 'https://webapi.amap.com/maps?v=2.0&key=' + encodeURIComponent(key) + '&callback=onSlopeMapReady';
        document.head.append(script);
      });
    }
    return sdk;
  }

  function openMap(A) {
    canvas.hidden = false;
    if (!mapReady) {
      map = new A.Map(canvas, {viewMode:'2D', center:[105,35], zoom:4, resizeEnable:true});
      mapReady = new Promise((resolve,reject) => {
        const timer = setTimeout(() => reject(new Error('tiles')), 15000);
        map.on('complete', () => { clearTimeout(timer); resolve(); });
      });
    }
    return mapReady;
  }

  // AMap accepts at most 40 GPS points per request. Never plot a failed
  // conversion as if the original WGS84 position were already GCJ-02.
  async function project(A, entries, turn) {
    const gps = new Map();
    for (const e of entries) {
      const {lng,lat,crs} = e.point;
      if (crs === 'GCJ02') e.position = [lng,lat];
      if (crs === 'WGS84') {
        e.key = lng + ',' + lat;
        if (!converted.has(e.key)) gps.set(e.key,[lng,lat]);
      }
    }
    const pairs = [...gps];
    for (let i=0; i<pairs.length && turn === generation; i+=40) {
      const chunk = pairs.slice(i,i+40);
      const results = await new Promise(resolve => {
        const timer = setTimeout(() => resolve([]), 10000);
        A.convertFrom(chunk.map(pair => pair[1]), 'gps', (status,res) => {
          clearTimeout(timer);
          resolve(status === 'complete' && res?.info === 'ok' && Array.isArray(res.locations) && res.locations.length === chunk.length
            ? res.locations : []);
        });
      });
      if (turn !== generation) return;
      results.forEach((pos,index) => {
        const lng = pos?.lng ?? pos?.getLng?.(), lat = pos?.lat ?? pos?.getLat?.();
        if (Number.isFinite(lng) && Number.isFinite(lat) && Math.abs(lng)<=180 && Math.abs(lat)<=90 && (lng || lat))
          converted.set(chunk[index][0], [lng,lat]);
      });
    }
    for (const e of entries) if (e.key) e.position = converted.get(e.key);
  }

  async function locate(A, address) {
    return new Promise(resolve => {
      const timer=setTimeout(()=>resolve(null),10000);
      if (!A.plugin) {clearTimeout(timer);resolve(null);return;}
      A.plugin('AMap.Geocoder',()=>{
        if (!A.Geocoder) return;
        new A.Geocoder().getLocation(address,(status,result)=>{
          clearTimeout(timer);
          const hits=result?.geocodes || [];
          const hit=hits[0], pos=hit?.location;
          const lng=pos?.getLng?.() ?? pos?.lng, lat=pos?.getLat?.() ?? pos?.lat;
          const locality=address.split(/[县市区]/).pop();
          const matches=hit?.formattedAddress?.includes(locality);
          resolve(status==='complete' && hits.length===1 && matches &&
            Number.isFinite(lng) && Number.isFinite(lat) && lng && lat ? [lng,lat] : null);
        });
      });
    });
  }

  function basis(parent, place, ref) {
    const block=document.createElement('div'), link=document.createElement('a');
    block.className='map-basis';
    block.textContent=place.name+' · '+ref.basis+'。'+ref.quote+' ';
    if(ref.source && ref.page){
      link.href='/api/slope-library/source?source='+encodeURIComponent(ref.source)+'#page='+ref.page;
      link.target='_blank';link.rel='noopener';link.textContent='原件第 '+ref.page+' 页 ↗';
      block.append(link);
    }
    parent.append(block);
  }

  function clearPins() {
    popup?.close();
    if (markers.length) map.remove(markers);
    markers = [];
  }

  function plot(A, entries, url) {
    const groups = new Map();
    for (const e of entries) {
      if (!e.position) continue;
      const key = e.position.join(',');
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(e);
    }
    for (const group of groups.values()) {
      const {point,position} = group[0];
      const pin = document.createElement('span');
      const reference=group.every(e=>e.point.kind==='reference');
      pin.className = 'endpoint-pin ' + (reference?'reference':group.length > 1 ? 'shared' : point.kind);
      pin.textContent = reference ? '参考' : group.length > 1 ? String(group.length) : point.kind === 'start' ? '起' : '止';
      const links = document.createElement('div');
      for (const {place,point} of group) {
        const link = document.createElement('a');
        link.className = 'map-link';
        link.href = url(place);
        link.textContent = (point.kind==='reference'?'参考位置 · ':point.kind === 'start' ? '起点 · ' : '止点 · ') + place.name + ' →';
        links.append(link);
        if (point.kind==='reference') basis(links,place,point);
      }
      const marker = new A.Marker({position,content:pin,anchor:'center',title:links.textContent});
      marker.on('click', () => {
        popup?.close();
        popup = new A.InfoWindow({content:links,offset:new A.Pixel(0,-16)});
        popup.open(map,position);
      });
      markers.push(marker);
    }
    if (markers.length) {
      map.add(markers);
      map.setFitView(markers,true,[50,50,50,50],entries.some(e=>e.point.kind==='reference')?13:17);
    } else map.setZoomAndCenter(4,[105,35],true);
  }

  async function show(places, url) {
    const turn = ++generation;
    clearPins();
    message('');
    $('mapLibrary').href = './slope-library.html' + (places.length === 1 ?
      '?' + new URLSearchParams({slope_id:places[0].id}) + '#attributes' : '');
    $('mapRetry').onclick = () => location.reload();
    $('mapCount').textContent = '正在读取位置…';
    $('mapHint').textContent = '';
    const clues=$('mapClues');
    clues.replaceChildren();clues.hidden=true;
    let failure = '暂时无法读取边坡位置或地图配置，请检查本机服务。';
    try {
      snapshot ||= Promise.all([request('/api/slope-library/map'), request('/api/amap/config')]);
      const [data,config] = await snapshot;
      if (turn !== generation) return;
      const byId = new Map(data.slopes.map(row => [row.id,row]));
      const labels = new Map([...document.querySelectorAll('#places [data-map-id]')].map(el=>[el.dataset.mapId,el]));
      const entries = [];
      let located = 0, approx = 0;
      for (const place of places) {
        const row = byId.get(place.id);
        const label = labels.get(place.id);
        if (row && row.revision===place.revision && !row.points.length && row.references?.length) {
          approx++;
          const ambiguous=row.references.length>1;
          if (label) label.textContent=ambiguous?'多条位置线索 · 待核对':'参考位置 · '+row.references[0].basis;
          for (const point of row.references) {
            basis(clues,place,point);
            if (!ambiguous) entries.push({point,place,label});
          }
          continue;
        }
        if (!row || row.revision !== place.revision || !row.points.length) {
          if (label) label.textContent = !row || row.revision !== place.revision ? pending.stale :
            pending[row.reason] || pending.missing;
          continue;
        }
        if (label) label.textContent = row.points.length === 2 ? '有起止坐标' :
          row.points[0].kind === 'start' ? '仅有起点坐标' : '仅有止点坐标';
        for (const point of row.points) entries.push({point,place});
        located++;
      }
      $('mapCount').textContent = '有坐标 ' + located + ' 处 · 待定位 ' + (places.length-located) + ' 处';
      $('mapHint').textContent = !places.length ? '没有匹配的边坡。' : !located ?
        '当前结果没有可用的端点坐标，桩号不能直接定位。' : '仅展示已核对的端点，不推算边坡范围。';
      if (approx) {
        const title=document.createElement('summary');
        title.textContent='参考位置依据（'+approx+' 处）';
        clues.prepend(title);clues.hidden=false;
        $('mapCount').textContent='有端点 '+located+' 处 · 有参考线索 '+approx+' 处 · 待定位 '+(places.length-located-approx)+' 处';
        $('mapHint').textContent='参考位置仅定位项目区或地名，多条不同线索仅列依据。未写入起止点。';
      }
      if (!config.configured || !config.key) {
        message('尚未配置高德地图。' + (config.can_edit ? '在「高德设置」填入网页 Key 和安全密钥即可加载底图。' : '请在运行服务的电脑上配置。'));
        return;
      }
      if (sdkKey && sdkKey !== config.key) {
        message('地图配置已更新，请重新加载。',true);
        return;
      }
      failure = '高德底图加载失败，请检查网络、Web 端 Key 和安全密钥。';
      message('正在加载高德地图…');
      const A = await loadSDK(config.key);
      if (turn !== generation) return;
      await openMap(A);
      if (turn !== generation) return;
      message('');
      failure = '端点显示失败，请检查网络和高德配置。';
      await project(A,entries,turn);
      if (turn !== generation) return;
      const lookups=new Map();
      await Promise.all(entries.filter(e=>e.point.address).map(async e=>{
        const key=e.point.address;
        if (!lookups.has(key)) lookups.set(key,locate(A,key));
        e.position=await lookups.get(key);
      }));
      if (turn!==generation) return;
      plot(A,entries,url);
      const missing = entries.filter(e=>!e.position);
      if (approx) $('mapHint').textContent='起 / 止为核实端点，橙色「参考」仅定位到档案所在区县，未写入端点。点击标记查看依据。';
      for (const e of missing) if (e.label) e.label.textContent='参考位置未定位 · 可查看文字依据';
      if (missing.length) message(missing.length + (approx?' 个位置未能唯一定位，已跳过。':' 个端点转换失败，已跳过。'),true);
      if (!approx && markers.length) $('mapHint').textContent = '起 / 止表示已核对的端点，数字表示重合点数。点击标记查看边坡。';
    } catch {
      if (turn !== generation) return;
      canvas.hidden = true;
      if (!$('mapHint').textContent) $('mapCount').textContent = '位置暂不可用';
      message(failure,true);
    }
  }

  window.FieldMap = {show, hide() {
    generation++;
    clearPins();
    canvas.hidden = true;
    snapshot = null;
    converted.clear();
  }};
})();
