import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const requireFromProject = createRequire(import.meta.url);
const projectRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const { createKeepAwake } = requireFromProject(path.join(projectRoot, 'desktop', 'keep-awake.cjs'));

function fakeBlocker() {
  const calls = [];
  let nextId = 1;
  const started = new Set();
  return {
    calls,
    started,
    start(type) {
      calls.push(['start', type]);
      const id = nextId++;
      started.add(id);
      return id;
    },
    stop(id) {
      calls.push(['stop', id]);
      started.delete(id);
    },
    isStarted(id) {
      return started.has(id);
    },
  };
}

test('keep-awake starts prevent-app-suspension once and stops on disable', () => {
  const blocker = fakeBlocker();
  const keeper = createKeepAwake(blocker);

  assert.deepEqual(keeper.setEnabled(true), { enabled: true, supported: true });
  // Повторне увімкнення не плодить другий blocker.
  assert.deepEqual(keeper.setEnabled(true), { enabled: true, supported: true });
  assert.deepEqual(blocker.calls, [['start', 'prevent-app-suspension']]);
  assert.equal(keeper.isEnabled(), true);

  assert.deepEqual(keeper.setEnabled(false), { enabled: false, supported: true });
  assert.deepEqual(blocker.calls, [['start', 'prevent-app-suspension'], ['stop', 1]]);
  assert.equal(keeper.isEnabled(), false);

  // stop() після вимкнення — no-op без зайвих викликів.
  keeper.stop();
  assert.equal(blocker.calls.length, 2);
});

test('keep-awake tolerates a missing blocker (старий electron/тестовий VM)', () => {
  const keeper = createKeepAwake(undefined);
  assert.deepEqual(keeper.setEnabled(true), { enabled: false, supported: false });
  assert.equal(keeper.isEnabled(), false);
  keeper.stop(); // не кидає
  assert.deepEqual(keeper.setEnabled(false), { enabled: false, supported: false });
});

test('keep-awake only accepts strict true as enabled', () => {
  const blocker = fakeBlocker();
  const keeper = createKeepAwake(blocker);
  for (const value of [1, 'true', {}, null, undefined]) {
    assert.equal(keeper.setEnabled(value).enabled, false, String(value));
  }
  assert.equal(blocker.calls.length, 0);
});
