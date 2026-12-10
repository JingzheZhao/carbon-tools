'use strict';
/*
 * The arithmetic, kept apart from the socket so it can be tested without one.
 *
 * Everything the client sends is a quantity it measured off its own model;
 * everything it gets back is a figure for that model. No carbon factor ever
 * travels the other way, which is the whole reason the calculation lives here
 * rather than in the viewer.
 */

const BASES = {
  solid:    { table: 'solids',   qty: 'volume' },
  surface:  { table: 'buildups', qty: 'area'   },
  planting: { table: 'planting', qty: 'area'   },
  item:     { table: 'items',    qty: 'count'  },
  linear:   { table: 'linear',   qty: 'length' },
};

class BadRequest extends Error {
  constructor(message) { super(message); this.status = 400; }
}
class Conflict extends Error {
  constructor(message) { super(message); this.status = 409; }
}

/* A build-up is a stack of layers, so its rate is the sum of theirs - and a
   modifier reaches each layer separately, because a cement substitution
   changes the concrete and leaves the aggregate base alone. */
function rateOf(factors, catalogue, basis, key, modifier) {
  if (basis === 'surface') {
    const build = catalogue.surfaces.buildups[key];
    if (!build) throw new BadRequest(`unknown build-up: ${key}`);
    const out = { lo: 0, me: 0, hi: 0, sq: 0, st: 0 };
    for (const id of build.layers) {
      const layer = factors.surfaces.layers[id];
      const meta = catalogue.surfaces.layers[id];
      if (!layer) throw new BadRequest(`build-up ${key} names a missing layer ${id}`);
      const f = multiplier(factors, meta && meta.mod, modifier);
      out.lo += layer.lo * f; out.me += layer.me * f; out.hi += layer.hi * f;
      out.sq += layer.sq || 0; out.st += layer.st || 0;
    }
    return out;
  }

  const spec = BASES[basis];
  const table = basis === 'planting' ? factors.surfaces.planting
                                     : factors[spec.table];
  const rec = table && table[key];
  if (!rec) throw new BadRequest(`unknown ${basis}: ${key}`);
  const meta = (basis === 'planting' ? catalogue.surfaces.planting
                                     : catalogue[spec.table])[key] || {};
  const f = multiplier(factors, meta.mod, modifier);
  return {
    lo: rec.lo * f, me: rec.me * f, hi: rec.hi * f,
    sq: rec.sq || 0, st: rec.st || 0,
  };
}

/* A modifier only bites when it names the family the material belongs to:
   asking for recycled steel does nothing to a clay brick. */
function multiplier(factors, family, modifier) {
  if (!modifier || !family || modifier.family !== family) return 1;
  const options = factors.modifiers[family];
  if (!options) throw new BadRequest(`unknown modifier family: ${modifier.family}`);
  const option = options[modifier.option];
  if (!option) throw new BadRequest(
    `${modifier.family} has no option ${modifier.option}`);
  return option.f[1];
}

function calculate(factors, catalogue, body) {
  if (!body || !Array.isArray(body.groups)) {
    throw new BadRequest('expected { groups: [...] }');
  }
  /* An old plugin holds an old catalogue. Letting it through would return a
     figure for a material it does not have, so it is turned away by name. */
  if (body.catalogue && body.catalogue !== catalogue._meta.version) {
    throw new Conflict(
      `this service serves ${catalogue._meta.version}, the request carries ` +
      `${body.catalogue} - update the plugin`);
  }

  const groups = body.groups.map((g) => {
    if (!g || typeof g.assign !== 'string') {
      throw new BadRequest('every group needs an assign');
    }
    const [basis, ...rest] = g.assign.split(':');
    const key = rest.join(':');
    if (!BASES[basis]) throw new BadRequest(`unknown basis: ${basis}`);

    const field = BASES[basis].qty;
    const quantity = g[field];
    if (typeof quantity !== 'number' || !isFinite(quantity) || quantity < 0) {
      throw new BadRequest(
        `group ${g.id}: ${basis} is measured by ${field}, which is missing`);
    }

    const rate = rateOf(factors, catalogue, basis, key, g.modifier);
    return {
      id: g.id,
      lo: round(rate.lo * quantity), me: round(rate.me * quantity),
      hi: round(rate.hi * quantity),
      sq: round(rate.sq * quantity), st: round(rate.st * quantity),
    };
  });

  const total = groups.reduce((acc, g) => {
    for (const k of ['lo', 'me', 'hi', 'sq', 'st']) acc[k] = round(acc[k] + g[k]);
    return acc;
  }, { lo: 0, me: 0, hi: 0, sq: 0, st: 0 });

  return { version: catalogue._meta.version, groups, total };
}

function round(v) { return Math.round(v * 1000) / 1000; }

module.exports = { calculate, BadRequest, Conflict, BASES };
