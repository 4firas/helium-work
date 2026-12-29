import { execFileSync, spawn, spawnSync } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {
  BROWSE_BIN,
  DEFAULT_CSS_PROPS,
  buildLoopbackEnv,
  pngSize,
  rgbToHex,
  validateHttpUrl,
} from './config.mjs';
import { opensHere, standFor, takeFile } from './page-files.mjs';
import { despiteLeaving, markPictures, photograph, scrollThrough, takePicture } from './page-pictures.mjs';
import { judgeBrowserPage, judgePicture, pageText, readSettled, whileAnswering } from './page-text.mjs';
import { sleep } from './process.mjs';
import { joinPieces } from './stitch.mjs';

export function runBrowseSync(args, { timeoutMs = 90000, inheritStdio = false } = {}) {
  if (!fs.existsSync(BROWSE_BIN)) {
    throw new Error(`browse CLI not found at ${BROWSE_BIN}`);
  }
  const res = spawnSync(BROWSE_BIN, args, {
    env: buildLoopbackEnv(process.env),
    encoding: 'utf8',
    timeout: timeoutMs,
    stdio: inheritStdio ? 'inherit' : ['ignore', 'pipe', 'pipe'],
  });
  if (res.error) throw res.error;
  return res;
}

export function getBrowseStatusRaw() {
  const res = runBrowseSync(['status', '--json'], { timeoutMs: 15000 });
  if (res.status !== 0) {
    throw new Error((res.stderr || res.stdout || `browse status exited ${res.status}`).trim());
  }
  return JSON.parse(res.stdout);
}

export async function ensureBrowseConnected({ waitMs = 10000 } = {}) {
  let st = getBrowseStatusRaw();
  if (st.connected && st.extension?.browserConnected) return st;

  // Cold relay start: trigger tabs once so the relay starts, then wait for extension reconnect.
  if (!st.relay?.running) {
    runBrowseSync(['tabs'], { timeoutMs: 10000 });
  }
  const deadline = Date.now() + waitMs;
  while (Date.now() < deadline) {
    st = getBrowseStatusRaw();
    if (st.connected && st.extension?.browserConnected) return st;
    if (st.pairingState && st.pairingState !== 'paired-offline' && !st.extension?.reconnecting) {
      break;
    }
    await sleep(500);
  }
  throw new Error(
    `Live Helium browse extension is not connected (state=${st.pairingState || 'unknown'}). ${st.nextStep || 'Check the paired Helium profile.'}`,
  );
}

export function getBrowseSettingsSafe() {
  const res = runBrowseSync(['settings'], { timeoutMs: 10000 });
  if (res.status !== 0) return null;
  try {
    return JSON.parse(res.stdout);
  } catch {
    return null;
  }
}

function extractSentinelJson(stdout, startMarker, endMarker, stderr = '') {
  const e = stdout.lastIndexOf(endMarker);
  const s = e !== -1 ? stdout.lastIndexOf(startMarker, e) : -1;
  if (s !== -1 && e !== -1 && e > s) {
    const raw = stdout.slice(s + startMarker.length, e);
    return JSON.parse(raw);
  }
  throw new Error(
    `browse execute did not return structured result.\nstdout: ${stdout.trim().slice(0, 600)}\nstderr: ${stderr.trim().slice(0, 400)}`,
  );
}

/** The browser waits 10 s for a stuck page before it closes its tab, and then only does so if asked again. Nobody has to wait for that. */
function closeLater(tabs) {
  const again = tabs.map((tab) => `"$0" tabs close --tab ${Number(tab)}`).join('; ');
  spawn('/bin/sh', ['-c', `sleep 12; ${again}`, BROWSE_BIN], { env: buildLoopbackEnv(process.env), detached: true, stdio: 'ignore' }).unref();
}

/** Runs a script in browse's sandbox. Next to what browse offers there is `closeTab(tab)` for the tabs it opens. */
export async function executeBrowseIsolated(codeBody, { timeoutMs = 60000 } = {}) {
  await ensureBrowseConnected();
  const nonce = crypto.randomBytes(8).toString('hex');
  const startMarker = `__HELIUM_WORK_JSON_START_${nonce}__`;
  const endMarker = `__HELIUM_WORK_JSON_END_${nonce}__`;
  const wrapped = `
let __hwOut;
let __hwErr = null;
const leftOpen = [];
const closeTab = async (tab) => {
  const closed = await Promise.race([tab.close().then(() => true, () => false), page.waitForTimeout(3000).then(() => false)]);
  if (!closed && tab._tab) leftOpen.push(tab._tab);
};
try {
  __hwOut = await (async () => {
${codeBody}
  })();
} catch (err) {
  __hwErr = String(err && err.message ? err.message : err);
} finally {
  await closeTab(page);
}
if (__hwErr !== null) {
  return ${JSON.stringify(startMarker)} + JSON.stringify({ __hwError: __hwErr, leftOpen }) + ${JSON.stringify(endMarker)};
}
return ${JSON.stringify(startMarker)} + JSON.stringify({ __hwValue: __hwOut, leftOpen }) + ${JSON.stringify(endMarker)};
`;
  const res = runBrowseSync(
    ['execute', '--timeoutMs', String(timeoutMs), '--code', wrapped],
    { timeoutMs: timeoutMs + 15000 },
  );
  if (res.status !== 0 && !res.stdout.includes(startMarker)) {
    throw new Error((res.stderr || res.stdout || `browse execute failed (${res.status})`).trim());
  }
  const parsed = extractSentinelJson(res.stdout, startMarker, endMarker, res.stderr);
  if (parsed.leftOpen.length > 0) closeLater(parsed.leftOpen);
  if (parsed.__hwError) {
    throw new Error(parsed.__hwError);
  }
  return parsed.__hwValue;
}

/**
 * Opens a page in a tab of its own in the live session, runs `code` there and closes the tab again. `code` is the text of a script for browse, which
 * finds the tab as `page`, its `helpers`, and as `started` when it all began. The page may leave it without an answer for so many `seconds`.
 */
async function onLivePage(url, { waitUntil = 'domcontentloaded', timeout, timeoutMs, seconds }, code) {
  return executeBrowseIsolated(
    `
    const page = await context.newPage();
    const helpers = (${tabHelpers})(browse, page);
    const started = Date.now();
    try {
      await helpers.open(${JSON.stringify(validateHttpUrl(url))}, ${JSON.stringify({ waitUntil, timeout })});
      return await (${whileAnswering})(page, (async () => {
        ${code}
      })(), ${seconds});
    } finally {
      await helpers.done();
      await closeTab(page);
    }
  `,
    { timeoutMs },
  );
}

export async function liveEval({ url, code, options }) {
  const navTimeout = options.timeoutMs || 30000;
  const waitMs = options.waitMs || 0;
  const waitForSel = options.waitForSelector || null;

  const data = await onLivePage(
    url,
    { waitUntil: options.waitUntil, timeout: navTimeout, timeoutMs: Math.max(60000, navTimeout + waitMs + 15000), seconds: 30 },
    `
    ${options.theme ? `await browse.emulate({ tab: page._tab, colorScheme: ${JSON.stringify(options.theme)} });` : ''}
    ${waitForSel ? `await page.locator(${JSON.stringify(waitForSel)}).first().waitFor({ state: "visible", timeout: ${navTimeout} });` : ''}
    ${waitMs > 0 ? `await page.waitForTimeout(${waitMs});` : ''}
    const value = await page.evaluate((src) => {
      let fn;
      try {
        fn = new Function("return (async () => { const __v = (" + src + "); return typeof __v === 'function' ? await __v() : await __v; })()");
      } catch {
        fn = new Function("return (async () => { " + src + " })()");
      }
      return fn();
    }, ${JSON.stringify(String(code).trim())});
    return {
      url: await page.url(),
      title: await page.title(),
      value,
    };
  `,
  );

  return { tier: 'live', browser: 'helium', ...data };
}

/** What DuckDuckGo finds, asked in the live browser. Its page fills in after it has loaded. */
export async function liveSearch({ query, site, since }) {
  const asked = new URLSearchParams({ q: site ? `${query} site:${site}` : query, ...(since && { df: since }) });
  const { value } = await liveEval({
    url: `https://duckduckgo.com/?${asked}`,
    options: {},
    code: `(async () => {
      const hits = () => [...document.querySelectorAll('article[data-testid="result"]')];
      const nothing = () => /No results found/i.test(document.body.innerText);
      for (let n = 0; n < 40 && hits().length === 0 && !nothing(); n += 1) await new Promise((done) => setTimeout(done, 250));
      if (hits().length === 0 && !nothing()) throw new Error('no usable answer');
      return hits().map((hit) => {
        const link = hit.querySelector('[data-testid="result-title-a"]');
        const about = hit.querySelector('[data-result="snippet"]');
        // Some begin with how old the page is.
        const [when, ...more] = [...(about?.querySelector('span')?.children || [])].map((part) => part.innerText.trim());
        return link && { title: link.innerText.trim(), url: link.href, date: more.length ? when : null, snippet: more.join(' ') || about?.innerText || '', from: ['duckduckgo'] };
      }).filter(Boolean);
    })()`,
  });
  return value;
}

/**
 * The address where Reddit or X would be asked for this themselves. Search engines know neither all posts there nor the newest ones. Null for other
 * sites, which are searched well enough from outside.
 */
export function ownSearch({ query, site, since }) {
  const [host, kind, name] = (site || '').split('/');
  const days = { d: 1, w: 7, m: 31, y: 366 }[since];
  const onReddit = /(^|\.)reddit\.com$/.test(host) && (!kind || (kind === 'r' && name));
  if (!onReddit && !(/^(x|twitter)\.com$/.test(host) && !name)) return null;
  const asked = onReddit
    ? { q: query, ...(name && { restrict_sr: 1 }), ...(since && { t: { d: 'day', w: 'week', m: 'month', y: 'year' }[since] }) }
    : { q: [query, kind && `from:${kind}`, days && `since:${new Date(Date.now() - days * 86400000).toISOString().slice(0, 10)}`].filter(Boolean).join(' '), src: 'typed_query' };
  return onReddit
    ? { name: 'reddit', url: `https://www.reddit.com/${name ? `r/${name}/` : ''}search/?${new URLSearchParams(asked)}` }
    : { name: 'x', url: `https://x.com/search?${new URLSearchParams(asked)}` };
}

/** Asks Reddit or X for so many posts, in the live browser. */
export async function liveSiteSearch({ name, url }, count) {
  const { value } = await liveEval({ url, options: {}, code: `(${name === 'reddit' ? redditHits : xHits})(${count})` });
  return value.map((row) => ({ ...row, from: [name] }));
}

/** Reads Reddit's search page. It holds 7 posts, and the address of the next ones. */
async function redditHits(count) {
  const titles = (from) => [...from.querySelectorAll('a[data-testid="post-title"]')];
  const pause = (ms) => new Promise((done) => setTimeout(done, ms));
  const some = (n, what) => `${n} ${what}${n === '1' ? '' : 's'}`;
  for (let n = 0; n < 40 && titles(document).length === 0 && !/couldn.t find any results|no results/i.test(document.body.innerText); n += 1) await pause(250);
  const rows = new Map();
  let part = document;
  while (part) {
    for (const link of titles(part)) {
      const url = `https://www.reddit.com${new URL(link.getAttribute('href'), 'https://www.reddit.com').pathname}`;
      let box = link;
      while (box.parentElement && !box.querySelector('faceplate-timeago')) box = box.parentElement;
      if (rows.has(url) || titles(box).some((other) => other.getAttribute('href') !== link.getAttribute('href'))) continue;
      const title = (link.getAttribute('aria-label') || link.textContent).trim();
      const [votes, comments] = [...box.querySelectorAll('[data-testid="search-counter-row"] faceplate-number')].map((el) => el.getAttribute('number'));
      const preview = box.textContent.replace(/\s+/g, ' ').split(title).pop().replace(/\s*[\d.,KM]*\s*votes?\s*·\s*[\d.,KM]*\s*comments?.*$/, '').trim();
      rows.set(url, {
        title,
        url,
        date: box.querySelector('faceplate-timeago')?.getAttribute('ts')?.slice(0, 10) || null,
        snippet: [`${url.split('/').slice(3, 5).join('/')}${votes === undefined ? '' : `, ${some(votes, 'vote')}, ${some(comments, 'comment')}`}`, preview].filter(Boolean).join('. '),
      });
    }
    const next = [...part.querySelectorAll('faceplate-partial[src]')].map((el) => el.getAttribute('src')).find((src) => /search/.test(src) && /cursor/.test(src));
    if (rows.size >= count || !next) break;
    const answer = await fetch(next, { headers: { accept: 'text/vnd.reddit.partial+html, text/html;q=0.9' } });
    part = answer.ok ? new DOMParser().parseFromString(await answer.text(), 'text/html') : null;
  }
  return [...rows.values()].slice(0, count);
}

/** Reads X's search page, which only holds the posts around what is in view. The number of a post tells when it was made. */
async function xHits(count) {
  const pause = (ms) => new Promise((done) => setTimeout(done, ms));
  const rows = new Map();
  for (let n = 0, still = 0; n < 60 && still < (rows.size ? 5 : 40) && rows.size < count; n += 1) {
    const before = rows.size;
    for (const post of document.querySelectorAll('[role=article], article')) {
      const [, by, id] = [...post.querySelectorAll('a[href*="/status/"]')].map((a) => a.getAttribute('href').match(/^\/(\w+)\/status\/(\d+)$/)).find(Boolean) || [];
      if (!id || rows.has(id)) continue;
      const lines = post.innerText.trim().split('\n');
      const said = lines.slice(Math.max(0, lines.findIndex((line) => line === `@${by}`)) + 2).filter((line) => !/^(Show more|Show original|Translated from .*|[\d.,]+[KM]?|·)$/.test(line));
      rows.set(id, { title: `${lines[0]} (@${by})`, url: `https://x.com/${by}/status/${id}`, date: new Date(Number(BigInt(id) >> 22n) + 1288834974657).toISOString().slice(0, 10), snippet: said.join(' ') });
    }
    if (rows.size >= count || (rows.size === 0 && /No results for/.test(document.body.innerText))) break;
    still = rows.size > before ? 0 : still + 1;
    if (rows.size > 0) window.scrollBy(0, window.innerHeight);
    await pause(250);
  }
  return [...rows.values()].slice(0, count);
}

/** Opens a page in one tab and tells `readSettled` what it needs to know. Sent into browse's sandbox as source text. */
function tabHelpers(browse, tab) {
  const record = (action, more) => browse.network({ tab: tab._tab, action, ...more }).catch(() => null);
  /**
   * iCloud Passwords opens its popup over a login box, which locks browse out. Escape closes it without
   * reaching the page, and it comes back unless the cursor leaves the box.
   */
  const unjam = async (err) => {
    if (!/extension's popup/.test(String(err?.message || err))) return false;
    await browse.press({ tab: tab._tab, key: 'Escape' }).catch(() => {});
    await tab.evaluate(() => document.activeElement?.blur()).catch(() => {});
    return true;
  };
  const within = (ms, work) => Promise.race([work, tab.waitForTimeout(ms).then(() => { throw new Error('the browser stopped answering'); })]);
  return {
    unjam,
    open: async (url, { waitUntil, timeout }) => {
      await record('start', { resourceTypes: ['Document', 'Script', 'XHR', 'Fetch'], bodies: false });
      const until = Date.now() + timeout;
      try {
        await within(timeout + 5000, tab.goto(url, { waitUntil: 'commit', timeout }));
        // As in pageText, and before the translator has begun.
        await within(5000, tab.evaluate(() => document.documentElement?.classList.add('notranslate'))).catch(() => {});
        const left = Math.max(1000, until - Date.now());
        if (waitUntil !== 'commit') await within(left + 5000, tab.waitForLoadState(waitUntil, { timeout: left }));
      } catch (err) {
        // A browser saves what it does not show, and gives up on the tab then. Where the address led tells which file that is.
        if (/ERR_ABORTED/.test(String(err?.message || err))) err.led = ((await record('stop'))?.exchanges || []).map(({ request }) => request).filter((one) => one.resourceType === 'Document').map((one) => one.url);
        if (!(await unjam(err))) throw err;
      }
      // browse does not count that as a failure, but until something comes the tab stays as it was.
      if ((await tab.url()) === 'about:blank') throw new Error(`the site did not answer within ${Math.round(timeout / 1000)} s`);
    },
    done: () => within(5000, record('cancel')).catch(() => {}),
    count: async () => {
      const now = await record('status');
      return now?.active ? { pending: now.pendingCount, seen: now.entryCount } : null;
    },
  };
}

/** Puts a file together from the pieces that a script for browse has written. */
function gather(prefix, count, file) {
  for (let part = 0; part < count; part += 1) fs.appendFileSync(file, Buffer.from(fs.readFileSync(path.join(os.tmpdir(), prefix + part), 'latin1'), 'base64'));
  return file;
}

function clearAway(prefix) {
  for (const name of fs.readdirSync(os.tmpdir()).filter((one) => one.startsWith(prefix))) fs.rmSync(path.join(os.tmpdir(), name), { force: true });
}

/**
 * Reads pages in background tabs of the live session, three at a time: one tab per site, or two if there are many pages of it. A file that a tab shows is
 * put into `options.dir`.
 */
export async function liveRead(urls, options = {}) {
  const sites = Object.values(Object.groupBy(urls, (u) => new URL(u).hostname)).flatMap((list) => (list.length > 3 ? [0, 1].map((half) => list.filter((_, n) => n % 2 === half)) : [list]));
  const slowest = Math.max(...sites.map((s) => s.length));
  // browse caps what a script may return, so the text travels through a file in its private folder.
  const name = `hw-read-${process.pid}-${crypto.randomBytes(6).toString('hex')}.json`;
  const pieces = name.replace('.json', '-');
  const saved = path.join(os.tmpdir(), name);
  let failure = 'your Helium gave no answer';
  let rows = [];
  try {
    await executeBrowseIsolated(
      `
      const readText = ${pageText};
      const readSettled = ${readSettled};
      const tabHelpers = ${tabHelpers};
      const whileAnswering = ${whileAnswering};
      const takeFile = ${takeFile};
      const despiteLeaving = ${despiteLeaving};
      let taken = 0;
      const readTab = async (tab, helpers, options) => {
        const watched = { ...options, network: helpers.count, unjam: helpers.unjam };
        const got = await readSettled(tab, readText, watched);
        if (!got.file) return got;
        const prefix = ${JSON.stringify(pieces)} + (taken += 1) + '-';
        const visit = async () => {
          await helpers.open(new URL('/', got.final).href, { waitUntil: 'commit', timeout: 10000 });
          await readSettled(tab, readText, { deadline: Date.now() + 15000, maxMs: 8000, network: helpers.count, unjam: helpers.unjam });
        };
        const file = await despiteLeaving(tab, () => takeFile(tab, got.final, { shown: true, visit, write: (part, data) => files.write(prefix + part, data) }));
        return { ...got, ...file, prefix };
      };
      const sites = ${JSON.stringify(sites.map((s) => s.map(validateHttpUrl)))};
      const originals = ${JSON.stringify(sites)};
      const out = [];
      const save = () => files.write(${JSON.stringify(name)}, JSON.stringify(out));
      const worker = async () => {
        while (sites.length) {
          const [list, names] = [sites.shift(), originals.shift()];
          let tab = await context.newPage();
          let helpers = tabHelpers(browse, tab);
          try {
            for (let i = 0; i < list.length; i += 1) {
              const started = Date.now();
              let stuck = false;
              try {
                await helpers.open(list[i], { waitUntil: 'commit', timeout: 25000 });
                const got = await whileAnswering(tab, readTab(tab, helpers, { deadline: started + 37000, maxMs: 12000, links: ${Boolean(options.links)}, raw: ${Boolean(options.raw)}, full: true }));
                out.push({ url: names[i], ...got, ms: Date.now() - started });
              } catch (err) {
                stuck = i + 1 < list.length;
                out.push({ url: names[i], error: String(err && err.message ? err.message : err), led: err && err.led, ms: Date.now() - started });
              }
              await save();
              await helpers.done();
              if (stuck) {
                // The next page must not have to wait for whatever is wrong with this one.
                await closeTab(tab);
                tab = await context.newPage();
                helpers = tabHelpers(browse, tab);
              }
            }
          } finally {
            await closeTab(tab);
          }
        }
      };
      await Promise.all([worker(), worker(), worker()]);
      return out.length;
    `,
      // Each step has a shorter limit of its own, but a large file that keeps coming may take this long.
      { timeoutMs: 45000 * slowest * Math.ceil(sites.length / 3) + 70000 },
    );
  } catch (err) {
    failure = String(err?.message || err);
  }
  try {
    // Whatever went wrong, the pages that were read until then are there.
    rows = JSON.parse(fs.readFileSync(saved, 'utf8'));
    for (const row of rows.filter((one) => one.done)) row.path = gather(row.prefix, row.count, path.join(options.dir, row.prefix));
  } catch {
    // none were
  } finally {
    fs.rmSync(saved, { force: true });
    clearAway(pieces);
  }
  return urls.map((url) => judgeBrowserPage({ via: 'live', ...(rows.find((row) => row.url === url) || { url, error: failure, ms: 0 }) }));
}

/**
 * Fetches files into `dir` from inside pages of their sites, in background tabs of the live session. With `quick` it asks each site only once, and with
 * `unsure` only until it is clear that an address is that of a page.
 */
export async function liveFiles(urls, dir, { quick, unsure, pictures } = {}) {
  const rows = [];
  for (const [n, url] of urls.entries()) {
    const started = Date.now();
    const prefix = `hw-file-${crypto.randomBytes(8).toString('hex')}-`;
    const file = path.join(dir, `live-${n}-${started}`);
    const { home, address } = standFor(url);
    const settled = `(${readSettled})(page, ${pageText}, { deadline: Date.now() + 37000, maxMs: 12000, network: helpers.count, unjam: helpers.unjam })`;
    const opened = (where) => `async () => { await helpers.open(${JSON.stringify(where)}, { waitUntil: 'commit', timeout: 25000 }); return ${settled}; }`;
    try {
      const { count, ...got } = await onLivePage(
        home,
        { waitUntil: 'commit', timeout: 25000, timeoutMs: 660000 },
        `
        return await (${takeFile})(page, ${JSON.stringify(address)}, {
          pictures: ${JSON.stringify(pictures)},
          unsure: ${Boolean(unsure)},
          visit: ${quick ? null : opened(new URL('/', url).href)},
          open: ${quick || !opensHere(url) ? null : opened(url)},
          write: (n, data) => files.write(${JSON.stringify(prefix)} + n, data),
        });
      `,
      );
      rows.push({ url, ...got, ...(got.done && { path: gather(prefix, count, file) }), ms: Date.now() - started });
    } catch (err) {
      rows.push({ url, error: String(err?.message || err), ms: Date.now() - started });
    } finally {
      clearAway(prefix);
    }
  }
  return rows;
}

/** Photographs charts and pictures into `dir`, from a background tab of the live session. */
export async function livePictures(url, wanted, dir) {
  const prefix = `hw-picture-${crypto.randomBytes(8).toString('hex')}-`;
  try {
    const { taken, left } = await onLivePage(
      url,
      { waitUntil: 'commit', timeout: 25000, timeoutMs: 180000 },
      `
      const settle = (deadline, lively) => (${readSettled})(page, ${pageText}, { deadline, maxMs: 12000, network: helpers.count, unjam: helpers.unjam, lively });
      await settle(started + 37000);
      return (${despiteLeaving})(page, () => (${photograph})(page, {
        scrollThrough: ${scrollThrough},
        settle: () => settle(Date.now() + 12000, true),
        markPictures: ${markPictures},
        takePicture: ${takePicture},
        wanted: ${JSON.stringify(wanted)},
        dpr: 2,
        file: (n) => files.path(${JSON.stringify(prefix)} + n + '.png'),
        photo: ${photoWith('page', 2)},
      }));
    `,
    );
    return { left, taken: taken.map((t) => (t.paths ? { ...t, paths: t.paths.map((file) => path.join(dir, path.basename(file))) } : t)) };
  } finally {
    for (const name of fs.readdirSync(os.tmpdir()).filter((n) => n.startsWith(prefix))) {
      fs.copyFileSync(path.join(os.tmpdir(), name), path.join(dir, name));
      fs.rmSync(path.join(os.tmpdir(), name), { force: true });
    }
  }
}

export async function liveCss({ url, selector, props, options }) {
  const propList =
    props && props.length > 0
      ? props.flatMap((p) => String(p).split(',').map((x) => x.trim()).filter(Boolean))
      : DEFAULT_CSS_PROPS;
  const navTimeout = options.timeoutMs || 30000;
  const waitMs = options.waitMs || 0;
  const hoverTarget = options.hover
    ? options.hover === true || options.hover === 'self'
      ? selector
      : options.hover
    : null;

  const data = await onLivePage(
    url,
    { waitUntil: options.waitUntil, timeout: navTimeout, timeoutMs: Math.max(60000, navTimeout + waitMs + 15000) },
    `
    ${options.viewport ? `await browse.emulate({ tab: page._tab, viewport: { width: ${options.viewport.width}, height: ${options.viewport.height}, deviceScaleFactor: ${options.dpr || 1}, mobile: ${Boolean(options.mobile)} } });` : ''}
    ${options.theme ? `await browse.emulate({ tab: page._tab, colorScheme: ${JSON.stringify(options.theme)} });` : ''}
    ${options.waitForSelector ? `await page.locator(${JSON.stringify(options.waitForSelector)}).first().waitFor({ state: "visible", timeout: ${navTimeout} });` : ''}
    ${waitMs > 0 ? `await page.waitForTimeout(${waitMs});` : ''}
    ${options.beforeJs ? `await page.evaluate((src) => (new Function("return (async () => { " + src + " })()"))(), ${JSON.stringify(options.beforeJs)});` : ''}
    const readStyles = () => page.evaluate(({ sel, propList, matchAll }) => {
      const toKebab = (name) => name.startsWith("--") ? name : name.replace(/[A-Z]/g, (m) => "-" + m.toLowerCase());
      const els = matchAll ? Array.from(document.querySelectorAll(sel)) : [document.querySelector(sel)].filter(Boolean);
      return els.map((el, index) => {
        const cs = getComputedStyle(el);
        const rect = el.getBoundingClientRect();
        const styles = {};
        for (const p of propList) styles[p] = cs.getPropertyValue(toKebab(p)).trim();
        return {
          index,
          tag: el.tagName.toLowerCase(),
          text: (el.innerText || el.textContent || "").trim().slice(0, 120),
          rect: {
            x: Math.round(rect.x * 100) / 100,
            y: Math.round(rect.y * 100) / 100,
            width: Math.round(rect.width * 100) / 100,
            height: Math.round(rect.height * 100) / 100,
          },
          styles,
        };
      });
    }, { sel: ${JSON.stringify(selector)}, propList: ${JSON.stringify(propList)}, matchAll: ${Boolean(options.all)} });

    const idleNodes = await readStyles();
    if (!idleNodes.length) throw new Error("Selector matched 0 elements: " + ${JSON.stringify(selector)});
    let hoverNodes = null;
    if (${JSON.stringify(hoverTarget)}) {
      await page.locator(${JSON.stringify(hoverTarget)}).first().hover({ timeout: ${navTimeout} });
      await page.waitForTimeout(${options.hoverWaitMs ?? 200});
      hoverNodes = await readStyles();
    }
    return { url: await page.url(), idleNodes, hoverNodes };
  `,
  );

  const enrich = (n) => {
    const hex = {};
    for (const [k, v] of Object.entries(n.styles)) {
      const h = rgbToHex(v);
      if (h) hex[k] = h;
    }
    return { ...n, hex };
  };

  const result = {
    tier: 'live',
    url: data.url,
    theme: options.theme || 'default',
    selector,
    matches: data.idleNodes.length,
    idle: options.all ? data.idleNodes.map(enrich) : enrich(data.idleNodes[0]),
  };
  if (data.hoverNodes) {
    result.hoverTarget = hoverTarget;
    result.hover = options.all ? data.hoverNodes.map(enrich) : enrich(data.hoverNodes[0]);
    if (!options.all && data.idleNodes[0] && data.hoverNodes[0]) {
      const changed = {};
      for (const p of propList) {
        if (data.idleNodes[0].styles[p] !== data.hoverNodes[0].styles[p]) {
          changed[p] = {
            idle: data.idleNodes[0].styles[p],
            idleHex: rgbToHex(data.idleNodes[0].styles[p]),
            hover: data.hoverNodes[0].styles[p],
            hoverHex: rgbToHex(data.hoverNodes[0].styles[p]),
          };
        }
      }
      result.changed = changed;
    }
  }
  return result;
}

/** Source text of what `takePicture` needs in browse, which counts from the edge of the window. */
function photoWith(tab, dpr) {
  return `(path, clip, at) => ${tab}.screenshot({ path, scale: ${dpr} > 1 ? 'device' : 'css', ...(clip ? { clip: { ...clip, x: clip.x - at.x, y: clip.y - at.y } } : {}) })`;
}

export async function liveShot({ url, outputPath, options }) {
  const safeUrl = validateHttpUrl(url);
  const absOut = path.resolve(outputPath);
  fs.mkdirSync(path.dirname(absOut), { recursive: true });
  const navTimeout = options.timeoutMs || 30000;
  const dpr = options.dpr ?? 2;
  const hoverSel = options.hover
    ? options.hover === true || options.hover === 'self'
      ? options.selector
      : options.hover
    : null;
  if (options.hover && !hoverSel) {
    throw new Error('--hover on `shot` requires a CSS selector (or --selector).');
  }
  const tmpName = `hw-shot-${process.pid}-${crypto.randomBytes(6).toString('hex')}`;
  let written = [];

  try {
    const askedToWait = Boolean(options.waitMs > 0 || options.waitForSelector || options.waitUntil);
    const data = await onLivePage(
      safeUrl,
      {
        waitUntil: options.waitUntil || (askedToWait ? 'domcontentloaded' : 'commit'),
        timeout: navTimeout,
        timeoutMs: Math.max(120000, navTimeout + (options.waitMs || 0) + 15000),
      },
      `
      const settle = (until, lively) => (${readSettled})(page, ${pageText}, { deadline: ${askedToWait} ? 0 : until, maxMs: 12000, network: helpers.count, unjam: helpers.unjam, lively });
      // Frames from other sites always draw at the screen's own scale. A picture at 1x is therefore drawn at that too, and taken smaller.
      const scale = ${dpr} === 1 ? await page.evaluate(() => (devicePixelRatio > 1.5 ? 2 : 1)) : ${dpr};
      const resize = (height) => browse.emulate({
        tab: page._tab,
        viewport: { width: ${options.viewport.width}, height, deviceScaleFactor: scale, mobile: ${Boolean(options.mobile)} },
        ${options.theme ? `colorScheme: ${JSON.stringify(options.theme)},` : ''}
      });
      await resize(${options.viewport.height});
      ${options.waitForSelector ? `await page.locator(${JSON.stringify(options.waitForSelector)}).first().waitFor({ state: "visible", timeout: ${navTimeout} });` : ''}
      ${options.waitMs > 0 ? `await page.waitForTimeout(${options.waitMs});` : ''}
      let seen;
      let changed = false;
      const taken = await (${despiteLeaving})(page, async () => {
      seen = await settle(started + 37000);
      ${options.full ? `await page.evaluate(${scrollThrough}); seen = await settle(Date.now() + 12000, true);` : ''}
      ${options.beforeJs ? `if (!changed) {
        // If it was this code that sent the page elsewhere, it must not run there again.
        changed = true;
        await page.evaluate((src) => (new Function("return (async () => { " + src + " })()"))(), ${JSON.stringify(options.beforeJs)});
      }` : ''}
      ${hoverSel ? `
      // Left to itself, browse scrolls there as slowly as a person.
      await page.locator(${JSON.stringify(options.selector || hoverSel)}).first().evaluate((el) => el.scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' }));
      await page.locator(${JSON.stringify(hoverSel)}).first().hover({ timeout: ${navTimeout} });
      await page.waitForTimeout(${options.hoverWaitMs ?? 200});` : ''}
      return (${takePicture})(page, { ...${JSON.stringify({ selector: options.selector, full: options.full, dpr })}, file: (n) => files.path(${JSON.stringify(tmpName)} + '-' + n + '.png'), photo: ${photoWith('page', dpr)}, resize });
      });
      return { url: await page.url(), taken, seen: { ...seen, text: seen.text.slice(0, 2000) } };
    `,
    );

    written = data.taken.filter((file) => path.basename(file).startsWith(tmpName));
    const missing = data.taken.find((file) => !fs.existsSync(file));
    if (missing) {
      throw new Error(`Expected screenshot at ${missing}, but file was not created.`);
    }
    const verdict = judgePicture(safeUrl, data.seen);
    await joinPieces(absOut, () => data.taken);
    return {
      tier: 'live',
      url: data.url,
      verdict,
      outputPath: absOut,
      bytes: fs.statSync(absOut).size,
      size: pngSize(absOut),
      viewport: options.viewport,
      dpr,
      theme: options.theme || 'default',
      full: Boolean(options.full),
    };
  } finally {
    const left = fs.readdirSync(os.tmpdir()).filter((name) => name.startsWith(tmpName)).map((name) => path.join(os.tmpdir(), name));
    for (const file of new Set([...written, ...left])) fs.rmSync(file, { force: true });
  }
}

export async function liveScript({ scriptPath, options }) {
  const absScript = path.resolve(scriptPath);
  if (!fs.existsSync(absScript) || !fs.lstatSync(absScript).isFile()) {
    throw new Error(`Script file not found: ${absScript}`);
  }
  await ensureBrowseConnected();
  const res = runBrowseSync(['execute', '--file', absScript, '--timeoutMs', String(options.timeoutMs || 60000)], {
    timeoutMs: (options.timeoutMs || 60000) + 15000,
    inheritStdio: true,
  });
  if (res.status !== 0) {
    process.exit(res.status || 1);
  }
  return null;
}

function inferRepoFromGitCwd() {
  try {
    const remote = execFileSync('git', ['remote', 'get-url', 'origin'], {
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore'],
    }).trim();
    const m = /^(?:https:\/\/github\.com\/|(?:ssh:\/\/)?git@github\.com[:/])([\w.-]+\/[\w.-]+?)(?:\.git)?$/i.exec(remote);
    return m ? m[1] : null;
  } catch {
    return null;
  }
}

export function resolvePrUrl(prRef, repoFlag = null) {
  const s = String(prRef).trim();
  const fullUrl = /^https:\/\/github\.com\/([A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+)\/pull\/(\d+)(?:[/?#].*)?$/.exec(s);
  if (fullUrl) {
    return `https://github.com/${fullUrl[1]}/pull/${fullUrl[2]}`;
  }
  const ownerNum = /^([A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+)#(\d+)$/.exec(s);
  if (ownerNum) {
    return `https://github.com/${ownerNum[1]}/pull/${ownerNum[2]}`;
  }
  const bareNum = /^#?(\d+)$/.exec(s);
  if (bareNum) {
    const repo = repoFlag || inferRepoFromGitCwd();
    if (!repo) throw new Error('Cannot infer the repository. Pass --repo OWNER/REPO or a full GitHub PR URL.');
    if (!/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(repo)) {
      throw new Error(`Invalid --repo "${repo}". Expected OWNER/REPO.`);
    }
    return `https://github.com/${repo}/pull/${bareNum[1]}`;
  }
  throw new Error(
    `Invalid PR reference "${prRef}". Pass a full GitHub PR URL, OWNER/REPO#123, or a PR number.`,
  );
}

/**
 * Uploads one or more local image/video files to a GitHub PR via the live
 * Helium session (`browse`) using `#fc-new_comment_field`, extracts the
 * `https://github.com/user-attachments/assets/...` URLs, restores the comment
 * box without posting, closes the tab, and cleans up staged files.
 */
export async function liveGhUpload({ prRef, files, repo = null, dryRun = false, timeoutMs = 90000 }) {
  const prUrl = resolvePrUrl(prRef, repo);
  if (!files || files.length === 0) {
    throw new Error('gh-upload requires at least one file path.');
  }

  const resolvedFiles = files.map((f) => {
    const abs = path.resolve(f);
    if (!fs.existsSync(abs)) throw new Error(`File not found: ${abs}`);
    const st = fs.lstatSync(abs);
    if (!st.isFile()) throw new Error(`Not a regular file: ${abs}`);
    if (st.size === 0) throw new Error(`File is empty: ${abs}`);
    return { original: abs, basename: path.basename(abs), bytes: st.size };
  });

  // Stage files inside realpath(os.tmpdir()) so browse's filesRoots check succeeds
  // for ANY path on disk AND uses zero-copy direct disk path upload (no 10MB base64 cap).
  const realTmp = fs.realpathSync(os.tmpdir());
  const stageDir = fs.mkdtempSync(path.join(realTmp, 'helium-work-gh-upload-'));
  fs.chmodSync(stageDir, 0o700);
  const usedNames = new Set();
  const staged = [];

  try {
    for (let i = 0; i < resolvedFiles.length; i += 1) {
      const item = resolvedFiles[i];
      let name = item.basename.replace(/[^a-zA-Z0-9._-]/g, '_');
      if (usedNames.has(name)) {
        name = `${i + 1}-${name}`;
      }
      usedNames.add(name);
      const stagedPath = path.join(stageDir, name);
      fs.copyFileSync(item.original, stagedPath);
      fs.chmodSync(stagedPath, 0o600);
      staged.push({ ...item, stagedPath });
    }

    const perFileTimeout = Math.max(45000, timeoutMs);
    const totalTimeout = dryRun ? 45000 : perFileTimeout * staged.length + 30000;

    const result = await executeBrowseIsolated(
      `
      const prUrl = ${JSON.stringify(prUrl)};
      const stagedFiles = ${JSON.stringify(staged)};
      const dryRun = ${JSON.stringify(Boolean(dryRun))};
      const perFileTimeout = ${perFileTimeout};

      await page.goto(prUrl, { waitUntil: "domcontentloaded", timeout: 30000 });

      const initial = await page.evaluate(() => ({
        url: location.href,
        title: document.title,
        userLogin: document.querySelector('meta[name="user-login"]')?.getAttribute("content") || null,
        hasFileInput: !!document.querySelector("#fc-new_comment_field"),
        hasTextarea: !!document.querySelector("#new_comment_field"),
      }));

      if (!initial.userLogin) {
        throw new Error("Not signed in to GitHub in the paired Helium profile (url=" + initial.url + ").");
      }
      if (/page not found/i.test(initial.title || "")) {
        throw new Error("GitHub PR not found (404): " + initial.url);
      }

      if (!initial.hasFileInput || !initial.hasTextarea) {
        await page.waitForSelector("#fc-new_comment_field", { state: "attached", timeout: 10000 }).catch(() => {
          throw new Error("Comment file-upload input (#fc-new_comment_field) not found on " + initial.url + " (PR may be locked, 404, or lack comment permission).");
        });
        await page.waitForSelector("#new_comment_field", { state: "attached", timeout: 10000 });
      }

      const meta = await page.evaluate(() => ({
        url: location.href,
        userLogin: document.querySelector('meta[name="user-login"]')?.getAttribute("content") || null,
        hasFileInput: !!document.querySelector("#fc-new_comment_field"),
        hasTextarea: !!document.querySelector("#new_comment_field"),
        accept: document.querySelector("#fc-new_comment_field")?.getAttribute("accept") || null,
      }));

      if (dryRun) {
        const roots = Array.isArray(files.roots) ? files.roots : [];
        const allInRoots = stagedFiles.every((f) =>
          roots.some((r) => f.stagedPath === r || f.stagedPath.startsWith(r + "/")),
        );
        return {
          dryRun: true,
          prUrl: meta.url,
          userLogin: meta.userLogin,
          hasFileInput: meta.hasFileInput,
          hasTextarea: meta.hasTextarea,
          allStagedFilesInBrowseRoots: allInRoots,
          files: stagedFiles.map((f) => ({ file: f.original, bytes: f.bytes })),
        };
      }

      const assetRe = /https:\\/\\/github\\.com\\/user-attachments\\/assets\\/[a-zA-Z0-9_-]+/g;
      const originalValue = await page.evaluate(() => {
        const ta = document.querySelector("#new_comment_field");
        return ta ? ta.value : "";
      });
      const seenUrls = new Set(originalValue.match(assetRe) || []);
      const uploaded = [];

      try {
        for (const item of stagedFiles) {
          await browse.upload({ selector: "#fc-new_comment_field", files: [item.stagedPath] });
          const deadline = Date.now() + perFileTimeout;
          let foundUrl = null;
          while (Date.now() < deadline) {
            const state = await page.evaluate(() => {
              const ta = document.querySelector("#new_comment_field");
              const val = ta ? ta.value : "";
              const container = ta ? ta.closest("file-attachment") : null;
              const errEl = container
                ? container.querySelector(".upload-enabled .bad-file:not([hidden]), .too-big:not([hidden]), .failed-request:not([hidden]), .empty:not([hidden])")
                : null;
              const errVisible = errEl && getComputedStyle(errEl).display !== "none"
                ? (errEl.innerText || "").trim()
                : null;
              return { val, errVisible };
            });

            if (state.errVisible) {
              throw new Error("GitHub rejected upload of " + item.basename + ": " + state.errVisible);
            }

            const matches = state.val.match(assetRe) || [];
            const fresh = matches.find((u) => !seenUrls.has(u));
            const stillUploading = /<!--\\s*Uploading\\b|!\\[Uploading\\b/i.test(state.val);
            if (fresh && !stillUploading) {
              foundUrl = fresh;
              seenUrls.add(fresh);
              break;
            }
            await page.waitForTimeout(350);
          }

          if (!foundUrl) {
            throw new Error("Timed out waiting for GitHub asset URL for " + item.basename);
          }

          const isVideo = /\\.(mp4|mov|webm)$/i.test(item.basename);
          uploaded.push({
            file: item.original,
            basename: item.basename,
            url: foundUrl,
            markdown: isVideo ? foundUrl : "![" + item.basename + "](" + foundUrl + ")",
          });
        }
      } finally {
        // Always restore the comment textarea to its original value WITHOUT ever submitting.
        await page.evaluate((prev) => {
          const ta = document.querySelector("#new_comment_field");
          if (!ta) return;
          ta.value = prev;
          ta.dispatchEvent(new Event("input", { bubbles: true }));
          ta.dispatchEvent(new Event("change", { bubbles: true }));
        }, originalValue).catch(() => {});
      }

      return {
        dryRun: false,
        prUrl: meta.url,
        userLogin: meta.userLogin,
        uploads: uploaded,
      };
    `,
      { timeoutMs: totalTimeout },
    );

    return result;
  } finally {
    fs.rmSync(stageDir, { recursive: true, force: true });
  }
}
