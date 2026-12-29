"""The lines that a PDF's own fonts draw. The file only says where each drawing is put and how much room it takes."""
from functools import lru_cache

import pymupdf
from pymupdf import mupdf


def fonts_on(doc, pages):
    """The fonts of some pages by name. A file can have several by one name, each only with some of the letters."""
    found = {}
    for page in pages:
        for xref, _, _, name, *_ in doc.get_page_fonts(page):
            # Elsewhere longer names are cut off there.
            found.setdefault(name[:31].split("+")[-1], {})[xref] = None
    return found


BLACK = mupdf.new_floats(1)
mupdf.floats_setitem(BLACK, 0, 0.0)


@lru_cache(500)
def load(doc, xref):
    body = doc.extract_font(xref)[3]
    return pymupdf.Font(fontbuffer=body).this if body else None


def lines_of(doc, xref, drawing):
    """The lines of a drawing and the box around them, as far as there are any."""
    font = load(doc, xref) if drawing >= 0 else None
    path = font and mupdf.fz_outline_glyph(font, drawing, mupdf.FzMatrix())
    bounds = path and path.m_internal and mupdf.fz_bound_path(path, mupdf.FzStrokeState(None), mupdf.FzMatrix())
    return path, bounds if bounds and bounds.x0 < bounds.x1 and bounds.y0 < bounds.y1 else None


@lru_cache(5000)
def outline(doc, xref, drawing):
    """From where to where a drawing reaches, or nothing if there are no lines in it, and how much room it takes, all in letter heights. If the
    file does not have the font itself, there is nothing at all."""
    font = load(doc, xref)
    if not font:
        return None
    _, bounds = lines_of(doc, xref, drawing)
    return (bounds.x0, bounds.x1) if bounds else (), mupdf.fz_advance_glyph(font, drawing, 0)


@lru_cache(5000)
def height(doc, xref, drawing):
    """How high the ink of a drawing is, in letter heights, or 0 if that cannot be told."""
    _, bounds = lines_of(doc, xref, drawing)
    return bounds.y1 - bounds.y0 if bounds else 0


@lru_cache(5000)
def opens(doc, xref, drawing):
    """Whether a bracket is drawn as (, whose middle is further left than its ends, or nothing if that cannot be told."""
    path, bounds = lines_of(doc, xref, drawing)
    if not bounds:
        return None
    wide, high = 16, 30
    across, down = wide / (bounds.x1 - bounds.x0), high / (bounds.y1 - bounds.y0)
    picture = mupdf.fz_new_pixmap_with_bbox(mupdf.fz_device_gray(), mupdf.FzIrect(0, 0, wide, high), mupdf.FzSeparations(), 0)
    mupdf.fz_clear_pixmap_with_value(picture, 255)
    device = mupdf.fz_new_draw_device(mupdf.FzMatrix(across, 0, 0, down, -bounds.x0 * across, -bounds.y0 * down), picture)
    mupdf.fz_fill_path(device, path, 0, mupdf.FzMatrix(), mupdf.fz_device_gray(), BLACK, 1, mupdf.FzColorParams())
    mupdf.fz_close_device(device)
    shades = bytes(mupdf.fz_pixmap_samples_memoryview(picture))

    def middle(rows):
        ink = [sum(255 - shades[row * wide + place] for row in rows) for place in range(wide)]
        return sum(place * amount for place, amount in enumerate(ink)) / max(1, sum(ink))

    further = middle([0, 1, 2, high - 3, high - 2, high - 1]) - middle(range(high // 2 - 3, high // 2 + 3))
    return further > 0 if abs(further) > 1 else None


def as_wide(doc, xrefs, drawing, width):
    """Those of several fonts by one name in which a drawing is as wide as on the page, or all if that is not known or none fits."""
    fitting = [xref for xref in xrefs if width and drawing >= 0 and load(doc, xref) and abs(mupdf.fz_advance_glyph(load(doc, xref), drawing, 0) - width) < 0.01]
    return fitting or [*xrefs]


def name_of(doc, xrefs, drawing):
    """What the first of some fonts that has a drawing calls it."""
    names = (mupdf.fz_get_glyph_name2(font, drawing) for xref in xrefs if (font := load(doc, xref)))
    return next(filter(None, names), "")
