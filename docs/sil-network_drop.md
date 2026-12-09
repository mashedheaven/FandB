# SIL run network_drop-hub-1796750939

network_drop / hub / seed 1001 / 20.0x, 5.6 min wall

| metric | SIL (hub) | SimPy | diff % |
|---|---|---|---|
| instore_wait_mean | 304.4 | 248.9 | +22% |
| instore_wait_p95 | 576.5 | 384.2 | +50% |
| delivery_late_mean | 40.7 | 18.4 | +121% |
| rider_wait_mean | 22.9 | 6.7 | +244% |
| food_idle_mean | 147.4 | 175.0 | -16% |
| delivery_e2e_mean | 687.9 | 651.3 | +6% |
| small_order_wait_mean | 225.6 | 182.7 | +23% |

- orders: 137 (rejected 0), unfinished 0
- GrabFood: 36 accepted, 6 duplicate webhooks, rider wait (platform view) 10.7 s
- foodpanda: 9 accepted, 0 duplicate webhooks, rider wait (platform view) 72.3 s
- bots: w1: 88 tasks, 5 reconnects, 1 replayed, w2: 194 tasks, 5 reconnects, 1 replayed, w3: 137 tasks, 5 reconnects, 1 replayed, w4: 134 tasks, 5 reconnects, 3 replayed, w5: 153 tasks, 5 reconnects, 1 replayed

Checks: no_lost_orders=PASS, all_completed=PASS, no_duplicate_orders=PASS, all_collected=PASS
