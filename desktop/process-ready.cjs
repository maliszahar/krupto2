const { parseUvicornBoundPort } = require('./security.cjs');

function waitForBoundPort(child, timeoutMs = 10000) {
  return new Promise((resolve, reject) => {
    let output = '';
    let settled = false;
    const finish = (error, port) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      child.stdout.off('data', onData);
      child.stderr.off('data', onData);
      child.off('exit', onExit);
      child.off('error', onError);
      error ? reject(error) : resolve(port);
    };
    const onData = data => {
      output = (output + data.toString()).slice(-8192);
      const port = parseUvicornBoundPort(output);
      if (port) finish(null, port);
    };
    const onExit = (code, signal) => {
      const error = new Error(`Backend завершився до bind (code=${code}, signal=${signal}).`);
      error.code = 'BACKEND_EXIT_BEFORE_BIND';
      finish(error);
    };
    const onError = error => finish(error);
    const timer = setTimeout(
      () => finish(new Error('Backend не підтвердив bind loopback-порту за 10 секунд.')),
      timeoutMs,
    );
    child.stdout.on('data', onData);
    child.stderr.on('data', onData);
    child.once('exit', onExit);
    child.once('error', onError);
    if (child.exitCode !== null) onExit(child.exitCode, null);
  });
}

module.exports = { waitForBoundPort };
