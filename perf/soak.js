// Soak test (nightly): a low, steady rate for 30 minutes. What it looks for
// is drift — latency creeping up, or errors once DuckDB's shared connection
// has handed out thousands of cursors — rather than raw throughput.
//   k6 run perf/soak.js   (SOAK_DURATION=5m for a shorter run)
import { sleep } from 'k6'
import { browse, login } from './common.js'

export const options = {
  scenarios: {
    steady: {
      executor: 'constant-arrival-rate',
      rate: 5,
      timeUnit: '1s',
      duration: __ENV.SOAK_DURATION || '30m',
      preAllocatedVUs: 10,
      maxVUs: 30,
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.005'],
    http_req_duration: ['p(95)<500', 'p(99)<1500'],
  },
}

export const setup = login

export default function (data) {
  browse(data)
  sleep(0.1)
}
