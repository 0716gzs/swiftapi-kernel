// k6 基线：读路径与写路径分开跑，避免 SQLite 单写者掩盖读性能。
//
//   MODE=read  READ_RATE=1000 k6 run ... load.js
//   MODE=write WRITE_RATE=50   k6 run ... load.js
//   MODE=mixed                 k6 run ... load.js   # 默认，读写同时
//
// 压测时关闭限流：SWIFTAPI__SECURITY__RATE_LIMIT__ENABLED=false
// 压测时关闭 SQL 日志：SWIFTAPI__OBSERVABILITY__LOG_SQL=false

import http from 'k6/http';
import { check } from 'k6';

const BASE = __ENV.BASE_URL || 'http://127.0.0.1:8001';
const ADMIN = __ENV.ADMIN_TOKEN;
const CUSTOMER = __ENV.CUSTOMER_TOKEN;
const MODE = __ENV.MODE || 'mixed';

const scenarios = {};
if (MODE !== 'write') {
  scenarios.read = {
    executor: 'constant-arrival-rate',
    exec: 'readFlow',
    rate: Number(__ENV.READ_RATE || 1000),
    timeUnit: '1s',
    duration: __ENV.DURATION || '30s',
    preAllocatedVUs: Number(__ENV.PRE_VUS || 100),
    maxVUs: Number(__ENV.MAX_VUS || 500),
  };
}
if (MODE !== 'read') {
  scenarios.write = {
    executor: 'constant-arrival-rate',
    exec: 'writeFlow',
    rate: Number(__ENV.WRITE_RATE || 50),
    timeUnit: '1s',
    duration: __ENV.DURATION || '30s',
    preAllocatedVUs: Number(__ENV.WRITE_VUS || 30),
    maxVUs: Number(__ENV.WRITE_VUS || 30),
  };
}

const thresholds = {};
if (MODE !== 'write') {
  thresholds['http_req_failed{scenario:read}'] = ['rate<0.01'];
  thresholds['http_req_duration{scenario:read}'] = ['p(95)<100', 'p(99)<250'];
}
if (MODE !== 'read') {
  thresholds['http_req_failed{scenario:write}'] = ['rate<0.01'];
  thresholds['http_req_duration{scenario:write}'] = ['p(95)<250', 'p(99)<500'];
}

export const options = { scenarios, thresholds };

function adminHeaders() {
  return { headers: { authorization: `Bearer ${ADMIN}`, 'content-type': 'application/json' } };
}

export function setup() {
  const sku = `LOAD-${Date.now()}`;
  const created = http.post(
    `${BASE}/api/v1/catalog/products`,
    JSON.stringify({ sku, name: '压测商品', price_cents: 100, stock: 1000000 }),
    adminHeaders(),
  );
  check(created, { 'product created': (r) => r.status === 201 });
  const id = created.json('id');
  const published = http.post(
    `${BASE}/api/v1/catalog/products/${id}/publish`,
    null,
    adminHeaders(),
  );
  check(published, { 'product published': (r) => r.status === 200 });
  return { productId: id };
}

export function readFlow(data) {
  if (Math.random() < 0.3) {
    const detail = http.get(`${BASE}/api/v1/catalog/products/${data.productId}`, {
      headers: { authorization: `Bearer ${CUSTOMER}` },
    });
    check(detail, { 'detail 200': (r) => r.status === 200 });
    return;
  }
  const list = http.get(`${BASE}/api/v1/catalog/products?limit=20&sort=-created_at`, {
    headers: { authorization: `Bearer ${CUSTOMER}` },
  });
  check(list, { 'list 200': (r) => r.status === 200 });
}

export function writeFlow(data) {
  const order = http.post(
    `${BASE}/api/v1/sales/orders`,
    JSON.stringify({ items: [{ product_id: data.productId, quantity: 1 }] }),
    {
      headers: {
        authorization: `Bearer ${CUSTOMER}`,
        'content-type': 'application/json',
        'idempotency-key': `${__VU}-${__ITER}-${Math.random().toString(36).slice(2)}`,
      },
    },
  );
  check(order, { 'order 201': (r) => r.status === 201 });
}
