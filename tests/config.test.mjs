import assert from 'node:assert/strict';
import path from 'node:path';
import { test } from 'node:test';
import { CLONES_DIR, HELIUM_BIN, shouldBlockTelemetry } from '../helium-work-lib/config.mjs';
import { resolvePrUrl } from '../helium-work-lib/live.mjs';
import { isHeadlessHeliumCommand, isManagedClone } from '../helium-work-lib/process.mjs';
import { isOnionUrl } from '../helium-work-lib/tor.mjs';
import { fileBehind } from '../helium-work-lib/addresses.mjs';

test('cleanup distinguishes a temporary hw clone from another profile', () => {
  const profile = 'run-1024-abcdef123456';
  assert(isManagedClone(path.join(CLONES_DIR, profile)));
  assert(!isManagedClone(path.join(CLONES_DIR, 'Default')));
  assert(!isManagedClone(path.join(CLONES_DIR, '..', profile)));
  assert(!isManagedClone(path.join(CLONES_DIR, 'other', profile)));
  assert(!isHeadlessHeliumCommand(`${HELIUM_BIN} --profile-directory=Default`));
  assert(isHeadlessHeliumCommand(`${HELIUM_BIN} --headless=new`));
});

test('PR destinations accept explicit repositories, including dots in their names', () => {
  const url = 'https://github.com/example/docs.site/pull/123';
  assert.equal(resolvePrUrl('123', 'example/docs.site'), url);
  assert.equal(resolvePrUrl('example/docs.site#123'), url);
  assert.equal(resolvePrUrl(`${url}/files`), url);
  assert.throws(() => resolvePrUrl('123', 'invalid'), /Invalid --repo/);
});

test('routing uses the actual host, including absolute DNS names', () => {
  assert(isOnionUrl('https://Example.Onion./article'));
  assert(!isOnionUrl('https://example.com/any.onion'));
  assert(shouldBlockTelemetry('http://localhost:8080/'));
  assert.equal(shouldBlockTelemetry('http://localhost:8080/', false), false);
  const source = fileBehind('https://github.com/example/project/blob/main/index.ts#L6-L9');
  assert.equal(source.file, 'https://github.com/example/project/raw/main/index.ts#L6-L9');
  assert.deepEqual(source.lines, [6, 9]);
});
