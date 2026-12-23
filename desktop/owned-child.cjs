const pendingTerminations = new WeakMap();

function ownedChildHasExited(child) {
  return !child || child.exitCode !== null || (child.signalCode !== null && child.signalCode !== undefined);
}

function terminateOwnedChild(child, {
  graceMs = 1500,
  onEscalation = () => {},
  onSignalError = () => {},
  setTimeoutFn = setTimeout,
  clearTimeoutFn = clearTimeout,
} = {}) {
  if (ownedChildHasExited(child)) return false;
  if (!Number.isInteger(graceMs) || graceMs < 0) throw new RangeError('Owned child grace period must be a non-negative integer.');
  if (pendingTerminations.has(child)) return true;

  const finish = () => {
    const timer = pendingTerminations.get(child);
    if (timer !== undefined) clearTimeoutFn(timer);
    pendingTerminations.delete(child);
  };
  child.once('exit', finish);
  const timer = setTimeoutFn(() => {
    if (ownedChildHasExited(child)) {
      finish();
      return;
    }
    onEscalation();
    try {
      if (!child.kill('SIGKILL')) onSignalError(new Error('SIGKILL was not accepted for the owned child.'));
    } catch (error) {
      onSignalError(error);
    }
  }, graceMs);
  pendingTerminations.set(child, timer);

  try {
    if (!child.kill('SIGTERM')) onSignalError(new Error('SIGTERM was not accepted for the owned child.'));
  } catch (error) {
    onSignalError(error);
  }
  return true;
}

module.exports = { ownedChildHasExited, terminateOwnedChild };
