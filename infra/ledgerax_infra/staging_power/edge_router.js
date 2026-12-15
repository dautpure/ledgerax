// STAGING ONLY. CloudFront Function (viewer request) for the staging domain.
// See docs/operations/staging-domain.md.
//
// Staging has no load balancer: the web task's address changes on every wake.
// The power function writes the running task's host name into the CloudFront
// KeyValueStore under "app_host" when the app is ready, and deletes it when
// staging sleeps. This function sends each request to that host, or, when there
// is none, leaves it on the distribution's default origin: the staging link,
// which shows the Wake / waking page. Paths under /_staging/ always go to the
// staging link (its Wake and Sleep buttons).
//
// __KVS_ID__, __DOMAIN__ and __APP_PORT__ are filled in by app_stack.py.
import cf from 'cloudfront';

const kvs = cf.kvs('__KVS_ID__');
const DOMAIN = '__DOMAIN__';
const APP_PORT = __APP_PORT__;

async function handler(event) {
    const request = event.request;
    // Only CloudFront may tell the app that the viewer used HTTPS.
    delete request.headers['x-ledgerax-proto'];
    if (request.uri.startsWith('/_staging/')) {
        return request;
    }
    let host = '';
    try {
        host = await kvs.get('app_host');
    } catch (err) {
        host = ''; // no key: staging is asleep or still waking
    }
    if (host) {
        cf.updateRequestOrigin({
            domainName: host,
            hostHeader: DOMAIN,
            customOriginConfig: { port: APP_PORT, protocol: 'http', sslProtocols: ['TLSv1.2'] },
            connectionAttempts: 1,
            timeouts: { connectionTimeout: 3, readTimeout: 60 },
            // Replaces the staging link's own header; the app reads this one.
            customHeaders: { 'x-ledgerax-proto': 'https' },
        });
    }
    return request;
}
