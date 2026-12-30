import http from 'k6/http';
import { check, sleep } from 'k6';
import execution from 'k6/execution';
import { Counter, Trend } from 'k6/metrics';

const base = 'http://127.0.0.1:8000';
const origin = 'https://load.finops.test';
const cookieName = '__Host-finops-session';
const users = Number(__ENV.FINOPS_LOAD_USERS);
const offset = Number(__ENV.FINOPS_LOAD_OFFSET);
const duration = new Trend('finops_load_duration_ms', true);
const requests = new Counter('finops_load_responses');
const writes = new Counter('finops_load_writes');
const rejected = new Counter('finops_load_throttled');
const serverErrors = new Counter('finops_load_server_errors');

if (![1, 4, 8, 16, 24].includes(users) || !Number.isInteger(offset) || offset < 0 || offset + users > 53) {
    throw new Error('Invalid isolated benchmark stage');
}

export const options = {
    scenarios: {
        ledger: { executor: 'constant-vus', vus: users, duration: '12s', gracefulStop: '3s' },
    },
    summaryTrendStats: ['avg', 'p(95)', 'p(99)', 'max'],
    setupTimeout: '90s',
    maxRedirects: 0,
};

export function setup() {
    const accounts = [];
    for (let index = offset + 1; index <= offset + users; index++) {
        const response = http.post(base + '/auth/native/login', JSON.stringify({
            email: 'load-' + index + '@finops.test',
            password: 'synthetic load test password',
        }), { headers: { Origin: origin, 'Content-Type': 'application/json' }, tags: { phase: 'setup' } });
        if (response.status !== 204 || !response.cookies[cookieName]?.[0]) {
            throw new Error('Synthetic native login failed, HTTP ' + response.status);
        }
        const cookie = cookieName + '=' + response.cookies[cookieName][0].value;
        const setupWallets = http.get(base + '/wallets', {
            headers: { Origin: origin, Cookie: cookie }, tags: { phase: 'setup' },
        });
        if (setupWallets.status !== 200 || setupWallets.json()[0]?.name !== 'Load wallet ' + index) {
            throw new Error('Synthetic wallet ownership check failed, HTTP ' + setupWallets.status);
        }
        const categories = http.get(base + '/categories', {
            headers: { Origin: origin, Cookie: cookie }, tags: { phase: 'setup' },
        });
        if (categories.status !== 200 || categories.json()[0]?.name !== 'Load expense') {
            throw new Error('Synthetic category check failed, HTTP ' + categories.status);
        }
        accounts.push({ cookie, wallet: setupWallets.json()[0].id, category: categories.json()[0].id, index });
    }
    console.log("BENCHMARK_READY");
    return accounts;
}

export default function (accounts) {
    const profile = accounts[execution.vu.idInTest - 1];
    const iteration = execution.vu.iterationInScenario;
    const headers = { Origin: origin, Cookie: profile.cookie };
    let response;
    if (iteration % 5 === 0) {
        const key = String(profile.index * 1000000 + iteration).padStart(12, '0');
        response = http.post(base + '/entries', JSON.stringify({
            wallet_id: profile.wallet, type: 'expense', amount: '2.50',
            category_id: profile.category, occurred_at: new Date().toISOString(),
        }), {
            timeout: '3s',
            headers: { ...headers, 'Content-Type': 'application/json', 'Idempotency-Key': '00000000-0000-4000-8000-' + key },
            tags: { phase: 'load' },
        });
        writes.add(Number(response.status === 200));
    } else {
        const path = iteration % 2 === 0 ? '/wallets/totals' : '/transactions?limit=20';
        response = http.get(base + path, { timeout: '3s', headers, tags: { phase: 'load' } });
    }
    duration.add(response.timings.duration);
    requests.add(1);
    rejected.add(Number(response.status === 429));
    serverErrors.add(Number(response.status === 0 || response.status >= 500));
    check(response, { 'ledger returns 200': (result) => result.status === 200 });
    sleep(0.20);
}

export function handleSummary(data) {
    const metrics = data.metrics;
    return { stdout: JSON.stringify({
        users,
        requests: metrics.finops_load_responses?.values.count ?? 0,
        duration_ms: metrics.finops_load_duration_ms?.values ?? {},
        successful_writes: metrics.finops_load_writes?.values.count ?? 0,
        throttled: metrics.finops_load_throttled?.values.count ?? 0,
        server_errors: metrics.finops_load_server_errors?.values.count ?? 0,
        error_rate: metrics.checks?.values.fails / metrics.finops_load_responses?.values.count,
    }) + '\n' };
}
