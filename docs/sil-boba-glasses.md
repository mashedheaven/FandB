# SIL run boba_rush-hub-1796910596

boba_rush / hub / seed 1000 / 15.0x, 4.0 min wall

| metric | SIL (hub) | SimPy | diff % |
|---|---|---|---|
| instore_wait_mean | 244.2 | 205.4 | +19% |
| instore_wait_p95 | 536.7 | 472.6 | +14% |
| delivery_late_mean | 174.0 | 107.1 | +62% |
| rider_wait_mean | 151.0 | 94.9 | +59% |
| food_idle_mean | 46.9 | 63.2 | -26% |
| delivery_e2e_mean | 709.1 | 632.4 | +12% |
| small_order_wait_mean | 202.5 | 161.1 | +26% |
| pearls_empty_min | 0.0 | 0.0 | - |
| portions_wasted | 0.0 | 0.0 | - |

- orders: 45 (rejected 0), unfinished 0
- GrabFood: 16 accepted, 2 duplicate webhooks, rider wait (platform view) 179.5 s
- foodpanda: 3 accepted, 0 duplicate webhooks, rider wait (platform view) 0.0 s
- bots: w1 (glasses): 161 tasks, 0 reconnects, 0 replayed, w2 (glasses): 143 tasks, 0 reconnects, 0 replayed, w3: 115 tasks, 0 reconnects, 0 replayed

## Smart-glasses cup check

- wrong cups picked up by bots: 8 -> caught by the camera check: 5, went out wrong: 3
- hub: 219 steps verified by camera, 7 unverified, 5 wrong-cup blocks, 0 overrides, 267 hands-free starts, 470 cup sightings

Checks: no_lost_orders=PASS, all_completed=PASS, no_duplicate_orders=PASS, all_collected=PASS
