"""A simple trip planner on top of the GTFS store (Redis or MongoDB).

Usage:
  python planner.py <from_lat> <from_lon> <to_lat> <to_lon> <HH:MM> [--db redis|mongo]
Example:
  python planner.py 36.7020 10.0730 36.7300 10.1600 08:00

Steps: walk to a nearby stop -> ride one direct trip -> walk to the destination.
Picks the option with the earliest arrival at the destination.
"""
import argparse

from gtfs_store import MongoGTFS, RedisGTFS

WALK_RADIUS_M = 800
WALK_SPEED_MS = 1.3  # ~4.7 km/h
CANDIDATE_STOPS = 5


def hhmm(seconds):
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}"


def plan(store, origin, dest, depart):
    # shortcut: direct trips only (no transfers); add a RAPTOR / Dijkstra search over transfers for a real app
    starts = store.nearby(*origin, WALK_RADIUS_M, CANDIDATE_STOPS)
    ends = store.nearby(*dest, WALK_RADIUS_M, CANDIDATE_STOPS)
    best = None
    for a, walk_a in starts:
        reach_stop = depart + int(walk_a / WALK_SPEED_MS)
        for b, walk_b in ends:
            if a == b:
                continue
            ride = store.direct_trip(a, b, reach_stop)
            if ride:
                trip, dep, arr = ride
                arrival = arr + int(walk_b / WALK_SPEED_MS)
                if best is None or arrival < best["arrival"]:
                    best = dict(from_stop=a, walk_a=walk_a, trip=trip, dep=dep, to_stop=b, arr=arr,
                                walk_b=walk_b, arrival=arrival)
    return best


def main():
    ap = argparse.ArgumentParser(description="Direct-trip planner on GTFS data")
    ap.add_argument("from_lat", type=float); ap.add_argument("from_lon", type=float)
    ap.add_argument("to_lat", type=float); ap.add_argument("to_lon", type=float)
    ap.add_argument("time", help="departure time HH:MM")
    ap.add_argument("--db", choices=["redis", "mongo"], default="redis")
    a = ap.parse_args()
    h, m = map(int, a.time.split(":"))
    store = RedisGTFS() if a.db == "redis" else MongoGTFS()

    best = plan(store, (a.from_lat, a.from_lon), (a.to_lat, a.to_lon), h * 3600 + m * 60)
    if not best:
        print(f"No direct trip found (stops within {WALK_RADIUS_M} m of both points, next 2 hours).")
        return
    trip_info = store.stop(best["from_stop"]), store.stop(best["to_stop"])
    print(f"Plan ({store.name}):")
    print(f"  {a.time}  walk {best['walk_a']} m to {trip_info[0]['name']} ({best['from_stop']})")
    print(f"  {hhmm(best['dep'])}  board trip {best['trip']}")
    print(f"  {hhmm(best['arr'])}  get off at {trip_info[1]['name']} ({best['to_stop']})")
    print(f"  {hhmm(best['arrival'])}  walk {best['walk_b']} m, arrive at destination")


if __name__ == "__main__":
    main()
