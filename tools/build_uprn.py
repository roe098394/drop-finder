#!/usr/bin/env python3
"""
Build per-postcode property-coordinate shards for Drop Finder.

Combines two free Open Government Licence datasets:
  * OS Open UPRN  (UPRN -> LATITUDE, LONGITUDE)            ~591 MB zip
  * ONSUD         (UPRN -> postcode `pcds`)                ~1.2 GB zip

Output: data/uprn/<district>.json  e.g. NE12.json
          { "NE12 9QL": [[lat,lon], ...], ... }
        data/uprn/index.json  { "generated": "...", "prefixes": [...],
                                 "districts": {"NE12": 1234, ...} }

Run (read-only on the zips; writes only the output dir):
  python -I tools/build_uprn.py --uprn C:\\df\\_src\\openuprn.zip \\
         --onsud C:\\df\\_src\\onsud.zip --out data/uprn --prefix NE

Re-run quarterly with fresh zips to refresh. Add areas with --prefix NE --prefix DH ...
"""
import argparse, csv, io, json, os, sys, zipfile, datetime, collections

csv.field_size_limit(1 << 24)


def find_col(header, *candidates):
    low = [h.strip().lower() for h in header]
    for cand in candidates:
        if cand in low:
            return low.index(cand)
    return -1


def district_of(pc):
    # outcode = text before the space in a normalised postcode ("NE12 9QL" -> "NE12")
    pc = pc.strip().upper()
    if " " in pc:
        return pc.split(" ", 1)[0]
    # no space: incode is always last 3 chars
    return pc[:-3] if len(pc) > 3 else pc


def iter_csv_members(zf):
    for info in zf.infolist():
        if info.is_dir() or not info.filename.lower().endswith(".csv"):
            continue
        yield info


def load_uprn_to_postcode(onsud_zip, prefixes):
    """Pass 1: UPRN -> postcode for postcodes whose outcode starts with a wanted prefix."""
    pref = tuple(p.upper() for p in prefixes)
    mapping = {}
    header_reported = False
    with zipfile.ZipFile(onsud_zip) as zf:
        members = list(iter_csv_members(zf))
        if not members:
            sys.exit("No CSV members found inside ONSUD zip: " + onsud_zip)
        for info in members:
            with zf.open(info) as raw:
                txt = io.TextIOWrapper(raw, encoding="utf-8-sig", newline="")
                rdr = csv.reader(txt)
                try:
                    header = next(rdr)
                except StopIteration:
                    continue
                ui = find_col(header, "uprn")
                pi = find_col(header, "pcds", "pcd", "postcode")
                if not header_reported:
                    print("ONSUD header (%s): %s" % (info.filename, ",".join(header)))
                    header_reported = True
                if ui < 0 or pi < 0:
                    # Skip non-data members (e.g. the included user guide folder has none)
                    continue
                for row in rdr:
                    if len(row) <= max(ui, pi):
                        continue
                    pc = row[pi].strip().upper()
                    if not pc:
                        continue
                    if district_of(pc).startswith(pref):
                        mapping[row[ui].strip()] = pc
    return mapping


def attach_coords(uprn_zip, uprn_to_pc):
    """Pass 2: stream OS Open UPRN, bucket [lat,lon] per postcode."""
    buckets = collections.defaultdict(list)
    matched = 0
    with zipfile.ZipFile(uprn_zip) as zf:
        members = list(iter_csv_members(zf))
        if not members:
            sys.exit("No CSV members found inside OS Open UPRN zip: " + uprn_zip)
        for info in members:
            with zf.open(info) as raw:
                txt = io.TextIOWrapper(raw, encoding="utf-8-sig", newline="")
                rdr = csv.reader(txt)
                header = next(rdr)
                ui = find_col(header, "uprn")
                la = find_col(header, "latitude", "lat")
                lo = find_col(header, "longitude", "lon", "long")
                if ui < 0 or la < 0 or lo < 0:
                    sys.exit("OS Open UPRN header missing UPRN/LAT/LON: " + ",".join(header))
                for row in rdr:
                    if len(row) <= max(ui, la, lo):
                        continue
                    pc = uprn_to_pc.get(row[ui].strip())
                    if pc is None:
                        continue
                    try:
                        lat = round(float(row[la]), 6)
                        lon = round(float(row[lo]), 6)
                    except ValueError:
                        continue
                    buckets[pc].append([lat, lon])
                    matched += 1
    return buckets, matched


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--uprn", required=True, help="OS Open UPRN zip")
    ap.add_argument("--onsud", required=True, help="ONSUD zip")
    ap.add_argument("--out", required=True, help="output dir (data/uprn)")
    ap.add_argument("--prefix", action="append", required=True,
                    help="postcode-area/outcode prefix to keep, e.g. NE (repeatable)")
    args = ap.parse_args()

    print("Pass 1: ONSUD UPRN->postcode for prefixes", args.prefix, "...")
    u2pc = load_uprn_to_postcode(args.onsud, args.prefix)
    print("  kept %d UPRNs" % len(u2pc))
    if not u2pc:
        sys.exit("No UPRNs matched the prefixes; check ONSUD columns/prefix.")

    print("Pass 2: OS Open UPRN coordinates ...")
    buckets, matched = attach_coords(args.uprn, u2pc)
    print("  attached coords to %d properties across %d postcodes" % (matched, len(buckets)))

    # shard by district
    os.makedirs(args.out, exist_ok=True)
    by_district = collections.defaultdict(dict)
    for pc, pts in buckets.items():
        by_district[district_of(pc)][pc] = pts

    index = {"generated": datetime.date.today().isoformat(),
             "prefixes": [p.upper() for p in args.prefix],
             "districts": {}}
    for dist, pcs in sorted(by_district.items()):
        with open(os.path.join(args.out, dist + ".json"), "w", encoding="utf-8") as f:
            json.dump(pcs, f, separators=(",", ":"))
        index["districts"][dist] = sum(len(v) for v in pcs.values())
    with open(os.path.join(args.out, "index.json"), "w", encoding="utf-8") as f:
        json.dump(index, f, separators=(",", ":"))

    print("Wrote %d district files to %s" % (len(by_district), args.out))


if __name__ == "__main__":
    main()
