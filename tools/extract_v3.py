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
            "repl": num(g2(r, 20)),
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
        }, "planting/1d")
        # the same row may also carry a per-each figure
        ea = [num(g1(r, 14)), num(g1(r, 15)), num(g1(r, 16))]
        if None not in ea:
            put(items, slug(group, name), {
                "n": name, "cat": group, "unit": "ea",
                "lo": ea[0], "me": ea[1], "hi": ea[2], "sq": 0, "st": 0,
                "kg": num(g1(r, 18)), "src": "T1d:" + no,
                "cite": clean(g1(r, 13)),
            }, "items/1d")

    for r in range(*T1E):
        no, cat, name = clean(g1(r, 1)), clean(g1(r, 2)), clean(g1(r, 3))
        if not no or not name:
            continue
        put(planting, slug("ecosystem", name), {
            "n": name, "cat": "Ecosystem - " + str(cat), "unit": "m2",
            "lo": 0, "me": 0, "hi": 0,
            "st": num(g1(r, 9)) or 0, "sq": num(g1(r, 10)) or 0,
            "src": "T1e:" + no, "cite": clean(g1(r, 13)),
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
               "check": "bare product, not an installed figure"}
        key = slug(cat, name)
        put(linear if unit == "m" else items, key, rec, "proxy/T1c")

    out["surfaces"] = {"layers": layers, "planting": planting, "buildups": {}}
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


def main():
    path = (sys.argv[1] if len(sys.argv) > 1
            else os.environ.get("CARBONTOOLS_V3"))
    if not path or not os.path.exists(path):
        sys.exit("usage: extract_v3.py <Carbon Data Set Landscape ... .xlsx>")

    data = read(path)
    os.makedirs(OUT, exist_ok=True)
    meta = {"source": "Carbon Conscience Landscape Data Set v3 (Sasaki, 2024)",
            "licence": "see NOTICE.md - not for redistribution",
            "generated_by": "tools/extract_v3.py"}

    files = {
        "solids.json": {"_meta": dict(meta, basis="volume", unit="m3"),
                        "items": data["solids"]},
        "surfaces.json": {"_meta": dict(meta, basis="area", unit="m2"),
                          **data["surfaces"]},
        "items.json": {"_meta": dict(meta, basis="count", unit="ea"),
                       "items": data["items"]},
        "linear.json": {"_meta": dict(meta, basis="length", unit="m"),
                        "items": data["linear"]},
        "modifiers.json": {"_meta": dict(meta, basis="multiplier"),
                           "families": data["modifiers"]},
        "bibliography.json": {"_meta": meta, "entries": data["bibliography"]},
    }
    if data["unresolved"]:
        print("  %d citations do not resolve to the bibliography, e.g. %s"
              % (len(data["unresolved"]), ", ".join(data["unresolved"][:4])))
    for name, payload in files.items():
        with io.open(os.path.join(OUT, name), "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1, sort_keys=True)
        n = len(payload.get("items", payload.get("entries",
                payload.get("families", payload.get("layers", {})))))
        print("  %-20s %4d entries" % (name, n))
    print("  surfaces.json        %4d layers, %d planting, %d build-ups"
          % (len(data["surfaces"]["layers"]), len(data["surfaces"]["planting"]),
             len(data["surfaces"]["buildups"])))
    if CLASHES:
        print("  %d key clashes, numbered:" % len(CLASHES))
        for c in CLASHES:
            print("     ", c)
    print("written to", OUT)


if __name__ == "__main__":
    main()
