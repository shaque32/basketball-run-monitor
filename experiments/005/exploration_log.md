# Experiment 005 exploration log

Every look at EXPLORE labels (13 regular seasons: 2006-2015 and 2017-2019; 14,420 usable games, 2,078 game days, 1,295,628 decisions at defensive rebounds and turnovers outside garbage time, 1,252,314 with a complete eight-possession label, label SD 3.29 points). No CONFIRM-season point, score or label was read. Q's explore SD is 4.939 rating points (frozen).

A look is one context-adjusted least-squares coefficient (points per eight possessions for a one-team flag, coded away minus home), with whole game days resampled (4,000 times pooled, 1,000 per season). A look is **flagged** when its two-sided 95% interval excludes zero. For the pooled eight-possession looks with Q the leave-one-season-out out-of-fold relative squared-error gain of ridge(context + Q + flag) over ridge(context + Q) is shown.

**100 looks, 45 flagged; about 5 flags are expected from noise alone.** With 1.25 million decisions most of the flags are real, small effects, not noise: every flag, the placebo included, is positive.

| # | Kind | Flag | Horizon | Controls | Decisions | Slope | 95% interval | Out-of-fold gain [95%] | Flag |
|---|---|---|---|---|---|---|---|---|---|
| 1 | Q alone | Q (per SD) | y8 | context | 1,252,247 | +0.096 | [+0.085, +0.108] |  | yes |
| 2 | flag | S stars off | y8 | context | 1,169,986 | +0.124 | [+0.100, +0.149] |  | yes |
| 3 | flag | S stars off | y8 | context+Q | 1,169,986 | +0.106 | [+0.081, +0.131] | +0.023% [+0.012%, +0.034%] | yes |
| 4 | flag | S stars off | y16 | context+Q | 1,126,187 | +0.159 | [+0.115, +0.202] |  | yes |
| 5 | flag by season | S stars off | y8 | context+Q, season 2006 | 62,190 | +0.181 | [+0.059, +0.301] |  | yes |
| 6 | flag by season | S stars off | y8 | context+Q, season 2007 | 89,605 | +0.203 | [+0.107, +0.302] |  | yes |
| 7 | flag by season | S stars off | y8 | context+Q, season 2008 | 91,048 | +0.144 | [+0.062, +0.234] |  | yes |
| 8 | flag by season | S stars off | y8 | context+Q, season 2009 | 93,798 | +0.142 | [+0.049, +0.231] |  | yes |
| 9 | flag by season | S stars off | y8 | context+Q, season 2010 | 94,640 | +0.109 | [+0.021, +0.198] |  | yes |
| 10 | flag by season | S stars off | y8 | context+Q, season 2011 | 93,992 | +0.159 | [+0.087, +0.231] |  | yes |
| 11 | flag by season | S stars off | y8 | context+Q, season 2012 | 74,768 | +0.091 | [-0.005, +0.184] |  |  |
| 12 | flag by season | S stars off | y8 | context+Q, season 2013 | 63,580 | +0.040 | [-0.065, +0.145] |  |  |
| 13 | flag by season | S stars off | y8 | context+Q, season 2014 | 100,566 | +0.079 | [-0.011, +0.172] |  |  |
| 14 | flag by season | S stars off | y8 | context+Q, season 2015 | 99,996 | +0.064 | [-0.009, +0.139] |  |  |
| 15 | flag by season | S stars off | y8 | context+Q, season 2017 | 101,592 | +0.033 | [-0.050, +0.117] |  |  |
| 16 | flag by season | S stars off | y8 | context+Q, season 2018 | 101,181 | -0.002 | [-0.086, +0.082] |  |  |
| 17 | flag by season | S stars off | y8 | context+Q, season 2019 | 103,030 | +0.065 | [-0.019, +0.145] |  |  |
| 18 | flag | C creators off | y8 | context | 1,169,986 | +0.092 | [+0.069, +0.114] |  | yes |
| 19 | flag | C creators off | y8 | context+Q | 1,169,986 | +0.072 | [+0.049, +0.095] | +0.012% [+0.004%, +0.020%] | yes |
| 20 | flag | C creators off | y16 | context+Q | 1,126,187 | +0.113 | [+0.071, +0.155] |  | yes |
| 21 | flag by season | C creators off | y8 | context+Q, season 2006 | 62,190 | +0.058 | [-0.039, +0.155] |  |  |
| 22 | flag by season | C creators off | y8 | context+Q, season 2007 | 89,605 | +0.061 | [-0.011, +0.133] |  |  |
| 23 | flag by season | C creators off | y8 | context+Q, season 2008 | 91,048 | +0.027 | [-0.041, +0.106] |  |  |
| 24 | flag by season | C creators off | y8 | context+Q, season 2009 | 93,798 | +0.038 | [-0.053, +0.126] |  |  |
| 25 | flag by season | C creators off | y8 | context+Q, season 2010 | 94,640 | +0.046 | [-0.037, +0.128] |  |  |
| 26 | flag by season | C creators off | y8 | context+Q, season 2011 | 93,992 | +0.032 | [-0.039, +0.102] |  |  |
| 27 | flag by season | C creators off | y8 | context+Q, season 2012 | 74,768 | +0.088 | [-0.010, +0.185] |  |  |
| 28 | flag by season | C creators off | y8 | context+Q, season 2013 | 63,580 | -0.002 | [-0.113, +0.101] |  |  |
| 29 | flag by season | C creators off | y8 | context+Q, season 2014 | 100,566 | +0.134 | [+0.048, +0.220] |  | yes |
| 30 | flag by season | C creators off | y8 | context+Q, season 2015 | 99,996 | +0.159 | [+0.081, +0.227] |  | yes |
| 31 | flag by season | C creators off | y8 | context+Q, season 2017 | 101,592 | +0.056 | [-0.026, +0.144] |  |  |
| 32 | flag by season | C creators off | y8 | context+Q, season 2018 | 101,181 | +0.017 | [-0.053, +0.083] |  |  |
| 33 | flag by season | C creators off | y8 | context+Q, season 2019 | 103,030 | +0.052 | [-0.021, +0.123] |  |  |
| 34 | flag | C-pure | y8 | context | 1,169,986 | +0.050 | [+0.023, +0.077] |  | yes |
| 35 | flag | C-pure | y8 | context+Q | 1,169,986 | +0.039 | [+0.013, +0.067] | +0.002% [-0.001%, +0.005%] | yes |
| 36 | flag | C-pure | y16 | context+Q | 1,126,187 | +0.062 | [+0.011, +0.112] |  | yes |
| 37 | flag by season | C-pure | y8 | context+Q, season 2006 | 62,190 | +0.029 | [-0.106, +0.162] |  |  |
| 38 | flag by season | C-pure | y8 | context+Q, season 2007 | 89,605 | +0.020 | [-0.052, +0.102] |  |  |
| 39 | flag by season | C-pure | y8 | context+Q, season 2008 | 91,048 | -0.012 | [-0.092, +0.078] |  |  |
| 40 | flag by season | C-pure | y8 | context+Q, season 2009 | 93,798 | -0.041 | [-0.150, +0.068] |  |  |
| 41 | flag by season | C-pure | y8 | context+Q, season 2010 | 94,640 | +0.022 | [-0.081, +0.120] |  |  |
| 42 | flag by season | C-pure | y8 | context+Q, season 2011 | 93,992 | +0.005 | [-0.069, +0.084] |  |  |
| 43 | flag by season | C-pure | y8 | context+Q, season 2012 | 74,768 | +0.046 | [-0.077, +0.167] |  |  |
| 44 | flag by season | C-pure | y8 | context+Q, season 2013 | 63,580 | -0.013 | [-0.166, +0.149] |  |  |
| 45 | flag by season | C-pure | y8 | context+Q, season 2014 | 100,566 | +0.071 | [-0.028, +0.164] |  |  |
| 46 | flag by season | C-pure | y8 | context+Q, season 2015 | 99,996 | +0.120 | [+0.014, +0.226] |  | yes |
| 47 | flag by season | C-pure | y8 | context+Q, season 2017 | 101,592 | +0.051 | [-0.044, +0.144] |  |  |
| 48 | flag by season | C-pure | y8 | context+Q, season 2018 | 101,181 | +0.051 | [-0.031, +0.134] |  |  |
| 49 | flag by season | C-pure | y8 | context+Q, season 2019 | 103,030 | +0.034 | [-0.059, +0.119] |  |  |
| 50 | flag | Both | y8 | context | 1,169,986 | +0.119 | [+0.086, +0.152] |  | yes |
| 51 | flag | Both | y8 | context+Q | 1,169,986 | +0.094 | [+0.061, +0.127] | +0.010% [+0.003%, +0.017%] | yes |
| 52 | flag | Both | y16 | context+Q | 1,126,187 | +0.145 | [+0.088, +0.204] |  | yes |
| 53 | flag by season | Both | y8 | context+Q, season 2006 | 62,190 | +0.092 | [-0.063, +0.236] |  |  |
| 54 | flag by season | Both | y8 | context+Q, season 2007 | 89,605 | +0.106 | [-0.016, +0.230] |  |  |
| 55 | flag by season | Both | y8 | context+Q, season 2008 | 91,048 | +0.085 | [-0.039, +0.217] |  |  |
| 56 | flag by season | Both | y8 | context+Q, season 2009 | 93,798 | +0.140 | [+0.040, +0.242] |  | yes |
| 57 | flag by season | Both | y8 | context+Q, season 2010 | 94,640 | +0.080 | [-0.044, +0.208] |  |  |
| 58 | flag by season | Both | y8 | context+Q, season 2011 | 93,992 | +0.058 | [-0.048, +0.154] |  |  |
| 59 | flag by season | Both | y8 | context+Q, season 2012 | 74,768 | +0.109 | [-0.000, +0.221] |  |  |
| 60 | flag by season | Both | y8 | context+Q, season 2013 | 63,580 | +0.008 | [-0.121, +0.139] |  |  |
| 61 | flag by season | Both | y8 | context+Q, season 2014 | 100,566 | +0.179 | [+0.052, +0.302] |  | yes |
| 62 | flag by season | Both | y8 | context+Q, season 2015 | 99,996 | +0.139 | [+0.050, +0.234] |  | yes |
| 63 | flag by season | Both | y8 | context+Q, season 2017 | 101,592 | +0.041 | [-0.052, +0.149] |  |  |
| 64 | flag by season | Both | y8 | context+Q, season 2018 | 101,181 | -0.050 | [-0.161, +0.060] |  |  |
| 65 | flag by season | Both | y8 | context+Q, season 2019 | 103,030 | +0.056 | [-0.042, +0.154] |  |  |
| 66 | flag | S-only | y8 | context | 1,169,986 | +0.080 | [+0.051, +0.109] |  | yes |
| 67 | flag | S-only | y8 | context+Q | 1,169,986 | +0.074 | [+0.045, +0.103] | +0.007% [+0.000%, +0.013%] | yes |
| 68 | flag | S-only | y16 | context+Q | 1,126,187 | +0.108 | [+0.056, +0.157] |  | yes |
| 69 | flag by season | S-only | y8 | context+Q, season 2006 | 62,190 | +0.205 | [+0.062, +0.352] |  | yes |
| 70 | flag by season | S-only | y8 | context+Q, season 2007 | 89,605 | +0.227 | [+0.117, +0.336] |  | yes |
| 71 | flag by season | S-only | y8 | context+Q, season 2008 | 91,048 | +0.150 | [+0.042, +0.254] |  | yes |
| 72 | flag by season | S-only | y8 | context+Q, season 2009 | 93,798 | +0.107 | [+0.010, +0.207] |  | yes |
| 73 | flag by season | S-only | y8 | context+Q, season 2010 | 94,640 | +0.099 | [-0.008, +0.207] |  |  |
| 74 | flag by season | S-only | y8 | context+Q, season 2011 | 93,992 | +0.179 | [+0.086, +0.269] |  | yes |
| 75 | flag by season | S-only | y8 | context+Q, season 2012 | 74,768 | +0.038 | [-0.068, +0.147] |  |  |
| 76 | flag by season | S-only | y8 | context+Q, season 2013 | 63,580 | +0.053 | [-0.071, +0.182] |  |  |
| 77 | flag by season | S-only | y8 | context+Q, season 2014 | 100,566 | -0.031 | [-0.123, +0.064] |  |  |
| 78 | flag by season | S-only | y8 | context+Q, season 2015 | 99,996 | -0.036 | [-0.118, +0.056] |  |  |
| 79 | flag by season | S-only | y8 | context+Q, season 2017 | 101,592 | +0.009 | [-0.090, +0.114] |  |  |
| 80 | flag by season | S-only | y8 | context+Q, season 2018 | 101,181 | +0.038 | [-0.053, +0.134] |  |  |
| 81 | flag by season | S-only | y8 | context+Q, season 2019 | 103,030 | +0.042 | [-0.056, +0.133] |  |  |
| 82 | flag | Placebo | y8 | context | 1,169,986 | +0.089 | [+0.065, +0.111] |  | yes |
| 83 | flag | Placebo | y8 | context+Q | 1,169,986 | +0.072 | [+0.048, +0.095] | +0.012% [+0.004%, +0.020%] | yes |
| 84 | flag | Placebo | y16 | context+Q | 1,126,187 | +0.130 | [+0.089, +0.169] |  | yes |
| 85 | flag by season | Placebo | y8 | context+Q, season 2006 | 62,190 | +0.121 | [+0.023, +0.214] |  | yes |
| 86 | flag by season | Placebo | y8 | context+Q, season 2007 | 89,605 | +0.105 | [+0.013, +0.195] |  | yes |
| 87 | flag by season | Placebo | y8 | context+Q, season 2008 | 91,048 | +0.088 | [+0.003, +0.180] |  | yes |
| 88 | flag by season | Placebo | y8 | context+Q, season 2009 | 93,798 | +0.125 | [+0.050, +0.208] |  | yes |
| 89 | flag by season | Placebo | y8 | context+Q, season 2010 | 94,640 | +0.035 | [-0.038, +0.113] |  |  |
| 90 | flag by season | Placebo | y8 | context+Q, season 2011 | 93,992 | +0.085 | [+0.011, +0.159] |  | yes |
| 91 | flag by season | Placebo | y8 | context+Q, season 2012 | 74,768 | +0.088 | [+0.006, +0.173] |  | yes |
| 92 | flag by season | Placebo | y8 | context+Q, season 2013 | 63,580 | +0.047 | [-0.055, +0.148] |  |  |
| 93 | flag by season | Placebo | y8 | context+Q, season 2014 | 100,566 | +0.064 | [-0.023, +0.156] |  |  |
| 94 | flag by season | Placebo | y8 | context+Q, season 2015 | 99,996 | +0.030 | [-0.050, +0.112] |  |  |
| 95 | flag by season | Placebo | y8 | context+Q, season 2017 | 101,592 | +0.040 | [-0.037, +0.117] |  |  |
| 96 | flag by season | Placebo | y8 | context+Q, season 2018 | 101,181 | +0.010 | [-0.073, +0.093] |  |  |
| 97 | flag by season | Placebo | y8 | context+Q, season 2019 | 103,030 | +0.031 | [-0.043, +0.107] |  |  |
| 98 | decomposition (joint) | C-pure | y8 | context+Q+C_pure+Both+S_only | 1,169,986 | +0.070 | [+0.042, +0.098] |  | yes |
| 99 | decomposition (joint) | Both | y8 | context+Q+C_pure+Both+S_only | 1,169,986 | +0.132 | [+0.098, +0.167] |  | yes |
| 100 | decomposition (joint) | S-only | y8 | context+Q+C_pure+Both+S_only | 1,169,986 | +0.111 | [+0.080, +0.140] |  | yes |

## Summary by flag (pooled, eight possessions)

| Flag | One team flagged (share of decisions) | Slope, context only | Slope with Q [95%] | 16 possessions with Q | Seasons with positive slope | Out-of-fold gain with Q [95%] |
|---|---|---|---|---|---|---|
| S stars off | 20.9% | +0.124 | +0.106 [+0.081, +0.131] | +0.159 | 12 of 13 | +0.023% [+0.012%, +0.034%] |
| C creators off | 24.6% | +0.092 | +0.072 [+0.049, +0.095] | +0.113 | 12 of 13 | +0.012% [+0.004%, +0.020%] |
| C-pure | 16.1% | +0.050 | +0.039 [+0.013, +0.067] | +0.062 | 10 of 13 | +0.002% [-0.001%, +0.005%] |
| Both | 12.0% | +0.119 | +0.094 [+0.061, +0.127] | +0.145 | 12 of 13 | +0.010% [+0.003%, +0.017%] |
| S-only | 14.6% | +0.080 | +0.074 [+0.045, +0.103] | +0.108 | 11 of 13 | +0.007% [+0.000%, +0.013%] |
| Placebo | 23.7% | +0.089 | +0.072 [+0.048, +0.095] | +0.130 | 13 of 13 | +0.012% [+0.004%, +0.020%] |

Slope with Q by season (eight possessions):

| Flag | 2006 | 2007 | 2008 | 2009 | 2010 | 2011 | 2012 | 2013 | 2014 | 2015 | 2017 | 2018 | 2019 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S stars off | +0.18 | +0.20 | +0.14 | +0.14 | +0.11 | +0.16 | +0.09 | +0.04 | +0.08 | +0.06 | +0.03 | -0.00 | +0.07 |
| C creators off | +0.06 | +0.06 | +0.03 | +0.04 | +0.05 | +0.03 | +0.09 | -0.00 | +0.13 | +0.16 | +0.06 | +0.02 | +0.05 |
| C-pure | +0.03 | +0.02 | -0.01 | -0.04 | +0.02 | +0.01 | +0.05 | -0.01 | +0.07 | +0.12 | +0.05 | +0.05 | +0.03 |
| Both | +0.09 | +0.11 | +0.09 | +0.14 | +0.08 | +0.06 | +0.11 | +0.01 | +0.18 | +0.14 | +0.04 | -0.05 | +0.06 |
| S-only | +0.20 | +0.23 | +0.15 | +0.11 | +0.10 | +0.18 | +0.04 | +0.05 | -0.03 | -0.04 | +0.01 | +0.04 | +0.04 |
| Placebo | +0.12 | +0.11 | +0.09 | +0.13 | +0.04 | +0.09 | +0.09 | +0.05 | +0.06 | +0.03 | +0.04 | +0.01 | +0.03 |

Decomposition (joint model with Q): C-pure +0.070 [+0.042, +0.098], Both +0.132 [+0.098, +0.167], S-only +0.111 [+0.080, +0.140]. By the word rule this would read "creator" on explore (C-pure's lower bound is above zero), but S-only is as large: on explore both a creator-specific and a star-generic part are present.

Q alone: +0.096 per SD.

## Selection (rule stated in stage 1)

Eligible (pooled slope with Q positive, positive in at least 11 of 13 seasons): S stars off, C creators off, Both, S-only. C-pure (10 of 13) is not eligible. Largest out-of-fold gain among the eligible: **S stars off** (+0.023%). Carried flag: **S, stars off** (neither of the team's top two by minutes per game on the floor).

## Persistence of the home team's flag (all possessions, label-free)

| Season | S: runs | median possessions | median seconds (nan: a run with a missing clock; fixed for the confirm run) | gone within 2 |
|---|---|---|---|---|
| 2006 | 856 | 12 | nan | 8% |
| 2007 | 1,330 | 12 | 194 | 7% |
| 2008 | 1,277 | 12 | 199 | 8% |
| 2009 | 1,331 | 14 | 217 | 5% |
| 2010 | 1,422 | 13 | nan | 6% |
| 2011 | 1,554 | 14 | nan | 6% |
| 2012 | 1,300 | 16 | nan | 4% |
| 2013 | 996 | 16 | nan | 6% |
| 2014 | 1,704 | 16 | 257 | 5% |
| 2015 | 1,804 | 17 | 274 | 4% |
| 2017 | 1,755 | 17 | 262 | 4% |
| 2018 | 1,760 | 18 | 267 | 3% |
| 2019 | 1,903 | 17 | nan | 3% |

## Part 2: market looks (season 2027, games 2026-10-20 to 2026-11-30; descriptive)

371 eligible S stints (215 team-games, 167 games, 31 days). Each look is a mean with whole game days resampled
(4,000 times); flagged when the two-sided 95% interval excludes zero. Constructed quantities (Part 1 expected loss,
D, cents per point) are not looks. The market study was run twice on the same block: the second run added look 6
(no other number changed). **15 looks, 0 flagged; about 0.75 expected from noise.**

| # | Look | Stints | Mean | 95% interval | Flag |
|---|---|---|---|---|---|
| 1 | stint team's points minus opponent's during the stint | 371 | -0.14 | [-0.57, +0.25] | |
| 2 | the same minus the frozen 003 forecast scaled to the stint | 371 | -0.14 | [-0.56, +0.24] | |
| 3 | eight-possession residual against the 003 forecast at decisions inside stints | 300 | -0.21 | [-0.51, +0.11] | |
| 4 | mid change onset+5 s to stint end, signed to the stint team (cents) | 371 | -0.01 | [-0.88, +0.82] | |
| 5 | mid change onset+5 s to onset+600 s | 370 | -0.53 | [-1.87, +0.86] | |
| 6 | look 4 minus cents-per-point x the stint's points | 371 | +0.19 | [-0.24, +0.56] | |
| 7 | look 2 in cents (observed point loss x cents per point, "D observed") | 371 | -0.17 | [-1.12, +0.70] | |
| 8 | mid change 60 s before to 60 s after onset | 371 | +0.06 | [-0.59, +0.80] | |
| 9 | mid change onset+60 s to onset+600 s | 370 | -0.47 | [-1.71, +0.73] | |
| 10 | look 4, surprise above the median (0.70) | 162 | -0.14 | [-1.46, +1.13] | |
| 11 | look 4, surprise at or below the median | 179 | +0.02 | [-1.41, +1.54] | |
| 12 | look 2, surprise above the median | 162 | -0.27 | [-0.87, +0.27] | |
| 13 | look 2, surprise at or below the median | 179 | -0.03 | [-0.65, +0.64] | |
| 14 | look 4, foul-trouble exits | 23 | -0.11 | [-2.73, +2.20] | |
| 15 | look 2, foul-trouble exits | 23 | -0.28 | [-1.91, +1.23] | |
