import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import { createRequire } from 'node:module';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export const HOME = os.homedir();
export const HELIUM_BIN =
  process.env.HELIUM_WORK_BIN || '/Applications/Helium.app/Contents/MacOS/Helium';
export const BROWSE_BIN =
  process.env.HELIUM_WORK_BROWSE || path.join(HOME, '.local/bin/browse');
export const DEFAULT_PROFILE_DIR =
  process.env.HELIUM_WORK_PROFILE ||
  path.join(HOME, 'Library/Application Support/helium-work/profile');
export const CACHE_ROOT = path.join(HOME, 'Library/Caches/helium-work');
export const CLONES_DIR = path.join(CACHE_ROOT, 'clones');
export const DAEMON_STATE_PATH = path.join(CACHE_ROOT, 'daemon.json');
export const DAEMON_LOCK_PATH = path.join(CACHE_ROOT, 'daemon.lock');
export const DEFAULT_DAEMON_PORT = Number.parseInt(
  process.env.HELIUM_WORK_PORT || '19222',
  10,
);
// Resolve relative to the install so `hw` works from any directory.
export const WEB_PYTHON = process.env.HELIUM_WORK_PYTHON ||
  fileURLToPath(new URL('../.venv/bin/python', import.meta.url));
export const PYTHON_BIN = fs.existsSync(WEB_PYTHON) ? WEB_PYTHON : 'python3';
export const OPENSSL_BIN = fs.existsSync('/opt/homebrew/bin/openssl')
  ? '/opt/homebrew/bin/openssl'
  : 'openssl';

export const TEST_HOSTS = (process.env.HELIUM_WORK_TEST_HOSTS || '')
  .split(',').map((host) => host.trim().toLowerCase()).filter(Boolean);
export const TELEMETRY_URL_PATTERNS = [
  '**/ingest/**',
  '**/api/axiom/**',
  '**/monitoring**',
];

export const DEFAULT_CSS_PROPS = [
  'color',
  'backgroundColor',
  'borderColor',
  'fontSize',
  'fontFamily',
  'fontWeight',
  'lineHeight',
  'padding',
  'margin',
  'borderRadius',
  'display',
  'opacity',
  'boxShadow',
];

export const IGNORE_DEFAULT_ARGS = [
  '--use-mock-keychain',
  '--password-store=basic',
];

let cachedSpki = undefined;

export function ensurePrivateDir(dirPath) {
  if (fs.existsSync(dirPath)) {
    const lst = fs.lstatSync(dirPath);
    if (lst.isSymbolicLink()) {
      throw new Error(`Refusing to use symlinked directory: ${dirPath}`);
    }
    if (!lst.isDirectory()) {
      throw new Error(`Expected directory at ${dirPath}`);
    }
    if (typeof process.getuid === 'function' && lst.uid !== process.getuid()) {
      throw new Error(`Directory not owned by current user: ${dirPath}`);
    }
    fs.chmodSync(dirPath, 0o700);
    return;
  }
  fs.mkdirSync(dirPath, { recursive: true, mode: 0o700 });
  fs.chmodSync(dirPath, 0o700);
}

export function buildLoopbackEnv(baseEnv = process.env) {
  const env = { ...baseEnv };
  const existing = (env.NO_PROXY || env.no_proxy || '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
  for (const host of ['127.0.0.1', 'localhost', '::1']) {
    if (!existing.includes(host)) existing.push(host);
  }
  const joined = existing.join(',');
  env.NO_PROXY = joined;
  env.no_proxy = joined;
  return env;
}

export function applyLoopbackNoProxyToProcess() {
  const updated = buildLoopbackEnv(process.env);
  process.env.NO_PROXY = updated.NO_PROXY;
  process.env.no_proxy = updated.no_proxy;
}

export function getProxyConfig() {
  const proxyServer =
    process.env.HTTPS_PROXY ||
    process.env.https_proxy ||
    process.env.HTTP_PROXY ||
    process.env.http_proxy ||
    null;
  const certFile = process.env.SSL_CERT_FILE || null;
  return { proxyServer, certFile };
}

export function computeSpkiPin(certFile = process.env.SSL_CERT_FILE) {
  if (certFile === process.env.SSL_CERT_FILE && cachedSpki !== undefined) {
    return cachedSpki;
  }
  if (!certFile || !fs.existsSync(certFile)) {
    if (certFile === process.env.SSL_CERT_FILE) cachedSpki = null;
    return null;
  }
  const pubPem = execFileSync(
    OPENSSL_BIN,
    ['x509', '-in', certFile, '-pubkey', '-noout'],
    { stdio: ['ignore', 'pipe', 'pipe'] },
  );
  const pubDer = execFileSync(
    OPENSSL_BIN,
    ['pkey', '-pubin', '-outform', 'der'],
    { input: pubPem, stdio: ['pipe', 'pipe', 'pipe'] },
  );
  const hashBase64 = execFileSync(
    OPENSSL_BIN,
    ['dgst', '-sha256', '-binary'],
    { input: pubDer, stdio: ['pipe', 'pipe', 'pipe'] },
  ).toString('base64');

  if (!/^[A-Za-z0-9+/=]{43,44}$/.test(hashBase64)) {
    throw new Error('Computed SPKI pin has unexpected format');
  }
  if (certFile === process.env.SSL_CERT_FILE) cachedSpki = hashBase64;
  return hashBase64;
}

export function buildHeliumLaunchArgs({
  headless = true,
  spkiPin = computeSpkiPin(),
  proxyServer = getProxyConfig().proxyServer,
  remoteDebuggingPort = null,
  dpr = 1,
  extraArgs = [],
} = {}) {
  const args = [
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-background-networking',
  ];
  if (headless) {
    args.push(
      '--headless=new',
      '--disable-extensions',
      '--mute-audio',
      '--hide-scrollbars',
      // A page can be told to draw at another scale later on, but frames from other sites in it do not hear of that.
      `--force-device-scale-factor=${dpr}`,
      '--disable-background-timer-throttling',
      '--disable-backgrounding-occluded-windows',
      '--disable-renderer-backgrounding',
    );
  }
  if (remoteDebuggingPort != null) {
    args.push(
      '--remote-debugging-address=127.0.0.1',
      `--remote-debugging-port=${remoteDebuggingPort}`,
    );
  }
  if (proxyServer) {
    args.push(
      `--proxy-server=${proxyServer}`,
      '--proxy-bypass-list=localhost;127.0.0.1;[::1]',
    );
  } else if (headless && !extraArgs.some((arg) => arg.startsWith('--proxy-server='))) {
    // The Mac's own proxy setting can lead to a debugging tool, which breaks down when pages open hundreds of connections.
    args.push('--no-proxy-server');
  }
  if (spkiPin) {
    args.push(`--ignore-certificate-errors-spki-list=${spkiPin}`);
  }
  args.push(...extraArgs);
  return args;
}

export function resolvePlaywrightCorePath() {
  const override = process.env.HELIUM_WORK_PLAYWRIGHT;
  if (override) return fs.existsSync(override) ? path.resolve(override) : null;
  try {
    const req = createRequire(import.meta.url);
    return path.dirname(req.resolve('playwright-core/package.json'));
  } catch {
    return null;
  }
}

export function loadPlaywrightCore() {
  const resolved = resolvePlaywrightCorePath();
  if (!resolved) {
    throw new Error(
      'playwright-core not found. Run npm ci in the helium-work checkout or set HELIUM_WORK_PLAYWRIGHT.',
    );
  }
  const req = createRequire(import.meta.url);
  return req(resolved);
}

export function shouldBlockTelemetry(url, explicitFlag) {
  if (explicitFlag === true) return true;
  if (explicitFlag === false) return false;
  if (!url) return false;
  try {
    const parsed = new URL(url);
    const host = parsed.hostname.toLowerCase();
    return (
      TEST_HOSTS.some((name) => host === name || host.endsWith(`.${name}`)) ||
      host === 'localhost' ||
      host === '127.0.0.1'
    );
  } catch {
    return false;
  }
}

/** Width and height from a PNG's header. */
export function pngSize(file) {
  const head = Buffer.alloc(24);
  const fd = fs.openSync(file, 'r');
  fs.readSync(fd, head, 0, 24, 0);
  fs.closeSync(fd);
  return { width: head.readUInt32BE(16), height: head.readUInt32BE(20) };
}

export function parseViewport(str, mobile = false) {
  if (str) {
    const m = /^(\d{2,4})x(\d{2,4})$/i.exec(str.trim());
    if (!m) {
      throw new Error(`Invalid --viewport "${str}". Expected WxH (e.g. 1440x900).`);
    }
    return {
      width: Number.parseInt(m[1], 10),
      height: Number.parseInt(m[2], 10),
    };
  }
  return mobile ? { width: 390, height: 844 } : { width: 1440, height: 900 };
}

export function parsePositiveInt(value, name, { min = 1, max = 65535 } = {}) {
  const n = Number.parseInt(String(value), 10);
  if (!Number.isInteger(n) || String(n) !== String(value).trim() || n < min || n > max) {
    throw new Error(`Invalid ${name}: "${value}" (expected integer ${min}..${max})`);
  }
  return n;
}

export function parsePositiveFloat(value, name, { min = 0.25, max = 4 } = {}) {
  const s = String(value).trim();
  if (!/^(?:\d+(?:\.\d+)?|\.\d+)$/.test(s)) {
    throw new Error(`Invalid ${name}: "${value}" (expected number ${min}..${max})`);
  }
  const n = Number(s);
  if (!Number.isFinite(n) || n < min || n > max) {
    throw new Error(`Invalid ${name}: "${value}" (expected number ${min}..${max})`);
  }
  return n;
}

export function validateHttpUrl(rawUrl) {
  let parsed;
  try {
    parsed = new URL(rawUrl);
  } catch {
    throw new Error(`Invalid URL: "${rawUrl}"`);
  }
  if (!['http:', 'https:'].includes(parsed.protocol)) {
    throw new Error(`Unsupported URL protocol "${parsed.protocol}" in "${rawUrl}" (expected http: or https:)`);
  }
  return parsed.toString();
}

export function rgbToHex(value) {
  if (typeof value !== 'string') return null;
  const m = /^rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})(?:\s*[,/]\s*([0-9.]+))?\s*\)$/i.exec(
    value.trim(),
  );
  if (!m) return null;
  const [r, g, b] = [Number(m[1]), Number(m[2]), Number(m[3])];
  if (r > 255 || g > 255 || b > 255) return null;
  const hex =
    '#' +
    [r, g, b]
      .map((n) => n.toString(16).padStart(2, '0'))
      .join('')
      .toUpperCase();
  if (m[4] !== undefined) {
    const a = Number(m[4]);
    if (Number.isFinite(a) && a < 1) {
      const aHex = Math.round(Math.max(0, Math.min(1, a)) * 255)
        .toString(16)
        .padStart(2, '0')
        .toUpperCase();
      return `${hex}${aHex}`;
    }
  }
  return hex;
}
