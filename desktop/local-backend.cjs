const http = require('node:http');

function requestLocalBackend(port, route, { headers = {}, timeoutMs = 900, maxResponseBytes = 524288, method = 'GET', body } = {}) {
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    return Promise.reject(new RangeError('Порт локального backend поза допустимим діапазоном.'));
  }
  if (typeof route !== 'string' || !route.startsWith('/') || route.startsWith('//')) {
    return Promise.reject(new TypeError('Некоректний локальний маршрут backend.'));
  }
  if (!Number.isInteger(timeoutMs) || timeoutMs <= 0 || !Number.isInteger(maxResponseBytes) || maxResponseBytes <= 0) {
    return Promise.reject(new RangeError('Некоректний ліміт локального HTTP-запиту.'));
  }
  if (method !== 'GET' && method !== 'POST') {
    return Promise.reject(new TypeError('Дозволені лише GET і POST до локального backend.'));
  }
  let payload;
  const requestHeaders = { ...headers };
  if (body !== undefined) {
    if (method !== 'POST') return Promise.reject(new TypeError('Тіло запиту дозволене лише для POST.'));
    payload = Buffer.from(JSON.stringify(body), 'utf8');
    if (payload.length > 4096) return Promise.reject(new TypeError('Запит до локального backend завеликий.'));
    requestHeaders['content-type'] = 'application/json';
    requestHeaders['content-length'] = String(payload.length);
  }

  return new Promise((resolve, reject) => {
    let settled = false;
    const finish = (error, value) => {
      if (settled) return;
      settled = true;
      error ? reject(error) : resolve(value);
    };
    const request = http.request({
      hostname: '127.0.0.1',
      port,
      path: route,
      method,
      headers: requestHeaders,
      agent: false,
    }, response => {
      const chunks = [];
      let bytes = 0;
      response.on('data', chunk => {
        bytes += chunk.length;
        if (bytes > maxResponseBytes) {
          response.destroy(new Error('Локальний backend повернув завелику відповідь.'));
          return;
        }
        chunks.push(chunk);
      });
      response.once('error', error => finish(error));
      response.once('end', () => {
        try {
          const body = JSON.parse(Buffer.concat(chunks).toString('utf8'));
          finish(null, { statusCode: response.statusCode || 0, body });
        } catch (error) {
          const snippet = Buffer.concat(chunks).toString('utf8').trim().replace(/\s+/g, ' ').slice(0, 160);
          finish(new Error(`Локальний backend повернув некоректний JSON (HTTP ${response.statusCode || 0})${snippet ? `: ${snippet}` : ''}: ${error.message}`));
        }
      });
    });
    request.setTimeout(timeoutMs, () => request.destroy(new Error(`Час очікування локального backend вичерпано (${route}, ${timeoutMs} мс).`)));
    request.once('error', error => finish(error));
    if (payload) request.write(payload);
    request.end();
  });
}

module.exports = { requestLocalBackend };
