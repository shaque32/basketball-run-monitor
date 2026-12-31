# Experiment 009 in plain words

**Question.** When an NBA game starts fast or slow, does Kalshi's price for the total points move too far, or not far enough?

**Answer.** We found no sign of either that could pay for trading. Kalshi moves its expected total by almost exactly one point for each surprise point on
the board, which is close to what 10 past seasons say is right. Trading our model against the price made money in none of six versions. The exact rule for "closed"
was missed in one cell out of six, so the verdict is **"untestable this season"**. Nothing was frozen and no later game was opened. All figures are
paper scenarios on past one-minute quotes with no size, not live results.

## Can the data answer it? (checked first)

- 243 games with quotes; 241 usable (2 have short play-by-play); 238 with an expected total before the tip, on 55 game days, 20 October to 18 December.
- Our download has only 9 strikes a game, about 8 points either side of the middle. The expected total had moved outside them in **38% of games by the end of Q1, 48% at
  half-time, 59% at the end of Q3 and 63% with 6:00 left**. Our limit was 25%, so all four checkpoints failed. The lost games are the fast and
  slow starts themselves (average surprise 11 to 17 points, against 4 to 5 in the games that stayed inside).
- Final scores are noisy: around the best forecast they still spread by 16 points at the end of Q1, 14 at half-time and 9 with 6:00 left. A bet held to the end needs an edge of
  about **12c to 16c** to show in this sample, 20c to 27c on 19 to 30 December, and at least 8c with every game up to 15 February. Buying costs about 2c to 2.6c. **Results of bets
  cannot settle this.** Price moves can: they show an average move of about 1c to 2c.

## The model

Points still to come from time left, points so far, margin and the teams' earlier totals. Fitted on 11,205 games (2015 to 2024), checked once on 2,457 games (2025 and 2026). On those its
error spread was 16.5, 14.0, 10.4 and 8.4 points at the four checkpoints, with an average miss of 0.7 points or less. Adding the surprise to the pre-game number does
almost as well, so the scoreboard already tells most of the story.

| Points added to the final total per surprise point | Kalshi | Our model |
|---|---|---|
| End of Q1 | 0.98 to 1.01 | 1.15 (about 1.09 after correcting for the market's better pre-game number) |
| Half-time | 0.97 to 1.01 | 1.06 (about 1.02) |
| End of Q3 | 0.97 to 1.04 | 1.03 |
| 6:00 left | 0.87 to 0.98 | 0.99 |

(Two Kalshi figures because the total has to be estimated when it lies outside our strikes, in two ways. The 0.87 comes from the shakier estimate.)

## Does the price move toward the model? (the deciding test)

| Model and price differ by | Next 10 minutes | Next 20 minutes | Cost to buy | Cost to buy and sell |
|---|---|---|---|---|
| 2 points or more (216 games) | +0.02c [-0.62, +0.69] | +0.26c [-0.99, +1.51] | 2.5c | 4.9c to 5.0c |
| 3 points or more (191 games) | +0.19c [-0.67, +1.12] | +0.74c [-0.84, +2.34] | 2.5c | 4.9c to 5.0c |
| 4 points or more (133 games) | +0.12c [-1.36, +1.73] | +1.24c [-1.27, **+4.15**] | 2.6c | 5.0c |

Five of the six upper limits are below the cost of buying alone. The sixth (4.15c) is not, so the "closed" rule is not met. All six are below the cost of buying and
selling, which a 20-minute trade has to pay. The price also shows no clear drift after a surprise: -0.10c per point in 20 minutes [-0.28, +0.07].

## The trade (10 contracts, first signal in each game)

| Gap | Hold to the end, per game | Sell after 20 minutes, per game | Trades |
|---|---|---|---|
| 2 points | -$0.03 [-0.72, +0.66] | -$0.94 [-1.17, -0.71] | 216 on 53 days |
| 3 points | -$0.21 [-0.81, +0.34] | -$0.81 [-1.01, -0.61] | 191 on 51 days |
| 4 points | -$0.05 [-0.60, +0.50] | -$0.54 [-0.79, -0.31] | 133 on 45 days |

(98% bounds.) Selling after 20 minutes loses about 10c a contract: 3.8c getting in at the worst quote of the next minute, 3.3c getting out the same way, 3.2c in fees, against
0.2c gained. The worst-quote rule is harsh; at the closing quotes the cost would be about 5c, still far more than the gain.

## Checks

- **A false lead.** The first look at final scores hinted that Kalshi over-reacts late (-0.12 points per surprise point at the end of Q3 [-0.21, -0.03] and with 6:00 left [-0.23, -0.02]). Our way of
  estimating totals beyond the last strike had gone too far out. Using the market's own steepness, it goes away: -0.02 [-0.11, +0.06]. This check was chosen after seeing the hint.
- Correcting the model for the market's better pre-game number, putting the fast and slow starts back in, or removing the 10-second feed delay changes nothing: +1.37c [-0.34, +3.20], +0.41c [-0.91,
  +1.83] and +1.38c [-0.21, +3.12] in 20 minutes at a gap of 3 points. The first and last upper limits are above the cost of buying (2.5c) and below a round trip (4.9c).
- **Overtime counts.** Contract titles say "Full Game". In 5 overtime games all 54 strikes between the score after four quarters and the final score paid "yes". All 7,347 strikes in 241 games settled on the final
  score. The contract's legal text was not read (no Kalshi requests were allowed here).
- 25 of 25 looks used. Look 25 was added after the fact, as said above.

## What stays open

- The most extreme starts are the least covered: the strikes that would show them exist but were not downloaded. Filling them in for the same 243 games is a small download and would shrink the
  gaps above, but it would not change the cost of trading or make final scores less noisy.
- The one cell that missed the closing rule cannot be settled this season. All games from 19 December to 15 February together could only show a move of 3.1c or more there, and buying costs 2.6c. That is why the verdict is "untestable this season" and not "keep collecting".
- **Fetch specified, not run:** every pre-listed total strike, one-minute quotes, for 19 to 30 December and then 31 December onward. With nothing frozen there is no reason to run it now.

## Honest reading

This is a "no" for trading in all but name. Kalshi's totals react about as they should. Whatever our model adds is too small to see here, and the upper limits leave no room for
a 20-minute trade, which has to pay the spread and fee twice. Holding to the end pays them once, and there the sample is too small to say anything. We would not spend more on this question.
