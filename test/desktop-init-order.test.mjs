// Regression: desktop/main.cjs used `backendLogDirReady` (a `let`) in
// logBackend() before its declaration ran, which threw a TDZ ReferenceError
// on the secondary single-instance process ("Cannot access
// 'backendLogDirReady' before initialization"). Static guard: the variable
// must be declared before the first top-level logBackend() call.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const source = fs.readFileSync(path.join(root, 'desktop', 'main.cjs'), 'utf8');

test('backendLogDirReady is declared before any top-level logBackend() call', () => {
  const declaration = source.indexOf('let backendLogDirReady = false;');
  assert.ok(declaration >= 0, 'declaration must exist');
  const firstTopLevelUse = source.indexOf('\nif (!ownsSingleInstanceLock) {');
  assert.ok(firstTopLevelUse >= 0, 'top-level single-instance block must exist');
  assert.ok(declaration < firstTopLevelUse,
    'backendLogDirReady must be declared before the single-instance block calls logBackend()');
});
