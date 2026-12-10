'use strict';
/*
 * Checks the arithmetic against figures read straight out of the data, and
 * checks that the service refuses what it should.
 *
 *   node server/test.js
 */
const fs = require('fs');
const path = require('path');

const { calculate } = require('./calc');

const ROOT = path.join(__dirname, '..');
const read = (f) => JSON.parse(fs.readFileSync(
  process.env[f.toUpperCase()] ||
  path.join(ROOT, 'data', 'v3', f + '.json'), 'utf8'));

const factors = read('factors');
const catalogue = read('catalogue');

let failed = 0;
function check(what, got, want, tol = 0.01) {
  const ok = Math.abs(got - want) <= tol;
  if (!ok) failed++;
  console.log(`   ${ok ? 'ok  ' : 'FAIL'} ${what}: ${got}${ok ? '' : ` (want ${want})`}`);
}
function refuses(what, body, status) {
  let got = 0;
  try { calculate(factors, catalogue, body); } catch (e) { got = e.status || 500; }
  const ok = got === status;
  if (!ok) failed++;
  console.log(`   ${ok ? 'ok  ' : 'FAIL'} ${what}: ${got || 'accepted'}` +
              `${ok ? '' : ` (want ${status})`}`);
}

const V = catalogue._meta.version;
const anySolid = Object.keys(factors.solids)[0];
const anyBuild = Object.keys(catalogue.surfaces.buildups)[0];

console.log('arithmetic');
{
  const r = factors.solids[anySolid];
  const out = calculate(factors, catalogue,
    { groups: [{ id: 'a', assign: 'solid:' + anySolid, volume: 10 }] });
  check(`${anySolid} x 10 m3`, out.groups[0].me, r.me * 10);
}
{
  const build = catalogue.surfaces.buildups[anyBuild];
  const want = build.layers.reduce(
    (s, id) => s + factors.surfaces.layers[id].me, 0) * 250;
  const out = calculate(factors, catalogue,
    { groups: [{ id: 'b', assign: 'surface:' + anyBuild, area: 250 }] });
  check(`${anyBuild} x 250 m2 (${build.layers.length} layers)`,
        out.groups[0].me, want);
}
{
  const out = calculate(factors, catalogue,
    { groups: [{ id: 'c', assign: 'item:tree.new.large', count: 12 }] });
  check('12 new large trees, emission', out.groups[0].me,
        factors.items['tree.new.large'].me * 12);
  check('12 new large trees, sequestration', out.groups[0].sq,
        factors.items['tree.new.large'].sq * 12);
}
{
  const out = calculate(factors, catalogue,
    { groups: [{ id: 'd', assign: 'item:tree.existing.large', count: 4 }] });
  check('4 retained large trees, stored', out.groups[0].st,
        factors.items['tree.existing.large'].st * 4);
}

console.log('\nmodifiers');
{
  const cement = Object.entries(catalogue.solids)
    .find(([, v]) => v.mod === 'cement');
  const plain = calculate(factors, catalogue,
    { groups: [{ id: 'e', assign: 'solid:' + cement[0], volume: 1 }] });
  const ggbs = factors.modifiers.cement.length - 1;
  const mixed = calculate(factors, catalogue, { groups: [{
    id: 'e', assign: 'solid:' + cement[0], volume: 1,
    modifier: { family: 'cement', option: ggbs } }] });
  check(`${cement[0]} with ${factors.modifiers.cement[ggbs].n}`,
        mixed.groups[0].me, plain.groups[0].me * factors.modifiers.cement[ggbs].f[1]);
  const wrongFamily = calculate(factors, catalogue, { groups: [{
    id: 'e', assign: 'solid:' + cement[0], volume: 1,
    modifier: { family: 'steel', option: 1 } }] });
  check('a steel modifier leaves concrete alone',
        wrongFamily.groups[0].me, plain.groups[0].me);
}

console.log('\ntotals');
{
  const out = calculate(factors, catalogue, { catalogue: V, groups: [
    { id: 'a', assign: 'solid:' + anySolid, volume: 3 },
    { id: 'b', assign: 'surface:' + anyBuild, area: 100 },
    { id: 'c', assign: 'item:tree.new.medium', count: 7 }] });
  check('total is the sum of the groups', out.total.me,
        out.groups.reduce((s, g) => s + g.me, 0));
}

console.log('\nwhat it refuses');
refuses('a stale catalogue version',
        { catalogue: 'v3+deadbeef', groups: [] }, 409);
refuses('a material that does not exist',
        { groups: [{ id: 'a', assign: 'solid:nope', volume: 1 }] }, 400);
refuses('a basis that does not exist',
        { groups: [{ id: 'a', assign: 'vapour:nope', volume: 1 }] }, 400);
refuses('a solid sent without a volume',
        { groups: [{ id: 'a', assign: 'solid:' + anySolid, area: 10 }] }, 400);
refuses('a negative quantity',
        { groups: [{ id: 'a', assign: 'solid:' + anySolid, volume: -1 }] }, 400);
refuses('no groups at all', {}, 400);

console.log(failed ? `\nFAILED (${failed})` : '\n  all checks passed');
process.exit(failed ? 1 : 0);
