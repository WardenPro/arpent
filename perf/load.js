// Load test (nightly): ramps to 30 virtual users and holds. Fails when the
// 95th percentile goes past 800 ms or more than 1 % of requests fail.
//   k6 run perf/load.js   (ARPENT_BASE defaults to the e2e server on :8010)
import { sleep } from 'k6'
import { browse, login } from './common.js'

export const options = {
  stages: [
    { duration: '1m', target: 10 },
    { duration: '2m', target: 30 },
    { duration: '2m', target: 30 },
    { duration: '30s', target: 0 },
  ],
  thresholds: {
    http_req_failed: ['rate<0.01'],
    http_req_duration: ['p(95)<800'],
    checks: ['rate>0.99'],
  },
}

export const setup = login

export default function (data) {
  browse(data)
  sleep(1)
}
