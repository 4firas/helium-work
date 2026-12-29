// The words in pictures, read by macOS Vision. Run by osascript, it takes one picture after another from stdin, each as a line of JSON with its
// file, its languages, or "" to find those out, and either its `own` height, in pixels, before it was enlarged, or 0 if it is as sharp as can be, or
// that it is so plain that looking at it `once` will do. For each it prints a JSON list with the lines on it: their text, then their left, top, right
// and bottom edge as shares of the picture's size, then their words, each with its left and right edge, how sure one can be of them, from 0 to 1, how
// far down they run from left to right, in shares of the height for one whole width, and by how many degrees to turn the picture clockwise for them to
// stand upright.
ObjC.import('AppKit');
ObjC.import('CoreImage');
ObjC.import('Vision');

const ARABIC = 'ar-SA,en-US';
const WHOLE = { left: 0, bottom: 0, width: 1, height: 1 };
const spelling = $.NSSpellChecker.sharedSpellChecker;

function isWord(text) {
  const arabic = /[\u0600-\u06ff]/.test(text);
  const plain = arabic ? text.replace(/[\u0640\u064b-\u0652]/g, '') : text === text.toUpperCase() ? text[0] + text.slice(1).toLowerCase() : text;
  const wrong = spelling.checkSpellingOfStringStartingAtLanguageWrapInSpellDocumentWithTagWordCount($(plain), 0, $(arabic ? 'ar' : 'en'), false, 0, null);
  return Number(wrong.length) === 0;
}

// Vision is less sure of words in another language than it expects, but patterns that it takes for letters hardly ever make words that exist.
function howSure(line, text) {
  const words = text.match(/[\p{L}\p{M}]{2,}/gu) ?? [];
  const real = line.confidence < 0.5 && words.some((word) => word.length > 3) && words.every(isWord);
  return real ? 0.5 : line.confidence;
}

function linesIn(picture, languages, part = WHOLE) {
  const across = (x) => part.left + x * part.width;
  const down = (y) => 1 - part.bottom - y * part.height;
  const request = $.VNRecognizeTextRequest.alloc.init;
  if (languages) request.recognitionLanguages = $(languages.split(','));
  else request.automaticallyDetectsLanguage = true;
  if (part !== WHOLE) request.regionOfInterest = $.CGRectMake(part.left, part.bottom, part.width, part.height);
  picture.performRequestsError($([request]), null);
  const lines = request.results.isNil() ? [] : ObjC.unwrap(request.results);
  return lines.map((line) => {
    const { origin, size } = line.boundingBox;
    const [from, to, below] = [line.topLeft, line.topRight, line.bottomLeft];
    const best = line.topCandidates(1).objectAtIndex(0);
    // It has no name for a dot between two factors.
    const text = ObjC.unwrap(best.string).replace(/\ufffe/g, '\u00b7');
    const words = [...text.matchAll(/\S+/g)].flatMap(({ 0: word, index }) => {
      const place = best.boundingBoxForRangeError($.NSMakeRange(index, word.length), null);
      return place.isNil() ? [] : [[word, across(place.boundingBox.origin.x), across(place.boundingBox.origin.x + place.boundingBox.size.width)]];
    });
    const tilt = ((from.y - to.y) * part.height) / ((to.x - from.x || 1e-6) * part.width);
    const edges = [across(origin.x), down(origin.y + size.height), across(origin.x + size.width), down(origin.y)];
    const isLevel = Math.abs(to.x - from.x) >= Math.abs(below.x - from.x);
    const turn = isLevel ? (to.x < from.x ? 180 : 0) : to.y > from.y ? 90 : 270;
    return { all: [text, ...edges, words, howSure(best, text), tilt, turn] };
  });
}

// Among other lines Vision takes some numbers to stand on their heads, and reads 473 as ELV. For Latin letters it also ends some with a letter that
// it does not know, as in 162,56ął.
function isDoubtful(line) {
  return isTurned(line) || /\d[\u0100-\u017f]/.test(line.all[0]);
}

function isTurned({ all }) {
  return all[8] === 180;
}

function areTurned(lines) {
  return lines.filter(isTurned).length > 0.5 * lines.length;
}

// How much of some lines is words that exist and numbers as one writes them.
function sense(lines) {
  const words = lines.flatMap((line) => line.all[0].match(/\p{L}{3,}/gu) ?? []).filter(isWord);
  const numbers = lines.flatMap((line) => line.all[0].match(/(?<=^|[\s(])[-+]?\p{Nd}+(?:[.,\u066b\u066c]?\p{Nd}+)+(?=%?\)?(?:\s|$))/gu) ?? []);
  return [...words, ...numbers].join('').length;
}

// How well lines could be read: how much sense they make, and then how sure Vision is of them.
function worth(lines) {
  return sense(lines) + lines.reduce((sum, line) => sum + line.all[6], 0) / 100;
}

// A line seen in a picture that was turned round, with its places in the picture as it was.
function turnedBack({ all: [text, left, top, right, bottom, words, sure, tilt] }) {
  return { all: [text, 1 - right, 1 - bottom, 1 - left, 1 - top, words.map(([word, a, b]) => [word, 1 - b, 1 - a]), sure, tilt, 0] };
}

function overlap(a, b) {
  const [across, down] = [Math.min(a[3], b[3]) - Math.max(a[1], b[1]), Math.min(a[4], b[4]) - Math.max(a[2], b[2])];
  return across > 0 && down > 0 ? (across * down) / Math.min((a[3] - a[1]) * (a[4] - a[2]), (b[3] - b[1]) * (b[4] - b[2])) : 0;
}

// The part of a picture that has all these lines in it.
function around(lines) {
  const edge = (n, pick) => pick(...lines.map((line) => line.all[n]));
  const [left, bottom] = [Math.max(0, edge(1, Math.min) - 0.02), Math.max(0, 1 - edge(4, Math.max) - 0.01)];
  return { left, bottom, width: Math.min(1, edge(3, Math.max) + 0.02) - left, height: Math.min(1, 1 - edge(2, Math.min) + 0.01) - bottom };
}

// The columns that lines stand in, each as the part of the picture to look at.
function columnsOf(lines) {
  const columns = [];
  for (const line of lines.toSorted((a, b) => a.all[1] - b.all[1])) {
    const last = columns.at(-1);
    if (last && line.all[1] < Math.max(...last.map((other) => other.all[3]))) last.push(line);
    else columns.push([line]);
  }
  return columns.map(around);
}

// Its letters tell Arabic apart, but once Vision knows that they are Arabic it reads them better, and above all the digits.
function isArabic(lines) {
  const text = lines.map((line) => line.all[0]).join('');
  return (text.match(/[\u0621-\u064a]/g) ?? []).length > 0.3 * (text.match(/\p{L}/gu) ?? []).length;
}

function isLatin({ all: [text] }) {
  return /[A-Za-z]{2}/.test(text) && !/[\u0600-\u06ff]/.test(text);
}

// The lines with some of them as they were seen in a closer look.
function improved(lines, wanting, closer) {
  return lines.flatMap((line) => {
    const better = wanting.includes(line) ? closer.filter((other) => overlap(line.all, other.all) > 0.5 && !isDoubtful(other)) : [];
    return better.length ? better : [line];
  });
}

const NUMBER = /^[-+(]*\p{Nd}+(?:[.,\u066b\u066c]\p{Nd}+)*%?\)?$/u;
// Either a number has one point at most, or the points before that part it into thousands.
const PLAUSIBLE = /^\p{Nd}+(?:[.,\u066b]\p{Nd}+)?%?$|^\p{Nd}{1,3}(?:([.,\u066c])\p{Nd}{3})+(?:(?!\1)[.,\u066b]\p{Nd}+)?%?$/u;

const digitsOf = ({ word }) => word.replace(/[^\p{Nd}]/gu, '');
const pointsOf = ({ word }) => word.replace(/[^.,\u066b\u066c]/gu, '');
const bare = ({ word }) => word.replace(/[^\p{Nd}.,%\u066b\u066c]/gu, '');

function isNumbers({ all: [, , , , , words] }) {
  return words.length > 0 && words.every(([word]) => NUMBER.test(word));
}

// Whether a number is the other one with something missing.
function isWithin(number, other) {
  let at = 0;
  for (const sign of other) if (sign === number[at]) at += 1;
  return at === number.length && number.length < other.length;
}

// Whether a number is only what the other one has before its point or after it.
function isCut(number, other) {
  return PLAUSIBLE.test(other) && !/[.,\u066b\u066c]/.test(number) && other.split(/[.,\u066b]/).includes(number);
}

// The reading of a number that several looks agree on, the first of them if they do not. A point is easily missed and hardly ever made up, except in
// the middle of a year. A comma can look like a point.
function agreed(readings) {
  const votes = (digits) => readings.filter((one) => digitsOf(one) === digits).length;
  let best = digitsOf(readings[0]);
  for (const other of readings.slice(1)) {
    const more = votes(digitsOf(other)) - votes(best);
    const same = readings.filter((one) => digitsOf(one) === best);
    const isBetter = same.some((one) => isCut(bare(one), bare(other))) || (pointsOf(other) && same.some((one) => isWithin(bare(other), bare(one))));
    if (more > 0 || (more === 0 && isBetter)) best = digitsOf(other);
  }
  const fitting = readings.filter((one) => digitsOf(one) === best && PLAUSIBLE.test(bare(one)));
  if (!fitting.length) return readings[0];
  const often = (one) => fitting.filter((other) => bare(other) === bare(one)).length;
  const isYear = /^(?:19|20)\d\d$/.test(best) && fitting.some((one) => !pointsOf(one));
  const rank = (one) => (isYear && pointsOf(one) && often(one) < 2 ? -1 : pointsOf(one).length + (pointsOf(one).split(',').length - 1) / 10 + often(one) / 100);
  return fitting.reduce((chosen, one) => (rank(one) > rank(chosen) ? one : chosen));
}

// A line without the words that others already have there, as the pieces that are left of it.
function withoutKnown(line, others) {
  const [, left, top, right, bottom, words, sure, tilt, turn] = line.all;
  const fall = tilt * (right - left);
  const high = Math.max(0.3 * (bottom - top), bottom - top - Math.abs(fall));
  const heights = ([, a, b]) => {
    const start = Math.max(top, Math.min(bottom - high, top + Math.max(0, -fall) + tilt * ((a + b) / 2 - left)));
    return [start, start + high];
  };
  const isKnown = (word) => {
    const [start, end] = heights(word);
    const level = others.filter(({ all: [, , a, , b] }) => Math.min(end, b) - Math.max(start, a) > 0.5 * Math.min(end - start, b - a));
    return level.some(({ all: other }) => other[5].some(([same, a, b]) => same === word[0] && Math.min(word[2], b) - Math.max(word[1], a) > 0.5 * (word[2] - word[1])));
  };
  const runs = [[]];
  for (const word of words) {
    if (!isKnown(word)) runs.at(-1).push(word);
    else if (runs.at(-1).length) runs.push([]);
  }
  if (runs[0].length === words.length) return [line];
  return runs.filter((run) => run.length).map((run) => {
    const [first, last] = [heights(run[0]), heights(run.at(-1))];
    const edges = [run[0][1], Math.min(first[0], last[0]), run.at(-1)[2], Math.max(first[1], last[1])];
    return { all: [run.map(([word]) => word).join(' '), ...edges, run, sure, tilt, turn] };
  });
}

// The lines with their numbers as several looks agree on them, and with those that only the others saw. Vision easily misses a point in small ones, a
// digit or all of it, but in another size not the same ones.
function withNumbers(lines, looks) {
  const placed = (line) => line.all[5].map(([word, left, right]) => ({ word, line, all: ['', left, line.all[2], right, line.all[4]] }));
  const seen = looks.map((look) => look.filter((line) => !isDoubtful(line)));
  const known = lines.flatMap(placed);
  const numbers = seen.map((look) => look.flatMap(placed).filter(({ word }) => NUMBER.test(word)));
  const others = numbers.flat();
  const under = new Map(others.map((other) => [other, known.filter((word) => overlap(word.all, other.all) > 0.3).toSorted((a, b) => a.all[1] - b.all[1])]));
  // Some numbers come out in two pieces, one before the point and one after it.
  const instead = new Map();
  for (const [other, parts] of under) {
    if (parts.length < 2 || !parts.every((part) => isNumbers(part.line) && !instead.has(part))) continue;
    const joined = parts.map(bare).join('');
    if (isWithin(joined, bare(other)) && PLAUSIBLE.test(bare(other))) parts.forEach((part, n) => instead.set(part, n ? null : other));
  }
  const settled = (number) => {
    const same = [number, ...numbers.flatMap((look) => {
      const here = look.filter((other) => under.get(other).length === 1 && under.get(other)[0] === number && overlap(number.all, other.all) > 0.5);
      const [first, last] = [here.reduce((a, b) => (b.all[1] < a.all[1] ? b : a), here[0]), here.reduce((a, b) => (b.all[3] > a.all[3] ? b : a), here[0])];
      if (here.length < 2) return here;
      const word = here.toSorted((a, b) => a.all[1] - b.all[1]).map((one) => one.word).join('');
      return [{ ...first, word, all: ['', first.all[1], first.all[2], last.all[3], first.all[4]] }];
    })];
    const best = agreed(same);
    // A mark beside a number can look like a minus.
    const signs = same.filter((one) => digitsOf(one) === digitsOf(best));
    const isMinus = signs.filter(({ word }) => word.startsWith('-')).length > 0.5 * signs.length;
    return { ...best, word: best.word.replace(/^-*/, isMinus ? '-' : '') };
  };
  let all = lines.flatMap((line) => {
    const words = known.filter((part) => part.line === line && instead.get(part) !== null);
    if (!words.length) return line.all[5].length ? [] : [line];
    if (line.all[0].split(/\s+/).length !== line.all[5].length) return [line];
    const better = words.map((part) => instead.get(part) ?? (NUMBER.test(part.word) ? settled(part) : part));
    const [, left, top, right, bottom, , ...rest] = line.all;
    const edges = [Math.min(left, ...better.map((word) => word.all[1])), top, Math.max(right, ...better.map((word) => word.all[3])), bottom];
    return [{ all: [better.map(({ word }) => word).join(' '), ...edges, better.map(({ word, all }) => [word, all[1], all[3]]), ...rest] }];
  });
  for (const look of seen) {
    const found = look.filter((line) => isNumbers(line) && line.all[6] >= 0.5 && covered(line, all) < 0.3);
    all = [...all, ...found.flatMap((line) => withoutKnown(line, all))];
  }
  return all;
}

// Whether a picture shows a chart, or a table with small numbers, given its own height.
function hasHardNumbers(lines, own) {
  const words = lines.flatMap((line) => line.all[5].map(([word]) => [word, line.all[4] - line.all[2]]));
  const numbers = words.filter(([word]) => NUMBER.test(word)).toSorted((a, b) => a[1] - b[1]);
  if (numbers.length < 3 || numbers.length < 0.2 * words.length) return false;
  return lines.length < 60 || (own > 0 && numbers[numbers.length >> 1][1] * own < 22);
}

// Where there is text on a picture, by another model that finds it without reading it.
function spotsOn(picture) {
  const request = $.VNDetectTextRectanglesRequest.alloc.init;
  picture.performRequestsError($([request]), null);
  const spots = request.results.isNil() ? [] : ObjC.unwrap(request.results);
  return spots.map(({ boundingBox: { origin, size } }) => ({ all: ['', origin.x, 1 - origin.y - size.height, origin.x + size.width, 1 - origin.y] }));
}

// How much of a line or a spot others take up.
function covered({ all: [, left, top, right, bottom] }, others) {
  const shared = others.map(({ all: [, a, b, c, d] }) => Math.max(0, Math.min(right, c) - Math.max(left, a)) * Math.max(0, Math.min(bottom, d) - Math.max(top, b)));
  return shared.reduce((sum, size) => sum + size, 0) / ((right - left) * (bottom - top));
}

// Whether the spots inside a level line stand above each other, so that it is several ones.
function isSeveral({ all: [, left, top, right, bottom, , , tilt] }, inside) {
  if (Math.abs(tilt) * (right - left) > 0.3 * (bottom - top)) return false;
  const heights = inside.map(({ all: [, , high, , low] }) => [high + low, low - high]).toSorted((a, b) => a[0] - b[0]);
  return heights.length > 1 && heights.at(-1)[0] - heights[0][0] > 1.6 * Math.min(heights[0][1], heights.at(-1)[1]);
}

// A line or a spot with what is around it, as the part of the picture to look at.
function near({ all: [, left, top, right, bottom] }) {
  const more = 1.5 * (bottom - top);
  const [start, low] = [Math.max(0, left - 0.05), Math.max(0, 1 - bottom - more)];
  return { left: start, bottom: low, width: Math.min(1, right + 0.05) - start, height: Math.min(1, 1 - top + more) - low };
}

// Parts of a picture, with those put together that are small enough for one closer look.
function together(parts) {
  const groups = [];
  for (const part of parts) {
    const { left, bottom, width, height } = part;
    const same = groups.find((group) => {
      const across = Math.max(left + width, group.left + group.width) - Math.min(left, group.left);
      const down = Math.max(bottom + height, group.bottom + group.height) - Math.min(bottom, group.bottom);
      return Math.max(across, down) < Math.max(0.3, width, height, group.width, group.height);
    });
    if (!same) {
      groups.push({ ...part });
      continue;
    }
    const [right, top] = [Math.max(left + width, same.left + same.width), Math.max(bottom + height, same.bottom + same.height)];
    [same.left, same.bottom] = [Math.min(left, same.left), Math.min(bottom, same.bottom)];
    [same.width, same.height] = [right - same.left, top - same.bottom];
  }
  return groups;
}

// Among many lines Vision misses some, and it takes several for one where they are small. In a closer look it does not.
function completed(lines, spots, look) {
  let all = lines;
  for (const line of lines) {
    const inside = spots.filter((spot) => covered(spot, [line]) > 0.6);
    if (!isSeveral(line, inside)) continue;
    const found = look(near(line)).filter((other) => covered(other, [line]) > 0.5);
    const others = all.filter((other) => other !== line && !found.some((better) => covered(other, [better]) > 0.5));
    const better = found.filter((other) => covered(other, others) < 0.4);
    if (better.length && inside.every((spot) => covered(spot, [...others, ...better]) > 0.5)) all = [...others, ...better];
  }
  for (const part of together(spots.filter((spot) => covered(spot, all) < 0.5).map(near))) {
    const found = look(part).filter((line) => covered(line, all) < 0.4 && line.all[6] >= 0.5 && !isDoubtful(line));
    all = [...all, ...found.flatMap((line) => withoutKnown(line, all))];
  }
  return all;
}

function pictureIn(file, orientation = 1) {
  return $.VNImageRequestHandler.alloc.initWithURLOrientationOptions($.NSURL.fileURLWithPath(file), orientation, $({}));
}

function pictureOfSize(file, scale) {
  const picture = $.CIImage.imageWithContentsOfURL($.NSURL.fileURLWithPath(file)).imageByApplyingTransform($.CGAffineTransformMakeScale(scale, scale));
  return $.VNImageRequestHandler.alloc.initWithCIImageOptions(picture, $({}));
}

// Lines that seem to stand on their heads as they are if that is a mistake. A line that is cut by the edge can be enough for Vision to think so, and
// among mere numbers it is a matter of the size. Then it says the same of the picture turned round, or it reads much more in another size.
function upright(file, languages, lines) {
  const round = linesIn(pictureIn(file, 3), languages);
  if (areTurned(round)) return worth(round) >= worth(lines) ? round.map(turnedBack) : null;
  if (sense(lines) > 0.5 * lines.map((line) => line.all[0].replace(/[^\p{L}\p{Nd}]/gu, '')).join('').length) return null;
  for (const scale of [1.1, 0.9, 1.2, 0.7, 1.7]) {
    const other = linesIn(pictureOfSize(file, scale), languages);
    if (!areTurned(other) && worth(other) > 1.5 * worth(lines)) return other;
  }
  return null;
}

function read({ file, languages: given, own, once }) {
  const picture = pictureIn(file);
  let lines = linesIn(picture, given);
  if (once) return lines.map((line) => line.all);
  const arabic = Boolean(given) || isArabic(lines);
  const languages = arabic ? given || ARABIC : '';
  if (languages !== given) lines = linesIn(picture, languages);
  // If most of it stands on its head, the picture itself does.
  const better = areTurned(lines) ? upright(file, languages, lines) : lines;
  const turned = !better;
  lines = better ?? lines;
  if (!turned) {
    const doubtful = lines.filter(isDoubtful);
    lines = improved(lines, doubtful, columnsOf(doubtful).flatMap((part) => linesIn(picture, ARABIC, part)));
  }
  // The Latin words among Arabic ones are read better, and with more certainty, by the model for them.
  const withLatin = (lines) => {
    const latin = arabic ? lines.filter(isLatin) : [];
    return latin.length ? improved(lines, latin, linesIn(picture, 'en-US', around(latin)).filter(isLatin)) : lines;
  };
  lines = withLatin(lines);
  if (!turned && hasHardNumbers(lines, own)) lines = withNumbers(lines, [0.75, 0.55].map((scale) => linesIn(pictureOfSize(file, scale), languages)));
  if (!turned) lines = completed(lines, spotsOn(picture), (part) => withLatin(linesIn(picture, languages, part)));
  return lines.map((line) => line.all);
}

function run() {
  const [input, output] = [$.NSFileHandle.fileHandleWithStandardInput, $.NSFileHandle.fileHandleWithStandardOutput];
  let waiting = '';
  for (let data = input.availableData; data.length > 0; data = input.availableData) {
    waiting += ObjC.unwrap($.NSString.alloc.initWithDataEncoding(data, $.NSUTF8StringEncoding));
    const jobs = waiting.split('\n');
    waiting = jobs.pop();
    for (const job of jobs) output.writeData($(`${JSON.stringify(read(JSON.parse(job)))}\n`).dataUsingEncoding($.NSUTF8StringEncoding));
  }
}
