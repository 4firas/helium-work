import { execFileSync, spawn, spawnSync } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { fileBehind, isFileName, isIndex, isPlainView, mayBeFile, namesFile, passedOn, readableUrl } from './addresses.mjs';
import { CACHE_ROOT, HOME, TEST_HOSTS, WEB_PYTHON, ensurePrivateDir } from './config.mjs';
import { headlessDrawings, headlessFiles, headlessPictures, headlessRead } from './headless.mjs';
import { ensureBrowseConnected, getBrowseStatusRaw, liveFiles, livePictures, liveRead, liveSearch, liveSiteSearch, ownSearch } from './live.mjs';
import { standFor } from './page-files.mjs';
import { linesOnlyIn, partsOnlyIn, withHidden } from './page-text.mjs';
import { textView } from './sections.mjs';
import { stackPngs } from './stitch.mjs';
import { TOR_PORT, ensureTor, isOnionUrl, torIdentity } from './tor.mjs';

const WEB_PY = fileURLToPath(new URL('./web.py', import.meta.url));
const ROUTES_PATH = path.join(CACHE_ROOT, 'routes.json');
const DAY_MS = 24 * 60 * 60 * 1000;
const ROUTE_TTL_MS = 14 * DAY_MS;
const PAGES_DIR = path.join(CACHE_ROOT, 'pages');
const PAGE_TTL_SECONDS = 60;

// Sites that only make sense signed in, or that never answer a plain request.
const LIVE_FIRST = [
  'mail.google.com', 'calendar.google.com', 'drive.google.com', 'docs.google.com', 'x.com', 'twitter.com',
  'instagram.com', 'facebook.com', 'reddit.com', 'tiktok.com', 'discord.com', 'web.telegram.org',
  'web.whatsapp.com', 'notion.so', 'figma.com', 'linear.app', 'slack.com', 'chatgpt.com', 'claude.ai',
];
// A 404 here usually means "private, and you are signed out".
const HIDES_PRIVATE_PAGES = ['github.com', 'gitlab.com', 'huggingface.co', 'vercel.com'];
// A signed-in visit can identify the viewer on these sites.
const SHOWS_VISITORS = ['linkedin.com'];
// These turn away browsers that are signed out, but let other sites show their posts.
const SHOWN_BY_OTHERS = /^https?:\/\/(?:[\w-]+\.)?(?:reddit\.com\/r\/\w+\/?(?:comments\/.+)?|(?:x|twitter)\.com\/\w+\/status\/\d+.*)$/i;
// Reads of these are usually checks on a deploy, which must never see an old copy.
const ALWAYS_FRESH = [...TEST_HOSTS, 'vercel.app', 'vercel.com'];
// What the numbered parts of a file are called.
const PARTS = { pptx: 'slide', ppt: 'slide', odp: 'slide', xlsx: 'sheet', xls: 'sheet', ods: 'sheet', epub: 'part' };
const NEEDS_BROWSER = new Set(['blocked', 'js', 'login', 'unreachable']);
// What a page says that keeps something from whoever has no account.
const CLOSED = new RegExp('\\b(?:subscribe|sign up|sign in|log ?in|register|join|upgrade|become a (?:member|subscriber)|create an? (?:free )?account)(?: now| today| here)? (?:to|and) (?:continue|keep|read|unlock|view|access|see|get (?:full )?access)\\b[^.\\n]{0,60}|' +
  "\\byou (?:do not|don['\u2019]t) have (?:access|permission)\\b[^.\\n]{0,60}|\\b(?:for|to) (?:our )?(?:paying |paid |registered |premium )?(?:subscribers|members) only\\b|" +
  '\\b(?:continue|keep) reading [^.]{0,40}\\b(?:with|by) an? [^.]{0,30}\\b(?:subscription|account)\\b|\\balready an? [^.?\\n]{0,20}\\b(?:subscriber|member)\\?|' +
  '\\b(?:exclusive|reserved|(?:only|exclusively) available) (?:to|for) (?:our )?(?:paying |paid |registered |premium )?(?:subscribers|members)\\b|\u0644\u0644\u0645\u0634\u062a\u0631\u0643\u064a\u0646 \u0641\u0642\u0637|\u0633\u062c\u0644 \u0627\u0644\u062f\u062e\u0648\u0644 \u0644\\S+|\u0627\u0634\u062a\u0631\u0643 \u0644\u0644?\u0645\u062a\u0627\u0628\u0639\u0629', 'i');
// Longer pages were whole although they said so.
const MOST_CLOSED = 5000;
// Long random names in addresses, which often are all that keeps a page private.
const LIKE_A_KEY = /[\da-f]{8}(?:-[\da-f]{4}){3}-|[\da-f]{32}|(?=\w*[a-z])(?=\w*[A-Z])(?=\w*\d)\w{14}/;
// Pictures of one page that are saved.
const MOST_SAVED = 100;
// Documents on one page that are read along with it.
const MOST_DOCUMENTS = 3;

function hostOf(url) {
  return new URL(url).hostname.toLowerCase().replace(/^www\./, '');
}

function isFile(url) {
  return url.startsWith('file:');
}

function onList(host, list) {
  return list.some((h) => host === h || host.endsWith(`.${h}`));
}

function isPrivateHost(host) {
  return host === 'localhost' || host.endsWith('.localhost') || host.endsWith('.local') ||
    /^(127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|\[?::1)/.test(host);
}

function loadJson(file, fallback) {
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch {
    return fallback;
  }
}

function saveJson(file, value) {
  ensurePrivateDir(CACHE_ROOT);
  const tmp = `${file}.${process.pid}.tmp`;
  fs.writeFileSync(tmp, JSON.stringify(value), { mode: 0o600 });
  fs.renameSync(tmp, file);
}

/** A site with the first part of a page's address, as often only one part of a site needs a browser. */
function partOf(url) {
  const [, part] = new URL(url).pathname.split('/');
  return isFile(url) ? url : `${hostOf(url)}/${part}`;
}

/** Under this name routes.json remembers that one part of a site needs no browser, although its pages look unfinished. */
function completeWithout(page) {
  return `${partOf(page.url)} complete despite ${page.waiting.join('+')}`;
}

function learnedRoutes() {
  const now = Date.now();
  return Object.fromEntries(Object.entries(loadJson(ROUTES_PATH, {})).filter(([, at]) => now - at < ROUTE_TTL_MS));
}

/** Result numbers are kept per agent session or terminal shell, so parallel agents never read each other's lists. */
function lastFindPath() {
  const key = process.env.OPENCODE_SESSION_ID || process.env.CLAUDE_CODE_SESSION_ID || process.env.CODEX_THREAD_ID || `shell-${process.ppid}`;
  return path.join(CACHE_ROOT, 'finds', `${key.replace(/[^\w-]/g, '').slice(-48)}.json`);
}

function rememberFind(results) {
  const file = lastFindPath();
  ensurePrivateDir(CACHE_ROOT);
  ensurePrivateDir(path.dirname(file));
  for (const name of fs.readdirSync(path.dirname(file))) {
    const old = path.join(path.dirname(file), name);
    // It may be gone already, as several of these can run at once.
    if (fs.statSync(old, { throwIfNoEntry: false })?.mtimeMs < Date.now() - DAY_MS) fs.rmSync(old, { force: true });
  }
  saveJson(file, results.map((r) => r.url));
}

export function looksLikeUrl(text) {
  return /^https?:\/\//i.test(text) || /^[\w-]+(\.[\w-]+)*\.[a-z]{2,}(:\d+)?([/?#]\S*)?$/i.test(text) || /^localhost(:\d+)?(\/\S*)?$/i.test(text);
}

export function looksLikePath(text) {
  return /^(file:|~?\/|\.\.?\/)/.test(text);
}

/** The file on this Mac that is meant, if one is. "report.pdf" could also be a site, but not if there is such a file here. */
function fileNamed(raw) {
  const named = raw.startsWith('file://') ? fileURLToPath(raw) : path.resolve(raw.replace(/^~(?=\/)/, HOME));
  const found = fs.statSync(named, { throwIfNoEntry: false })?.isFile();
  // No site can be called .pdf or the like, except for .zip, .mov and .mobi.
  const isName = isFileName(raw) && !/[/:]|\.(zip|mov|mobi)$/i.test(raw);
  if (!found && (looksLikePath(raw) || isName)) throw new Error(`No such file: ${named}`);
  return found ? named : null;
}

export function resolveTarget(raw) {
  if (/^#?\d{1,2}$/.test(raw)) {
    const url = loadJson(lastFindPath(), [])[Number(raw.replace('#', '')) - 1];
    if (!url) throw new Error(`No result ${raw} from a recent \`helium-work find\` in this session. Pass the URL instead.`);
    return url;
  }
  const file = fileNamed(raw);
  if (file) return pathToFileURL(file).toString();
  if (!looksLikeUrl(raw)) throw new Error(`Not a URL, a file or a result number: "${raw}"`);
  if (/^https?:\/\//i.test(raw)) return passedOn(new URL(raw).toString());
  const plain = isOnionUrl(`http://${raw}`) || isPrivateHost(raw.split(/[:/]/)[0]);
  return new URL(`${plain ? 'http' : 'https'}://${raw}`).toString();
}

function askPython(request) {
  if (!fs.existsSync(WEB_PYTHON)) throw new Error(`Python tools missing at ${WEB_PYTHON}. Run \`uv sync --locked\` in the helium-work checkout.`);
  return new Promise((resolve, reject) => {
    const child = spawn(WEB_PYTHON, ['-EsB', WEB_PY], { stdio: ['pipe', 'pipe', 'pipe'] });
    let out = '';
    let err = '';
    child.stdout.setEncoding('utf8').on('data', (d) => { out += d; });
    child.stderr.setEncoding('utf8').on('data', (d) => { err += d; });
    child.on('error', reject);
    child.on('close', (code) => {
      if (code !== 0) reject(new Error(err.trim().split('\n').pop() || `web.py exited ${code}`));
      else resolve(out.split('\n').filter(Boolean).map((line) => JSON.parse(line)));
    });
    child.stdin.end(JSON.stringify(request));
  });
}

/** Codex sets this where its sandbox has no network, which would otherwise look like DNS errors and a missing browser. */
function requireNetwork() {
  if (process.env.CODEX_SANDBOX_NETWORK_DISABLED !== '1') return;
  throw new Error('This shell is sandboxed without network access. Run the same command again outside the sandbox.');
}

async function torRequest() {
  await ensureTor();
  return { port: TOR_PORT, identity: torIdentity() };
}

async function liveConnected() {
  try {
    if (getBrowseStatusRaw().connected) return true;
    if (spawnSync('/usr/bin/pgrep', ['-x', 'Helium']).status !== 0) return false;
    // Helium is open but browse's relay was asleep: wake it instead of quietly reading signed out.
    await ensureBrowseConnected({ waitMs: 6000 });
    return true;
  } catch {
    return false;
  }
}

/** Where a page is kept for a minute, or null for pages that must be read anew or leave no trace. */
function keptPath(url, options) {
  const host = hostOf(url);
  if (options.raw || options.route === 'tor' || isFile(url) || isOnionUrl(url) || isPrivateHost(host) || onList(host, ALWAYS_FRESH)) return null;
  const key = JSON.stringify([url, options.route || '', Boolean(options.anon), options.pdfPages || '']);
  return path.join(PAGES_DIR, `${crypto.createHash('sha256').update(key).digest('hex').slice(0, 32)}.json`);
}

function recall(url, options) {
  const file = options.fresh ? null : keptPath(url, options);
  const kept = file && loadJson(file, null);
  const secondsOld = kept ? Math.round((Date.now() - kept.at) / 1000) : Infinity;
  return secondsOld < PAGE_TTL_SECONDS ? { ...kept.page, secondsOld } : null;
}

function keep(pages, options) {
  const files = pages.filter((p) => p.verdict === 'ok' && p.via !== 'tor').map((page) => [keptPath(page.url, options), page]).filter(([file]) => file);
  if (files.length === 0) return;
  ensurePrivateDir(CACHE_ROOT);
  ensurePrivateDir(PAGES_DIR);
  for (const [file, page] of files) saveJson(file, { at: Date.now(), page });
  // These can be private pages, so they go away on time even if hw never runs again.
  const sweep = `sleep ${PAGE_TTL_SECONDS + 5}; exec /usr/bin/find "$0" -type f -mmin +1 -delete`;
  spawn('/bin/sh', ['-c', sweep, PAGES_DIR], { detached: true, stdio: 'ignore' }).unref();
}

/** Start in the paired browser for signed-in sites and pages that needed it before. */
export function goesLive(url, learned = learnedRoutes()) {
  return onList(hostOf(url), LIVE_FIRST) || Boolean(learned[hostOf(url)] || learned[partOf(url)]);
}

/** Reads pages. A page read in the last minute is reused: agents often come back to one for its links. */
export async function read(asked, options = {}) {
  if (!asked.every(isFile)) requireNetwork();
  const started = Date.now();
  const pages = new Map(asked.map((url) => [url, recall(url, options)]));
  const missing = [...pages.keys()].filter((url) => !pages.get(url));
  if (missing.length > 0) {
    const found = await (options.raw ? readRaw(missing, options) : readWhole(missing, { ...options, links: true }).then((rows) => withCopies(rows, options)));
    keep(found, options);
    // Of several at once nobody can say how long each of them took, only for how long it was worked on.
    for (const page of found) pages.set(page.url, found.length > 1 ? page : { ...page, ms: Date.now() - started });
  }
  // Some sites only put their pictures in with JavaScript.
  const bare = options.images && !options.route ? asked.filter((url) => pages.get(url).via === 'http' && /html/.test(pages.get(url).type) && pages.get(url).images?.length === 0) : [];
  if (bare.length > 0) {
    const found = (await readNow(bare, { ...options, links: true, browser: true })).filter((page) => page.verdict === 'ok');
    keep(found, options);
    for (const page of found) pages.set(page.url, page);
  }
  const wanted = asked.map((url) => {
    const { links, images, ...page } = pages.get(url);
    return { ...page, ...((options.links || isIndex(page.final || url)) && links && { links: links.map((link) => ({ ...link, url: passedOn(link.url) })) }), ...(options.images && images && { images }) };
  });
  if (options.saveImages && wanted[0]?.verdict === 'ok') wanted[0] = await savePagePictures(wanted[0], options);
  if (!options.outline && !options.filter) return wanted;
  return wanted.map((page) => {
    const view = textView(page, options);
    // A short extract can hide a paywall notice, or make a long article look like a preview.
    if (view.selection) view.accessNotice = closedBy(page);
    return view;
  });
}

/** Only ask the archive about likely public pages. */
function isPublic(url) {
  const { protocol, username } = new URL(url);
  const host = hostOf(url);
  return /^https?:$/.test(protocol) && !username && !isOnionUrl(url) && !isPrivateHost(host) && !onList(host, [...LIVE_FIRST, ...ALWAYS_FRESH]) &&
    !LIKE_A_KEY.test(url.replace(/%[\da-f]{2}/gi, ' '));
}

/** Puts the Internet Archive's copy in place of a page whose site is down or refuses everybody, and names it for one that is gone. */
async function withCopies(pages, options) {
  const lost = options.route ? [] : pages.filter((page) => ['blocked', 'error', 'unreachable', 'missing'].includes(page.verdict) && isPublic(page.url));
  if (lost.length === 0) return pages;
  const gone = lost.filter((page) => page.verdict === 'missing').map((page) => page.url);
  const copies = await askPython({ op: 'copies', urls: lost.map((page) => page.url), gone, links: true, pages: options.pdfPages }).catch(() => []);
  return pages.map((page) => {
    const { copy, copied, slow, ...found } = copies.find((row) => row.url === page.url) || {};
    if (!copy) return page;
    if (found.verdict !== 'ok' || !found.text) return { ...page, copy, copied, slow };
    return { ...found, via: 'archive', copied, ms: page.ms + found.ms, note: `from ${copied}, because ${WHY[page.verdict]}${page.via !== 'file' && page.status ? ` (${page.status})` : ''}${page.via === 'live' ? ', in your Helium too' : ''}` };
  });
}

function together(...lists) {
  return [...new Set(lists.flatMap((list) => list || []))];
}

/** The lines of a text that its address points at, or some around it if that is only one. */
function linesAt(text, [first, last]) {
  const all = text.replace(/\n$/, '').split('\n');
  const [from, to] = [Math.max(1, last ? Math.min(first, last) : first - 20), Math.min(all.length, last ? Math.max(first, last) : first + 40)];
  if (from > all.length) return { text };
  return { text: all.slice(from - 1, to).map((line, i) => `${from + i}: ${line}`).join('\n'), note: `lines ${from} to ${to} of ${all.length}, without #L it gives all` };
}

/** A viewer URL can name a file elsewhere. Apply the same boundaries to raw and formatted reads. */
function fileToRead(url) {
  const target = fileBehind(url);
  if (!target || !URL.canParse(target.file)) return null;
  if (isOnionUrl(url) && hostOf(target.file) !== hostOf(url)) return null;
  if (!isFile(url) && (!/^https?:/i.test(target.file) || (!isPrivateHost(hostOf(url)) && isPrivateHost(hostOf(target.file))))) return null;
  return target;
}

/** What a site sends for an address, or for the file that a page there only shows, unless a certain route is asked for. */
async function readRaw(urls, options) {
  const behind = new Map(urls.map((url) => [url, (!options.route && fileToRead(url)?.file) || url]));
  const files = together([...behind].filter(([url, file]) => file !== url).map(([, file]) => file));
  const pages = [...behind.values()].filter((file) => !files.includes(file));
  const found = [...(files.length > 0 ? await readNow(files, { ...options, files: true }) : []), ...(pages.length > 0 ? await readNow(pages, options) : [])];
  return urls.map((url) => {
    const page = found.find((row) => row.url === behind.get(url));
    const onDrive = page.verdict === 'login' && standFor(page.url).address !== page.url;
    return { ...page, url, ...(onDrive && { error: 'Google Drive shows private files only in its own viewer: without --raw their text can be read, and --save-images <folder> saves their pages' }) };
  });
}

/**
 * Reads what an address is there for: the file, where a page only shows it or part of it, or else the page, together with the documents that it shows in
 * itself. An address may only lead to such a page, as short ones do.
 */
async function readWhole(urls, options) {
  const found = new Map();
  const behind = urls.map((url) => ({ url, ...fileToRead(url) })).filter(({ file }) => file);
  const files = behind.length === 0 ? [] : await readNow(together(behind.map(({ file }) => file)), { ...options, files: true });
  for (const { url, file, note, lines } of behind) {
    const { note: said, ...page } = files.find((row) => row.url === file);
    if (page.verdict !== 'unreadable' && (page.verdict !== 'ok' || /html/.test(page.type || ''))) continue;
    const part = lines && page.text ? linesAt(page.text, lines) : {};
    found.set(url, { ...page, ...part, url, final: url, file, note: together([said, note, part.note]).filter(Boolean).join(', ') || undefined });
  }
  const views = new Map(urls.filter((url) => !found.has(url)).map((url) => [url, readableUrl(url)]));
  const pages = views.size === 0 ? [] : await readNow(together([...views.values()]), options);
  for (const [url, view] of views) {
    const page = pages.find((row) => row.url === view);
    // A redirect from an onion site can lead to a file on the ordinary web. Keep its route.
    const [onward] = leadsOn(page) && !options.onward ? await readWhole([page.final], { ...options, onward: true, route: page.via === 'tor' ? 'tor' : options.route }) : [];
    found.set(url, { ...(onward || page), url });
  }
  for (const [url, page] of found) {
    // Do not fetch local documents on behalf of a remote page.
    const documents = (page.documents || []).filter((one) => isFile(url) || isPrivateHost(hostOf(url)) || !isPrivateHost(hostOf(one)));
    if (documents.length === 0 || !['ok', 'js'].includes(page.verdict) || page.via === 'tor' || options.within) continue;
    const shown = await readWhole(documents.slice(0, MOST_DOCUMENTS), { ...options, within: true, pdfPages: documents.length === 1 ? options.pdfPages : undefined });
    const read = shown.filter((one) => one.verdict === 'ok' && one.text);
    if (page.verdict === 'js' && read.length === 0) continue;
    found.set(url, {
      ...page,
      verdict: 'ok',
      text: [page.text.trim(), ...read.map((one) => `[a document shown on this page: ${one.title ? `${one.title}, ` : ''}${one.url}]\n${one.text.trim()}`)].filter(Boolean).join('\n\n'),
      shown: documents.map((one) => ({ url: one, read: read.some((other) => other.url === one), sight: read.filter((other) => other.url === one && other.bySight?.length > 0).map((other) => pagesNamed(other.bySight, other.pages))[0] })),
    });
  }
  return urls.map((url) => found.get(url));
}

/** Whether an address that has no file or view of its own only led to one that has. */
function leadsOn({ url, final }) {
  const better = (one) => Boolean(fileToRead(one)) || readableUrl(one) !== one;
  return Boolean(final) && final !== url && !isFile(final) && !isOnionUrl(final) && !better(url) && better(final);
}

/** What a page says that keeps part of it from guests, or that search engines are told so. */
function closedBy(page) {
  if (page.type && !/html/.test(page.type)) return '';
  if (!page.text || page.text.length > MOST_CLOSED) return '';
  const said = page.text.match(CLOSED)?.[0].trim().replace(/\s+/g, ' ');
  return said ? `it says "${said}", so parts of it may be missing` : page.paid ? 'its site says that it is not free, so this may be only its start' : '';
}

export async function findPictures(query, options = {}) {
  requireNetwork();
  const [pictures] = await askPython({ op: 'pictures', query, count: options.count || 10, site: options.site });
  rememberFind(pictures);
  return pictures;
}

/** Saves pictures as files, because an agent can only look at a picture it can open. */
export async function savePictures(pictures, folder, referer, options = {}) {
  fs.mkdirSync(folder, { recursive: true });
  const rows = await askPython({ op: 'save', pictures: pictures.map(({ url, copy }) => ({ url, copy })), folder, referer });
  const { overview } = rows.pop();
  await redrawn(rows, options);
  return { overview, pictures: pictures.map((picture, i) => ({ ...picture, ...rows[i], number: i + 1 })).filter((p) => !p.skip) };
}

/** Drawings with words are drawn once more in a browser. If that fails they stay as they are, without words. */
async function redrawn(rows, options) {
  const drawings = rows.filter((row) => row.drawing);
  if (drawings.length > 0 && options.route !== 'http') await headlessDrawings(drawings).catch(() => {});
  for (const row of drawings) delete row.drawing;
}

function moveInto(folder, name, file) {
  for (let n = 1; ; n += 1) {
    const target = path.join(folder, `${name}${n > 1 ? `-${n}` : ''}.png`);
    if (fs.existsSync(target)) continue;
    fs.copyFileSync(file, target);
    return target;
  }
}

/** Saves a page's pictures. Its charts, and pictures the site will not hand over, are photographed in a browser instead. */
async function savePagePictures(page, options) {
  // Nobody can know beforehand what an onion page's pictures are, so they are only listed, to be picked one by one.
  if (page.via === 'tor') return { ...page, onlyListed: true };
  const folder = options.saveImages;
  const why = (err) => String(err?.message || err).split('\n')[0].slice(0, 200);
  if (page.pages || page.format) {
    fs.mkdirSync(folder, { recursive: true });
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'hw-files-'));
    try {
      const url = page.file || page.final;
      const [fetched] = page.fetched ? await fetchInBrowser([url], { ...options, quick: Boolean(page.file), pictures: numbersIn(options.pdfPages) }, dir) : [];
      const images = await askPython({ op: page.format ? 'inside' : 'pages', url, folder, pages: options.pdfPages, fetched });
      const { overview, left } = images.pop();
      await redrawn(images, options);
      return { ...page, images, overview, pagesLeft: left };
    } catch (err) {
      return { ...page, saveError: why(err) };
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  }
  const all = page.images || [];
  const { pictures, overview } = await savePictures(all.slice(0, MOST_SAVED), folder, page.final, options);
  const result = { ...page, images: pictures, overview, picturesLeft: all.length - MOST_SAVED };
  const urls = pictures.filter((p) => p.error).map((p) => p.url);
  if ((urls.length === 0 && !page.charts) || page.via === 'file' || options.route === 'http') return result;
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'hw-pictures-'));
  try {
    const host = hostOf(page.final);
    const clean = options.anon || page.via === 'headless' || onList(host, SHOWS_VISITORS) || isPrivateHost(host);
    const photographFrom = !clean && (await liveConnected()) ? livePictures : headlessPictures;
    const { taken, left } = await photographFrom(page.final, { urls, charts: Boolean(page.charts) }, dir);
    result.chartPictures = [];
    for (const { url, chart, paths, ...photo } of taken) {
      if (!paths) continue;
      const file = `${paths[0]}.whole.png`;
      await stackPngs(paths, file);
      if (chart) result.chartPictures.push({ ...photo, path: moveInto(folder, `chart-${result.chartPictures.length + 1}`, file) });
      const picture = pictures.find((p) => p.url === url);
      if (picture) Object.assign(picture, { path: moveInto(folder, String(picture.number).padStart(2, '0'), file), error: undefined });
    }
    if (left > 0) result.chartsLeft = left;
  } catch (err) {
    result.saveError = why(err);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
  return result;
}

/** Turns "8" or "3-5,9" into numbers. */
function numbersIn(wanted) {
  return (wanted || '').split(',').filter(Boolean).flatMap((part) => {
    const [first, last = first] = part.split('-').map(Number);
    return Array.from({ length: Math.max(0, Math.min(last, first + 200) - first + 1) }, (_, n) => first + n);
  });
}

/** Fetch files from the paired browser or a clean one into `dir`. */
async function fetchInBrowser(urls, options, dir) {
  // What Drive's viewer has of a private file is not that file.
  const isIt = (row) => row.path && row.status < 400 && !(options.raw && standFor(row.url).address !== row.url);
  const came = (rows, via) => rows.filter(isIt).map((row) => ({ ...row, via }));
  const live = !options.anon && (await liveConnected());
  const found = live ? came(await liveFiles(urls, dir, options), 'live') : [];
  const left = options.route === 'live' ? [] : urls.filter((url) => !found.some((row) => row.url === url && !/html/.test(row.type)));
  const cleanly = left.length > 0 ? came(await headlessFiles(left, dir, options), 'headless') : [];
  return urls.flatMap((url) => [cleanly.find((row) => row.url === url && !/html/.test(row.type)) || found.find((row) => row.url === url) || cleanly.find((row) => row.url === url)].filter(Boolean));
}

/**
 * Match a new download to the tab's redirect chain using the source URL recorded by macOS.
 */
async function takeSaved(led, since, dir) {
  const folder = path.join(HOME, 'Downloads');
  const bare = (address) => address.split('#')[0];
  // One that is just being saved is renamed at the end, so it may be gone at any time.
  const added = () => fs.readdirSync(folder, { withFileTypes: true }).filter((one) => one.isFile()).map((one) => path.join(folder, one.name))
    .filter((file) => fs.statSync(file, { throwIfNoEntry: false })?.birthtimeMs >= since);
  const cameFrom = (file) => {
    try {
      const noted = execFileSync('/usr/bin/xattr', ['-px', 'com.apple.metadata:kMDItemWhereFroms', file], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] });
      return JSON.parse(execFileSync('/usr/bin/plutil', ['-convert', 'json', '-o', '-', '-'], { input: Buffer.from(noted.replace(/\s/g, ''), 'hex'), encoding: 'utf8' }))[0] || '';
    } catch {
      return '';
    }
  };
  try {
    // It may still be saving, and the note comes a moment after that.
    for (let n = 0, idle = 0; n < 240 && idle < 12; n += 1) {
      const files = added();
      const saved = files.find((file) => !file.endsWith('.crdownload') && led.map(bare).includes(bare(cameFrom(file))));
      idle = files.some((file) => file.endsWith('.crdownload')) ? 0 : idle + 1;
      if (saved) {
        const taken = path.join(dir, `saved-${Date.now()}`);
        fs.copyFileSync(saved, taken);
        // A user download from the same URL is indistinguishable. Keep the original.
        return { path: taken, status: 200, final: led.at(-1), type: '', about: `filename*=UTF-8''${encodeURIComponent(path.basename(saved))}` };
      }
      await new Promise((done) => { setTimeout(done, 250); });
    }
  } catch {
    // This may not be allowed to look there.
  }
  return null;
}

/** The quick version of a page if a browser showed nothing more, or little more, which then follows it. Otherwise the browser's, with whatever only the quick one had. */
function fuller(quick, full) {
  const { parts, added } = partsOnlyIn(full.text, `${quick.text}\n${quick.known || ''}`);
  if (added.length < 20) return quick;
  if (added.length < 250 || added.length < 0.06 * full.text.length) {
    return { ...quick, text: `${quick.text}\n\n[only shown once its JavaScript has run]\n${parts.join('\n\n')}` };
  }
  const hidden = linesOnlyIn(quick.text, full.text).join('\n');
  return hidden.length < 1000 ? full : { ...full, text: withHidden(full.text, hidden) };
}

/** Keep embedded text out of the comparison between the main page's two versions. */
function includeFrames(page) {
  if (!page.frames?.length || page.verdict !== 'ok') return;
  const blocks = [];
  const seen = new Set((page.links || []).map(({ url }) => url));
  page.frames = page.frames.map(({ text, title, url }) => {
    if (url && page.links && !seen.has(url)) {
      page.links.push({ text: title, url });
      page.linkCount = page.links.length;
      seen.add(url);
    }
    if (text) blocks.push(`[embedded page${title ? `: ${title}` : ''}]\n${text}`);
    return { title, read: Boolean(text) };
  });
  page.text = [page.text, ...new Set(blocks)].filter(Boolean).join('\n\n');
}

/**
 * Reads pages by the cheapest route that works: a plain request, then the paired
 * Helium when a site blocks that, needs JavaScript or wants a login. `anon` swaps that second
 * step for a clean headless Helium. Tor is used only for .onion addresses or when asked for,
 * and never carries the user's session. `raw` returns the body as sent, or the page's HTML after its
 * JavaScript ran when a browser fetched it.
 */
async function readNow(urls, options) {
  // For files that only come in a browser.
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'hw-files-'));
  try {
    return await readWith(dir, urls, options);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
}

async function readWith(dir, urls, options) {
  const results = new Map();
  const learned = learnedRoutes();
  const queue = { tor: [], live: [], clean: [], http: [], files: [] };
  const isDocument = (url) => options.files || namesFile(url);
  for (const url of urls) {
    const host = hostOf(url);
    if (isOnionUrl(url) && options.route && options.route !== 'tor') throw new Error('.onion pages only load over tor, never through your own browser session.');
    if (isFile(url)) queue.http.push(url);
    else if (isOnionUrl(url) || options.route === 'tor') queue.tor.push(url);
    else if (options.route === 'live' && isDocument(url)) queue.files.push(url);
    else if (options.route) queue[options.route].push(url);
    else if (options.browser) queue[onList(host, [...SHOWS_VISITORS, ...ALWAYS_FRESH]) || isPrivateHost(host) ? 'clean' : 'live'].push(url);
    else if (!options.raw && !isDocument(url) && !isPlainView(url) && goesLive(url, learned)) queue.live.push(url);
    else queue.http.push(url);
  }

  const local = urls.filter((url) => isPrivateHost(hostOf(url)));
  const base = { op: 'read', links: options.links, raw: options.raw, save: options.save, pages: options.pdfPages, local };
  const viaPython = async (list, via, tor) => {
    if (list.length === 0) return;
    for (const r of await askPython({ ...base, urls: list, tor })) results.set(r.url, { ...r, via: isFile(r.url) ? 'file' : via });
  };
  /** The same rows, but with the text of the files among them. */
  const withTexts = async (rows, tor) => {
    // A browser shows a feed the way it was sent.
    for (const [n, row] of options.raw ? [] : rows.entries()) {
      if (row.path || !/^\s*<(?:\?xml|rss|feed|rdf:RDF|urlset|sitemapindex)\b/i.test(row.text || '')) continue;
      const file = path.join(dir, `feed-${n}-${Date.now()}`);
      fs.writeFileSync(file, row.text);
      rows[n] = { ...row, path: file, type: 'application/xml', about: '', status: row.status || 200 };
    }
    const bodies = Object.fromEntries(rows.filter((row) => row.path).map((row) => [row.url, row]));
    const read = Object.keys(bodies).length === 0 ? [] : await askPython({ ...base, urls: Object.keys(bodies), bodies, tor });
    return rows.map((row) => {
      const file = row.path && read.find((one) => one.url === row.url);
      return file ? { ...file, via: row.via, ms: file.ms + row.ms, fetched: true } : row;
    });
  };
  const viaTor = async () => {
    if (queue.tor.length === 0) return;
    const tor = await torRequest();
    if (!options.js) return viaPython(queue.tor, 'tor', tor);
    for (const url of queue.tor) results.set(url, (await withTexts([await headlessRead(url, { ...options, dir, tor: true })], tor))[0]);
  };
  /** Of what was fetched from inside its site, the files. */
  const asFiles = (rows, via) => rows.filter((r) => r.path && r.status < 400 && !/html/.test(r.type)).map((r) => ({ ...r, via }));
  const isSaved = (r) => /ERR_ABORTED|download is starting/i.test(r.error || '');
  const viaBrowser = async (live, clean) => {
    if (live.length === 0 && clean.length === 0) return;
    const connected = !options.anon && live.length > 0 && (await liveConnected());
    if (!connected && options.route === 'live') throw new Error('Your Helium is not connected to browse. Open it and try again.');
    const cleanly = async (list) => {
      const shown = options.raw ? [] : list.filter((url) => SHOWN_BY_OTHERS.test(url.split(/[?#]/)[0]));
      const found = shown.length === 0 ? [] : (await askPython({ ...base, urls: shown, shown: true })).filter((r) => r.verdict === 'ok')
        .map(({ cut, ...r }) => ({ ...r, via: 'http', note: `only what the site lets others show, ${cut ? 'the start of a long post' : 'without comments'}` }));
      const waiting = list.filter((url) => !found.some((r) => r.url === url));
      const one = async () => {
        while (waiting.length > 0) {
          const page = await headlessRead(waiting.shift(), { ...options, dir });
          const [file] = isSaved(page) ? asFiles(await headlessFiles([page.url], dir, { quick: true }), 'headless') : [];
          found.push(file || page);
        }
      };
      await Promise.all([one(), one(), one(), one()]);
      return found;
    };
    const session = async () => {
      if (!connected) return [];
      const started = Date.now();
      // Fetch likely attachments inside their site first to avoid browser downloads.
      const unsure = live.filter(mayBeFile);
      const files = unsure.length > 0 ? asFiles(await liveFiles(unsure, dir, { unsure: true }), 'live') : [];
      const pages = live.filter((url) => !files.some((r) => r.url === url));
      const seen = pages.length > 0 ? await liveRead(pages, { ...options, dir }) : [];
      for (const [n, { led, ...r }] of seen.entries()) {
        const file = led?.length > 0 && (await takeSaved(led, started, dir));
        seen[n] = file ? { ...file, url: r.url, via: 'live', ms: r.ms } : r;
      }
      // A site that is overloaded for a moment, and was not before, can be fine the next time.
      const broken = seen.filter((r) => r.verdict === 'error' && results.get(r.url)?.verdict !== 'error');
      for (const r of broken.length ? await liveRead(broken.map((r) => r.url), { ...options, dir }) : []) {
        if (r.verdict === 'ok') seen[seen.findIndex((other) => other.url === r.url)] = r;
      }
      // His Helium can fail where a clean one does not: covered by another extension's popup, or asked for a human check.
      const failed = seen.filter((r) => !options.route && (r.verdict === 'blocked' || (r.verdict === 'unreachable' && !/net::ERR_/.test(r.error || ''))));
      const worked = new Map((await cleanly(failed.map((r) => r.url))).filter((r) => r.verdict === 'ok').map((r) => [r.url, r]));
      return [...files, ...seen.map((r) => (worked.has(r.url) ? { ...worked.get(r.url), ms: r.ms + worked.get(r.url).ms } : r))];
    };
    const rows = await withTexts((await Promise.all([session(), cleanly(connected ? clean : [...live, ...clean])])).flat());
    for (const { documents, ...r } of rows) {
      const before = results.get(r.url);
      r.ms += before?.ms || 0;
      if (before) Object.assign(before, { documents: together(before.documents, documents), ms: r.ms });
      if (before && r.verdict === 'ok') {
        if (r.frames?.length) before.frames = r.frames;
        if (r.partialTables?.length) before.partialTables = r.partialTables;
      }
      if (r.verdict !== 'ok' && before?.text && ['js', 'ok'].includes(before.verdict)) {
        results.set(r.url, { ...before, verdict: 'ok', note: `without what its JavaScript adds, because in a browser ${inWords(r.error) || WHY[r.verdict]}` });
        continue;
      }
      if (before?.verdict === 'ok' && fuller(before, r) === before) {
        learned[completeWithout(before)] = Date.now();
        saveJson(ROUTES_PATH, learned);
        continue;
      }
      const host = hostOf(r.url);
      const isLive = r.via === 'live';
      const visible = !options.anon && onList(host, SHOWS_VISITORS);
      const why = visible ? 'signed out: this site shows people who viewed them, --live to use your session'
        : isFile(r.url) ? 'after its JavaScript ran'
        : clean.includes(r.url) ? 'signed out'
        : connected ? 'signed out: your Helium could not open it' : 'signed out: your Helium is not connected';
      results.set(r.url, { ...(before?.verdict === 'ok' ? fuller(before, r) : r), documents: together(before?.documents, documents), paid: before?.paid || r.paid, ms: r.ms, note: [r.note, !isLive && !options.anon && why].filter(Boolean).join(', ') || undefined });
      // Some refuse only for a while, because they were asked too often or are down.
      if (isLive && r.verdict === 'ok' && (before?.verdict === 'js' || (before?.verdict === 'blocked' && ![429, 503].includes(before.status)))) {
        learned[before.verdict === 'js' ? partOf(r.url) : host] = Date.now();
        saveJson(ROUTES_PATH, learned);
      }
      // Some leave a program waiting until it gives up, but it can also have been the network, so this is only for a day.
      if (isLive && r.verdict === 'ok' && before?.verdict === 'unreachable') {
        learned[host] = Date.now() - ROUTE_TTL_MS + DAY_MS;
        saveJson(ROUTES_PATH, learned);
      }
    }
  };

  /** Files that only come in a browser, and what turns out to be a page. */
  const viaFiles = async (list) => {
    if (list.length === 0) return [];
    if (options.route === 'live' && !(await liveConnected())) throw new Error('Your Helium is not connected to browse. Open it and try again.');
    for (const url of list) if (!results.has(url)) results.set(url, { url, via: 'live', verdict: 'blocked', ms: 0 });
    const rows = await fetchInBrowser(list, { ...options, quick: options.files }, dir);
    for (const r of await withTexts(rows.filter((row) => !/html/.test(row.type)))) results.set(r.url, { ...r, ms: r.ms + results.get(r.url).ms });
    return rows.filter((row) => /html/.test(row.type)).map((row) => row.url);
  };

  const [,,, opened] = await Promise.all([viaPython(queue.http, 'http'), viaTor(), viaBrowser(queue.live, queue.clean), viaFiles(queue.files)]);
  const retry = { live: options.files ? [] : opened, clean: [] };
  const refused = [];
  for (const url of options.route ? [] : queue.http) {
    const r = results.get(url);
    const host = hostOf(url);
    const local = isFile(url) || isPrivateHost(host);
    if (leadsOn(r) && !options.onward && !options.files) continue;
    if (r.verdict === 'ok' && !options.files && closedBy(r)) r.waiting = together(r.waiting, ['closed']);
    const hidden = r.verdict === 'missing' && onList(host, HIDES_PRIVATE_PAGES);
    const unfinished = r.verdict === 'ok' && r.waiting?.length > 0 && (r.waiting.includes('folded') || !learned[completeWithout(r)]) && !isPlainView(url);
    // Google Groups folds previously opened replies.
    const folds = r.waiting?.includes('thread');
    if (!(NEEDS_BROWSER.has(r.verdict) || hidden || unfinished) || (local && r.verdict === 'unreachable')) continue;
    if (isDocument(url)) {
      if (!local && r.verdict !== 'ok') refused.push(url);
    } else {
      retry[local || folds || onList(host, SHOWS_VISITORS) || (unfinished && onList(host, ALWAYS_FRESH)) ? 'clean' : 'live'].push(url);
    }
  }
  const pages = await viaFiles(refused);
  await viaBrowser(options.files ? [] : [...retry.live, ...pages], retry.clean);
  return urls.map((url) => {
    const { waiting, known, ...page } = results.get(url);
    if (!options.raw) includeFrames(page);
    if (!options.raw && page.verdict === 'ok' && page.text) {
      const host = hostOf(page.final || url);
      const left = host === 'github.com' ? page.text.match(/^(?:#+ )?(\d[\d,]* (?:remaining|hidden) items?)(?=\s+Load more)|^(Show [\d,]+ previous repl(?:y|ies))$/mi)
        : onList(host, ['reddit.com']) && page.text.match(/^ *- \[([\d,.]+[KM]? more repl(?:y|ies))\]$/mi);
      if (left) page.threadNotice = `this thread is incomplete: the page still says "${left[1] || left[2]}"`;
    }
    const unchecked = (options.route === 'http' || page.via === 'tor') && waiting?.some((sign) => sign !== 'short');
    return unchecked && page.verdict === 'ok' ? { ...page, note: `may lack parts that need JavaScript${page.via === 'tor' ? ', --js runs it' : ''}` } : page;
  });
}

export async function find(query, options = {}) {
  requireNetwork();
  const { onion, anon, site, since, count = 10 } = options;
  const tor = onion ? await torRequest() : undefined;
  const own = onion || anon ? null : ownSearch({ query, site, since });
  const [[found], theirs] = await Promise.all([askPython({ op: 'search', query, count, site, since, tor }), own && askSite(own, count)]);
  if (theirs) {
    found.engines.push(theirs.engine);
    found.results = mingled(found.results, theirs.rows).slice(0, count);
  }
  const turnedAway = () => found.results.length === 0 && found.engines.every((e) => e.error);
  // The browser can sometimes return results when the search endpoints are busy.
  if (turnedAway() && !onion && !anon && (await liveConnected())) {
    const started = Date.now();
    const answer = await liveSearch({ query, site, since }).catch((err) => ({ error: inWords(err.message.split('\n')[0]) }));
    found.engines.push({ name: 'duckduckgo in your Helium', hits: answer.length || 0, error: answer.error || null, ms: Date.now() - started });
    if (!answer.error) found.results = answer.slice(0, count);
  }
  if (turnedAway()) {
    throw new Error(`Search failed: ${found.engines.map((e) => `${e.name}: ${e.error}`).join(', ')}`);
  }
  rememberFind(found.results);
  if (options.read) {
    const { outline, filter, fresh } = options;
    const urls = found.results.slice(0, options.read).map((r) => r.url);
    found.pages = await read(urls, { anon, route: onion ? 'tor' : undefined, outline, filter, fresh });
  }
  return { ...found, since };
}

async function askSite(own, count) {
  const started = Date.now();
  const engine = { name: `${own.name} itself`, hits: 0, error: null, ms: 0 };
  let rows = [];
  try {
    if (!(await liveConnected())) throw new Error('your Helium is not connected');
    rows = await liveSiteSearch(own, count);
  } catch (err) {
    engine.error = inWords(err.message.split('\n')[0]);
  }
  return { rows, engine: { ...engine, hits: rows.length, ms: Date.now() - started } };
}

/** Puts two lists of hits together, the first ones of both first, and before them what is in both. */
function mingled(...lists) {
  const hits = new Map();
  for (const list of lists) {
    for (const [rank, row] of list.entries()) {
      const name = row.url.match(/\/(?:comments|status)\/(\w+)/)?.[1] || row.url;
      const { score, ...before } = hits.get(name) || { score: 0, from: [], snippet: '' };
      // Some know a post only as "Post".
      const longer = (one = '', other = '') => (other.length > one.length ? other : one);
      hits.set(name, { ...row, ...before, title: longer(before.title, row.title), date: row.date || before.date, snippet: longer(before.snippet, row.snippet), from: [...before.from, ...row.from], score: score + 1 / (60 + rank) });
    }
  }
  return [...hits.values()].sort((a, b) => b.score - a.score).map(({ score, ...row }) => row);
}

const WHY = {
  blocked: 'the site refused this visit or wants a human check',
  login: 'needs a login your Helium does not have',
  js: 'the page stayed empty',
  missing: 'page not found',
  unreachable: 'could not connect',
  unreadable: 'this file could not be read',
  binary: 'a picture or other file, not text; --raw --out <file> saves it so it can be opened',
  error: 'the site returned an error',
};
const VIA = { http: 'plain request', live: 'your Helium', headless: 'clean headless Helium', tor: 'tor', file: 'a file on this Mac', archive: 'a copy in the Internet Archive' };

/** What a browser says went wrong, without the name it has for that. */
function inWords(error) {
  const code = error?.match(/net::ERR_(\w+)/)?.[1];
  if (!code) return error;
  if (code === 'NAME_NOT_RESOLVED') return 'there is no site at this address';
  if (code === 'HTTP_RESPONSE_CODE_FAILURE') return 'it sent no page';
  const words = code.toLowerCase().replaceAll('_', ' ');
  return words.startsWith('cert ') ? `its certificate is not valid: ${words.slice(5)}` : words;
}

/** Al_Alam_Palace.jpg says something; 8f3ac01b.jpg does not. */
function nameInUrl(url) {
  const file = decodeURIComponent(new URL(url).pathname.split('/').pop().replace(/%(?![0-9a-f]{2})/gi, '%25'));
  const words = file.replace(/\.\w{2,5}$/, '').replace(/^\d+px-/, '').split(/[-_.+\s]+/).filter((word) => /^\p{L}{3,}$/u.test(word));
  return words.length > 1 ? words.join(' ').slice(0, 100) : '';
}

/** Where saved files are: the folder once, then only names. */
function savedIn(files, overview) {
  const glance = overview?.length ? `, all at a glance in ${listed(overview.map((file) => path.basename(file)))}` : '';
  return ` saved in ${path.dirname(files[0])}${glance}`;
}

function pictureLine(p) {
  if (p.path) return `${path.basename(p.path)}: ${p.text || p.title || (p.url && nameInUrl(p.url)) || 'no description'}${p.width ? ` (${p.width}x${p.height})` : ''}`;
  const where = p.error ? `${p.url} (not saved: ${p.error})` : p.url;
  return `${p.text || p.title || (p.url && nameInUrl(p.url)) || 'no description'}${p.width ? ` (${p.width}x${p.height})` : ''}: ${where}`;
}

/** A list gets the same allowance as the text, so a small --max means a small answer. */
function listSection(name, lines, total, max) {
  let size = 0;
  const shown = lines.filter((line) => max === 0 || (size += line.length + 3) <= max);
  const count = Math.max(total || 0, lines.length);
  return `\n\n${name}${count > shown.length ? ` (${shown.length} of ${count}; --max sets how many)` : ''}:\n${shown.map((line) => `- ${line}`).join('\n')}`;
}

/** Pages by their numbers, the way --pages takes them, or all of them. */
function pagesNamed(numbers, count) {
  if (numbers.length === count) return count > 1 ? `all ${count} pages` : 'this page';
  const runs = [];
  for (const n of numbers) {
    if (runs.at(-1)?.[1] === n - 1) runs.at(-1)[1] = n;
    else runs.push([n, n]);
  }
  const [shown, more] = [runs.slice(0, 20), runs.slice(20).reduce((sum, [first, last]) => sum + last - first + 1, 0)];
  return `page${numbers.length > 1 ? 's' : ''} ${shown.map(([first, last]) => (first === last ? first : `${first}-${last}`)).join(',')}${more ? ` and ${more} more` : ''}`;
}

function listed(words) {
  return words.length > 1 ? `${words.slice(0, -1).join(', ')} and ${words.at(-1)}` : words[0];
}

/** Says what the text leaves out, so nothing on a page goes missing without a word. */
function leftOut(r, max) {
  const some = (n, what) => `${n} ${what}${n === 1 ? '' : 's'}`;
  if (r.type?.startsWith('image/')) {
    const about = !r.text ? 'a picture without words' : r.type.includes('svg') ? 'a drawing with the words above in it' : 'a picture; the words above were read by sight';
    return r.overview ? '' : `\n[${about}${r.via === 'file' ? '' : '. --save-images <folder> saves it to look at'}]`;
  }
  const links = !r.links && r.linkCount > 0;
  const images = !r.images && r.imageCount > 0;
  const charts = r.charts && !r.chartPictures && !r.saveError;
  const what = [links && some(r.linkCount, 'link'), images && some(r.imageCount, 'picture'), charts && 'charts'].filter(Boolean);
  const how = [links && '--links lists the links', images && '--images lists the pictures', !r.overview && !r.onlyListed && r.via !== 'tor' && (images || r.images?.length > 0 || charts) && `--save-images <folder> saves ${r.format ? 'the pictures' : 'pictures and charts'} to look at`].filter(Boolean);
  const part = PARTS[r.format] || 'page';
  const unread = r.frames?.filter((frame) => !frame.read).length;
  return [
    r.copy && inArchive(r),
    how.length > 0 && `${what.length > 0 ? `not shown here: ${listed(what)}; ` : ''}${listed(how)}`,
    r.picturesLeft > 0 && `${some(r.picturesLeft, 'more picture')} not saved; --images lists them all`,
    r.chartsLeft && `${some(r.chartsLeft, 'more chart')} not saved; \`hw shot <url> <file.png> --selector <css>\` takes one`,
    r.saveError && `not all pictures could be saved: ${r.saveError}`,
    r.onlyListed && 'pictures on onion pages are listed, not saved; `hw read <picture address> --tor --raw --out <file>` saves one you pick',
    r.images?.length === 0 && !r.chartPictures?.length && !r.saveError && (r.format ? 'it has no pictures larger than icons' : `no pictures${r.overview ? ' or charts' : ''} found on this page`),
    r.stillLoading && 'the page never finished loading, so this may not be all of it',
    r.threadNotice,
    unread && `${some(unread, 'embedded page')} left out; ${r.links ? 'see the links above' : '--links lists the addresses'}${r.via === 'http' ? ', --live can read frames from the same site' : ''}`,
    ...(r.partialTables || []).map(({ label, shown, total }) => `${label || 'table'}: only ${shown} of ${total} rows present; the page may load others as you scroll`),
    r.missingChars > 0 && `${r.missingChars} characters at the end could not be read from the browser`,
    r.verdict === 'ok' && (r.accessNotice ?? closedBy(r)),
    r.format === 'view' && 'it is private, so this is what the viewer of Google Drive gets of it: words that only stand in pictures are missing',
    ...(r.shown || []).map(({ url, read, sight }) => (read
      ? `the text of a document that it shows is included${sight ? `, ${sight} of it read by sight, so check names and numbers` : ''}; \`hw read ${url} --save-images <folder>\` saves its pages to look at`
      : `it shows a document that is not included here: ${url}`)),
    !r.shown && r.via === 'tor' && r.documents?.length > 0 && `it shows ${some(r.documents.length, 'document')} that ${r.documents.length > 1 ? 'are' : 'is'} not included here: ${r.documents.join(' ')}`,
    r.comments && r.via === 'http' && 'comments, if it has any, load only in a browser: --live may show them',
    r.pages && !r.overview && !r.saveError && `figures and layout are not in this text: --save-images <folder> saves the ${some(r.pages, 'page')} as pictures${r.pages > 1 ? ', or with --pages 3 or 3-5 only those, larger' : ''}`,
    r.pagesLeft > 0 && `${some(r.pagesLeft, 'more page')} not saved; --pages picks others`,
    (r.pages || r.format) && !r.text && !r.selection && `no words were found in this ${r.format ? 'file' : 'PDF'}, not even by sight`,
    r.count > 1 && r.text.length > max && max > 0 && `it has ${some(r.count, part)}: --pages 3 or 3-5 reads only those`,
    r.picturesRead && `${some(r.picturesRead, 'picture')} in it ${r.picturesRead > 1 ? 'were' : 'was'} read by sight, so check names and numbers`,
    r.unseenPictures && `${some(r.unseenPictures, 'more picture')} in it may have words that are missing here`,
    r.bySight?.length > 0 && `${pagesNamed(r.bySight, r.pages)} read by sight, at least in part, so check names and numbers`,
    r.unseen?.length > 0 && `${pagesNamed(r.unseen, r.pages)} may show words that are missing or wrong here; --pages picks which to read`,
  ].filter(Boolean).map((note) => `\n[${note}]`).join('');
}

function reasonFor(r) {
  const isLocal = r.via === 'file';
  if (r.via === 'tor' && r.verdict === 'js') return 'needs JavaScript, which is off over tor; add --js to allow it';
  if (/^the (site did not answer|site sent next to nothing|page got stuck)/.test(r.error || '')) return 'no answer';
  if (isLocal && r.verdict === 'binary') return 'this file has no text in it';
  if (isLocal && r.verdict === 'unreachable') return WHY.unreadable;
  // Only the paired session can confirm the user's login state.
  if (r.verdict === 'login' && r.via !== 'live') return 'needs a login';
  return WHY[r.verdict] || r.verdict;
}

function inArchive({ copy, copied, slow }) {
  return `the Internet Archive has a copy from ${copied}${slow ? ` (${slow})` : ''}: \`hw read ${copy}\``;
}

/** What went wrong with a page, and what it says itself: many tell there for whom they are, or until when they are closed. */
function failure(r, where) {
  const detail = [r.via !== 'file' && r.status, r.type, r.bytes && `${r.bytes} bytes`, inWords(r.error)].filter(Boolean).join(', ');
  const said = r.verdict === 'login' ? '' : (r.text || '').trim().replace(/\s+/g, ' ');
  return `FAILED ${where}\n${reasonFor(r)}${detail ? ` (${detail})` : ''}${said ? `\nIt says: ${said.length > 300 ? `${said.slice(0, 300)}...` : said}` : ''}${r.copy ? `\n[${inArchive(r)}]` : ''}`;
}

/** The failures among pages, in one line each. */
export function failures(pages) {
  return pages.filter((r) => r.verdict !== 'ok').map((r) => failure({ ...r, text: '', copy: null }, r.url).replace('\n', ': '));
}

/** A page as an agent gets it, or with words that stand `instead` of its text. */
export function formatPage(r, max, instead) {
  const note = r.note || (r.verdict === 'missing' && r.text ? WHY.missing : '');
  const when = r.secondsOld === undefined ? `${(r.ms / 1000).toFixed(1)}s` : `read ${r.secondsOld}s ago, --fresh reads it again`;
  // Of a login page only the address that led to it is of use.
  const where = `${(r.verdict !== 'login' && r.final) || r.url}  (${VIA[r.via]}, ${when}${note ? `, ${note}` : ''})`;
  if (r.verdict !== 'ok' && !(r.verdict === 'missing' && r.text)) return failure(r, where);
  let text = instead || r.text.trim();
  if (!instead && max > 0 && text.length > max) {
    const end = /[\uD800-\uDBFF]/.test(text[max - 1]) ? max + 1 : max;
    if (end < text.length) text = `${text.slice(0, end)}\n\n[cut at ${end} of ${text.length} characters; --max 0 for everything, --out <file> to save it]`;
  }
  const links = r.links?.length ? listSection('Links', r.links.map((l) => (l.text ? `${l.text}: ${l.url}` : l.url)), r.linkCount, max) : '';
  const saved = (r.images || []).filter((p) => p.path).map((p) => p.path);
  const images = r.images?.length ? listSection(`Pictures${saved.length > 0 ? savedIn(saved, r.overview) : ''}`, r.images.map(pictureLine), r.overview ? 0 : r.imageCount, r.overview ? 0 : max) : '';
  const charts = r.chartPictures?.length ? listSection(`Charts${savedIn(r.chartPictures.map((p) => p.path))}`, r.chartPictures.map(pictureLine), 0, 0) : '';
  const missing = leftOut(r, instead ? 0 : max);
  return `${r.title ? `# ${r.title}\n` : ''}${where}\n\n${text}${links}${images}${charts}${missing && `\n${missing}`}`;
}

export function formatPictures({ pictures, overview }) {
  const lines = pictures.map((p, i) => `${p.number || i + 1}. ${pictureLine(p)}\n   on ${p.page}`);
  const saved = pictures.filter((p) => p.path).map((p) => p.path);
  return `${saved.length > 0 ? `Pictures${savedIn(saved, overview)}:\n` : ''}${lines.join('\n') || 'No pictures found.'}`;
}

export function formatFind(found, max) {
  const tty = process.stdout.isTTY && !process.env.NO_COLOR;
  const paint = (code, text) => (tty ? `\x1b[${code}m${text}\x1b[0m` : text);
  const rows = found.results.map((r, i) => {
    const snippet = r.snippet.length > 320 ? `${r.snippet.slice(0, 320)}...` : r.snippet;
    return `${i + 1}. ${paint(1, r.title)}${r.date ? `  (${r.date})` : ''}\n   ${paint(36, r.url)}${snippet ? `\n   ${snippet}` : ''}`;
  });
  const engines = found.engines.map((e) => `${e.name} ${e.error || `${(e.ms / 1000).toFixed(1)}s`}`).join(', ');
  const undated = found.since ? found.results.filter((r) => !r.date).length : 0;
  const pages = (found.pages || []).map((p) => `\n\n${formatPage(p, max)}`).join('');
  const next = tty && rows.length > 0 && !pages ? '\n`hw read 1` reads one here, `hw open 1` opens it in Helium.' : '';
  return `${rows.join('\n') || 'No results.'}\n\n[${engines}]${undated ? `\n[${undated} without a date may be older than you asked for]` : ''}${next}${pages}`;
}
