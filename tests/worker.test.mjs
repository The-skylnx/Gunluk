import assert from 'node:assert/strict';
import test from 'node:test';
import worker from '../cloudflare-worker.js';

const origin = 'https://the-skylnx.github.io';
function proxy({ method = 'GET', from = origin, path = '/api/program', body } = {}) {
  const url = new URL('https://worker.test/');
  url.searchParams.set('path', path);
  return worker.fetch(new Request(url, { method, headers: from ? { Origin: from } : {}, body }));
}

test('Proxy rejects unapproved requests before contacting the upstream', async t => {
  const upstream = t.mock.method(globalThis, 'fetch', () => new Response());
  for (const [options, status] of [
    [{from: ''}, 403], [{from: 'https://example.org'}, 403], [{method:'DELETE'}, 405],
    [{path: '/other'}, 400], [{path: '/api/../other'}, 400],
    [{path: '/api/%2E%2E/other'}, 400], [{method:'POST',body:'bad'}, 400],
    [{method:'POST',body:'a'.repeat(131073)}, 413], [{method:'OPTIONS'}, 204]
  ]) assert.equal((await proxy(options)).status, status);
  assert.equal(upstream.mock.callCount(), 0);
});

test('GET and POST retain the API query, body and exact CORS origin', async t => {
  const upstream = t.mock.method(globalThis, 'fetch', () => new Response('{"ok":true}'));
  for (const from of [origin, 'http://127.0.0.1:3000', 'http://localhost']) {
    const res = await proxy({from, path:'/api/program?q=ab'});
    assert.equal(res.headers.get('Access-Control-Allow-Origin'), from);
    assert.equal(res.headers.get('X-Content-Type-Options'), 'nosniff');
    assert.deepEqual(await res.json(), {ok:true});
  }
  assert.equal(upstream.mock.calls[0].arguments[0].href, 'https://yokatlas.yok.gov.tr/api/program?q=ab');
  const body = '{"title":"Örnek"}';
  await proxy({method:'POST', body});
  assert.equal(upstream.mock.calls.at(-1).arguments[1].body, body);
});

test('Redirects are not followed and connection errors are private', async t => {
  t.mock.method(globalThis, 'fetch', (_, init) => {
    assert.equal(init.redirect, 'manual');
    if (init.method === 'POST') throw Error('diagnostic');
    return Response.redirect('https://example.org/', 302);
  });
  assert.equal((await proxy()).status, 502);
  const failure = await proxy({method:'POST', body:'{}'});
  assert.equal(failure.status, 502);
  assert.doesNotMatch(await failure.text(), /diagnostic/);
});
