(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const {requestJson:request, escapeHtml:esc} = window.SlopeKGApi;
  const {locationOf, matches, excerpts, answer, topics, reviewState} = window.FieldLookup;
  const params = new URLSearchParams(location.search);
  const id = params.get('slope_id'), query = params.get('q') || '';
  const target = new URLSearchParams({slope_id:id || ''}).toString();
  let mapOpen = params.get('map') === '1' && !!window.FieldMap;
  function fieldUrl(q, slopeId) {
    const search = new URLSearchParams();
    if (q) search.set('q', q);
    if (mapOpen) search.set('map', '1');
    if (slopeId) search.set('slope_id', slopeId);
    return './field.html' + (search.toString() ? '?' + search : '');
  }
  const assessment = '/api/slope-assessment/';
  const notesApi = '/api/slope-library/field-notes?' + target;
  let places = [], results = [], entries = [], notes, busy = false;
  let generation = 0, retryFrom = null;
  function extraName(p) {
    if (!p.range) return '';
    const extra=p.name.replace(p.route,'').replace(/K\d+\+\d+(?:\.\d+)?/gi,'')
      .replace(/^[\s~～—–-]*(?:至)?\s*/, '').trim();
    return /^(?:左侧|右侧)?(?:边坡)?$/.test(extra) ? '' : extra;
  }
  const title = p => [p.route, p.range || p.name, p.side, extraName(p)].filter(Boolean).join(' ');
  const address = p => '<span class="road">' + esc(p.route || '路线待补') + '</span>' +
    '<span class="range">' + esc(p.range || p.name) + '</span>' +
    '<span class="side">' + esc(p.side || '侧别未注明') + '</span>' +
    (extraName(p) ? '<span class="secondary">' + esc(extraName(p)) + '</span>' : '');
  function retry(message, identityChanged=false) {
    const retain = retryFrom && !identityChanged;
    return '<p role="alert">' + esc(message) + '</p><button class="outline" ' +
      (retain ? 'data-refresh-records' : 'data-refresh') + '>重新读取</button>';
  }
  function samePlace(data) {
    return data?.slope_id === id && data.identity_revision === places.find(p => p.id === id)?.revision;
  }
  function list() {
    const q = $('q').value.trim();
    results = places.filter(p => matches(p, q));
    $('listTitle').textContent = q ? '查找结果' : '已建档边坡';
    $('count').textContent = results.length + ' 处';
    const url = fieldUrl(q);
    history.replaceState(null, '', url);
    $('routes').querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.route === q.toUpperCase())));
    $('places').innerHTML = results.map(p => '<a class="place" href="' +
      esc(fieldUrl(q, p.id)) + '"><div>' + address(p) +
      (mapOpen ? '<small class="map-state" data-map-id="' + esc(p.id) + '"></small>' : '') +
      '</div><span aria-hidden="true">›</span></a>').join('') || (places.length ?
      '<div class="panel"><h3>没找到这处边坡</h3><p>核对路线和左右侧，或只输桩号试试。</p><button class="outline" data-route="">查看全部边坡</button></div>' :
      '<div class="panel"><h3>还没有确认位置的边坡</h3><p>请联系资料员确认边坡位置。</p><a href="./slope-library.html">去资料库确认位置 →</a></div>');
    if (mapOpen) window.FieldMap.show(results, p => fieldUrl(q,p.id));
  }
  function initList() {
    if (window.FieldMap) {
      const toggle = $('mapToggle');
      toggle.hidden = false;
      function sync() {
        toggle.setAttribute('aria-expanded', String(mapOpen));
        toggle.querySelector('span').textContent = mapOpen ? '收起地图' : '查看地图';
        $('slopeMap').hidden = !mapOpen;
      }
      toggle.onclick = () => {
        mapOpen = !mapOpen;
        if (!mapOpen) window.FieldMap.hide();
        sync();
        list();
      };
      sync();
    }
    const roads = [...new Set(places.map(p => p.route).filter(Boolean))].sort();
    $('routes').innerHTML = ['', ...roads].map(s =>
      '<button data-route="' + esc(s) + '">' + esc(s || '全部路线') + '</button>').join('');
    $('q').value = query;
    $('q').oninput = list;
    $('find').onsubmit = e => {
      e.preventDefault();
      list();
      if (results.length === 1) $('places').querySelector('a').click();
      else $('places').scrollIntoView({block:'nearest'});
    };
    list();
  }
  function quote(r) {
    const i = entries.indexOf(r);
    const kind = /建议|方案/.test(r.field) ? '报告建议' : '报告摘录';
    const mode = (r.reported_scope?.scope || '').match(/坠落式|滑移式|倾倒式/)?.[0];
    const scope = mode && /危岩/.test(r.label || '') && /工况/.test(r.quote) ?
      ({坠落式:'可能掉下来的危岩',滑移式:'可能滑下来的危岩',倾倒式:'可能翻倒的危岩'})[mode] :
      /危岩体[\sA-Za-z]*\d/.test(r.label || '') ? r.label : '';
    const body = /^\s*\d+\s*K\d+\+/.test(r.quote) && /建议/.test(r.quote) ?
      r.quote.slice(r.quote.indexOf('建议')) : r.quote;
    return '<article class="excerpt">' + (scope ? '<strong>' + esc(scope) + '</strong>' : '') +
      '<blockquote>' + esc(body) + '</blockquote><div class="ref"><small>' + kind +
      (r.review_status === 'human_adopted' ? ' · 已核对' : r.review_status === 'archive_adopted' ? ' · 档案整理' : ' · 自动提取') +
      '</small><button class="link" data-page="' + i + '">看原文 · 第 ' + r.page + ' 页 ↗</button></div></article>';
  }
  function showRows(rows, limit) {
    return rows.slice(0,limit).map(quote).join('') + (rows.length > limit ?
      '<details><summary>另有 ' + (rows.length-limit) + ' 条相关摘录</summary>' +
      rows.slice(limit).map(quote).join('') + '</details>' : '');
  }
  function showHistory(data) {
    entries = excerpts(data.evidence || []);
    const {rows:found, text} = answer(entries, 'history');
    $('history').innerHTML = found.length ? showRows(found, 2) +
      (text.startsWith('报告里说的') ? '<p class="meaning">' + esc(text) + '</p>' : '') :
      entries.length ? '<p>没有查到明确的灾害经过。可按关键词查旧报告。</p>' :
      data.has_sources ? '<p>资料还没有可查看的原文摘录，请联系资料员核对归属和页码。</p>' :
      '<p>还没有关联报告。没有记录也不能说明这里安全。</p>';
    $('prompts').innerHTML = topics.filter(t => t.title && t.key !== 'history').map(t =>
      '<button data-topic="' + t.key + '">' + esc(t.title) + '<span aria-hidden="true">›</span></button>').join('');
    $('questions').hidden = !entries.length;
    if (entries.length) {
      for (const photo of data.photos || []) {
        const i = entries.findIndex(r => r.snapshot_id === photo.snapshot_id && r.page === photo.page);
        if (i < 0) continue;
        const url = '/api/slope-library/figure?' + new URLSearchParams({snapshot:photo.snapshot_id, index:photo.index, view:'field'});
        $('history').insertAdjacentHTML('afterbegin', '<button class="photo" data-page="' + i + '">' +
          '<img src="' + esc(url) + '" alt="' + esc(photo.caption) + '">' +
          '<span>同桩号旧照 · 位置待核对</span><span>看第 ' + photo.page + ' 页 ↗</span></button>');
        $('history').querySelector('.photo img').onerror = e => { e.target.parentElement.hidden = true; };
        break;
      }
      $('history').insertAdjacentHTML('beforeend', '<details><summary>按原页查看全部摘录</summary>' +
        [...entries].sort((a,b) => a.page - b.page).map(quote).join('') + '</details>');
    }
  }
  function search(text, title) {
    const result = answer(entries, text);
    $('answer').innerHTML = '<h3>' + esc(title || text) + '</h3><p>' + esc(result.text) + '</p>' + showRows(result.rows, 3);
    $('answer').focus({preventScroll:true});
    $('answer').scrollIntoView({block:'nearest'});
  }
  $('ask').onsubmit = e => {
    e.preventDefault();
    if ($('question').value.trim()) search($('question').value.trim());
  };
  function showPage(row) {
    const args = new URLSearchParams({source:row.source_hash});
    $('pageTitle').textContent = '报告原文 · 第 ' + row.page + ' 页';
    $('document').textContent = row.document + '（同一页可能涉及多处边坡）';
    $('pdf').href = '/api/slope-library/source?' + args + '#page=' + row.page;
    const image = $('scan');
    image.classList.remove('large');
    $('zoom').textContent = '放大';
    $('zoom').onclick = () => {
      $('zoom').textContent = image.classList.toggle('large') ? '适应屏幕' : '放大';
    };
    image.hidden = true;
    $('imageState').textContent = '正在读取原页…';
    image.onload = () => { $('imageState').textContent = ''; image.hidden = false; };
    image.onerror = () => { $('imageState').textContent = '原页暂时打不开，请尝试打开原文件。'; };
    image.src = '/api/slope-library/page?' + args + '&page=' + row.page;
    $('original').showModal();
    image.parentElement.scrollTo(0,0);
  }
  function showNotes(data) {
    notes = data;
    $('report').disabled = false;
    $('report').textContent = retryFrom ? '继续填写现场记录' : '＋ 记下新情况';
    const names = {pending:'已上报，待处理', adopted:'已入档', rejected:'仅保留上报'};
    const latest = data.records[0];
    $('latest').hidden = !latest;
    if (latest) $('latest').textContent = '看现场记录 · ' + latest.observed_at + ' ' + (names[latest.status] || '已上报') + ' ↓';
    const items = data.records.map(n => '<article class="note"><div><strong>' + esc(n.observed_at) + '</strong>' +
      '<small>' + esc(names[n.status] || '已上报') + '</small></div><p>' + esc(n.part) + ' · ' + esc(n.description) + '</p></article>');
    $('notes').innerHTML = items.length ? items[0] + (items.length > 1 ?
      '<details><summary>再看 ' + (items.length - 1) + ' 条现场记录</summary>' + items.slice(1).join('') + '</details>' : '') :
      '<p>还没有现场记录。看到新情况可以在这里记下来。</p>';
    if (retryFrom) {
      const matchesDraft = data.records.some(row => ['part','description','observed_at'].every(key =>
        row[key] === form.elements[key].value.trim()));
      const message = matchesDraft ? '已有相同日期、位置和描述的记录，请核对，避免重复保存。' :
        '已刷新，填写内容仍在本页。请核对已有记录后再继续填写。';
      $('notes').insertAdjacentHTML('afterbegin', '<p role="status" data-draft-status>' + message + '</p>');
    }
  }
  async function readReview() {
    const history = await request(assessment + 'hybrid-history?' + target);
    const last = history.cases[0];
    if (!last) return null;
    const data = await request(assessment + 'hybrid-case?' + new URLSearchParams({case_id:last.case_id}));
    if (data.case?.case_id !== last.case_id || data.case.slope_id !== id) throw Error('研判记录与本边坡不符');
    return data;
  }
  function load() {
    const turn = ++generation;
    notes = null;
    entries = [];
    $('latest').hidden = true;
    $('report').disabled = true;
    $('toReview').textContent = '查看本边坡研判 →';
    $('questions').hidden = true;
    $('answer').replaceChildren();
    $('question').value = '';
    for (const key of ['notes','history','reviewState']) $(key).textContent = '正在读取…';
    function paint(promise, render, key, msg) {
      promise.then(data => {
        if (turn !== generation) return;
        if (key !== 'reviewState' && !samePlace(data)) {
          $(key).innerHTML = retry('边坡信息有变化，请重新读取并确认位置。', true);
          if (key === 'notes' && retryFrom) {
            const fields = form.elements;
            const draft = [fields.observed_at.value, fields.part.value, fields.description.value, fields.observer.value];
            $('notes').insertAdjacentHTML('beforeend', '<details><summary>重新读取前，请复制原位置的填写内容</summary><p>' +
              draft.map(esc).join('<br>') + '</p></details>');
          }
          return;
        }
        render(data);
      })
        .catch(() => { if (turn === generation) $(key).innerHTML = retry(msg); });
    }
    paint(request(notesApi), showNotes, 'notes', '现场记录暂时读不到，请刷新后再登记。');
    paint(request(assessment + 'library-sources?view=field&' + target), showHistory, 'history', '历史报告暂时读不到。');
    paint(readReview(), data => {
      $('reviewState').textContent = reviewState(data);
      $('toReview').textContent = data ? '查看最近一次研判 →' : '核对资料与规则 →';
    }, 'reviewState', '研判进度暂时读不到。');
  }
  function initDetail(p) {
    $('lookup').hidden = true;
    $('detail').hidden = false;
    $('back').href = fieldUrl(query);
    $('location').innerHTML = '<h1>' + address(p) + '</h1>';
    $('where').textContent = title(p);
    document.title = title(p) + ' · 查边坡';
    $('toReview').href = $('reviewLink').href = './slope-assessment.html?' + target + '&suggest=1&history=latest';
    $('toLibrary').href = $('libraryLink').href = './slope-library.html?' + target + '#attributes';
    $('refresh').onclick = load;
    load();
  }

  const form = $('entry'), dialog = $('observation');
  $('report').onclick = () => {
    const now = new Date();
    const today = new Date(now.getTime()-now.getTimezoneOffset()*60000).toISOString().slice(0,10);
    form.elements.observed_at.max = today;
    // Keep a failed entry only in this page's form. A new notes read must pass
    // the same slope and identity revision checks before another submission.
    if (!retryFrom) {
      form.reset();
      form.elements.observed_at.value = today;
      $('formError').hidden = true;
    } else if (retryFrom !== generation) {
      retryFrom = null;
      $('report').textContent = '＋ 记下新情况';
      $('notes').querySelector('[data-draft-status]')?.remove();
      $('formError').textContent = '已恢复填写内容。请确认未重复登记后再保存。';
    }
    $('refreshNotes').hidden = !retryFrom;
    $('save').disabled = !!retryFrom;
    dialog.showModal();
  };
  $('refreshNotes').onclick = () => {
    if (busy || !retryFrom) return;
    dialog.close();
    load();
    $('reports').scrollIntoView({block:'nearest'});
  };
  $('phenomena').onclick = e => {
    if (e.target.tagName !== 'BUTTON') return;
    const text = form.elements.description;
    if (!text.value.includes(e.target.textContent)) text.value = [text.value, e.target.textContent].filter(Boolean).join('，');
  };
  dialog.oncancel = e => { if (busy) e.preventDefault(); };
  form.onsubmit = async e => {
    e.preventDefault();
    if (busy || !notes || retryFrom) return;
    const inputs = Object.fromEntries(new FormData(form));
    const error = $('formError');
    error.hidden = false;
    if (Object.values(inputs).some(v => !v.trim())) {
      error.textContent = '请写明位置、现场情况、日期和记录人。';
      return;
    }
    error.hidden = true;
    busy = true;
    for (const el of dialog.querySelectorAll('button, input, textarea')) el.disabled = true;
    $('save').textContent = '正在保存…';
    try {
      const data = await request(notesApi, {method:'POST', body:{...inputs, version:notes.version},timeoutMs:30000});
      if (!samePlace(data)) throw Error('现场记录回执与当前边坡不一致');
      showNotes(data);
      $('notes').insertAdjacentHTML('afterbegin','<p class="success">已保存到项目，未对外发送。</p>');
      dialog.close();
      $('reports').scrollIntoView({block:'nearest'});
    } catch (err) {
      error.hidden = false;
      error.textContent = err.status === 409 ? '资料已更新，本次未保存。请刷新记录后再核对。' :
        err.status === 400 ? err.payload?.error || '请检查填写内容。' :
        '未能确认保存结果，请先刷新记录，避免重复登记。';
      if (err.status !== 400) {
        retryFrom = generation;
        $('refreshNotes').hidden = false;
      }
    } finally {
      busy = false;
      $('save').textContent = '保存现场记录';
      for (const el of dialog.querySelectorAll('button, input, textarea')) el.disabled = false;
      $('save').disabled = !!retryFrom;
    }
  };
  document.addEventListener('click', e => {
    if (!$('tools').contains(e.target)) $('tools').open = false;
    const b = e.target.closest('button');
    if (!b) return;
    if (b.hasAttribute('data-close') && !busy) b.closest('dialog').close();
    if (b.hasAttribute('data-refresh')) location.reload();
    if (b.hasAttribute('data-refresh-records')) load();
    if (b.hasAttribute('data-route')) { $('q').value = b.dataset.route; list(); }
    if (b.dataset.page != null && entries[b.dataset.page]) showPage(entries[b.dataset.page]);
    if (b.dataset.topic) {
      $('question').value = '';
      search(b.dataset.topic, topics.find(t => t.key === b.dataset.topic).title);
    }
  });
  $('find').onsubmit = e => e.preventDefault();
  request('/api/slope-library').then(data => {
    places = data.slopes.filter(s => s.identity_status === 'confirmed').map(locationOf)
      .sort((a,b) => a.route.localeCompare(b.route,'zh-CN',{numeric:true}) ||
        (a.points[0] ?? Infinity) - (b.points[0] ?? Infinity) || a.name.localeCompare(b.name,'zh-CN'));
    if (!id) return initList();
    const place = places.find(p => p.id === id);
    if (place) return initDetail(place);
    $('lookup').innerHTML = '<div class="panel"><h1>找不到这处边坡</h1><p>档案可能已删除，或位置还没核对。</p><a href="./field.html">返回查找</a></div>';
  }).catch(() => { $('places').innerHTML = retry('无法读取边坡清单，请检查本机服务。'); });
})();
