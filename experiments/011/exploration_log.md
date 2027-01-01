# Experiment 011 exploration log

Net cents per contract filled, 10 contracts an order, held to settlement (Part B: marked 20 to 30 s later). Paper scenario on historical quotes and prints. Brackets are one-sided bounds, the wider of resampled days and 15-minute windows. 21 of 25 looks used.

| # | Look | Result |
|---|---|---|
| 1 | C1, 1 s arrival, 10 s life (primary) | 1172 fills (10654 contracts), 17 days, price 6.2c, lost 6.0%; net +0.20c [-1.81, +2.06] at 0.5%, [-1.31, +1.62] at 2.5%; halves +0.26 / +0.14; 1817 orders in 1526 markets, 64.5% filled, 54 not placed (would cross), 43 with the quote already gone; all qualifying quotes lose 4.7%; losses charged at that rate +0.97c |
| 2 | C2, 1 s arrival, 10 s life (primary) | 2605 fills (24545 contracts), 19 days, price 6.8c, lost 6.4%; net +0.41c [-1.32, +1.81] at 0.5%, [-0.86, +1.51] at 2.5%; halves +1.13 / -0.27; 8107 orders in 4293 markets, 32.1% filled, 381 not placed (would cross), 635 with the quote already gone; all qualifying quotes lose 4.2%; losses charged at that rate +1.37c |
| 3 | C1, every order fills (upper bound) | 1494 fills (14940 contracts), 17 days, price 6.5c, lost 5.9%; net +0.61c [-1.11, +2.28] at 0.5%, [-0.68, +1.86] at 2.5%; halves +0.85 / +0.38; 1494 orders |
| 4 | C2, every order fills (upper bound) | 4196 fills (41960 contracts), 19 days, price 7.4c, lost 5.8%; net +1.54c [+0.43, +2.53] at 0.5%, [+0.70, +2.32] at 2.5%; halves +1.86 / +1.23; 4196 orders |
| 5 | C1, life 30 | 1364 fills (13021 contracts), 17 days, price 6.3c, lost 5.9%; net +0.34c [-1.44, +2.15] at 0.5%, [-1.01, +1.69] at 2.5%; halves +0.68 / +0.01; 1620 orders |
| 6 | C2, life 30 | 3252 fills (31299 contracts), 19 days, price 6.8c, lost 6.6%; net +0.24c [-1.35, +1.54] at 0.5%, [-0.94, +1.26] at 2.5%; halves +0.94 / -0.43; 6559 orders |
| 7 | C1, life 55 | 1400 fills (13659 contracts), 17 days, price 6.3c, lost 6.0%; net +0.35c [-1.37, +2.08] at 0.5%, [-0.97, +1.64] at 2.5%; halves +0.54 / +0.17; 1573 orders |
| 8 | C2, life 55 | 3502 fills (34150 contracts), 19 days, price 6.8c, lost 6.9%; net -0.12c [-1.41, +1.09] at 0.5%, [-1.10, +0.80] at 2.5%; halves +0.25 / -0.46; 5955 orders |
| 9 | C1, arrival 2 | 1140 fills (10401 contracts), 17 days, price 6.2c, lost 6.3%; net -0.03c [-2.05, +1.89] at 0.5%, [-1.58, +1.42] at 2.5%; halves -0.00 / -0.06; 1807 orders |
| 10 | C2, arrival 2 | 2541 fills (23993 contracts), 19 days, price 6.7c, lost 6.6%; net +0.05c [-1.82, +1.59] at 0.5%, [-1.31, +1.24] at 2.5%; halves +0.90 / -0.74; 8076 orders |
| 11 | C1, hidden bad fills | 1210 fills (11272 contracts), 17 days, price 6.2c, lost 5.9%; net +0.28c [-1.67, +2.14] at 0.5%, [-1.19, +1.68] at 2.5%; halves +0.51 / +0.06; 1797 orders |
| 12 | C2, hidden bad fills | 2722 fills (26273 contracts), 19 days, price 6.8c, lost 6.6%; net +0.23c [-1.39, +1.59] at 0.5%, [-0.99, +1.30] at 2.5%; halves +0.91 / -0.41; 7902 orders |
| 13 | C1, maker fee 0.0175 x P x (1-P) | 1172 fills (10654 contracts), 17 days, price 6.2c, lost 6.0%; net +0.10c [-1.91, +1.96] at 0.5%, [-1.41, +1.52] at 2.5%; halves +0.16 / +0.04; 1817 orders |
| 14 | C2, maker fee 0.0175 x P x (1-P) | 2605 fills (24545 contracts), 19 days, price 6.8c, lost 6.4%; net +0.30c [-1.43, +1.70] at 0.5%, [-0.97, +1.40] at 2.5%; halves +1.02 / -0.38; 8107 orders |
| 15 | C2 at the front of the queue: any purchase at the ask or higher fills us (description only) | 3611 fills (33978 contracts), 19 days, price 6.7c, lost 5.8%; net +0.96c [-0.32, +2.02] at 0.5%, [+0.01, +1.79] at 2.5%; halves +1.28 / +0.64; losses charged at the quotes' rate +1.37c |
| 16 | C1, without orders whose quote was already gone before arrival (announced in the protocol, coded after looks 1-19) | 1153 fills (10500 contracts), 17 days, price 6.2c, lost 6.0%; net +0.19c [-1.80, +2.05] at 0.5%, [-1.31, +1.61] at 2.5%; halves +0.12 / +0.25; 1799 orders |
| 17 | C2, without orders whose quote was already gone before arrival (announced in the protocol, coded after looks 1-19) | 2293 fills (21483 contracts), 19 days, price 6.6c, lost 6.4%; net +0.21c [-1.39, +1.73] at 0.5%, [-1.01, +1.36] at 2.5%; halves +0.77 / -0.32; 7909 orders |
| 18 | Part B KXETH15M | 60 of 752 events (multiple 6), median lag +0.04 s (n=54); 0.5 s: -1.61c [-3.93, +0.83] n=50; 1 s: -0.41c [-2.90, +1.99] n=41; 2 s: -1.20c [-3.95, +1.43] n=38; closed for a slow taker |
| 19 | Part B KXSOL15M | 60 of 648 events (multiple 6), median lag +0.05 s (n=53); 0.5 s: -2.85c [-5.23, -0.48] n=41; 1 s: -2.26c [-4.66, +0.16] n=33; 2 s: -0.38c [-3.01, +2.13] n=24; closed for a slow taker |
| 20 | Part B KXXRP15M | 60 of 706 events (multiple 6), median lag +0.02 s (n=54); 0.5 s: -1.21c [-4.20, +1.46] n=41; 1 s: -1.82c [-5.34, +1.17] n=33; 2 s: -1.36c [-5.03, +1.92] n=37; closed for a slow taker |
| 21 | Part B KXBNB15M | 60 of 692 events (multiple 6), median lag +0.01 s (n=52); 0.5 s: -1.31c [-4.79, +1.98] n=24; 1 s: -0.81c [-3.31, +1.64] n=23; 2 s: -4.93c [-12.72, +0.95] n=12; closed for a slow taker |
