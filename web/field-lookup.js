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
    let left = norm(query).replace(/(\d+)公里(\d+)米/g,'K$1+$2').replace(/[～~至—–-]/g,' ');
    if (!left) return true;
    const route = String(query).normalize('NFKC').trim().toUpperCase().match(/^[GSXYCZ]\s*\d{1,5}/)?.[0]?.replace(/\s+/g,'');
    if (route) {
      if (norm(place.route) !== route) return false;
      left = left.slice(route.length);
    }
    for (const side of ['左', '右']) {
      if (!left.includes(side)) continue;
      if (!norm(place.side).includes(side)) return false;
      left = left.replace(new RegExp(side + '(?:侧|边)?(?:边坡)?', 'g'), '');
    }
    const within = n => place.points.length && Math.min(...place.points) <= n && n <= Math.max(...place.points);
    let ok = true;
    left = left.replace(/K?(\d{1,6})\+(\d{1,3}(?:\.\d+)?)(?![\d.])/g, (_, km, m) => {
      ok = ok && within(Number(km) * 1000 + Number(m));
      return '';
    }).trim();
    if (!ok || left.includes('+')) return false;
    if (/^K?\d{5,}$/.test(left)) return !!within(Number(left.replace('K', '')));
    if (/^K?\d{1,4}$/.test(left) && place.points.length) {
      const km = Number(left.replace('K', ''));
      return (Math.min(...place.points) < (km+1)*1000 && Math.max(...place.points) >= km*1000)
        || norm(place.route).includes(left);
    }
    return left.split(/\s+/).every(term => place.search.includes(term));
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
    {key:'history', title:'以前发生过什么？', query:/以前|历史|发生|什么问题|什么情况|出过|过去/,
      ranks:[/变形破坏现象|灾害历史|曾发生|发生过.*破坏|灾害类型及规模/, /发展趋势|破坏特征|危岩特征|病害描述/, /灾害类型|灾害规模|灾害情况|崩塌成因/]},
    {key:'rain', title:'大雨时报告怎么说？', query:/降雨|大雨|暴雨|下雨|雨天|雨季|饱和/,
      ranks:[/暴雨.*(?:欠稳定|不稳定|基本稳定|稳定性)|雨季.*(?:崩塌|落石|滑坡|变形)/, /暴雨|雨季|降雨|下雨|雨天|强降水/, /饱和.*(?:欠稳定|不稳定|基本稳定)/]},
    {key:'protection', title:'这里做过防护吗？', query:/治理|防护|做过|施工|建成|竣工|处[理治]|防治|护坡|加固|拦石|挂网|修过/,
      ranks:[/竣工|建成|已实施|已设置|已设有|已修建|已完成|没有防护|未.*防护|无防护设施|防护现状/, /防治建议|建议.*方案|治理方案|处治方案|建议.*清危|防护措施建议/, /防护网|拦石墙|挡土墙|挂网/]},
    {key:'part', title:'哪里有危岩或落石？', query:/危岩|落石|掉石|掉块|滚石|石头|崩塌|碎石/,
      ranks:[/位置.*(?:坡顶|坡体|坡脚|坡面)/, /危岩特征|发展趋势|破坏特征|危岩体特征|变形破坏现象/, /危岩|落石|掉块|崩塌/]},
    {key:'size', query:/多高|高度|坡高|多陡|坡度|多长|长度/, ranks:[/坡高|坡度|坡长|高度约|影响长度/]},
    {key:'crack', query:/开裂|裂缝|裂隙/, ranks:[/裂缝|裂隙|开裂/]},
    {key:'water', query:/排水|渗水|积水|涌水|漏水/, ranks:[/排水|渗水|积水|涌水|漏水/]},
    {key:'stability',query:/稳定|系数/,ranks:[/整体边坡.*稳定|单个危岩体.*稳定|稳定性系数.*欠稳定/, /稳定性|稳定系数|欠稳定|不稳定/]},
  ];
  function answer(rows, input) {
    const q = norm(input).replace(/[?？。！!]/g,'');
    if (/今天|现在|当前|目前|此刻|安全|危险吗|风险|通行|能走|封路|能过|可以过|能不能|放行|会不会|怎么办|如何做|该做|作业|预警|撤离/.test(q)) {
      return {text:'这里的资料不能确认今天是否安全，也不能据此决定通行或作业。请按现场负责人的最新要求执行。', rows:[]};
    }
    const topic = topics.find(t => t.key === input) || topics.find(t => t.key !== 'history' && t.query.test(q))
      || topics.find(t => t.query.test(q));
    const ranked = rows.map(r => {
      const words = topic?.key === 'crack' && !r.field_code ? r.quote : [r.field, r.label, r.quote].join(' ');
      if (topic?.key === 'part' && !/危岩|落石|崩塌|掉块/.test(words + r.label)) return {r,rank:-1};
      if (topic?.key === 'rain' && !/暴雨|雨季|降雨|下雨|雨天|强降水|饱和/.test(words)) return {r,rank:-1};
      if (topic?.key === 'size' && /多高|坡高/.test(q) && !/坡高|边坡高/.test(words)) return {r,rank:-1};
      if (topic?.key === 'size' && /多陡|坡度/.test(q) && !/坡度/.test(words)) return {r,rank:-1};
      const rank = topic ? topic.ranks.findIndex(re => re.test(words)) :
        (q.length >= 2 && norm(words).includes(q) ? 0 : -1);
      const table = /^\s*\d+\s*K\d+\+/.test(r.quote);
      return {r,rank:rank < 0 ? -1 : table ? rank+4 : rank};
    }).filter(x => x.rank >= 0 && (x.r.field_code || !/^[\d.\s]+$/.test(x.r.quote)))
      .sort((a,b) => a.rank - b.rank);
    const found = ranked.map(x => x.r);
    if (!found.length) return {text:'在这处边坡的报告摘录里没找到相关内容。可以换个关键词，或请资料员核对原文。', rows:[]};
    let text = {
      rain:'下面是报告中与雨天或饱和状态有关的记录。单块危岩的结果只适用于那块岩石。',
      protection:'这是报告当时的记录。建议的工程有没有做完，还要看施工或验收记录。',
      stability:'整段边坡和单块危岩要分开看。报告中的计算只适用于当时所列的条件。',
      history:'报告当时这样记录这处边坡。', part:'报告提到的部位和现象如下。'
    }[topic?.key] || '在历史报告里找到了相关摘录。';
    if (topic?.key === 'history') {
      // Explain vocabulary without expanding a partial quote into a new site assessment.
      const visible = found.slice(0,2);
      if (visible.some(r => /危岩/.test(r.quote))) text = '报告里说的“危岩”，指的是可能掉下来或滑下来的岩块。';
      else if (visible.some(r => /崩塌/.test(r.quote))) text = '报告里说的“崩塌”，指的是坡上的岩石或土体突然掉落、翻滚。';
    }
    if (topic?.key === 'rain' && found.every(r => /危岩/.test(r.label) && /暴雨工况\s*[\d.]+\s*欠稳定/.test(r.quote)
          && !/基本稳定|现状工况|天然工况/.test(r.quote))) {
      text = '报告把暴雨下的这些岩块评为“欠稳定”。这个判断只针对危岩，不能当作整段边坡今天的情况。';
    }
    return {text, rows:found};
  }
  function reviewState(data) {
    if (!data) return '暂无专业研判记录';
    if (data.read_only || data.stale_reasons?.length) return '旧研判需重新核对';
    const latest = data.results?.filter(r => !r.question).at(-1);
    if (!latest) return '已选好资料，等待研判结果';
    if (latest.status === 'failed') return '本次研判未成功';
    const review = data.reviews?.filter(r => r.result_id === latest.result_id).at(-1);
    if (review?.decision === 'needs_evidence' || latest.assessment?.decision === 'abstain') return '研判还需补充资料';
    if (review?.decision === 'disagree') return '复核未通过';
    if (review?.decision === 'agree') return '历史研判已复核';
    return latest.status === 'calculated' ? '试算结果待核对' : '研判结果待复核';
  }
  const api = {locationOf, matches, excerpts, answer, topics, reviewState};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else window.FieldLookup = api;
})();
