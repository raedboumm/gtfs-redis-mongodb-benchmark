# GTFS Trip Planning: Redis vs MongoDB Benchmark

An application-based benchmark of **Redis** and **MongoDB** for public-transport trip planning on **GTFS** data. The same feed is loaded into both databases, the same trip-planning queries run against each, and their speed, scalability, footprint and correctness are compared.

📄 **The full checkpoint answers (sections 1 to 8) are in [REPORT.md](REPORT.md).**

## Key results (2.47 million stop_times)

| | Redis | MongoDB |
|---|---|---|
| Nearby stops, p50 | 0.71 ms | 1.25 ms |
| Next departures, p50 | 0.70 ms | 1.17 ms |
| **Direct trip A → B, p50** | **2.11 ms** | **7.65 ms** |
| Direct trip throughput (16 clients) | 1,054 ops/s | 214 ops/s |
| Ingestion | 101 s | 35 s |
| Footprint | 308 MB **RAM** | 164 MB **disk** (data + indexes) |
| Same answers | ✅ (nearby: identical except at the 500 m edge) | ✅ |

**Verdict:** Redis is 1.4 to 3.6× faster. MongoDB is cheaper to store, quicker to load, and more flexible to query. For large-scale trip planning, use MongoDB as the main store and Redis as the cache and real-time layer. See [REPORT.md §6 and §8](REPORT.md#6-scalability-and-efficiency).

## Files

| File | Purpose |
|---|---|
| [`gtfs_gen.py`](gtfs_gen.py) | Generates a synthetic GTFS feed (standard `.txt` files) shaped like a city bus network |
| [`gtfs_store.py`](gtfs_store.py) | `RedisGTFS` and `MongoGTFS`: loaders and the 5 trip-planning queries, with the same interface |
| [`bench.py`](bench.py) | Benchmark: ingestion, footprint, latency, throughput, and a check that both give the same answers |
| [`planner.py`](planner.py) | Command-line trip planner (section 7): walk, direct trip, walk, on Redis or MongoDB |
| [`results/`](results) | Benchmark output (`results.md`, `results.json`) |
| [`bench_log.txt`](bench_log.txt) | Raw log of the benchmark run |

## Run it

```bash
# 1. databases (separate ports so they don't clash with other local instances)
docker run -d --name gtfs-redis -p 127.0.0.1:6390:6379 redis:7-alpine
docker run -d --name gtfs-mongo -p 127.0.0.1:27019:27017 mongo:8.0

# 2. Python dependencies
python -m venv .venv && .venv/Scripts/activate   # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

# 3. data + benchmark (the large run takes ~10 minutes)
python gtfs_gen.py small
python gtfs_gen.py large
python bench.py small large

# 4. plan a trip (uses whatever feed was loaded last)
python planner.py 36.7050 10.0790 36.7390 10.2330 08:00 --db redis
```

To use a **real GTFS feed**, unzip it into `data/<name>/` and run `python bench.py <name>`. The loaders read the standard `stops.txt`, `trips.txt` and `stop_times.txt` files. Set `REDIS_URL` / `MONGO_URL` to point at other servers.

## Notes on the data
- The feed is synthetic: 120 bus lines across a 30 km area around Tunis, both directions, every 6 minutes from 05:00 to 23:00. Routes share stops where they cross.
- It uses the official GTFS file format and is generated with a fixed seed, so every run is identical.
- At 2.47 million `stop_times`, it's about the size of a mid-sized city's network.
