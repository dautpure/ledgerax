// STAGING ONLY. CloudFront Function (viewer request) for the staging domain.
// See docs/operations/staging-domain.md.
//
// Staging has no load balancer: the web task's address changes on every wake.
// The power function writes the running task's host name into the CloudFront
// KeyValueStore under "app_host" when the app is ready, and deletes it when
// staging sleeps. This function points the request at that host. The app origin
// in the distribution carries everything else (HTTP, port 8000, timeouts, the
// X-Ledgerax-Proto header): CloudFront rejects a customOriginConfig change
// here (FunctionValidationError), so only the domain name is changed.
// Without a host, people are sent to the Wake page (/_staging/..., its own
// cache behavior, which does not run this function).
//
// __KVS_ID__ is filled in by app_stack.py.
import cf from 'cloudfront';

const kvs = cf.kvs('__KVS_ID__');

async function handler(event) {
    const request = event.request;
    let host = '';
    try {
        host = await kvs.get('app_host');
    } catch (err) {
        host = ''; // no key: staging is asleep or still waking
    }
    if (host) {
        cf.updateRequestOrigin({ domainName: host });
        return request;
    }
    if (request.uri === '/healthz') {
        return {
            statusCode: 503,
            statusDescription: 'Service Unavailable',
            headers: { 'cache-control': { value: 'no-store' } },
        };
    }
    return {
        statusCode: 302,
        statusDescription: 'Found',
        headers: {
            location: { value: '/_staging/status?go=1' },
            'cache-control': { value: 'no-store' },
        },
    };
}
