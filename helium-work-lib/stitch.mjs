import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { finished } from 'node:stream/promises';
import zlib from 'node:zlib';
import { PYTHON_BIN, WEB_PYTHON } from './config.mjs';

const STITCH_PY = `
import os, sys
from PIL import Image, ImageDraw, ImageFont

before_path = sys.argv[1]
after_path = sys.argv[2]
out_path = sys.argv[3]
before_label = sys.argv[4]
after_label = sys.argv[5]
title = sys.argv[6]
layout = sys.argv[7]
theme = sys.argv[8]

img_a = Image.open(before_path).convert("RGBA")
img_b = Image.open(after_path).convert("RGBA")

is_light = theme == "light"
bg = (245, 247, 250, 255) if is_light else (13, 15, 20, 255)
card_bg = (255, 255, 255, 255) if is_light else (22, 26, 35, 255)
border = (212, 219, 229, 255) if is_light else (46, 54, 72, 255)
text_fg = (17, 24, 39, 255) if is_light else (243, 244, 246, 255)
muted_fg = (100, 116, 139, 255) if is_light else (156, 163, 175, 255)
before_pill_bg = (254, 226, 226, 255) if is_light else (68, 28, 34, 255)
before_pill_fg = (185, 28, 28, 255) if is_light else (252, 165, 165, 255)
after_pill_bg = (220, 252, 231, 255) if is_light else (20, 62, 42, 255)
after_pill_fg = (21, 128, 61, 255) if is_light else (134, 239, 172, 255)

# Infer scale from pixel width so 1x and 2x screenshots both get crisp labels
ref_w = max(img_a.width, img_b.width)
scale = 2 if ref_w >= 1400 else 1

def load_font(px, bold=False):
    candidates = (
        [
            "/System/Library/Fonts/SFNS.ttf",
            "/System/Library/Fonts/HelveticaNeue.ttc",
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf" if bold else "/System/Library/Fonts/Supplemental/Arial.ttf",
        ]
    )
    for p in candidates:
        if os.path.exists(p):
            try:
                idx = 1 if (bold and p.endswith(".ttc")) else 0
                return ImageFont.truetype(p, px, index=idx)
            except Exception:
                try:
                    return ImageFont.truetype(p, px)
                except Exception:
                    pass
    try:
        return ImageFont.load_default(size=px)
    except Exception:
        return ImageFont.load_default()

pad = 24 * scale
gap = 24 * scale
header_h = 44 * scale
title_h = (48 * scale) if title else 0
border_w = max(1, scale)

font_title = load_font(20 * scale, bold=True)
font_label = load_font(14 * scale, bold=True)
font_dim = load_font(12 * scale, bold=False)

if layout == "stack":
    card_w = max(img_a.width, img_b.width)
    total_w = pad * 2 + card_w + border_w * 2
    total_h = (
        pad * 2
        + title_h
        + (header_h + img_a.height + border_w * 2)
        + gap
        + (header_h + img_b.height + border_w * 2)
    )
else:
    col_a_w = img_a.width
    col_b_w = img_b.width
    max_img_h = max(img_a.height, img_b.height)
    total_w = pad * 2 + col_a_w + col_b_w + gap + border_w * 4
    total_h = pad * 2 + title_h + header_h + max_img_h + border_w * 2

canvas = Image.new("RGBA", (total_w, total_h), bg)
draw = ImageDraw.Draw(canvas)

if title:
    draw.text((pad, pad + 8 * scale), title, fill=text_fg, font=font_title)

def draw_card(x, y, img, label, pill_bg, pill_fg, card_w, card_img_h):
    outer_w = card_w + border_w * 2
    outer_h = header_h + card_img_h + border_w * 2
    draw.rounded_rectangle(
        [x, y, x + outer_w - 1, y + outer_h - 1],
        radius=10 * scale,
        fill=card_bg,
        outline=border,
        width=border_w,
    )
    # Pill badge
    pill_pad_x = 10 * scale
    pill_pad_y = 4 * scale
    bbox = draw.textbbox((0, 0), label, font=font_label)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    px = x + border_w + 14 * scale
    py = y + border_w + (header_h - (th + pill_pad_y * 2)) // 2
    draw.rounded_rectangle(
        [px, py, px + tw + pill_pad_x * 2, py + th + pill_pad_y * 2],
        radius=6 * scale,
        fill=pill_bg,
    )
    draw.text((px + pill_pad_x, py + pill_pad_y - bbox[1]), label, fill=pill_fg, font=font_label)

    # Resolution note on right of header
    dim_txt = f"{img.width}x{img.height}"
    db = draw.textbbox((0, 0), dim_txt, font=font_dim)
    dw, dh = db[2] - db[0], db[3] - db[1]
    dx = x + outer_w - border_w - 14 * scale - dw
    dy = y + border_w + (header_h - dh) // 2 - db[1]
    draw.text((dx, dy), dim_txt, fill=muted_fg, font=font_dim)

    # Divider line
    line_y = y + border_w + header_h - 1
    draw.line([x + border_w, line_y, x + outer_w - border_w - 1, line_y], fill=border, width=border_w)

    # Paste image centered horizontally if narrower than card_w
    paste_x = x + border_w + (card_w - img.width) // 2
    paste_y = y + border_w + header_h
    canvas.paste(img, (paste_x, paste_y), img)

top_y = pad + title_h
if layout == "stack":
    card_w = max(img_a.width, img_b.width)
    draw_card(pad, top_y, img_a, before_label, before_pill_bg, before_pill_fg, card_w, img_a.height)
    second_y = top_y + header_h + img_a.height + border_w * 2 + gap
    draw_card(pad, second_y, img_b, after_label, after_pill_bg, after_pill_fg, card_w, img_b.height)
else:
    max_img_h = max(img_a.height, img_b.height)
    draw_card(pad, top_y, img_a, before_label, before_pill_bg, before_pill_fg, img_a.width, max_img_h)
    second_x = pad + img_a.width + border_w * 2 + gap
    draw_card(second_x, top_y, img_b, after_label, after_pill_bg, after_pill_fg, img_b.width, max_img_h)

os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
canvas.convert("RGB").save(out_path, format="PNG", optimize=True)
print(f"{total_w}x{total_h}")
`;

export function stitchBeforeAfter({
  beforePath,
  afterPath,
  outputPath,
  beforeLabel = 'BEFORE',
  afterLabel = 'AFTER',
  title = '',
  layout = 'side-by-side',
  theme = 'dark',
}) {
  if (!['side-by-side', 'stack'].includes(layout)) {
    throw new Error(`Invalid --layout "${layout}". Expected "side-by-side" or "stack".`);
  }
  const absOut = path.resolve(outputPath);
  fs.mkdirSync(path.dirname(absOut), { recursive: true });
  const dims = execFileSync(
    fs.existsSync(WEB_PYTHON) ? WEB_PYTHON : PYTHON_BIN,
    [
      '-I',
      '-c',
      STITCH_PY,
      path.resolve(beforePath),
      path.resolve(afterPath),
      absOut,
      beforeLabel,
      afterLabel,
      title,
      layout,
      theme || 'dark',
    ],
    { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] },
  ).trim();
  return { outputPath: absOut, dimensions: dims };
}

function pngParts(file) {
  const png = fs.readFileSync(file);
  const parts = [];
  for (let at = 8; at < png.length; at += 12 + png.readUInt32BE(at)) {
    parts.push({ name: png.toString('latin1', at + 4, at + 8), data: png.subarray(at + 8, at + 8 + png.readUInt32BE(at)) });
  }
  return parts;
}

/** Puts PNG pictures of the same width below each other into one, without a change to any pixel. */
export async function stackPngs(files, outputPath) {
  if (files.length === 1) {
    fs.copyFileSync(files[0], outputPath);
    return;
  }
  const [head, ...others] = pngParts(files[0]);
  const [bits, colours, , , interlaced] = head.data.subarray(8);
  const step = { 0: 1, 2: 3, 4: 2, 6: 4 }[colours];
  const stride = head.data.readUInt32BE(0) * step + 1;
  const packed = [];
  const rows = zlib.createDeflate({ level: 4 });
  rows.on('data', (chunk) => packed.push(chunk));
  let height = 0;
  for (const file of files) {
    const [own, ...rest] = pngParts(file);
    if (!step || bits !== 8 || interlaced || Buffer.compare(own.data.subarray(0, 4), head.data.subarray(0, 4)) || Buffer.compare(own.data.subarray(8), head.data.subarray(8))) {
      throw new Error('the pieces of the picture do not fit together');
    }
    const piece = zlib.inflateSync(Buffer.concat(rest.filter(({ name }) => name === 'IDAT').map(({ data }) => data)));
    // Rows are stored relative to the one above. The first of a piece had none, and what is above it now must not count.
    const [filter] = piece;
    if (filter === 3) for (let i = 1 + step; i < stride; i += 1) piece[i] += piece[i - step] >> 1;
    piece[0] = { 1: 1, 4: 1 }[filter] || 0;
    height += own.data.readUInt32BE(4);
    if (!rows.write(piece)) await new Promise((done) => { rows.once('drain', done); });
  }
  rows.end();
  await finished(rows);
  const size = Buffer.from(head.data);
  size.writeUInt32BE(height, 4);
  const chunk = (name, data) => {
    const body = Buffer.concat([Buffer.from(name, 'latin1'), data]);
    const [length, check] = [Buffer.alloc(4), Buffer.alloc(4)];
    length.writeUInt32BE(data.length);
    check.writeUInt32BE(zlib.crc32(body));
    return Buffer.concat([length, body, check]);
  };
  const about = others.filter(({ name }) => !['IDAT', 'IEND'].includes(name)).map(({ name, data }) => chunk(name, data));
  fs.writeFileSync(outputPath, Buffer.concat([Buffer.from('\x89PNG\r\n\x1a\n', 'latin1'), chunk('IHDR', size), ...about, chunk('IDAT', Buffer.concat(packed)), chunk('IEND', Buffer.alloc(0))]));
}

/** Saves what `take` photographs as one picture. It gets a function that names a file for each piece, and returns the files. */
export async function joinPieces(outputPath, take) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'hw-shot-'));
  try {
    await stackPngs(await take((n) => path.join(dir, `${n}.png`)), outputPath);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
}
