// `takeFile` is also sent as source text into browse's sandbox, so it may not use anything from outside its own body.

/** Whether a browser shows such a file instead of saving it. */
export function opensHere(url) {
  return /\.pdf$/i.test(new URL(url).pathname);
}

/** Where to stand to fetch a file: a small address of its own site. Pages of Drive's file server may fetch nothing, so for those it is Drive itself. */
export function standFor(url) {
  const { hostname, searchParams } = new URL(url);
  if (hostname !== 'drive.usercontent.google.com') return { home: new URL('/robots.txt', url).href, address: url };
  const key = searchParams.get('resourcekey');
  return { home: 'https://drive.google.com/robots.txt', address: `https://drive.google.com/file/d/${searchParams.get('id')}/view${key ? `?resourcekey=${key}` : ''}` };
}

/**
 * Fetches a file from inside a page of its own site, so that it comes with what the site asks for: a login, or a check that was passed. To open the file
 * instead would show only part of it, or put it into Downloads. If it does not come at first, `visit` opens the site's front page, where checks and
 * logins run their course. `write` keeps the file's pieces, which are in base64. Drive keeps private files from scripts, but not what its own viewer
 * gets of them: the text of all pages with its places, and each page as a picture. Those are taken of pages without text, or of those in `pictures`,
 * which are all if it is empty. `open` opens the file itself, if a browser would show it: some sites only lead there to where it is. It says what the page
 * shows then. With `shown` the page is at the file already. If it is `unsure` that there is one, a page that is not just a small one before it will do.
 */
export async function takeFile(page, url, { visit, open, write, pictures, shown, unsure, most = 300000000 }) {
  const begin = ({ address, limit, chosen, cache }) => {
    const file = { size: 0 };
    window.__hwFile = file;
    const ask = async (from) => {
      const r = await fetch(from, { credentials: 'same-origin' });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r;
    };
    const facts = async (from) => JSON.parse((await (await ask(from)).text()).replace(/^[^{]*/, ''));
    const viewed = async () => {
      const html = await (await ask(address)).text();
      const found = html.match(/https:\/\/drive\.google\.com(\/viewer\/upload\?ds[^"]+)/)?.[1];
      if (!found) throw new Error('Drive has no view of it');
      const parts = await facts(JSON.parse(`"${found}"`));
      for (let n = 0; n < 40 && (await facts(`/viewer/${parts.status}`)).status !== 200; n += 1) await new Promise((done) => setTimeout(done, 500));
      const { pages, maxPageWidth } = await facts(`/viewer/${parts.meta}`);
      const text = await (await ask(`/viewer/${parts.press}`)).text();
      const bare = text.split('<page ').slice(1).map((one) => one.replace(/<[^>]*>/g, '').trim().length < 20);
      const wanted = Array.from({ length: pages }, (_, n) => n).filter((n) => (chosen ? chosen.length === 0 || chosen.includes(n + 1) : bare[n] !== false)).slice(0, 60);
      const seen = {};
      const worker = async () => {
        while (wanted.length) {
          const n = wanted.shift();
          const picture = new Uint8Array(await (await ask(`/viewer/${parts.img}&page=${n}&skiphighlight=true&webp=true&w=${Math.min(2400, maxPageWidth || 2400)}`)).arrayBuffer());
          let letters = '';
          for (let at = 0; at < picture.length; at += 8192) letters += String.fromCharCode(...picture.subarray(at, at + 8192));
          seen[n + 1] = btoa(letters);
          file.size += picture.length;
        }
      };
      await Promise.all([worker(), worker(), worker(), worker()]);
      const name = html.match(/<title>(.*?)(?: - Google Drive)?<\/title>/s)?.[1];
      file.whole = new Blob([JSON.stringify({ driveView: 1, name, pages, text, pictures: seen })]);
      Object.assign(file, { status: 200, final: address, type: 'application/json', about: '', size: file.whole.size, done: true });
    };
    const load = async () => {
      const at = new URL(address);
      // Some sites answer with and without the www.
      if (at.hostname.replace(/^www\./, '') === location.hostname.replace(/^www\./, '')) [at.protocol, at.host] = [location.protocol, location.host];
      if (at.origin !== location.origin) throw new Error(`the site leads to ${location.host}`);
      if (at.hostname === 'drive.google.com') return viewed();
      // Some sites give a script something else than what they show, unless it asks as for a page.
      const headers = { accept: 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8' };
      const r = await fetch(at.href, { credentials: 'same-origin', headers, cache, ...(cache === 'only-if-cached' && { mode: 'same-origin' }) });
      Object.assign(file, { status: r.status, final: r.url, type: r.headers.get('content-type') || '', about: r.headers.get('content-disposition') || '' });
      const pieces = [];
      const reader = r.body.getReader();
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        pieces.push(value);
        file.size += value.length;
        if (file.size > limit) throw new Error(`it is larger than ${limit / 1000000} MB`);
      }
      file.whole = new Blob(pieces);
      file.done = true;
    };
    load().catch((err) => { file.error = String(err?.message || err); });
  };
  const piece = async ({ from, size }) => {
    const bytes = new Uint8Array(await window.__hwFile.whole.slice(from, from + size).arrayBuffer());
    let text = '';
    for (let at = 0; at < bytes.length; at += 8192) text += String.fromCharCode(...bytes.subarray(at, at + 8192));
    return btoa(text);
  };
  // A browser keeps refusals too, and would later give one in place of the file that a tab shows. So only what a tab shows is taken from what it keeps.
  const fetched = async (from, cache = 'no-store') => {
    await page.evaluate(begin, { address: from, limit: most, chosen: pictures, cache });
    let size = -1;
    let since = Date.now();
    for (;;) {
      const now = await page.evaluate(() => {
        if (!window.__hwFile) return null;
        const { whole, ...about } = window.__hwFile;
        return about;
      });
      if (!now) throw new Error('the page navigated elsewhere');
      if (now.done || now.error) return now;
      if (now.size !== size) [size, since] = [now.size, Date.now()];
      if (Date.now() - since > 20000) return { ...now, error: 'the site sent next to nothing for 20 s' };
      await page.waitForTimeout(100);
    }
  };
  const isRight = (got) => got.done && got.status < 400 && !/html/.test(got.type);
  const held = async (from) => {
    const kept = await fetched(from, 'only-if-cached');
    return isRight(kept) ? kept : fetched(from);
  };
  let got = await (shown ? held(url) : fetched(url));
  const isPage = unsure && got.done && got.status < 400 && got.size > 5000;
  if (visit && !isRight(got) && !isPage && !/Failed to fetch/.test(got.error)) {
    await visit();
    const again = await fetched(url);
    if (again.done || !got.done) got = again;
  }
  if (open && !isRight(got)) {
    const now = await open();
    if (now.file) got = await held(now.final);
  }
  if (!got.done) return got;
  // browse returns at most 100k characters at once.
  const size = 72000;
  const count = Math.ceil(got.size / size);
  let next = 0;
  const worker = async () => {
    while (next < count) {
      const n = next;
      next += 1;
      await write(n, await page.evaluate(piece, { from: n * size, size }));
    }
  };
  await Promise.all([worker(), worker(), worker(), worker()]);
  return { ...got, count };
}
