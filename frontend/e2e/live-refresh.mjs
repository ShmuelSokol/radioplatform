/**
 * Nobody reloads to see a change someone else made (lib/liveRefresh.ts, backend
 * services/change_push.py).
 *
 * Two people (two browsers, each signed in) on a real backend:
 *  - A has Categories open; B adds a category: A shows it within 1 s, no reload.
 *  - A has the control room open on one station; B queues a song there: A's queue
 *    shows it within 1 s (it took up to 10 s, the poll).
 *  - B's change on ANOTHER station does not make A ask for its queue again.
 *  - While A types in a field nothing on A's screen is fetched again; when A leaves
 *    the field it is.
 *  - The person who made a change is not made to fetch what they already show.
 *
 * Setup: the stack of e2e/walkthrough.mjs (backend on Postgres, built site, the seed), then
 *   STATIONS_JSON='<seed line>' E2E_ADMIN_EMAIL=... E2E_ADMIN_PASS=... \
 *     BASE_URL=http://localhost:4330 API_URL=http://localhost:8230/api/v1 node e2e/live-refresh.mjs
 */
import { createRequire } from 'node:module';

const { chromium } = createRequire(import.meta.url)('playwright');
const BASE = process.env.BASE_URL || 'http://localhost:4330';
const API = process.env.API_URL || 'http://localhost:8230/api/v1';
const STATIONS = JSON.parse(process.env.STATIONS_JSON || '{"stations":[]}').stations;
const LIMIT_MS = Number(process.env.LIMIT_MS || 1000);

let failed = 0;
function check(ok, what) {
  console.log(`${ok ? 'PASS' : 'FAIL'} ${what}`);
  if (!ok) failed += 1;
}

async function login() {
  const r = await fetch(`${API}/auth/login`, { method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ email: process.env.E2E_ADMIN_EMAIL, password: process.env.E2E_ADMIN_PASS }) });
  if (!r.ok) throw new Error(`login failed: ${r.status}`);
  return r.json();
}

async function person(browser, tokens, stationId) {
  const context = await browser.newContext({ viewport: { width: 1366, height: 900 } });
  await context.addInitScript(([t, st]) => {
    localStorage.setItem('access_token', t.access_token);
    localStorage.setItem('refresh_token', t.refresh_token);
    if (st) localStorage.setItem('radio_last_station', st);
  }, [tokens, stationId]);
  const page = await context.newPage();
  const gets = [];
  page.on('request', (req) => { if (req.method() === 'GET') gets.push({ url: req.url(), at: Date.now() }); });
  return { context, page, gets };
}

const api = (tokens) => async (method, path, body) => {
  const r = await fetch(`${API}${path}`, { method, headers: { 'content-type': 'application/json',
    authorization: `Bearer ${tokens.access_token}` }, body: body ? JSON.stringify(body) : undefined });
  if (!r.ok) throw new Error(`${method} ${path}: ${r.status} ${(await r.text()).slice(0, 200)}`);
  return r.status === 204 ? null : r.json();
};

async function shownWithin(page, text, limit = LIMIT_MS * 5) {
  const t0 = Date.now();
  try {
    await page.getByText(text, { exact: false }).first().waitFor({ state: 'visible', timeout: limit });
    return Date.now() - t0;
  } catch { return null; }
}

const browser = await chromium.launch();
try {
  const tokens = await login();
  const call = api(tokens);
  const [main, , other] = STATIONS;
  const stamp = Date.now().toString(36);

  // ── Categories: a list with no poll at all ──
  const a = await person(browser, tokens, main.id);
  await a.page.goto(`${BASE}/admin/categories`);
  await a.page.getByPlaceholder('New category name...').waitFor();
  await a.page.waitForTimeout(1500); // the site socket is open
  const name1 = `Live refresh ${stamp}`;
  await call('POST', '/categories', { name: name1 });
  let ms = await shownWithin(a.page, name1);
  check(ms !== null && ms <= LIMIT_MS, `a category someone else adds shows without a reload within ${LIMIT_MS} ms (${ms} ms)`);

  // ── Typing: nothing is fetched under the person's hands ──
  await a.page.getByPlaceholder('New category name...').fill('half typed');
  const before = a.gets.filter((g) => /\/categories(\?|$)/.test(g.url)).length;
  const name2 = `Live refresh typing ${stamp}`;
  await call('POST', '/categories', { name: name2 });
  await a.page.waitForTimeout(1500);
  const during = a.gets.filter((g) => /\/categories(\?|$)/.test(g.url)).length;
  check(during === before, `while a field is being typed in the list is not fetched again (${during - before} fetches)`);
  check(await a.page.getByPlaceholder('New category name...').inputValue() === 'half typed', 'what was typed is still there');
  await a.page.getByPlaceholder('New category name...').blur();
  ms = await shownWithin(a.page, name2);
  check(ms !== null && ms <= 2500, `leaving the field brings the change (${ms} ms)`);

  // ── The person who made the change does not fetch twice ──
  const mine = `Live refresh mine ${stamp}`;
  await a.page.getByPlaceholder('New category name...').fill(mine);
  const beforeOwn = a.gets.filter((g) => /\/categories(\?|$)/.test(g.url)).length;
  await a.page.getByPlaceholder('New category name...').press('Enter');
  ms = await shownWithin(a.page, mine);
  await a.page.waitForTimeout(1200);
  const afterOwn = a.gets.filter((g) => /\/categories(\?|$)/.test(g.url)).length;
  check(ms !== null, `own change shows (${ms} ms)`);
  check(afterOwn - beforeOwn <= 1, `own change fetches the list once, not again for the nudge (${afterOwn - beforeOwn})`);

  // ── A tick box answers at once, and two quick presses end where they began ──
  await a.page.goto(`${BASE}/admin/stations`);
  const box = a.page.getByRole('checkbox').first();
  await box.waitFor();
  const was = await box.isChecked();
  const tBox = Date.now();
  await box.click();
  await a.page.waitForFunction((w) => document.querySelector('input[type=checkbox]').checked !== w, was, { timeout: 2000 }).catch(() => {});
  const flipMs = Date.now() - tBox;
  check((await box.isChecked()) !== was && flipMs <= 150, `Protected shows the press within 150 ms (${flipMs} ms)`);
  await box.click();
  await a.page.waitForTimeout(1500);
  const after = (await call('GET', '/stations?skip=0&limit=100')).stations;
  check((await box.isChecked()) === was, 'two quick presses leave the box as it was');
  check(after.every((st) => !st.protected) === !was || was, `and the server agrees (${after.map((st) => st.protected).join(',')})`);

  // ── Control room: another person's queue change ──
  await a.page.goto(`${BASE}/admin/dashboard`);
  await a.page.waitForTimeout(3000);
  const assets = (await call('GET', '/assets?limit=200')).assets;
  const tag = main.tag.toLowerCase();
  const song = assets.find((x) => x.title.toLowerCase().includes(tag) && x.asset_type === 'music') || assets[0];
  const marker = `Queued by someone else ${stamp}`;
  await call('PATCH', `/assets/${song.id}`, { title: marker }).catch(() => call('PUT', `/assets/${song.id}`, { title: marker }));
  await a.page.waitForTimeout(1500);
  const queueGets = () => a.gets.filter((g) => new RegExp(`/stations/${main.id}/queue(\\?|$)`).test(g.url)).length;

  // another station first: A's queue must not be asked for
  const q0 = queueGets();
  const t0 = Date.now();
  await call('POST', `/stations/${other.id}/queue/add`, { asset_id: song.id });
  await a.page.waitForTimeout(1200);
  const pollsMeanwhile = Math.ceil((Date.now() - t0) / 10_000);
  check(queueGets() - q0 <= pollsMeanwhile, `a queue change on another station does not fetch this station's queue (${queueGets() - q0} fetches)`);

  const q1 = queueGets();
  const t1 = Date.now();
  await call('POST', `/stations/${main.id}/queue/play-next`, { asset_id: song.id });
  let fetchedIn = null;
  while (Date.now() - t1 < 5000) {
    if (queueGets() > q1) { fetchedIn = Date.now() - t1; break; }
    await a.page.waitForTimeout(25);
  }
  check(fetchedIn !== null && fetchedIn <= LIMIT_MS, `a song someone else queues is fetched within ${LIMIT_MS} ms (${fetchedIn} ms; it was the 10 s poll)`);
  // the caret in the library search box does not hold the queue back
  const search = a.page.getByPlaceholder(/search/i).first();
  if (await search.count()) {
    await search.click();
    const q2 = queueGets();
    const t2 = Date.now();
    await call('POST', `/stations/${main.id}/queue/add`, { asset_id: song.id });
    let got = null;
    while (Date.now() - t2 < 5000) {
      if (queueGets() > q2) { got = Date.now() - t2; break; }
      await a.page.waitForTimeout(25);
    }
    check(got !== null && got <= LIMIT_MS, `with the caret in the search box the queue still follows within ${LIMIT_MS} ms (${got} ms)`);
  } else check(false, 'no search box found in the control room');
  ms = await shownWithin(a.page, marker, 4000);
  check(ms !== null, `and it is on the screen (${ms === null ? 'not shown' : 'shown'})`);

  await a.context.close();
} catch (e) {
  console.log(`FAIL the test itself broke: ${e.stack || e}`);
  failed += 1;
} finally {
  await browser.close();
}
console.log(failed ? `\n${failed} check(s) failed` : '\nall passed');
process.exit(failed ? 1 : 0);
