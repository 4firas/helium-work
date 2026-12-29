import { execFileSync } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import {
  CLONES_DIR,
  DEFAULT_PROFILE_DIR,
  PYTHON_BIN,
  ensurePrivateDir,
} from './config.mjs';

const SKIP_COPY_NAMES = new Set([
  'LOCK',
  'LOG',
  'LOG.old',
  'SingletonLock',
  'SingletonCookie',
  'SingletonSocket',
]);

export function validateProfileDir(profileDir = DEFAULT_PROFILE_DIR, { create = false } = {}) {
  const resolved = path.resolve(profileDir);
  if (fs.existsSync(resolved)) {
    const lst = fs.lstatSync(resolved);
    if (lst.isSymbolicLink()) {
      throw new Error(`Refusing symlinked profile directory: ${resolved}`);
    }
    if (!lst.isDirectory()) {
      throw new Error(`Profile path is not a directory: ${resolved}`);
    }
    if (typeof process.getuid === 'function' && lst.uid !== process.getuid()) {
      throw new Error(`Profile directory is not owned by current user: ${resolved}`);
    }
    return resolved;
  }
  if (!create) {
    return resolved;
  }
  fs.mkdirSync(resolved, { recursive: true, mode: 0o700 });
  fs.chmodSync(resolved, 0o700);
  return resolved;
}

export function findCookiesDb(profileDir = DEFAULT_PROFILE_DIR) {
  const candidates = [
    path.join(profileDir, 'Default', 'Cookies'),
    path.join(profileDir, 'Default', 'Network', 'Cookies'),
  ];
  for (const c of candidates) {
    if (fs.existsSync(c) && fs.lstatSync(c).isFile()) {
      return c;
    }
  }
  return null;
}

/**
 * Reads ONLY cookie host counts (NEVER cookie names, values, or encrypted_value).
 */
export function inspectProfileCookies(profileDir = DEFAULT_PROFILE_DIR) {
  const cookiesPath = findCookiesDb(profileDir);
  if (!cookiesPath) {
    return { exists: false, totalCookies: 0, hosts: [] };
  }
  const py = `
import json, sqlite3, sys
from pathlib import Path
src_uri = Path(sys.argv[1]).resolve().as_uri() + "?mode=ro"
con = sqlite3.connect(src_uri, uri=True, timeout=5.0)
try:
    rows = con.execute(
        "SELECT host_key, COUNT(*) FROM cookies GROUP BY host_key ORDER BY COUNT(*) DESC"
    ).fetchall()
    total = sum(r[1] for r in rows)
    print(json.dumps({"exists": True, "totalCookies": total, "hosts": [{"host": r[0], "count": r[1]} for r in rows]}))
finally:
    con.close()
`;
  try {
    const out = execFileSync(PYTHON_BIN, ['-I', '-c', py, cookiesPath], {
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'pipe'],
      timeout: 15000,
    });
    return JSON.parse(out);
  } catch (err) {
    return {
      exists: true,
      totalCookies: null,
      hosts: [],
      error: (err?.stderr || err?.message || String(err)).trim(),
    };
  }
}

function sqliteOnlineBackup(srcPath, dstPath) {
  const py = `
import sqlite3, sys
from pathlib import Path
src_uri = Path(sys.argv[1]).resolve().as_uri() + "?mode=ro"
dst_path = sys.argv[2]
src = sqlite3.connect(src_uri, uri=True, timeout=10.0)
dst = sqlite3.connect(dst_path, timeout=10.0)
try:
    src.backup(dst)
finally:
    dst.close()
    src.close()
`;
  execFileSync(PYTHON_BIN, ['-I', '-c', py, srcPath, dstPath], {
    stdio: ['ignore', 'pipe', 'pipe'],
    timeout: 15000,
  });
  fs.chmodSync(dstPath, 0o600);
}

function copyTreeSafe(srcDir, dstDir) {
  if (!fs.existsSync(srcDir)) return;
  const lst = fs.lstatSync(srcDir);
  if (lst.isSymbolicLink() || !lst.isDirectory()) return;
  fs.mkdirSync(dstDir, { recursive: true, mode: 0o700 });
  for (const entry of fs.readdirSync(srcDir, { withFileTypes: true })) {
    if (SKIP_COPY_NAMES.has(entry.name) || entry.name.endsWith('.lock')) {
      continue;
    }
    const srcEntry = path.join(srcDir, entry.name);
    const dstEntry = path.join(dstDir, entry.name);
    if (entry.isSymbolicLink()) continue;
    if (entry.isDirectory()) {
      copyTreeSafe(srcEntry, dstEntry);
    } else if (entry.isFile()) {
      try {
        fs.copyFileSync(srcEntry, dstEntry);
        fs.chmodSync(dstEntry, 0o600);
      } catch (err) {
        // LevelDB segments can rotate if another process is writing; skip transient ENOENT.
        if (err?.code !== 'ENOENT') throw err;
      }
    }
  }
}

/**
 * Creates a parallel-safe isolated clone of the v11 work profile (Cookies via
 * SQLite online backup + Local Storage + Session Storage). All custom
 * --user-data-dir profiles on macOS Helium share the same v11 Keychain pepper.
 */
export function cloneWorkProfile(
  sourceProfileDir = DEFAULT_PROFILE_DIR,
  { prefix = 'run' } = {},
) {
  const srcRoot = validateProfileDir(sourceProfileDir, { create: false });
  ensurePrivateDir(CLONES_DIR);

  const safePrefix = String(prefix).replace(/[^a-zA-Z0-9_-]/g, '').slice(0, 20) || 'run';
  const rand = crypto.randomBytes(6).toString('hex');
  const cloneDir = path.join(CLONES_DIR, `${safePrefix}-${process.pid}-${rand}`);
  const cloneDefault = path.join(cloneDir, 'Default');
  fs.mkdirSync(cloneDefault, { recursive: true, mode: 0o700 });
  fs.chmodSync(cloneDir, 0o700);
  fs.chmodSync(cloneDefault, 0o700);

  try {
    const srcCookies = findCookiesDb(srcRoot);
    if (srcCookies) {
      const rel = path.relative(path.join(srcRoot, 'Default'), srcCookies);
      const dstCookies = path.join(cloneDefault, rel);
      fs.mkdirSync(path.dirname(dstCookies), { recursive: true, mode: 0o700 });
      sqliteOnlineBackup(srcCookies, dstCookies);
    }

    for (const sub of ['Local Storage', 'Session Storage']) {
      const srcSub = path.join(srcRoot, 'Default', sub);
      if (fs.existsSync(srcSub)) {
        copyTreeSafe(srcSub, path.join(cloneDefault, sub));
      }
    }
    return cloneDir;
  } catch (err) {
    fs.rmSync(cloneDir, { recursive: true, force: true });
    throw err;
  }
}

export function createEmptyCloneDir({ prefix = 'anon' } = {}) {
  ensurePrivateDir(CLONES_DIR);
  const safePrefix = String(prefix).replace(/[^a-zA-Z0-9_-]/g, '').slice(0, 20) || 'anon';
  const rand = crypto.randomBytes(6).toString('hex');
  const cloneDir = path.join(CLONES_DIR, `${safePrefix}-${process.pid}-${rand}`);
  fs.mkdirSync(cloneDir, { recursive: true, mode: 0o700 });
  fs.chmodSync(cloneDir, 0o700);
  return cloneDir;
}

export function removeCloneDir(cloneDir) {
  if (!cloneDir) return false;
  const resolved = path.resolve(cloneDir);
  const clonesRoot = path.resolve(CLONES_DIR);
  if (!resolved.startsWith(clonesRoot + path.sep)) {
    throw new Error(`Refusing to delete path outside ${clonesRoot}: ${resolved}`);
  }
  if (!fs.existsSync(resolved)) return false;
  fs.rmSync(resolved, { recursive: true, force: true });
  return true;
}

export function listCloneDirs() {
  if (!fs.existsSync(CLONES_DIR)) return [];
  return fs
    .readdirSync(CLONES_DIR, { withFileTypes: true })
    .filter((d) => d.isDirectory())
    .map((d) => {
      const fullPath = path.join(CLONES_DIR, d.name);
      const m = /^[a-zA-Z0-9_-]+-(\d+)-[0-9a-f]+$/.exec(d.name);
      const ownerPid = m ? Number.parseInt(m[1], 10) : null;
      let mtimeMs = 0;
      try {
        mtimeMs = fs.statSync(fullPath).mtimeMs;
      } catch {
        // ignore race
      }
      return { name: d.name, path: fullPath, ownerPid, mtimeMs };
    });
}
