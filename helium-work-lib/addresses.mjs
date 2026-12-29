// What to ask a site for instead of the page at an address, as that page shows only part of what it is there for.

// A browser has no text to give for these, and opening one could drop a file into Downloads.
const FILES = /\.(pdf|zip|t?gz|7z|rar|dmg|pkg|exe|msi|apk|iso|csv|xls[xmb]?|do[ct][xm]?|pp[ts][xm]?|od[tsp]|rtf|epub|mobi|fb2|cbz|o?xps|eml|msg|mht(?:ml)?|jpe?g|png|gif|webp|avif|heic|tiff?|bmp|mp[34]|m4[av]|mov|webm|wav)$/i;
// Whatever is at such an address may be a file as well.
const MAYBE_FILES = /(?:^|[/.?&=])(?:pdf|pdfdirect|pdfft|downloads?|attachments?|export|getfile|delivery|printable)(?:$|[/.?&=])/i;
// Endings of other files that no site has either.
const TEXTS = /\.(txt|html?|json|xml|svg|log|tsv|ya?ml|css|jsx?|tsx?|ipynb)$/i;
// GitHub shows these as a page with links, and all of it. Of code it only shows what fits a screen or two.
const SHOWN_WHOLE = /\.(md|markdown|rst|adoc|asciidoc|org|textile|rdoc|mediawiki|creole|pod)$/i;
// These only pass people on to the address they hold, often by way of a page that asks first.
const PASSES_ON = new RegExp('^(?:(?:www\\.)?google\\.[a-z.]{2,6}/url|lm?\\.(?:facebook|instagram|messenger)\\.com/(?:l\\.php)?|(?:www\\.|m\\.)?youtube\\.com/redirect|[\\w.-]+\\.safelinks\\.protection\\.outlook\\.com/.*|' +
  'out\\.reddit\\.com/.*|steamcommunity\\.com/linkfilter/?|(?:www\\.)?linkedin\\.com/(?:redir/redirect|safety/go)/?|(?:www\\.|m\\.)?vk\\.com/away(?:\\.php)?|slack-redir\\.net/link|(?:\\w+\\.)?duckduckgo\\.com/l/?|disq\\.us/url|t\\.umblr\\.com/redirect)$');
const GOOGLE_FILE = /^\/(document|presentation|spreadsheets)\/(?:u\/\d+\/)?d\/(?!e\/)([\w-]+)/;

export function isFileName(name) {
  return FILES.test(name) || TEXTS.test(name);
}

/** Whether an address looks like that of a file rather than a page. */
export function namesFile(url) {
  return FILES.test(new URL(url).pathname);
}

/** Whether an address may be that of a file although it is not named like one. */
export function mayBeFile(url) {
  const { pathname, search } = new URL(url);
  return !namesFile(url) && MAYBE_FILES.test(pathname + search);
}

/** Where an address really leads, if it only passes people on and says where to. */
export function passedOn(url) {
  const at = URL.canParse(url) ? new URL(url) : null;
  const to = at && PASSES_ON.test(at.hostname + at.pathname) && ['q', 'url', 'u', 'to', 'uddg', 'z'].map((name) => at.searchParams.get(name) || '').find((held) => /^https?:/i.test(held) && URL.canParse(held));
  return to ? passedOn(new URL(to).href) : url;
}

function driveFile(id, key) {
  return `https://drive.usercontent.google.com/download?id=${id}&export=download&confirm=t${key ? `&resourcekey=${key}` : ''}`;
}

/**
 * The file behind a page that only shows it, or part of it, if there is one: its address as `file`, and what to say about it as `note`.
 * `lines` are those of a text that the address points at.
 */
export function fileBehind(url) {
  const at = new URL(url);
  const { hostname: host, pathname, searchParams: asked, hash } = at;
  const asFile = (file, more) => ({ file: String(file), ...more });
  const withPath = (from, to) => {
    const other = new URL(url);
    other.pathname = pathname.replace(from, to);
    return other;
  };
  const lines = hash.match(/^#L(\d+)(?:C\d+)?(?:-L?(\d+))?/)?.slice(1).filter(Boolean).map(Number);
  if (host === 'docs.google.com') {
    const [, kind, id] = pathname.match(GOOGLE_FILE) || [];
    const root = `https://docs.google.com/${kind}/d/${id}/export`;
    if (kind === 'document') return asFile(`${root}?format=docx`);
    if (kind === 'presentation') return asFile(`${root}/pptx`);
    // Google puts gid=0 into every address, so only another number means one certain sheet.
    const gid = url.match(/[#?&]gid=(\d+)/)?.[1];
    if (kind) return asFile(`${root}?format=xlsx${Number(gid) ? `&gid=${gid}` : ''}`, Number(gid) ? { note: 'only the sheet that this address names, without its gid it gives all' } : {});
    if (/^\/(viewer|gview|viewerng\/viewer)$/.test(pathname) && /^https?:/.test(asked.get('url') || '')) return asFile(asked.get('url'));
  }
  if (host === 'drive.google.com') {
    const id = pathname.match(/^\/file\/(?:u\/\d+\/)?d\/([\w-]+)/)?.[1] || (/^\/(?:u\/\d+\/)?(open|uc)$/.test(pathname) && asked.get('id'));
    if (id) return asFile(driveFile(id, asked.get('resourcekey')));
  }
  if (host === 'github.com' && /^\/[^/]+\/[^/]+\/blob\/./.test(pathname) && !SHOWN_WHOLE.test(pathname)) return asFile(withPath('/blob/', '/raw/'), { lines });
  if (/^\/.+\/-\/blob\/./.test(pathname) && !SHOWN_WHOLE.test(pathname)) return asFile(withPath('/-/blob/', '/-/raw/'), { lines });
  if (host === 'huggingface.co' && /^\/[^/]+\/.+\/blob\/./.test(pathname)) return asFile(withPath('/blob/', '/resolve/'), { lines });
  if (/^(www\.)?dropbox\.com$/.test(host) && /^\/(s|scl\/fi)\//.test(pathname)) {
    at.searchParams.set('dl', '1');
    return asFile(at);
  }
  if (host.endsWith('.sharepoint.com') && /^\/:[bwxpu]:\//.test(pathname)) {
    at.searchParams.set('download', '1');
    return asFile(at);
  }
  if (host === 'view.officeapps.live.com' && /^https?:/.test(asked.get('src') || '')) return asFile(asked.get('src'));
  if (/\/viewer\.html?$/.test(pathname) && asked.get('file')) return asFile(new URL(asked.get('file'), url));
  return null;
}

/** Google draws its editors on a canvas, so their pages hold menus but no content. These views do, and one of a folder has the addresses of its files. */
export function readableUrl(url) {
  const { hostname: host, pathname, searchParams: asked } = new URL(url);
  const [, kind, id] = (host === 'docs.google.com' && pathname.match(GOOGLE_FILE)) || [];
  if (kind === 'document') return `https://docs.google.com/document/d/${id}/mobilebasic`;
  if (kind === 'presentation') return `https://docs.google.com/presentation/d/${id}/htmlpresent`;
  if (kind) {
    const gid = url.match(/[#?&]gid=(\d+)/)?.[1];
    return `https://docs.google.com/spreadsheets/d/${id}/gviz/tq?tqx=out:html${gid ? `&gid=${gid}` : ''}`;
  }
  const folder = host === 'drive.google.com' && (pathname.match(/^\/drive\/(?:u\/\d+\/)?folders\/([\w-]+)/)?.[1] || (pathname === '/folderview' && asked.get('id')));
  return folder ? `https://drive.google.com/embeddedfolderview?id=${folder}${asked.get('resourcekey') ? `&resourcekey=${asked.get('resourcekey')}` : ''}#list` : url;
}

/** Pages that need no browser if a plain request brings anything: views without JavaScript, open to everybody who may see the file, and copies of old pages. */
export function isPlainView(url) {
  return /^https?:\/\/(docs\.google\.com\/\w+\/d\/[\w-]+\/(mobilebasic|htmlpresent|gviz\/tq)|drive\.google\.com\/embeddedfolderview|web\.archive\.org\/web)\b/.test(url);
}

/** Where the addresses are what a page is there for. */
export function isIndex(url) {
  return url.startsWith('https://drive.google.com/embeddedfolderview?');
}
