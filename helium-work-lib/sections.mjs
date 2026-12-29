// Apply a view to the finished text, never to the page we cache or compare between routes.
const heading = /^ {0,3}(#{1,6})[ \t]+\S/;
const part = /^\[(?:(?:page|sheet|slide|part) \d+(?:: .+|, hidden)?|a document shown on this page: .+|embedded page(?:: .+)?|comments)\]$/;
const fence = /^ {0,3}(`{3,}|~{3,})(.*)$/;
const plain = (s) => s.normalize('NFC').toLowerCase().replace(/\s+/g, ' ').trim();

function headings(lines) {
  const marks = [];
  let open = '';
  let unit;
  for (const [at, line] of lines.entries()) {
    const edge = line.match(fence);
    if (open) {
      if (edge && edge[1].startsWith(open) && !edge[2].trim()) open = '';
    } else if (edge) open = edge[1];
    else {
      const depth = line.match(heading)?.[1].length;
      if (depth) marks.push({ at, depth, unit });
      else if (part.test(line)) {
        marks.push({ at, depth: 0 });
        unit = line;
      }
    }
  }
  return marks;
}

/** A section includes its subheadings. If both match, print the child just once. */
function sections(lines, marks, hits) {
  const out = [];
  let start;
  const finish = (end) => {
    const body = lines.slice(start.at, end).join('\n').trimEnd();
    out.push(start.unit ? `${start.unit}\n${body}` : body);
  };
  for (const mark of marks) {
    if (start && mark.depth > start.depth) continue;
    if (start) finish(mark.at);
    start = hits.has(mark) ? mark : undefined;
  }
  if (start) finish(lines.length);
  return out;
}

/** A word in the body of a long document is most useful with the page or heading and a few lines around it. */
function passages(lines, marks, matches) {
  const out = [];
  let count = 0;
  let written = -1;
  for (let m = -1; m < marks.length; m += 1) {
    const start = marks[m]?.at ?? 0;
    const end = marks[m + 1]?.at ?? lines.length;
    for (let i = start; i < end; i += 1) {
      if (!matches(lines[i])) continue;
      count += 1;
      const from = Math.max(start, i - 2);
      if (written >= 0 && from > written + 1) out.push('…');
      if (start > written && marks[m]?.unit) out.push(marks[m].unit);
      if (m >= 0 && start > written && from > start) out.push(lines[start]);
      for (let n = Math.max(written + 1, from); n < Math.min(i + 3, end); n += 1) {
        // A lone fence in the context would turn the rest of the answer into code.
        if (!fence.test(lines[n]) || matches(lines[n])) out.push(lines[n]);
        written = n;
      }
    }
  }
  return { text: out.join('\n'), count };
}

export function textView(page, { outline, filter }) {
  if ((!outline && !filter) || page.verdict !== 'ok' || !page.text) return page;
  const lines = page.text.split(/\r?\n/);
  const marks = headings(lines);
  const wanted = filter && plain(filter);
  const matches = (line) => !wanted || plain(line).includes(wanted);
  const hits = marks.filter(({ at }) => matches(lines[at]));
  let kind, count, text;
  if (outline) {
    kind = 'heading';
    count = hits.length;
    text = hits.map(({ at, unit }) => {
      const label = lines[at];
      if (filter && unit) return `${unit} ${label}`;
      if (!/^\[(?:page|slide|part) \d+/.test(label)) return label;
      let next = at + 1;
      while (next < lines.length && !lines[next].trim()) next += 1;
      const preview = lines[next]?.trim();
      if (!preview || heading.test(preview) || part.test(preview) || fence.test(preview)) return label;
      return `${label} ${preview.length > 90 ? `${preview.slice(0, 89).replace(/[\uD800-\uDBFF]$/, '')}…` : preview}`;
    }).join('\n');
  } else if (hits.length) {
    const found = sections(lines, marks, new Set(hits));
    kind = 'section';
    count = found.length;
    text = found.join('\n\n');
  } else {
    kind = 'line';
    ({ text, count } = passages(lines, marks, matches));
  }
  const what = `${count || 'no'} ${wanted ? 'matching ' : ''}${kind}${count === 1 ? '' : 's'}`;
  const summary = count || wanted ? `${what}${kind === 'line' && count ? ' with context' : ''}` : 'no headings found';
  const note = [page.note, `${summary}; ${page.text.length} characters in the full text`].filter(Boolean).join(', ');
  return { ...page, text, note, selection: { kind, count, filter, originalLength: page.text.length } };
}
