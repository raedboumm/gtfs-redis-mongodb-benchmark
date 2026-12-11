"""Generates a synthetic GTFS feed (standard .txt files) shaped like a city bus network.

Usage: python gtfs_gen.py small|large   -> writes data/<size>/{agency,stops,routes,trips,stop_times,calendar}.txt

Routes are straight-ish lines across a ~30 km area around Tunis; a new stop is snapped to an
existing one within 150 m, so routes share stops (that is where transfers happen).
"""
import csv
import math
import os
import random
import sys

SIZES = {  # routes, minutes between two trips (headway)
    "small": dict(routes=40, headway=15),
    "large": dict(routes=120, headway=6),
}
CENTER = (36.8065, 10.1815)  # Tunis
SPAN_KM = 15  # routes run inside +/- 15 km of the center
STOP_SPACING_KM = 0.5
SNAP_M = 150
SPEED_KMH = 20  # average bus speed incl. stops
SERVICE = (5 * 3600, 23 * 3600)  # first and last departure: 05:00 -> 23:00


def km_to_deg(dx_km, dy_km):
    return dy_km / 111.0, dx_km / (111.0 * math.cos(math.radians(CENTER[0])))


def dist_m(a, b):
    dy = (a[0] - b[0]) * 111_000
    dx = (a[1] - b[1]) * 111_000 * math.cos(math.radians(CENTER[0]))
    return math.hypot(dx, dy)


def hms(seconds):
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def generate(size):
    cfg = SIZES[size]
    rnd = random.Random(42)  # fixed seed: the same feed every run
    stops = []  # (stop_id, name, lat, lon)
    grid = {}  # ~200 m grid cell -> stop indexes, for fast snapping

    def stop_at(lat, lon):
        cell = (round(lat * 500), round(lon * 500))
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for i in grid.get((cell[0] + dy, cell[1] + dx), []):
                    if dist_m((lat, lon), stops[i][2:]) < SNAP_M:
                        return stops[i][0]  # reuse the nearby stop
        sid = f"S{len(stops) + 1:05d}"
        stops.append((sid, f"Stop {len(stops) + 1}", round(lat, 6), round(lon, 6)))
        grid.setdefault(cell, []).append(len(stops) - 1)
        return sid

    routes, trips, stop_times = [], [], []
    for r in range(1, cfg["routes"] + 1):
        # a line between two random points on the edge of the area
        a = rnd.uniform(0, 2 * math.pi)
        b = a + rnd.uniform(math.pi * 0.6, math.pi * 1.4)
        p1 = (SPAN_KM * math.cos(a), SPAN_KM * math.sin(a))
        p2 = (SPAN_KM * math.cos(b), SPAN_KM * math.sin(b))
        n = max(2, int(math.hypot(p2[0] - p1[0], p2[1] - p1[1]) / STOP_SPACING_KM))
        path = []
        for i in range(n + 1):
            t = i / n
            x = p1[0] + (p2[0] - p1[0]) * t + rnd.uniform(-0.15, 0.15)
            y = p1[1] + (p2[1] - p1[1]) * t + rnd.uniform(-0.15, 0.15)
            dlat, dlon = km_to_deg(x, y)
            sid = stop_at(CENTER[0] + dlat, CENTER[1] + dlon)
            if not path or path[-1] != sid:
                path.append(sid)
        route_id = f"R{r:03d}"
        routes.append((route_id, str(r), f"Line {r}"))
        coords = {s[0]: s[2:] for s in stops}
        for direction, seq_stops in ((0, path), (1, path[::-1])):
            for k, start in enumerate(range(SERVICE[0], SERVICE[1] + 1, cfg["headway"] * 60)):
                trip_id = f"{route_id}_{direction}_{k:03d}"
                trips.append((route_id, "WEEKDAY", trip_id, f"Line {r} to {seq_stops[-1]}", direction))
                t = start + rnd.randint(0, 59)
                for seq, sid in enumerate(seq_stops, 1):
                    if seq > 1:
                        t += int(dist_m(coords[seq_stops[seq - 2]], coords[sid]) / (SPEED_KMH / 3.6))
                    stop_times.append((trip_id, hms(t), hms(t + 20), sid, seq))  # 20 s dwell time

    out = os.path.join("data", size)
    os.makedirs(out, exist_ok=True)
    files = {
        "agency.txt": (["agency_id", "agency_name", "agency_url", "agency_timezone"],
                       [("SYN", "Synthetic Transit", "https://example.com", "Africa/Tunis")]),
        "calendar.txt": (["service_id", "monday", "tuesday", "wednesday", "thursday", "friday",
                          "saturday", "sunday", "start_date", "end_date"],
                         [("WEEKDAY", 1, 1, 1, 1, 1, 0, 0, "20260101", "20261231")]),
        "stops.txt": (["stop_id", "stop_name", "stop_lat", "stop_lon"], stops),
        "routes.txt": (["route_id", "route_short_name", "route_long_name"], [(*x, 3) for x in routes]),
        "trips.txt": (["route_id", "service_id", "trip_id", "trip_headsign", "direction_id"], trips),
        "stop_times.txt": (["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence"], stop_times),
    }
    files["routes.txt"] = (files["routes.txt"][0] + ["route_type"], files["routes.txt"][1])  # 3 = bus
    for name, (header, rows) in files.items():
        with open(os.path.join(out, name), "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(header)
            w.writerows(rows)
    print(f"{size}: {len(stops)} stops, {len(routes)} routes, {len(trips)} trips, {len(stop_times)} stop_times -> {out}")


if __name__ == "__main__":
    generate(sys.argv[1] if len(sys.argv) > 1 else "small")
