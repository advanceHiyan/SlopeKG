(function(){
  const api=window.SlopeKGApi,debug=window.SlopeKGDebug;if(!api||!debug)return;
  // Recognition results are reviewed in the slope library.
  const library=document.createElement('section');library.className='card';library.id='recognitionLibraryBridge';
  library.innerHTML='<h2>边坡资料库</h2><p>对照当前值和原文，决定采用哪些属性。</p><a class="button">打开本次资料 →</a>';
  document.querySelector('main').append(library);
  function libraryContext(){
    const c=debug.context(),a=library.querySelector('a');
    library.hidden=!debug.supported(c.route)||!c.document||c.run_id.startsWith('history-');
    if(library.hidden){a.removeAttribute('href');return;}
    a.href=window.SlopeKGNav.withReturn('./slope-review.html?'+new URLSearchParams({route:c.route,run:c.run_id||'live',document_id:c.document}));
  }
  window.addEventListener('debugrecordstatechange',libraryContext);
  window.addEventListener('debugcontextchange',libraryContext);window.addEventListener('debughistorychange',libraryContext);libraryContext();
})();
