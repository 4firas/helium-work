import { spawn } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import net from 'node:net';
import path from 'node:path';
import { CACHE_ROOT, ensurePrivateDir } from './config.mjs';
import { getProcessCommand, sleep, withLock } from './process.mjs';

export const TOR_PORT = 9050;
const TOR_BIN = ['/opt/homebrew/bin/tor', '/usr/local/bin/tor'].find((p) => fs.existsSync(p)) || null;
const TOR_DIR = path.join(CACHE_ROOT, 'tor');
const LOG_PATH = path.join(TOR_DIR, 'notice.log');
const PID_PATH = path.join(TOR_DIR, 'supervisor.pid');
const STAMP_PATH = path.join(TOR_DIR, 'last-used');
const IDENTITY_PATH = path.join(TOR_DIR, 'identity');
const IDLE_SECONDS = Number.parseInt(process.env.HELIUM_WORK_TOR_IDLE || '900', 10);
const MARKER = 'helium-work-tor';

// Owns the tor process and ends it once nothing has touched the stamp file for a while.
// __OwningControllerProcess makes tor exit by itself if this shell is ever killed outright.
const SUPERVISOR = `
"$1" -f "$2/torrc" --__OwningControllerProcess $$ >"$2/notice.log" 2>&1 &
tor=$!
trap 'kill $tor 2>/dev/null' TERM INT
while /bin/sleep 10 && kill -0 $$ 2>/dev/null; do
  last=$(/usr/bin/stat -f %m "$2/last-used" 2>/dev/null || echo 0)
  [ $(( $(/bin/date +%s) - last )) -ge "$3" ] && { kill $tor; exit; }
done &
watch=$!
wait $tor
wait $tor 2>/dev/null
kill $watch 2>/dev/null
`;

export function isOnionUrl(url) {
  try {
    return new URL(url).hostname.toLowerCase().replace(/\.+$/, '').endsWith('.onion');
  } catch {
    return false;
  }
}

function touchStamp() {
  ensurePrivateDir(CACHE_ROOT);
  ensurePrivateDir(TOR_DIR);
  fs.writeFileSync(STAMP_PATH, '', { mode: 0o600 });
}

function supervisorPid() {
  try {
    const pid = Number.parseInt(fs.readFileSync(PID_PATH, 'utf8'), 10);
    return getProcessCommand(pid)?.includes(MARKER) ? pid : null;
  } catch {
    return null;
  }
}

function bootstrap() {
  try {
    const seen = [...fs.readFileSync(LOG_PATH, 'utf8').matchAll(/Bootstrapped (\d+)%[^:]*: (.*)/g)];
    const last = seen[seen.length - 1];
    return last ? { percent: Number(last[1]), stage: last[2] } : { percent: 0, stage: 'starting' };
  } catch {
    return { percent: 0, stage: 'starting' };
  }
}

function lastComplaint() {
  try {
    const lines = fs.readFileSync(LOG_PATH, 'utf8').split('\n').filter((l) => /\[(warn|err)\]/.test(l));
    return lines.pop()?.replace(/^.*?\[(warn|err)\]\s*/, '') || 'no reason given';
  } catch {
    return 'no log';
  }
}

function portOpen() {
  return new Promise((resolve) => {
    const socket = net.connect({ host: '127.0.0.1', port: TOR_PORT });
    const done = (ok) => {
      socket.destroy();
      resolve(ok);
    };
    socket.setTimeout(500, () => done(false));
    socket.once('connect', () => done(true));
    socket.once('error', () => done(false));
  });
}

export async function getTorStatus() {
  const pid = supervisorPid();
  const open = await portOpen();
  const { percent, stage } = pid ? bootstrap() : { percent: open ? 100 : 0, stage: null };
  let idleSeconds = null;
  if (pid) idleSeconds = Math.round((Date.now() - fs.statSync(STAMP_PATH).mtimeMs) / 1000);
  return {
    installed: Boolean(TOR_BIN),
    running: Boolean(pid) || open,
    managed: Boolean(pid),
    ready: open && percent === 100,
    percent,
    stage,
    pid,
    idleSeconds,
    stopsAfterSeconds: IDLE_SECONDS,
  };
}

/** Starts tor if needed and waits until it can carry traffic. Reuses any tor already on the port. */
export async function ensureTor({ timeoutMs = 90000 } = {}) {
  touchStamp();
  let status = await getTorStatus();
  if (status.ready) return status;
  if (!TOR_BIN) throw new Error('tor is not installed (brew install tor).');

  await withLock(path.join(CACHE_ROOT, 'tor.lock'), async () => {
    if (supervisorPid() || (await portOpen())) return;
    fs.rmSync(LOG_PATH, { force: true });
    fs.writeFileSync(
      path.join(TOR_DIR, 'torrc'),
      `SocksPort 127.0.0.1:${TOR_PORT}\nDataDirectory ${TOR_DIR}/data\nClientOnly 1\nLog notice stdout\n`,
      { mode: 0o600 },
    );
    const child = spawn(
      '/bin/sh',
      ['-c', SUPERVISOR, MARKER, TOR_BIN, TOR_DIR, String(IDLE_SECONDS)],
      { detached: true, stdio: 'ignore' },
    );
    child.unref();
    fs.writeFileSync(PID_PATH, String(child.pid), { mode: 0o600 });
  });

  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    status = await getTorStatus();
    if (status.ready) return status;
    if (!status.running) throw new Error(`tor could not start: ${lastComplaint()}`);
    await sleep(100);
  }
  throw new Error(`tor is stuck at ${status.percent}% (${status.stage}). This network may be blocking it.`);
}

export async function stopTor() {
  const pid = supervisorPid();
  if (!pid) return { stopped: false, reason: (await portOpen()) ? 'That tor was not started by helium-work.' : 'tor is not running.' };
  process.kill(pid, 'SIGTERM');
  const deadline = Date.now() + 8000;
  while (Date.now() < deadline && getProcessCommand(pid)?.includes(MARKER)) await sleep(100);
  fs.rmSync(PID_PATH, { force: true });
  return { stopped: !(await portOpen()), pid };
}

/** Mixed into every SOCKS login, so changing it moves every site onto a fresh circuit. */
export function torIdentity({ renew = false } = {}) {
  touchStamp();
  if (renew || !fs.existsSync(IDENTITY_PATH)) {
    fs.writeFileSync(IDENTITY_PATH, crypto.randomBytes(8).toString('hex'), { mode: 0o600 });
  }
  return fs.readFileSync(IDENTITY_PATH, 'utf8');
}

/** Puts everything a headless Helium does inside tor: DNS, WebRTC, and requests a page aims at this Mac. */
export function torBrowserArgs(url) {
  const args = [
    `--proxy-server=socks5://127.0.0.1:${TOR_PORT}`,
    '--proxy-bypass-list=<-loopback>',
    '--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1',
    '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
    '--webrtc-ip-handling-policy=disable_non_proxied_udp',
    '--dns-prefetch-disable',
    '--disable-quic',
  ];
  // Most onion sites are http only, and the onion connection is already encrypted end to end.
  // Everywhere else an exit node could tamper with http, so Helium's own https-first rules stay on.
  if (isOnionUrl(url)) args.push('--disable-features=HttpsUpgrades,HttpsFirstBalancedMode,HttpsFirstBalancedModeAutoEnable,HttpsFirstModeV2');
  return args;
}
