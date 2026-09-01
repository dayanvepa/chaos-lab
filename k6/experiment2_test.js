import http from 'k6/http';
import { check, sleep } from 'k6';
import { Counter, Rate, Trend } from 'k6/metrics';

// Métricas custom
const errors500 = new Counter('errors_500');
const successes200 = new Counter('successes_200');
const errorRate = new Rate('http_error_rate');
const latencyDuringError = new Trend('latency_during_error_ms', true);
const latencyDuringNormal = new Trend('latency_during_normal_ms', true);

export const options = {
  scenarios: {
    constant_traffic: {
      executor: 'constant-arrival-rate',
      rate: 2,                // 5 requests/segundo
      timeUnit: '1s',
      duration: '12m',        // cubre 3 ciclos completos de 5 min
      preAllocatedVUs: 5,
      maxVUs: 10,
    },
  },
  thresholds: {
    // Error rate observado debe estar cerca del 10% (±3%)
    'http_error_rate': ['rate>0.07', 'rate<0.13'],
    // La latencia NO debería degradarse solo por el HTTPChaos (es solo replace de código, no delay)
    'latency_during_error_ms': ['p(95)<1000'],
    'latency_during_normal_ms': ['p(95)<1000'],
  },
};

const BASE_URL = __ENV.DATA_SERVICE_URL || 'http://data-service.chaos-lab.svc.cluster.local:8002';

export default function () {
  const res = http.get(`${BASE_URL}/data/products`);

  const is500 = res.status === 500;
  errorRate.add(is500);

  if (is500) {
    errors500.add(1);
    latencyDuringError.add(res.timings.duration);
  } else {
    successes200.add(1);
    latencyDuringNormal.add(res.timings.duration);
  }

  check(res, {
    'status is 200 or 500': (r) => r.status === 200 || r.status === 500,
    'no timeout (< 5s)': (r) => r.timings.duration < 5000,
  });

  sleep(1);
}

export function handleSummary(data) {
  const total = data.metrics.successes_200.values.count + data.metrics.errors_500.values.count;
  const errorPct = ((data.metrics.errors_500.values.count / total) * 100).toFixed(2);

  const p95Error = data.metrics.latency_during_error_ms
    ? data.metrics.latency_during_error_ms.values['p(95)'].toFixed(2)
    : 'N/A';
  const p95Normal = data.metrics.latency_during_normal_ms
    ? data.metrics.latency_during_normal_ms.values['p(95)'].toFixed(2)
    : 'N/A';

  console.log(`\n=== Resultado del experimento HTTPChaos ===`);
  console.log(`Total requests: ${total}`);
  console.log(`Errores 500: ${data.metrics.errors_500.values.count}`);
  console.log(`Exitosos 200: ${data.metrics.successes_200.values.count}`);
  console.log(`% Error observado: ${errorPct}% (esperado: ~10%)`);
  console.log(`p95 latencia durante error (500): ${p95Error} ms`);
  console.log(`p95 latencia durante normal (200): ${p95Normal} ms`);

  return {
    stdout: JSON.stringify(data, null, 2),
  };
}