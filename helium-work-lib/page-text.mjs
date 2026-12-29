// `pageText` runs inside the page, and it, `readSettled` and `whileAnswering` are also sent as source text into
// browse's sandbox, so none may use anything from outside its own body.

/** Waits for `work` on a page, but no longer than the page shows a sign of life. Nothing that is asked of a stuck one ever returns. */
export async function whileAnswering(page, work, seconds = 20) {
  let over = false;
  // Until a site has answered there is no page yet, and how long that may take is decided where it is opened.
  const answer = async () => /^(about:blank|chrome-error:)/.test(await page.url()) || page.evaluate(() => true);
  const watch = async () => {
    for (;;) {
      await page.waitForTimeout(4000);
      if (over) return;
      const answered = await Promise.race([answer().catch(() => true), page.waitForTimeout(seconds * 1000).then(() => false)]);
      if (!answered && !over) throw new Error(`the page got stuck and stopped answering for ${seconds} s`);
    }
  };
  const stuck = new Promise((_, fail) => { watch().catch(fail); });
  try {
    return await Promise.race([work, stuck]);
  } finally {
    over = true;
  }
}

/** browse refuses to return more than 100k characters at once, hence one slice of text per call. */
export function pageText({ from, withLinks, more, raw, probe, full, unfold, deadline = Infinity }) {
  // Threads on Reddit and GitHub hold back most replies until someone asks for them. Those that come can have more in them.
  const github = location.hostname === 'github.com' && /^\/[^/]+\/[^/]+\/(?:issues|pull|discussions)\/\d+\/?$/.test(location.pathname);
  const reddit = /(^|\.)reddit\.com$/.test(location.hostname);
  const FOLDED = github ? 'button[data-testid^="issue-timeline-load-more-load"], .ajax-pagination-btn, form[action*="/discussions/"][action$="/threads"] button' : 'faceplate-partial[src*="/more-comments/"]';
  if (unfold) {
    return (async () => {
      const pause = (ms) => new Promise((done) => { setTimeout(done, ms); });
      for (const until = Math.min(deadline, Date.now() + 25000); github && Date.now() < until;) {
        const now = [...document.querySelectorAll(FOLDED)].filter((el) => !el.disabled && el.checkVisibility()).slice(0, 40);
        const size = document.body.textContent.length;
        if (now.length === 0) return;
        for (const el of now) el.click();
        for (let n = 0; n < 100 && Date.now() < until && now.some((el) => el.isConnected) && (now.length > 1 || Math.abs(document.body.textContent.length - size) < 300); n += 1) await pause(100);
        await pause(300);
      }
      if (!reddit) return;
      const [until, asked] = [Math.min(deadline, Date.now() + 12000), new Set()];
      while (Date.now() < until) {
        const now = [...document.querySelectorAll(FOLDED)].filter((el) => !asked.has(el)).slice(0, 10);
        if (now.length === 0) break;
        for (const el of now) {
          asked.add(el);
          if (el.querySelector('button')) el.querySelector('button').click();
          else el.scrollIntoView({ block: 'center' });
        }
        for (let n = 0; n < 40 && now.some((el) => el.isConnected); n += 1) await pause(50);
        await pause(150);
      }
    })();
  }
  // Keep browser translation extensions from changing the source text during a read.
  const marked = [document.documentElement, document.body].filter(Boolean);
  for (const el of marked) if (!el.classList.contains('notranslate')) el.classList.add('notranslate');
  // A page that does not say how its letters are stored is taken for an old one by browsers, even if it is UTF-8.
  if (from === 0 && !['UTF-8', 'replacement'].includes(document.characterSet)) {
    const old = new TextDecoder(document.characterSet);
    const utf8 = new TextDecoder('utf-8', { fatal: true });
    const bytes = new Map(Array.from({ length: 128 }, (_, n) => [old.decode(new Uint8Array([n + 128])), n + 128]));
    let right = 0;
    let wrong = 0;
    const mend = (text) => text.replace(/[^\0-\x7f]+/g, (part) => {
      try {
        const letters = utf8.decode(new Uint8Array([...part].map((letter) => bytes.get(letter) ?? 255)));
        right += 1;
        return letters;
      } catch {
        wrong += 1;
        return part;
      }
    });
    const mended = [];
    const texts = document.createTreeWalker(document, NodeFilter.SHOW_TEXT);
    while (texts.nextNode()) mended.push([texts.currentNode, mend(texts.currentNode.data)]);
    for (const el of document.querySelectorAll('[alt], [title], [aria-label]')) {
      for (const about of ['alt', 'title', 'aria-label']) if (el.hasAttribute(about)) mended.push([el.getAttributeNode(about), mend(el.getAttribute(about))]);
    }
    if (right > 10 * wrong) {
      for (const [node, text] of mended) if (node.nodeValue !== text) node.nodeValue = text;
    }
  }
  if (raw) {
    // Kept between calls, so a page that is still changing cannot mix two versions into one result.
    if (from === 0) {
      for (const el of marked) {
        el.classList.remove('notranslate');
        if (!el.classList.length) el.removeAttribute('class');
      }
      window.__hwRaw = /html/.test(document.contentType) ? document.documentElement.outerHTML : document.body?.innerText || '';
    }
    const text = (window.__hwRaw || '').slice(from, from + 80000);
    if (text.length < 80000) delete window.__hwRaw;
    return { text };
  }
  if (from > 0) return { text: ((more ? window.__hwMore : window.__hwText) || '').slice(from, from + 80000) };
  // innerText cannot see into web components, so pages that use them are walked piece by piece.
  const holders = new Set();
  const roots = [document];
  const findHolders = (root) => {
    for (const el of root.querySelectorAll('*')) {
      if (!el.shadowRoot && !(el.localName === 'slot' && root !== document)) continue;
      for (let node = el; node; node = node.parentNode || node.host) holders.add(node);
      if (!el.shadowRoot) continue;
      roots.push(el.shadowRoot);
      findHolders(el.shadowRoot);
    }
  };
  findHolders(document);
  const textIn = (node) => {
    if (node.nodeType === Node.TEXT_NODE) return /pre/.test(node.parentElement && getComputedStyle(node.parentElement).whiteSpace) ? node.data : node.data.replace(/\s+/g, ' ');
    if (node.nodeType !== Node.ELEMENT_NODE || ['script', 'style', 'template', 'noscript'].includes(node.localName)) return '';
    if (node.localName === 'br') return '\n';
    const { display } = getComputedStyle(node);
    if (display === 'none') return '';
    const inside = node.localName === 'slot' ? node.assignedNodes({ flatten: true }) : (node.shadowRoot || node).childNodes;
    const text = holders.has(node) ? [...inside].map(textIn).join('') : node.innerText || '';
    return /^(inline|contents)/.test(display) ? text : `\n${text}\n`;
  };
  const textOf = (el) => ((el && holders.has(el) ? textIn(el) : el?.innerText) || '')
    .replace(/[\u00a0\f]/g, ' ').replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim();
  // Formulas are drawn from pieces, which as plain text lose their fractions and powers, so they are swapped for their TeX.
  const spell = (el) => {
    const name = el.localName.split(':').pop();
    const parts = [...el.children].map(spell);
    if (/^(annotation|annotation-xml|mphantom)$/.test(name)) return '';
    if (parts.length === 0) {
      const text = el.textContent.replace(/[\u2061-\u2064]/g, '').trim();
      return name === 'mi' && text.length > 1 ? `${text} ` : text;
    }
    const [a, b, c] = parts;
    if (name === 'mfrac') return `\\frac{${a}}{${b}}`;
    if (name === 'mroot') return `\\sqrt[${b}]{${a}}`;
    if (name === 'msqrt') return `\\sqrt{${parts.join('')}}`;
    if (name === 'msub' || name === 'munder') return `${a}_{${b}}`;
    if (name === 'msup' || name === 'mover') return `${a}^{${b}}`;
    if (name === 'msubsup' || name === 'munderover') return `${a}_{${b}}^{${c}}`;
    if (name === 'mtr') return `${parts.join(' & ')} \\\\ `;
    return name === 'mfenced' ? `(${parts.join(', ')})` : parts.join('');
  };
  if (full) {
    const write = (el, tex) => tex?.trim() && el?.replaceWith(` $${tex.trim()}$ `);
    for (const source of document.querySelectorAll('script[type^="math/tex"]')) write(document.getElementById(`${source.id}-Frame`), source.textContent);
    for (const math of document.querySelectorAll('math, mml\\:math')) {
      const source = math.getAttribute('alttext') || math.querySelector('annotation[encoding="application/x-tex"]')?.textContent;
      const wiki = math.getAttribute('data-mw')?.match(/"extsrc":("(?:[^"\\]|\\.)*")/);
      write(math.closest('.katex, mjx-container, .MathJax, .mwe-math-element') || math, source || (wiki ? JSON.parse(wiki[1]) : spell(math)));
    }
    for (const box of document.querySelectorAll('mjx-container')) write(box, box.querySelector('[data-latex]')?.getAttribute('data-latex'));
    for (const img of document.querySelectorAll('img[alt]')) {
      if (/latex|equation|formula|\bmath|\btex\b/i.test(img.className) || /latex\.php|codecogs|\/(equations?|math)\//i.test(img.src)) write(img, img.alt);
    }
  }
  // Nothing else would tell that there is a video, so its address stands where the page shows it.
  if (full) {
    const known = new Set();
    for (const el of roots.flatMap((from) => [...from.querySelectorAll('body *')])) {
      if (/^(a|area|link|meta|script|img|source|button|input|form)$/.test(el.localName)) continue;
      const held = [...el.attributes].map((a) => a.value).join(' ').replaceAll('\\/', '/');
      if (!/youtu|vimeo/.test(`${el.localName} ${held}`)) continue;
      const short = /youtube/.test(`${el.localName} ${[...el.attributes].map((a) => a.name)}`) && (el.getAttribute('videoid') || el.dataset?.videoid || el.dataset?.youtubeId || '').match(/^[\w-]{11}$/)?.[0];
      const [, one, other, vimeo] = held.match(/youtube(?:-nocookie)?\.com\/(?:embed\/|watch\?v=)(?!videoseries|live_stream)([\w-]{11})|youtu\.be\/([\w-]{11})|player\.vimeo\.com\/video\/(\d+)/i) || [];
      const id = one || other || vimeo || short;
      if (!id || known.has(id) || !el.checkVisibility()) continue;
      known.add(id);
      const about = (el.title || el.getAttribute('aria-label') || el.getAttribute('playlabel') || '').replace(/\s+/g, ' ').trim().slice(0, 150);
      const line = document.createElement('p');
      line.textContent = `[video: ${!about || /^(youtube |vimeo )?(video )?player$/i.test(about) ? '' : `${about}, `}${vimeo ? `https://vimeo.com/${id}` : `https://www.youtube.com/watch?v=${id}`}]`;
      if (/^(iframe|embed|object)$/.test(el.localName)) el.replaceWith(line);
      else (el.shadowRoot || el).prepend(line);
    }
  }
  // Words such as "3 days ago" say nothing once the page has been put aside, so the date follows if the page has it for machines. If the day is named,
  // that is only the year, since the day can be another one where the site is. Some dates are only there for machines.
  if (full) {
    const DAY = /^((?:19|20)\d\d-\d\d-\d\d)(?:[T ](\d\d:\d\d)(?::\d\d(?:\.\d+)?)?(Z|[+-]\d\d:?\d\d)?)?/;
    const SPELT = /^(?=.{6,60}$)(?=.*\b(?:19|20)\d\d\b).*(?:\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b|\d{1,2}[./-]\d{1,2}[./-])/i;
    const YEAR = /(?:19|20)\d\d|[\u0661\u0662][\u0660-\u0669]{3}/;
    const SINCE = new RegExp('^\\W*(?:about |over |almost |updated |posted |edited )*(?:\\d+|an?|one|last|just|yesterday|today|now)\\s?(?:s|sec|m|min|mo|h|hr|d|w|wk|y|yr|now|seconds?|minutes?|hours?|days?|weeks?|months?|years?|mins?|hrs?|yesterday|today)?s?\\b(?: ago)?\\W*$|' +
      '\\bago\\b|\u0645\u0646\u0630|\u0642\u0628\u0644|\\bhace\\b|\\bil y a\\b|\\bvor \\d|\\bgeleden\\b|\u043d\u0430\u0437\u0430\u0434|\u524d$', 'i');
    const CLOCK = /^\W*\d{1,2}[:.]\d\d(?:[:.]\d\d)?\s?(?:[ap]\.?m\.?)?(?:\s(?:gmt|utc|[a-z]{2,4}))?\W*$/i;
    const BARE = /^(?:\W*\d+\W*|new|live)$/i;
    const HOURS = /\d\s?(?:s|sec|m|min|h|hr)s?\b|second|minute|hour|\bnow\b|\u0633\u0627\u0639|\u062f\u0642(?:\u064a|\u0627\u0626)\u0642|\u062b(?:\u0627\u0646\u064a|\u0648\u0627\u0646)/i;
    const when = (said, [, day, time, zone]) => {
      const numbers = SINCE.test(said) ? [] : (said.replace(/\d+[:.]\d\d/g, '').match(/\d+/g) || []).map(Number);
      const near = [0, -1, 1].map((n) => new Date(Date.parse(day) + n * 86400000)).find((one) => numbers.includes(one.getUTCDate()));
      return near ? String(near.getUTCFullYear()) : time && HOURS.test(said) ? `${day} ${time}${zone ? ` ${zone.replace(/^(Z|[+-]00:?00)$/, 'UTC')}` : ''}` : day;
    };
    // The number of a post on X tells when it was made.
    const posted = (el) => {
      const id = location.hostname === 'x.com' && el.localName === 'a' && el.pathname.match(/^\/\w+\/status\/(\d{15,20})$/)?.[1];
      return id ? new Date(Number(BigInt(id) >> 22n) + 1288834974657).toISOString() : '';
    };
    const found = roots.flatMap((from) => [...from.querySelectorAll('time[datetime], time[title], [datetime], [ts], span[title], abbr[title], a[title], a[href*="/status/"]')])
      .filter((el) => (/^(time|span|abbr|a)$/.test(el.localName) || el.localName.includes('-')) && !el.closest('nav, footer') && !el.querySelector('time[datetime]') && el.checkVisibility())
      .map((el) => [el, textOf(el).replace(/\s+/g, ' ').trim()]);
    // In a table of times the date is clear without this.
    const table = found.filter(([, said]) => CLOCK.test(said)).length > 3;
    const missing = found.map(([el, said]) => {
      if (said.length > 60 || YEAR.test(said) || BARE.test(said) || (table && CLOCK.test(said))) return null;
      const told = (el.title || '').trim();
      const exact = (el.getAttribute('datetime') || el.getAttribute('ts') || (said && posted(el)) || '').match(DAY);
      if (!exact && !SINCE.test(said)) return null;
      const known = exact || told.match(DAY);
      const date = known ? when(said, known) : SPELT.test(told) ? told : '';
      return date && [el.shadowRoot || el, said ? ` (${date})` : date];
    });
    for (const [into, date] of missing.filter(Boolean)) into.append(date);
  }
  // Answers, tabs and long comments are often folded away. Opened where the page has a way to, and handed over separately where not.
  const sizeOf = (els) => [...els].reduce((size, el) => size + el.textContent.length, 0);
  const isFoldedMenu = (el) => el.matches('[class*=overlay], [class*=popover]') ||
    Boolean(el.querySelector('[role=menu], [role=dialog]')) || sizeOf(el.querySelectorAll('a, button')) > 0.6 * sizeOf([el]);
  if (full) for (const el of document.querySelectorAll('details:not([open])')) el.open = !isFoldedMenu(el);
  const NOT_FOLDED = '[hidden][class*=error], [data-show-on-error], [data-show-on-forbidden-error], .js-minimize-comment, details-menu, reactions-menu, script, style, template, noscript, nav, footer, dialog, svg, select, button, details, [role=dialog], [role=menu], [role=listbox], [role=tooltip], [role=navigation], [aria-modal=true]';
  const foldedIn = (el) => {
    let text = '';
    let [lastBlock, lastRow] = [null, null];
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const { parentElement: parent, data } = walker.currentNode;
      if (parent.closest(NOT_FOLDED)) continue;
      const block = parent.closest('p, li, td, th, h1, h2, h3, h4, h5, h6, pre, dt, dd, div, section');
      const row = parent.closest('tr');
      if (block !== lastBlock) text += row && row === lastRow ? ' ' : '\n';
      text += data;
      [lastBlock, lastRow] = [block, row];
    }
    return text.replace(/[ \t\f\u00a0]+/g, ' ').replace(/\s*\n\s*/g, '\n').trim();
  };
  const foldedBelow = (el) => [...el.children].filter((child) => !child.matches(NOT_FOLDED)).flatMap((child) => {
    if (child.checkVisibility() || getComputedStyle(child).display === 'contents') return foldedBelow(child);
    const text = foldedIn(child);
    return text.length >= 100 ? [text] : [];
  });
  const articles = document.querySelectorAll('article');
  const main = document.querySelector('main, [role=main]') || (articles.length === 1 ? articles[0] : null);
  const inner = textOf(main);
  const whole = textOf(document.body);
  // Some pages mark a minor part as their main one, so it has to hold a fair share of the text that is not links or menus.
  const MENUS = 'a, button, select, nav, footer, [role=navigation]';
  const own = (el, text) => [...el.querySelectorAll(MENUS)].filter((menu) => !menu.parentElement?.closest(MENUS) && menu.checkVisibility())
    .reduce((size, menu) => size - (menu.innerText || '').length, text.length);
  const root = inner.length > 500 && own(main, inner) >= 0.4 * own(document.body, whole) ? main : document.body;
  const links = [];
  if (withLinks) {
    const seen = new Map();
    const tidy = (text) => (text || '').replace(/\s+/g, ' ').trim().slice(0, 120);
    // What an icon or a picture is a link to.
    const labelOf = (a) => tidy(a.getAttribute('aria-label') || a.title) || tidy([...a.querySelectorAll('img[alt], [aria-label], svg title')].map((el) => el.alt || el.getAttribute('aria-label') || el.textContent).join(' '));
    for (const a of root?.querySelectorAll('a[href]') || []) {
      if (!String(a.href).startsWith('http') || /^#(?!\/)/.test(a.getAttribute('href'))) continue;
      const words = tidy(a.innerText);
      const same = seen.get(a.href);
      // Often a picture comes first, and then a heading with the same address.
      if (same && !same.words && words) [same.words, same.link.text] = [words, words];
      if (same) continue;
      const link = { text: words || labelOf(a), url: a.href };
      seen.set(a.href, { words, link });
      links.push(link);
    }
  }
  const images = [];
  if (withLinks) {
    const seen = new Set();
    // The version nearest 2000 pixels wide, about the most that agents can see. An original can be 10 MB.
    const far = ({ n }) => Math.abs(Math.log(n / 2000));
    const sharpest = (srcset) => [...srcset.matchAll(/([^\s,]\S*)\s+([\d.]+)([wx])/g)]
      .map(([, src, n, unit]) => ({ src, n: Number(n), width: unit === 'w' ? Number(n) : 0 })).sort((a, b) => far(a) - far(b))[0];
    for (const el of root?.querySelectorAll('img, video') || []) {
      const box = el.getBoundingClientRect();
      const [width, height] = [el.naturalWidth || Number(el.getAttribute('width')) || box.width, el.naturalHeight || Number(el.getAttribute('height')) || box.height];
      // Icons, logos and tracking pixels say nothing. A picture still waiting to be scrolled to may have no size yet.
      const side = Math.min(box.width, box.height) || Math.min(width, height);
      if (side < 80 && !(side === 0 && el.loading === 'lazy' && !el.complete && el.checkVisibility())) continue;
      // Pictures that load late keep their address in an attribute such as data-lazy-srcset.
      const held = (name) => [...el.attributes].filter((a) => name.test(a.name) && !/^data:/.test(a.value)).map((a) => a.value);
      const best = sharpest(held(/srcset$/).join(', '));
      const full = el.closest('a')?.pathname || '';
      const thumbnail = Math.max(width, best?.width || 0) < 1000 && /\.(jpe?g|png|webp|avif|gif)$/i.test(full) && !full.includes('/wiki/');
      const source = (thumbnail && el.closest('a').href) || el.poster || best?.src || held(/^data-.*(src|original)$/)[0] || el.currentSrc || el.src;
      const url = source ? new URL(source, location.href).href : '';
      if (!url.startsWith('http') || seen.has(url)) continue;
      if (/sprite|spacer|favicon|emoji|\/avatars?\/|\/profile_images\//i.test(url) || /(favicon.*|avatar|profile (picture|photo|image)) *$/i.test(el.alt || '')) continue;
      if (side < 200 && /avatar|\bicons?\b|logo|badge|\/flags?\//i.test(`${url} ${el.alt || ''}`)) continue;
      const about = el.alt || el.getAttribute('aria-label') || el.closest('figure')?.querySelector('figcaption')?.innerText || el.title || '';
      const label = `${el.poster ? 'video ' : ''}${about}`.replace(/\s+/g, ' ').trim().slice(0, 200);
      seen.add(url);
      images.push({ text: label, url, ...(width >= 1 && height >= 1 && { width: Math.round(width), height: Math.round(height) }) });
    }
  }
  // Documents that the page shows in itself, as many ministries do with laws. Their text is not on it.
  const documents = [];
  if (withLinks) {
    const isDocument = (address) => /\.(?:pdf|docx?|pptx?|xlsx?|epub)(?:$|[?#])/i.test(address);
    const shelf = /^https:\/\/(?:docs\.google\.com\/(?!forms|gview|viewer)|drive\.google\.com\/file\/|(?:e\.|www\.)?issuu\.com\/|www\.scribd\.com\/embeds\/|(?:www\.)?slideshare\.net\/|(?:[\w-]+\.)?calameo\.com\/|www\.canva\.com\/design\/)/i;
    for (const el of roots.flatMap((from) => [...from.querySelectorAll('*')])) {
      if (/^(a|area|link|meta|script|button|input|option|source|img|form|video|audio)$/.test(el.localName)) continue;
      const framed = /^(iframe|embed|object)$/.test(el.localName);
      let shows = '';
      try {
        shows = framed && el.contentDocument?.contentType;
      } catch {}
      const holds = framed ? /^(src|data|data-src|data-lazy-src)$/ : /^(?:data-)?(?:pdf|src|source|url|file|document|doc|book)(?:-?(?:pdf|url|src|source|file|link))?$/i;
      for (const { value } of [...el.attributes].filter(({ name }) => holds.test(name))) {
        try {
          const inner = decodeURIComponent(value.match(/[?&#](?:file|url|src|pdf|document|pdfurl)=([^&#]+)/i)?.[1] || '');
          const address = isDocument(inner) ? inner : value.trim();
          if (!address || !(isDocument(address) || [el.type, shows].includes('application/pdf') || (framed && shelf.test(address)))) continue;
          const { href } = new URL(address, location.href);
          if (/^http/.test(href) && !documents.includes(href) && documents.length < 20) documents.push(href);
        } catch {}
      }
    }
  }
  if (withLinks) {
    // Only inspect frames the page already loaded. A cross-origin frame stays a link.
    const frames = [];
    const collect = (scope, depth) => {
      for (const el of scope?.querySelectorAll('iframe, frame') || []) {
        const box = el.getBoundingClientRect();
        if (box.width < 120 || box.height < 80 || !el.checkVisibility({ visibilityProperty: true, opacityProperty: true }) ||
            el.closest('[aria-hidden=true], nav, footer')) continue;
        const title = (el.title || el.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim().slice(0, 160);
        const src = el.hasAttribute('srcdoc') ? '' : el.getAttribute('src') || el.getAttribute('data-src') || '';
        if (/\b(?:ads?|advertising|sponsored|doubleclick|googlesyndication|recaptcha|captcha)\b|youtube(?:-nocookie)?\.com\/embed\/|player\.vimeo\.com\/video\//i.test(`${title} ${src} ${el.id}`)) continue;
        try {
          const address = src && new URL(src, el.baseURI);
          if (address && (address.username || address.password || documents.includes(address.href) || /\.(pdf|docx?|pptx?|xlsx?|epub)(?:[?#]|$)/i.test(src))) continue;
          const doc = el.contentDocument;
          const body = doc?.body;
          if (doc?.contentType === 'application/pdf' || body?.querySelector('input[type=password]')) continue;
          const url = address && /^https?:$/.test(address.protocol) ? address.href : '';
          const text = body ? textOf(body) : '';
          const label = title || (doc?.title || '').replace(/\s+/g, ' ').trim().slice(0, 160) || address?.hostname || '';
          if (url || text) frames.push({ title: label, ...(url && { url }), ...(text && { text }) });
          if (body && depth < 3) collect(body, depth + 1);
        } catch { /* a frame can disappear or change origin while loading */ }
      }
    };
    collect(root, 1);
    const partialTables = [];
    for (const el of root?.querySelectorAll('[aria-rowcount]') || []) {
      const total = Number(el.getAttribute('aria-rowcount'));
      if (!Number.isSafeInteger(total) || total <= 0 || !el.checkVisibility() || el.closest('[aria-hidden=true]')) continue;
      const shown = [...el.querySelectorAll('tr, [role=row]')].filter((row) => row.checkVisibility() && !row.closest('[aria-hidden=true]')).length;
      if (shown > 0 && shown < total) {
        const label = (el.getAttribute('aria-label') || el.caption?.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 100);
        partialTables.push({ label, shown, total });
      }
    }
    window.__hwMore = JSON.stringify({ links, images, documents, ...(frames.length && { frames }), ...(partialTables.length && { partialTables }) });
    return { text: window.__hwMore.slice(0, 80000), length: window.__hwMore.length };
  }
  // Some charts have their numbers laid over the drawing, each alone in a line. The same as in `markPictures`.
  const isLabelled = (svg) => {
    const [own, { height }] = [svg.getBoundingClientRect(), svg.parentElement.getBoundingClientRect()];
    if (own.width < 240 || own.height < 100 || height >= own.height + 80 || !svg.querySelector('line, polyline, path, rect') || svg.querySelector('text')) return false;
    const over = (svg.parentElement.innerText || '').split('\n').filter((line) => line.trim());
    return over.length <= 60 && over.every((line) => line.length <= 40) && over.filter((line) => /\d/.test(line) && line.length <= 14).length >= 3;
  };
  const charts = probe ? [] : [...(root?.querySelectorAll('canvas, svg text, svg foreignObject, iframe[src*=datawrapper], iframe[src*="flo.uri.sh"], iframe[src*=infogram], iframe[src*=tableau], [class*=chart i]:is(div, section, figure)') || [])].filter((el) => {
    const box = (el.closest('svg') || el).getBoundingClientRect();
    // What is fixed behind the whole page and cannot be clicked only decorates it.
    const isBackdrop = getComputedStyle(el).pointerEvents === 'none' && [el, el.parentElement].some((one) => getComputedStyle(one).position === 'fixed');
    return box.width >= 240 && box.height >= 100 && !isBackdrop;
  });
  if (!probe && charts.length === 0) charts.push(...[...(root?.querySelectorAll('svg') || [])].filter(isLabelled));
  // What stands raised or lowered in a line, as in `raised` in markup.py: as plain text 10\u00b2\u00b3 would turn into 1023.
  const besideLine = (all) => {
    const INLINE = 'a, abbr, b, bdi, bdo, big, cite, code, em, font, i, ins, mark, q, s, small, span, strong, sub, sup, time, tt, u, var';
    const NOTE = /doc-noteref|foot-?note|end-?note|note-?ref|#fn|\bfn-?ref|#cite|#ref\b|citation/i;
    const raised = (kind, said, before, after, noted) => {
      if (!/[\p{L}\p{N}_+\u2212-]/u.test(said) || /^[[(]/.test(said) || before.endsWith('[') || /[\u00b9\u00b2\u00b3\u0620-\u064a\u2070-\u209f]/.test(said)) return said;
      if (/^(?:rs?|mes?|lles?|gr|ie|ssrs|essrs)\.?$/.test(said) && /\b[MD]$/.test(before)) return said;
      if ((said.match(/\p{L}{2,}/gu) || []).length > 2) return /\S$/.test(before) ? ` ${said}` : said;
      if (/^\d+$/.test(said) && (kind === 'sup' ? /^\s*\u2044/.test(after) : /\d\s?[/\u2044]\s?$/.test(before))) return kind === 'sup' && /\d$/.test(before) ? ` ${said}` : said;
      if (!/\S$/.test(before) && !(/^[\p{L}\p{N}]/u.test(after) && said.length <= 5)) return said;
      if (kind === 'sup') {
        if (noted) return `[${said}]`;
        const which = /^(?:st|nd|rd|th|er|re|\u00e8re|\u00e8me|eme|nde)$/i.test(said) || (/^(?:fr|es|pt|it|ca|gl|nl)/i.test(document.documentElement.lang) && /^(?:[aeo]s?|[dmntv][aeo]|ste)$/i.test(said));
        if (which && /\p{N}$/u.test(before)) return said;
        if (/^\d\d$/.test(said) && /[$\u20ac\u00a3\u00a5]\s?\d[\d,]*$/.test(before)) return `.${said}`;
        if (/^[TS]M$/.test(said)) return said === 'TM' ? '\u2122' : '\u2120';
      } else if (/^\d[\d.,]*[a-z]?$/.test(said) && /[\p{L})\]]$/u.test(before) && !/^\d/.test(after)) return said;
      return `${kind === 'sup' ? '^' : '_'}${said.length > 1 || /^\d/.test(after) ? `{${said}}` : said}`;
    };
    // The text right before or behind an element, in the same line.
    const near = (el, side) => {
      let text = '';
      for (let at = el; text.length < 20;) {
        const next = side === 'before' ? at.previousSibling : at.nextSibling;
        if (!next) {
          if (!at.parentElement?.matches(INLINE)) break;
          at = at.parentElement;
          continue;
        }
        at = next;
        // The slash of a fraction whose lower part comes next.
        if (side === 'behind' && at.localName === 'sub' && text.trim() === '/') return '\u2044';
        if (at.nodeType === Node.ELEMENT_NODE && (!at.matches(INLINE) || (side === 'behind' && at.matches('sup, sub')))) break;
        if (at.nodeType === Node.ELEMENT_NODE || at.nodeType === Node.TEXT_NODE) text = side === 'before' ? at.textContent + text : text + at.textContent;
      }
      return side === 'before' ? text.slice(-20) : text;
    };
    const inside = (el) => [...el.childNodes].reduce((said, node) => {
      if (node.nodeType === Node.TEXT_NODE) return said + node.data;
      if (node.nodeType !== Node.ELEMENT_NODE || !node.checkVisibility()) return said;
      return said + (node.matches('sup, sub') ? raised(node.localName, inside(node).trim(), said, near(node, 'behind')) : inside(node));
    }, '').replace(/\s+/g, ' ');
    const bare = (text) => text.replace(/[^\p{L}\p{N}]/gu, '');
    // Before each of its notes Wikipedia has links back to where it is mentioned, and behind headings one to edit them.
    const changes = all('.mw-cite-backlink, .mw-editsection').map((el) => () => el.remove());
    for (const el of all('sup, sub')) {
      if (el.closest('pre, svg, math, textarea') || el.parentElement?.closest('sup, sub') || el.querySelector(`:not(${INLINE})`)) continue;
      const links = [...el.querySelectorAll('a[href]'), el.closest('a[href]')].filter(Boolean);
      const said = inside(el);
      const [first, last] = [said.startsWith(' ') ? ' ' : '', said.endsWith(' ') ? ' ' : ''];
      const as = said.trim() && first + raised(el.localName, said.trim(), near(el, 'before') + first, last || near(el, 'behind'), links.length > 0 && bare(links.map(inside).join('')) === bare(said)) + last;
      if (as && as !== said) changes.push(() => { el.textContent = as; });
    }
    for (const el of all('a[href*="#"], a[role="doc-noteref"]')) {
      const said = el.textContent.trim();
      if (!/^(?:\d{1,3}|[*\u2020\u2021\u00a7])$/.test(said) || el.closest('sup, sub, pre') || el.querySelector('sup, sub') || !/[^\s([]$/.test(near(el, 'before'))) continue;
      if (NOTE.test(['role', 'class', 'id', 'href'].map((name) => el.getAttribute(name)).join(' '))) changes.push(() => { el.textContent = `[${said}]`; });
    }
    return changes;
  };
  // What stands before each item of the lists whose order matters. Its style can count in letters, or by itself instead of the browser.
  const signsOf = (lists) => {
    const written = (n, kind) => {
      if (/alpha|latin/.test(kind)) {
        let text = '';
        for (let left = n; left > 0; left = Math.floor((left - 1) / 26)) text = String.fromCharCode(97 + ((left - 1) % 26)) + text;
        return /^upper/.test(kind) ? text.toUpperCase() : text;
      }
      if (/roman/.test(kind)) {
        let [text, left] = ['', n];
        for (const [size, sign] of [[1000, 'm'], [900, 'cm'], [500, 'd'], [400, 'cd'], [100, 'c'], [90, 'xc'], [50, 'l'], [40, 'xl'], [10, 'x'], [9, 'ix'], [5, 'v'], [4, 'iv'], [1, 'i']]) {
          for (; left >= size; left -= size) text += sign;
        }
        return /^upper/.test(kind) ? text.toUpperCase() : text;
      }
      const digits = { 'arabic-indic': 0x660, persian: 0x6f0 }[kind];
      return digits ? String(n).replace(/\d/g, (one) => String.fromCharCode(digits + Number(one))) : kind === 'decimal-leading-zero' ? String(n).padStart(2, '0') : String(n);
    };
    const KNOWN = /^(?:decimal(?:-leading-zero)?|(?:lower|upper)-(?:alpha|latin|roman)|arabic-indic|persian)$/;
    const signs = new Map();
    for (const list of lists) {
      const items = [...list.children].filter((el) => el.localName === 'li');
      let n = list.hasAttribute('start') ? list.start : list.reversed ? items.length : 1;
      for (const [i, item] of items.entries()) {
        if (item.hasAttribute('value')) n = item.value;
        const { display, listStyleType } = getComputedStyle(item);
        const drawn = display === 'list-item' && KNOWN.test(listStyleType) ? '' : [item, item.firstElementChild].map((el) => (el ? getComputedStyle(el, '::before').content : '')).find((text) => /counter\(|\d/.test(text)) || '';
        const said = drawn.replace(/counter\(([\w-]+)(?:,\s*([\w-]+))?\)/g, (_, name, kind = 'decimal') => {
          const from = getComputedStyle(list).counterReset.match(new RegExp(`(?:^|\\s)${name} (-?\\d+)`))?.[1];
          return from === undefined ? '?' : `"${written(Number(from) + i + 1, kind)}"`;
        });
        const words = [...said.matchAll(/"((?:[^"\\]|\\.)*)"/g)].map(([, text]) => text.replace(/\\([\da-f]+)\s?/gi, (_, code) => String.fromCodePoint(parseInt(code, 16)))).join('').trim();
        if (display === 'list-item' && KNOWN.test(listStyleType)) signs.set(item, `${written(n, listStyleType)}. `);
        else if (words && words.length <= 12 && !said.includes('?')) signs.set(item, `${/[\p{L}\p{N}]$/u.test(words) ? `${words}.` : words} `);
        n += list.reversed ? -1 : 1;
      }
    }
    return signs;
  };
  // Stands for how deep in a list something is, until the text is whole.
  const DEEPER = '\ue0f2';
  // Shows in the text what is a table, a heading, a list, code or a drawing. This changes the page, so it comes last, and only once everything has
  // been looked up: each look after a change makes the browser lay out the page anew.
  const markParts = () => {
    const changes = [];
    const isShown = (el) => el.checkVisibility() || (getComputedStyle(el).display === 'contents' && (!el.parentElement || isShown(el.parentElement)));
    const all = (selector) => roots.flatMap((from) => [...from.querySelectorAll(selector)]).filter(isShown);
    const flat = (text) => text.replace(/\s+/g, ' ').trim();
    for (const change of besideLine(all)) change();
    const signs = signsOf(all('ol'));
    const rows = new Set();
    for (const row of all('tr, [role=row]')) {
      if (row.querySelector('table, tr, pre, [role=row], [role=table], [role=grid]')) continue;
      const cells = [...row.querySelectorAll('td, th, [role=cell], [role=gridcell], [role=columnheader], [role=rowheader]')].filter(isShown);
      // A tick or a cross is often a picture, and its label is all there is to read.
      const labels = (cell) => [...cell.querySelectorAll('[aria-label], img[alt], svg title')].map((el) => flat(el.getAttribute('aria-label') || el.alt || el.textContent));
      const texts = cells.map((cell) => flat(textOf(cell)) || labels(cell).filter((label) => label && label.length <= 40).slice(0, 5).join(' '));
      if (cells.length < 2 || !texts.some(Boolean) || texts.some((text) => text.length > 200)) continue;
      rows.add(row);
      changes.push(() => {
        const line = document.createElement(row.localName === 'tr' ? 'td' : 'div');
        line.style.setProperty('display', 'block', 'important');
        line.textContent = texts.join(' | ');
        row.replaceChildren(line);
      });
    }
    for (const svg of all('svg')) {
      const items = [...svg.querySelectorAll('text, foreignObject')].map((el) => ({ text: flat(el.textContent), box: el.getBoundingClientRect() }))
        .filter(({ text }) => text).sort((a, b) => a.box.top + a.box.bottom - b.box.top - b.box.bottom);
      if (items.length < 2 || svg.closest('button, a, tr, [role=row]')) continue;
      const lines = [];
      for (const item of items) {
        const [first] = lines.at(-1) || [];
        const beside = first && (item.box.top + item.box.bottom) / 2 < first.box.bottom - first.box.height / 4 && item.box.height < 2 * first.box.height && first.box.height < 2 * item.box.height;
        if (beside) lines.at(-1).push(item);
        else lines.push([item]);
      }
      const words = document.createElement('div');
      words.style.cssText = 'display: block; white-space: pre';
      words.textContent = ['[in a drawing]', ...lines.map((line) => line.sort((a, b) => a.box.left - b.box.left).map(({ text }) => text).join(' | '))].join('\n');
      changes.push(() => svg.replaceWith(words));
    }
    // X shows how many replies and likes there are as bare numbers, and only says to those who cannot see which is which.
    for (const el of all('[role=group][aria-label]')) {
      const said = el.getAttribute('aria-label');
      if (/\d (?:repl|repost|like|bookmark|view)/.test(said)) changes.push(() => el.replaceChildren(said));
    }
    const within = (el, found) => { for (let at = el; at; at = at.parentElement) if (found.has(at)) return true; return false; };
    // What stands before the first words of lists and headings, by the text that has those.
    const fronts = new Map();
    const mark = (el, sign) => {
      const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      while (walker.nextNode()) {
        const node = walker.currentNode;
        if (!node.data.trim() || !node.parentElement.checkVisibility()) continue;
        if (!within(el, rows)) fronts.set(node, [...(fronts.get(node) || []), sign]);
        return;
      }
    };
    const depth = (el) => { let lists = 0; for (let at = el.parentElement; at; at = at.parentElement) lists += /^(ul|ol)$/.test(at.localName); return lists; };
    for (const item of all('li')) {
      if (item.closest('pre, nav, [role=navigation], [role=menu]')) continue;
      // Some lists run on in one line, their items kept apart by style alone.
      mark(item, getComputedStyle(item).display.startsWith('inline') ? '\u00a0' : `${DEEPER.repeat(Math.max(0, depth(item) - 1))}${signs.get(item) || '- '}`);
    }
    for (const heading of all('h1, h2, h3, h4, h5, h6')) mark(heading, `${'#'.repeat(Number(heading.localName[1]))} `);
    for (const [node, before] of fronts) {
      const text = node.data.trimStart();
      const heading = before.find((sign) => sign.startsWith('#')) || '';
      const own = /^[([]?(?:\d{1,3}(?:\.\d+)*|[a-z]|[ivx]{1,4})[.)\]](?:\s|$)/.test(text) || text.trim() === before.at(-1).replaceAll(DEEPER, '').trim().replace(/\.$/, '');
      const kept = before.filter((sign) => sign !== heading).map((sign) => (own && sign === before.at(-1) ? sign.replace(/\S+ $/, '- ') : sign))
        .filter((sign, i, all) => !sign.endsWith('- ') || (i === all.length - 1 && !node.parentElement.closest('h1, h2, h3, h4, h5, h6')))
        .map((sign, i) => (heading || i > 0 ? sign.replaceAll(DEEPER, '') : sign));
      const code = node.parentElement.closest('pre');
      const alone = Object.assign(document.createElement('div'), { textContent: kept.filter((sign) => /[^-\s]/.test(sign)).join('') });
      changes.push(() => {
        if (!code) node.data = `${heading}${kept.join('')}${text}`;
        else if (alone.textContent) code.before(alone);
      });
    }
    for (const code of all('pre')) {
      if (!code.textContent.trim() || code.parentElement?.closest('pre')) continue;
      const fence = (text) => {
        const line = Object.assign(document.createElement('div'), { textContent: text });
        line.style.cssText = 'display: block; white-space: pre';
        return line;
      };
      changes.push(() => { code.prepend(fence('```')); code.append(fence('```\n')); });
    }
    for (const change of changes) change();
  };
  // Without empty lines, except before a heading and in code.
  const compact = (text) => {
    let code = false;
    const lines = text.split('\n');
    return lines.flatMap((line, i) => {
      if (line.trim() === '```') code = !code;
      if (code) return [line];
      return line.trim() || /^#{1,6} /.test(lines[i + 1] || '') ? [line.trimStart().replaceAll(DEEPER, '  ')] : [];
    }).join('\n');
  };
  // What stands above the main part and belongs to it: the headline with its date and summary, or a notice that the page is out of date.
  const ASIDE = new RegExp('cookie|consent|gdpr|modal|pop-?up|dialog|overlay|off-?canvas|drawer|newsletter|subscri|sidebar|widget|related|recommend|promo|advert|(?:^|[-_ ])ads?(?:$|[-_ ])|sponsor|' +
    'shar(?:e|ing)|social|log-?in|sign-?(?:in|up)|search|menu|(?:^|[-_ ])nav|skip|adblock|paywall|toolbar|install|pwa|usa-banner|language|locale|ticker|sr-only|' +
    'visually-?hidden|screen-reader|testimonial|review|carousel|marquee|announcement|cart|footer|site-?(?:header|title|description|branding)', 'i');
  const flat = (text) => (text || '').replace(/\s+/g, ' ').trim();
  const above = [];
  const lookAbove = (el) => {
    if (el.matches('script, style, template, noscript, iframe, svg, nav, footer, aside, dialog, form, button, select, [role=navigation], [role=menu], [role=menubar], [role=contentinfo], [aria-hidden=true]')) return;
    if (ASIDE.test(['id', 'class', 'role', 'aria-label'].map((name) => el.getAttribute(name) || '').join(' ')) || (!el.checkVisibility() && getComputedStyle(el).display !== 'contents')) return;
    const words = flat(el.innerText);
    const own = flat([...el.childNodes].map((node) => (node.nodeType === Node.TEXT_NODE ? node.data : '')).join(' '));
    const sentence = words.split(' ').length >= 10 || (words.match(/[\u3040-\u9fff\uac00-\ud7af]/g) || []).length >= 25;
    const headline = [...el.children].some((child) => child.localName === 'h1') && !el.querySelector('nav') && words.length < 1500;
    if (headline || (sentence && own.length > 0.5 * words.length)) above.push(el);
    else for (const child of el.children) lookAbove(child);
  };
  let comments = null;
  if (full && main && root === main) {
    const line = [];
    for (let at = main; at?.parentElement && at !== document.body; at = at.parentElement) line.unshift(at);
    for (const at of line) for (let el = at.parentElement.firstElementChild; el !== at; el = el.nextElementSibling) lookAbove(el);
    const found = document.getElementById('comments');
    if (found && !main.contains(found) && !found.contains(main)) comments = found;
  }
  // Reddit's pages have eight lines of names and buttons for every post and comment, but say in attributes who wrote it and when, and below what it stands.
  const onReddit = () => {
    const posts = [...document.querySelectorAll('shreddit-post[post-title]')];
    if (!/(^|\.)reddit\.com$/.test(location.hostname) || posts.length === 0) return '';
    const get = (el, name) => el.getAttribute(name) || '';
    const some = (n, what) => n && `${n} ${what}${n === '1' ? '' : 's'}`;
    const dated = (stamp) => (Date.now() - Date.parse(stamp) < 2 * 86400000 ? `${stamp.slice(0, 16).replace('T', ' ')} UTC` : stamp.slice(0, 10));
    const wordsOf = (el) => (el ? compact(textOf(el)) : '');
    // A picture is there several times, once as it was sent and then in the sizes that the page needs.
    const picturesIn = (el) => [...new Set([...(el?.querySelectorAll('img') || [])].flatMap((img) => img.src.match(/^https:\/\/(?:i|preview)\.redd\.it\/(?:[^/?]*-)?(\w+\.\w+)(?:$|\?)/)?.[1] || []))].map((name) => `https://i.redd.it/${name}`);
    const postText = (post, sign) => {
      const [kind, address] = [get(post, 'post-type'), get(post, 'content-href')];
      const pictures = kind === 'gallery' ? picturesIn(post.querySelector('[slot="post-media-container"]')) : [];
      const holds = pictures.length > 0 ? `[pictures: ${pictures.join(' ')}]` : kind && kind !== 'text' && address && `[${kind}: ${address}]`;
      const facts = [
        get(post, 'subreddit-prefixed-name'), `u/${get(post, 'author')}`, dated(get(post, 'created-timestamp')), some(get(post, 'score'), 'point'), some(get(post, 'comment-count'), 'comment'),
        flat(post.querySelector('[slot="post-flair"]')?.textContent),
      ].filter(Boolean).join(', ');
      return [`${sign} ${get(post, 'post-title')}`, facts, sign === '#' ? '' : `https://www.reddit.com${get(post, 'permalink')}`, wordsOf(post.querySelector('[slot="text-body"]')), holds].filter(Boolean).join('\n');
    };
    if (get(posts[0], 'view-context') !== 'CommentsPage') {
      const texts = posts.map((post) => postText(post, '##'));
      for (const [i, post] of posts.entries()) {
        const text = Object.assign(document.createElement('div'), { textContent: `\n${texts[i]}\n` });
        text.style.cssText = 'display: block; white-space: pre-wrap';
        post.replaceWith(text);
      }
      return '';
    }
    const lines = [...document.querySelectorAll(`shreddit-comment, ${FOLDED}`)].flatMap((el) => {
      if (el.matches(FOLDED)) {
        const left = flat(el.textContent).match(/^\d[\d,.]*[KM]? more repl(?:y|ies)/)?.[0];
        return left ? [`${'  '.repeat(Number(get(el, 'src').match(/startingDepth=(\d+)/)?.[1] || 0))}- [${left}]`] : [];
      }
      const body = [...el.querySelectorAll('[slot="comment"]')].find((one) => one.closest('shreddit-comment') === el);
      const media = [...(body?.querySelectorAll('figure a[href], img[alt]:not(figure *)') || [])].map((one) => (one.localName === 'img' ? one.alt : `[${/\.gif\b/.test(one.href) ? 'gif' : 'picture'}: ${one.href}]`));
      const by = `${/^\w/.test(get(el, 'author')) ? `u/${get(el, 'author')}` : get(el, 'author') || 'someone'}${el.hasAttribute('is-op') ? ' (who asked)' : ''}`;
      const said = [wordsOf(body), ...media].filter(Boolean).join('\n') || '(nothing is left of it)';
      const indent = '  '.repeat(Number(get(el, 'depth')));
      return [`${indent}- ${[by, dated(get(el, 'created')), some(get(el, 'score'), 'point')].filter(Boolean).join(', ')}: ${said.replaceAll('\n', `\n${indent}  `)}`];
    });
    return [postText(posts[0], '#'), lines.length > 0 && `[comments]\n${lines.join('\n')}`].filter(Boolean).join('\n\n');
  };
  // On Hacker News only the width of an empty picture shows which comment answers which.
  const onHackerNews = () => {
    const rows = location.hostname === 'news.ycombinator.com' ? [...document.querySelectorAll('tr.comtr')] : [];
    const lines = rows.map((row) => {
      const [body, indent] = [row.querySelector('.comment'), '  '.repeat(Number(row.querySelector('td[indent]')?.getAttribute('indent') || 0))];
      body?.querySelector('.reply')?.remove();
      const said = compact(textOf(body)) || '(nothing is left of it)';
      return `${indent}- ${row.querySelector('a.hnuser, a[href^="user?id="]')?.textContent || 'someone'}, ${(row.querySelector('.age')?.title || '').slice(0, 16).replace('T', ' ')} UTC: ${said.replaceAll('\n', `\n${indent}  `)}`;
    });
    const more = [...document.querySelectorAll('a.morelink')].map((a) => `[more comments: ${a.href}]`);
    for (const row of rows) row.remove();
    return rows.length > 0 && ['[comments]', ...lines, ...more].join('\n');
  };
  let shown = root === main ? inner : whole;
  const folded = full && root && !document.querySelector('shreddit-post, tr.comtr') ? foldedBelow(root) : [];
  // A plain text file stands as it is.
  if (full && root && /html/.test(document.contentType)) {
    try {
      const answers = onHackerNews();
      markParts();
      const thread = onReddit();
      shown = thread || [compact(textOf(root)), answers].filter(Boolean).join('\n\n') || shown;
      const letters = (text) => text.replace(/[^\p{L}\p{N}]+/gu, '');
      const known = letters(shown);
      const heads = thread ? [] : [...new Set(above.map((el) => compact(textOf(el))))].filter((text) => !known.includes(letters(text)));
      const below = compact(textOf(comments));
      shown = [heads.join('\n'), shown, below.length > 200 && `[comments]\n${below}`].filter(Boolean).join('\n\n');
    } catch {}
  }
  // A feed or other data, which the browser shows as a tree.
  shown = (full && document.getElementById('webkit-xml-viewer-source-xml')?.innerHTML) || shown;
  // Hidden parts follow the visible text, each after a form feed, and are sorted out in judgeBrowserPage.
  const text = [shown, ...folded].join('\f');
  if (text.length > 80000) window.__hwText = text;
  const status = performance.getEntriesByType('navigation')[0]?.responseStatus;
  return {
    ...(status && { status }),
    final: location.href,
    title: document.title,
    // A PDF or a picture that the browser shows has no text here.
    file: /^(application\/pdf|image\/)/.test(document.contentType),
    text: probe ? '' : text.slice(0, 80000),
    length: text.length,
    charts: charts.length > 0,
    paid: full && [...document.querySelectorAll('script[type="application/ld+json"]')].some((el) => /"isAccessibleForFree"\s*:\s*"?false/i.test(el.textContent)),
    password: Boolean(document.querySelector('input[type=password]')),
    checking: /^(just a moment|one moment|checking your (browser|connection)|making sure you.{1,6}re not a bot|verifying (your browser|you are human)|vercel security checkpoint|ddos-guard|client challenge|challenge validation)/i.test(document.title),
    captcha: Boolean(document.querySelector('iframe[src*="captcha-delivery.com"], iframe[title*="captcha" i], #px-captcha')),
    folded: probe && (github || reddit) && Boolean(document.querySelector(FOLDED)),
    parsed: document.readyState !== 'loading',
    ready: document.readyState === 'complete',
    born: performance.timeOrigin,
    shortFeed: Boolean(document.querySelector('[role=feed], shreddit-feed')) && document.documentElement.scrollHeight < 3 * window.innerHeight,
  };
}

/**
 * Many pages show a shell, sit still, then fill in the real content. A page counts as done when the
 * browser has gone idle and, for a full second, its text has not changed and no document, script or
 * data request was open or new. Some sites never go idle, so steady text also ends the wait, but
 * only once the page says it has loaded and has stopped asking for more: until then half of it can
 * still be missing. In 127 recorded loads this left only one site short, by a paragraph it shows on a
 * timer, while each of these signals alone left several. The longer limits are for pages where one
 * picture or script never arrives.
 * Call it as soon as the page starts to arrive, because one dead script can hold up the browser's own
 * "loaded" events forever. It stops `maxMs` after the page has arrived in full, or at `deadline`.
 * `network` reports the requests as { pending, seen }, or null when it cannot tell. `unjam` gets
 * whatever went wrong, in case it can be cleared. For pictures the text may be `lively`, as in a demo that
 * types by itself.
 */
export async function readSettled(page, readText, { deadline, maxMs, links, raw, full, network, unjam, lively, steadyMs = 2000 }) {
  const started = Date.now();
  let idle = { reached: false };
  const watchIdle = () => {
    const watch = { reached: false };
    idle = watch;
    page.waitForLoadState('networkidle', { timeout: Math.max(1, deadline - Date.now()) }).then(() => { watch.reached = true; }, () => {});
  };
  const theRest = async ({ text, length }, asked) => {
    let all = text;
    while (all.length < length) {
      const { text: next } = await page.evaluate(readText, { ...asked, from: all.length });
      if (!next) break;
      all += next;
    }
    return all;
  };
  const finish = async (withExtras) => {
    // Reading the text changes the page, so its links come first.
    const more = links ? JSON.parse(await theRest(await page.evaluate(readText, { withLinks: true }), { more: true })) : null;
    const { length, parsed, ready, born, shortFeed, folded, ...result } = await page.evaluate(readText, { from: 0, full: withExtras });
    if (!ready) result.stillLoading = true;
    // Large threads and feeds can exceed two million characters. Use the same ceiling as raw HTML.
    result.text = await theRest({ text: result.text, length: Math.min(length, 40000000) }, {});
    if (!raw && result.text.length < length) result.missingChars = length - result.text.length;
    if (more) Object.assign(result, { ...more, linkCount: more.links.length, imageCount: more.images.length });
    if (raw) {
      result.html = '';
      for (let text = ' '; text && result.html.length % 80000 === 0 && result.html.length < 40000000;) {
        ({ text } = await page.evaluate(readText, { from: result.html.length, raw: true }));
        result.html += text;
      }
    }
    return result;
  };
  let born = null;
  let length = null;
  let steadyLength = null;
  let seen = null;
  let textSince = started;
  let quietSince = started;
  let askedAt = started;
  let parsedAt = null;
  let readySince = null;
  let scrolled = false;
  let unfolded = 0;
  for (;;) {
    const late = Date.now() > Math.min(deadline, (parsedAt ?? deadline) + maxMs);
    try {
      const now = await page.evaluate(readText, { probe: true });
      if (now.file) return { status: now.status, final: now.final, title: now.title, file: true, text: '' };
      const net = await network();
      const at = Date.now();
      // A new document: the first look, or a site that reloaded itself after checking the browser.
      if (born !== now.born) {
        watchIdle();
        parsedAt = null;
      }
      if (now.parsed) parsedAt ??= at;
      // Live counters and tickers change a few characters forever.
      if (steadyLength === null || Math.abs(now.length - steadyLength) > steadyLength / (lively ? 20 : 200)) {
        steadyLength = now.length;
        textSince = at;
      }
      if (!net || net.seen !== seen) askedAt = at;
      if (length !== now.length || askedAt === at || net.pending > 0) quietSince = at;
      readySince = now.ready ? readySince ?? at : null;
      born = now.born;
      length = now.length;
      seen = net?.seen;
      const thin = now.length <= 300;
      const settled = now.ready ? idle.reached && at - quietSince >= (thin ? 2000 : 1000) : now.parsed && at - quietSince >= 5000;
      const longEnough = now.length <= 1000 ? Math.max(5000, steadyMs) : steadyMs;
      const busyButSteady = now.ready
        ? at - textSince >= longEnough && at - readySince >= 2000 && (at - askedAt >= 1000 || at - textSince >= 5000)
        : at - textSince >= Math.max(12000, 4 * steadyMs);
      if (now.parsed && now.folded && full && unfolded < 3 && !late) {
        unfolded += 1;
        await page.evaluate(readText, { unfold: true, deadline });
        [quietSince, textSince, parsedAt] = [Date.now(), Date.now(), parsedAt + Date.now() - at];
      } else if (now.ready && now.shortFeed && !scrolled && !thin && at - textSince >= 500) {
        // Some feeds stop after a few posts until someone scrolls.
        scrolled = true;
        quietSince = at;
        textSince = at;
        await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
      } else if (late || (!now.checking && (settled || busyButSteady))) {
        // Folded text and formulas are worth having, but must never cost the page itself.
        return await finish(full && !raw).catch(() => finish(false));
      }
    } catch (err) {
      // Some sites reload themselves once while they check the browser.
      if (late) throw err;
      if (unjam) await unjam(err);
      length = null;
      steadyLength = null;
    }
    await page.waitForTimeout(150);
  }
}

/** How much of a text is already in `other`, going by neighbouring words, which stay the same in another layout. */
function sharedWith(other) {
  const wordsOf = (text) => text.toLowerCase().match(/\p{L}+/gu) || text.match(/\d+/g) || [];
  const pairsOf = (text) => wordsOf(text).map((word, i, words) => `${words[i - 1]} ${word}`).slice(1);
  const pairs = new Set(pairsOf(other));
  const words = new Set([...wordsOf(other), ...(other.match(/\d+/g) || [])]);
  return (text) => {
    const long = wordsOf(text).length > 3;
    const [parts, known] = long ? [pairsOf(text), pairs] : [wordsOf(text), words];
    return parts.length === 0 ? 1 : parts.filter((part) => known.has(part)).length / parts.length;
  };
}

/** The lines of `text` that `other` mostly lacks. */
export function linesOnlyIn(text, other) {
  const shared = sharedWith(other);
  return [...new Set(text.split('\n'))].filter((line) => line.length >= 10 && shared(line) < 0.6);
}

const BUTTON = /^\W*(?:copy|copied|copy (?:code|link|page)|expand|collapse|share|save|sign (?:in|up)|log ?in|subscribe|menu|close|settings|play|open|edit|run|reset|clear|download|search|next|previous|back to top)\W*$/i;

/**
 * The parts of `text` whose words or numbers stand nowhere in `other`, each with the lines around it. Prices and
 * the like are short, so unlike above every line counts.
 */
export function partsOnlyIn(text, other) {
  const shared = sharedWith(other);
  const bare = (line) => line.replace(/[\s|]+/g, '');
  const known = bare(other);
  const isNew = (line) => {
    const plain = line.replace(/^[-#\s]*(?:(?:\d{1,3}|[a-z]|[ivxlc]{1,6})\. )?/i, '');
    if (bare(plain).length < 2 || known.includes(bare(plain)) || BUTTON.test(plain)) return false;
    if (/\p{L}{3}/u.test(line)) return shared(line) < 0.6;
    const number = (line.match(/\d[\d.,]*/g) || []).sort((a, b) => b.length - a.length)[0];
    return Boolean(number) && !known.includes(number);
  };
  const lines = text.split('\n').filter((line) => line.trim());
  const fresh = lines.map(isNew);
  const near = (i) => fresh.slice(Math.max(0, i - 2), i + 3).some(Boolean);
  const parts = lines.map((line, i) => (near(i) ? line : '')).join('\n').split(/\n{2,}/).map((part) => part.trim()).filter(Boolean);
  return { parts, added: lines.filter((_, i) => fresh[i]).join('\n') };
}

/** Adds text that a page holds but does not show. */
export function withHidden(shown, hidden) {
  const label = '\n\n[in the page but not on screen, such as closed sections]';
  return `${shown}${shown.includes(label) ? '' : label}\n${hidden}`;
}

const REFUSED = /blocked by network security|access denied|verify (?:that )?you are (?:a )?human|are you a robot|unusual traffic|pardon our interruption|you have been blocked/i;
const LOGIN_PATH = /\/(log-?in|sign-?in|sign_in|auth|sso|identifier|session\/new)\b/i;

export function movedToLogin(asked, landed) {
  return LOGIN_PATH.test(new URL(landed).pathname) && !LOGIN_PATH.test(new URL(asked).pathname);
}

/** What a picture of a page shows, or an error if that is only the browser's own page about a site it could not reach. */
export function judgePicture(url, seen) {
  const { verdict } = judgeBrowserPage({ url, ...seen });
  if (verdict === 'unreachable') throw new Error(`could not connect to where ${url} leads`);
  return verdict;
}

export function judgeBrowserPage(row) {
  const { password, checking, captcha, html, file, ...r } = row;
  if (file) return { ...r, verdict: r.path ? 'ok' : 'unreadable' };
  if (r.error) {
    const verdict = r.error.includes('ERR_HTTP_RESPONSE_CODE_FAILURE') ? 'error' : 'unreachable';
    return { ...r, verdict, error: r.error.split('\n')[0].slice(0, 200) };
  }
  const denied = [401, 403, 429].includes(r.status);
  if (r.final.startsWith('chrome-error:')) {
    // Helium's own error page, shown when the site sent nothing to display.
    const verdict = denied ? 'blocked' : [404, 410].includes(r.status) ? 'missing' : r.status ? 'error' : 'unreachable';
    return { ...r, final: r.url, title: undefined, text: '', verdict };
  }
  const [shown, ...folded] = r.text.split('\f');
  // Pages often repeat themselves in hidden text, for screen readers or for phones.
  const shared = sharedWith(shown);
  const hidden = [...new Set(folded)].filter((text) => shared(text) < 0.8).join('\n');
  let verdict = 'ok';
  if (checking || (captcha && shown.length < 300) || (shown.length < 1500 && (denied || REFUSED.test(shown)))) verdict = 'blocked';
  else if (movedToLogin(r.url, r.final) || (password && shown.length < 500)) verdict = 'login';
  else if (!shown && !hidden && !r.frames?.some((frame) => frame.text)) verdict = 'js';
  else if (r.status === 404 || r.status === 410) verdict = 'missing';
  else if (r.status >= 500) verdict = 'error';
  return { ...r, text: html || (hidden ? withHidden(shown, hidden) : shown), verdict };
}
