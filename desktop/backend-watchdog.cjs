function createFailureThresholdMonitor({
  check,
  onUnhealthy,
  intervalMs = 5000,
  failureThreshold = 3,
  setIntervalFn = setInterval,
  clearIntervalFn = clearInterval,
}) {
  if (typeof check !== 'function' || typeof onUnhealthy !== 'function') {
    throw new TypeError('Backend watchdog requires check and onUnhealthy callbacks.');
  }
  if (!Number.isInteger(intervalMs) || intervalMs <= 0
    || !Number.isInteger(failureThreshold) || failureThreshold <= 0) {
    throw new RangeError('Backend watchdog interval and failure threshold must be positive integers.');
  }

  let failures = 0;
  let inFlight = false;
  let stopped = false;
  const timer = setIntervalFn(async () => {
    if (stopped || inFlight) return;
    inFlight = true;
    try {
      await check();
      failures = 0;
    } catch (error) {
      failures += 1;
      if (failures >= failureThreshold) {
        stop();
        onUnhealthy(error);
      }
    } finally {
      inFlight = false;
    }
  }, intervalMs);

  function stop() {
    if (stopped) return;
    stopped = true;
    clearIntervalFn(timer);
  }

  return stop;
}

module.exports = { createFailureThresholdMonitor };
