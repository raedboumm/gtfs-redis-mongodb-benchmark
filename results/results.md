### Dataset `small`: 335,070 stop_times

| Metric | Redis | MongoDB |
|---|---|---|
| Ingestion time | 6.8 s | 4.7 s |
| Footprint | 44.8 MB RAM (15,735 keys) | 9.0 MB data on disk (compressed) + 14.4 MB indexes; 30.3 MB uncompressed (342,937 docs) |

| Query | Redis p50 / p95 (ms) | MongoDB p50 / p95 (ms) | Redis ops/s (16 clients) | MongoDB ops/s (16 clients) | Same answers |
|---|---|---|---|---|---|
| `stop` | 0.66 / 0.975 | 0.943 / 1.708 | 5,821 | 3,564 | 300/300 |
| `nearby` | 0.709 / 0.878 | 1.294 / 1.645 | 4,738 | 3,288 | 300/300 |
| `next_departures` | 0.701 / 0.954 | 1.131 / 1.675 | 4,636 | 3,283 | 300/300 |
| `trip_stops` | 0.879 / 1.225 | 1.295 / 1.643 | 2,720 | 2,698 | 300/300 |
| `direct_trip` | 1.542 / 1.994 | 3.903 / 6.776 | 1,713 | 482 | 300/300 |

### Dataset `large`: 2,473,546 stop_times

| Metric | Redis | MongoDB |
|---|---|---|
| Ingestion time | 101.3 s | 35.5 s |
| Footprint | 308.1 MB RAM (96,777 keys) | 57.3 MB data on disk (compressed) + 106.9 MB indexes; 223.0 MB uncompressed (2,521,934 docs) |

| Query | Redis p50 / p95 (ms) | MongoDB p50 / p95 (ms) | Redis ops/s (16 clients) | MongoDB ops/s (16 clients) | Same answers |
|---|---|---|---|---|---|
| `stop` | 0.64 / 0.816 | 0.908 / 1.448 | 5,647 | 3,652 | 300/300 |
| `nearby` | 0.712 / 0.941 | 1.249 / 1.813 | 4,268 | 3,349 | 288/300 |
| `next_departures` | 0.699 / 0.953 | 1.171 / 1.798 | 4,497 | 3,375 | 300/300 |
| `trip_stops` | 0.878 / 1.084 | 1.294 / 1.608 | 2,643 | 2,945 | 300/300 |
| `direct_trip` | 2.105 / 2.903 | 7.646 / 10.59 | 1,054 | 214 | 300/300 |
