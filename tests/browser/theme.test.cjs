const {test} = require('node:test');
const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const {basename, join} = require('node:path');
const {existsSync} = require('node:fs');

test('主题 · 从查边坡切换，首帧恢复，设置同步其他标签页', async t => {
  const channel = existsSync('C:/Program Files/Google/Chrome/Application/chrome.exe') ? 'chrome' : undefined;
  const browser = await chromium.launch({channel, headless:true});
  t.after(() => browser.close());
  const context = await browser.newContext();
  const root = 'http://theme.test/web/';
  await context.route('**/*', route => {
    const url = new URL(route.request().url());
    const file = basename(url.pathname);
    if (url.href.startsWith(root) && (/\.(css|html)$/.test(file) || ['theme.js','navigation.js'].includes(file)))
      return route.fulfill({path:join(__dirname,'../../web',file)});
    return route.fulfill({status:204});
  });
  await context.addInitScript(() => {
    new MutationObserver((records, observer) => {
      if (document.body) {
        window.firstTheme = document.documentElement.dataset.theme;
        observer.disconnect();
      }
    }).observe(document, {childList:true, subtree:true});
  });
  const page = await context.newPage();
  page.setDefaultTimeout(4000);
  await page.goto(root+'field.html');
  assert.equal(await page.evaluate(() => window.firstTheme), 'forest');
  const trigger = page.getByRole('button',{name:'切换主题'});
  await trigger.click();
  assert.ok(await page.locator('#theme-picker button').count() >= 4);
  await page.keyboard.press('Escape');
  assert.equal(await page.locator('#theme-picker').isVisible(), false);
  await trigger.click();
  await page.getByRole('button',{name:'墨玉深色'}).click();
  await page.reload();
  assert.equal(await page.evaluate(() => window.firstTheme), 'dark-jade');
  assert.equal(await page.evaluate(() => getComputedStyle(document.documentElement).colorScheme),'dark');
  const other = await context.newPage();
  await other.goto(root+'settings.html');
  assert.equal(await other.locator('.theme-choices [aria-pressed=true]').innerText(), '墨玉深色');
  const choices = other.locator('.theme-choices button');
  const ids = await choices.evaluateAll(buttons => buttons.map(button => button.value));
  for (const id of new Set([...ids, 'gov-blue','warm-paper','dark-jade'])) {
    await other.locator('.theme-choices [value="'+id+'"]').click();
    await page.waitForSelector('html[data-theme="'+id+'"]');
    const ratios = await page.evaluate(() => {
      const probe = document.createElement('span');
      document.body.append(probe);
      function luminance(token) {
        probe.style.color = 'var(--'+token+')';
        const rgb = getComputedStyle(probe).color.match(/[\d.]+/g).map(v => Number(v)/255);
        return rgb.reduce((sum,c,i) => sum + [0.2126,0.7152,0.0722][i] *
          (c <= 0.04045 ? c/12.92 : ((c+0.055)/1.055)**2.4), 0);
      }
      const pairs = [['ink','panel'],['muted','surface'],['accent','accent-soft'],['on-accent','accent'],
        ['danger','danger-soft'],['warning','warning-soft'],['success','success-soft'],
        ['graph-label','graph-node'],['graph-edge-text','graph-edge-bg'],
        ...['object','analysis','metric','source'].map(layer => ['graph-'+layer,'graph-node']),
        ['control-line','panel']];
      const values = pairs.map(([fg,bg]) => {
        const a = luminance(fg), b = luminance(bg);
        return [fg,(Math.max(a,b)+0.05)/(Math.min(a,b)+0.05)];
      });
      probe.remove();
      return values;
    });
    for (const [name, ratio] of ratios)
      assert.ok(ratio >= (name==='control-line'?3:4.5), id+' '+name+' '+ratio);
  }
  await other.locator('.theme-choices [value="forest"]').click();
  await other.reload();
  assert.equal(await other.evaluate(() => window.firstTheme), 'forest');
});
