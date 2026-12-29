/* Opt-in, localhost-only browser primitives. No provider URLs or credentials.
 * node tests/precredential_browser_fixture.cjs <path-to-playwright> <chromium>
 * Errors are consumed privately: output contains only fixed flags and counts.
 */
const http = require('http');
const assert = require('assert/strict');

(async () => {
  let browser, server;
  try {
    const { chromium } = require(process.argv[2]);
    let posts = 0, externalRequests = 0;
    server = http.createServer((req, res) => {
      if (req.method === 'POST') posts++;
      res.setHeader('Content-Type', 'text/html');
      if (req.url === '/rapid') {
        res.end('<script>location.replace("/settled")</script><div role="alert"></div>');
      } else if (req.url === '/slow') {
        setTimeout(() => res.end('inert'), 200);
      } else if (req.url === '/challenge') {
        res.end('<input autocomplete="one-time-code"><iframe title="challenge" src="about:blank"></iframe>');
      } else {
        res.end('<div role="alert"></div><div role="alert"></div><button>LOG IN</button><button>LOG IN</button>');
      }
    });
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
    const base = 'http://127.0.0.1:' + server.address().port;
    browser = await chromium.launch({ headless: true, executablePath: process.argv[3] });
    const context = await browser.newContext({
      storageState: {
        cookies: [{ name: 'fixture', value: 'inert', domain: '127.0.0.1', path: '/' }],
        origins: [{ origin: base, localStorage: [{ name: 'fixture', value: 'inert' }] }],
      },
      userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36',
      locale: 'en-US', timezoneId: 'America/New_York',
    });
    await context.route('**/*', route => {
      if (route.request().url().startsWith(base + '/')) return route.continue();
      externalRequests++;
      return route.abort();
    });
    const page = await context.newPage();
    page.setDefaultTimeout(3000);
    page.setDefaultNavigationTimeout(3000);
    const result = { rapid_trials: 30, initial_goto_errors: 0, primary_inspection_errors: 0, manual_content_errors: 0 };
    for (let i = 0; i < result.rapid_trials; i++) {
      try { await page.goto(base + '/rapid', { waitUntil: 'domcontentloaded' }); }
      catch { result.initial_goto_errors++; }
      // Same all() / is_visible() semantics as primary_recovery.visible().
      try {
        for (const item of await page.locator('[role="alert"]').all()) await item.isVisible();
      } catch { result.primary_inspection_errors++; }
      await page.waitForURL(base + '/settled');
      try { await page.waitForLoadState('domcontentloaded'); await page.content(); }
      catch { result.manual_content_errors++; }
    }
    result.saved_storage_loaded = await page.evaluate(() => localStorage.getItem('fixture') === 'inert');
    result.saved_cookie_loaded = (await context.cookies()).some(c => c.name === 'fixture' && c.value === 'inert');
    result.duplicate_buttons_counted = await page.getByRole('button', { name: 'LOG IN', exact: true }).count() === 2;
    try { await page.locator('[role="alert"]').isVisible(); }
    catch (error) { result.direct_ambiguous_locator = error.message.includes('strict mode violation'); }
    // An explicitly interrupted in-flight JS read demonstrates this driver
    // category, not that the actual primary locator sequence suffers this race.
    const read = page.evaluate(() => {
      window.fixtureReadStarted = true;
      return new Promise(() => {});
    }).then(() => false,
      error => error.message.toLowerCase().includes('execution context was destroyed'));
    await page.waitForFunction(() => window.fixtureReadStarted === true);
    await page.goto(base + '/challenge', { waitUntil: 'domcontentloaded' });
    result.interrupted_js_read = await read;
    result.visible_otp = await page.locator('input[autocomplete="one-time-code"]').isVisible();
    result.visible_captcha = await page.locator('iframe[title*="challenge" i]').isVisible();
    try { await page.goto(base + '/slow', { timeout: 1 }); }
    catch (error) { result.initial_goto_timeout = error.name === 'TimeoutError'; }
    await page.close();
    try { await page.goto(base + '/settled'); }
    catch (error) { result.page_closed = error.message.includes('has been closed'); }
    const fresh = await browser.newContext();
    const freshPage = await fresh.newPage();
    await fresh.route('**/*', route => route.request().url().startsWith(base + '/') ? route.continue() : route.abort());
    await freshPage.goto(base + '/settled');
    result.fresh_storage_empty = await freshPage.evaluate(() => localStorage.getItem('fixture') === null);
    await fresh.close();
    for (const key of ['saved_storage_loaded', 'saved_cookie_loaded', 'duplicate_buttons_counted',
      'direct_ambiguous_locator', 'interrupted_js_read', 'visible_otp', 'visible_captcha',
      'initial_goto_timeout', 'page_closed', 'fresh_storage_empty']) assert.equal(result[key], true);
    assert.equal(posts, 0); assert.equal(externalRequests, 0);
    result.credential_posts = posts; result.external_requests = externalRequests;
    console.log(JSON.stringify(result));
  } catch {
    console.log(JSON.stringify({ fixture_failed: true }));
    process.exitCode = 1;
  } finally {
    if (browser) await browser.close();
    if (server) { server.closeAllConnections(); await new Promise(resolve => server.close(resolve)); }
  }
})();
