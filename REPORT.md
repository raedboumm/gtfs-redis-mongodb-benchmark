# Application-Based Benchmarking of Redis and MongoDB for Trip Planning with GTFS

This report answers the checkpoint questions. It is backed by a real benchmark: the same GTFS feed loaded into both databases, with the same five trip-planning queries, run from the same Python client. The code is in this repository and the raw numbers are in [`results/`](results).

---

## 1. Introduction to GTFS data

### What is GTFS and what does it contain?
The **General Transit Feed Specification** is the open standard transit agencies use to publish their schedules and geography. A feed is a ZIP of CSV text files:

| File | Content | Size in a typical city |
|---|---|---|
| `agency.txt` | Who runs the service | 1 row |
| `stops.txt` | Every stop or station: id, name, **latitude, longitude** | thousands |
| `routes.txt` | Lines (bus 23, metro M1...) and their type | tens to hundreds |
| `trips.txt` | One run of a route in one direction at one time, plus its service day | tens of thousands |
| `stop_times.txt` | **The schedule:** for each trip, each stop in order with arrival and departure times | **millions**, the biggest file by far |
| `calendar.txt` / `calendar_dates.txt` | Which days each service runs, plus exceptions such as holidays | small |
| `shapes.txt`, `transfers.txt`, `frequencies.txt`, `fare_*.txt` (optional) | Route geometry, transfer rules, headways, fares | varies |

There is also **GTFS-Realtime**, a companion feed with live vehicle positions, delays and alerts, published every few seconds.

### How is GTFS used for trip planning?
A trip planner combines **geography** (`stops.txt`) and **time** (`stop_times.txt`):
1. **Find stops near the origin and the destination.** This is a geospatial query.
2. **List the next departures from those stops** after the requested time. This is a range query on time.
3. **Follow each trip** to see whether, and when, it reaches a stop near the destination, possibly with transfers. This is a graph search such as RAPTOR or Connection Scan.
4. **Return the itinerary** with the earliest arrival, adding walking time at each end.

Google Maps, Moovit, Citymapper and OpenTripPlanner all consume GTFS this way.

---

## 2. Overview of Redis and MongoDB

### What are they, and how do they differ from SQL databases?
| | Relational (SQL) | **Redis** | **MongoDB** |
|---|---|---|---|
| Model | Tables, rows, fixed schema, joins | **In-memory key-value store** with rich data structures | **Document database**: JSON-like (BSON) documents in collections |
| Schema | Fixed, defined up front | None: the application decides the key layout | Flexible: documents in one collection can differ (validation optional) |
| Query language | SQL | One command per data structure (`GET`, `ZRANGE`, `GEOSEARCH`...) | Rich query language plus the aggregation pipeline (filter, sort, join, group) |
| Storage | Disk, with a buffer cache | **RAM** (optional disk persistence with RDB/AOF) | **Disk** (WiredTiger, compressed), with a RAM cache |
| Scaling | Mostly vertical; read replicas | Replication plus Redis Cluster (hash slots) | Replica sets plus **sharding** |
| Typical role | System of record | Cache, sessions, leaderboards, real-time data | General-purpose operational database |

Both are **NoSQL**: they trade some of SQL's guarantees and generality, such as multi-table joins and fixed schemas, for flexibility, speed and horizontal scaling.

### Key features
**Redis**
- Sub-millisecond operations, because all data lives in RAM and a single-threaded event loop needs no locks.
- Data structures beyond key-value:
  - **hashes**, **lists** and **sets**;
  - **sorted sets**, used here for departure times;
  - **geospatial indexes** (`GEOADD` / `GEOSEARCH`), used here for nearby stops;
  - **streams** and **pub/sub**, a natural fit for GTFS-Realtime updates.
- Optional persistence: RDB snapshots and an append-only file (AOF).
- Replication, Sentinel for failover, and Redis Cluster for sharding.
- Modules such as RediSearch and RedisJSON add secondary indexes and JSON documents.

**MongoDB**
- Flexible JSON documents that map naturally onto GTFS rows, and can nest related data (for example a trip with its stop times).
- **Secondary and compound indexes**, plus **2dsphere geospatial indexes** with `$geoNear` / `$near`.
- An **aggregation pipeline** with `$lookup` (joins), `$group`, `$sort` and `$facet`.
- Durable, compressed on-disk storage (WiredTiger), so data can be much larger than RAM.
- **Replica sets** for high availability, and **sharding** for horizontal scale.
- Multi-document ACID transactions, change streams, and time-series collections.

---

## 3. Benchmarking criteria

### Criteria used
| Criterion | What we measure | Why it matters for trip planning |
|---|---|---|
| **Query latency** | p50 / p95 / p99 in ms for each query type | Users expect an itinerary in well under a second, and a planner issues *many* queries per request |
| **Throughput** | Operations per second with 16 concurrent clients | Rush-hour load, many users at once |
| **Ingestion time** | Seconds to load a full feed and build its indexes | Agencies publish new feeds often, sometimes daily |
| **Footprint** | RAM (Redis) and disk plus indexes (MongoDB) | Cost: RAM is about 10× the price of disk per GB |
| **Scalability** | How each metric changes from the small feed to the large feed (7.4× more rows) | Cities grow, and multi-city apps load many feeds |
| **Correctness** | Both databases return identical answers | A fast but wrong planner is useless |
| **Ease of use** | Code needed, query expressiveness, operational effort | Development and maintenance cost |

### Why benchmark with the application's own workload?
- **Generic benchmarks** (`redis-benchmark`, YCSB) measure simple GET/SET or single-key reads. Trip planning is a mix of geo, range and join-like queries over a strongly related dataset, so generic numbers don't predict real behaviour.
- **The data model is part of the result.** Redis is only fast if the keys are designed around the queries, and MongoDB is only fast with the right compound indexes. Only an application-level test captures that.
- **Real access patterns:** "next departures after 08:00 at stop X" and "does this trip reach stop Y later?" stress indexes very differently from random lookups.
- **It answers the real question:** which database serves *this* application within its latency and cost budget, not which one is fastest in general.

---

## 4. Data ingestion and storage

### How the GTFS data is ingested
Both loaders stream the standard `.txt` files with Python's `csv` module, so they work with any real GTFS feed. Times (`HH:MM:SS`, which can go past 24:00) are converted to **seconds after midnight**.

**Redis** ([`gtfs_store.py`](gtfs_store.py), `RedisGTFS.load`). The data is reshaped around the queries:
| Key | Type | Purpose |
|---|---|---|
| `stop:{id}` | HASH: name, lat, lon | Stop lookup |
| `stops:geo` | GEO set of all stops | Nearby stops (`GEOSEARCH`) |
| `dep:{stop}` | SORTED SET: member `trip|seq`, score = departure time | Next departures (`ZRANGEBYSCORE`) |
| `at:{trip}` | HASH: stop → `seq|arr|dep` | Trip timetable, plus "does this trip reach stop B?" in O(1) |
| `trip:{id}` | HASH: route, headsign | Trip info |

Commands are sent in **pipelines** of 20,000, one network round trip per batch.

**MongoDB** (`MongoGTFS.load`). The data stays close to the GTFS tables:
| Collection | Document | Indexes |
|---|---|---|
| `stops` | `{_id, name, loc: GeoJSON Point}` | `2dsphere` on `loc` |
| `trips` | `{_id, route_id, headsign}` | `_id` |
| `stop_times` | `{trip_id, stop_id, seq, arr, dep}` | `(stop_id, dep)` and `(trip_id, stop_id, seq)` |

Documents go in with `insert_many` in batches of 20,000. **Indexes are built after the bulk load**, which is faster than maintaining them on every insert.

### Comparison of storage mechanisms
| | Redis | MongoDB |
|---|---|---|
| Where data lives | Entirely in **RAM**; disk only for persistence | **On disk**, compressed (snappy); hot data and indexes cached in RAM |
| Unit of storage | Keys holding data structures | BSON documents in collections |
| Indexing | No secondary indexes: **the key layout *is* the index**, built by the application | Declarative secondary, compound and geo indexes (B-trees), maintained by the database |
| Data modeling | Query-first: denormalise and store the same fact several ways (`dep:` and `at:` both hold each stop_time) | Entity-first, close to GTFS; can denormalise by embedding when useful |
| Size limit | Total RAM of the server or cluster | Disk; RAM only needs to hold the working set |
| Durability | Optional, and asynchronous by default (data loss window) | Durable by default (journal, write concern) |

See [section 6](#6-scalability-and-efficiency) for the measured footprint.

---

## 5. Query performance

### How each database answers trip-planning queries
| Trip-planning question | Redis | MongoDB |
|---|---|---|
| **Stop details** | `HGETALL stop:S00002` | `stops.find_one({_id: "S00002"})` |
| **Stops within 500 m** | `GEOSEARCH stops:geo FROMLONLAT lon lat BYRADIUS 500 m ASC COUNT 10` | `$geoNear` on the 2dsphere index, `maxDistance: 500` |
| **Next 10 departures from a stop after 08:00** | `ZRANGEBYSCORE dep:S00002 28800 +inf LIMIT 0 10` | `stop_times.find({stop_id, dep: {$gte: 28800}}).sort({dep: 1}).limit(10)`, served by index `(stop_id, dep)` |
| **All stops of a trip, in order** | `HGETALL at:{trip}`, sorted client-side by sequence | `stop_times.find({trip_id}).sort({seq: 1})`, served by index `(trip_id, …)` |
| **Earliest direct trip A → B after T** | `ZRANGEBYSCORE dep:A T T+2h LIMIT 0 60`, then one pipelined `HGET at:{trip} B` per candidate, keeping trips where B comes later | One **aggregation**: `$match` departures at A, `$sort`, `$limit 60`, `$lookup` the same trip's stop_time at B with `seq > seqA`, then `$sort` by arrival and `$limit 1` |

The key difference: **Redis answers each question with a precomputed structure and one or two commands**, and the application combines the results. **MongoDB answers with general-purpose indexes and a declarative query**, and the database does the combining, including the join.

### Typical queries for a trip planner
1. *"Which stops are within walking distance of me?"* (geo radius)
2. *"When are the next buses at this stop?"* (time range on one stop)
3. *"Is there a direct bus from here to there, and when do I arrive?"* (join of two stop_times for the same trip)
4. *"Show me every stop of this trip, with times."* (ordered lookup)
5. *"Which routes serve this stop?"* (distinct `route_id` over its trips)
6. *"Is my bus late?"* (GTFS-Realtime: the latest delay for a trip, a natural Redis key or stream)

### Measured query performance

**Setup**
- Redis 7 (alpine) and MongoDB 8.0, each in a Docker container on the same Windows 11 PC with default settings.
- Client: Python 3.12 with `redis-py` 8.2 and `pymongo` 4.20.
- Per query type: 1,000 random requests, timed one after another after a 50-request warm-up, plus 4,000 requests with 16 concurrent client threads.
- The query parameters are random but identical for both databases, and the direct-trip requests always have a valid answer.

Full output: [`results/results.md`](results/results.md) and [`results/results.json`](results/results.json). Run it again with `python bench.py small large`.

**Large dataset**: 4,948 stops, 120 routes, 43,440 trips, **2,473,546 stop_times**

| Query | Redis p50 / p95 | MongoDB p50 / p95 | Redis advantage (p50) | Redis ops/s (16 clients) | MongoDB ops/s (16 clients) |
|---|---|---|---|---|---|
| `stop` (lookup by id) | 0.64 / 0.82 ms | 0.91 / 1.45 ms | 1.4× | 5,647 | 3,652 |
| `nearby` (500 m radius) | 0.71 / 0.94 ms | 1.25 / 1.81 ms | 1.8× | 4,268 | 3,349 |
| `next_departures` | 0.70 / 0.95 ms | 1.17 / 1.80 ms | 1.7× | 4,497 | 3,375 |
| `trip_stops` | 0.88 / 1.08 ms | 1.29 / 1.61 ms | 1.5× | 2,643 | 2,945 |
| **`direct_trip`** (A → B) | **2.11 / 2.90 ms** | **7.65 / 10.59 ms** | **3.6×** | **1,054** | **214** |

**Correctness:** both databases returned **identical answers on all 300 checks** for `stop`, `next_departures`, `trip_stops` and `direct_trip`. For `nearby`, 288 of 300 were identical. Every difference was a stop lying almost exactly 500 m away: Redis counts it as inside the radius and MongoDB doesn't, because they compute distances with slightly different Earth radii (6,372.8 km against 6,378.1 km).

**How to read these numbers**
- **About 0.6 ms of every request is fixed overhead:** the network hop into Docker Desktop's virtual machine plus the Python client. The database's own work is much smaller, especially for Redis. On a Linux server with a compiled client, both would be faster, but the *ranking* stays the same.
- **Throughput is limited by the client.** One Python process with 16 threads tops out at a few thousand requests per second. Both servers could do far more, so these figures compare the two databases fairly, but they aren't maximum capacity.
- **Simple lookups:** Redis is 1.4 to 1.8× faster. Both databases answer them in about 1 ms, so for a single lookup the difference doesn't matter to a user.
- **`direct_trip`, the real trip-planning query:** here the gap grows to **3.6× in latency and 4.9× in throughput**. Redis answers it with one sorted-set range plus one pipelined batch of 60 O(1) hash lookups. MongoDB runs an aggregation with a `$lookup` that does one index search per candidate trip inside the server. A planner calls this query many times per user request (5 × 5 stop pairs in `planner.py`, and thousands of times in a RAPTOR router), so the gap adds up.

---

## 6. Scalability and efficiency

### What happened when the data grew 7.4× (small → large)
| Metric | Redis small → large | MongoDB small → large |
|---|---|---|
| `stop`, `nearby`, `next_departures`, `trip_stops` (p50) | flat (0.66–0.88 → 0.64–0.88 ms) | flat (0.94–1.29 → 0.91–1.29 ms) |
| `direct_trip` (p50) | 1.54 → 2.11 ms (**+37 %**) | 3.90 → 7.65 ms (**+96 %**) |
| `direct_trip` throughput | 1,713 → 1,054 ops/s | 482 → 214 ops/s |
| Ingestion time | 6.8 → 101.3 s | 4.7 → 35.5 s |
| Footprint | 45 → **308 MB of RAM** | 23 → **164 MB on disk** (57 MB data + 107 MB indexes) |

**Observations**
- **Point and range lookups don't slow down with size in either database.** Redis uses O(1) hashes and O(log n) sorted sets, and MongoDB uses B-tree indexes. That's what good indexing buys.
- **The join-like `direct_trip` query slows down in both,** because each stop has 2.5× more departures in the large feed (one every 6 minutes instead of 15). MongoDB degrades faster: each `$lookup` probe touches a larger index (107 MB) that competes for its cache, while Redis lookups stay in-memory hash reads.
- **Ingestion:** MongoDB loaded the large feed **2.9× faster**. Each GTFS row becomes one document in a bulk `insert_many`, whereas Redis needs two commands per row (`ZADD` and `HSET`), about 5 million commands sent from Python. A Redis loader using `redis-cli --pipe` or a compiled client would close much of that gap.
- **Memory is Redis's scaling limit.** It needs **1.9× more space than MongoDB's data plus indexes, and all of it in RAM** (308 MB against 164 MB on a compressed disk). Extrapolating at about 130 bytes of Redis RAM and 70 bytes of MongoDB disk per stop_time:

| Feed size | stop_times | Redis RAM (×2 for a replica) | MongoDB disk |
|---|---|---|---|
| This benchmark | 2.5 M | 0.3 GB | 0.16 GB |
| Large metro area | ~30 M | ~3.9 GB | ~2.1 GB |
| National multi-agency feed | ~300 M | ~39 GB, which needs Redis Cluster | ~21 GB on one server |

### How each one scales out
| | Redis | MongoDB |
|---|---|---|
| Read scaling | Read replicas | Replica set secondaries |
| Data bigger than one machine | **Redis Cluster** (16,384 hash slots). A multi-key operation must stay in one slot, which needs `{hash tags}` design, so the `dep:A` + `at:{trip}` combination in `direct_trip` would cross slots. | **Sharding** with a shard key such as `agency_id` or `feed_id`. Queries and `$lookup` keep working across shards. |
| Cost driver | RAM | Disk, plus RAM for the working set |
| Durability | Asynchronous persistence (RDB/AOF), so a crash can lose the last writes | Journaled, with a configurable write concern |

### Recommendation for a large-scale trip planning application
**Use MongoDB as the main GTFS store, with Redis in front of it for the hot paths.**

- **MongoDB holds the full timetable for every feed and agency.** It's durable, compact on disk, shards by feed, handles ad-hoc questions ("which routes serve this stop on Sundays?") with indexes and aggregations, and makes daily feed re-imports simple.
- **Redis serves what users hit constantly:**
  - next departures for busy stops;
  - GTFS-Realtime delays and vehicle positions, which suit short-lived keys with TTLs and pub/sub;
  - cached itineraries for popular origin–destination pairs.

  These are the queries where this benchmark showed Redis is 1.5 to 5× faster, and they're small enough to fit comfortably in RAM.
- **If you can only run one database at large scale, choose MongoDB.** Its 1 to 8 ms latency is well inside a trip-planning response budget (about 200 ms). Redis's RAM requirement and cluster constraints become the bottleneck once you go beyond a few cities.

---

## 7. Practical application: a simple trip planner

[`planner.py`](planner.py) is a working command-line trip planner. It runs on **Redis** by default and on MongoDB with `--db mongo`, through the same interface.

```bash
python planner.py 36.7020 10.0730 36.7300 10.1600 08:00
```
```
Plan (Redis):
  08:00  walk 91 m to Stop 2 (S00002)
  08:03  board trip R001_0_030
  08:46  get off at Stop 30 (S00030)
  08:47  walk 102 m, arrive at destination
```
Running it with `--db mongo` gives exactly the same itinerary.

### Design
```
 origin (lat, lon), destination (lat, lon), departure time
          │
          ▼
 1. nearby(origin, 800 m)      ─► up to 5 start stops      (GEOSEARCH / $geoNear)
 2. nearby(destination, 800 m) ─► up to 5 end stops
 3. for every (start, end) pair:
        direct_trip(start, end, time + walking time)       (ZRANGEBYSCORE + HGET / aggregation)
 4. keep the option with the earliest arrival (+ walking time at the end)
          │
          ▼
 itinerary: walk → board trip → get off → walk
```

### Implementation steps
1. **Get the feed.** Download the agency's GTFS ZIP, or generate the synthetic one with `python gtfs_gen.py large`. Schedule a re-import whenever the agency publishes a new feed.
2. **Run the database.** `docker run -d -p 6390:6379 redis:7-alpine`. In production, enable AOF persistence and size the RAM from the footprint measured in section 6.
3. **Model the data around the queries.** GEO set for stops, a sorted set of departures per stop, a hash of stop times per trip (see section 4).
4. **Write the loader.** Stream the CSV files, convert times to seconds, and send pipelined batches. For updates without downtime, load into a new key prefix or a new database, then switch the application over.
5. **Implement the queries** `nearby`, `next_departures`, `direct_trip`, `trip_stops` (`gtfs_store.py`).
6. **Implement the planner logic:** candidate stops, direct-trip search, walking time, choice of the best option (`planner.py`).
7. **Expose it** through an HTTP API (FastAPI or Express), for example `GET /plan?from=…&to=…&time=…`, and cache identical requests for a minute.
8. **Add real-time data.** Consume GTFS-Realtime and write delays to `delay:{trip}` keys with a short TTL, then add the delay to scheduled times.
9. **Extend the search** to transfers with the RAPTOR or Connection Scan algorithm, which needs exactly the "next departures" and "trip stops" queries benchmarked here.
10. **Test and monitor:** correctness tests against known itineraries, and latency monitoring (p95) in production.

---

## 8. Conclusion
### Advantages and disadvantages for trip planning

| | **Redis** | **MongoDB** |
|---|---|---|
| ✅ Advantages | • **Fastest** on every trip-planning query: 1.4 to 1.8× on lookups, **3.6× on direct trips**, with 4.9× the throughput<br>• Built-in **GEO** and **sorted-set** structures fit "nearby stops" and "next departures" perfectly<br>• Ideal for **real-time** data (GTFS-Realtime), with TTL, pub/sub and streams<br>• Latency stays steady as data grows | • **Durable** and **compact**: 164 MB on disk against 308 MB of RAM for the same feed<br>• **Ease of use:** documents mirror the GTFS files, and new questions need only a query or an index, not a new data layout<br>• **Rich queries:** aggregation, `$lookup`, `$geoNear`, ad-hoc analytics<br>• **2.9× faster ingestion** in this test, with indexes built by the database<br>• Scales past RAM with **sharding**, and joins keep working |
| ❌ Disadvantages | • **All data in RAM**, which is expensive and caps the dataset size<br>• No secondary indexes: **the application builds and maintains every access path**, and a new query means a new structure and a reload<br>• The same fact is stored twice (`dep:` and `at:`), so updates must keep both in sync<br>• Weaker durability by default, and multi-key queries are restricted in Redis Cluster | • **Slower** on join-like queries (`$lookup`), and the gap grows with data size (+96 % from small to large)<br>• About 1 ms or more per lookup, even for simple ones<br>• Not a natural fit for rapidly expiring real-time data<br>• Indexes are large: 107 MB, more than the data itself |

### Final choice for future GTFS projects
**MongoDB as the system of record, plus Redis as the speed layer.**

- **Small project or single city, where speed is the priority:** **Redis alone** is enough. It was faster on every query, the whole large feed fit in 308 MB of RAM, and the planner in [`planner.py`](planner.py) runs on it unchanged.
- **Anything that grows** (several agencies, history, analytics, feeds re-imported daily): **MongoDB** should hold the timetable. Its durability, flexible queries, disk-based storage and sharding matter more than the few milliseconds Redis saves. Its slowest query, `direct_trip`, still answered in under 11 ms at p95.
- **Redis then caches the hottest queries** and carries real-time updates. This combination gets Redis-level latency for users and MongoDB-level capacity and safety for the data.

In short, the benchmark shows that **Redis wins on speed and MongoDB wins on capacity, cost and flexibility.** For GTFS trip planning, the best design uses each for what it does best.
