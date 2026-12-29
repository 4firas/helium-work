import { execFileSync, spawn } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import {
  CACHE_ROOT,
  CLONES_DIR,
  DAEMON_LOCK_PATH,
  DAEMON_STATE_PATH,
  DEFAULT_DAEMON_PORT,
  DEFAULT_PROFILE_DIR,
  HELIUM_BIN,
  buildHeliumLaunchArgs,
  buildLoopbackEnv,
  computeSpkiPin,
  ensurePrivateDir,
  getProxyConfig,
  parsePositiveInt,
} from './config.mjs';
import {
  cloneWorkProfile,
  listCloneDirs,
  removeCloneDir,
  validateProfileDir,
} from './profile.mjs';

export function isPidAlive(pid) {
  if (!Number.isInteger(pid) || pid <= 1) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch (err) {
    return err?.code === 'EPERM';
  }
}

export function getProcessCommand(pid) {
  if (!Number.isInteger(pid) || pid <= 1) return null;
  try {
    const out = execFileSync('ps', ['-p', String(pid), '-o', 'command='], {
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore'],
    }).trim();
    return out || null;
  } catch {
    return null;
  }
}

export function isHeadlessHeliumCommand(cmd) {
  if (!cmd) return false;
  if (!cmd.startsWith(`${HELIUM_BIN} `) && cmd !== HELIUM_BIN) return false;
  // Never match a regular Helium window.
  return /(?:^|\s)--headless(?:=(?:new|old))?(?:\s|$)/.test(cmd);
}

export function extractUserDataDir(cmd) {
  if (!cmd) return null;
  const m = /(?:^|\s)--user-data-dir=(.+?)(?=\s--|$)/.exec(cmd);
  return m ? path.resolve(m[1].trim()) : null;
}

export function listHeadlessHeliumProcesses() {
  let out = '';
  try {
    out = execFileSync('ps', ['-axo', 'pid=,ppid=,etime=,command='], {
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore'],
    });
  } catch {
    return [];
  }
  const procs = [];
  for (const line of out.split('\n')) {
    const m = /^\s*(\d+)\s+(\d+)\s+(\S+)\s+(.*)$/.exec(line);
    if (!m) continue;
    const pid = Number.parseInt(m[1], 10);
    const ppid = Number.parseInt(m[2], 10);
    const etime = m[3];
    const command = m[4];
    if (!isHeadlessHeliumCommand(command)) continue;
    const portMatch = /--remote-debugging-port=(\d+)/.exec(command);
    procs.push({
      pid,
      ppid,
      etime,
      userDataDir: extractUserDataDir(command),
      debugPort: portMatch ? Number.parseInt(portMatch[1], 10) : null,
      command,
    });
  }
  return procs;
}

export function listProcessesUsingProfile(profileDir) {
  const target = path.resolve(profileDir);
  let out = '';
  try {
    out = execFileSync('ps', ['-axo', 'pid=,ppid=,command='], {
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore'],
    });
  } catch {
    return [];
  }
  const matches = [];
  for (const line of out.split('\n')) {
    const m = /^\s*(\d+)\s+(\d+)\s+(.*)$/.exec(line);
    if (!m) continue;
    const pid = Number.parseInt(m[1], 10);
    const ppid = Number.parseInt(m[2], 10);
    const command = m[3];
    if (!command.startsWith(`${HELIUM_BIN} `)) continue;
    if (extractUserDataDir(command) === target) {
      matches.push({ pid, ppid, command });
    }
  }
  return matches;
}

export async function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** Waits for cleanup work, but never longer than `ms`. Clears its timer so the process can exit at once. */
export async function settleWithin(promise, ms) {
  let timer;
  const limit = new Promise((resolve) => {
    timer = setTimeout(resolve, ms);
  });
  await Promise.race([promise.catch(() => {}), limit]);
  clearTimeout(timer);
}

export async function killHeadlessHeliumPid(pid, { expectedSubstring = null, expectedUserDataDir = null, timeoutMs = 4000 } = {}) {
  const matchesExpected = (c) => {
    if (!c || !isHeadlessHeliumCommand(c)) return false;
    if (expectedSubstring && !c.includes(expectedSubstring)) return false;
    if (expectedUserDataDir && extractUserDataDir(c) !== path.resolve(expectedUserDataDir)) return false;
    return true;
  };

  const cmd = getProcessCommand(pid);
  if (!matchesExpected(cmd)) return false;

  try {
    process.kill(pid, 'SIGTERM');
  } catch (err) {
    if (err?.code === 'ESRCH') return true;
    throw err;
  }

  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    await sleep(100);
    const nowCmd = getProcessCommand(pid);
    if (!matchesExpected(nowCmd)) return true;
  }

  // Re-verify before SIGKILL to avoid PID reuse hazards.
  const finalCmd = getProcessCommand(pid);
  if (matchesExpected(finalCmd)) {
    try {
      process.kill(pid, 'SIGKILL');
    } catch (err) {
      if (err?.code !== 'ESRCH') throw err;
    }
    await sleep(150);
  }
  return true;
}

export async function killHeadlessForCloneDir(cloneDir) {
  const target = path.resolve(cloneDir);
  const procs = listHeadlessHeliumProcesses().filter(
    (p) => p.userDataDir === target,
  );
  for (const p of procs) {
    await killHeadlessHeliumPid(p.pid, { expectedUserDataDir: target });
  }
  return procs.length;
}

export function httpGetLoopbackJson(port, urlPath, timeoutMs = 1500) {
  return new Promise((resolve, reject) => {
    const req = http.request(
      {
        host: '127.0.0.1',
        port,
        path: urlPath,
        method: 'GET',
        timeout: timeoutMs,
      },
      (res) => {
        let body = '';
        res.setEncoding('utf8');
        res.on('data', (chunk) => {
          body += chunk;
        });
        res.on('end', () => {
          if (res.statusCode !== 200) {
            reject(new Error(`HTTP ${res.statusCode} from 127.0.0.1:${port}${urlPath}`));
            return;
          }
          try {
            resolve(JSON.parse(body));
          } catch (err) {
            reject(err);
          }
        });
      },
    );
    req.on('timeout', () => {
      req.destroy(new Error(`Timeout connecting to 127.0.0.1:${port}${urlPath}`));
    });
    req.on('error', reject);
    req.end();
  });
}

export function readDaemonState() {
  if (!fs.existsSync(DAEMON_STATE_PATH)) return null;
  try {
    return JSON.parse(fs.readFileSync(DAEMON_STATE_PATH, 'utf8'));
  } catch {
    return null;
  }
}

function writeDaemonStateAtomic(state) {
  ensurePrivateDir(CACHE_ROOT);
  const tmpPath = `${DAEMON_STATE_PATH}.tmp.${process.pid}`;
  fs.writeFileSync(tmpPath, JSON.stringify(state, null, 2) + '\n', { mode: 0o600 });
  fs.chmodSync(tmpPath, 0o600);
  fs.renameSync(tmpPath, DAEMON_STATE_PATH);
}

function removeDaemonStateFile() {
  try {
    fs.unlinkSync(DAEMON_STATE_PATH);
  } catch (err) {
    if (err?.code !== 'ENOENT') throw err;
  }
}

export async function withLock(lockPath, fn) {
  ensurePrivateDir(CACHE_ROOT);
  const ownerFile = path.join(lockPath, 'owner');
  const myToken = `${process.pid}:${crypto.randomBytes(8).toString('hex')}`;
  const deadline = Date.now() + 15000;
  let acquired = false;

  while (Date.now() < deadline) {
    try {
      fs.mkdirSync(lockPath, { mode: 0o700 });
      const tmpOwner = `${ownerFile}.tmp.${process.pid}`;
      fs.writeFileSync(tmpOwner, myToken, { mode: 0o600 });
      fs.renameSync(tmpOwner, ownerFile);
      acquired = true;
      break;
    } catch (err) {
      if (err?.code !== 'EEXIST') throw err;
      // Check stale lock (empty lock dir >2s, dead owner PID, or held >30s)
      try {
        const stat = fs.statSync(lockPath);
        const ageMs = Date.now() - stat.mtimeMs;
        if (!fs.existsSync(ownerFile)) {
          if (ageMs > 2000) {
            fs.rmSync(lockPath, { recursive: true, force: true });
            continue;
          }
        } else {
          const raw = fs.readFileSync(ownerFile, 'utf8').trim();
          const ownerPid = Number.parseInt(raw.split(':')[0], 10);
          if ((Number.isInteger(ownerPid) && !isPidAlive(ownerPid)) || ageMs > 30000) {
            fs.rmSync(lockPath, { recursive: true, force: true });
            continue;
          }
        }
      } catch {
        // lock vanished, retry
      }
      await sleep(100);
    }
  }
  if (!acquired) {
    throw new Error(`Timed out waiting for lock at ${lockPath}`);
  }
  try {
    return await fn();
  } finally {
    // Only release the lock if we still own it (never remove another caller's lock).
    try {
      if (fs.existsSync(ownerFile) && fs.readFileSync(ownerFile, 'utf8').trim() === myToken) {
        fs.rmSync(lockPath, { recursive: true, force: true });
      }
    } catch {
      // ignore if already gone
    }
  }
}

const withDaemonLock = (fn) => withLock(DAEMON_LOCK_PATH, fn);

export async function getDaemonStatus() {
  const state = readDaemonState();
  if (!state) {
    return { running: false, healthy: false, stale: false, state: null };
  }
  const cmd = getProcessCommand(state.pid);
  const pidMatches = Boolean(cmd && isHeadlessHeliumCommand(cmd) && state.userDataDir &&
    extractUserDataDir(cmd) === path.resolve(state.userDataDir) && cmd.includes(`--remote-debugging-port=${state.port}`));
  if (!pidMatches) {
    return { running: false, healthy: false, stale: true, state };
  }
  try {
    const version = await httpGetLoopbackJson(state.port, '/json/version', 1500);
    const { proxyServer } = getProxyConfig();
    const spkiPin = computeSpkiPin();
    const envMatches =
      (state.proxyServer || null) === (proxyServer || null) &&
      (state.spkiPin || null) === (spkiPin || null);
    return {
      running: true,
      healthy: true,
      stale: false,
      envMatches,
      pid: state.pid,
      port: state.port,
      wsEndpoint: version.webSocketDebuggerUrl || state.wsEndpoint,
      browserUrl: `http://127.0.0.1:${state.port}`,
      browserVersion: version.Browser || null,
      userDataDir: state.userDataDir,
      isClone: Boolean(state.isClone),
      sourceProfile: state.sourceProfile || null,
      startedAt: state.startedAt,
      proxyActive: Boolean(state.proxyServer),
      spkiActive: Boolean(state.spkiPin),
    };
  } catch (err) {
    return {
      running: true,
      healthy: false,
      stale: false,
      pid: state.pid,
      port: state.port,
      error: err?.message || String(err),
      state,
    };
  }
}

export async function startDaemon({
  port = DEFAULT_DAEMON_PORT,
  profileDir = DEFAULT_PROFILE_DIR,
  master = false,
} = {}) {
  const validPort = parsePositiveInt(port, '--port', { min: 1024, max: 65535 });
  return withDaemonLock(async () => {
    const current = await getDaemonStatus();
    if (current.running && current.healthy) {
      if (current.port === validPort && current.envMatches && Boolean(current.isClone) === !master) {
        return { ...current, alreadyRunning: true };
      }
      throw new Error(
        `Daemon already running (pid ${current.pid}, port ${current.port}, envMatches=${current.envMatches}). Run \`helium-work daemon stop\` first.`,
      );
    }
    if (current.running && !current.healthy) {
      throw new Error(
        `Daemon pid ${current.pid} (port ${current.port}) is running but unhealthy (${current.error || 'CDP unresponsive'}). Run \`helium-work daemon stop\` or \`helium-work prune --all\` first.`,
      );
    }
    if (current.stale) {
      if (current.state?.isClone && current.state?.userDataDir) {
        try {
          removeCloneDir(current.state.userDataDir);
        } catch {
          // ignore
        }
      }
      removeDaemonStateFile();
    }

    const sourceProfile = validateProfileDir(profileDir, { create: master });
    let userDataDir;
    let isClone = !master;
    if (master) {
      const holders = listProcessesUsingProfile(sourceProfile);
      if (holders.length > 0) {
        throw new Error(
          `Master profile is already in use by PID ${holders.map((h) => h.pid).join(', ')}. Omit --master to launch a parallel-safe clone instead.`,
        );
      }
      userDataDir = sourceProfile;
    } else {
      userDataDir = cloneWorkProfile(sourceProfile, { prefix: 'daemon' });
    }

    const { proxyServer } = getProxyConfig();
    const spkiPin = computeSpkiPin();
    const args = buildHeliumLaunchArgs({
      headless: true,
      spkiPin,
      proxyServer,
      remoteDebuggingPort: validPort,
      dpr: 2,
      extraArgs: [`--user-data-dir=${userDataDir}`],
    });

    let child;
    try {
      child = spawn(HELIUM_BIN, args, {
        detached: true,
        stdio: 'ignore',
        env: buildLoopbackEnv(process.env),
      });
      child.unref();

      const deadline = Date.now() + 12000;
      let version = null;
      while (Date.now() < deadline) {
        if (!isPidAlive(child.pid)) {
          throw new Error(`Headless Helium exited prematurely during daemon startup (port ${validPort}).`);
        }
        try {
          version = await httpGetLoopbackJson(validPort, '/json/version', 600);
          if (version?.webSocketDebuggerUrl) break;
        } catch {
          // waiting for CDP socket
        }
        await sleep(150);
      }

      if (!version?.webSocketDebuggerUrl) {
        throw new Error(`Timed out waiting for headless Helium CDP on 127.0.0.1:${validPort}`);
      }

      const state = {
        pid: child.pid,
        port: validPort,
        wsEndpoint: version.webSocketDebuggerUrl,
        browserUrl: `http://127.0.0.1:${validPort}`,
        userDataDir,
        isClone,
        sourceProfile,
        proxyServer: proxyServer || null,
        spkiPin: spkiPin || null,
        startedAt: new Date().toISOString(),
      };
      writeDaemonStateAtomic(state);
      return {
        running: true,
        healthy: true,
        envMatches: true,
        alreadyRunning: false,
        browserVersion: version.Browser || null,
        ...state,
      };
    } catch (err) {
      if (child?.pid) {
        await killHeadlessHeliumPid(child.pid).catch(() => {});
      }
      if (isClone) {
        try {
          removeCloneDir(userDataDir);
        } catch {
          // ignore
        }
      }
      throw err;
    }
  });
}

export async function stopDaemon() {
  return withDaemonLock(async () => {
    const state = readDaemonState();
    if (!state) {
      return { stopped: false, reason: 'Daemon is not running.' };
    }
    const killed = state.userDataDir && await killHeadlessHeliumPid(state.pid, {
      expectedSubstring: `--remote-debugging-port=${state.port}`,
      expectedUserDataDir: state.userDataDir,
    });
    let removedClone = false;
    if (state.isClone && state.userDataDir) {
      try {
        removedClone = removeCloneDir(state.userDataDir);
      } catch {
        // ignore
      }
    }
    removeDaemonStateFile();
    return {
      stopped: true,
      killed,
      pid: state.pid,
      port: state.port,
      removedClone,
    };
  });
}

export async function pruneOrphans({ dryRun = false, includeAllDaemon = false } = {}) {
  const daemonStatus = await getDaemonStatus();
  const protectedPid =
    !includeAllDaemon && daemonStatus.running && daemonStatus.healthy
      ? daemonStatus.pid
      : null;
  const protectedCloneDir =
    !includeAllDaemon && daemonStatus.running && daemonStatus.healthy && daemonStatus.isClone
      ? path.resolve(daemonStatus.userDataDir)
      : null;

  const daemonPid = daemonStatus.pid || daemonStatus.state?.pid || null;
  const daemonIsClone = daemonStatus.isClone ?? Boolean(daemonStatus.state?.isClone);
  const daemonUserDataDir = daemonStatus.userDataDir || daemonStatus.state?.userDataDir || null;
  const orphanProcs = listHeadlessHeliumProcesses().filter((p) => {
    if (p.ppid !== 1 || p.pid === protectedPid || !p.userDataDir) return false;
    if (daemonStatus.running && p.pid === daemonPid && p.userDataDir === daemonUserDataDir) return true;
    return isManagedClone(p.userDataDir);
  });

  let killedDaemon = false;
  const killedProcs = [];
  for (const p of orphanProcs) {
    if (daemonPid && p.pid === daemonPid) {
      killedDaemon = true;
    }
    if (!dryRun) {
      const ok = await killHeadlessHeliumPid(p.pid, { expectedUserDataDir: p.userDataDir });
      killedProcs.push({ pid: p.pid, ppid: p.ppid, etime: p.etime, userDataDir: p.userDataDir, killed: ok });
    } else {
      killedProcs.push({ pid: p.pid, ppid: p.ppid, etime: p.etime, userDataDir: p.userDataDir, wouldKill: true });
    }
  }

  // Re-scan active headless dirs after killing orphans
  const activeDirs = new Set(
    listHeadlessHeliumProcesses()
      .map((p) => (p.userDataDir ? path.resolve(p.userDataDir) : null))
      .filter(Boolean),
  );
  if (protectedCloneDir) activeDirs.add(protectedCloneDir);

  const staleClones = [];
  for (const dir of listCloneDirs()) {
    const resolved = path.resolve(dir.path);
    if (!isManagedClone(resolved) || activeDirs.has(resolved)) continue;
    const isKilledDaemonClone =
      killedDaemon &&
      daemonIsClone &&
      daemonUserDataDir &&
      path.resolve(daemonUserDataDir) === resolved;
    const ownerAlive = dir.ownerPid ? isPidAlive(dir.ownerPid) : false;
    // Keep very fresh (<60s) clones whose owner PID is still alive (unless we just killed the daemon owning it)
    if (!isKilledDaemonClone && ownerAlive && Date.now() - dir.mtimeMs < 60000) continue;
    if (isKilledDaemonClone || !ownerAlive || Date.now() - dir.mtimeMs > 300000) {
      if (!dryRun) {
        removeCloneDir(resolved);
        staleClones.push({ path: resolved, removed: true });
      } else {
        staleClones.push({ path: resolved, wouldRemove: true });
      }
    }
  }

  let removedStaleDaemonState = false;
  if (daemonStatus.stale || killedDaemon) {
    if (!dryRun) {
      removeDaemonStateFile();
      removedStaleDaemonState = true;
    } else {
      removedStaleDaemonState = true;
    }
  }

  return {
    dryRun,
    protectedDaemonPid: protectedPid,
    orphansFound: orphanProcs.length,
    orphans: killedProcs,
    staleClonesFound: staleClones.length,
    staleClones,
    removedStaleDaemonState,
  };
}

export function isManagedClone(dir) {
  return path.dirname(path.resolve(dir)) === path.resolve(CLONES_DIR) &&
    /^(?:anon|run|daemon)-\d+-[0-9a-f]{12}$/.test(path.basename(dir));
}
