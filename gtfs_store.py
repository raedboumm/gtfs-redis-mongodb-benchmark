"""GTFS storage and trip-planning queries, implemented twice with the same interface:
RedisGTFS and MongoGTFS. Both read standard GTFS .txt files.

Queries (all times are seconds after midnight):
  stop(stop_id)                     -> stop info
  nearby(lat, lon, radius_m, n)     -> closest stops, nearest first
  next_departures(stop_id, t, n)    -> next n departures from a stop at/after time t
  trip_stops(trip_id)               -> every stop of a trip, in order
  direct_trip(from, to, t)          -> earliest-arriving direct trip from -> to leaving at/after t
"""
import csv
import os

import pymongo
import redis

REDIS_URL = os.environ.get("REDIS_URL", "redis://127.0.0.1:6390/0")
MONGO_URL = os.environ.get("MONGO_URL", "mongodb://127.0.0.1:27019")
WINDOW = 2 * 3600  # direct_trip looks at departures in the next 2 hours
CANDIDATES = 60  # ...and at most this many of them


def secs(hms):
    h, m, s = hms.split(":")
    return int(h) * 3600 + int(m) * 60 + int(s)  # GTFS allows h >= 24 (after midnight)


def read(folder, name):
    with open(os.path.join(folder, name), newline="", encoding="utf-8-sig") as f:
        yield from csv.DictReader(f)


# ======================================================================
# Redis: data is shaped around the queries (key-value, in memory)
# ======================================================================
class RedisGTFS:
    """Keys:
    stop:{id}     HASH  name, lat, lon
    stops:geo     GEO   every stop (for nearby search)
    dep:{stop}    ZSET  member "trip|seq", score = departure time  (next departures)
    at:{trip}     HASH  stop -> "seq|arr|dep"                       (trip stops, direct trips)
    trip:{id}     HASH  route_id, headsign
    """

    name = "Redis"

    def __init__(self, url=REDIS_URL):
        self.r = redis.Redis.from_url(url, decode_responses=True)

    def load(self, folder, batch=20_000):
        self.r.flushdb()
        p = self.r.pipeline(transaction=False)  # pipelining: one round trip per batch
        n = 0

        def tick():
            nonlocal n
            n += 1
            if n % batch == 0:
                p.execute()

        for s in read(folder, "stops.txt"):
            p.hset(f"stop:{s['stop_id']}", mapping={"name": s["stop_name"], "lat": s["stop_lat"], "lon": s["stop_lon"]})
            p.geoadd("stops:geo", (float(s["stop_lon"]), float(s["stop_lat"]), s["stop_id"]))
            tick()
        for t in read(folder, "trips.txt"):
            p.hset(f"trip:{t['trip_id']}", mapping={"route_id": t["route_id"], "headsign": t["trip_headsign"]})
            tick()
        for st in read(folder, "stop_times.txt"):
            arr, dep, seq = secs(st["arrival_time"]), secs(st["departure_time"]), st["stop_sequence"]
            p.zadd(f"dep:{st['stop_id']}", {f"{st['trip_id']}|{seq}": dep})
            p.hset(f"at:{st['trip_id']}", st["stop_id"], f"{seq}|{arr}|{dep}")
            tick()
        p.execute()

    def storage(self):
        info = self.r.info("memory")
        return {"memory_mb": round(info["used_memory"] / 2**20, 1), "keys": self.r.dbsize()}

    def stop(self, stop_id):
        return self.r.hgetall(f"stop:{stop_id}") or None

    def nearby(self, lat, lon, radius_m=500, n=10):
        res = self.r.geosearch("stops:geo", longitude=lon, latitude=lat, radius=radius_m, unit="m",
                               sort="ASC", count=n, withdist=True)
        return [(sid, round(d)) for sid, d in res]

    def next_departures(self, stop_id, t, n=10):
        res = self.r.zrangebyscore(f"dep:{stop_id}", t, "+inf", start=0, num=n, withscores=True)
        return [(m.split("|")[0], int(score)) for m, score in res]

    def trip_stops(self, trip_id):
        rows = [(int(v.split("|")[0]), sid, int(v.split("|")[2])) for sid, v in self.r.hgetall(f"at:{trip_id}").items()]
        return [(sid, dep) for _, sid, dep in sorted(rows)]

    def direct_trip(self, from_stop, to_stop, t):
        cands = self.r.zrangebyscore(f"dep:{from_stop}", t, t + WINDOW, start=0, num=CANDIDATES, withscores=True)
        if not cands:
            return None
        p = self.r.pipeline(transaction=False)
        for m, _ in cands:
            p.hget(f"at:{m.split('|')[0]}", to_stop)  # does this trip also stop at the destination?
        best = None
        for (m, dep), hit in zip(cands, p.execute()):
            if hit is None:
                continue
            trip, seq_a = m.split("|")
            seq_b, arr, _ = hit.split("|")
            if int(seq_b) > int(seq_a) and (best is None or int(arr) < best[2]):
                best = (trip, int(dep), int(arr))
        return best


# ======================================================================
# MongoDB: data stays close to the GTFS tables (documents + secondary indexes)
# ======================================================================
class MongoGTFS:
    """Collections:
    stops       {_id, name, loc: GeoJSON Point}          2dsphere index on loc
    trips       {_id, route_id, headsign}
    stop_times  {trip_id, stop_id, seq, arr, dep}        indexes (stop_id, dep) and (trip_id, stop_id, seq)
    """

    name = "MongoDB"

    def __init__(self, url=MONGO_URL, db="gtfs"):
        self.db = pymongo.MongoClient(url)[db]

    def load(self, folder, batch=20_000):
        self.db.client.drop_database(self.db.name)

        def insert(coll, docs):
            buf = []
            for d in docs:
                buf.append(d)
                if len(buf) == batch:
                    coll.insert_many(buf, ordered=False)
                    buf = []
            if buf:
                coll.insert_many(buf, ordered=False)

        insert(self.db.stops, ({"_id": s["stop_id"], "name": s["stop_name"],
                                "loc": {"type": "Point", "coordinates": [float(s["stop_lon"]), float(s["stop_lat"])]}}
                               for s in read(folder, "stops.txt")))
        insert(self.db.trips, ({"_id": t["trip_id"], "route_id": t["route_id"], "headsign": t["trip_headsign"]}
                               for t in read(folder, "trips.txt")))
        insert(self.db.stop_times, ({"trip_id": st["trip_id"], "stop_id": st["stop_id"], "seq": int(st["stop_sequence"]),
                                     "arr": secs(st["arrival_time"]), "dep": secs(st["departure_time"])}
                                    for st in read(folder, "stop_times.txt")))
        # indexes are built after the bulk insert (faster than maintaining them during it)
        self.db.stops.create_index([("loc", pymongo.GEOSPHERE)])
        self.db.stop_times.create_index([("stop_id", 1), ("dep", 1)])
        self.db.stop_times.create_index([("trip_id", 1), ("stop_id", 1), ("seq", 1)])

    def storage(self):
        s = self.db.command("dbstats")
        return {"data_mb": round(s["dataSize"] / 2**20, 1), "storage_mb": round(s["storageSize"] / 2**20, 1),
                "index_mb": round(s["indexSize"] / 2**20, 1), "documents": s["objects"]}

    def stop(self, stop_id):
        d = self.db.stops.find_one({"_id": stop_id})
        if not d:
            return None
        lon, lat = d["loc"]["coordinates"]
        return {"name": d["name"], "lat": str(lat), "lon": str(lon)}

    def nearby(self, lat, lon, radius_m=500, n=10):
        res = self.db.stops.aggregate([
            {"$geoNear": {"near": {"type": "Point", "coordinates": [lon, lat]}, "distanceField": "d",
                          "maxDistance": radius_m, "spherical": True}},
            {"$limit": n}])
        return [(d["_id"], round(d["d"])) for d in res]

    def next_departures(self, stop_id, t, n=10):
        cur = self.db.stop_times.find({"stop_id": stop_id, "dep": {"$gte": t}}, {"trip_id": 1, "dep": 1, "_id": 0})
        return [(d["trip_id"], d["dep"]) for d in cur.sort("dep", 1).limit(n)]

    def trip_stops(self, trip_id):
        cur = self.db.stop_times.find({"trip_id": trip_id}, {"stop_id": 1, "dep": 1, "_id": 0}).sort("seq", 1)
        return [(d["stop_id"], d["dep"]) for d in cur]

    def direct_trip(self, from_stop, to_stop, t):
        res = list(self.db.stop_times.aggregate([
            {"$match": {"stop_id": from_stop, "dep": {"$gte": t, "$lte": t + WINDOW}}},
            {"$sort": {"dep": 1}},
            {"$limit": CANDIDATES},
            # join each candidate trip with its stop_time at the destination (must come later in the trip)
            {"$lookup": {"from": "stop_times", "localField": "trip_id", "foreignField": "trip_id", "as": "to",
                         "let": {"seq": "$seq"},
                         "pipeline": [{"$match": {"stop_id": to_stop, "$expr": {"$gt": ["$seq", "$$seq"]}}},
                                      {"$project": {"arr": 1, "_id": 0}}]}},
            {"$unwind": "$to"},
            {"$sort": {"to.arr": 1, "dep": 1}},
            {"$limit": 1}]))
        return (res[0]["trip_id"], res[0]["dep"], res[0]["to"]["arr"]) if res else None
