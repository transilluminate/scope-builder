#!/usr/bin/env node
// Browser tests for a built Scope Builder page, driven over the Chrome DevTools
// Protocol with Node's own fetch and WebSocket (Node 22+). No npm packages.
//
//   node tests/e2e/run.mjs [path/to/index.html] [--only name,name] [--ai | --no-ai]
//
// Default page: dist/krft/index.html. The AI one-liner tests run when the page has
// AI summaries; otherwise the suite checks that none are shown. On a public build it
// also checks every summary has a source or a no-source label. Exits 1 if anything fails.
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const args = process.argv.slice(2);
const flag = f => args.includes(f);
const onlyIdx = args.indexOf('--only');
const ONLY = onlyIdx >= 0 ? args[onlyIdx + 1].split(',') : null;
const pageArg = args.find((a, i) => !a.startsWith('--') && args[i - 1] !== '--only');
const PAGE = path.resolve(ROOT, pageArg || 'dist/krft/index.html');
if (!fs.existsSync(PAGE)) { console.error(`No built page at ${PAGE}. Run python3 build.py first.`); process.exit(2); }
const DIR = path.dirname(PAGE), FILE = path.basename(PAGE);
const TRUST = path.basename(DIR), SITE = path.dirname(DIR);
const relLocal = path.relative(path.join(ROOT, 'local', 'dist'), PAGE);
const IS_LOCAL = !relLocal.startsWith('..') && !path.isAbsolute(relLocal);
const AI = flag('--ai') ? true : flag('--no-ai') ? false : fs.readFileSync(PAGE, 'utf8').includes('"__oneliners"');
const DRAFT = `scope-builder/draft/${TRUST}`;
const CHROME = process.env.CHROME_BIN || process.env.CHROME ||
  path.join(os.homedir(), 'Library/Caches/ms-playwright/chromium_headless_shell-1248/chrome-headless-shell-mac-arm64/chrome-headless-shell');
if (!fs.existsSync(CHROME)) { console.error(`Chrome not found at ${CHROME}; set CHROME_BIN.`); process.exit(2); }
const OUT = fs.mkdtempSync(path.join(os.tmpdir(), 'scope-e2e-'));
const wait = ms => new Promise(r => setTimeout(r, ms));
let loadsN = 0;

// ---- static server for the dist folder above the trust (so ../icons, about.html, legal.html and storage work as on the site)
const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json', '.webmanifest': 'application/manifest+json', '.png': 'image/png', '.svg': 'image/svg+xml' };
const server = http.createServer((req, res) => {
  const p = path.join(SITE, decodeURIComponent(new URL(req.url, 'http://x').pathname));
  if (!p.startsWith(SITE) || !fs.existsSync(p) || fs.statSync(p).isDirectory()) { res.writeHead(404); return res.end(); }
  res.writeHead(200, { 'content-type': TYPES[path.extname(p)] || 'application/octet-stream' });
  fs.createReadStream(p).pipe(res);
});
await new Promise(r => server.listen(0, '127.0.0.1', r));
const BASE = `http://127.0.0.1:${server.address().port}/${encodeURIComponent(TRUST)}/`;

// ---- Chrome
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'scope-e2e-chrome-'));
const chrome = spawn(CHROME, ['--headless', '--remote-debugging-port=0', `--user-data-dir=${profile}`, '--no-first-run', '--no-default-browser-check', 'about:blank'], { stdio: 'ignore' });
let port;
for (let i = 0; i < 100 && !port; i++) { await wait(100); try { port = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0]; } catch {} }
if (!port) { console.error('Chrome did not start'); chrome.kill(); process.exit(2); }

const connect = url => new Promise((res, rej) => {
  const ws = new WebSocket(url); let id = 0; const pending = {}, listeners = [];
  ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pending[m.id]) { pending[m.id](m); delete pending[m.id]; } else listeners.forEach(f => f(m)); };
  ws.onerror = rej;
  ws.onopen = () => res({
    send: (method, params = {}) => new Promise((r, j) => { pending[++id] = m => m.error ? j(new Error(method + ': ' + m.error.message)) : r(m.result); ws.send(JSON.stringify({ id, method, params })); }),
    on: f => listeners.push(f), close: () => ws.close(),
  });
});
const browser = await connect(JSON.parse(await (await fetch(`http://127.0.0.1:${port}/json/version`)).text()).webSocketDebuggerUrl);

// One fresh browser context (empty storage) and page per test.
async function newPage() {
  const { browserContextId } = await browser.send('Target.createBrowserContext');
  const { targetId } = await browser.send('Target.createTarget', { url: 'about:blank', browserContextId });
  const cdp = await connect(`ws://127.0.0.1:${port}/devtools/page/${targetId}`);
  const errors = [], loads = [], missing = [];
  let promptText = 'x';
  cdp.on(m => {
    if (m.method === 'Runtime.exceptionThrown') errors.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
    if (m.method === 'Page.javascriptDialogOpening') cdp.send('Page.handleJavaScriptDialog', { accept: true, promptText }).catch(() => {});
    if (m.method === 'Log.entryAdded' && /Content Security Policy/i.test(m.params.entry.text)) errors.push('CSP: ' + m.params.entry.text.slice(0, 200));
    if (m.method === 'Network.responseReceived' && m.params.response.status >= 400) missing.push(m.params.response.status + ' ' + m.params.response.url.replace(BASE, ''));
    if (m.method === 'Page.loadEventFired') loads.splice(0).forEach(f => f());
  });
  await cdp.send('Page.enable'); await cdp.send('Runtime.enable'); await cdp.send('Network.enable'); await cdp.send('Log.enable');
  const downloads = fs.mkdtempSync(path.join(OUT, 'dl-'));
  await browser.send('Browser.setDownloadBehavior', { behavior: 'allow', downloadPath: downloads, browserContextId });
  const P = {
    errors, missing, downloads, send: cdp.send,
    setPrompt: t => { promptText = t; },
    // evaluate in a block so const/let never clash between calls; promises are awaited
    ev: async x => { const r = await cdp.send('Runtime.evaluate', { expression: '{' + x + '\n}', returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('page: ' + (r.exceptionDetails.exception?.description || r.exceptionDetails.text) + '\n  in: ' + x.slice(0, 160)); return r.result.value; },
    // a fresh query on the page's own URL forces a real reload: a navigation that only changes the #hash would not reload
    go: async u => { if (u.startsWith(FILE)) u = FILE + '?r=' + (++loadsN) + u.slice(FILE.length); const loaded = new Promise(r => loads.push(r)); await cdp.send('Page.navigate', { url: BASE + u }); await Promise.race([loaded, wait(5000)]); await wait(400); },
    // poll a page expression until it is truthy (or time runs out); returns its last value
    until: async (x, ms = 3000) => { let v; for (const t0 = Date.now(); Date.now() - t0 < ms; await wait(100)) if ((v = await P.ev(x))) break; return v; },
    hash: async h => { await P.ev(`location.hash = ${JSON.stringify(h)}`); await wait(500); },
    viewport: (width, height, mobile = false) => cdp.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile }),
    dark: () => cdp.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'dark' }] }),
    shot: async name => { const s = await cdp.send('Page.captureScreenshot', { format: 'png' }); fs.writeFileSync(path.join(OUT, name), Buffer.from(s.data, 'base64')); },
    close: async () => { cdp.close(); await browser.send('Target.closeTarget', { targetId }).catch(() => {}); await browser.send('Target.disposeBrowserContext', { browserContextId }).catch(() => {}); },
  };
  await P.viewport(1100, 1000);
  return P;
}

// ---- tiny harness
let passed = 0, failed = 0; const failures = [];
const tests = [];
const test = (name, fn, when = true) => tests.push({ name, fn, when });
function ok(name, cond, extra = '') {
  if (cond) passed++; else { failed++; failures.push(`${current}: ${name}${extra ? ' [' + extra + ']' : ''}`); }
  console.log(`  ${cond ? 'PASS' : 'FAIL'} ${name}${extra && !cond ? '  [' + extra + ']' : ''}`);
}
let current = '';
const skip = (name, why) => console.log(`  SKIP ${name} (${why})`);

// ---- shared page snippets
const vis = id => `!document.getElementById('${id}').hidden`;
const MODE = `[...document.querySelectorAll('.modes a[aria-current]')].map(a => a.dataset.mode).join()`;
const setProf = v => `{ const p = document.getElementById('prof'); p.value = ${JSON.stringify(v)}; p.dispatchEvent(new Event('change', { bubbles: true })); }`;
const chip = p => `document.querySelector('.pchip[data-p="${p}"]').click();`;
const setSel = (sel, v) => `{ const s = document.querySelector(${JSON.stringify(sel)}); s.value = ${JSON.stringify(v)}; s.dispatchEvent(new Event('change', { bubbles: true })); }`;
const decVal = k => `document.querySelector('select.dec[data-key="${k}"]')?.value ?? 'none'`;
const draftDec = `(JSON.parse(localStorage.getItem('${DRAFT}') || '{}').dec || {})`;

// 1. Build, Check and Document journeys: autosave, scope links, start over, info pages
test('journeys', async P => {
  await P.go(FILE);
  ok('fresh: build mode', await P.ev(MODE) === 'build' && await P.ev(vis('buildMode')));
  ok('fresh: steps shown, nothing ticked', await P.ev(vis('setup')) && await P.ev(`!document.querySelector('.pchip[aria-pressed=true]')`));
  await P.ev(`window.confirm = () => true; ${setProf('paramedic_ip')} ${chip('core')} ${chip('ed-resus')}
    document.querySelectorAll('select.bulk').forEach(b => { b.value = 'include'; b.dispatchEvent(new Event('change', { bubbles: true })); })`);
  await P.ev(setSel('select.dec[data-key^="paracetamol|PO"]', 'restricted'));
  await P.ev(`const n = document.querySelector('input.note[data-key^="paracetamol|PO"]'); n.value = 'Max 4 g a day'; n.dispatchEvent(new Event('input', { bubbles: true }))`);
  const count1 = await P.ev(`document.getElementById('tabCount').textContent`);
  ok('scope has medicines in it', !!count1, count1);
  await wait(500);
  await P.go(FILE + '#build');
  ok('autosave: decisions survive a refresh', await P.ev(`document.getElementById('tabCount').textContent`) === count1, count1);
  ok('autosave: profession and profiles survive', await P.ev(`document.getElementById('prof').value === 'paramedic_ip' && document.querySelector('.pchip[data-p="ed-resus"]')?.getAttribute('aria-pressed') === 'true'`));
  ok('autosave: restriction note survives', await P.ev(`document.querySelector('input.note[data-key^="paracetamol|PO"]')?.value`) === 'Max 4 g a day');
  ok('autosave: steps still shown when returning', await P.ev(vis('setup')));
  const hoverMode = async on => { const [x, y] = await P.ev(`const r = document.querySelector('.modes a${on ? '[aria-current]' : ':not([aria-current])'}').getBoundingClientRect(); [r.x + r.width / 2, r.y + r.height / 2]`); await P.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y }); await wait(300); return P.ev(`getComputedStyle(document.querySelector('.modes a:hover')).backgroundColor`); };
  const offHover = await hoverMode(false), onHover = await hoverMode(true);
  ok('the mode that is on still looks on under the pointer', onHover === 'rgba(0, 0, 0, 0)' && offHover !== onHover, `${onHover} / ${offHover}`);
  await P.go('about.html');
  ok('about: has the three modes and a menu', await P.ev(`document.querySelectorAll('.modes a').length === 3 && !!document.getElementById('more')`));
  await P.ev(`document.querySelector('.modes a[href$="#check"]').click()`); await wait(1300);
  ok('about -> Check: draft still there', await P.ev(MODE) === 'check' && (await P.ev(`document.getElementById('vCounts').textContent`)).includes(count1));
  await P.hash('#document');
  ok('document mode shows your details', await P.ev(MODE) === 'document' && await P.ev(`!!document.getElementById('p_name')`));
  await P.ev(`const e = document.getElementById('p_name'); e.value = 'Test Person'; e.dispatchEvent(new Event('input', { bubbles: true }))`);
  await P.go(FILE + '#document');
  ok('details survive a refresh', await P.ev(`document.getElementById('p_name').value`) === 'Test Person');
  ok('document shows the name', (await P.ev(`document.getElementById('doc').textContent`)).includes('Test Person'));
  ok('document has no link controls', await P.ev(`!document.getElementById('share') && !document.querySelector('#docMode #vLink')`));
  await P.hash('#check'); await wait(300);
  const payload = await P.ev(`document.getElementById('vLink').value`);
  ok('check shows the scope link payload', /^[zt][A-Za-z0-9_-]+$/.test(payload || ''), (payload || '').slice(0, 20));
  ok('check: keep and copy enabled', await P.ev(`!document.getElementById('copyUrl').disabled && !document.getElementById('vKeepBtn').disabled`));
  await P.hash('#document');
  const ctx = await P.ev(`(async () => { const b = Uint8Array.from(atob(${JSON.stringify(payload)}.slice(1).replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0)); const raw = new Uint8Array(await new Response(new Blob([b]).stream().pipeThrough(new DecompressionStream('deflate-raw'))).arrayBuffer()); return new TextDecoder().decode(raw).split('\\n').filter(l => /^[tpcf]=/.test(l)).join(' | '); })()`);
  ok('link carries profiles (f=)', ctx.includes('f=core') && ctx.includes('ed-resus'), ctx);
  const fpDraft = await P.ev(`document.querySelector('#doc .docfp code.fp').textContent`);
  await P.ev(`window.confirm = () => true; document.getElementById('startOver').click()`); await wait(300);
  ok('start over: empty draft, nothing picked', await P.ev(`document.getElementById('tabCount').textContent`) === '' && await P.ev(`!document.querySelector('.pchip[aria-pressed=true]')`));
  await P.ev(`window.confirm = () => true; ${setProf('nurse_ip')} ${chip('core')}`); await wait(300);
  await P.ev(setSel('select.dec:not([disabled])', 'include')); await wait(400);
  await P.go(FILE + '#s=' + payload);
  ok('link: opens in Check with a banner', await P.ev(MODE) === 'check' && await P.ev(vis('linkBar')));
  ok('link: same fingerprint as the draft it came from', await P.ev(`document.querySelector('#vCode code').textContent`) === fpDraft, fpDraft);
  ok('link: profession from the link', await P.ev(`document.getElementById('vProf').value`) === 'paramedic_ip');
  await P.ev(`document.querySelector('#linkBar [data-act=leave]').click()`); await wait(500);
  ok('back to draft: different fingerprint', await P.ev(`document.querySelector('#vCode code').textContent`) !== fpDraft);
  await P.ev(`const i = document.getElementById('vLink'); i.focus(); i.value = location.href.split('#')[0] + '#s=' + ${JSON.stringify(payload)}; i.dispatchEvent(new Event('change'))`);
  await P.until(`${vis('linkBar')} && document.querySelector('#vCode code').textContent === ${JSON.stringify(fpDraft)}`);
  ok('pasted link opens that scope in Check', await P.ev(vis('linkBar')) && await P.ev(`document.querySelector('#vCode code').textContent`) === fpDraft, await P.ev(`document.getElementById('vLinkNote').textContent`));
  await P.ev(`const i = document.getElementById('vLink'); i.value = 'not a link'; i.dispatchEvent(new Event('change'))`); await wait(500);
  ok('bad paste says so, scope unchanged', (await P.ev(`document.getElementById('vLinkNote').textContent`)).includes("isn't a scope link") && await P.ev(`document.querySelector('#vCode code').textContent`) === fpDraft);
  await P.go(FILE + '#check');
  ok('refresh keeps the shared scope open', await P.ev(vis('linkBar')));
  await P.hash('#build');
  ok('build with a shared scope open offers a copy', await P.ev(vis('linkBuild')) && !(await P.ev(vis('buildMode'))));
  await P.ev(`document.querySelector('#linkBar [data-act=leave]').click()`); await wait(400);
  ok('back to my draft: banner gone, own draft', !(await P.ev(vis('linkBar'))) && await P.ev(`document.getElementById('prof').value`) === 'nurse_ip');
  await P.go(FILE + '#s=' + payload);
  await P.ev(`window.confirm = () => true; document.querySelector('#linkBar [data-act=copy]').click()`); await wait(500);
  ok('edit a copy: draft gets the link\'s profession and profiles', await P.ev(`document.querySelector('.pchip[data-p="ed-resus"]')?.getAttribute('aria-pressed')`) === 'true' && await P.ev(`document.getElementById('prof').value`) === 'paramedic_ip');
  ok('edit a copy: build mode, no banner', await P.ev(MODE) === 'build' && !(await P.ev(vis('linkBar'))));
  ok('edit a copy: note carried over', await P.ev(`document.querySelector('input.note[data-key^="paracetamol|PO"]')?.value`) === 'Max 4 g a day');
  await P.go('legal.html'); await P.ev(`document.querySelector('.modes a[href$="#build"]').click()`); await wait(1300);
  ok('legal -> Build: draft intact', await P.ev(MODE) === 'build' && await P.ev(`document.getElementById('tabCount').textContent`) === count1);
});

// 2. The step-by-step builder
test('builder', async P => {
  await P.go(FILE);
  ok('nothing ticked by default, Show the medicines disabled', await P.ev(`document.querySelectorAll('.pchip[aria-pressed=true]').length === 0 && document.getElementById('setupDone').disabled`));
  ok('"All" chip present', await P.ev(`!!document.querySelector('.pchip[data-p="*"]')`));
  await P.shot('builder-fresh.png');
  await P.ev(`const p = document.getElementById('prof'); p.value = p.options[1].value; p.dispatchEvent(new Event('change')); ${chip('core')}`); await wait(300);
  ok('steps keep their numbers', await P.ev(`[...document.querySelectorAll('.step .num')].map(n => n.textContent).join('')`) === '12345');
  await P.ev(`document.querySelectorAll('details.group').forEach(d => d.open = true); for (let i = 0; i < 400; i++) { const s = [...document.querySelectorAll('select.dec')].find(s => !s.disabled && !s.value); if (!s) break; s.value = s.options[1].value; s.dispatchEvent(new Event('change', { bubbles: true })); }`); await wait(400);
  const note = await P.ev(`document.getElementById('reviewNote').textContent`);
  ok('step 3 says all reviewed', note.includes('Everything here'), note);
  await P.ev(chip('*')); await wait(300);
  const note2 = await P.ev(`document.getElementById('reviewNote').textContent`);
  ok('"All" chip shows the whole menu (progress counts "of")', note2.includes('of') && note2 !== note, note2);
  await P.ev(`document.getElementById('setupDone').click()`); await wait(800);
  ok('steps stay visible after Show the medicines, page scrolls to the list', await P.ev(`!document.getElementById('setup').hidden && window.scrollY > 300`), String(await P.ev('window.scrollY')));
  await P.shot('builder-list.png');
  await P.ev('window.scrollTo(0, 0)'); await P.viewport(390, 1400, true); await wait(300);
  ok('builder: no page-level horizontal scroll on phone', await P.ev(`document.documentElement.scrollWidth <= 390`), String(await P.ev('document.documentElement.scrollWidth')));
  await P.shot('builder-phone.png');
});

// 3. Pre-filled suggestions from profiles
test('suggestions', async P => {
  await P.go(FILE);
  await P.ev(`${setProf('nurse_ip')} ${chip('ed-resus')} document.getElementById('expandAll').click()`); await wait(300);
  ok('a plain tick pre-fills Include', await P.ev(decVal('ketamine|IV')) === 'include', await P.ev(decVal('ketamine|IV')));
  ok('progress mentions pre-filled', (await P.ev(`document.getElementById('reviewNote').textContent`)).includes('pre-filled'));
  // rows the Resus profile pre-fills with something other than Include (e.g. Specialist), as the data has them
  const sugKeys = await P.ev(`[...document.querySelectorAll('.rr:not(.blocked)')].filter(r => (r.querySelector('.sugtag')?.textContent || '').includes('Suggested by')).map(r => [r.dataset.key, r.querySelector('select.dec')?.value])`);
  const K1 = sugKeys.find(([, v]) => v && v !== 'include')?.[0], K2 = sugKeys.find(([k]) => k !== K1)?.[0];
  if (K1 && K2) await suggestionLevels(P, K1, K2);
  else skip('suggested levels (Specialist, Emergency...)', 'no profile in this build suggests a level other than Include');
  await P.hash('#build');
  await P.ev(`window.confirm = () => true; document.getElementById('startOver').click()`); await wait(300);
  await P.ev(`${setProf('paramedic_ip')} ${chip('ed-resus')}`); await wait(300);
  ok('rows blocked for the profession are not pre-filled', await P.ev(`[...document.querySelectorAll('.rr.blocked select.dec')].filter(x => x.value).length`) === 0);
  // Exceptional profile (workshop data only): emergency-only suggestions
  if (!(await P.ev(`!!document.querySelector('.pchip[data-p="exceptional"]')`))) return skip('Exceptional profile pre-fills', 'no Exceptional profile in this build');
  await P.ev(`window.confirm = () => true; document.getElementById('startOver').click()`); await wait(300);
  await P.ev(setProf('nurse_ip')); await wait(300);
  await P.ev(`${chip('ed-resus')} ${chip('exceptional')}`); await wait(300);
  await P.ev(`document.getElementById('expandAll').click()`); await wait(300);
  ok('oxygen with Resus + Exceptional pre-fills Include', await P.ev(decVal('oxygen|inhaled')) === 'include', await P.ev(decVal('oxygen|inhaled')));
  const tag = await P.ev(`document.querySelector('.rr[data-key="oxygen|inhaled"] .sugtag')?.textContent || ''`);
  ok('hint explains why', tag.includes('without a restriction'), tag);
  await P.ev(chip('ed-resus')); await wait(300); await P.ev(`document.getElementById('expandAll').click()`); await wait(300);
  ok('Exceptional alone pre-fills Emergency', await P.ev(decVal('oxygen|inhaled')) === 'emergency', await P.ev(decVal('oxygen|inhaled')));
});

async function suggestionLevels(P, K1, K2) {
  ok('resus pre-fills a level other than Include, marked "Suggested by"', true, K1);
  await P.ev(chip('ed-general')); await wait(300);
  ok('a plain tick in another chosen profile wins: Include', await P.ev(decVal('erythromycin|IV')) === 'include', await P.ev(decVal('erythromycin|IV')));
  await P.ev(setSel(`select.dec[data-key="${K1}"]`, 'include'));
  await P.ev(setSel(`select.dec[data-key="${K2}"]`, '')); await wait(400);
  await P.ev(chip('ed-resus')); await wait(300);
  await P.ev(`${chip('ed-resus')} document.getElementById('expandAll').click()`); await wait(300);
  ok('own choice survives untick/retick', await P.ev(decVal(K1)) === 'include', K1);
  ok('emptied suggestion stays empty', await P.ev(decVal(K2)) === '', K2 + ' = ' + await P.ev(decVal(K2)));
  // "Suggested: X", or "A suggests X; B has it without a restriction" when another ticked profile has it plain
  const hint = await P.ev(`document.querySelector('.rr[data-key="${K1}"] .sugtag')?.textContent || ''`);
  ok('own choice shows the suggestion as a hint', /Suggested: | suggests /.test(hint), K1 + ': ' + hint);
  await P.ev(`${chip('ed-resus')} ${chip('ed-general')}`); await wait(800);
  const left = await P.ev(`Object.values(${draftDec}).filter(v => v.auto).length`);
  ok('unticking removes untouched suggestions', left === 0, String(left));
  await P.hash('#profiles'); await wait(300);
  const cell = await P.ev(`[...document.querySelectorAll('#mxTable button.mx[data-k="${K1}"]')].map(b => b.textContent).join(',')`);
  ok('matrix shows the suggestion letter', /[A-Z]/.test(cell.replace(/✓/g, '')), K1 + ': ' + cell);
}

// Opening a group must not move its own title
test('group-titles', async P => {
  await P.go(FILE + '#build'); await P.ev(chip('ed-general')); await wait(400);
  const NAMES = `[...document.querySelectorAll('details.group')].map(d => d.dataset.g)`;
  ok('no training levels among the clinical areas', !(await P.ev(NAMES)).some(n => ['Core', 'Foundation', 'Additional'].includes(n)));
  const at = `(() => { const d = document.querySelectorAll('details.group')[2], r = document.createRange(), h = d.querySelector('h2'), t = d.getBoundingClientRect(), c = d.querySelector('.gcount').getBoundingClientRect(); r.selectNodeContents(h.firstChild); const b = r.getBoundingClientRect(); return [b.left - t.left, b.top - t.top, c.left - t.left, c.top - t.top].map(n => Math.round(n * 10) / 10).join(); })()`;
  const gap = `(() => { const [a, b] = [...document.querySelectorAll('details.group')].slice(1, 3).map(d => d.getBoundingClientRect().top); return Math.round((b - a) * 10) / 10; })()`;
  for (const w of [1100, 800, 390]) {
    await P.viewport(w, 900); await P.ev(`document.querySelectorAll('details.group')[2].open = false`); await wait(100);
    const before = await P.ev(at), g0 = await P.ev(gap);
    await P.ev(`document.querySelectorAll('details.group')[2].open = true`); await wait(100);
    const after = await P.ev(at), g1 = await P.ev(gap);
    ok(`title stays put when opened at ${w}px`, before === after && g0 === g1, `${before} / ${g0} -> ${after} / ${g1}`);
    await P.ev(`document.querySelectorAll('details.group')[0].scrollIntoView()`); await wait(100);
    await P.shot(`group-${w}.png`);
  }
});

// The formulary is a yes or no by medicine: no restrictions or links reach the page, and a name only where it differs
test('formulary', async P => {
  await P.go(FILE); await P.hash('#profiles'); await wait(400);
  const labels = await P.ev(`[...new Set([...document.querySelectorAll('#mxTable .mxpills .badge')].map(b => b.textContent.trim()).filter(t => /formulary/i.test(t)))].sort().join('|')`);
  ok('badges say only listed or not found', labels.split('|').every(l => l === 'Not found on formulary' || l === 'On formulary' || /^On formulary as \S/.test(l)), labels);
  ok('a different name is given', await P.ev(`[...document.querySelectorAll('#mxTable tr[data-k^="entonox|"] .mxpills')].some(e => e.textContent.includes('On formulary as nitrous oxide'))`));
  ok('badges are not links', await P.ev(`![...document.querySelectorAll('#mxTable a.badge')].some(a => /formulary/i.test(a.textContent + a.href))`));
  const m = fs.readFileSync(PAGE, 'utf8').match(/"formulary\.csv":\s*("(?:[^"\\]|\\.)*")/), csv = m ? JSON.parse(m[1]).trim().split(/\r?\n/) : [];
  ok('data is medicine, status and any different name only', csv.length > 300 && csv[0] === 'medicine_id,status,listed_as' && csv.slice(1).every(l => /^[a-z0-9_]+,(Y?,|Y,.+)$/.test(l)), csv[0]);
  ok('no link to the formulary site', await P.ev(`!document.documentElement.outerHTML.includes('jointmedicinesformulary')`));
  await P.go(FILE.replace('index.html', 'sources.html'));
  ok('Sources explains it', await P.ev(`/may still be restricted/.test(document.getElementById('formulary').parentElement.textContent) && !document.querySelector('a[href*="jointmedicinesformulary"]')`));
});

// 4. Profiles matrix: columns, tapping cells, new columns, download, undo
test('matrix', async P => {
  await P.viewport(1100, 1300);
  await P.go(FILE);
  await P.ev(`document.querySelector('#more summary').click(); [...document.querySelectorAll('#more a')].find(a => a.textContent.includes('Profiles matrix')).click()`); await wait(600);
  ok('menu opens the matrix', await P.ev(`!document.getElementById('profMode').hidden && document.getElementById('buildMode').hidden && location.hash === '#profiles'`));
  const hdr = await P.ev(`[...document.querySelectorAll('.cmp thead th')].map(t => t.textContent.trim()).join('|')`);
  const N0 = hdr.split('|').length, NC = N0 - 1;
  ok('profile columns', hdr.startsWith('Medicine and route|Core|ED general|Resus'), hdr);
  if (await P.ev(`!!document.querySelector('.pchip[data-p="exceptional"]')`)) ok('Exceptional column', hdr.includes('Exceptional'), hdr);
  else skip('Exceptional column', 'no Exceptional profile in this build');
  const rows = await P.ev(`document.querySelectorAll('.cmp tr[data-k]').length`);
  ok('rows for every route in any profile', rows >= 270, String(rows));
  ok('rows have formulary pills', await P.ev(`document.querySelectorAll('.cmp tr[data-k] .mxpills .badge').length`) > 100);
  ok('no brush row', await P.ev(`!document.getElementById('mxBrush')`));
  const worst = await P.ev(`let w = 0; [...document.querySelectorAll('.cmp tr[data-k]')].slice(0, 40).forEach(tr => { const ys = [...tr.querySelectorAll('.mx')].map(b => b.getBoundingClientRect().top); w = Math.max(w, Math.max(...ys) - Math.min(...ys)); }); w`);
  ok('every box in a row at the same height', worst < 0.5, String(worst));
  await P.ev(`const b = document.querySelector('.cmp tr[data-k] .mx.on'), sel = '.cmp .mx[data-c="' + b.dataset.c + '"][data-k="' + b.dataset.k + '"]'; for (let i = 0; i < 3; i++) document.querySelector(sel).click();`); await wait(100);
  ok('three taps (✓ → S → E → out) take it out', await P.ev(`document.querySelectorAll('.mx.del').length`) === 1, await P.ev(`document.getElementById('mxCount').textContent`));
  await P.ev(`document.querySelector('.cmp tr[data-k] .mx:not(.on):not(.del)').click()`); await wait(100);
  ok('tick marks added', await P.ev(`document.querySelectorAll('.mx.add').length`) === 1);
  await P.ev(setSel('#mxShow', 'chg')); await wait(200);
  ok('"Changed" shows only edited rows', await P.ev(`document.querySelectorAll('.cmp tr[data-k]').length`) === 1);
  await P.go(FILE + '#profiles');
  ok('changes survive a refresh', (await P.ev(`document.getElementById('mxCount').textContent`)).includes('+1'), await P.ev(`document.getElementById('mxCount').textContent`));
  ok('builder draft untouched by matrix edits', await P.ev(`Object.keys(${draftDec}).length`) === 0);
  await P.ev(`${setSel('#mxShow', 'any')} document.getElementById('mxNewName').value = 'Urgent Treatment Centre'; document.getElementById('mxNewFrom').value = 'core'; document.getElementById('mxAdd').click()`); await wait(300);
  const counts = await P.ev(`document.getElementById('mxCount').textContent`);
  const core = (counts.match(/Core (\d+)/) || [])[1];
  ok('new column copied from Core', await P.ev(`document.querySelectorAll('.cmp thead th').length`) === N0 + 1 && !!core && counts.includes('Urgent Treatment Centre ' + core), counts);
  const g0 = await P.ev(`document.querySelector('.cmp tbody .mxg[data-c="${NC}"]').textContent`);
  await P.ev(`document.querySelector('.cmp tbody .mxg[data-c="${NC}"]').click()`); await wait(300);
  const g1 = await P.ev(`document.querySelector('.cmp tbody .mxg[data-c="${NC}"]').textContent`);
  ok('group button fills a column', +g1 > +g0, g0 + ' -> ' + g1);
  await P.shot('matrix-desktop.png');
  await P.ev('window.scrollTo(0, 0)'); await P.viewport(390, 844, true); await wait(400);
  ok('matrix: no page-level horizontal scroll on phone', await P.ev(`document.documentElement.scrollWidth <= 390`), String(await P.ev('document.documentElement.scrollWidth')));
  await P.shot('matrix-phone.png');
  await P.viewport(1100, 1300);
  await P.ev(`document.getElementById('mxDownload').click()`); await wait(1500);
  ok(`downloads ${TRUST}-profiles.csv`, fs.existsSync(path.join(P.downloads, `${TRUST}-profiles.csv`)), fs.readdirSync(P.downloads).join(','));
  await P.ev(`document.querySelector('.mxdel').click()`); await wait(300);
  ok('new column removed', await P.ev(`document.querySelectorAll('.cmp thead th').length`) === N0);
  await P.ev(`document.getElementById('mxUndo').click()`); await wait(300);
  ok('undo clears changes', await P.ev(`document.querySelectorAll('.mx.add, .mx.del').length === 0 && document.getElementById('mxUndo').disabled`));
});

// 5. Matrix cell cycle: ✓ → S → E → out → ✓, and suggestions survive a reload
test('matrix-cycle', async P => {
  await P.go(FILE + '#profiles'); await wait(300);
  const cell = k => P.ev(`const b = document.querySelector('#mxTable button.mx[data-c="0"][data-k="${k}"]'); b ? b.className + '|' + b.textContent : 'none'`);
  const tap = k => P.ev(`document.querySelector('#mxTable button.mx[data-c="0"][data-k="${k}"]').click()`);
  const plain = await P.ev(`[...document.querySelectorAll('#mxTable button.mx.on[data-c="0"]')].find(b => !/s-/.test(b.className))?.dataset.k`);
  const off = await P.ev(`${setSel('#mxShow', 'all')} [...document.querySelectorAll('#mxTable button.mx[data-c="0"]')].find(b => !b.classList.contains('on'))?.dataset.k`);
  ok('found a plain and an unticked Core cell', !!plain && !!off, plain + ' / ' + off);
  await tap(plain); let c = await cell(plain); ok('✓ → S', /s-s/.test(c) && c.endsWith('|S'), c);
  await tap(plain); c = await cell(plain); ok('S → E', /s-e/.test(c) && c.endsWith('|E'), c);
  ok('count mentions suggestions', (await P.ev(`document.getElementById('mxCount').textContent`)).includes('suggestion'));
  await tap(plain); c = await cell(plain); ok('E → out, no glyph', !/\bon\b/.test(c) && c.endsWith('|'), c);
  ok('taking out drops the suggestion change', !(await P.ev(`document.getElementById('mxCount').textContent`)).includes('suggestion'));
  await tap(plain); c = await cell(plain); ok('out → ✓', c.endsWith('|✓') && !/s-/.test(c), c);
  await tap(off); c = await cell(off); ok('an unticked route → ✓', c.endsWith('|✓'), c);
  await tap(off); await tap(off); await wait(300);
  await P.go(FILE + '#profiles'); await wait(300);
  await P.ev(setSel('#mxShow', 'all'));
  c = await cell(off); ok('E survives a reload', /s-e/.test(c), c);
});

// 6. AI one-liners
test('ai-one-liners', async P => {
  await P.go(FILE);
  await P.ev(chip('*')); await wait(400);
  const n = await P.ev(`document.querySelectorAll('.aibtn').length`);
  ok('AI summary buttons present', n > 0, String(n));
  if (!n) return;
  ok('popover hidden at first', await P.ev(`getComputedStyle(document.querySelector('.aipop')).display`) === 'none');
  await P.ev(`document.querySelector('[data-med="adrenaline"] .aibtn').click()`);
  ok('click opens', await P.ev(`getComputedStyle(document.querySelector('[data-med="adrenaline"] .aipop')).display`) === 'block');
  ok('marked as not checked by a clinician', /not checked by a clinician/i.test(await P.ev(`document.querySelector('[data-med="adrenaline"] .aipop').textContent`)));
  // a line rewritten from EU or US product information names it and links to its source
  const src = await P.ev(`[...document.querySelectorAll('.aifoot a')].map(a => [a.href, a.textContent, a.closest('.aifoot').textContent])[0] || null`);
  if (src) ok('a sourced summary credits and links its source', /^https:\/\//.test(src[0]) && /Source:/.test(src[1]) && /manufacturer's product information \((EU|US)\)/.test(src[2]), JSON.stringify(src));
  else skip('a sourced summary credits and links its source', 'no summary with a source link in this build');
  if (!IS_LOCAL) {
    const bad = await P.ev(`[...document.querySelectorAll('.aifoot')].filter(f => !f.querySelector('a[href^="https://"]') && !f.textContent.includes('No source.')).length`);
    ok('public build: every summary links to a source or says it has none', bad === 0, String(bad));
  }
  await P.ev(`document.getElementById('expandAll').click()`); await wait(300);
  for (const [w, h, mob, name] of [[1100, 1000, false, 'ai-desktop-dark.png'], [390, 760, true, 'ai-phone-dark.png']]) {
    await P.viewport(w, h, mob); await P.dark();
    await P.ev(`document.body.click(); document.querySelector('[data-med="lansoprazole"] .aibtn').click(); window.scrollTo(0, document.querySelector('[data-med="lansoprazole"]').getBoundingClientRect().top + scrollY - 120)`); await wait(300);
    ok(`${w}px: open card does not clip`, await P.ev(`getComputedStyle(document.querySelector('[data-med="lansoprazole"]')).overflow`) === 'visible');
    const vis2 = await P.ev(`const p = document.querySelector('[data-med="lansoprazole"] .aipop').getBoundingClientRect(); const e = document.elementFromPoint(p.left + 20, p.bottom - 6); e && e.closest('.aipop') ? 'yes' : String(e?.className)`);
    ok(`${w}px: popover fully visible`, vis2 === 'yes', vis2);
    await P.shot(name);
  }
  await P.ev('document.body.click()');
  ok('outside click closes', await P.ev(`document.querySelectorAll('.aibtn[aria-expanded="true"]').length`) === 0);
  await P.hash('#document');
  ok('one-liners kept out of the document', !(await P.ev(`document.getElementById('doc').textContent`)).includes('AI summary'));
  // in the matrix
  await P.viewport(1100, 1000);
  await P.hash('#profiles'); await wait(300);
  ok('matrix rows have AI pills', await P.ev(`document.querySelectorAll('.cmp tr[data-k] .aibtn').length`) > 100);
  await P.ev(`const w = document.querySelector('.cmp-wrap'); window.scrollTo(0, w.getBoundingClientRect().top + scrollY - 10); w.scrollTop = 600;`); await wait(300);
  const key = await P.ev(`const b = [...document.querySelectorAll('.cmp tr[data-k] .aibtn')].find(x => { const r = x.getBoundingClientRect(); return r.top > innerHeight - 140 && r.bottom < innerHeight - 20; }); b ? (b.click(), b.closest('tr').dataset.k) : null`); await wait(300);
  ok('found a summary button near the bottom of the screen', !!key);
  if (key) {
    const shown = await P.ev(`const p = document.querySelector('.cmp .aibtn[aria-expanded="true"] + .aipop'); const r = p.getBoundingClientRect(); const pts = [[r.left + 15, r.top + 12], [r.right - 15, r.bottom - 10], [r.left + 15, r.bottom - 10]]; pts.every(([x, y]) => document.elementFromPoint(x, y)?.closest('.aipop') === p) && r.top >= 0 && r.bottom <= innerHeight`);
    ok('matrix summary fully visible and on top', shown === true, key);
    await P.shot('ai-matrix-dark.png');
    await P.ev('document.body.click()');
    ok('matrix: click outside closes', await P.ev(`document.querySelectorAll('.cmp .aibtn[aria-expanded="true"]').length`) === 0);
  }
}, AI);

test('no-ai-one-liners', async P => {
  await P.go(FILE);
  await P.ev(chip('*')); await wait(400);
  ok('builder shows no AI summaries in this build', await P.ev(`document.querySelectorAll('.aibtn').length`) === 0);
  await P.hash('#profiles'); await wait(300);
  ok('matrix shows no AI summaries in this build', await P.ev(`document.querySelectorAll('.aibtn').length`) === 0);
}, !AI);

// regressions for the 2 Dec audit: pre-fill happens only when you pick a profile or profession in your own draft
test('prefill-rules', async P => {
  await P.go(FILE);
  const decided = `[...document.querySelectorAll('select.dec')].filter(x => x.value).length`;
  const rerender = `{ const q = document.getElementById('q'); q.value = 'a'; q.dispatchEvent(new Event('input', { bubbles: true })); q.value = ''; q.dispatchEvent(new Event('input', { bubbles: true })); }`;
  // controlled drugs are not pre-filled before a profession is chosen
  await P.ev(`${chip('ed-resus')} document.getElementById('expandAll').click()`); await wait(300);
  const cdFilled = await P.ev(`[...document.querySelectorAll('.rr')].filter(r => (r.textContent || '').includes('Controlled drug: choose a profession')).map(r => r.querySelector('select.dec')?.value).filter(Boolean).length`);
  ok('no profession: controlled drugs not pre-filled', cdFilled === 0, String(cdFilled));
  await P.ev(`window.confirm = () => true; document.getElementById('startOver').click()`); await wait(300);
  await P.ev(`${setProf('paramedic_ip')} ${chip('core')} document.getElementById('expandAll').click()`); await wait(300);
  const keys = await P.ev(`[...document.querySelectorAll('select.dec')].filter(x => x.value === 'include').map(x => x.dataset.key)`);
  ok('core pre-fills some rows', keys.length > 1, String(keys.length));
  if (keys.length < 2) return;
  // clearing one pre-filled row sticks through a re-render and a reload
  await P.ev(setSel(`select.dec[data-key="${keys[0]}"]`, ''));
  await P.ev(rerender); await wait(200);
  ok('a cleared pre-fill stays cleared after a re-render', await P.ev(decVal(keys[0])) === '', await P.ev(decVal(keys[0])));
  await wait(500); await P.go(FILE + '#build'); await P.ev(`document.getElementById('expandAll').click()`); await wait(300);
  ok('a cleared pre-fill stays cleared after a reload', await P.ev(decVal(keys[0])) === '', await P.ev(decVal(keys[0])));
  // Clear all stays cleared
  await P.ev(`window.confirm = () => true; window.alert = () => {}; document.getElementById('clear').click()`); await wait(300);
  await P.ev(rerender); await P.ev(`document.getElementById('expandAll').click()`); await wait(300);
  ok('Clear all stays cleared after a re-render', await P.ev(decided) === 0, String(await P.ev(decided)));
  // one decision, shared as a link: opening it adds nothing
  await P.ev(setSel(`select.dec[data-key="${keys[1]}"]`, 'include')); await wait(200);
  const count1 = await P.ev(`document.getElementById('tabCount').textContent`);
  await P.hash('#check'); await wait(300);
  const payload = await P.ev(`document.getElementById('vLink').value`);
  await P.ev(`window.confirm = () => true; document.getElementById('startOver')?.click()`); await wait(300);
  await P.go(FILE + '#s=' + payload); await wait(800);
  ok('a shared link opens with only its own decisions', await P.ev(`document.getElementById('tabCount').textContent`) === count1, count1 + ' vs ' + await P.ev(`document.getElementById('tabCount').textContent`));
  // an older draft, with a renamed profile id and a malformed decision, loads as saved (no pre-fill, bad entry dropped)
  const ids = await P.ev(`[...document.querySelectorAll('.pchip')].map(b => b.dataset.p)`);
  const prof = ids.includes('ed-general') ? 'ed-general-majors-minors' : 'core';
  await P.ev(`sessionStorage.clear()`);  // leave the shared scope this tab has open
  await P.ev(`localStorage.setItem('${DRAFT}', JSON.stringify({ v: 1, prof: 'paramedic_ip', profiles: ['${prof}'], dec: { '${keys[1]}': { d: 'include', note: '' }, '${keys[0]}': { d: 'x" onmouseover="window.__pwned=1', note: 5 } } }))`);
  await P.go(FILE + '#build'); await P.ev(`document.getElementById('expandAll').click()`); await wait(300);  // a query forces a real reload
  if (prof !== 'core') ok('renamed profile id still loads', await P.ev(`document.querySelector('.pchip[data-p="ed-general"]')?.getAttribute('aria-pressed')`) === 'true', await P.ev(`location.hash + ' ' + [...document.querySelectorAll('.pchip[aria-pressed=true]')].map(b => b.dataset.p) + ' ' + localStorage.getItem('${DRAFT}').slice(0, 200)`));
  ok('older draft is not pre-filled on load', await P.ev(decided) === 1, String(await P.ev(decided)));
  ok('malformed decision dropped, no injected attribute', await P.ev(`!document.querySelector('[onmouseover]') && !(${draftDec})['${keys[0]}']`));
});

test('ai-escape', async P => {
  await P.go(FILE);
  await P.ev(`${chip('*')} document.getElementById('expandAll').click()`); await wait(400);
  await P.ev(`document.querySelector('.aibtn').click()`);
  await P.ev(`document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))`);
  ok('Escape closes an opened summary', await P.ev(`getComputedStyle(document.querySelector('.aipop')).display`) === 'none');
  await P.ev(`const w = document.querySelector('.aiw'); w.querySelector('.aibtn').focus(); document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))`);
  const hush = await P.ev(`const w = document.querySelector('.aiw'); [w.classList.contains('hush'), getComputedStyle(w.querySelector('.aipop')).display, document.activeElement === w.querySelector('.aibtn'), w.matches(':focus-within')].join()`);
  ok('Escape hushes a focused summary', hush.startsWith('true,none'), hush);
}, AI);

test('phone-and-popover', async P => {
  await P.go(FILE);
  await P.ev(`${setProf('paramedic_ip')} ${chip('core')}`); await wait(300);
  await P.viewport(375, 760, true); await P.hash('#document'); await wait(400);
  const w = await P.ev(`document.documentElement.scrollWidth`);
  ok('375px: Document view has no sideways scroll', w <= 375, String(w));
  if (!AI) return;
  await P.viewport(1280, 900); await P.hash('#build'); await P.ev(`${chip('*')} document.getElementById('expandAll').click()`); await wait(400);
  await P.ev(`const x = document.querySelectorAll('.aibtn')[30]; window.scrollTo(0, x.getBoundingClientRect().top + scrollY - innerHeight + 60)`); await wait(300);
  const r = await P.ev(`const b = [...document.querySelectorAll('.aibtn')].find(x => { const r = x.getBoundingClientRect(); return r.top > innerHeight - 120 && r.bottom < innerHeight - 10; }); if (!b) { null } else { b.click(); const p = b.nextElementSibling.getBoundingClientRect(); [p.top >= 0 && p.bottom <= innerHeight, Math.round(p.top), Math.round(p.bottom)].join() }`);
  ok('route list: a summary near the bottom opens upwards, on screen', !!r && r.startsWith('true'), String(r));
});

// the Content-Security-Policy: the page's own script runs, anything injected does not, and it still works from disk
test('csp', async P => {
  await P.go(FILE);
  ok('page has a Content-Security-Policy', await P.ev(`!!document.querySelector('meta[http-equiv="Content-Security-Policy"]')`));
  ok('its own script runs', await P.ev(`document.getElementById('prof').options.length > 1`));
  await P.ev(`window.__inj = 0; const d = document.createElement('div'); d.innerHTML = '<img src="data:," onerror="window.__inj = 1">'; document.body.append(d);
    const s = document.createElement('script'); s.textContent = 'window.__inj = 2'; document.body.append(s);`); await wait(300);
  ok('injected handlers and scripts are blocked', await P.ev(`window.__inj`) === 0, String(await P.ev(`window.__inj`)));
  ok('blocked injections are reported (so a policy that blocks the app would fail this suite)', P.errors.some(e => e.startsWith('CSP')), P.errors.length + ' errors');
  P.errors.splice(0);  // the two blocked injections above are expected violations
  await P.send('Page.navigate', { url: 'file://' + PAGE }); await wait(1500);
  ok('opened from disk (file://), the page still runs', await P.ev(`document.getElementById('prof').options.length > 1`));
  P.missing.splice(0);
  for (const f of ['about.html', 'sources.html', 'accessibility.html', 'legal.html', 'fingerprint.html', '../index.html']) {
    await P.go(f); ok(`${f}: has a policy`, await P.ev(`!!document.querySelector('meta[http-equiv="Content-Security-Policy"]')`));
  }
});

// ---- run
// display settings: apply at once, last, reach every page, keep Casebook's other settings, and never affect print
test('settings', async P => {
  await P.viewport(390, 800, true);
  await P.go(FILE);
  await P.ev(`localStorage.setItem('casebook:settings', JSON.stringify({ straight: true, textSize: 'nonsense' }))`);
  await P.go(FILE);
  const size = () => P.ev(`getComputedStyle(document.body).fontSize`), bg = () => P.ev(`getComputedStyle(document.body).backgroundColor`);
  ok('an unknown saved value falls back to standard', await size() === '16px', await size());
  await P.ev(`document.querySelector('.site-footer [data-settings]').click()`);
  ok('the footer opens the settings', await P.ev(`document.querySelector('dialog.settings').open`));
  await P.ev(`document.querySelector('[name=set-textSize][value=larger]').click(); document.querySelector('[name=set-theme][value=dark]').click(); document.querySelector('[name=set-spacing][value=wide]').click()`);
  ok('larger text applies at once', await size() === '20.8px', await size());
  ok('dark applies at once', await bg() === 'rgb(22, 22, 21)', await bg());
  await P.shot('settings-phone.png');
  const slideTime = () => P.ev(`getComputedStyle(document.documentElement).getPropertyValue('--duration-slide').trim()`);
  const was = await slideTime();
  await P.ev(`document.querySelector('[name=set-motion][value=reduce]').click()`);
  ok('less movement applies at once', was === '240ms' && await slideTime() === '0ms', was);
  await P.ev(`document.querySelector('dialog.settings [aria-label=Close]').click()`);
  ok('Close closes it', !(await P.ev(`document.querySelector('dialog.settings').open`)));
  const kept = await P.ev(`localStorage.getItem('casebook:settings')`);
  ok("Casebook's other settings are kept", JSON.parse(kept).straight === true, kept);
  ok('the title stays clear of the Menu button', await P.ev(`Math.max(...[...document.querySelector('.brand').getClientRects()].map(r => r.right), document.getElementById('trustShort').getBoundingClientRect().right) <= document.getElementById('more').getBoundingClientRect().left`));
  await P.shot('header-phone.png');
  await P.ev(chip('*')); await wait(400);
  for (const h of ['#build', '#check', '#document', '#profiles']) {
    await P.hash(h); await wait(300);
    const w = await P.ev(`document.documentElement.scrollWidth`);
    ok(`${h}: larger, wide text fits a phone`, w <= 390, String(w));
  }
  for (const f of ['about.html', 'sources.html', 'accessibility.html', 'legal.html', 'fingerprint.html', '../index.html']) {
    await P.go(f);
    const w = await P.ev(`document.documentElement.scrollWidth`);
    ok(`${f}: settings carry over and it fits a phone`, await size() === '20.8px' && await bg() === 'rgb(22, 22, 21)' && w <= 390, `${await size()} ${w}`);
    await P.shot(`large-${f.replace(/\W+/g, '-')}.png`);
  }
  await P.viewport(768, 900, false); await P.go(FILE); await P.ev(`document.getElementById('tabCount').textContent = '888'`);
  const tablet = await P.ev(`document.documentElement.scrollWidth`);
  ok('larger, wide text fits a tablet', tablet <= 768, String(tablet));
  await P.go('about.html');
  ok('every section link on About resolves', await P.ev(`[...document.querySelectorAll('a[href^="#"]')].every(a => document.getElementById(a.hash.slice(1)))`));
});

console.log(`Page: ${PAGE}\nAI one-liner tests: ${AI ? 'on' : 'off (checking none are shown)'}\nScreenshots: ${OUT}\n`);
for (const t of tests) {
  if (!t.when || (ONLY && !ONLY.includes(t.name))) continue;
  current = t.name; console.log(t.name);
  const P = await newPage();
  try { await t.fn(P); } catch (e) { ok('ran to the end', false, e.message); }
  ok('no script errors', P.errors.length === 0, P.errors.join(' | '));
  ok('no missing files', P.missing.length === 0, [...new Set(P.missing)].join(' | '));
  await P.close();
}
browser.close(); chrome.kill(); server.close();
await wait(300); fs.rmSync(profile, { recursive: true, force: true });
console.log(`\n${passed} passed, ${failed} failed${failed ? ':\n  ' + failures.join('\n  ') : ''}\nScreenshots: ${OUT}`);
process.exit(failed ? 1 : 0);
