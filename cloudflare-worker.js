/**
 * Cloudflare Worker — YÖK Atlas CORS Proxy (Sertleştirilmiş)
 * Yalnızca https://the-skylnx.github.io ve yerel geliştirme (localhost / 127.0.0.1) kaynaklarına izin verir.
 */
function getAllowedOrigin(origin) {
  if (!origin) return null;
  if (origin === 'https://the-skylnx.github.io') return origin;
  if (/^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/i.test(origin)) return origin;
  return null;
}

function jsonResponse(obj, status, corsHeaders) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: {
      ...corsHeaders,
      'Content-Type': 'application/json; charset=utf-8'
    }
  });
}

const YOK_ORIGIN = 'https://yokatlas.yok.gov.tr';
const MAX_BODY_BYTES = 128 * 1024;

function resolveEndpoint(path) {
  if (!path.startsWith('/api/') || /[\\#\s\u0000-\u001f]/.test(path)) return null;
  const route = path.split('?')[0];
  if (route.includes('..') || /%(?:2e|2f|5c|25)/i.test(route) || route.includes('://')) return null;
  const target = new URL(path, YOK_ORIGIN);
  return target.origin === YOK_ORIGIN && target.pathname.startsWith('/api/') ? target : null;
}

async function readBody(request) {
  if (Number(request.headers.get('Content-Length')) > MAX_BODY_BYTES) return null;
  const reader = request.body?.getReader();
  if (!reader) return '';
  let size = 0;
  const decoder = new TextDecoder();
  let text = '';
  for (;;) {
    const {done, value} = await reader.read();
    if (done) return text + decoder.decode();
    size += value.byteLength;
    if (size > MAX_BODY_BYTES) {
      await reader.cancel();
      return null;
    }
    text += decoder.decode(value, {stream: true});
  }
}

export default {
  async fetch(request) {
    const reqOrigin = request.headers.get('Origin') || '';
    const allowedOrigin = getAllowedOrigin(reqOrigin);
    const corsHeaders = {
      'Vary': 'Origin',
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
      'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
      'Access-Control-Allow-Headers': 'Content-Type'
    };
    if (!allowedOrigin) {
      return jsonResponse({ error: 'İzin verilmeyen kaynak (Origin).' }, 403, corsHeaders);
    }
    corsHeaders['Access-Control-Allow-Origin'] = allowedOrigin;
    if (request.method === 'OPTIONS') {
      return new Response(null, { status: 204, headers: corsHeaders });
    }
    if (!['GET', 'POST'].includes(request.method)) {
      return jsonResponse({ error: 'Geçersiz yöntem.' }, 405, { ...corsHeaders, Allow: 'GET, POST, OPTIONS' });
    }

    const targetUrl = resolveEndpoint(new URL(request.url).searchParams.get('path') || '');
    if (!targetUrl) {
      return jsonResponse({ error: 'Geçersiz YÖK Atlas API yolu.' }, 400, corsHeaders);
    }
    try {
      const init = {
        method: request.method,
        redirect: 'manual',
        headers: {
          'Content-Type': 'application/json',
          'Accept': 'application/json, text/plain, */*',
          'Origin': 'https://yokatlas.yok.gov.tr',
          'Referer': 'https://yokatlas.yok.gov.tr/',
          'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
        }
      };

      if (request.method === 'POST') {
        init.body = await readBody(request);
        if (init.body === null) return jsonResponse({ error: 'İstek çok büyük.' }, 413, corsHeaders);
        try { JSON.parse(init.body); } catch {
          return jsonResponse({ error: 'Geçerli JSON bekleniyor.' }, 400, corsHeaders);
        }
      }

      const resp = await fetch(targetUrl, init);


      if (!resp.ok) {
        return jsonResponse({
          error: 'Hedef sunucu hata döndürdü.',
          upstreamStatus: resp.status
        }, resp.status >= 400 && resp.status < 500 ? resp.status : 502, corsHeaders);
      }

      return new Response(resp.body, {
        status: resp.status,
        headers: {
          ...corsHeaders,
          'Content-Type': 'application/json; charset=utf-8'
        }
      });
    } catch {
      return jsonResponse({ error: 'Hedef sunucuya bağlanılamadı.' }, 502, corsHeaders);
    }
  }
};
