# Experiment 006 in plain words

**Question.** Late in a decided NBA game, can you still buy the winner on Kalshi for less than it is worth?

**Answer.** Not in a way that makes money. When the lead is truly safe, almost nobody is selling. When someone is
selling, the price is about right: the small wins and the rare $200 loss cancel out. All dollar figures are paper
scenarios built from past trades, not real or live results.

## The Bill James rule: when is an NBA lead safe?

Take the lead, subtract 3, add half a point if the leader has the ball (subtract half if not), and square it. If the
answer is bigger than the seconds left, the lead is "safe".

- Checked on 19,122 regular-season games, seasons 2010 to 2026. It called a lead safe in 16,564 of them. **Two of those
  teams lost** (about 1 in 8,300): Minnesota, up 22 on Sacramento with 6:01 left on 27 January 2020, and Washington, up
  6 on the Clippers with 11 seconds left on 25 January 2022. (The second counts only because our ball rule gives a
  missed free throw to the shooting team until someone rebounds it.) The data allows for a true rate of up to about 1 in 2,300.
- It fires late: typically with 1:22 left. In 765 games it fired before the fourth quarter, and none of those was lost.
- Examples of what it asks for: about 27 points with 10 minutes left, 20 with 5 minutes, 14 with 2 minutes, 11 with 1 minute.
- It is very safe, and Kalshi traders already know it: by then the leader is at 99c with no sellers.

## Our own safe-lead table

Built on seasons 2015 to 2024, checked on 2025 and 2026. It includes a one-minute margin for a slow data feed.

| Time left in Q4 | Lead needed, at most 0.2% risk | at most 0.5% | at most 1% |
|---|---|---|---|
| 1:00 | 10 | 9 | 7 |
| 2:00 | 12 | 11 | 9 |
| 3:00 | 15 | 12 | 10 |
| 4:00 | 18 | 15 | 11 |
| 6:00 | cannot be proven | 17 | 15 |
| 8:00 | cannot be proven | 18 | 15 |
| 10:00 | cannot be proven | 22 | 17 |

Used as a rule on all 13,665 games of 2015 to 2026: the strict table fired in 8,577 games and 1 leader lost; the middle
one in 10,231 and 36 lost (0.35%); the loose one in 11,615 and 129 lost (1.11%). Losses did not trend up in the last two
seasons (0.32% and 1.09%), though teams come back from 20 down more often than in the early 2010s.

## The win-probability model

On two unseen seasons (2,457 games) it was right within half a cent in four of five bands. When it said 99.9%, leaders won
99.9% (in 9 of 2,028 games such a leader went on to lose). It was too cautious between 90 and 95%: it said 92.6%, leaders won 93.8%. So the check as a
whole did not pass, but the part that matters here did.

**It does not beat the Kalshi price.** Next to the price it added nothing we could measure (weight 0.19, range -0.36 to
0.70, 205 games). Every version of "buy when the model says the price is too low" was either losing or rested on 16 to
26 trades.

## Buying the locked leader (200 contracts, hold to the end)

| | Strict table | Middle table (L2) | Loose table (L1) |
|---|---|---|---|
| Search games (205, 30 nights): locks | 121 | 150 | 164 |
| ...with anything for sale at 99c or less | 6 | 43 | 112 |
| ...lost | 0 | 0 | 0 |
| ...net per game | +$0.05 | +$0.59 | +$1.86 |
| Unseen games (86, 11 nights, Dec 19 to 30): locks | 54 | 62 | 72 |
| ...with anything for sale | 2 | 10 | 44 |
| ...lost | 0 | 0 | 1 |
| ...net per game | +$0.04 | +$0.25 [+0.05, +0.48] | **-$0.47** [-6.70, +2.21] |
| Unseen games, with the loss rate from 12 seasons of history | not run | -$0.26 [-0.60, +0.04] | -$0.01 [-0.65, +0.60] |
| Verdict | not a candidate | inconclusive, keep accruing | fails |

**The loss.** 29 December, Clippers at Indiana: a 20-point lead with 11:45 left was lost. One loss cost $193. A win pays
about $3.40, so one loss eats 57 wins.

**Why the wins are misleading.** A winner is often not for sale at all, but a team that is about to lose is always for
sale. So you miss many of the wins and never miss a loss. Among 236 loose-table locks, history expects 2.6 losses and we
saw 1. Charge the historical rate and the profit is about zero in both blocks.

**About L2.** Under the rule as first planned, L2 would have just scraped "holds" (+$0.2501 against a $0.25 bar, on ten
filled trades). Before opening these games we replaced the planned risk charge with a stricter one, for the reason above.
L2 fails that charge (-$0.47), so it stays inconclusive. Ten winning trades at 98.8c are what a fair price would give
about nine times in ten.

**What the sample could see.** From results alone, 86 games can only detect about $6.60 per game for L1 and $3.70 for L2.
Seeing $0.25 needs tens of thousands of games, many seasons. The ranges above for a block with no loss look narrow only
because no loss happened. One more look is planned at 90 nights and 700 games; it is unlikely to settle it.

## How much money would it be?

Loose table, 200 contracts a game: about $13 to $15 a night before losses, about zero after them. It ties up at most about
$1,600 on the busiest night, for around 20 minutes a game. The strict table, the only one with a loss rate clearly
below break-even, had something to sell on 8 locks in 41 nights and made at most $1.86 each time: about 30 cents a night.

A resting bid at 99c on a strict lock was traded through in 6 of 121 locks ($0.06 per game). Far more traded exactly at 99c
(typically 12,800 contracts), but past trades do not show our place in the queue. That is the one part this data cannot
answer; the recorded order books could.

## Counts and gaps

- 19,122 of 20,316 ESPN games used; the rest had missing plays or were All-Star games.
- Kalshi: 205 search games on 30 nights (Nov 16 to Dec 18) and 86 unseen games on 11 nights. No market data on disk for the
  197 games of Oct 20 to Nov 15 (the exchange has archived them; the download script needs a fix), 6 failed
  downloads, 2 with short play-by-play.
- 21 of 30 allowed looks used on the search games. One logged run on the unseen games.
- Only the home team's market was read. The away team's market trades too, so real volume is larger.
- The feed times are the exchange's own play times. The Mac recorder saw plays about 6 seconds later than that, 28 or
  more for the slowest tenth. Waiting 30 seconds longer did not change the search result.

## Notes added after review (2026-12-31)

- **L1 and L2 are worth about zero, and this sample cannot settle it.** L1's "fails" rests on one lost game (range -$6.70 to
  +$2.21) and L2's "inconclusive" on ten wins. The words follow the rule frozen beforehand, so they stay. Settling L2 from
  results would take about 14,000 games. We recommend cancelling the extra look at 90 nights and 700 games.
- **The model against the price.** The weight of 0.19 (-0.36 to 0.70) is too wide to say the price already contains everything the
  model knows. A better test: when the two differ by 5 cents or more, the price moves 0.33 cents (-0.38 to 0.95) toward the model in
  the next 10 minutes. Buying costs 1.99 cents. Whatever the model adds is too small to pay for.
- **The rule kept buying after the lead had shrunk below the table.** On the search games this affected 24 of 112 loose-table fills
  (11 of them entirely) and 25 of 43 middle-table fills (23 entirely). Buying only while the lead still qualified: +$1.74 a game (106 fills)
  and +$0.40 (23 fills) with no losses in the sample; -$0.04 and -$0.12 once history's loss rate is charged. Same answer.
- Script and numbers: `experiments/notes/review_006/`.
