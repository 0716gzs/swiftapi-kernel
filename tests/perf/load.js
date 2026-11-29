// k6 压测脚本：make bench 调用；需先安装 k6（https://k6.io）
//
//   BASE_URL=http://127.0.0.1:8000 k6 run tests/perf/load.js
//
// 目标（架构文档 §25）：纯 JSON p99 ≤ 15ms / ≥ 4000 RPS；单行查询 p99 ≤ 40ms。
import http from 'k6/http';
import { check } from 'k6';

const BASE = __ENV.BASE_URL || 'http://127.0.0.1:8000';
const TOKEN = __ENV.TOKEN || '';
const TENANT = __ENV.TENANT || 'acme';

export const options = {
  scenarios: {
    json: {
      executor: 'constant-arrival-rate',
      rate: Number(__ENV.RPS || 500),
      timeUnit: '1s',
      duration: __ENV.DURATION || '30s',
      preAllocatedVUs: 50,
      maxVUs: 500,
      exec: 'jsonEndpoint',
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.01'],
    http_req_duration: ['p(95)<50', 'p(99)<100'],
  },
};

export function jsonEndpoint() {
  const response = http.get(`${BASE}/livez`);
  check(response, { 'status is 200': (r) => r.status === 200 });
}

export function apiEndpoint() {
  const response = http.get(`${BASE}/api/v1/users`, {
    headers: { Authorization: `Bearer ${TOKEN}`, 'X-Tenant-Id': TENANT },
  });
  check(response, { 'status is 200': (r) => r.status === 200 });
}
