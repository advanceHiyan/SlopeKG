(function(){
  const api=window.SlopeKGApi,debug=window.SlopeKGDebug;if(!api||!debug)return;
  // Recognition results are reviewed in the slope library.
  const library=document.createElement('section');library.className='card';library.id='recognitionLibraryBridge';
  library.innerHTML='<h2>核对识别结果</h2><p>保存识别结果 → 选择所属边坡 → 核对并采用属性</p><a class="button">保存结果 / 继续核对 →</a>';
  document.querySelector('main').append(library);
  function libraryContext(){const c=debug.context(),a=library.querySelector('a');a.href=window.SlopeKGNav.withReturn('./slope-library.html?'+new URLSearchParams({route:c.route,run:c.run_id||'live',document:c.document||''}));}
  window.addEventListener('debugcontextchange',libraryContext);window.addEventListener('debughistorychange',libraryContext);libraryContext();
})();
