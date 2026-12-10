'use strict';
/*
 * The calculation service.
 *
 * It holds factors.json, which is covered by the agreement with Sasaki and is
 * never served to anyone. What goes out is a figure for the caller's own
 * model, which is theirs. The catalogue - names, construction layers,
 * bibliography, no figures - travels inside the plugin instead, so picking
 * and searching stay instant and only the sum crosses the network.
 *
 *   node server/server.js
 *
 * FACTORS points at factors.json, CATALOGUE at catalogue.json, PORT at the
 * port. The defaults are the repository's own data/v3.
 */
const fs = require('fs');
const http = require('http');
const path = require('path');

const { calculate } = require('./calc');

const ROOT = path.join(__dirname, '..');
const FACTORS = process.env.FACTORS || path.join(ROOT, 'data', 'v3', 'factors.json');
const CATALOGUE = process.env.CATALOGUE || path.join(ROOT, 'data', 'v3', 'catalogue.json');
const PORT = Number(process.env.PORT) || 8787;
const MAX_BODY = 1 << 20;

function load(file, what) {
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch (e) {
    console.error(`cannot read the ${what} at ${file}: ${e.message}`);
    process.exit(1);
  }
}

const factors = load(FACTORS, 'factors');
const catalogue = load(CATALOGUE, 'catalogue');
if (factors._meta.version !== catalogue._meta.version) {
  console.error('factors and catalogue come from different workbooks: ' +
    `${factors._meta.version} against ${catalogue._meta.version}`);
  process.exit(1);
}

function send(res, status, body) {
  const text = JSON.stringify(body);
  res.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'content-length': Buffer.byteLength(text),
    'cache-control': 'no-store',
    'access-control-allow-origin': '*',
    'access-control-allow-headers': 'content-type',
  });
  res.end(text);
}

const server = http.createServer((req, res) => {
  if (req.method === 'OPTIONS') return send(res, 204, {});

  if (req.method === 'GET' && req.url === '/v1/health') {
    return send(res, 200, { ok: true, version: catalogue._meta.version });
  }

  if (req.method !== 'POST' || req.url !== '/v1/calculate') {
    return send(res, 404, { error: 'POST /v1/calculate' });
  }

  let body = '';
  let tooBig = false;
  req.on('data', (chunk) => {
    body += chunk;
    if (body.length > MAX_BODY && !tooBig) {
      tooBig = true;
      send(res, 413, { error: 'body too large' });
      req.destroy();
    }
  });
  req.on('end', () => {
    if (tooBig) return;
    let parsed;
    try {
      parsed = JSON.parse(body || '{}');
    } catch (e) {
      return send(res, 400, { error: 'body is not JSON' });
    }
    try {
      send(res, 200, calculate(factors, catalogue, parsed));
    } catch (e) {
      // an unexpected throw is ours, and its message is not the caller's
      // business - the log is where it belongs
      if (!e.status) console.error(e);
      send(res, e.status || 500,
        { error: e.status ? e.message : 'calculation failed' });
    }
  });
});

server.listen(PORT, () => {
  console.log(`calculate  http://localhost:${PORT}/v1/calculate`);
  console.log(`serving    ${catalogue._meta.version}`);
});
