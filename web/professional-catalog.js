(() => {
  'use strict';
  const {requestJson} = window.SlopeKGApi;
  const methods = {
    stable:'“非常稳定、不会变形”依据核查',
    stability_gb:'滑坡稳定系数分档', stability_3334:'滑坡正常工况稳定状态',
    thrust_3334:'滑坡支挡设计推力与工况试算', bishop_d30:'简化毕肖普法（Bishop）',
    circular_project_20261127:'圆弧滑动法', planar_project_20261127:'平面滑动法',
  };
  // Keep the original identifiers for anchors, requests and searching.
  function present(r) {
    return {...r, title:methods[r.method] || r.title,
      searchTerms:[r.title,r.source]};
  }
  async function load() {
    const [catalog,dictionary] = await Promise.all([
      requestJson('/api/professional/rules'),
      requestJson('/api/attribute-dictionary').catch(()=>null)
    ]);
    return {rules:catalog.rules.map(present), changes:catalog.changes || [],
      fields:dictionary?.compiled_contract?.fields || []};
  }
  window.SlopeKGProfessional = {load};
})();
