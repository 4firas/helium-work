// Local samples and a loopback server. No browser, external sites or private documents.
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { once } from 'node:events';
import { promisify } from 'node:util';
import { after, test } from 'node:test';
import { textView } from '../helium-work-lib/sections.mjs';
import { formatPage } from '../helium-work-lib/web.mjs';
import { WEB_PYTHON } from '../helium-work-lib/config.mjs';

const cli = path.resolve(import.meta.dirname, '../helium-work');
const home = fs.mkdtempSync(path.join(os.tmpdir(), 'hw-test-'));
const env = {
  ...process.env, HOME: home, HELIUM_WORK_BIN: '/nonexistent/Helium', HELIUM_WORK_BROWSE: '/nonexistent/browse',
  NO_PROXY: 'localhost,127.0.0.1', no_proxy: 'localhost,127.0.0.1',
};
after(() => fs.rmSync(home, { recursive: true, force: true }));
const run = async (...args) => (await promisify(execFile)(process.execPath, [cli, ...args], { env, timeout: 10000 })).stdout;
const select = (text, options) => textView({ text, verdict: 'ok' }, options);

test('heading selection keeps children once and skips the next section and code', () => {
  const text = '# Device\n## Size\nsmall\n```sh\n# Size of file\n```\n### Size chart\n1 mm\n## Weight\n2 g';
  assert.equal(select(text, { outline: true }).text, '# Device\n## Size\n### Size chart\n## Weight');
  assert.equal(select(text, { filter: 'size' }).text, '## Size\nsmall\n```sh\n# Size of file\n```\n### Size chart\n1 mm');
  assert.equal(select(text, { filter: 'SIZE', outline: true }).text, '## Size\n### Size chart');
  assert.equal(select('~~~\n## skip\n~~~\n# Proper', { outline: true }).text, '# Proper');
  assert.equal(select('````\n```\n# skip\n````\n# Proper', { outline: true }).text, '# Proper');
});

test('body matches keep page numbers and overlapping context only once', () => {
  const text = '[page 1]\na\nb\nc\nd\nمسقط\nمسقط\ne\n[page 2]\nhidden';
  const found = select(text, { filter: 'مسقط' });
  assert.equal(found.selection.count, 2);
  assert.equal(found.text, '[page 1]\nc\nd\nمسقط\nمسقط\ne');
  assert.equal(select(text, { outline: true }).text, '[page 1] a\n[page 2] hidden');
  assert.equal(select(text, { filter: 'page 2' }).text, '[page 2]\nhidden');
  assert.equal(select('[sheet 1: Prices]\nA | 2\n[sheet 2: Tax, hidden]\nB | 10', { filter: 'tax' }).text, '[sheet 2: Tax, hidden]\nB | 10');
  assert.equal(select('[slide 2]\n## heading\ntext', { filter: 'heading' }).text, '[slide 2]\n## heading\ntext');
  assert.equal(select('no heading here', { outline: true }).selection.count, 0);
  assert.equal(select('abc\nxyz', { filter: '.*' }).selection.count, 0);
  assert.match(select('a\nabc\nxyz', { filter: 'abc' }).text, /abc/);
  assert.equal(select('x\n# Kōbe\ny', { filter: 'Ko\u0304be' }).text, '# Kōbe\ny');
  assert.equal(select('10²³ atoms', { filter: '1023' }).selection.count, 0);
  assert.equal(select('a\n```\ncode\n```\nend', { filter: 'code' }).text, 'a\ncode\nend');
});

test('cut at an emoji boundary without a replacement character', () => {
  const r = { url: 'https://demo.invalid', via: 'http', verdict: 'ok', ms: 1, text: 'مسقط 🌙 clear sky' };
  const shown = formatPage(r, r.text.indexOf('🌙') + 1);
  assert.match(shown, /مسقط 🌙/);
  assert.doesNotMatch(shown, /\uFFFD|clear sky/);
  assert(shown.isWellFormed());
});

test('a view leaves the source, rejection and normal reads alone', () => {
  const p = Object.freeze({ text: '## Header\nactual', verdict: 'ok', note: 'from archive' });
  assert.equal(textView(p, {}), p);
  assert.match(textView(p, { outline: true }).note, /from archive/);
  assert.equal(p.text, '## Header\nactual');
  const failed = { ...p, verdict: 'blocked' };
  assert.equal(textView(failed, { filter: 'other' }), failed);
});

test('CLI: an inline document, a separate frame, a partial grid and the original bytes', async () => {
  const seen = [];
  const html = `<!doctype html><html><head><title>Rates</title></head><body><main>
    <h1>Results</h1><p>Published today</p>
    <table aria-rowcount="724" aria-label="Sales"><tr><th>Name</th><th>Value</th></tr><tr><td>Paper</td><td>2</td></tr></table>
    <table aria-rowcount="1"><tr><td>Complete</td></tr></table>
    <iframe title="Note" srcdoc="&lt;h2&gt;Formula&lt;/h2&gt;&lt;p&gt;10&lt;sup&gt;23&lt;/sup&gt; stars&lt;/p&gt;"></iframe>
    <iframe title="Other site" src="https://unvisited.example/data"></iframe>
    <iframe src="/more" title="Details"></iframe><a href="/more">Open details</a>
    <iframe title="tiny" width="1" src="/pixel"></iframe><iframe hidden src="/hidden"></iframe>
    <iframe srcdoc=""></iframe><iframe src="javascript:void(0)"></iframe>
    <iframe srcdoc="&lt;input type='password'&gt;&lt;p&gt;hidden form&lt;/p&gt;"></iframe>
    <iframe src="https://www.youtube.com/embed/aircAruvnKk"></iframe></main></body></html>`;
  const server = http.createServer((req, res) => {
    seen.push(req.url);
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
    res.end(html);
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const at = `http://127.0.0.1:${server.address().port}/article`;
  try {
    const [p] = JSON.parse(await run('read', at, '--links', '--json'));
    assert.equal(p.verdict, 'ok');
    assert.match(p.text, /\[embedded page: Note\]\n## Formula\n10\^\{23\} stars/);
    assert.match(p.text, /\[video: https:\/\/www.youtube.com\/watch/);
    assert.doesNotMatch(p.text, /hidden form/);
    assert.equal(p.frames.length, 3);
    assert.equal(p.frames.filter((f) => f.read).length, 1);
    assert.equal(p.links.filter((l) => l.url.endsWith('/more')).length, 1);
    assert.equal(p.links.filter((l) => l.url.includes('unvisited.example')).length, 1);
    assert.deepEqual(p.partialTables, [{ label: 'Sales', shown: 2, total: 724 }]);
    const shown = await run('read', at, '--filter', 'formula');
    assert.match(shown, /Note\]\n## Formula\n10\^\{23\}/);
    assert.doesNotMatch(shown, /Published today/);
    assert.match(shown, /only 2 of 724/);
    assert.match(shown, /2 embedded pages left out/);
    assert.equal(await run('read', at, '--http', '--raw'), html + '\n');
    assert.deepEqual(seen, ['/article', '/article', '/article']);
  } finally {
    server.close();
  }
});

test('CLI: saved view and rejection before any output file is touched', async () => {
  const tmp = fs.mkdtempSync(path.join(process.env.TMPDIR || os.tmpdir(), 'hw-views-'));
  const source = path.join(tmp, 'first.md'), out = path.join(tmp, 'out.txt');
  try {
    fs.writeFileSync(source, '# Prices\nFirst\n## Special\n4.30 OMR\n# Returns\n14 days\n');
    const info = await run('read', source, '--filter', 'prices', '--out', out);
    assert.match(info, /matching section/);
    const result = fs.readFileSync(out, 'utf8');
    assert.match(result, /4.30 OMR/);
    assert.doesNotMatch(result, /14 days/);
    await assert.rejects(run('read', source, '--raw', '--outline', '--out', out), /--raw/);
    await assert.rejects(run('read', source, '--filter', '   ', '--out', out), /--filter/);
    await assert.rejects(run('find', 'ignored', '--outline'), /find --read/);
    assert.equal(fs.readFileSync(out, 'utf8'), result);
    const [view, next] = JSON.parse(await run('read', source, source, '--outline', '--json'));
    assert.equal(view.selection.count, 3);
    assert.equal(next.text, view.text);
    assert.match(await run('read', source), /14 days/);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('Markdown and program files can contain a full HTML example', async () => {
  const example = '<html><body><h1>Example</h1><iframe src="/missing"></iframe></body></html>';
  const guide = path.join(home, 'example guide.md');
  const script = path.join(home, 'example.mjs');
  fs.writeFileSync(guide, `# Guide\n\`\`\`html\n${example}\n\`\`\`\n## Finish\nDone`);
  fs.writeFileSync(script, `export const html = '${example}';`);
  const [view] = JSON.parse(await run('read', guide, '--outline', '--json'));
  assert.equal(view.text, '# Guide\n## Finish');
  const [code] = JSON.parse(await run('read', script, '--json'));
  assert.equal(code.text, fs.readFileSync(script, 'utf8'));
  assert.equal(code.frames, undefined);
});

test('local feeds and rich text work without a browser', async () => {
  const feed = path.join(home, 'news.xml');
  const doc = path.join(home, 'notes.rtf');
  fs.writeFileSync(feed, '<?xml version="1.0"?><rss version="2.0"><channel><title>Local</title><item><title>First</title><link>https://example.net/item</link><description>News from Muscat</description></item></channel></rss>');
  fs.writeFileSync(doc, String.raw`{\rtf1\ansi Count: 10{\super 23} particles.}`);
  const [news, notes] = JSON.parse(await run('read', feed, doc, '--http', '--json'));
  assert.match(news.text, /## First/);
  assert.match(news.text, /News from Muscat/);
  assert.match(notes.text, /10\^\{23\} particles/);
});

test('a PDF page selection keeps the original page numbers', async () => {
  const pdf = path.join(home, 'sample.pdf');
  await promisify(execFile)(WEB_PYTHON, ['-IB', '-c', `
import sys, pymupdf
with pymupdf.open() as doc:
    for n in range(3):
        page = doc.new_page()
        page.insert_text((72, 72), f"Sample number {n + 1}: optics and physics", fontsize=18)
        page.insert_text((72, 118), f"Value {437 + n} units per sample", fontsize=14)
    doc.save(sys.argv[1])
`, pdf], { env, timeout: 10000 });
  const [p] = JSON.parse(await run('read', pdf, '--pages', '2', '--http', '--json'));
  assert.equal(p.pages, 3);
  assert.match(p.text, /\[page 2\]/);
  assert.match(p.text, /438 units/);
  assert.doesNotMatch(p.text, /437|439/);
});

test('a live session cannot be requested for anonymous or onion reads', async () => {
  await assert.rejects(run('read', 'https://example.invalid', '--live', '--anon'), /--live cannot/);
  await assert.rejects(run('eval', 'http://example.onion', '1', '--live'), /Onion pages never/);
  await assert.rejects(run('css', 'https://example.invalid', 'body', '--tor', '--live'), /--live cannot/);
  await assert.rejects(run('read', 'http://example.onion./', '--http'), /only load over tor/);
});
