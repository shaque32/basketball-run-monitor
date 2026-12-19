# Experiment 004 summary: the three reads as court states on 2015-16 player tracking

## Scorecard block

| | |
|---|---|
| Question | Do the three reads, measured from optical tracking, forecast the home-minus-away margin of the next eight possessions beyond ordinary context? No market data |
| Data | 2015-16 SportVU logs and play-by-play, community copies used offline (open item for the owner). 631 games with tracking, 630 usable under the rule applied (441 under the strict reading of the brief; see below) |
| Explore | 2015-10-27 to 2015-12-13: 346 games, 47 game days, 35,228 decisions. 63 looks, 0 flagged, about 3 expected from noise |
| Confirm | 2015-12-14 to 2016-01-23: 284 games, 38 game days, 27,913 decisions (26,828 with a label). One run, config hash `1b01be7bad2f3e4a` |
| Hurdle | Supported = slope at least 0.10 points per eight possessions in the hypothesised direction, lower bound (level 0.99167) above zero, squared-error gain at least 0.2%. Unsupported = slope at or below zero, or upper bound below 0.10 |

| Read | State measured | Confirm result | Flagged | Verdict |
|---|---|---|---|---|
| R1 defence concedes the weak-side corner | Share of the opponent's last 10 half-court possessions with a man in the weak-side corner for 0.5 s or more and no defender within 6 ft | -0.003 per SD, bounds [-0.098, +0.090]; gain -0.005% | continuous; 25,131 decisions | **Unsupported** |
| R2 no creator on the floor | Neither of the team's two main ball handlers (from earlier games) on the floor | +0.231, bounds [+0.064, +0.418]; gain +0.098% [+0.014%, +0.181%] | 12,986 team flags; one-sided at 8,746 of 26,176 decisions, 260 games | **Inconclusive**: the slope clears the hurdle and its bound, the forecast gain is half the 0.2% required |
| R3 better looks while behind | Trailing by 5+ with expected points per shot (zone by nearest defender) well above the opponent's over 10 half-court possessions | +0.142, bounds [-0.123, +0.394]; gain +0.018% | 2,949 of 25,110 decisions, 243 games | **Inconclusive** |

## What was built and checked

- Tracking for 631 games was reduced to de-duplicated 25 Hz frames, joined to play-by-play by game clock, and cut
  into possessions with the project's own reducer; points reconcile with the final score in every game.
- Geometry check on 30 rendered frames per state: R1 30 of 30 meet the definition; R2 30 of 30 handler frames
  correct; R3 tracked shot distance within 3 ft of the logged distance for 85% of 50,483 attempts.
- Prevalence on explore: the R1 event occurs in 59% of half-court possessions at 8 ft and 1.0 s (70% at the frozen
  6 ft and 0.5 s). R2 is on for 15% of team-decisions (23% in confirm). R3 is on at about 11% of decisions.
- Stability: a defence's R1 share in one game says nothing about its next game (correlation 0.00). R2 is stable
  (0.57). The R3 looks difference is weakly stable (0.22).
- Persistence once on (explore): R1 top-fifth state median 8 possessions, about 110 s; R2 median 13 possessions,
  about 200 s, 9% gone within two possessions; R3 median 2 possessions, about 31 s, 54% gone within two.

## Departure from the brief

The brief's gate was "drop a game if more than 10% of possessions fail alignment; at least 500 usable games".
The published logs have holes: in the median game 4% of possessions have no frames. Counting holes as failures
leaves 441 games. The rule was applied to true misalignment (frames that contradict the log), holes were treated
as unobserved possessions, and 630 games were used. This was decided and committed before any label was read. On
the 186 strict confirm games the results are the same in sign and size (R1 +0.017, R2 +0.250, R3 +0.041).

## Reading the result

- **R1 is the read that needs a camera, and it shows nothing even with perfect sight.** Eight allowed
  thresholds, a stricter three-second version and five horizons on explore, then the frozen test on confirm: every
  eight-possession estimate is within 0.05 points of zero, and the confirm interval rules out the 0.10 hurdle. The rendered frames
  explain why: a weak-side defender standing 10 to 15 ft off the corner is ordinary help defence and happens in
  most possessions. What was tested is where players stand. Whether the offence finds that man and what shot
  follows is inside R3's shot table, not R1.
- **R2 is the only read with evidence, and it does not need a camera.** Teams without their two main ball
  handlers lose about 0.23 points per eight possessions more than context predicts (two-sided 95% interval +0.09
  to +0.38), and the gap widens over 16 possessions and over the rest of the quarter. It adds 0.1% to forecast
  accuracy, half the pre-set hurdle, and on explore the same estimate was +0.08 and not distinguishable from zero,
  so the rule's word is "inconclusive". Line-ups come from substitution events in any play-by-play feed, so this
  read can be tested on many full seasons without tracking or video. Competing explanation not removed here: the
  two main handlers are usually a team's best players, so this may be "stars sitting" in general, not creation.
- **R3 is positive in both blocks (+0.11, +0.14) and far from settled.** Its standard error is about 0.11, the
  state is short-lived (half of flags gone within two or three possessions), and public tracking of this kind ends
  in January 2016, so it cannot be settled with more of the same data.

## Era transfer

In these 630 games 28% of field-goal attempts were threes (22% of them from the corners). The league now takes
about 42% of its attempts from three (figure from memory of recent seasons, not from this data). More shooters
stand in the corners and defences switch more and help less from the weak side, so the R1 state is probably rarer
and its base rate has moved; the R3 shot table (values by zone and defender distance) was fitted on 2015 shot
making and would need refitting; R2 depends only on who is on the floor and should carry over best, although
ball-handling is now spread across more players than a team's two guards. A null on 2015-16 positions does not
prove a null today, but nothing in the direction of the change suggests the corner read has become easier to
profit from: the open corner is now a designed, priced-in part of every offence.

## What this means for a vision detector

Do not build one now. The read a detector would be for (R1) is unsupported at the ceiling. The read with a signal
(R2) is available from substitutions without any vision. R3 would need the hardest detector of the three (shooter
and nearest defender at release, from a moving broadcast camera) for an effect that the best possible sensor could
not separate from zero in 284 games. The cheaper next step is R2 on many seasons of play-by-play line-ups, with a
control for player quality, and then the question the earlier experiments asked: whether the market already
prices a star guard's rest minutes.
