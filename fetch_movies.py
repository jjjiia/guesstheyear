#!/usr/bin/env python3
"""Fetch US films from Wikidata: title, US release date, director(s), main cast, genre(s).

Steps (each cached to data/cache/ so the script can be re-run / resumed):
  1. SPARQL: list every item that is instance-of film (Q11424) with country of origin US (Q30).
  2. wbgetentities API (50 ids/request): full claims + labels. Unlike SPARQL this preserves
     statement order, which is the best available proxy for cast billing order.
  3. SPARQL (VALUES batches): English labels for every director / actor / genre id.
  3b. SPARQL: runtime (duration, P2047) for every US film, converted to minutes.
  4. Write data/movies.csv, data/movies.json, data/cast.csv.

Stdlib only. Usage: python3 fetch_movies.py
"""
import csv
import json
import os
import sys
import time
import urllib.parse
import urllib.request

UA = "us-movies-dataset/0.1 (personal research script; python-urllib)"
SPARQL = "https://query.wikidata.org/sparql"
API = "https://www.wikidata.org/w/api.php"
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "data")
CACHE = os.path.join(OUT, "cache")
MAIN_CAST_N = 5
US, WORLDWIDE = "Q30", "Q13780930"


def http(url, data=None, accept="application/json", tries=6):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, "Accept": accept})
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read())
        except Exception as e:  # 429 / 5xx / timeouts: back off and retry
            wait = 5 * 2 ** i
            print(f"  ! {e} - retrying in {wait}s", file=sys.stderr)
            time.sleep(wait)
    raise RuntimeError(f"giving up on {url[:120]}")


def sparql(query):
    body = urllib.parse.urlencode({"query": query}).encode()
    return http(SPARQL, data=body, accept="application/sparql-results+json")["results"]["bindings"]


def qid(uri):
    return uri.rsplit("/", 1)[-1]


# ---------- step 1: film ids ----------
def film_ids():
    path = os.path.join(CACHE, "film_ids.json")
    if os.path.exists(path):
        return json.load(open(path))
    print("step 1: listing US films via SPARQL")
    rows = sparql("SELECT DISTINCT ?f WHERE { ?f wdt:P31 wd:Q11424 ; wdt:P495 wd:Q30 . }")
    ids = sorted({qid(r["f"]["value"]) for r in rows}, key=lambda q: int(q[1:]))
    json.dump(ids, open(path, "w"))
    print(f"  {len(ids)} films")
    return ids


# ---------- step 2: entity claims ----------
KEEP = ("P577", "P57", "P161", "P136", "P345")


def slim(entity):
    """Keep only what we need so the cache stays small."""
    labels = entity.get("labels", {})
    title = (labels.get("en") or labels.get("mul") or {}).get("value")
    claims = {}
    for p in KEEP:
        out = []
        for st in entity.get("claims", {}).get(p, []):
            if st.get("rank") == "deprecated":
                continue
            snak = st["mainsnak"]
            if snak.get("snaktype") != "value":
                continue
            v = snak["datavalue"]["value"]
            item = {"rank": st.get("rank")}
            if p == "P577":
                item["time"], item["precision"] = v["time"], v["precision"]
                item["places"] = [
                    q["datavalue"]["value"]["id"]
                    for q in st.get("qualifiers", {}).get("P291", [])
                    if q.get("snaktype") == "value"
                ]
            elif p == "P345":
                item["v"] = v
            else:
                item["v"] = v["id"]
            out.append(item)
        claims[p] = out
    return {"title": title, "claims": claims}


def fetch_entities(ids):
    path = os.path.join(CACHE, "entities.jsonl")
    done = set()
    if os.path.exists(path):
        with open(path) as f:
            for line in f:
                done.add(json.loads(line)["id"])
    todo = [i for i in ids if i not in done]
    print(f"step 2: entity data - {len(done)} cached, {len(todo)} to fetch")
    with open(path, "a") as f:
        for n in range(0, len(todo), 50):
            batch = todo[n : n + 50]
            url = API + "?" + urllib.parse.urlencode({
                "action": "wbgetentities", "ids": "|".join(batch), "props": "labels|claims",
                "languages": "en|mul", "format": "json", "maxlag": 5,
            })
            data = http(url)
            if "error" in data:  # maxlag etc.
                print("  ! api error", data["error"].get("code"), "- sleeping 10s", file=sys.stderr)
                time.sleep(10)
                data = http(url)
            for eid, ent in data.get("entities", {}).items():
                if "missing" in ent:
                    f.write(json.dumps({"id": eid, "title": None, "claims": {}}) + "\n")
                else:
                    f.write(json.dumps({"id": eid, **slim(ent)}) + "\n")
            f.flush()
            if (n // 50) % 20 == 0:
                print(f"  {len(done) + n + len(batch)}/{len(ids)}")
    ents = {}
    with open(path) as f:
        for line in f:
            e = json.loads(line)
            ents[e["id"]] = e
    return ents


# ---------- step 3: labels ----------
def fetch_labels(qids):
    path = os.path.join(CACHE, "labels.json")
    labels = json.load(open(path)) if os.path.exists(path) else {}
    todo = sorted(q for q in qids if q not in labels)
    print(f"step 3: labels - {len(labels)} cached, {len(todo)} to fetch")
    for n in range(0, len(todo), 2000):
        batch = todo[n : n + 2000]
        values = " ".join("wd:" + q for q in batch)
        rows = sparql(f"""
            SELECT ?i ?en ?mul WHERE {{
              VALUES ?i {{ {values} }}
              OPTIONAL {{ ?i rdfs:label ?en  FILTER(LANG(?en) = "en") }}
              OPTIONAL {{ ?i rdfs:label ?mul FILTER(LANG(?mul) = "mul") }}
            }}""")
        for r in rows:
            lab = (r.get("en") or r.get("mul") or {}).get("value")
            labels[qid(r["i"]["value"])] = lab
        for q in batch:
            labels.setdefault(q, None)
        json.dump(labels, open(path, "w"))
        print(f"  {min(n + 2000, len(todo))}/{len(todo)}")
        time.sleep(1)
    return labels


# ---------- step 4: assemble ----------
def fmt_date(t, precision):
    """'+1994-07-06T00:00:00Z' -> '1994-07-06' / '1994-07' / '1994' by precision."""
    sign = "-" if t.startswith("-") else ""
    ymd = t.lstrip("+-").split("T")[0]
    if precision >= 11:
        return sign + ymd
    if precision == 10:
        return sign + ymd[:7]
    return sign + ymd[:4]


def pick_date(stmts):
    """Earliest year; within that year prefer more precise, then earlier."""
    if not stmts:
        return None
    def key(s):
        ymd = s["time"].lstrip("+").split("T")[0]
        year = int(s["time"][:1] + ymd.split("-")[0]) if s["time"][0] == "-" else int(ymd.split("-")[0])
        return (year, -s["precision"], ymd)
    s = min(stmts, key=key)
    return fmt_date(s["time"], s["precision"])


def us_release(dates):
    us = [d for d in dates if US in d["places"]]
    if us:
        return pick_date(us), "us"
    unq = [d for d in dates if not d["places"] or WORLDWIDE in d["places"]]
    if unq:
        return pick_date(unq), "unqualified"
    return None, ("foreign_only" if dates else "none")


def ordered_unique(seq):
    seen, out = set(), []
    for x in seq:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


# ---------- step 3b: runtimes ----------
UNIT_MINUTES = {"Q7727": 1, "Q25235": 60, "Q11574": 1 / 60}  # minute, hour, second


def fetch_runtimes():
    """{film qid: runtime in minutes}. Uses the first non-deprecated duration with a time unit."""
    path = os.path.join(CACHE, "runtimes.json")
    if os.path.exists(path):
        return json.load(open(path))
    print("step 3b: fetching runtimes via SPARQL")
    rows = sparql("""
        SELECT ?f ?amount ?unit ?rank WHERE {
          ?f wdt:P31 wd:Q11424 ; wdt:P495 wd:Q30 ; p:P2047 ?st .
          ?st psv:P2047 [ wikibase:quantityAmount ?amount ; wikibase:quantityUnit ?unit ] ;
              wikibase:rank ?rank .
        }""")
    best = {}  # prefer preferred-rank statements, then the longest (usually the theatrical cut)
    for r in rows:
        if r["rank"]["value"].endswith("DeprecatedRank"):
            continue
        mult = UNIT_MINUTES.get(qid(r["unit"]["value"]))
        if not mult:
            continue
        mins = round(float(r["amount"]["value"]) * mult)
        if mins <= 0:
            continue
        key = (r["rank"]["value"].endswith("PreferredRank"), mins)
        f = qid(r["f"]["value"])
        if f not in best or key > best[f]:
            best[f] = key
    out = {f: k[1] for f, k in best.items()}
    json.dump(out, open(path, "w"))
    print(f"  {len(out)} films with a runtime")
    return out


def main():
    os.makedirs(CACHE, exist_ok=True)
    ids = film_ids()
    ents = fetch_entities(ids)

    need = set()
    for e in ents.values():
        for p in ("P57", "P161", "P136"):
            need.update(s["v"] for s in e["claims"].get(p, []))
    labels = fetch_labels(need)
    runtimes = fetch_runtimes()
    L = lambda q: labels.get(q) or q

    movies, cast_rows = [], []
    for fid in ids:
        e = ents.get(fid)
        if not e:
            continue
        c = e["claims"]
        dates = c.get("P577", [])
        us_date, src = us_release(dates)
        directors = ordered_unique(s["v"] for s in c.get("P57", []))
        cast = ordered_unique(s["v"] for s in c.get("P161", []))
        genres = ordered_unique(s["v"] for s in c.get("P136", []))
        imdb = next((s["v"] for s in c.get("P345", [])), None)
        movies.append({
            "wikidata_id": fid,
            "title": e["title"] or fid,
            "us_release_date": us_date,
            "us_release_source": src,
            "earliest_release_any": pick_date(dates),
            "directors": [L(q) for q in directors],
            "main_cast": [L(q) for q in cast[:MAIN_CAST_N]],
            "cast_count": len(cast),
            "runtime_minutes": runtimes.get(fid),
            "genres": [L(q) for q in genres],
            "imdb_id": imdb,
        })
        for pos, q in enumerate(cast, 1):
            cast_rows.append({"wikidata_id": fid, "position": pos, "actor_id": q, "actor": L(q)})

    movies.sort(key=lambda m: (m["us_release_date"] or "9999", m["title"]))
    json.dump(movies, open(os.path.join(OUT, "movies.json"), "w"), ensure_ascii=False)
    cols = list(movies[0].keys())
    with open(os.path.join(OUT, "movies.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for m in movies:
            w.writerow({k: " | ".join(v) if isinstance(v, list) else v for k, v in m.items()})
    with open(os.path.join(OUT, "cast.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["wikidata_id", "position", "actor_id", "actor"])
        w.writeheader()
        w.writerows(cast_rows)

    from collections import Counter
    print(f"\nwrote {len(movies)} movies -> data/movies.csv, data/movies.json; {len(cast_rows)} cast rows -> data/cast.csv")
    print("us_release_source:", dict(Counter(m["us_release_source"] for m in movies)))
    print("with director:", sum(bool(m["directors"]) for m in movies),
          "| with cast:", sum(bool(m["main_cast"]) for m in movies),
          "| with genre:", sum(bool(m["genres"]) for m in movies),
          "| with runtime:", sum(bool(m["runtime_minutes"]) for m in movies))


if __name__ == "__main__":
    main()
