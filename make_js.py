#!/usr/bin/env python3
"""Convert data/movies.csv into data/movies.js so index.html can load it via <script>
(works when the page is opened straight from disk, where fetch() of a CSV is blocked).

Each movie is an array: [title, us_release_date, directors, main_cast, genres, imdb_id, wikidata_id]
List fields are joined with "|". Usage: python3 make_js.py
"""
import csv
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
src = os.path.join(HERE, "data", "movies.csv")
dst = os.path.join(HERE, "data", "movies.js")

rows = []
with open(src, newline="") as f:
    for r in csv.DictReader(f):
        clean = lambda s: "|".join(x.strip() for x in s.split("|") if x.strip())
        if not (clean(r["directors"]) or clean(r["main_cast"]) or clean(r["genres"])):
            continue  # no clues to show in the game
        rt = r.get("runtime_minutes", "")
        if not rt or not 60 <= int(rt) < 300:
            continue  # only feature-length films with a known runtime (60-299 min)
        rows.append([
            r["title"], r["us_release_date"], clean(r["directors"]), clean(r["main_cast"]),
            clean(r["genres"]), r["imdb_id"], r["wikidata_id"],
        ])

with open(dst, "w") as f:
    f.write("window.MOVIES=")
    json.dump(rows, f, ensure_ascii=False, separators=(",", ":"))
    f.write(";\n")
print(f"wrote {len(rows)} movies -> {dst} ({os.path.getsize(dst) / 1e6:.1f} MB)")
