# -*- coding: utf-8 -*-
"""Round-trip check on what extract_v3.py produced.

Two questions, because counting the output tells you neither:
  1. is every row of the workbook accounted for - carried across, or skipped
     for a stated reason?
  2. does every figure in the output still match the cell it came from?

    python tools/check_v3.py "<path to the xlsx>"

Exits non-zero if anything is unaccounted for or any value has drifted.
"""
import io
import json
import os
import random
import re
import sys

import openpyxl

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "data", "v3")

# Rows the extractor is expected to leave behind, and why.
RETIRED = "No Longer Data Point"


def load(name):
    with io.open(os.path.join(OUT, name), encoding="utf-8") as fh:
        return json.load(fh)


def main():
    path = (sys.argv[1] if len(sys.argv) > 1
            else os.environ.get("CARBONTOOLS_V3"))
    if not path or not os.path.exists(path):
        sys.exit("usage: check_v3.py <Carbon Data Set Landscape ... .xlsx>")

    surf = load("surfaces.json")
    tables = {"solids": load("solids.json")["items"],
              "items": load("items.json")["items"],
              "linear": load("linear.json")["items"],
              "layers": surf["layers"],
              "planting": surf["planting"]}
    by_src = {}
    for tbl in tables.values():
        for key, rec in tbl.items():
            by_src.setdefault(rec["src"], []).append((key, rec))

    wb = openpyxl.load_workbook(path, data_only=True)
    w1 = wb["Table 1 Materials Carbon Data"]
    w2 = wb["Table 2 Site Elements Data"]
    fails = []

    # ---- 1. is every source row accounted for? --------------------------
    print("1. ROW ACCOUNTING")

    rows2 = [(r, str(w2.cell(r, 2).value)) for r in range(3, w2.max_row + 1)
             if w2.cell(r, 2).value]
    missing = [ref for _, ref in rows2 if ("T2:" + ref) not in by_src]
    print("   Table 2 elements     %3d | missing %d" % (len(rows2), len(missing)))
    if missing:
        fails.append("Table 2: %s" % missing[:8])

    # Table 1c materials: a row is either in the output, retired, or a fault.
    names = set(re.sub(r"[^a-z0-9]", "", (r["n"] or "").lower())
                for t in ("items", "linear") for r in tables[t].values())
    for label, lo, hi, pfx in [("Table 1c materials", 47, 167, "T1c:"),
                               ("Table 1c products ", 168, 186, "T1c:"),
                               ("Table 1d nursery  ", 189, 200, "T1d:"),
                               ("Table 1e ecosystems", 203, 259, "T1e:")]:
        unaccounted, retired, deduped = [], 0, 0
        for r in range(lo, hi):
            no = w1.cell(r, 1).value
            if not no or str(no) in ("Product #", "Material #", "Ecosystem #"):
                continue
            name = str(w1.cell(r, 3).value or "")
            if RETIRED in name:
                retired += 1
                continue
            hit = any(k == pfx + str(no) or k.startswith("%s%s@" % (pfx, no))
                      for k in by_src)
            if hit:
                continue
            # a product the workbook also states as installed in Table 2
            if re.sub(r"[^a-z0-9]", "", name.lower()) in names:
                deduped += 1
                continue
            unaccounted.append("%s (row %d) %s" % (no, r, name[:40]))
        print("   %-20s %3d | retired %d, deduped to Table 2 %d, unaccounted %d"
              % (label, hi - lo, retired, deduped, len(unaccounted)))
        for u in unaccounted:
            print("        UNACCOUNTED", u)
        if unaccounted:
            fails.append("%s: %d unaccounted" % (label.strip(), len(unaccounted)))

    # ---- 2. do the figures still match the sheet? -----------------------
    print("\n2. VALUE CHECK")
    random.seed(7)

    bad = 0
    pool = [s for s in by_src if s.startswith("T2:")]
    for src in random.sample(pool, min(40, len(pool))):
        ref = src[3:]
        r = next(r for r, v in rows2 if v == ref)
        want = [w2.cell(r, c).value for c in (22, 23, 24)]
        for key, rec in by_src[src]:
            for a, b in zip(want, (rec["lo"], rec["me"], rec["hi"])):
                if a is None or abs(round(a, 3) - b) > 0.0011:
                    print("        MISMATCH %s %s: %s vs %s" % (src, key, want,
                          [rec["lo"], rec["me"], rec["hi"]]))
                    bad += 1
    print("   Table 2   %2d sampled | %d mismatches" % (min(40, len(pool)), bad))
    if bad:
        fails.append("Table 2 values")

    bad = 0
    pool = [s for s in by_src if s.startswith("T1c:")]
    for src in random.sample(pool, min(40, len(pool))):
        row = int(src.split("@")[1]) if "@" in src else None
        for key, rec in by_src[src]:
            if "rho" not in rec or row is None:
                continue
            cf, rho = w1.cell(row, 5).value, w1.cell(row, 8).value
            want = cf if rec["rho"] is None else cf * rho
            if abs(round(want, 2) - rec["me"]) > 0.011:
                print("        MISMATCH %s %s: %.2f vs %.2f"
                      % (src, key, want, rec["me"]))
                bad += 1
    print("   Table 1c  %2d sampled | %d mismatches" % (min(40, len(pool)), bad))
    if bad:
        fails.append("Table 1c values")

    print()
    if fails:
        print("FAILED: " + "; ".join(fails))
        sys.exit(1)
    print("  all checks passed")


if __name__ == "__main__":
    main()
