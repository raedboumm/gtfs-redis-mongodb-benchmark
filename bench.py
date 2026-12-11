"""Benchmarks Redis and MongoDB on the same GTFS feed and the same trip-planning queries.

Usage: python bench.py small large     (generate the feeds first with gtfs_gen.py)
Writes results/results.json and results/results.md.

For each dataset size and database it measures:
  - ingestion time and memory/disk footprint
  - latency (p50 / p95 / p99) of each query, one client, N random requests
  - throughput with 16 concurrent clients
  - that both databases return the same answers (correctness check)
"""
import json
import os
import random
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from gtfs_gen import CENTER
from gtfs_store import MongoGTFS, RedisGTFS, read, secs

N = 1000  # requests per query for latency
N_CONCURRENT = 4000  # requests per query for throughput
THREADS = 16


def make_params(folder, rnd):
    """Random but realistic query parameters, built from the feed itself (identical for both DBs)."""
    stops = [s["stop_id"] for s in read(folder, "stops.txt")]
    trips = {}
    for st in read(folder, "stop_times.txt"):
        trips.setdefault(st["trip_id"], []).append((st["stop_id"], secs(st["departure_time"])))
    trip_ids = list(trips)
    direct = []
    while len(direct) < N:
        path = trips[rnd.choice(trip_ids)]
        i, j = sorted(rnd.sample(range(len(path)), 2))  # two stops on the same trip, so a direct trip exists
        direct.append((path[i][0], path[j][0], path[i][1] - rnd.randint(0, 1200)))
    return {
        "stop": [(rnd.choice(stops),) for _ in range(N)],
        "nearby": [(CENTER[0] + rnd.uniform(-0.1, 0.1), CENTER[1] + rnd.uniform(-0.12, 0.12), 500, 10) for _ in range(N)],
        "next_departures": [(rnd.choice(stops), rnd.randint(6 * 3600, 21 * 3600), 10) for _ in range(N)],
        "trip_stops": [(rnd.choice(trip_ids),) for _ in range(N)],
        "direct_trip": direct,
    }


def latency(fn, params):
    for p in params[:50]:  # warm-up
        fn(*p)
    times = []
    for p in params:
        t0 = time.perf_counter()
        fn(*p)
        times.append((time.perf_counter() - t0) * 1000)
    times.sort()
    pct = lambda q: round(times[int(q * (len(times) - 1))], 3)
    return {"mean_ms": round(statistics.mean(times), 3), "p50_ms": pct(0.50), "p95_ms": pct(0.95), "p99_ms": pct(0.99)}


def throughput(fn, params):
    work = (params * (N_CONCURRENT // len(params) + 1))[:N_CONCURRENT]
    t0 = time.perf_counter()
    with ThreadPoolExecutor(THREADS) as pool:
        list(pool.map(lambda p: fn(*p), work))
    return round(N_CONCURRENT / (time.perf_counter() - t0))


def same(a, b, query):
    if query == "nearby":  # distances can differ by ~1 m (different earth radius): compare stop ids only
        return [x[0] for x in a] == [x[0] for x in b]
    return a == b


def run(size):
    folder = os.path.join("data", size)
    rows = sum(1 for _ in read(folder, "stop_times.txt"))
    params = make_params(folder, random.Random(7))
    result = {"size": size, "stop_times": rows, "databases": {}}
    stores = [RedisGTFS(), MongoGTFS()]
    for store in stores:
        print(f"[{size}] loading {store.name} ...", flush=True)
        t0 = time.perf_counter()
        store.load(folder)
        res = {"ingest_s": round(time.perf_counter() - t0, 1), "storage": store.storage(), "queries": {}}
        for q, ps in params.items():
            fn = getattr(store, q)
            res["queries"][q] = {**latency(fn, ps), "ops_per_s_16_clients": throughput(fn, ps)}
            print(f"  {store.name:<8} {q:<16} {res['queries'][q]}", flush=True)
        result["databases"][store.name] = res

    # correctness: both databases must give the same answers
    agree = {}
    for q, ps in params.items():
        a, b = (getattr(s, q) for s in stores)
        agree[q] = f"{sum(same(a(*p), b(*p), q) for p in ps[:300])}/300"
    result["same_answers"] = agree
    print(f"  same answers: {agree}", flush=True)
    return result


def to_markdown(results):
    out = []
    for r in results:
        rd, md = r["databases"]["Redis"], r["databases"]["MongoDB"]
        out.append(f"### Dataset `{r['size']}`: {r['stop_times']:,} stop_times\n")
        out.append("| Metric | Redis | MongoDB |\n|---|---|---|")
        out.append(f"| Ingestion time | {rd['ingest_s']} s | {md['ingest_s']} s |")
        s = md["storage"]
        out.append(f"| Footprint | {rd['storage']['memory_mb']} MB RAM ({rd['storage']['keys']:,} keys) | "
                   f"{s['storage_mb']} MB data on disk (compressed) + {s['index_mb']} MB indexes; "
                   f"{s['data_mb']} MB uncompressed ({s['documents']:,} docs) |")
        out.append("\n| Query | Redis p50 / p95 (ms) | MongoDB p50 / p95 (ms) | Redis ops/s (16 clients) | MongoDB ops/s (16 clients) | Same answers |")
        out.append("|---|---|---|---|---|---|")
        for q in rd["queries"]:
            a, b = rd["queries"][q], md["queries"][q]
            out.append(f"| `{q}` | {a['p50_ms']} / {a['p95_ms']} | {b['p50_ms']} / {b['p95_ms']} | "
                       f"{a['ops_per_s_16_clients']:,} | {b['ops_per_s_16_clients']:,} | {r['same_answers'][q]} |")
        out.append("")
    return "\n".join(out)


if __name__ == "__main__":
    sizes = sys.argv[1:] or ["small", "large"]
    results = [run(s) for s in sizes]
    os.makedirs("results", exist_ok=True)
    with open("results/results.json", "w") as f:
        json.dump(results, f, indent=2)
    with open("results/results.md", "w", encoding="utf-8") as f:
        f.write(to_markdown(results))
    print("\n" + to_markdown(results))
