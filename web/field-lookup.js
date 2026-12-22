/* Read-only search over filed locations and adopted PDF excerpts. No grade inference. */
(function () {
  'use strict';
  const norm = value => String(value ?? '').normalize('NFKC').toUpperCase().replace(/\s+/g, '');
  const meter = n => n == null || n === '' || !Number.isFinite(Number(n)) ? null : Number(n);
  function station(n) {
    if (n == null) return '';
    const km = Math.floor(n / 1000);
    const [m, frac] = (n - km * 1000).toFixed(3).split('.');
    return 'K' + km + '+' + m.padStart(3, '0') + (Number(frac) ? '.' + frac.replace(/0+$/, '') : '');
  }
  function locationOf(s) {
    const a = s.identity?.attributes || {}, start = meter(a.start_station_m), end = meter(a.end_station_m);
    const points = [start, end].filter(n => n != null);
    const range = [...new Set(points)].map(station).join(' – ');
    const route = a.route_code || '', side = a.side || '';
    const extra = [s.name, a.external_id, a.location, a.location_description].filter(Boolean).join(' ');
    return {id:s.id, revision:s.identity?.revision, name:s.name, route, side, range, points,
      search: norm([route, side, range, extra].join(' ')), sources:s.sources || 0};
  }
  function matches(place, query) {
    const within = n => place.points.length && Math.min(...place.points) <= n && n <= Math.max(...place.points);
    const terms = String(query).normalize('NFKC').trim().toUpperCase().split(/\s+/);
    return terms.every(term => {
      // A location search accepts explicit station notation. Names are searched verbatim.
      if (term===norm(place.route)) return true;
      if (norm(place.route).startsWith(term) && /\d$/.test(term)) return false;
      if (/^K?\d{5,}$/.test(term)) return !!within(Number(term.replace('K','')));
      if (/^K\d{1,4}$/.test(term) && place.points.length) {
        const km = Number(term.slice(1));
        return Math.min(...place.points) < (km+1)*1000 && Math.max(...place.points) >= km*1000;
      }
      const stations=term.split(/[～~至—–-]/).map(part=>part.match(/^K?(\d{1,6})(?:\+|公里)(\d{1,3}(?:\.\d+)?)米?$/));
      if (stations.every(Boolean)) return stations.every(([,km,m])=>within(Number(km)*1000+Number(m)));
      return place.search.includes(term);
    });
  }

  function excerpts(rows) {
    const seen = new Set();
    return rows.filter(r => {
      if (r.source_kind !== 'document_excerpt' || r.admissible !== true || !r.identity_ready ||
          r.issues?.length || !r.quote?.trim() || !r.source_hash || !Number.isInteger(r.page) || r.page <= 0) return false;
      const key = JSON.stringify([r.source_hash, r.page, r.label, r.field_code, r.value, r.stage, r.role, norm(r.quote)]);
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
  }
  const topics = [
    {key:'disaster_history', title:'灾害历史'},
    {key:'stability', title:'稳定性与推力'},
    {key:'protection_engineering', title:'防护工程'},
    {key:'cracks', title:'裂缝记录'},
  ];
  function answer(rows, input, section) {
    const q = norm(input);
    const found = rows.filter(r => section ? r.field_code?.split('.')[0] === section :
      q && [r.field, r.label, r.quote, r.value, r.unit].some(v=>norm(v).includes(q)));
    return {text:found.length?'以下为历史报告摘录。':'没有找到相符的摘录，可换个关键词，或查看全部原页。', rows:found};
  }
  const api = {locationOf, matches, excerpts, answer, topics};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else window.FieldLookup = api;
})();
