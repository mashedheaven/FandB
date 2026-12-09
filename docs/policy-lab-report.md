# Policy lab report

`python -m sim.experiment --policies fcfs,fcfs_jit,atc_rules,hub --scenarios normal_lunch,delivery_surge,staff_sick,fryer_down,catering,stockout,platform_glitch --reps 12 --out reports`

12 replications per cell, common random numbers, 95% paired CIs vs **fcfs**. Times in seconds.

## catering

_A 40-item counter order at 12:15_

| policy | delivery_late_mean | rider_wait_mean | food_idle_mean | delivery_e2e_mean | instore_wait_mean | instore_wait_p95 | instore_wait_max | small_order_wait_mean | large_order_wait_mean |
|---|---|---|---|---|---|---|---|---|---|
| atc_rules | 43.2 (-3.0 [-10.4, +4.3]) | 32.7 (-2.6 [-8.4, +3.2]) | 308.4 (-0.5 [-8.5, +7.5]) | 632.3 (-2.6 [-8.4, +3.2]) | 287.5 (**-17.5 [-25.8, -9.2]**) | 519.6 (-37.7 [-79.4, +4.1]) | 803.8 (**+62.7 [+7.7, +117.6]**) | 196.3 (**-23.5 [-30.8, -16.3]**) | 393.8 (+2.1 [-9.5, +13.7]) |
| fcfs | 46.3 | 35.3 | 308.9 | 634.9 | 305.0 | 557.3 | 741.2 | 219.9 | 391.7 |
| fcfs_jit | 46.6 (+0.3 [-4.2, +4.9]) | 36.1 (+0.8 [-3.1, +4.8]) | 128.0 (**-180.9 [-201.7, -160.0]**) | 635.7 (+0.8 [-3.1, +4.8]) | 302.6 (-2.3 [-5.0, +0.3]) | 541.0 (-16.2 [-33.1, +0.6]) | 768.3 (+27.2 [-30.1, +84.4]) | 219.4 (-0.4 [-4.4, +3.5]) | 389.9 (-1.8 [-6.7, +3.2]) |
| hub | 41.7 (**-4.5 [-9.0, -0.0]**) | 32.7 (-2.6 [-6.0, +0.8]) | 128.8 (**-180.1 [-201.1, -159.1]**) | 632.3 (-2.6 [-6.0, +0.8]) | 286.3 (**-18.7 [-22.6, -14.8]**) | 501.3 (**-56.0 [-74.0, -37.9]**) | 841.2 (**+100.1 [+16.9, +183.2]**) | 194.8 (**-25.1 [-30.8, -19.4]**) | 392.3 (+0.6 [-5.4, +6.7]) |

## delivery_surge

_Rain: delivery share 30% -> 60% for 45 min from 12:15_

| policy | delivery_late_mean | rider_wait_mean | food_idle_mean | delivery_e2e_mean | instore_wait_mean | instore_wait_p95 | instore_wait_max | small_order_wait_mean | large_order_wait_mean |
|---|---|---|---|---|---|---|---|---|---|
| atc_rules | 29.6 (**-8.4 [-15.9, -1.0]**) | 21.9 (-6.3 [-12.8, +0.1]) | 314.7 (+0.4 [-7.2, +7.9]) | 617.2 (-6.3 [-12.8, +0.1]) | 262.6 (**-10.7 [-16.7, -4.7]**) | 414.3 (**-30.5 [-59.1, -1.9]**) | 536.6 (-21.3 [-64.7, +22.0]) | 183.4 (**-10.7 [-16.1, -5.2]**) | 344.8 (-3.1 [-8.9, +2.7]) |
| fcfs | 38.1 | 28.3 | 314.3 | 623.5 | 273.3 | 444.8 | 557.9 | 194.0 | 347.9 |
| fcfs_jit | 31.8 (-6.3 [-18.3, +5.7]) | 24.2 (-4.1 [-14.2, +6.1]) | 136.4 (**-177.9 [-204.3, -151.6]**) | 619.5 (-4.1 [-14.2, +6.1]) | 269.2 (-4.1 [-11.0, +2.8]) | 421.3 (-23.5 [-60.3, +13.3]) | 524.6 (-33.3 [-69.1, +2.5]) | 191.6 (-2.4 [-7.3, +2.5]) | 342.0 (-5.9 [-15.0, +3.2]) |
| hub | 32.3 (**-5.7 [-11.3, -0.1]**) | 25.1 (-3.2 [-7.8, +1.3]) | 133.2 (**-181.1 [-205.4, -156.8]**) | 620.3 (-3.2 [-7.8, +1.3]) | 262.2 (**-11.2 [-18.2, -4.1]**) | 421.0 (-23.7 [-57.0, +9.6]) | 547.5 (-10.4 [-52.1, +31.3]) | 181.0 (**-13.0 [-19.0, -7.0]**) | 344.4 (-3.5 [-11.6, +4.6]) |

## fryer_down

_Three of six fryer baskets down 12:00-12:20_

| policy | delivery_late_mean | rider_wait_mean | food_idle_mean | delivery_e2e_mean | instore_wait_mean | instore_wait_p95 | instore_wait_max | small_order_wait_mean | large_order_wait_mean |
|---|---|---|---|---|---|---|---|---|---|
| atc_rules | 38.3 (-2.5 [-9.5, +4.4]) | 28.9 (-2.5 [-8.2, +3.2]) | 307.7 (**-10.3 [-16.9, -3.7]**) | 628.5 (-2.5 [-8.2, +3.2]) | 281.4 (**-14.6 [-24.3, -4.9]**) | 488.9 (-23.8 [-56.5, +9.0]) | 637.8 (+1.9 [-61.1, +65.0]) | 189.8 (**-18.9 [-27.5, -10.4]**) | 379.0 (+1.3 [-12.2, +14.9]) |
| fcfs | 40.8 | 31.4 | 317.9 | 631.0 | 296.0 | 512.7 | 635.9 | 208.8 | 377.7 |
| fcfs_jit | 39.4 (-1.3 [-7.8, +5.1]) | 30.5 (-0.9 [-6.4, +4.6]) | 130.7 (**-187.3 [-208.1, -166.5]**) | 630.1 (-0.9 [-6.4, +4.6]) | 291.9 (-4.2 [-12.8, +4.4]) | 512.7 (+0.0 [-20.5, +20.5]) | 637.1 (+1.2 [-54.1, +56.5]) | 202.2 (-6.6 [-13.2, +0.0]) | 378.1 (+0.4 [-12.8, +13.6]) |
| hub | 36.7 (-4.1 [-10.4, +2.2]) | 29.0 (-2.4 [-7.9, +3.0]) | 129.8 (**-188.2 [-208.7, -167.6]**) | 628.6 (-2.4 [-7.9, +3.0]) | 279.7 (**-16.4 [-26.2, -6.6]**) | 492.1 (-20.6 [-53.3, +12.0]) | 644.7 (+8.8 [-37.9, +55.4]) | 187.9 (**-20.9 [-28.3, -13.4]**) | 376.0 (-1.7 [-18.5, +15.1]) |

## normal_lunch

_Baseline lunch peak, 35% delivery, 5 staff_

| policy | delivery_late_mean | rider_wait_mean | food_idle_mean | delivery_e2e_mean | instore_wait_mean | instore_wait_p95 | instore_wait_max | small_order_wait_mean | large_order_wait_mean |
|---|---|---|---|---|---|---|---|---|---|
| atc_rules | 27.5 (-3.6 [-8.9, +1.7]) | 20.0 (-3.0 [-6.9, +1.0]) | 325.1 (-4.0 [-10.3, +2.3]) | 619.6 (-3.0 [-6.9, +1.0]) | 266.2 (**-11.3 [-18.2, -4.4]**) | 420.0 (-20.1 [-51.4, +11.3]) | 556.6 (+10.4 [-43.5, +64.4]) | 183.8 (**-14.7 [-18.9, -10.4]**) | 350.7 (-1.5 [-11.2, +8.2]) |
| fcfs | 31.1 | 22.9 | 329.1 | 622.5 | 277.5 | 440.1 | 546.2 | 198.5 | 352.1 |
| fcfs_jit | 31.7 (+0.5 [-2.9, +4.0]) | 24.0 (+1.0 [-1.9, +3.9]) | 133.1 (**-196.0 [-216.2, -175.8]**) | 623.6 (+1.0 [-1.9, +3.9]) | 275.8 (-1.7 [-7.0, +3.5]) | 431.6 (-8.5 [-31.8, +14.9]) | 544.1 (-2.1 [-44.5, +40.3]) | 196.7 (-1.8 [-8.7, +5.1]) | 349.7 (-2.4 [-11.1, +6.3]) |
| hub | 28.5 (-2.6 [-7.4, +2.1]) | 21.5 (-1.4 [-5.5, +2.6]) | 133.3 (**-195.8 [-216.4, -175.1]**) | 621.1 (-1.4 [-5.5, +2.6]) | 265.8 (**-11.7 [-18.6, -4.8]**) | 422.8 (-17.3 [-41.9, +7.4]) | 560.3 (+14.1 [-23.4, +51.5]) | 183.6 (**-14.9 [-20.1, -9.7]**) | 351.2 (-0.9 [-10.4, +8.6]) |

## platform_glitch

_Burst of 30 delayed delivery orders at 12:40_

| policy | delivery_late_mean | rider_wait_mean | food_idle_mean | delivery_e2e_mean | instore_wait_mean | instore_wait_p95 | instore_wait_max | small_order_wait_mean | large_order_wait_mean |
|---|---|---|---|---|---|---|---|---|---|
| atc_rules | 137.7 (**-13.8 [-22.7, -4.8]**) | 116.9 (**-11.4 [-19.9, -3.0]**) | 233.1 (-4.5 [-11.1, +2.1]) | 715.5 (**-11.4 [-19.9, -3.0]**) | 327.0 (**-11.2 [-20.6, -1.8]**) | 733.9 (+31.4 [-15.5, +78.4]) | 927.3 (**+49.7 [+16.9, +82.5]**) | 235.6 (**-24.8 [-36.0, -13.6]**) | 410.5 (+5.3 [-3.5, +14.1]) |
| fcfs | 151.4 | 128.4 | 237.7 | 726.9 | 338.2 | 702.5 | 877.6 | 260.4 | 405.3 |
| fcfs_jit | 163.9 (+12.4 [-0.2, +25.1]) | 140.7 (**+12.3 [+1.1, +23.5]**) | 109.3 (**-128.3 [-143.6, -113.0]**) | 739.2 (**+12.3 [+1.1, +23.5]**) | 343.5 (+5.3 [-0.9, +11.5]) | 741.7 (**+39.2 [+6.3, +72.1]**) | 930.8 (+53.2 [-6.6, +113.0]) | 266.0 (+5.6 [-0.5, +11.8]) | 410.0 (+4.7 [-3.6, +13.0]) |
| hub | 144.2 (-7.3 [-17.9, +3.4]) | 123.7 (-4.7 [-14.8, +5.4]) | 109.7 (**-127.9 [-143.9, -112.0]**) | 722.2 (-4.7 [-14.8, +5.4]) | 329.8 (**-8.3 [-16.1, -0.6]**) | 740.8 (+38.3 [-14.6, +91.2]) | 943.0 (**+65.4 [+15.5, +115.2]**) | 239.5 (**-20.9 [-30.0, -11.8]**) | 414.3 (+9.1 [-5.5, +23.6]) |

## staff_sick

_One fewer worker all service_

| policy | delivery_late_mean | rider_wait_mean | food_idle_mean | delivery_e2e_mean | instore_wait_mean | instore_wait_p95 | instore_wait_max | small_order_wait_mean | large_order_wait_mean |
|---|---|---|---|---|---|---|---|---|---|
| atc_rules | 30.6 (-4.6 [-10.9, +1.7]) | 23.3 (-2.5 [-8.5, +3.4]) | 317.8 (+2.1 [-3.8, +7.9]) | 617.4 (-2.5 [-8.5, +3.4]) | 270.5 (**-13.7 [-20.3, -7.1]**) | 439.4 (-30.2 [-61.7, +1.3]) | 550.0 (-16.6 [-59.9, +26.7]) | 189.1 (**-13.2 [-18.1, -8.3]**) | 360.2 (-11.4 [-24.9, +2.2]) |
| fcfs | 35.2 | 25.8 | 315.8 | 619.9 | 284.2 | 469.5 | 566.6 | 202.4 | 371.5 |
| fcfs_jit | 32.9 (-2.3 [-5.4, +0.9]) | 26.1 (+0.2 [-2.5, +3.0]) | 126.8 (**-189.0 [-216.9, -161.1]**) | 620.1 (+0.2 [-2.5, +3.0]) | 278.8 (**-5.4 [-9.5, -1.3]**) | 439.1 (**-30.5 [-57.4, -3.6]**) | 559.4 (-7.2 [-46.6, +32.2]) | 199.4 (-2.9 [-7.3, +1.4]) | 361.6 (-10.0 [-22.9, +2.9]) |
| hub | 27.9 (**-7.2 [-12.6, -1.9]**) | 22.6 (-3.2 [-8.2, +1.8]) | 129.4 (**-186.3 [-215.3, -157.4]**) | 616.7 (-3.2 [-8.2, +1.8]) | 265.4 (**-18.8 [-24.3, -13.2]**) | 421.0 (**-48.5 [-74.6, -22.4]**) | 536.8 (-29.9 [-79.7, +19.9]) | 186.1 (**-16.2 [-20.7, -11.8]**) | 359.0 (-12.5 [-27.9, +2.8]) |

## stockout

_Beef patties run out at 12:30 (auto-86)_

| policy | delivery_late_mean | rider_wait_mean | food_idle_mean | delivery_e2e_mean | instore_wait_mean | instore_wait_p95 | instore_wait_max | small_order_wait_mean | large_order_wait_mean |
|---|---|---|---|---|---|---|---|---|---|
| atc_rules | 23.4 (-2.2 [-5.1, +0.8]) | 17.7 (-1.7 [-3.6, +0.2]) | 352.3 (-2.2 [-5.9, +1.6]) | 623.7 (-1.7 [-3.6, +0.2]) | 251.1 (**-8.0 [-12.0, -3.9]**) | 399.3 (-13.1 [-33.0, +6.8]) | 483.0 (-28.9 [-74.8, +17.1]) | 170.2 (**-6.9 [-10.2, -3.5]**) | 357.9 (+0.0 [-8.5, +8.5]) |
| fcfs | 25.5 | 19.4 | 354.5 | 625.4 | 259.1 | 412.4 | 511.8 | 177.1 | 357.8 |
| fcfs_jit | 25.6 (+0.1 [-1.1, +1.3]) | 20.9 (+1.6 [-0.2, +3.3]) | 134.0 (**-220.5 [-248.0, -193.0]**) | 627.0 (+1.6 [-0.2, +3.3]) | 258.4 (-0.7 [-4.4, +3.0]) | 415.9 (+3.5 [-18.4, +25.5]) | 494.0 (-17.8 [-48.9, +13.2]) | 177.6 (+0.5 [-2.5, +3.5]) | 355.2 (-2.6 [-10.1, +4.9]) |
| hub | 24.8 (-0.7 [-3.4, +2.0]) | 20.5 (+1.1 [-1.2, +3.5]) | 132.9 (**-221.5 [-249.0, -194.1]**) | 626.5 (+1.1 [-1.2, +3.5]) | 252.6 (**-6.5 [-10.9, -2.1]**) | 407.3 (-5.1 [-27.5, +17.4]) | 500.2 (-11.6 [-56.3, +33.0]) | 170.5 (**-6.6 [-9.5, -3.7]**) | 357.4 (-0.5 [-10.3, +9.3]) |

## Simulation-to-pilot gate (criterion 2)

Pass = delivery lateness AND rider wait improve (CI < 0) without in-store p95/max getting significantly worse, in >= 6 scenarios.

- **fcfs_jit**: passes in 0/7 scenarios (none) -> **NOT YET**
  - catering: delivery_lateness_improved=no, rider_wait_improved=no, food_idle_improved=yes, instore_p95_not_worse=yes, instore_max_not_worse=yes
  - delivery_surge: delivery_lateness_improved=no, rider_wait_improved=no, food_idle_improved=yes, instore_p95_not_worse=yes, instore_max_not_worse=yes
  - fryer_down: delivery_lateness_improved=no, rider_wait_improved=no, food_idle_improved=yes, instore_p95_not_worse=yes, instore_max_not_worse=yes
  - normal_lunch: delivery_lateness_improved=no, rider_wait_improved=no, food_idle_improved=yes, instore_p95_not_worse=yes, instore_max_not_worse=yes
  - platform_glitch: delivery_lateness_improved=no, rider_wait_improved=no, food_idle_improved=yes, instore_p95_not_worse=no, instore_max_not_worse=yes
  - staff_sick: delivery_lateness_improved=no, rider_wait_improved=no, food_idle_improved=yes, instore_p95_not_worse=yes, instore_max_not_worse=yes
  - stockout: delivery_lateness_improved=no, rider_wait_improved=no, food_idle_improved=yes, instore_p95_not_worse=yes, instore_max_not_worse=yes
- **atc_rules**: passes in 0/7 scenarios (none) -> **NOT YET**
  - catering: delivery_lateness_improved=no, rider_wait_improved=no, food_idle_improved=no, instore_p95_not_worse=yes, instore_max_not_worse=no
  - delivery_surge: delivery_lateness_improved=yes, rider_wait_improved=no, food_idle_improved=no, instore_p95_not_worse=yes, instore_max_not_worse=yes
  - fryer_down: delivery_lateness_improved=no, rider_wait_improved=no, food_idle_improved=yes, instore_p95_not_worse=yes, instore_max_not_worse=yes
  - normal_lunch: delivery_lateness_improved=no, rider_wait_improved=no, food_idle_improved=no, instore_p95_not_worse=yes, instore_max_not_worse=yes
  - platform_glitch: delivery_lateness_improved=yes, rider_wait_improved=yes, food_idle_improved=no, instore_p95_not_worse=yes, instore_max_not_worse=no
  - staff_sick: delivery_lateness_improved=no, rider_wait_improved=no, food_idle_improved=no, instore_p95_not_worse=yes, instore_max_not_worse=yes
  - stockout: delivery_lateness_improved=no, rider_wait_improved=no, food_idle_improved=no, instore_p95_not_worse=yes, instore_max_not_worse=yes
- **hub**: passes in 0/7 scenarios (none) -> **NOT YET**
  - catering: delivery_lateness_improved=yes, rider_wait_improved=no, food_idle_improved=yes, instore_p95_not_worse=yes, instore_max_not_worse=no
  - delivery_surge: delivery_lateness_improved=yes, rider_wait_improved=no, food_idle_improved=yes, instore_p95_not_worse=yes, instore_max_not_worse=yes
  - fryer_down: delivery_lateness_improved=no, rider_wait_improved=no, food_idle_improved=yes, instore_p95_not_worse=yes, instore_max_not_worse=yes
  - normal_lunch: delivery_lateness_improved=no, rider_wait_improved=no, food_idle_improved=yes, instore_p95_not_worse=yes, instore_max_not_worse=yes
  - platform_glitch: delivery_lateness_improved=no, rider_wait_improved=no, food_idle_improved=yes, instore_p95_not_worse=yes, instore_max_not_worse=no
  - staff_sick: delivery_lateness_improved=yes, rider_wait_improved=no, food_idle_improved=yes, instore_p95_not_worse=yes, instore_max_not_worse=yes
  - stockout: delivery_lateness_improved=no, rider_wait_improved=no, food_idle_improved=yes, instore_p95_not_worse=yes, instore_max_not_worse=yes
