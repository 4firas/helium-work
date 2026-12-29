import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import {
  DEFAULT_CSS_PROPS,
  DEFAULT_PROFILE_DIR,
  HELIUM_BIN,
  IGNORE_DEFAULT_ARGS,
  TELEMETRY_URL_PATTERNS,
  buildHeliumLaunchArgs,
  buildLoopbackEnv,
  computeSpkiPin,
  getProxyConfig,
  loadPlaywrightCore,
  parseViewport,
  pngSize,
  rgbToHex,
  shouldBlockTelemetry,
  validateHttpUrl,
} from './config.mjs';
import { opensHere, standFor, takeFile } from './page-files.mjs';
import { despiteLeaving, markPictures, photograph, scrollThrough, takePicture } from './page-pictures.mjs';
import { judgeBrowserPage, judgePicture, pageText, readSettled, whileAnswering } from './page-text.mjs';
import {
  getDaemonStatus,
  killHeadlessForCloneDir,
  listProcessesUsingProfile,
  settleWithin,
} from './process.mjs';
import {
  cloneWorkProfile,
  createEmptyCloneDir,
  removeCloneDir,
  validateProfileDir,
} from './profile.mjs';
import { joinPieces, stitchBeforeAfter } from './stitch.mjs';
import { ensureTor, isOnionUrl, torBrowserArgs } from './tor.mjs';

const MOBILE_USER_AGENT =
  'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1';

async function applyPageSetup(page, {
  url,
  viewport,
  dpr,
  mobile,
  theme,
  blockTelemetry,
  useCdpMetrics = false,
  allowProxyMitmCert = false,
}) {
  let cdpClient = null;
  if (useCdpMetrics || allowProxyMitmCert) {
    // Keep this CDP session open for the lifetime of `page`; Chromium resets
    // Emulation and Security overrides if the owning CDP session detaches early.
    // Callers detach `cdpClient` in `finally` before closing the page.
    cdpClient = await page.context().newCDPSession(page);
    if (allowProxyMitmCert) {
      await cdpClient.send('Security.setIgnoreCertificateErrors', { ignore: true });
    }
    if (useCdpMetrics) {
      // Call Playwright's setViewportSize FIRST, then apply CDP device metrics
      // AFTER so Playwright does not overwrite deviceScaleFactor back to 1.
      await page.setViewportSize(viewport);
      await cdpClient.send('Emulation.setDeviceMetricsOverride', {
        width: viewport.width,
        height: viewport.height,
        deviceScaleFactor: dpr,
        mobile: Boolean(mobile),
      });
      if (mobile) {
        await cdpClient.send('Emulation.setTouchEmulationEnabled', { enabled: true });
        await cdpClient.send('Emulation.setUserAgentOverride', {
          userAgent: MOBILE_USER_AGENT,
        });
      }
    }
  }

  if (theme === 'dark' || theme === 'light') {
    await page.emulateMedia({ colorScheme: theme });
  }

  if (shouldBlockTelemetry(url, blockTelemetry)) {
    for (const pattern of TELEMETRY_URL_PATTERNS) {
      await page.route(pattern, (route) => route.fulfill({ status: 204, body: '' }));
    }
  }

  return cdpClient;
}

/** Retries failures that come and go. Many onion sites answer on only one of http and https, so there the second try swaps them. */
async function openPage(page, url, gotoOptions) {
  const onion = isOnionUrl(url);
  const swapped = onion ? url.replace(/^http(s?):/, (_, s) => (s ? 'http:' : 'https:')) : url;
  // Chromium/Playwright can report transient net::ERR_ABORTED during initial
  // cross-origin auth handshakes (e.g. Clerk 307 refresh) even after cookies update.
  const transient = onion ? /net::ERR_/ : /net::ERR_(ABORTED|SOCKS_CONNECTION_FAILED|TUNNEL_CONNECTION_FAILED)/;
  for (let attempt = 1; ; attempt += 1) {
    try {
      return await page.goto(attempt === 2 ? swapped : url, gotoOptions);
    } catch (err) {
      if (/Timeout \d+ms exceeded/.test(String(err?.message || err))) throw new Error(`the site did not answer within ${Math.round(gotoOptions.timeout / 1000)} s`);
      if (attempt === 3 || !transient.test(String(err?.message || err))) throw err;
      await page.waitForTimeout(500 * attempt);
    }
  }
}

async function navigateAndSettle(page, url, {
  waitUntil,
  timeoutMs = 30000,
  waitMs = 0,
  waitForSelector = null,
} = {}) {
  const safeUrl = validateHttpUrl(url);
  try {
    await openPage(page, safeUrl, { waitUntil: waitUntil || 'domcontentloaded', timeout: timeoutMs });
    // One slow file, often an ad or a tracker, must not cost the whole page.
    if (!waitUntil) await page.waitForLoadState('load', { timeout: 10000 }).catch(() => {});
  } catch (err) {
    const msg = String(err?.message || err);
    if (msg.includes('net::ERR_ABORTED') && shouldBlockTelemetry(safeUrl)) {
      throw new Error(
        `${msg}\nUse \`helium-work daemon start\` to reuse one test session across calls, or pass \`--anon\` for public pages.`,
      );
    }
    throw err;
  }
  if (waitForSelector) {
    await page.locator(waitForSelector).first().waitFor({ state: 'visible', timeout: timeoutMs });
  }
  if (waitMs > 0) {
    await page.waitForTimeout(waitMs);
  }
}

export async function withHeadlessSession(options, fn) {
  const {
    profileDir = DEFAULT_PROFILE_DIR,
    profileExplicit = false,
    direct = false,
    fresh = false,
    requireDaemon = false,
    viewport = parseViewport(null, false),
    dpr = 1,
    mobile = false,
    theme = null,
    blockTelemetry = undefined,
    url = null,
  } = options;
  const tor = Boolean(options.tor || isOnionUrl(url));
  const anon = Boolean(options.anon || tor);
  if (tor) {
    if (direct || requireDaemon || profileExplicit) {
      throw new Error('Pages over tor always use a clean throwaway profile. Drop --direct, --daemon or --profile.');
    }
    await ensureTor();
  }

  const { chromium } = loadPlaywrightCore();
  const { proxyServer, certFile } = getProxyConfig();
  const allowProxyMitmCert = Boolean(proxyServer && certFile && fs.existsSync(certFile));

  // Attempt daemon reuse when appropriate (fast path)
  if (!fresh && !direct && !anon && !profileExplicit) {
    const daemon = await getDaemonStatus();
    if (daemon.running && daemon.healthy && daemon.envMatches) {
      const browser = await chromium.connectOverCDP(daemon.wsEndpoint || daemon.browserUrl);
      let page = null;
      let bcdp = null;
      let pageCdp = null;
      try {
        if (allowProxyMitmCert) {
          bcdp = await browser.newBrowserCDPSession();
          await bcdp.send('Security.setIgnoreCertificateErrors', { ignore: true });
        }
        const context = browser.contexts()[0] || (await browser.newContext());
        page = await context.newPage();
        pageCdp = await applyPageSetup(page, {
          url,
          viewport,
          dpr,
          mobile,
          theme,
          blockTelemetry,
          useCdpMetrics: true,
          allowProxyMitmCert,
        });
        return await fn({ page, context, browser, mode: 'daemon', pageCdp });
      } finally {
        if (pageCdp) {
          await settleWithin(pageCdp.detach(), 2000);
        }
        if (bcdp) {
          await settleWithin(bcdp.detach(), 2000);
        }
        if (page) {
          await settleWithin(page.close(), 3000);
        }
        // In Playwright, browser.close() on connectOverCDP only disconnects CDP; daemon stays up.
        await settleWithin(browser.close(), 3000);
      }
    }
    if (requireDaemon) {
      const reason = !daemon.running
        ? 'daemon is not running (run `helium-work daemon start`)'
        : !daemon.healthy
          ? `daemon unhealthy: ${daemon.error || 'unknown error'}`
          : 'daemon proxy/SPKI env does not match current shell (run `helium-work daemon stop && helium-work daemon start`)';
      throw new Error(`Cannot attach to headless daemon: ${reason}`);
    }
  } else if (requireDaemon) {
    throw new Error('--daemon cannot be combined with --fresh, --direct, --anon, or a custom --profile.');
  }

  // Ephemeral launch path (parallel-safe clone by default, --anon empty dir, or --direct)
  let userDataDir;
  let cloneDir = null;

  if (anon) {
    cloneDir = createEmptyCloneDir({ prefix: 'anon' });
    userDataDir = cloneDir;
  } else if (direct) {
    const sourceProfile = validateProfileDir(profileDir, { create: true });
    const holders = listProcessesUsingProfile(sourceProfile);
    if (holders.length > 0) {
      throw new Error(
        `Profile ${sourceProfile} is locked by PID ${holders.map((h) => h.pid).join(', ')}. Omit --direct to use a parallel-safe clone.`,
      );
    }
    userDataDir = sourceProfile;
  } else {
    const sourceProfile = validateProfileDir(profileDir, { create: false });
    cloneDir = cloneWorkProfile(sourceProfile, { prefix: 'run' });
    userDataDir = cloneDir;
  }

  const args = buildHeliumLaunchArgs({
    headless: true,
    spkiPin: tor ? null : computeSpkiPin(),
    proxyServer: tor ? null : proxyServer,
    dpr,
    extraArgs: tor ? torBrowserArgs(url) : [],
  });

  let context = null;
  let cleaningUp = false;

  const cleanup = async () => {
    if (cleaningUp) return;
    cleaningUp = true;
    try {
      if (context) {
        await settleWithin(context.close(), 5000);
      }
    } finally {
      if (cloneDir) {
        await killHeadlessForCloneDir(cloneDir).catch(() => {});
        try {
          removeCloneDir(cloneDir);
        } catch {
          // ignore cleanup race
        }
      }
    }
  };

  const onSignal = (sig) => {
    cleanup().finally(() => {
      process.exit(sig === 'SIGINT' ? 130 : 143);
    });
  };
  process.once('SIGINT', onSignal);
  process.once('SIGTERM', onSignal);

  try {
    context = await chromium.launchPersistentContext(userDataDir, {
      executablePath: HELIUM_BIN,
      headless: true,
      // Only a saved work profile needs the OS keychain. Keep Playwright's mock store for empty profiles.
      ignoreDefaultArgs: anon || (!direct && !fs.existsSync(profileDir)) ? ['--headless'] : [...IGNORE_DEFAULT_ARGS, '--headless'],
      args,
      env: buildLoopbackEnv(process.env),
      viewport,
      deviceScaleFactor: dpr,
      isMobile: Boolean(mobile),
      hasTouch: Boolean(mobile),
      userAgent: mobile ? MOBILE_USER_AGENT : undefined,
      colorScheme: theme === 'dark' || theme === 'light' ? theme : undefined,
      ignoreHTTPSErrors: tor ? isOnionUrl(url) : allowProxyMitmCert,
      javaScriptEnabled: !tor || Boolean(options.js),
    });

    const page = context.pages()[0] || (await context.newPage());
    let pageCdp = null;
    try {
      pageCdp = await applyPageSetup(page, {
        url,
        viewport,
        dpr,
        mobile,
        theme,
        blockTelemetry,
        useCdpMetrics: false,
      });
      return await fn({
        page,
        context,
        browser: context.browser(),
        mode: anon ? 'anon' : direct ? 'direct' : 'clone',
        pageCdp,
      });
    } finally {
      if (pageCdp) {
        await pageCdp.detach().catch(() => {});
      }
    }
  } finally {
    process.removeListener('SIGINT', onSignal);
    process.removeListener('SIGTERM', onSignal);
    await cleanup();
  }
}

/** Ends what is done with a session's page if that gets stuck. */
const watched = (work, seconds) => (session) => whileAnswering(session.page, work(session), seconds);

export function buildEvalInvokerSource(code) {
  const trimmed = String(code).trim();
  // Try as expression / function first; fall back to async function body.
  return `async () => {
    let __fn;
    try {
      __fn = new Function('return (async () => { const __v = (' + ${JSON.stringify(trimmed)} + '); return typeof __v === "function" ? await __v() : await __v; })()');
    } catch {
      __fn = new Function('return (async () => { ' + ${JSON.stringify(trimmed)} + ' })()');
    }
    return await __fn();
  }`;
}

async function runPageJs(page, jsCode) {
  const trimmed = String(jsCode).trim();
  return page.evaluate(async (src) => {
    let runner;
    try {
      runner = new Function(
        `return (async () => { const __v = (${src}); return typeof __v === 'function' ? await __v() : await __v; })()`,
      );
    } catch {
      runner = new Function(`return (async () => { ${src} })()`);
    }
    return await runner();
  }, trimmed);
}

export async function headlessEval({ url, code, options }) {
  // The code itself may keep the page busy for a while.
  const patience = 60;
  return withHeadlessSession({ ...options, url }, watched(async ({ page, mode }) => {
    await navigateAndSettle(page, url, options);
    const from = page.url();
    const value = await runPageJs(page, code).catch((err) => {
      if (!/context was destroyed/i.test(String(err?.message || err))) throw err;
      const to = page.url() === from ? 'elsewhere' : `to ${page.url()}`;
      throw new Error(`The page went ${to} while the code was running, so its result is lost. If it does that by itself, add --wait 3000.`);
    });
    return {
      tier: 'headless',
      mode,
      url: page.url(),
      title: await page.title(),
      value,
    };
  }, patience));
}

/** Counts a page's data requests for `readSettled`, leaving out frames, which are mostly ads and never part of the text. */
function countRequests(page) {
  const open = new Set();
  const asked = new Map();
  let seen = 0;
  const inPage = (r) => {
    try {
      return r.frame() === page.mainFrame();
    } catch {
      return true; // a page that is only just being opened
    }
  };
  page.on('request', (r) => {
    const kind = r.resourceType();
    if (!['document', 'script', 'xhr', 'fetch'].includes(kind) || !inPage(r)) return;
    // Scripts are often announced first and used later, which looks like two requests but arrives once.
    asked.set(r.url(), kind === 'script' ? 1 : (asked.get(r.url()) || 0) + 1);
    if (kind !== 'document') open.add(r);
    seen += 1;
  });
  for (const over of ['requestfinished', 'requestfailed']) page.on(over, (r) => open.delete(r));
  return async () => {
    if (open.size === 0) return { pending: 0, seen };
    // The browser never reports the end of some requests, but the page itself knows what has arrived.
    const pending = await page.evaluate((urls) => {
      const arrived = new Map();
      for (const { name } of performance.getEntriesByType('resource')) arrived.set(name, (arrived.get(name) || 0) + 1);
      return urls.filter(([url, times]) => (arrived.get(url) || 0) < times).length;
    }, [...new Set([...open].map((r) => r.url()))].map((url) => [url, asked.get(url)]));
    return { pending, seen };
  };
}

/** Writes the pieces of a file, which come in any order. */
function writeInto(file) {
  return async (part, data) => {
    const bytes = Buffer.from(data, 'base64');
    const open = fs.openSync(file, fs.constants.O_CREAT | fs.constants.O_WRONLY);
    fs.writeSync(open, bytes, 0, bytes.length, part * 72000);
    fs.closeSync(open);
  };
}

/** Reads a page in a clean, signed-out headless Helium, over tor when `options.tor` is set. A file that it shows is put into `options.dir`. */
export async function headlessRead(url, options = {}) {
  const started = Date.now();
  const via = options.tor ? 'tor' : 'headless';
  const finish = (row) => judgeBrowserPage({ url, via, ...row, ms: Date.now() - started });
  try {
    return await withHeadlessSession({ anon: true, tor: options.tor, js: options.js, url }, watched(async ({ page }) => {
      const network = countRequests(page);
      const [arriveMs, maxMs] = options.tor ? [90000, 25000] : [25000, 12000];
      const res = await openPage(page, url, { waitUntil: 'commit', timeout: arriveMs });
      const got = await readSettled(page, pageText, { deadline: started + arriveMs + maxMs, maxMs, links: Boolean(options.links), raw: Boolean(options.raw), full: true, network, steadyMs: options.tor ? 8000 : undefined });
      if (got.file && options.dir) {
        const file = path.join(options.dir, `clean-${started}-${Math.random()}`);
        const visit = async () => {
          await openPage(page, new URL('/', got.final).href, { waitUntil: 'commit', timeout: 10000 });
          await readSettled(page, pageText, { deadline: Date.now() + 15000, maxMs: 8000, network });
        };
        // The clean browser loads a PDF twice.
        Object.assign(got, await despiteLeaving(page, () => takeFile(page, got.final, { shown: true, visit: options.tor ? null : visit, write: writeInto(file) })));
        if (got.done) got.path = file;
      }
      return finish({ status: res?.status(), ...got });
    }));
  } catch (err) {
    return finish({ error: String(err?.message || err) });
  }
}

/** Fetches files into `dir` from inside pages of their sites, in a clean, signed-out headless Helium. */
export async function headlessFiles(urls, dir, { quick, pictures } = {}) {
  const rows = [];
  for (const [n, url] of urls.entries()) {
    const started = Date.now();
    const file = path.join(dir, `clean-${n}-${started}`);
    const { home, address } = standFor(url);
    try {
      const got = await withHeadlessSession({ anon: true, url }, watched(async ({ page }) => {
        const network = countRequests(page);
        const opened = async (where) => {
          await openPage(page, where, { waitUntil: 'commit', timeout: 25000 });
          return readSettled(page, pageText, { deadline: Date.now() + 37000, maxMs: 12000, network });
        };
        await openPage(page, home, { waitUntil: 'commit', timeout: 25000 });
        return takeFile(page, address, {
          pictures,
          visit: quick ? null : () => opened(new URL('/', url).href),
          open: quick || !opensHere(url) ? null : () => opened(url),
          write: writeInto(file),
        });
      }));
      rows.push({ url, ...got, ...(got.done && { path: file }), ms: Date.now() - started });
    } catch (err) {
      rows.push({ url, error: String(err?.message || err), ms: Date.now() - started });
    }
  }
  return rows;
}

/** Draws SVG drawings into files, each `width` by `height` pixels large. */
export async function headlessDrawings(drawings) {
  return withHeadlessSession({ anon: true, viewport: { width: 2000, height: 1500 } }, async ({ page }) => {
    const pictures = drawings.map(({ drawing, width, height }) => `<img width="${width}" height="${height}" src="data:image/svg+xml;base64,${Buffer.from(drawing).toString('base64')}">`);
    await page.setContent(`<style>body { margin: 0; background: white } img { display: block }</style>${pictures.join('')}`, { timeout: 15000 });
    for (const [n, { path: file }] of drawings.entries()) await page.locator('img').nth(n).screenshot({ path: file, timeout: 15000 });
  });
}

/** What `takePicture` needs in Playwright, which counts from the edge of the window or, for what is outside of it, from that of the page. */
function photoWith(page) {
  return (file, clip, at) => page.screenshot({ path: file, ...(!clip ? {} : at.beyond ? { fullPage: true, clip } : { clip: { ...clip, x: clip.x - at.x, y: clip.y - at.y } }) });
}

/** Photographs charts and pictures into `dir`, from a clean, signed-out headless Helium. */
export async function headlessPictures(url, wanted, dir) {
  return withHeadlessSession({ anon: true, url, dpr: 2 }, watched(async ({ page }) => {
    const network = countRequests(page);
    const deadline = Date.now() + 37000;
    await openPage(page, url, { waitUntil: 'commit', timeout: 25000 });
    const { verdict } = judgeBrowserPage({ url, ...(await readSettled(page, pageText, { deadline, maxMs: 12000, network })) });
    if (verdict !== 'ok') throw new Error('the site did not show this page to a signed-out browser');
    const settle = () => readSettled(page, pageText, { deadline: Date.now() + 12000, maxMs: 12000, network, lively: true });
    return despiteLeaving(page, () => photograph(page, { scrollThrough, settle, markPictures, takePicture, wanted, dpr: 2, file: (n) => path.join(dir, `${n}.png`), photo: photoWith(page) }));
  }));
}

function normalizeCssProps(rawProps) {
  if (!rawProps || rawProps.length === 0) return DEFAULT_CSS_PROPS;
  const out = [];
  for (const item of rawProps) {
    for (const part of String(item).split(',')) {
      const p = part.trim();
      if (p && !out.includes(p)) out.push(p);
    }
  }
  return out.length > 0 ? out : DEFAULT_CSS_PROPS;
}

function enrichHex(stylesObj) {
  const hex = {};
  for (const [k, v] of Object.entries(stylesObj)) {
    const h = rgbToHex(v);
    if (h) hex[k] = h;
  }
  return hex;
}

async function readComputedStyles(page, selector, props, all = false) {
  return page.evaluate(
    ({ sel, propList, matchAll }) => {
      const toKebab = (name) =>
        name.startsWith('--')
          ? name
          : name.replace(/[A-Z]/g, (m) => '-' + m.toLowerCase());
      const els = matchAll
        ? Array.from(document.querySelectorAll(sel))
        : [document.querySelector(sel)].filter(Boolean);
      return els.map((el, index) => {
        const cs = getComputedStyle(el);
        const rect = el.getBoundingClientRect();
        const styles = {};
        for (const p of propList) {
          styles[p] = cs.getPropertyValue(toKebab(p)).trim();
        }
        return {
          index,
          tag: el.tagName.toLowerCase(),
          text: (el.innerText || el.textContent || '').trim().slice(0, 120),
          rect: {
            x: Math.round(rect.x * 100) / 100,
            y: Math.round(rect.y * 100) / 100,
            width: Math.round(rect.width * 100) / 100,
            height: Math.round(rect.height * 100) / 100,
          },
          styles,
        };
      });
    },
    { sel: selector, propList: props, matchAll: all },
  );
}

export async function headlessCss({ url, selector, props, options }) {
  const propList = normalizeCssProps(props);
  return withHeadlessSession({ ...options, url }, watched(async ({ page, mode }) => {
    await navigateAndSettle(page, url, options);
    if (options.beforeJs) {
      await runPageJs(page, options.beforeJs);
      if (options.waitMs > 0) await page.waitForTimeout(options.waitMs);
    }

    const idleNodes = await despiteLeaving(page, () => readComputedStyles(page, selector, propList, Boolean(options.all)));
    if (idleNodes.length === 0) {
      throw new Error(`Selector matched 0 elements on ${page.url()}: ${selector}`);
    }
    const formatNode = (n) => ({ ...n, hex: enrichHex(n.styles) });

    const result = {
      tier: 'headless',
      mode,
      url: page.url(),
      theme: options.theme || 'default',
      selector,
      matches: idleNodes.length,
      idle: options.all ? idleNodes.map(formatNode) : formatNode(idleNodes[0]),
    };

    if (options.hover) {
      const hoverTarget = options.hover === true || options.hover === 'self' ? selector : options.hover;
      await page.locator(hoverTarget).first().hover({ timeout: options.timeoutMs || 30000 });
      await page.waitForTimeout(options.hoverWaitMs ?? 200);
      const hoverNodes = await readComputedStyles(page, selector, propList, Boolean(options.all));
      result.hoverTarget = hoverTarget;
      result.hover = options.all ? hoverNodes.map(formatNode) : formatNode(hoverNodes[0]);
      if (!options.all && idleNodes[0] && hoverNodes[0]) {
        const changed = {};
        for (const p of propList) {
          if (idleNodes[0].styles[p] !== hoverNodes[0].styles[p]) {
            changed[p] = {
              idle: idleNodes[0].styles[p],
              idleHex: rgbToHex(idleNodes[0].styles[p]),
              hover: hoverNodes[0].styles[p],
              hoverHex: rgbToHex(hoverNodes[0].styles[p]),
            };
          }
        }
        result.changed = changed;
      }
    }

    return result;
  }));
}

export async function headlessShot({ url, outputPath, options }) {
  const absOut = path.resolve(outputPath);
  fs.mkdirSync(path.dirname(absOut), { recursive: true });
  const shotOptions = {
    ...options,
    dpr: options.dpr ?? 2,
  };
  return withHeadlessSession({ ...shotOptions, url }, watched(async ({ page, context, mode, pageCdp }) => {
    const network = countRequests(page);
    const askedToWait = shotOptions.waitMs > 0 || shotOptions.waitForSelector || shotOptions.waitUntil;
    const deadline = Date.now() + 37000;
    await navigateAndSettle(page, url, askedToWait ? shotOptions : { ...shotOptions, waitUntil: 'commit' });
    const settle = (until, lively) => readSettled(page, pageText, { deadline: askedToWait ? 0 : until, maxMs: 12000, network, lively });
    let seen;
    let changed = false;
    const prepare = async () => {
      seen = await settle(deadline);
      if (shotOptions.full) {
        await page.evaluate(scrollThrough);
        seen = await settle(Date.now() + 12000, true);
      }
      // If it was this code that sent the page elsewhere, it must not run there again.
      if (shotOptions.beforeJs && !changed) {
        changed = true;
        await runPageJs(page, shotOptions.beforeJs);
        if (shotOptions.waitMs > 0) await page.waitForTimeout(shotOptions.waitMs);
      }
      // Scroll target element into view BEFORE hovering so scrolling does not drop :hover state.
      if (shotOptions.selector) {
        await page.locator(shotOptions.selector).first().scrollIntoViewIfNeeded({ timeout: shotOptions.timeoutMs || 30000 });
      }
      if (shotOptions.hover) {
        const hoverSel =
          typeof shotOptions.hover === 'string' && shotOptions.hover !== 'self'
            ? shotOptions.hover
            : shotOptions.selector;
        if (!hoverSel) {
          throw new Error('--hover on `shot` requires a CSS selector (use --hover=<sel>, --hover-selector <sel>, or --selector <sel>).');
        }
        await page.locator(hoverSel).first().hover({ timeout: shotOptions.timeoutMs || 30000 });
        await page.waitForTimeout(shotOptions.hoverWaitMs ?? 200);
      }
    };

    let photo = photoWith(page);
    let resize = (height) => page.setViewportSize({ ...shotOptions.viewport, height });
    let ownClient;
    if (mode === 'daemon') {
      // Playwright's page.screenshot() over connectOverCDP ignores CDP deviceScaleFactor
      // and captures at scale=1. Reuse `pageCdp` (which holds the active deviceScaleFactor
      // override) for exact captures without dropping :hover. The daemon was started at 2x,
      // which frames from other sites keep to, so pictures at 1x are drawn at 2x and halved.
      const drawn = shotOptions.dpr === 1 ? 2 : shotOptions.dpr;
      if (!pageCdp) ownClient = await context.newCDPSession(page);
      photo = async (file, clip, at) => {
        const { data } = await (pageCdp || ownClient).send('Page.captureScreenshot', {
          format: 'png',
          clip: { ...(clip || { x: 0, y: 0, ...shotOptions.viewport }), scale: shotOptions.dpr / drawn },
          captureBeyondViewport: Boolean(at?.beyond),
        });
        fs.writeFileSync(file, Buffer.from(data, 'base64'));
      };
      resize = async (height) => {
        await page.setViewportSize({ ...shotOptions.viewport, height });
        await (pageCdp || ownClient).send('Emulation.setDeviceMetricsOverride', { ...shotOptions.viewport, height, deviceScaleFactor: drawn, mobile: Boolean(shotOptions.mobile) });
      };
      await resize(shotOptions.viewport.height);
    }
    let verdict;
    try {
      await joinPieces(absOut, (file) => despiteLeaving(page, async () => {
        await prepare();
        verdict = judgePicture(url, seen);
        return takePicture(page, { ...shotOptions, file, photo, resize });
      }));
    } finally {
      await ownClient?.detach().catch(() => {});
    }

    const stat = fs.statSync(absOut);
    return {
      tier: 'headless',
      mode,
      url: page.url(),
      verdict,
      outputPath: absOut,
      bytes: stat.size,
      size: pngSize(absOut),
      viewport: shotOptions.viewport,
      dpr: shotOptions.dpr,
      theme: shotOptions.theme || 'default',
      full: Boolean(shotOptions.full),
    };
  }));
}

function isLocalImagePath(target) {
  if (/^https?:\/\//i.test(target)) return false;
  return fs.existsSync(target) && fs.lstatSync(target).isFile();
}

export async function headlessBeforeAfter({ beforeTarget, afterTarget, outputPath, options, shotFn = headlessShot }) {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'helium-work-ba-'));
  fs.chmodSync(tmpDir, 0o700);
  try {
    let beforePath;
    let afterPath;

    if (isLocalImagePath(beforeTarget)) {
      beforePath = path.resolve(beforeTarget);
    } else {
      beforePath = path.join(tmpDir, 'before.png');
      await shotFn({
        url: beforeTarget,
        outputPath: beforePath,
        options: {
          ...options,
          dpr: options.dpr ?? 2,
          theme: options.beforeTheme ?? options.theme,
          beforeJs: options.beforeJs,
        },
      });
    }

    if (isLocalImagePath(afterTarget)) {
      afterPath = path.resolve(afterTarget);
    } else {
      afterPath = path.join(tmpDir, 'after.png');
      await shotFn({
        url: afterTarget,
        outputPath: afterPath,
        options: {
          ...options,
          dpr: options.dpr ?? 2,
          theme: options.afterTheme ?? options.theme,
          beforeJs: options.afterJs ?? options.beforeJs,
        },
      });
    }

    const stitched = stitchBeforeAfter({
      beforePath,
      afterPath,
      outputPath,
      beforeLabel: options.beforeLabel || 'BEFORE',
      afterLabel: options.afterLabel || 'AFTER',
      title: options.title || '',
      layout: options.layout || 'side-by-side',
      theme: options.theme || 'dark',
    });

    return {
      tier: options.live ? 'live' : 'headless',
      before: beforeTarget,
      after: afterTarget,
      outputPath: stitched.outputPath,
      dimensions: stitched.dimensions,
      bytes: fs.statSync(stitched.outputPath).size,
      layout: options.layout || 'side-by-side',
      theme: options.theme || 'dark',
      dpr: options.dpr ?? 2,
    };
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
}

export async function headlessScript({ scriptPath, scriptArgs, options }) {
  const absScript = path.resolve(scriptPath);
  if (!fs.existsSync(absScript) || !fs.lstatSync(absScript).isFile()) {
    throw new Error(`Script file not found: ${absScript}`);
  }
  const mod = await import(pathToFileURL(absScript).href);
  const entry =
    typeof mod.default === 'function'
      ? mod.default
      : typeof mod.run === 'function'
        ? mod.run
        : null;
  if (!entry) {
    throw new Error(
      `Script ${absScript} must export a default async function (or named \`run\`) accepting ({ page, context, browser, args, options }).`,
    );
  }
  return withHeadlessSession({ ...options, url: options.url || null }, async ({ page, context, browser, mode }) => {
    if (options.url) {
      await navigateAndSettle(page, options.url, options);
    }
    const result = await entry({ page, context, browser, args: scriptArgs, options, mode });
    return { tier: 'headless', mode, result };
  });
}
