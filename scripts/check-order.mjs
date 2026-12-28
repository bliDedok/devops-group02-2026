// This check writes a single synthetic order to the isolated local stack.
import assert from 'node:assert/strict';
import { setTimeout as delay } from 'node:timers/promises';
import app from '../backend/package.json' with { type: 'json' };

const port = Number(process.env.FRONTEND_PORT ?? 8081);
assert.ok(Number.isInteger(port) && port > 0 && port < 65536);
const base = 'http://127.0.0.1:' + port;
async function request(path, body) {
  const response = await fetch(base + path, {
    redirect: 'error',
    signal: AbortSignal.timeout(5000),
    ...(body && {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    })
  });
  assert.equal(response.status, body ? 201 : 200, path + ' returned ' + response.status);
  return path === '/metrics' ? response.text() : response.json();
}

const live = await request('/healthz/live');
assert.equal(live.version, app.version);
assert.equal(live.status, 'UP');
const ready = await request('/healthz/ready');
assert.equal(ready.status, 'READY');
for (const dep of ['database', 'redis']) assert.equal(ready.dependencies[dep].status, 'UP');
console.log('API', live.version, 'ready. PostgreSQL and Redis are UP.');

const { data: order } = await request('/api/v1/orders', {
  customer_name: 'Tes Praktikum 14',
  customer_email: 'praktikum14@example.com',
  items: [{ sku: 'TEST-P14', name: 'Produk uji', price: 10000, quantity: 2 }]
});
assert.equal(order.status, 'pending');
assert.equal(Number(order.total_amount), 22200);
const expected = ['ORDER_CREATED', 'STATUS_PROCESSING', 'STATUS_CONFIRMED'];
let events = [];
let status;
for (let i = 0; i < 40; i++) {
  await delay(250);
  const { data } = await request('/api/v1/orders/' + order.id);
  events = data.events.map(event => event.event_type);
  status = data.status;
  if (status === 'confirmed' && events.length >= expected.length) break;
}
assert.equal(status, 'confirmed');
assert.deepEqual(events, expected);
const metrics = await request('/metrics');
for (const name of ['ope_orders_created_total{', 'ope_http_request_duration_seconds_count', 'ope_nodejs_heap_size_used_bytes']) {
  assert.ok(metrics.includes(name), 'Missing metric ' + name);
}
console.log('Worker confirmed the order. All three events and API metrics verified.');
