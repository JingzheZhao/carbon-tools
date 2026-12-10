# The calculation service

Carbon Conscience v3 is covered by a signed agreement with Sasaki: it may be
used, and it may power a tool other people use, but those people must not be
able to get at the dataset. Anything shipped inside a `.gha` can be read back
out of it in five lines, so the factors cannot travel with the plugin.

They live here instead. The plugin carries only the catalogue — names,
categories, construction layers, the bibliography, and not one carbon figure —
so picking and searching stay instant offline, and only the sum crosses the
network.

```
plugin + viewer                    this service
  catalogue.json  225 KB   ──────▶   factors.json  89 KB
  quantities the user modelled       figures for that model only
```

## Running it

```bash
node server/server.js
```

| | |
|---|---|
| `FACTORS` | path to `factors.json` (default `data/v3/factors.json`) |
| `CATALOGUE` | path to `catalogue.json` (default `data/v3/catalogue.json`) |
| `PORT` | default `8787` |

Both files come from `tools/extract_v3.py` and are not in this repository —
see the note in `.gitignore`. A clone cannot start the service without them.

No dependencies: it is Node's own `http`.

## The endpoint

```
POST /v1/calculate
{
  "catalogue": "v3+4a59e4df",
  "groups": [
    { "id": "#FF0000", "assign": "solid:concrete.1.2.4...", "volume": 357.1 },
    { "id": "#00FFD7", "assign": "surface:concrete.hardscape...", "area": 1526.2 },
    { "id": "#00FF0A", "assign": "item:tree.existing.large", "count": 6 }
  ]
}
```

Each basis is measured by its own quantity, and sending the wrong one is an
error rather than a zero:

| `assign` | measured by |
|---|---|
| `solid:` | `volume` |
| `surface:` | `area` |
| `planting:` | `area` |
| `item:` | `count` |
| `linear:` | `length` |

A group may carry `"modifier": {"family": "cement", "option": 3}` to apply one
of the Table 1a substitutions. It only bites on materials of that family, so a
cement option changes the concrete in a paving and leaves its aggregate base
alone.

The reply gives `lo`, `me`, `hi`, `sq` and `st` per group and a total, in
kgCO₂e. `catalogue` is optional; when sent and stale the request is refused
with 409 rather than answered with a figure for a material the caller does not
have.

`GET /v1/health` returns the version being served.

## Cost is not here

A cost is the user's own rate times their own quantity. No Sasaki figure is
involved, so it is computed in the viewer and never leaves the machine — which
also keeps typing a rate instant instead of a round trip.

## Tests

```bash
node server/test.js
```

Checks the arithmetic against figures read straight out of the data rather
than against numbers written down here, and checks that a stale catalogue, an
unknown material, a missing quantity and a negative one are all refused.
