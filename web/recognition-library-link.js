(function(){
  const api=window.SlopeKGApi,debug=window.SlopeKGDebug;if(!api||!debug)return;
  // Recognition results are reviewed in the slope library.
  const library=document.createElement('section');library.className='card';library.id='recognitionLibraryBridge';
  library.innerHTML='<h2>边坡资料库</h2><p>入库前可一次查看和修改整份资料。</p><a class="button">打开本次资料 →</a>';
  document.querySelector('main').append(library);
  function libraryContext(){const c=debug.context(),a=library.querySelector('a');a.href=window.SlopeKGNav.withReturn('./slope-library.html?'+new URLSearchParams({route:c.route,run:c.run_id||'live',document:c.document||''}));}
  window.addEventListener('debugcontextchange',libraryContext);window.addEventListener('debughistorychange',libraryContext);libraryContext();
})();
