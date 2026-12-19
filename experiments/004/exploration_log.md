# Experiment 004 exploration log

Every look at EXPLORE labels (games dated 2015-10-27 to 2015-12-13: 346 usable games, 47 game days, 35228 decisions at defensive rebounds and turnovers, 33844 with a complete eight-possession label). No CONFIRM label, running score or final score was read.

A look is one context-adjusted slope: least squares of the label on the context columns plus one read, whole game days resampled 4,000 times. R1 slopes are per standard deviation of the feature; R2 and R3 are flagged minus unflagged. A look is **flagged** when its two-sided 95% interval excludes zero. For the eight-possession horizon the out-of-fold relative squared-error gain over the context ridge is also shown (train on earlier date folds, test on each of the three later folds).

**60 looks, 0 flagged. About 3 flags are expected from noise alone at this number of looks.** The label's standard deviation is 3.33 points; the context explains 1.1% of its variance in sample.

| # | Read | Variant | Horizon | Decisions | Slope | 95% interval | Slope / SD | Out-of-fold gain (folds) | Flag |
|---|---|---|---|---|---|---|---|---|---|
| 1 | R1 | 8 ft, 1.0 s, 10 poss. | 8 possessions | 31,779 | -0.021 | [-0.097, +0.052] | -0.54 | -0.014% [-0.045%, +0.018%] (-0.06%, +0.01%, +0.01%) |  |
| 2 | R1 | 8 ft, 1.0 s, 10 poss. | 2 | 32,831 | -0.004 | [-0.028, +0.018] | -0.36 |  |  |
| 3 | R1 | 8 ft, 1.0 s, 10 poss. | 4 | 32,500 | -0.001 | [-0.042, +0.039] | -0.03 |  |  |
| 4 | R1 | 8 ft, 1.0 s, 10 poss. | 16 | 30,376 | -0.026 | [-0.168, +0.111] | -0.36 |  |  |
| 5 | R1 | 8 ft, 1.0 s, 10 poss. | rest of quarter | 33,157 | -0.050 | [-0.246, +0.152] | -0.48 |  |  |
| 6 | R1 | 8 ft, 1.0 s, 5 poss. | 8 possessions | 31,770 | -0.049 | [-0.128, +0.026] | -1.27 | -0.021% [-0.079%, +0.034%] (-0.09%, +0.05%, -0.03%) |  |
| 7 | R1 | 8 ft, 1.0 s, 5 poss. | 2 | 32,822 | -0.013 | [-0.034, +0.007] | -1.25 |  |  |
| 8 | R1 | 8 ft, 1.0 s, 5 poss. | 4 | 32,491 | -0.023 | [-0.063, +0.014] | -1.20 |  |  |
| 9 | R1 | 8 ft, 1.0 s, 5 poss. | 16 | 30,367 | -0.042 | [-0.177, +0.081] | -0.63 |  |  |
| 10 | R1 | 8 ft, 1.0 s, 5 poss. | rest of quarter | 33,148 | -0.066 | [-0.230, +0.090] | -0.81 |  |  |
| 11 | R1 | 8 ft, 0.5 s, 10 poss. | 8 possessions | 31,779 | +0.023 | [-0.057, +0.100] | +0.58 | -0.049% [-0.152%, +0.044%] (-0.13%, -0.03%, +0.01%) |  |
| 12 | R1 | 8 ft, 0.5 s, 10 poss. | 2 | 32,831 | +0.009 | [-0.018, +0.034] | +0.68 |  |  |
| 13 | R1 | 8 ft, 0.5 s, 10 poss. | 4 | 32,500 | +0.022 | [-0.022, +0.065] | +1.01 |  |  |
| 14 | R1 | 8 ft, 0.5 s, 10 poss. | 16 | 30,376 | +0.059 | [-0.086, +0.194] | +0.82 |  |  |
| 15 | R1 | 8 ft, 0.5 s, 10 poss. | rest of quarter | 33,157 | +0.042 | [-0.172, +0.245] | +0.39 |  |  |
| 16 | R1 | 8 ft, 0.5 s, 5 poss. | 8 possessions | 31,770 | -0.001 | [-0.076, +0.069] | -0.04 | -0.059% [-0.118%, -0.003%] (-0.12%, -0.03%, -0.04%) |  |
| 17 | R1 | 8 ft, 0.5 s, 5 poss. | 2 | 32,822 | +0.000 | [-0.024, +0.023] | +0.03 |  |  |
| 18 | R1 | 8 ft, 0.5 s, 5 poss. | 4 | 32,491 | +0.004 | [-0.037, +0.043] | +0.18 |  |  |
| 19 | R1 | 8 ft, 0.5 s, 5 poss. | 16 | 30,367 | +0.035 | [-0.099, +0.159] | +0.54 |  |  |
| 20 | R1 | 8 ft, 0.5 s, 5 poss. | rest of quarter | 33,148 | +0.004 | [-0.173, +0.174] | +0.05 |  |  |
| 21 | R1 | 6 ft, 1.0 s, 10 poss. | 8 possessions | 31,779 | -0.016 | [-0.093, +0.055] | -0.43 | -0.009% [-0.037%, +0.022%] (-0.04%, +0.01%, -0.00%) |  |
| 22 | R1 | 6 ft, 1.0 s, 10 poss. | 2 | 32,831 | +0.001 | [-0.022, +0.023] | +0.11 |  |  |
| 23 | R1 | 6 ft, 1.0 s, 10 poss. | 4 | 32,500 | +0.003 | [-0.040, +0.043] | +0.14 |  |  |
| 24 | R1 | 6 ft, 1.0 s, 10 poss. | 16 | 30,376 | -0.016 | [-0.155, +0.117] | -0.23 |  |  |
| 25 | R1 | 6 ft, 1.0 s, 10 poss. | rest of quarter | 33,157 | -0.010 | [-0.200, +0.190] | -0.10 |  |  |
| 26 | R1 | 6 ft, 1.0 s, 5 poss. | 8 possessions | 31,770 | -0.049 | [-0.131, +0.027] | -1.22 | -0.006% [-0.068%, +0.055%] (-0.03%, +0.07%, -0.06%) |  |
| 27 | R1 | 6 ft, 1.0 s, 5 poss. | 2 | 32,822 | -0.010 | [-0.031, +0.010] | -0.93 |  |  |
| 28 | R1 | 6 ft, 1.0 s, 5 poss. | 4 | 32,491 | -0.023 | [-0.064, +0.017] | -1.11 |  |  |
| 29 | R1 | 6 ft, 1.0 s, 5 poss. | 16 | 30,367 | -0.037 | [-0.172, +0.083] | -0.57 |  |  |
| 30 | R1 | 6 ft, 1.0 s, 5 poss. | rest of quarter | 33,148 | -0.049 | [-0.210, +0.105] | -0.61 |  |  |
| 31 | R1 | 6 ft, 0.5 s, 10 poss. | 8 possessions | 31,779 | +0.030 | [-0.050, +0.104] | +0.75 | -0.027% [-0.123%, +0.060%] (-0.07%, -0.03%, +0.02%) |  |
| 32 | R1 | 6 ft, 0.5 s, 10 poss. | 2 | 32,831 | +0.011 | [-0.015, +0.035] | +0.88 |  |  |
| 33 | R1 | 6 ft, 0.5 s, 10 poss. | 4 | 32,500 | +0.025 | [-0.020, +0.067] | +1.11 |  |  |
| 34 | R1 | 6 ft, 0.5 s, 10 poss. | 16 | 30,376 | +0.083 | [-0.058, +0.216] | +1.17 |  |  |
| 35 | R1 | 6 ft, 0.5 s, 10 poss. | rest of quarter | 33,157 | +0.071 | [-0.136, +0.272] | +0.67 |  |  |
| 36 | R1 | 6 ft, 0.5 s, 5 poss. | 8 possessions | 31,770 | -0.002 | [-0.076, +0.069] | -0.06 | -0.049% [-0.093%, -0.004%] (-0.05%, -0.04%, -0.06%) |  |
| 37 | R1 | 6 ft, 0.5 s, 5 poss. | 2 | 32,822 | -0.001 | [-0.025, +0.021] | -0.13 |  |  |
| 38 | R1 | 6 ft, 0.5 s, 5 poss. | 4 | 32,491 | -0.002 | [-0.044, +0.037] | -0.08 |  |  |
| 39 | R1 | 6 ft, 0.5 s, 5 poss. | 16 | 30,367 | +0.046 | [-0.086, +0.171] | +0.71 |  |  |
| 40 | R1 | 6 ft, 0.5 s, 5 poss. | rest of quarter | 33,148 | +0.013 | [-0.159, +0.176] | +0.15 |  |  |
| 41 | R1 (outside the allowed variants) | 8 ft, 3.0 s, 10 poss. | 8 possessions | 31,779 | -0.035 | [-0.106, +0.035] | -0.98 | -0.035% [-0.091%, +0.016%] (-0.07%, +0.05%, -0.09%) |  |
| 42 | R1 (outside the allowed variants) | 8 ft, 3.0 s, 10 poss. | 2 | 32,831 | -0.006 | [-0.030, +0.016] | -0.55 |  |  |
| 43 | R1 (outside the allowed variants) | 8 ft, 3.0 s, 10 poss. | 4 | 32,500 | -0.007 | [-0.051, +0.034] | -0.35 |  |  |
| 44 | R1 (outside the allowed variants) | 8 ft, 3.0 s, 10 poss. | 16 | 30,376 | -0.053 | [-0.180, +0.077] | -0.81 |  |  |
| 45 | R1 (outside the allowed variants) | 8 ft, 3.0 s, 10 poss. | rest of quarter | 33,157 | +0.025 | [-0.165, +0.241] | +0.25 |  |  |
| 46 | R2 | top two handlers off the floor | 8 possessions | 25,343 | +0.078 | [-0.084, +0.252] | +0.89 | +0.047% [-0.063%, +0.163%] (+0.17%, -0.05%, +0.03%) |  |
| 47 | R2 | top two handlers off the floor | 2 | 26,129 | +0.024 | [-0.028, +0.081] | +0.85 |  |  |
| 48 | R2 | top two handlers off the floor | 4 | 25,877 | +0.051 | [-0.045, +0.157] | +1.00 |  |  |
| 49 | R2 | top two handlers off the floor | 16 | 24,285 | +0.121 | [-0.165, +0.412] | +0.82 |  |  |
| 50 | R2 | top two handlers off the floor | rest of quarter | 26,371 | +0.297 | [-0.119, +0.739] | +1.36 |  |  |
| 51 | R3 | 10 poss. | 8 possessions | 31,739 | +0.105 | [-0.090, +0.313] | +1.01 | -0.008% [-0.074%, +0.059%] (+0.03%, +0.06%, -0.11%) |  |
| 52 | R3 | 10 poss. | 2 | 32,791 | +0.034 | [-0.022, +0.092] | +1.14 |  |  |
| 53 | R3 | 10 poss. | 4 | 32,460 | +0.062 | [-0.037, +0.169] | +1.17 |  |  |
| 54 | R3 | 10 poss. | 16 | 30,336 | +0.136 | [-0.196, +0.500] | +0.76 |  |  |
| 55 | R3 | 10 poss. | rest of quarter | 33,117 | +0.025 | [-0.439, +0.535] | +0.10 |  |  |
| 56 | R3 | 5 poss. | 8 possessions | 27,943 | -0.092 | [-0.303, +0.127] | -0.82 | +0.006% [-0.038%, +0.048%] (+0.01%, -0.00%, +0.01%) |  |
| 57 | R3 | 5 poss. | 2 | 28,827 | +0.016 | [-0.052, +0.085] | +0.45 |  |  |
| 58 | R3 | 5 poss. | 4 | 28,548 | +0.017 | [-0.095, +0.133] | +0.29 |  |  |
| 59 | R3 | 5 poss. | 16 | 26,746 | -0.151 | [-0.471, +0.198] | -0.88 |  |  |
| 60 | R3 | 5 poss. | rest of quarter | 29,096 | -0.107 | [-0.562, +0.377] | -0.45 |  |  |

## What the looks say

- **R1 (weak-side corner conceded).** Eight allowed variants at five horizons: every slope is between -0.07 and +0.08 points with standard deviations of 0.04 at eight possessions. No variant has a positive out-of-fold gain. The stricter look outside the allowed set (corner open for 3 s or more) is no different (-0.035). The feature is close to noise as a team trait: a defence's share in one game does not predict its share in the next (correlation 0.00), and inside a game the event is only a little more likely after a possession that had it (61%) than after one that did not (55%).
- **R2 (no creator on the floor).** The sign is the hypothesised one at every horizon (+0.08 points per eight possessions against the team without its two main handlers, +0.30 over the rest of the quarter) and no interval excludes zero. Out-of-fold gain +0.05% with one fold of three negative.
- **R3 (better looks while behind).** With a ten-possession window the flagged trailing team is +0.10 over the next eight possessions (interval -0.09 to +0.31); with a five-possession window the sign flips (-0.09). No out-of-fold gain.

## Persistence of each state (descriptive, no outcome)

How long a state stays on once it switches on, counted in game possessions (both teams) and game seconds; runs cut off by the end of the game are left out. For R1 the state is "the home defence's share is in the top fifth".

| State | Share of possessions on | Runs | Median length | Median seconds | Gone within 2 possessions | Still on after 2 / 4 / 8 / 16 possessions |
|---|---|---|---|---|---|---|
| R1, 8 ft, 1.0 s, 10 poss. (brief default) | 19% | 1010 | 6 possessions | 92 s | 28% | 84% / 74% / 60% / 42% |
| R1, 6 ft, 0.5 s, 10 poss. (frozen) | 18% | 940 | 8 possessions | 110 s | 21% | 85% / 74% / 58% / 38% |
| R2, home team | 11% | 414 | 12 possessions | 196 s | 10% | 92% / 83% / 68% / 43% |
| R2, away team | 12% | 405 | 14 possessions | 217 s | 8% | 92% / 85% / 70% / 47% |
| R3, 10 poss. (frozen), home team | 5% | 632 | 2 possessions | 31 s | 54% | 75% / 64% / 51% / 32% |
| R3, 5 poss., home team | 5% | 807 | 2 possessions | 32 s | 54% | 67% / 52% / 35% / 21% |

R1 and R2 last long enough for a delayed detector or a television viewer to act on (a median of one and a half to three and a half minutes of game time). R3 does not: half of its flags are gone within two possessions, because a single basket takes the team out of "trailing by five" or moves the ten-possession shot mix across the cut.

## Choice of frozen variants (rule written in the protocol before these labels were read)

Largest eight-possession slope in the hypothesised direction relative to its bootstrap standard deviation; the brief's default if none is positive.

- R1: 6 ft, 0.5 s, 10 possessions (+0.030, 0.75 standard deviations). The brief's default (8 ft, 1.0 s, 10) was -0.021.
- R2: one definition (+0.078, 0.89).
- R3: 10 possessions (+0.105, 1.01).

These are the best of 8, 1 and 2 variants on data that showed nothing, so each chosen number is biased upward. None would pass the confirm hurdles on EXPLORE itself.

## Looks not in the table

- Code rehearsal: the confirm evaluator was run once with the frozen variants on EXPLORE alone (trained on games to 2015-12-01, tested on 2015-12-02 to 12-13; 87 games) to prove it runs end to end. Three looks, none flagged, nothing selected from them: R1 +0.036, R2 +0.118, R3 -0.181.
- Label-free looks (prevalence, game-to-game stability, 90 rendered frames, shot-distance agreement, the team lists of top two handlers) are in the protocol. They read no outcome. The expected-points table reads shot results of games before 2015-11-20 only.
- Running total: 63 looks, 0 flagged, about 3 expected from noise.
