// `scrollThrough` and `markPictures` run inside the page, and all of these are also sent as source text
// into browse's sandbox, so none may use anything from outside its own body.

/** Scrolls through the page once, because many pictures and charts only load when they come into view. */
export async function scrollThrough() {
  const pause = (ms) => new Promise((done) => setTimeout(done, ms));
  const until = Date.now() + 15000;
  const things = 'img, svg, canvas, video, iframe, object, embed, input, textarea, select, button';
  const isEmpty = (el) => {
    const { width, height } = el.getBoundingClientRect();
    if (width < 240 || height < 100 || el.textContent.trim() || el.shadowRoot || el.matches(things) || el.querySelector(things)) return false;
    return ![el, ...el.querySelectorAll('*')].some((part) => getComputedStyle(part).backgroundImage.includes('url('));
  };
  // Is there a large box in the window with nothing in it, nor anything else in its place? Some charts wait until they were looked at for a moment.
  const hasBlank = () => [1, 3, 5, 7, 9].some((across) => [1, 2, 3, 4, 5, 6, 7, 8, 9].some((down) => {
    const [el, ...below] = document.elementsFromPoint(window.innerWidth * (across / 10), window.innerHeight * (down / 10));
    return el && isEmpty(el) && below.every((other) => other.contains(el) || isEmpty(other));
  }));
  // Endless feeds keep growing, so only as much again as was there at first.
  const end = 2 * document.documentElement.scrollHeight;
  let lingered = 0;
  for (let y = 0; y < Math.min(end, document.documentElement.scrollHeight) && Date.now() < until + lingered; y += window.innerHeight * 0.8) {
    window.scrollTo({ top: y, behavior: 'instant' });
    await pause(120);
    for (let more = 300; more > 0 && lingered < 9000 && hasBlank(); more -= 60, lingered += 60) await pause(60);
  }
  // Pictures that are hidden or beside the window may never load.
  const passed = ({ left, right }) => right > left && right > 0 && left < window.innerWidth;
  const loading = [...document.images].filter((img) => !img.complete && passed(img.getBoundingClientRect()));
  await Promise.race([pause(3000), Promise.all(loading.map((img) => new Promise((done) => { img.onload = img.onerror = done; })))]);
  window.scrollTo({ top: 0, behavior: 'instant' });
  await pause(300);
}

/** Tags every chart, and every picture listed in `urls`, so that each can be photographed on its own. */
export function markPictures({ urls, charts }) {
  const found = [];
  const box = (el) => el.getBoundingClientRect();
  const tidy = (text) => (text || '').replace(/\s+/g, ' ').trim().slice(0, 100);
  const tag = (el, about) => {
    el.setAttribute('data-hw-picture', String(found.length));
    found.push(about);
  };
  const same = (address, url) => URL.canParse(address, location.href) && new URL(address, location.href).href === url;
  const shows = (img, url) => img.currentSrc === url || img.closest('a')?.href === url
    || [...img.attributes].some(({ name, value }) => /src|original/.test(name) && (value.includes(url) || value.split(/\s+/).some((part) => same(part, url))));
  for (const url of urls) {
    const img = [...document.images].find((el) => box(el).width > 0 && shows(el, url));
    if (img) tag(img, { url });
  }
  const isChart = (el) => {
    const { width, height } = box(el);
    // Stars or waves behind the whole page.
    const { pointerEvents, position } = getComputedStyle(el);
    if (pointerEvents === 'none' && (position === 'fixed' || getComputedStyle(el.parentElement).position === 'fixed')) return false;
    if (width < 240 || height < 100 || el.closest('nav, footer') || getComputedStyle(el).visibility === 'hidden') return false;
    if (el.tagName === 'IFRAME') return /datawrapper|flourish|flo\.uri\.sh|infogram|tableau|plotly|grapher|observablehq|pubchart|tradingview|everviz|highcharts/i.test(el.src) || /chart|graph|\bmap\b/i.test(`${el.title} ${el.getAttribute('aria-label')}`);
    // Words inside are what tells a chart from a decorative drawing. Some have them laid over it, as numbers that stand alone.
    if (el.tagName === 'CANVAS' || el.querySelectorAll('text, foreignObject').length > 1) return true;
    const over = el.querySelector('line, polyline, path, rect') && box(el.parentElement).height < height + 80 ? el.parentElement.innerText.split('\n').filter((line) => line.trim()) : [];
    return over.length <= 60 && over.every((line) => line.length <= 40) && over.filter((line) => /\d/.test(line) && line.length <= 14).length >= 3;
  };
  const all = charts ? [...document.querySelectorAll('canvas, svg, iframe')].filter((el) => isChart(el) && !el.parentElement?.closest('svg')) : [];
  for (const el of all) {
    if (el.closest('[data-hw-picture]')) continue;
    // The title and legend usually sit around the drawing, not in it.
    let frame = el;
    for (let up = el.parentElement; up && up !== document.body; up = up.parentElement) {
      if (box(up).height > box(el).height + 320 || box(up).width > box(el).width + 480) break;
      const apart = (other) => box(other).top >= box(el).bottom || box(other).bottom <= box(el).top || box(other).left >= box(el).right || box(other).right <= box(el).left;
      if (all.some((other) => other !== el && up.contains(other) && apart(other))) break;
      frame = up;
    }
    const heading = frame.querySelector('h1, h2, h3, h4, h5, figcaption, [class*=title i]');
    const name = tidy(heading?.innerText || el.getAttribute('aria-label') || el.title || el.querySelector('title')?.textContent);
    const above = [...document.querySelectorAll('h1, h2, h3, h4, h5')].filter((h) => h.compareDocumentPosition(frame) & Node.DOCUMENT_POSITION_FOLLOWING).at(-1);
    tag(frame, { chart: true, text: name || tidy([above?.innerText, frame.innerText].filter(Boolean).join(': ')) });
  }
  // Cookie bars and floating menus would cover what is being photographed.
  for (const el of document.querySelectorAll('body *')) {
    const { position } = getComputedStyle(el);
    if (!/fixed|sticky/.test(position) || el.closest('[data-hw-picture]') || el.querySelector('[data-hw-picture]')) continue;
    if (position === 'fixed') el.style.setProperty('display', 'none', 'important');
    else el.style.setProperty('opacity', '0', 'important');
  }
  return found;
}

/** Does something in a page, and once more if the page went somewhere else by itself meanwhile, as that takes away whatever was running in it. */
export async function despiteLeaving(page, step) {
  for (let attempt = 1; ; attempt += 1) {
    try {
      return await step();
    } catch (err) {
      if (attempt === 3 || !/context was destroyed|cannot find (default )?(execution )?context|navigat(ed|ion)|frame was detached/i.test(String(err?.message || err))) throw err;
      await page.waitForTimeout(300);
    }
  }
}

/**
 * Photographs the tagged parts of a page one by one. `settle` waits for what only began to load when it was scrolled past, `file` gives the path for
 * each piece, and `photo` is as for `takePicture`.
 */
export async function photograph(page, { scrollThrough, settle, markPictures, takePicture, wanted, dpr, file, photo }) {
  await page.evaluate(scrollThrough);
  await settle();
  const found = await page.evaluate(markPictures, wanted);
  const until = Date.now() + 90000;
  const taken = [];
  for (const [i, about] of found.entries()) {
    if (Date.now() > until) break;
    const spot = `[data-hw-picture="${i}"]`;
    try {
      await page.evaluate(async (s) => {
        const el = document.querySelector(s);
        el.scrollIntoView({ block: 'center', behavior: 'instant' });
        const pause = (ms) => new Promise((done) => setTimeout(done, ms));
        if (el.matches('canvas') || el.querySelector('canvas')) await pause(400);
        // A chart that is still being drawn keeps changing.
        for (let i = 0, before = null; i < 15 && before !== el.innerHTML; i += 1) {
          before = el.innerHTML;
          await pause(120);
        }
      }, spot);
      taken.push({ ...about, paths: await takePicture(page, { selector: spot, dpr, file: (n) => file(`${i + 1}-${n}`), photo }) });
    } catch (err) {
      taken.push({ ...about, error: String(err?.message || err).split('\n')[0].slice(0, 160) });
    }
  }
  return { taken, left: found.length - taken.length };
}

/** Photographs a page or a part of it, and returns the files, which belong below each other. What is taller than the window is scrolled through,
 * because for anything outside of it Chromium lays the whole page out anew, at first in a window of a single pixel, which upsets pages and can take
 * 20 seconds. `photo` saves a part of the page. It is told how far the page is scrolled and whether the part is outside the window. `resize` gives
 * the window another height. */
export async function takePicture(page, { selector, full, dpr, file, photo, resize }) {
  if (!selector && !full) {
    await photo(file(0));
    return [file(0)];
  }
  const spot = selector ? page.locator(selector).first() : null;
  if (spot) {
    await spot.evaluate((el) => {
      el.setAttribute('data-hw-spot', '');
      const { left, top, right, bottom } = el.getBoundingClientRect();
      if (top < 0 || left < 0 || bottom > window.innerHeight || right > window.innerWidth) el.scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' });
    });
  }
  // Apps often hold the page still and scroll a box in it instead. How much more is in the largest one, which is kept in `hwBox`?
  const boxed = () => page.evaluate(() => {
    const everything = (root) => [...root.querySelectorAll('*')].flatMap((el) => (el.shadowRoot ? [el, ...everything(el.shadowRoot)] : el));
    const [wide, high] = [window.innerWidth, window.innerHeight];
    const found = { more: 0, high };
    if (document.documentElement.scrollHeight > high + 40) return found;
    for (const el of everything(document)) {
      const more = el.scrollHeight - el.clientHeight;
      if (more <= Math.max(1, found.more) || el.clientWidth < 0.4 * wide || el.clientHeight < 0.4 * high || !/auto|scroll/.test(getComputedStyle(el).overflowY)) continue;
      const { top, bottom } = el.getBoundingClientRect();
      Object.assign(found, { more, top: Math.max(0, Math.ceil(top)), bottom: Math.min(high, Math.floor(bottom)) });
      window.hwBox = el;
    }
    return found;
  });
  // Chromium draws at most 16384 pixels at once and then begins again at the top.
  const most = Math.floor(16384 / Math.max(dpr, 2));
  let box = full && resize ? await boxed() : { more: 0 };
  const grown = box.more > 0;
  // In a window as tall as that Chromium can run out of memory for what it draws once the box is scrolled, and leaves strips of it blank.
  const tallest = Math.max(box.high, Math.floor(most / 2));
  for (let round = 0; round < 3 && box.more > 0 && box.high < tallest; round += 1) {
    await resize(Math.min(tallest, box.high + box.more));
    await page.waitForTimeout(500);
    box = await boxed();
  }
  if (box.more > 0) await page.evaluate(() => window.hwBox.scrollTo({ top: -1e9, behavior: 'instant' }));
  const seen = await page.evaluate(() => {
    // Tells this page from one that it goes to by itself before all of its pictures are taken.
    window.hwTaken = true;
    const all = [document.documentElement, document.body].filter(Boolean);
    const most = (side) => Math.max(...all.flatMap((el) => [el[`scroll${side}`], el[`offset${side}`]]));
    const cut = all.some((el) => /hidden|clip/.test(getComputedStyle(el).overflowX));
    return { x: window.scrollX, y: window.scrollY, width: all[0].clientWidth, height: window.innerHeight, wide: cut ? 0 : most('Width'), tall: most('Height'), zoom: window.visualViewport.scale };
  });
  const area = spot ? await spot.boundingBox() : { x: -seen.x, y: -seen.y, width: seen.wide > seen.width + 40 ? seen.wide : seen.width, height: seen.tall };
  if (!area) throw new Error(`Element not visible for screenshot: ${selector}`);
  const [left, top] = [Math.max(0, Math.floor(area.x + seen.x)), Math.max(0, Math.floor(area.y + seen.y))];
  const width = Math.ceil(area.x + seen.x + area.width) - left;
  let end = Math.ceil(area.y + seen.y + area.height);
  const files = [];
  const take = async (y, height, about) => {
    files.push(file(files.length));
    await photo(files.at(-1), { x: left, y, width, height }, about);
    if (!(await page.evaluate(() => window.hwTaken))) throw new Error('The page navigated elsewhere before its picture was complete.');
  };
  if (seen.zoom === 1 && left >= seen.x && left + width <= seen.x + seen.width + 1) {
    if (box.more > 0) {
      // Even the tallest window does not show all of the box, so the rest of it is scrolled through below its first part.
      await take(0, box.bottom, seen);
      for (let done = 0, { more } = box; more - done >= 1 && files.length < 50;) {
        const now = await page.evaluate(async () => {
          const [el, pause] = [window.hwBox, (ms) => new Promise((done) => setTimeout(done, ms))];
          const before = el.scrollTop;
          el.scrollTo({ top: before + el.clientHeight, behavior: 'instant' });
          await pause(400);
          const loading = [...document.images].filter((img) => !img.complete && el.contains(img));
          await Promise.race([pause(2000), Promise.all(loading.map((img) => new Promise((done) => { img.onload = img.onerror = done; })))]);
          return { by: Math.round(el.scrollTop - before), more: el.scrollHeight - el.clientHeight };
        });
        if (now.by < 1) break;
        await take(Math.max(box.top, box.bottom - now.by), Math.min(now.by, box.bottom - box.top), seen);
        done += now.by;
        more = now.more;
      }
      if (seen.height - box.bottom >= 1) await take(box.bottom, seen.height - box.bottom, seen);
      return files;
    }
    if (!grown && top >= seen.y && end <= seen.y + seen.height) {
      await take(top, end - top, seen);
      return files;
    }
    let from = top;
    while (end - from >= 1) {
      const now = await page.evaluate(async ({ to, first }) => {
        const pause = (ms) => new Promise((done) => setTimeout(done, ms));
        // Everything on the page from the outside in, also what web components keep to themselves.
        const everything = (root) => [...root.querySelectorAll('*')].flatMap((el) => (el.shadowRoot ? [el, ...everything(el.shadowRoot)] : el));
        const all = () => everything(document.body || document);
        const above = (el) => el.parentElement || el.getRootNode().host;
        const within = (el, one) => Boolean(el) && (el === one || within(above(el), one));
        const at = (x, y) => {
          let el = document.elementFromPoint(x, y);
          for (let inner = el; inner; inner = inner !== el && el.shadowRoot?.elementFromPoint(x, y)) el = inner;
          return el;
        };
        const part = all().find((el) => el.hasAttribute('data-hw-spot'));
        const covers = (el) => el.getBoundingClientRect().width > window.innerWidth / 2 && el.getBoundingClientRect().height > window.innerHeight / 2;
        // How many of five points, spread over a box, show something else.
        const others = (el, { left, top, width, height }) => [1, 3, 5, 7, 9].filter((n) => !within(at(left + width * (n / 10), top + height * (((3 * n) % 10) / 10)), el)).length;
        const isBackground = (el) => covers(el) && others(el, { left: 0, top: 0, width: window.innerWidth, height: window.innerHeight }) > 2;
        const [whole, begun] = [window.hwWhole ||= new Set(), window.hwBegun ||= new Set()];
        const isOver = (el) => {
          const { left, top, width, bottom } = el.getBoundingClientRect();
          return whole.has(el) && top < -1 && bottom > 0 && others(el, { left, top: 0, width, height: bottom }) === 0;
        };
        const restyle = (el, styles) => {
          for (const [name, value] of Object.entries(styles)) el.style.setProperty(name, value, 'important');
        };
        // Bars that stay in the window belong to its first picture only, and what sticks to it stands where it would without scrolling. Backgrounds
        // stay, and so do scenes that change as one scrolls past them, but once those were seen whole they need not be seen leaving.
        const loosen = () => {
          for (const el of [document.documentElement, document.body, ...all()].filter(Boolean)) {
            for (const side of first && (!part || within(el, part)) ? [] : ['before', 'after']) {
              const drawn = getComputedStyle(el, `::${side}`);
              if (drawn.position !== 'fixed' || drawn.zIndex < 0 || parseFloat(drawn.height) > window.innerHeight / 2) continue;
              if (!window.hwBars) {
                window.hwBars = new CSSStyleSheet();
                window.hwBars.replaceSync('[data-hw-before]::before, [data-hw-after]::after { display: none !important }');
                document.adoptedStyleSheets = [...document.adoptedStyleSheets, window.hwBars];
              }
              el.setAttribute(`data-hw-${side}`, '');
            }
            if (part ? within(part, el) || (first && within(el, part)) : first || el.contains(document.body)) continue;
            const { position, zIndex } = getComputedStyle(el);
            if (position === 'sticky' && !covers(el)) restyle(el, { position: 'relative', inset: 'auto' });
            else if (position === 'sticky' && isOver(el)) restyle(el, { transition: 'none', opacity: 0 });
            // In a box that is moved itself `fixed` has no effect.
            else if (position === 'fixed' && !el.offsetParent && !(zIndex < 0) && !isBackground(el)) restyle(el, { display: 'none' });
          }
        };
        loosen();
        restyle(document.documentElement, { 'scroll-snap-type': 'none' });
        window.scrollTo({ top: to, behavior: 'instant' });
        // Some things only load, slide or fade in once they come into view.
        const inView = (el) => {
          const { left, top, right, bottom } = el.getBoundingClientRect();
          return bottom > 0 && top < window.innerHeight && right > 0 && left < window.innerWidth;
        };
        const shown = () => all().filter(inView);
        const ends = (a) => a.effect?.getComputedTiming().endTime;
        // What moves without end is not waited for, nor for a second time what did not come to rest before.
        const restless = new Set([...document.getAnimations().filter((a) => ends(a) === Infinity).map((a) => a.effect.target), ...(window.hwRestless || [])]);
        const fades = () => new Map(shown().filter((el) => !restless.has(el)).map((el) => [el, getComputedStyle(el).opacity]));
        const until = Date.now() + 1000;
        for (let was = new Map(), changing = true; changing;) {
          const is = fades();
          const fading = [...is].filter(([el, opacity]) => was.get(el) !== opacity).map(([el]) => el);
          changing = fading.length > 0 && Date.now() < until;
          if (changing) await pause(70);
          else fading.forEach((el) => restless.add(el));
          was = is;
        }
        const moving = document.getAnimations().filter((a) => a.playState === 'running' && ends(a) < 3000 && a.effect.target).map((a) => [a.effect.target, a.finished.catch(() => {})]);
        const loading = [...document.images].filter((img) => !img.complete).map((img) => [img, new Promise((done) => { img.onload = img.onerror = done; })]);
        const awaited = new Set();
        const arrivals = [...moving, ...loading].filter(([el]) => !restless.has(el) && inView(el)).map(([el, arrival]) => arrival.then(() => awaited.delete(el), awaited.add(el)));
        await Promise.race([pause(until - Date.now()), Promise.all(arrivals)]);
        window.hwRestless = [...restless, ...awaited];
        // Some bars only begin to stick once the page is scrolled.
        loosen();
        // What was to come next can have moved in the meantime, as when an advertisement above it goes away.
        const place = (el) => el.getBoundingClientRect().top + window.scrollY;
        const moves = (window.hwNext || []).filter(({ el }) => el.isConnected).map(({ el, was }) => Math.round(place(el) - was));
        const moved = moves.sort((a, b) => moves.filter((move) => move === b).length - moves.filter((move) => move === a).length)[0] || 0;
        if (moved) window.scrollTo({ top: to + moved, behavior: 'instant' });
        // The next picture is of a later moment, so it should begin where it cuts through as little as possible, and at best where a scene begins.
        const [y, high, visible] = [window.scrollY, window.innerHeight, shown()];
        const start = to + moved - y;
        const held = new Set();
        for (const el of all()) if (/fixed|sticky/.test(getComputedStyle(el).position) || held.has(above(el))) held.add(el);
        const scenes = visible.filter((el) => getComputedStyle(el).position === 'sticky' && covers(el));
        const cuts = new Array(high + 1).fill(0);
        for (const el of visible) {
          const { top, bottom, width } = el.getBoundingClientRect();
          if (width < 1 || bottom - top > high) continue;
          for (let at = Math.max(0, Math.floor(top) + 1); at < Math.min(high + 1, bottom); at += 1) cuts[at] += scenes.includes(el) ? 1000 : 1;
        }
        let low = high;
        const cost = (at) => cuts[at] + 2 * (1 - at / high);
        for (let at = high; at > Math.max(0.3 * high, start); at -= 1) if (cost(at) < cost(low)) low = at;
        for (const el of scenes) {
          const { top, bottom } = el.getBoundingClientRect();
          if (!begun.has(el) && top > start + 1 && top < low && bottom > low) low = Math.floor(top);
          if (top >= start - 1 && bottom <= low + 1) whole.add(el);
          if (top <= low) begun.add(el);
        }
        window.hwNext = visible.filter((el) => !held.has(el)).map((el) => ({ el, was: place(el) })).sort((a, b) => Math.abs(a.was - y - low) - Math.abs(b.was - y - low)).slice(0, 40);
        return { x: window.scrollX, y, low, moved, end: part ? place(part) + part.getBoundingClientRect().height : Math.max(document.documentElement.scrollHeight, document.body?.scrollHeight || 0) };
      }, { to: from, first: files.length === 0 });
      from += now.moved;
      end = spot ? Math.ceil(now.end) : Math.min(end + now.moved, now.end);
      const height = Math.floor((now.y + seen.height >= end ? end : now.y + now.low) - from);
      if (height < 1) break;
      await take(from, height, now);
      from += height;
    }
    if (end - from < 2) return files;
    // The page cannot be scrolled.
    files.length = 0;
  }
  for (let from = top; from < end; from += most) await take(from, Math.min(most, end - from), { ...seen, beyond: true });
  return files;
}
