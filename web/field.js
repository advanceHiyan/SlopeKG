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
  let generation = 0, retryFrom = null, retryHint = '';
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
      '<div class="panel"><h3>还没有已建档边坡</h3><p>可以从资料库新建边坡，或先识别工程资料。</p><a href="./slope-library.html">去资料库新建边坡 →</a></div>');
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
    const kind = [r.document, '报告摘录'].filter(Boolean).join(' · ');
    const value = typeof r.value==='boolean' ? (r.value ? '是' : '否') :
      Array.isArray(r.value) ? r.value.join('、') : String(r.value ?? '');
    const unit = !r.unit || r.unit==='1' || r.unit==='坡比' || value.endsWith(r.unit) ? '' : ' '+r.unit;
    const role = {requirement:'要求', computed:'计算', design:'设计', observed:'调查', judgement:'评价'}[r.role];
    const stage = {current:'现状',design:'设计阶段',as_built:'竣工',historical:'历史'}[r.stage];
    const scope = [r.field,value+unit,r.label,stage,role].filter(Boolean).join(' · ');
    const body = r.quote;
    return '<article class="excerpt">' + (scope ? '<strong>' + esc(scope) + '</strong>' : '') +
      '<blockquote>' + esc(body) + '</blockquote><div class="ref"><small>' + kind +
      ' · 档案已采用' +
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
      data.has_sources ? '<p>这处档案还没有已采用的报告摘录。</p>' :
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
    } else if (retryHint) {
      $('notes').insertAdjacentHTML('afterbegin', '<p role="status" data-draft-status>' + retryHint + '</p>');
    }
  }
  async function readReview() {
    const history = await request(assessment + 'hybrid-history?' + target);
    const last = history.cases.find(item => !item.test_run && !item.test_only);
    if (!last) return null;
    const data = await request(assessment + 'hybrid-case?' + new URLSearchParams({case_id:last.case_id}));
    if (data.case?.case_id !== last.case_id || data.case.slope_id !== id) throw Error('研判记录与本边坡不符');
    if (data.case.test_run || data.case.test_only) return null;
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
  const fields = form.elements;
  const tabPrefix = 'slopekg.field.tab.v1:', privatePrefix = 'slopekg.field.private.v1:';
  const draftHint = $('draftStatus').textContent;
  const hour = 3600000;
  let draft = null, confirming = false, unlocking = false;
  const draftMessage = text => { $('draftStatus').textContent = text; };
  const owner = () => fields.observer.value.trim();
  const hasText = () => !!(fields.part.value || fields.description.value);
  const bytes = value => new TextEncoder().encode(value);
  const encode = value => btoa(String.fromCharCode(...new Uint8Array(value)));
  const decode = value => Uint8Array.from(atob(value), c => c.charCodeAt(0));

  // Session drafts never cross to localStorage. Only the opt-in encrypted
  // copy survives closing a tab. Expire untouched entries on the next visit.
  for (const [storage, prefix] of [['sessionStorage',tabPrefix],['localStorage',privatePrefix]]) {
    try {
      const store = window[storage];
      for (const key of Object.keys(store)) if (key.startsWith(prefix)) {
        try { if (JSON.parse(store.getItem(key)).expires <= Date.now()) store.removeItem(key); }
        catch (_) { /* Leave unreadable entries alone. */ }
      }
    } catch (_) { /* Restricted storage must not stop direct reporting. */ }
  }
  function slot(store,key,cipher) {
    let raw = store.getItem(key);
    if (raw && JSON.parse(raw).expires <= Date.now()) {
      store.removeItem(key);
      raw = null;
    }
    return {store,key,cipher,raw,owner:owner(),revision:notes.identity_revision,
      version:notes.version,sequence:0,offered:!!raw};
  }
  function draftControls() {
    fields.observer.readOnly = !!draft && !draft.offered;
    $('restoreDraft').hidden = !draft?.offered || !!draft.cipher || confirming;
    $('discardDraft').hidden = !draft;
    $('discardDraft').textContent = confirming ? '确认丢弃' : '丢弃草稿';
    $('keepDraft').hidden = !confirming;
    $('draftOptions').hidden = !!draft?.cipher || !!draft?.offered;
    $('save').disabled = busy || !!retryFrom || !!draft?.stale || unlocking;
  }
  function resetDraft() {
    draft = null;
    confirming = false;
    form.reset();
    fields.observed_at.value = fields.observed_at.max;
    $('draftOptions').open = false;
    $('draftSecret').value = '';
    $('draftCheck').hidden = $('formError').hidden = true;
    draftMessage(draftHint);
    draftControls();
  }
  function offerDraft() {
    if (draft && draft.owner === owner()) return;
    draft = null;
    confirming = false;
    draftMessage(draftHint);
    if (owner() && notes) {
      try {
        const entry = slot(sessionStorage,tabPrefix + JSON.stringify([id,owner()]));
        if (entry.raw) {
          draft = entry;
          draftMessage('本标签页有同名草稿。请确认是本人填写后再恢复。');
        }
      } catch (_) { draftMessage('浏览器未允许暂存。请在离开前保存记录。'); }
    }
    draftControls();
  }
  function unchanged(entry) {
    if (entry.store.getItem(entry.key) === entry.raw) return true;
    entry.stale = true;
    if (draft === entry) {
      draftMessage('草稿已在其他页面更新或删除。请复制当前内容，关闭后再核对。');
      draftControls();
    }
    return false;
  }
  function removeDraft(entry) {
    if (!entry) return true;
    entry.sequence++;
    try {
      if (!unchanged(entry)) return false;
      entry.store.removeItem(entry.key);
      return true;
    } catch (_) { return false; }
  }
  async function writeDraft(entry, pending=false) {
    const sequence = ++entry.sequence;
    const expires = Date.now() + (entry.cipher ? 7*24 : 12)*hour;
    const content = {id,owner:entry.owner,revision:entry.revision,version:entry.version,pending,
      part:fields.part.value,description:fields.description.value,observed_at:fields.observed_at.value};
    try {
      let record = {expires,content};
      if (entry.cipher) {
        if (draft === entry) draftMessage('正在加密暂存…');
        const iv = crypto.getRandomValues(new Uint8Array(12));
        const sealed = await crypto.subtle.encrypt({name:'AES-GCM',iv,additionalData:bytes(String(expires))},
          entry.cipher,bytes(JSON.stringify(content)));
        record = {expires,iv:encode(iv),sealed:encode(sealed)};
      }
      if (sequence !== entry.sequence || !unchanged(entry)) return false;
      const raw = JSON.stringify(record);
      entry.store.setItem(entry.key,raw);
      entry.raw = raw;
      if (draft === entry) draftMessage(entry.cipher ? '本机已加密暂存 7 天。关闭后需用口令找回。' :
        '已暂存至本标签页，最长 12 小时。共享设备离开前请丢弃或改用加密暂存。');
      return true;
    } catch (_) {
      if (draft === entry) draftMessage('暂存失败，请在离开前保存记录或复制内容。');
      return false;
    }
  }
  function autosave() {
    if (!notes || busy || unlocking || !owner() || draft?.offered || draft?.stale) return;
    if (!draft) {
      if (!hasText()) return;
      offerDraft();
      if (draft?.offered) return;
      try { draft = slot(sessionStorage,tabPrefix + JSON.stringify([id,owner()])); }
      catch (_) { return; }
    }
    if (draft.owner !== owner()) return;
    confirming = false;
    draftControls();
    writeDraft(draft, !!retryFrom || !$('draftCheck').hidden);
  }
  function restore(entry,content) {
    if (content.id !== id || content.owner !== owner() ||
      !['part','description','observed_at'].every(k => typeof content[k] === 'string')) throw Error();
    draft = entry;
    entry.offered = false;
    entry.stale = content.revision !== notes.identity_revision;
    for (const key of ['part','description','observed_at']) fields[key].value = content[key];
    const duplicate = notes.records.some(r => ['part','description','observed_at'].every(k=>r[k]===content[k].trim()));
    const check = content.pending || duplicate || content.version !== notes.version;
    $('draftCheck').hidden = entry.stale || !check;
    $('draftChecked').checked = false;
    draftMessage(entry.stale ? '边坡位置已变更。原草稿仅供复制，请重新核对位置后填写。' :
      check ? '记录有更新或可能已提交，请先核对已有记录，避免重复登记。' : '已恢复草稿，请核对后保存。');
    draftControls();
  }
  $('restoreDraft').onclick = () => {
    if (!draft?.offered || draft.owner !== owner() || !unchanged(draft)) return;
    if (hasText()) return draftMessage('请先复制并清空当前填写的位置和描述，再恢复原草稿。');
    try { restore(draft,JSON.parse(draft.raw).content); }
    catch (_) { draftMessage('草稿无法读取。可丢弃后重新填写。'); }
  };
  $('discardDraft').onclick = () => {
    if (!draft || busy || unlocking) return;
    if (!confirming) { confirming = true; draftControls(); return; }
    if (!removeDraft(draft)) return draftMessage('草稿已变化或无法删除。请关闭后重新核对。');
    const unclaimed = draft.offered;
    retryFrom = null;
    if (unclaimed) {
      draft = null;
      confirming = false;
      draftControls();
      autosave();
    } else resetDraft();
    if (!draft) draftMessage('草稿已丢弃。');
    $('refreshNotes').hidden = true;
  };
  $('keepDraft').onclick = () => { confirming = false; draftControls(); };

  async function privateSlot(secret) {
    const saltKey = 'slopekg.field.salt.v1';
    let salt = localStorage.getItem(saltKey);
    if (!salt) {
      salt = encode(crypto.getRandomValues(new Uint8Array(16)));
      localStorage.setItem(saltKey,salt);
    }
    const scope = bytes(JSON.stringify([salt,id,owner()]));
    const base = await crypto.subtle.importKey('raw',bytes(secret),'PBKDF2',false,['deriveBits']);
    const bits = await crypto.subtle.deriveBits({name:'PBKDF2',salt:scope,iterations:600000,hash:'SHA-256'},base,512);
    const cipher = await crypto.subtle.importKey('raw',bits.slice(32),'AES-GCM',false,['encrypt','decrypt']);
    return slot(localStorage,privatePrefix + encode(bits.slice(0,32)),cipher);
  }
  async function protect(recover) {
    if (busy || unlocking || draft?.cipher || draft?.offered) return;
    if (!owner()) return draftMessage('先填写记录人。');
    if (recover && (draft || hasText())) return draftMessage('请先处理当前填写内容，关闭后重新输入姓名和口令找回。');
    const secret = $('draftSecret').value;
    if (secret.trim().length < 8) return draftMessage('草稿口令至少 8 位。');
    if (!window.crypto?.subtle) return draftMessage('当前地址不支持加密暂存，请使用本机 localhost 或 HTTPS。');
    $('draftSecret').value = '';
    unlocking = true;
    dialog.inert = true;
    draftMessage('正在核对草稿…');
    try {
      const entry = await privateSlot(secret);
      if (recover) {
        if (!entry.raw) return draftMessage('未找到匹配草稿，请检查边坡、记录人和口令。');
        const data = JSON.parse(entry.raw);
        const clear = await crypto.subtle.decrypt({name:'AES-GCM',iv:decode(data.iv),additionalData:bytes(String(data.expires))},
          entry.cipher,decode(data.sealed));
        restore(entry,JSON.parse(new TextDecoder().decode(clear)));
      } else {
        if (entry.raw) return draftMessage('已有匹配的加密草稿，请先找回，避免覆盖。');
        const prior = draft;
        draft = entry;
        if (!await writeDraft(entry)) { draft = prior; return; }
        if (!removeDraft(prior)) draftMessage('已加密保存，但未能清除本标签页的旧草稿。');
      }
      $('draftOptions').open = false;
    } catch (_) { draftMessage('无法读取或保存加密草稿，请检查口令和浏览器存储权限。'); }
    finally { unlocking = false; dialog.inert = false; draftControls(); }
  }
  $('protectDraft').onclick = () => protect(false);
  $('unlockDraft').onclick = () => protect(true);
  $('draftSecret').onkeydown = e => { if (e.key === 'Enter') e.preventDefault(); };
  form.addEventListener('input',e => {
    if (e.target === fields.observer) offerDraft();
    else if (e.target.name) autosave();
  });
  fields.observer.onchange = () => { offerDraft(); autosave(); };
  fields.observed_at.onchange = autosave;
  $('report').onclick = () => {
    const now = new Date();
    const today = new Date(now.getTime()-now.getTimezoneOffset()*60000).toISOString().slice(0,10);
    form.elements.observed_at.max = today;
    if (!retryFrom) {
      resetDraft();
      retryHint = '';
      $('notes').querySelector('[data-draft-status]')?.remove();
    } else if (retryFrom !== generation) {
      retryFrom = null;
      $('report').textContent = '＋ 记下新情况';
      $('notes').querySelector('[data-draft-status]')?.remove();
      $('formError').textContent = '已恢复填写内容。请确认未重复登记后再保存。';
    }
    $('refreshNotes').hidden = !retryFrom;
    draftControls();
    dialog.showModal();
  };
  function leaveNote() {
    $('draftSecret').value = '';
    if (draft && retryFrom) {
      retryHint = draft.cipher ? '请核对已有记录，再输入记录人和口令找回加密草稿。' :
        '请核对已有记录，再输入相同记录人恢复本页草稿。';
      retryFrom = null;
    }
    if (!retryFrom) resetDraft();
  }
  window.addEventListener('pagehide', () => {
    if (dialog.open) dialog.close();
    retryFrom = null;
    resetDraft();
  });
  $('refreshNotes').onclick = () => {
    if (busy || !retryFrom) return;
    dialog.close();
    leaveNote();
    load();
    $('reports').scrollIntoView({block:'nearest'});
  };
  $('phenomena').onclick = e => {
    if (e.target.tagName !== 'BUTTON') return;
    const text = form.elements.description;
    if (!text.value.includes(e.target.textContent)) text.value = [text.value, e.target.textContent].filter(Boolean).join('，');
    autosave();
  };
  dialog.oncancel = e => { if (busy || unlocking) e.preventDefault(); else leaveNote(); };
  form.onsubmit = async e => {
    e.preventDefault();
    if (busy || !notes || retryFrom || unlocking || draft?.stale) return;
    if (draft && (draft.offered || draft.owner !== owner())) return draftMessage('请先恢复或丢弃本页草稿。');
    if (!$('draftCheck').hidden && !$('draftChecked').checked) return draftMessage('请先核对最新记录并勾选确认，避免重复登记。');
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
      const posting = draft;
      if (posting) {
        await writeDraft(posting,true);
        if (posting.stale || posting !== draft) return;
      }
      const data = await request(notesApi, {method:'POST', body:{...inputs, version:notes.version},timeoutMs:30000});
      if (!samePlace(data)) throw Error('现场记录回执与当前边坡不一致');
      const removed = removeDraft(posting);
      resetDraft();
      showNotes(data);
      $('notes').insertAdjacentHTML('afterbegin','<p class="success">已保存到项目，未对外发送。</p>');
      if (!removed) $('notes').insertAdjacentHTML('afterbegin','<p class="error">本机草稿有变化或无法清除，请勿重复登记。</p>');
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
      draftControls();
    }
  };
  document.addEventListener('click', e => {
    if (!$('tools').contains(e.target)) $('tools').open = false;
    const b = e.target.closest('button');
    if (!b) return;
    if (b.hasAttribute('data-close') && !busy && !unlocking) {
      const modal = b.closest('dialog');
      modal.close();
      if (modal === dialog) leaveNote();
    }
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
    places = data.slopes.map(locationOf)
      .sort((a,b) => a.route.localeCompare(b.route,'zh-CN',{numeric:true}) ||
        (a.points[0] ?? Infinity) - (b.points[0] ?? Infinity) || a.name.localeCompare(b.name,'zh-CN'));
    if (!id) return initList();
    const place = places.find(p => p.id === id);
    if (place) return initDetail(place);
    $('lookup').innerHTML = '<div class="panel"><h1>找不到这处边坡</h1><p>请返回列表重新查找，确认档案是否存在。</p><a href="./field.html">返回查找</a></div>';
  }).catch(() => { $('places').innerHTML = retry('无法读取边坡清单，请检查本机服务。'); });
})();
