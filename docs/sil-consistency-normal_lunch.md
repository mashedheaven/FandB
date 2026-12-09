# SIL run normal_lunch-hub-1796751296

normal_lunch / hub / seed 1002 / 10.0x, 9.3 min wall

| metric | SIL (hub) | SimPy | diff % |
|---|---|---|---|
| instore_wait_mean | 263.2 | 258.3 | +2% |
| instore_wait_p95 | 369.0 | 357.1 | +3% |
| delivery_late_mean | 44.9 | 36.4 | +23% |
| rider_wait_mean | 29.4 | 24.7 | +19% |
| food_idle_mean | 176.8 | 175.8 | +1% |
| delivery_e2e_mean | 593.6 | 568.6 | +4% |
| small_order_wait_mean | 201.8 | 193.7 | +4% |

- orders: 96 (rejected 0), unfinished 0
- GrabFood: 28 accepted, 5 duplicate webhooks, rider wait (platform view) 35.6 s
- foodpanda: 12 accepted, 1 duplicate webhooks, rider wait (platform view) 15.1 s
- bots: w1: 76 tasks, 0 reconnects, 0 replayed, w2: 142 tasks, 0 reconnects, 0 replayed, w3: 116 tasks, 0 reconnects, 0 replayed, w4: 99 tasks, 0 reconnects, 0 replayed, w5: 86 tasks, 0 reconnects, 0 replayed

Checks: no_lost_orders=PASS, all_completed=PASS, no_duplicate_orders=PASS, all_collected=PASS
