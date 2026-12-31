# Experiment 006 exploration log

Kalshi games 2026-10-20 to 2026-12-18. At most 30 looks. Money is dollars per eligible game unless stated; print scenario, never a live result.

| # | Look | Result |
|---|---|---|
| 1 | Encompassing, all minutes | model +0.192 [-0.359, +0.697], price +0.685 [+0.171, +1.264]; log loss price 0.5534, model 0.5628; 25695 minutes, 204 games |
| 2 | Encompassing, fourth quarter and overtime | model +0.270 [-0.360, +1.152], price +0.872 [+0.013, +1.722]; log loss price 0.4083, model 0.4132; 4546 minutes, 183 games |
| 3 | Favourite win rate minus price, by price | 80-90c: -6.13c [-13.05, +0.54] (198 games); 90-95c: +0.99c [-5.66, +5.76] (189 games); 95-97c: -0.52c [-5.17, +3.59] (145 games); 97-98.5c: +1.99c [+0.75, +2.50] (127 games); 98.5-99.6c: +0.76c [-0.84, +1.50] (136 games) |
| 4 | LOCK, 0.2% table | 121 triggers in 205 games, 30 days, 0 lost; 6 with a print at 99c or less; conservative +0.045 [+0.008, +0.097], stressed +0.036 [+0.007, +0.076], 6 fills, 1000 contracts at 99.00c, 0 lost fills; optimistic +0.045 [+0.008, +0.097], 6 fills |
| 5 | LOCK, 0.5% table | 150 triggers in 205 games, 30 days, 0 lost; 43 with a print at 99c or less; conservative +0.585 [+0.262, +1.111], stressed +0.384 [+0.127, +0.864], 43 fills, 8250 contracts at 98.45c, 0 lost fills; optimistic +0.580 [+0.256, +1.101], 43 fills |
| 6 | LOCK, 1.0% table | 164 triggers in 205 games, 30 days, 0 lost; 112 with a print at 99c or less; conservative +1.859 [+1.414, +2.475], stressed +0.465 [+0.169, +0.939], 112 fills, 22250 contracts at 98.16c, 0 lost fills; optimistic +1.803 [+1.357, +2.418], 112 fills |
| 7 | LOCK, 0.2% table, 30 s later | 121 triggers in 205 games, 30 days, 0 lost; 5 with a print at 99c or less; conservative +0.036 [+0.000, +0.085], stressed +0.029 [+0.000, +0.067], 5 fills, 800 contracts at 99.00c, 0 lost fills; optimistic +0.036 [+0.000, +0.085], 5 fills |
| 8 | LOCK, 1.0% table, 30 s later | 164 triggers in 205 games, 30 days, 0 lost; 105 with a print at 99c or less; conservative +1.907 [+1.387, +2.561], stressed +0.601 [+0.221, +1.099], 105 fills, 20850 contracts at 97.99c, 0 lost fills; optimistic +1.949 [+1.423, +2.608], 105 fills |
| 9 | LOCK, 1.0% table, pay at most 98c | 164 triggers in 205 games, 30 days, 0 lost; 71 with a print at 99c or less; conservative +1.736 [+1.276, +2.336], stressed +0.869 [+0.548, +1.348], 71 fills, 13844 contracts at 97.25c, 0 lost fills; optimistic +1.692 [+1.246, +2.277], 71 fills |
| 10 | GAP, q4, at least 1.0c | 44 signals, 38 filled, 36 won, mean entry 94.47c, model 96.17c; -0.005 [-0.402, +0.271] |
| 11 | GAP, q4, at least 1.5c | 37 signals, 33 filled, 31 won, mean entry 94.70c, model 96.47c; -0.044 [-0.443, +0.231] |
| 12 | GAP, q4, at least 2.0c | 29 signals, 25 filled, 24 won, mean entry 94.80c, model 96.54c; +0.026 [-0.301, +0.197] |
| 13 | GAP, q3, at least 1.0c | 26 signals, 26 filled, 25 won, mean entry 93.46c, model 95.51c; +0.072 [-0.252, +0.296] |
| 14 | GAP, q3, at least 1.5c | 20 signals, 20 filled, 20 won, mean entry 92.55c, model 94.99c; +0.170 [+0.076, +0.278] |
| 15 | GAP, q3, at least 2.0c | 16 signals, 16 filled, 16 won, mean entry 92.88c, model 95.51c; +0.130 [+0.060, +0.219] |
| 16 | GAP, h1_lead15, at least 1.0c | 32 signals, 32 filled, 22 won, mean entry 80.50c, model 85.50c; -0.498 [-1.144, +0.087] |
| 17 | GAP, h1_lead15, at least 1.5c | 27 signals, 27 filled, 18 won, mean entry 79.93c, model 85.52c; -0.471 [-1.099, +0.082] |
| 18 | GAP, h1_lead15, at least 2.0c | 23 signals, 23 filled, 16 won, mean entry 77.96c, model 84.34c; -0.267 [-0.805, +0.207] |
| 19 | Passive bid at 99c, 0.2% table | 6 of 121 triggers filled strictly through, 1200 contracts; +0.058 [+0.011, +0.111]; median volume printed exactly at the bid 12775 |
| 20 | Passive bid at 98c, 0.2% table | 2 of 121 triggers filled strictly through, 400 contracts; +0.038 [+0.000, +0.101]; median volume printed exactly at the bid 0 |
| 21 | LOCK with the loss rate from ESPN history charged to every trigger | 0.2: +0.032 [-0.036, +0.081], stressed -0.191, 0.0 losses expected, 0 seen; 0.5: +0.070 [-0.322, +0.601], stressed -0.147, 0.5 losses expected, 0 seen; 1.0: +0.082 [-0.446, +0.713], stressed -0.196, 1.8 losses expected, 0 seen; 1.0_max98: -0.041 [-0.583, +0.580], stressed -0.319, 1.8 losses expected, 0 seen |
