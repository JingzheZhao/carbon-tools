# -*- coding: utf-8 -*-
"""Turn the Carbon Conscience v3 workbook into the four measurement bases the
viewer works in: per m3, per m2, per each, per linear metre.

The workbook is a research input and lives outside this repository, so the path
is given on the command line or in CARBONTOOLS_V3. The output is written to
data/v3/, which is deliberately not tracked - see NOTICE.md.

    python tools/extract_v3.py "<path to the xlsx>"

Only the published figures are carried across. Carbon factors and densities are
kept alongside them so the Table 1a modifiers can be applied to a material, but
nothing here recomputes a published number: see the note in README on the 1%
residual that is still unexplained.
"""
import hashlib
import io
import json
import os
import re
import sys

import openpyxl

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "v3")

# Row ranges of the sub-tables inside Table 1. They are headed in column A, so
# a moved sub-table is caught by the assertions in read_table1 rather than
# silently shifting every figure.
T1C = (47, 167)   # landscape materials, per kg + density
T1P = (168, 186)  # product proxies, counted per each / per m / per m2
# the ranges are half-open; the last material is 51.01 Rammed Earth, row 166
T1D = (189, 200)  # nursery materials, per m2 and per each
T1E = (203, 259)  # ecosystems, per m2
T1A = (6, 26)     # global modifiers

# A land use covers most of its area with the construction itself and the rest
# with an assumption about what else is on the site. Anything at or above this
# share is the construction; the remainder is the part we do not want, because
# the user models their own walls, lights and furniture.
CORE_SHARE = 0.80

# This tool stops at concept stage. A designer draws paving, walls, steps,
# planting and trees; nobody draws an irrigation gate valve or a storm pipe,
# so those stay in the data but never reach the picker. Source rows are
# tagged rather than dropped, so tools/check_v3.py can still account for every
# one of them; a derived build-up is simply not generated.
SERVICES = re.compile(
    r"transformer|receptacle|conduit|telecom|fiber cable|irrigation|backflow|"
    r"weather station|gate valve|controller|driver|luminaire|\bMEP\b|"
    r"catch basin|vortex|outfall|perf\.? pipe|drainage pipe|storm pipe|"
    r"mainline|electrical wire|wire insulation", re.I)

# Tier 1 families that are objects or structures rather than ground, and two
# named cases: playground equipment belongs in the surface no more than a
# bench does, and a retaining wall is a solid, not a layer of the ground.
NOT_GROUND_CAT = {"Complex Assembly", "Fencing", "Additional Infrastructure"}
NOT_GROUND_NAME = re.compile(r"Playground or Athletic Equipment|"
                             r"CIP Concrete wall and drain rock", re.I)

# A Tier 2 label reads "Thing. How much wall was assumed." - and the second
# half describes exactly what has been taken out, so it has to go.
# "Stairs with ..." is not an assumption, it is what the thing is, so it stays.
QUALIFIER = re.compile(r"^(mostly flatwork|complex hardscape|significant walls"
                       r"|assume|includes)", re.I)


def stage_of(name):
    return "detail" if SERVICES.search(str(name)) else "concept"


def buildup_name(t2, t1):
    """The label without the assumption we removed."""
    text = (t2 if t2 and t2 != "Generic" else t1) or t1
    kept = [p for p in re.split(r"(?<=[a-z0-9\)])\.\s+", str(text))
            if p.strip() and not QUALIFIER.match(p.strip())]
    return re.sub(r"\s*\.\s*$", "", ". ".join(kept)).strip() or str(text)

# Which modifier family a material belongs to, by its Table 1c category.
MOD_FAMILY = [
    ("cement", ("concrete", "cement", "mortar", "grout")),
    ("steel", ("steel", "iron", "rebar")),
    ("aluminium", ("aluminum", "aluminium")),
    ("asphalt", ("asphalt", "bitumen")),
    ("plastic", ("plastic", "hdpe", "pvc", "abs", "epdm", "rubber")),
    ("copper", ("copper", "bronze", "brass")),
]


def family(category, name):
    hay = (str(category) + " " + str(name)).lower()
    for key, words in MOD_FAMILY:
        if any(w in hay for w in words):
            return key
    return None


def num(v):
    return v if isinstance(v, (int, float)) else None


def clean(v):
    return None if v is None else re.sub(r"\s+", " ", str(v)).strip()


def mm_of(desc):
    m = re.search(r"([\d.]+)\s*mm", str(desc), re.I)
    return float(m.group(1)) if m else None


def unit_of(desc):
    """How the row is counted. The workbook states this in the description
    rather than in a column of its own."""
    d = str(desc)
    if re.search(r"\(EA\)|\bper each\b", d, re.I):
        return "ea"
    if re.search(r"\bLM\b|linear met", d, re.I):
        return "m"
    return "m2"


def slug(cat, name):
    """A readable key. Several of the workbook's category columns repeat the
    name they sit beside, so the category is only prefixed when it adds
    something."""
    cat, name = str(cat or "").strip(), str(name or "").strip()
    norm = lambda t: re.sub(r"[^a-z0-9]+", ".", t.lower()).strip(".")
    c, n = norm(cat), norm(name)
    key = n if (not c or n.startswith(c)) else c + "." + n
    return re.sub(r"\.+", ".", key)[:54].strip(".")


def put(table, key, rec, where):
    """Keys are derived from text, so two rows can land on one. Silently
    overwriting would drop a material without anyone noticing, so a clash is
    numbered and reported."""
    if key in table:
        n = 2
        while "%s.%d" % (key, n) in table:
            n += 1
        CLASHES.append("%s: %s -> %s.%d" % (where, key, key, n))
        key = "%s.%d" % (key, n)
    table[key] = rec
    return key


CLASHES = []

# A citation is written one way in the bibliography and another in the data
# ("Carlisle, S., Friess, ... (2021)." against "(Carlisle et al., 2021)"), so
# both are reduced to surname + year and matched on that. Doing it here means
# the viewer resolves a reference by lookup rather than by parsing prose.
CITE_INLINE = re.compile(r"\(([^()]{2,70}?),\s*((?:19|20)\d{2}[a-z]?|n\.d\.)\)")


def cite_key(surname, year):
    sur = re.split(r"[,&]| and | et al", str(surname).strip(), 1)[0]
    sur = re.sub(r"[^a-z]", "", sur.lower())
    return "%s:%s" % (sur, str(year).strip().lower()) if sur else None


def cite_refs(text):
    out = []
    for sur, yr in CITE_INLINE.findall(str(text or "")):
        k = cite_key(sur, yr)
        if k and k not in out:
            out.append(k)
    return out


def read(path):
    wb = openpyxl.load_workbook(path, data_only=True)
    w1 = wb["Table 1 Materials Carbon Data"]
    w2 = wb["Table 2 Site Elements Data"]
    wb_ref = wb["Reference Table B Full Bibliogr"]

    g1 = lambda r, c: w1.cell(r, c).value
    g2 = lambda r, c: w2.cell(r, c).value

    assert str(g1(46, 1)).startswith("Material #"), "Table 1c header moved"
    assert str(g1(202, 1)).startswith("Ecosystem #"), "Table 1e header moved"
    assert str(g2(2, 2)).startswith("Item Ref"), "Table 2 header moved"

    out = {}

    # ---- modifiers -------------------------------------------------------
    mods = {}
    for r in range(*T1A):
        cat, note = clean(g1(r, 2)), clean(g1(r, 3))
        lo, me, hi = num(g1(r, 4)), num(g1(r, 5)), num(g1(r, 6))
        if not cat or lo is None:
            continue
        key = family(cat, note)
        if key is None:
            key = slug("", cat.split("(")[0])
        mods.setdefault(key, []).append(
            {"n": cat, "note": note, "f": [lo, me, hi]})
    out["modifiers"] = mods

    # ---- solids, per cubic metre ----------------------------------------
    solids = {}
    for r in range(*T1C):
        no, cat, name = clean(g1(r, 1)), clean(g1(r, 2)), clean(g1(r, 3))
        cf = [num(g1(r, 4)), num(g1(r, 5)), num(g1(r, 6))]
        rho = num(g1(r, 8))
        units = str(g1(r, 7) or "")
        if not no or None in cf:
            continue
        if "M^3" in units:
            # the factor is already per cubic metre and no density is given
            # (earthwork, 44.01-44.04); applying one would zero the row
            rho, per = None, cf
        elif rho:
            per = [c * rho for c in cf]
        else:
            continue
        put(solids, slug(cat, name), {
            "n": name, "cat": cat, "rho": rho, "cf": cf,
            "lo": round(per[0], 2), "me": round(per[1], 2),
            "hi": round(per[2], 2),
            "st": num(g1(r, 9)) or 0, "sq": 0,
            "repl": num(g1(r, 11)), "mod": family(cat, name),
            "stage": stage_of(name),
            # two rows share Material # 6.01, so the sheet row disambiguates
            "src": "T1c:%s@%d" % (no, r), "cite": clean(g1(r, 13)),
        }, "solids")
    out["solids"] = solids

    # ---- the per-square-metre layers Table 2 defines ---------------------
    layers, items, linear = {}, {}, {}
    for r in range(3, w2.max_row + 1):
        ref = clean(g2(r, 2))
        if not ref:
            continue
        desc = clean(g2(r, 5))
        me = num(g2(r, 23))
        if me is None:
            continue
        rec = {
            "n": desc, "cat": clean(g2(r, 4)),
            "lo": round(num(g2(r, 22)) or 0, 3), "me": round(me, 3),
            "hi": round(num(g2(r, 24)) or 0, 3),
            "sq": round(num(g2(r, 25)) or 0, 3),
            "st": round(num(g2(r, 26)) or 0, 3),
            "mat": clean(g2(r, 7)), "mod": family(g2(r, 4), g2(r, 7)),
            "repl": num(g2(r, 20)), "stage": stage_of(desc),
            "src": "T2:" + ref,
        }
        unit = unit_of(desc)
        if unit == "ea":
            put(items, slug(rec["cat"], desc), dict(rec, unit="ea"), "items/T2")
        elif unit == "m":
            # Some of these are stated per linear metre and some per square
            # metre assuming one linear metre in each - the workbook says so in
            # the description, not in a column. Flagged for checking.
            rec["check"] = "unit stated in description only"
            put(linear, slug(rec["cat"], desc), dict(rec, unit="m"), "linear/T2")
        else:
            rec["mm"] = mm_of(desc)
            layers["t2." + ref] = rec

    # ---- planting and ecosystems, per square metre and per each ----------
    planting = {}
    for r in range(*T1D):
        no, cat, name = clean(g1(r, 1)), clean(g1(r, 2)), clean(g1(r, 3))
        lo, me, hi = num(g1(r, 4)), num(g1(r, 5)), num(g1(r, 6))
        if not no or me is None:
            continue
        group = "Tree planting" if re.search(r"tree", str(name), re.I)             else "Planting"
        put(planting, slug(group, name), {
            "n": name, "cat": group, "unit": "m2",
            "lo": lo, "me": me, "hi": hi, "sq": 0, "st": 0,
            "kg": num(g1(r, 8)), "src": "T1d:" + no, "cite": clean(g1(r, 13)),
            "stage": stage_of(name),
        }, "planting/1d")
        # the same row may also carry a per-each figure
        ea = [num(g1(r, 14)), num(g1(r, 15)), num(g1(r, 16))]
        if None not in ea:
            put(items, slug(group, name), {
                "n": name, "cat": group, "unit": "ea",
                "lo": ea[0], "me": ea[1], "hi": ea[2], "sq": 0, "st": 0,
                "kg": num(g1(r, 18)), "src": "T1d:" + no,
                "cite": clean(g1(r, 13)), "stage": stage_of(name),
            }, "items/1d")

    for r in range(*T1E):
        no, cat, name = clean(g1(r, 1)), clean(g1(r, 2)), clean(g1(r, 3))
        if not no or not name:
            continue
        put(planting, slug("ecosystem", name), {
            "n": name, "cat": "Ecosystem - " + str(cat), "unit": "m2",
            "lo": 0, "me": 0, "hi": 0,
            "st": num(g1(r, 9)) or 0, "sq": num(g1(r, 10)) or 0,
            "src": "T1e:" + no, "cite": clean(g1(r, 13)), "stage": "concept",
        }, "planting/1e")

    # ---- product proxies, where Table 2 does not already carry one ------
    # Table 2 states what a product costs installed over the study period;
    # Table 1c states the bare product. Where both exist the installed figure
    # is the one to use, so 1c only fills the gaps.
    seen = set(re.sub(r"[^a-z0-9]", "", (v.get("n") or "").lower())
               for v in list(items.values()) + list(linear.values()))
    for r in range(*T1P):
        no, cat, name = clean(g1(r, 1)), clean(g1(r, 2)), clean(g1(r, 3))
        me = num(g1(r, 5))
        if not no or me is None or not name:
            continue
        if re.sub(r"[^a-z0-9]", "", name.lower()) in seen:
            continue
        unit = {"kgc02e/ea": "ea", "kgc02e/m": "m"}.get(
            str(g1(r, 7)).strip().lower(), "m2")
        rec = {"n": name, "cat": cat or "Proxy", "unit": unit,
               "lo": num(g1(r, 4)), "me": me, "hi": num(g1(r, 6)),
               "sq": 0, "st": 0, "kg": num(g1(r, 8)),
               "src": "T1c:" + no, "cite": clean(g1(r, 13)),
               "stage": stage_of(name),
               "check": "bare product, not an installed figure"}
        key = slug(cat, name)
        put(linear if unit == "m" else items, key, rec, "proxy/T1c")

    # the six tree classes, derived from the ecosystem rates and one stock row
    eco = dict((rec["src"].split(":")[1], rec) for rec in planting.values()
               if rec["src"].startswith("T1e:"))
    stock = next((r for r in items.values()
                  if r["src"] == "T1d:" + TREE_STOCK), None)
    if stock:
        for key, rec in trees(eco, stock).items():
            put(items, key, rec, "trees")

    out["surfaces"] = {"layers": layers, "planting": planting,
                       "buildups": buildups(wb["Table 3 Site Landuse Data Set"],
                                            layers)}
    out["items"] = items
    out["linear"] = linear

    # ---- bibliography ----------------------------------------------------
    bib = {}
    for r in range(1, wb_ref.max_row + 1):
        v = clean(wb_ref.cell(r, 1).value)
        if not v or len(v) < 25 or v.startswith("Reference Table"):
            continue
        m = re.match(r"^(.+?)\s*\(((?:19|20)\d{2}[a-z]?|n\.d\.)\)", v)
        if not m:
            continue
        k = cite_key(m.group(1), m.group(2))
        if k:
            bib.setdefault(k, {"ref": v, "year": m.group(2)})
    out["bibliography"] = bib

    # resolve every row's prose citation into bibliography keys
    missing = set()
    for table in (out["solids"], out["items"], out["linear"],
                  out["surfaces"]["planting"]):
        for rec in table.values():
            keys = cite_refs(rec.get("cite"))
            if keys:
                rec["refs"] = keys
                missing.update(k for k in keys if k not in bib)
    out["unresolved"] = sorted(missing)
    return out


# What the client is allowed to know. Everything else is a carbon figure or
# resolves to one, so it stays on the server.
#
# "cite" is the trap: the workbook's prose citations quote the factors inside
# them ("L.179,M.236,H.324, (Carlisle et al., 2021)"), so shipping the prose
# would ship the dataset. Only the resolved keys travel.
PUBLIC_FIELDS = {"n", "cat", "unit", "mm", "mat", "mod", "src", "refs",
                 "check", "layers", "from", "stage"}
PRIVATE_FIELDS = {"lo", "me", "hi", "st", "sq", "cf", "rho", "repl", "kg",
                  "cite"}
# the only number a catalogue entry may carry: a construction thickness, which
# describes what is being built, not what it emits
PUBLIC_NUMERIC = {"mm"}


def split(rec):
    pub = dict((k, v) for k, v in rec.items() if k in PUBLIC_FIELDS)
    prv = dict((k, v) for k, v in rec.items() if k in PRIVATE_FIELDS)
    unknown = set(rec) - PUBLIC_FIELDS - PRIVATE_FIELDS
    assert not unknown, "field not classified as public or private: %s" % unknown
    return pub, prv


def split_table(table):
    pub, prv = {}, {}
    for key, rec in table.items():
        pub[key], prv[key] = split(rec)
    return pub, prv


# A tree is counted, not measured: the user says which of these a group of
# models is, and the tool counts the objects. Sequestration is published per
# square metre of a landscape at a given tree cover, so a per-tree figure is
# that rate times the ground one tree occupies at its spacing - which is how
# the cover percentage was defined in the first place.
#
# Nursery stock is a second, far smaller dimension: 0.52 to 16.98 kgCO2e a
# tree against hundreds sequestered, so one typical default stands for all
# three sizes rather than multiplying the menu by three.
TREE_CLASSES = [
    ("large",  "N17", "P17", 12.0, "12 m on centre, 17% cover"),
    ("medium", "N18", "P18", 6.0,  "6 m on centre, 35% cover"),
    ("small",  "N19", "P19", 4.0,  "4 m on centre, 50% cover"),
]
TREE_STOCK = "107.01"   # 5 cm caliper balled-and-burlapped, the usual spec


def trees(eco, stock):
    """eco: Table 1e rows by ecosystem number. stock: the 1d planting row."""
    out = {}
    for size, new, kept, spacing, note in TREE_CLASSES:
        area = spacing ** 2
        for state, no in (("new", new), ("existing", kept)):
            row = eco.get(no)
            if not row:
                continue
            planting = stock if state == "new" else {"lo": 0, "me": 0, "hi": 0}
            out["tree.%s.%s" % (state, size)] = {
                "n": "%s tree, %s" % (size.capitalize(),
                                      "newly planted" if state == "new"
                                      else "existing, retained"),
                "cat": "Trees", "unit": "ea", "stage": "concept",
                "lo": round(planting["lo"], 3), "me": round(planting["me"], 3),
                "hi": round(planting["hi"], 3),
                "sq": round((row["sq"] or 0) * area, 1),
                "st": round((row["st"] or 0) * area, 1),
                "src": "T1e:%s x %g m2%s" % (no, area,
                        " + T1d:" + TREE_STOCK if state == "new" else ""),
                "refs": row.get("refs", []),
                "check": "per tree = published rate per m2 x %g m2, the ground "
                         "one tree holds at %s" % (area, note),
            }
    return out


def buildups(w3, layers):
    """The constructions Table 3 defines, with the site-content assumptions
    taken out.

    A land use is a weighted bag of elements: the paving at 83-95% of the
    area, then a few percent each of retaining wall, drainage, furniture and
    lighting. Keeping the whole bag double counts against anything the user
    has modelled, so only the elements that cover the area are kept - and only
    those measured per square metre, since a handrail or a light is a thing
    the user draws, not a layer of the ground.

    Several land uses then collapse onto one construction: the three
    pedestrian concrete types differ only in how much wall was assumed, so
    they become one 100mm concrete paving that names all three as its source.
    """
    rows, cur = [], None
    for r in range(3, w3.max_row + 1):
        ref = w3.cell(r, 1).value
        if ref is not None and str(ref).strip():
            cur = {"ref": str(ref), "typ": clean(w3.cell(r, 2).value),
                   "t1": clean(w3.cell(r, 3).value),
                   "t2": clean(w3.cell(r, 4).value), "sub": []}
            rows.append(cur)
        item, pct = w3.cell(r, 7).value, w3.cell(r, 9).value
        if cur is not None and item is not None:
            cur["sub"].append((str(item), pct or 0))

    found = {}
    for lu in rows:
        if lu["typ"] != "Hardscape":
            continue
        if lu["t1"] in NOT_GROUND_CAT or NOT_GROUND_NAME.search(lu["t2"] or ""):
            continue
        core = [i for i, p in lu["sub"]
                if p and p >= CORE_SHARE and ("t2." + i) in layers
                and not SERVICES.search(layers["t2." + i]["n"])]
        if not core:
            continue
        sig = tuple(sorted(core))
        hit = found.get(sig)
        if hit:
            hit["from"].append(lu["ref"])
            continue
        found[sig] = {"n": buildup_name(lu["t2"], lu["t1"]),
                      "cat": lu["t1"], "unit": "m2", "stage": "concept",
                      "layers": ["t2." + i for i in core],
                      "from": [lu["ref"]],
                      "src": "T3:" + lu["ref"]}

    out = {}
    for rec in found.values():
        mm = sum(layers[l].get("mm") or 0 for l in rec["layers"])
        key = slug(rec["cat"], rec["n"])
        if mm:
            rec["mm"] = mm
        put(out, key, rec, "buildups")
    return out


def main():
    path = (sys.argv[1] if len(sys.argv) > 1
            else os.environ.get("CARBONTOOLS_V3"))
    if not path or not os.path.exists(path):
        sys.exit("usage: extract_v3.py <Carbon Data Set Landscape ... .xlsx>")

    data = read(path)
    os.makedirs(OUT, exist_ok=True)

    with io.open(path, "rb") as fh:
        digest = hashlib.sha256(fh.read()).hexdigest()[:8]
    version = "v3+" + digest
    meta = {"source": "Carbon Conscience Landscape Data Set v3 (Sasaki, 2024)",
            "version": version,
            "generated_by": "tools/extract_v3.py"}

    cat_solids, fac_solids = split_table(data["solids"])
    cat_layers, fac_layers = split_table(data["surfaces"]["layers"])
    cat_plant, fac_plant = split_table(data["surfaces"]["planting"])
    cat_items, fac_items = split_table(data["items"])
    cat_lin, fac_lin = split_table(data["linear"])
    cat_build, _ = split_table(data["surfaces"]["buildups"])

    catalogue = {
        "_meta": dict(meta, holds="names and construction only, no carbon figures"),
        "solids": cat_solids,
        "surfaces": {"layers": cat_layers, "planting": cat_plant,
                     "buildups": cat_build},
        "items": cat_items,
        "linear": cat_lin,
        # the modifier names are a menu; their multipliers are figures
        "modifiers": dict((fam, [{"n": o["n"], "note": o["note"]} for o in opts])
                          for fam, opts in data["modifiers"].items()),
        "bibliography": data["bibliography"],
    }
    factors = {
        "_meta": dict(meta, holds="carbon figures - never served to a client",
                      licence="signed agreement with Sasaki; not for redistribution"),
        "solids": fac_solids,
        "surfaces": {"layers": fac_layers, "planting": fac_plant},
        "items": fac_items,
        "linear": fac_lin,
        "modifiers": data["modifiers"],
    }

    for name, payload in (("catalogue.json", catalogue),
                          ("factors.json", factors)):
        with io.open(os.path.join(OUT, name), "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1, sort_keys=True)
        print("  %-16s %6.1f KB" % (name,
              os.path.getsize(os.path.join(OUT, name)) / 1024.0))

    print("  version          %s" % version)
    if data["unresolved"]:
        print("  %d citations do not resolve, e.g. %s"
              % (len(data["unresolved"]), ", ".join(data["unresolved"][:4])))
    if CLASHES:
        print("  %d key clashes, numbered:" % len(CLASHES))
        for c in CLASHES:
            print("     ", c)
    print("written to", OUT)


if __name__ == "__main__":
    main()
