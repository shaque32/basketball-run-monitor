# Experiment 008 exploration log

Event dates 2026-05-01 to 2026-10-31. At most 40 looks. Money is net cents per contract (10 contracts, taker, held to settlement), hourly-quote scenario. Brackets are one-sided 97.5% bounds from resampling whole dates.

23 looks holding 88 intervals. If nothing were there, about 2.2 intervals would still show a lower bound above zero by chance (fewer in practice, because every trade pays a fee).

| # | Look | Result |
|---|---|---|
| 1 | F1 scores D1 | 1201 city-days, 183 dates. Brier forecast 0.7363, market 0.6285, difference +0.1078 [+0.0920, +0.1235]; log score 1.4658 against 1.1930, difference +0.2728 [+0.2337, +0.3102] (lower is better). Joint regression: price 1.29 [+1.1649, +1.4149], forecast -0.03 [-0.1333, +0.0731]; walk-forward gain -0.00018 [-0.0004, +0.0001] per bracket. Reading: adds nothing material |
| 2 | F1 scores D2 | 1235 city-days, 180 dates. Brier forecast 0.6868, market 0.5330, difference +0.1537 [+0.1341, +0.1740]; log score 1.3159 against 0.9559, difference +0.3599 [+0.3192, +0.4033] (lower is better). Joint regression: price 1.20 [+1.1119, +1.2965], forecast -0.08 [-0.1540, +0.0071]; walk-forward gain -0.00034 [-0.0010, +0.0003] per bracket. Reading: adds nothing material |
| 3 | F1 trade D1, margin 3c | 3896 trades, 183 days, won 37.0% at 39.9c; net -4.01c [-5.25, -2.74], stress -5.69c, halves -3.48 / -4.52 |
| 4 | F1 trade D1, margin 5c | 3115 trades, 183 days, won 36.6% at 39.5c; net -3.98c [-5.33, -2.57], stress -5.72c, halves -3.42 / -4.50 |
| 5 | F1 trade D1, margin 8c | 2276 trades, 183 days, won 36.6% at 39.4c; net -4.02c [-5.66, -2.31], stress -5.82c, halves -3.21 / -4.74 |
| 6 | F1 trade D2, margin 3c | 3466 trades, 180 days, won 33.3% at 35.5c; net -3.32c [-4.62, -2.01], stress -8.64c, halves -2.98 / -3.67 |
| 7 | F1 trade D2, margin 5c | 2956 trades, 180 days, won 32.6% at 35.2c; net -3.81c [-5.17, -2.42], stress -9.40c, halves -3.34 / -4.30 |
| 8 | F1 trade D2, margin 8c | 2324 trades, 180 days, won 31.2% at 34.6c; net -4.63c [-6.23, -2.99], stress -10.50c, halves -4.31 / -4.95 |
| 9 | F2 buy YES at D1, by price | 0-5c: -2.24 [-2.68, -1.72] n=1704; 5-10c: -2.93 [-4.05, -1.74] n=1180; 10-20c: -4.33 [-6.13, -2.43] n=1157; 20-40c: -2.73 [-4.43, -1.09] n=1791; 40-60c: +4.11 [+0.83, +7.28] n=921; 60-80c: +3.00 [-5.85, +11.28] n=107; 80-90c: +6.35 [-15.35, +17.77] n=10; 90-100c: +9.00 [+8.40, +9.30] n=3 |
| 10 | F2 buy NO at D1, by price | 10-20c: -4.58 [-17.80, +19.16] n=9; 20-40c: -7.46 [-16.87, +3.09] n=77; 40-60c: -10.24 [-13.68, -6.67] n=780; 60-80c: -1.44 [-3.09, +0.25] n=1736; 80-90c: +0.04 [-1.99, +2.00] n=1036; 90-100c: +0.50 [-0.14, +1.09] n=3235 |
| 11 | F2 buy YES at D2, by price | 0-5c: -2.18 [-2.64, -1.63] n=1234; 5-10c: -1.92 [-3.38, -0.35] n=761; 10-20c: -2.55 [-4.93, +0.01] n=752; 20-40c: -3.23 [-5.79, -0.61] n=1081; 40-60c: -2.80 [-5.21, -0.37] n=928; 60-80c: +1.22 [-3.29, +5.77] n=410; 80-90c: +2.25 [-10.84, +12.71] n=39; 90-100c: +0.61 [-7.21, +5.84] n=41 |
| 12 | F2 buy NO at D2, by price | 0-5c: -3.39 [-3.80, -3.01] n=9; 5-10c: -2.18 [-8.22, +9.90] n=18; 10-20c: -4.70 [-12.95, +6.36] n=38; 20-40c: -3.97 [-9.17, +1.33] n=315; 40-60c: -3.20 [-5.93, -0.44] n=903; 60-80c: -2.45 [-5.05, +0.15] n=1071; 80-90c: -0.35 [-3.16, +2.35] n=651; 90-100c: +0.04 [-0.73, +0.74] n=2241 |
| 13 | F2 buy YES at 21Z, by price | 0-5c: -2.58 [-3.21, -1.66] n=343; 5-10c: -3.83 [-5.82, -1.54] n=263; 10-20c: +0.50 [-4.63, +6.15] n=177; 20-40c: -8.94 [-14.33, -3.47] n=171; 40-60c: -3.48 [-9.09, +2.41] n=102; 60-80c: +5.87 [-0.91, +11.99] n=156; 80-90c: -2.69 [-10.64, +4.61] n=103; 90-100c: -0.74 [-2.91, +1.23] n=377 |
| 14 | F2 buy NO at 21Z, by price | 0-5c: -2.05 [-3.50, +0.13] n=144; 5-10c: -2.72 [-5.49, +0.52] n=176; 10-20c: -0.70 [-6.74, +5.89] n=135; 20-40c: -10.05 [-15.98, -3.77] n=162; 40-60c: -3.56 [-10.91, +3.55] n=98; 60-80c: +2.08 [-4.27, +8.09] n=160; 80-90c: -2.91 [-9.47, +3.22] n=129; 90-100c: +0.23 [-1.11, +1.43] n=688 |
| 15 | F3 six-way sums, every hour | 44177 event-hours; asks under $1 after fees 42, still there at the next hour's worst quotes 0; bids over $1 120, persisting 0; best +5.90c |
| 16 | F4 resting bids D1 (descriptive) | 3790 orders; filled: 3563 trades, 184 days, won 46.8% at 47.4c; net -0.55c [-0.76, -0.34], halves -0.37 / -0.81 |
| 17 | F4 resting bids D2 (descriptive) | 3880 orders; filled: 3767 trades, 184 days, won 48.5% at 48.9c; net -0.44c [-0.68, -0.23], halves -0.29 / -0.60 |
| 18 | Follow-up: same cell at other hours of the day before | 15Z: +4.21 [+0.89, +7.51] stress +1.21 n=668; 16Z: +4.41 [+1.23, +7.61] stress +1.57 n=778; 17Z: +2.94 [-0.27, +6.14] stress +0.61 n=809; 18Z: +3.70 [+0.51, +6.75] stress +1.37 n=891; 19Z: +4.11 [+0.83, +7.28] stress +1.86 n=921; 20Z: +3.65 [+0.45, +6.70] stress +1.11 n=945; 21Z: +2.58 [-0.56, +5.65] stress +0.36 n=943; 22Z: +2.81 [-0.36, +5.77] stress +0.03 n=960; 23Z: +2.37 [-0.45, +5.08] stress -0.39 n=1004 |
| 19 | Follow-up: same cell by city | NY: +3.00 [-4.55, +10.67] stress +0.26 n=129; CHI: +8.86 [-0.10, +17.97] stress +7.12 n=102; MIA: +2.99 [-4.10, +10.07] stress +0.77 n=161; AUS: +4.42 [-2.96, +11.82] stress +2.64 n=140; DEN: +6.37 [-3.21, +15.93] stress +4.56 n=104; LAX: +3.97 [-3.15, +11.00] stress +0.94 n=152; PHIL: +0.99 [-6.81, +8.84] stress -1.15 n=133 |
| 20 | Follow-up: same cell by month | 5: +7.70 [-0.64, +16.07] stress +5.17 n=118; 6: +0.26 [-8.63, +9.10] stress -2.17 n=144; 7: -0.23 [-7.84, +7.38] stress -2.78 n=156; 8: +3.72 [-4.04, +10.91] stress +1.38 n=171; 9: +4.36 [-3.05, +11.62] stress +2.63 n=170; 10: +9.27 [+2.56, +16.11] stress +7.21 n=162 |
| 21 | Follow-up: same cell by entry price | 40: +2.36 [-2.00, +6.65] stress -0.08 n=379; 45: +4.70 [-1.92, +11.48] stress +2.65 n=249; 50: +5.58 [-1.56, +12.88] stress +3.30 n=179; 55: +6.39 [-2.66, +14.70] stress +4.36 n=114 |
| 22 | Follow-up: same cell without its best date | 913 trades, 183 days, won 52.7% at 47.1c; net +3.83c [+0.66, +6.97], stress +1.58c, halves +2.18 / +5.23 |
| 23 | Follow-up: contracts traded in the next hour (no outcome) | quartiles [22, 62, 156], under 10 contracts in 11% of 921 cases |
