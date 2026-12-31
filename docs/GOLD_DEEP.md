# The deep gold model

A small neural network that forecasts gold, says why, trades on paper, and keeps learning. **Paper only: it cannot send an
order.** Code: `backend/app/gold/deep/`. It runs in a container of its own, because only it needs PyTorch.

## Start it

On the server, in `/home/miha/MLearning`:

```bash
git pull
docker exec -i mlearning-db-1 psql -U mlesprint -d mlesprint -1 -v ON_ERROR_STOP=1 < supabase/migrations/20261231000032_gold_deep.sql
docker compose -f docker-compose.prod.yml up -d --build                                                   # /deep in Telegram
docker compose -f docker-compose.prod.yml -f docker-compose.gold-deep.yml up -d --build gold-deep         # the model
```

The first start reads a year of world news (about 10 minutes), trains (a minute or two), and then decides every hour. It
fills in the older news, back to 2015, by itself. It needs the `gold` container (live prices) to be running.

Better first: its honest exam on your full price history, which also sets how much it is trusted at the start.

```bash
C="docker compose -f docker-compose.prod.yml -f docker-compose.gold-deep.yml run --rm gold-deep python -m app.cli"
$C gold-backfill --from 2011-01-01        # only if those years are not stored yet; it takes hours
$C gold-deep backfill                     # the world news since 2015, about an hour
$C gold-deep study --save                 # about an hour: trained and tested half year by half year, on years it had not seen
```

Telegram: `/deep` shows what it wants, why, its record, who holds, buys and sells gold. `/mute gold` silences it.

## What it does

| When | What |
|---|---|
| every 15 minutes | Reads gold headlines. A state that sells gold, or buys 5 tonnes or more, goes to Telegram. |
| every hour | Reads the world's news of that hour, forecasts the next day and week, writes its decision **before** the outcome, opens or closes its paper trade (rule `deep` in `/gold`). Older decisions get their outcome and the trust follows. |
| after a closed trade | A lesson on the hours of that trade. |
| at the daily close | A lesson on the last ten days. |
| at the weekend | A new network from scratch on the whole history. |

**Forecast.** It starts from the trading classics' common ground, the 3, 6 and 12-month trend, and learns what they miss from
the inputs below: five small recurrent networks (GRU) that read the last five days hour by hour. **Position** = forecast x
trust. Trust is the part of its past forecasts that came true; a part that keeps failing falls to zero and stops trading.

**Guards.** The daily lessons only trade while they forecast better than the weekend network. A network with broken or absurd
answers is thrown away. Old prices mean no decision, and so do gold's holidays (New Year, Good Friday, Christmas). Six lost
stops in a month and it opens nothing until the next. A trade is held for up to 30 days while the reason for it lasts.

**Alarm.** The worker looks every 15 minutes (`app/gold/watch.py`). When the live prices stop for half an hour, the model's
decisions for 3 trading hours or the price history for 3 trading days, you get one Telegram message with the command that shows
why, and another when it is over. It cannot warn when the whole server, the database or the worker itself is down.

## What it reads

Every number counts only from the day the public could read it (`known_at` in `app/gold/data.py`); a test cuts the history at
random hours and checks that nothing changes.

| Input | Source | Since | Delay |
|---|---|---|---|
| Price: trend, range, wicks, volatility | Dukascopy, live from Gate | your backfill | none |
| Euro / dollar | Dukascopy, live from Binance | your backfill | none |
| Hours to and since jobs, inflation and Fed news | FRED, Fed | 2011 | none |
| Real yield, 2-year yield, expected inflation, VIX, gold VIX | FRED | 2003 | 2 days |
| Speculators' positions in gold futures | CFTC | 2000 | a week, more in shutdowns |
| Official gold of every country | IMF | 2002 | 2 to 3 months |
| Politics: conflict, threats, sanctions, big powers | GDELT, 100,000 events a day | 2015 | 15 minutes |
| Attention to 26 topics: Fed, inflation, tariffs, war, central-bank gold ... | GDELT, article addresses | 2015 | 15 minutes |
| Our own gold headline reader | SCMP gold, GoldBroker, GDELT search | the day it starts; used after 120 days | 15 minutes |

A source that is down is masked: the network was trained with whole inputs missing.

## Your list of 300 sources

| From your list | In the model |
|---|---|
| Turtle books, Murphy, Schwager, Covel | the trend the forecast starts from |
| Nison, the wick-reversal and price-action books | where the hour and the day closed in their range |
| Van Tharp, Elder | size by volatility, a stop on every trade, the monthly loss limit |
| Taleb, Kahneman, Montier | fat-tailed forecasts, trust that has to be earned, a bar for luck |
| Rickards, Maloney, the central-bank articles | gold of each country, purchases and sales, dedollarization news |
| CFTC, FRED, IMF, World Gold Council topics | the tables above |
| Reuters, Kitco, CNBC and the other sites | through GDELT, which reads them, and the headline reader |

Not used: the paid books' own text (I know their public ideas, I have not read the copies), videos, podcasts and social media
(no reliable history to test on), and the banks' price targets (JP Morgan's $6,300 and HSBC's $5,000 for 2026; gold ends the
year near $3,520).

## Does it work?

Not proven. Tested on the hourly price of a gold token (PAX Gold, 2020 to 2026) with euro / dollar, the world news, rates,
futures positions and country reserves; the network always traded half a year it had not seen. Same risk for every row, after
costs, every fill an hour late:

| Return per unit of risk (Sharpe) | Jul 2022 to Dec 2024, used for choosing the design | 2025 and 2026 |
|---|---|---|
| Network that learns every day | -0.03 | 1.68 |
| Network without the daily lessons | 0.26 | 1.64 |
| The books' trend rule alone | 0.18 | 1.68 |
| Holding gold | 0.37 | 0.83 |

- **The good 2025 is the trend's, not the network's.** What the network adds has t 1.5 (2 or more would be skill), and -0.5 in
  the years before. That gold trended strongly in 2025 was known when the trend was chosen as the starting point, so that
  column is no blind test of the trend either.
- This is the second look at 2025 and 2026. The first, before rates, positions and reserves could be read, gave 1.60 against
  1.68 for the rule (t 1.0). Nothing was changed because of either.
- **Daily lessons have not shown that they help**: worse than no lessons in 2022-2024 (with fewer inputs a little better), about
  the same after. That is why the live loop keeps a network without lessons next to it and drops the lessons when they do worse
  over 60 days.
- About 8 designs were tried on 2022-2024. Larger networks learned the past (correlation 0.44) and not the future (0.02).
- As trades: 47 on a low-cost broker, 53% won, +$23 per ounce on average, t 0.7: too few to judge. These closed after 14 days
  at the latest. Holding up to 30 days pays the costs less often: the total per ounce went from +$59 to +$247 in 2022-2024 and
  from +$1,066 to +$1,124 in 2025-2026, with about half the trades. Small, and not proven either; chosen because it is cheaper.
- **Other markets do not help.** The same trend rule on oil, gas, seven currencies, Nasdaq and Nikkei (daily, FRED) earned 0.69
  in 2000-2010 but -0.23 in 2010-2020, before financing. So the model stays with gold.
- **After the US jobs report** gold tended to go on in the direction of its first three hours the next day (72 reports since 2020,
  correlation 0.30, t 2.5). About what luck gives for this many tries, so it is not traded.
  `gold-deep releases` checks it in a minute on your longer history.
- News: over 1,640 days, none of 38 topics told gold's direction on the same or the next day beyond luck (best t 2.6, the bar
  for 38 tries is 3.2). How much the press writes about a war does not say which way gold goes.
- Not tested here: gold before 2020, and two live readers whose servers did not answer the test machine (Dukascopy, which your
  server already uses, and the GDELT headline search). Countries revise their reserves later, so the past looks a little
  cleaner here than it was at the time. `gold-deep study --save` on the server tests the longer history; `/deep` then shows its
  verdict.

## Limits

No model is flawless and this one cannot promise a profit. Gold's news moves the price within minutes; an hourly model learns
which news keeps mattering for days, not how to be first. Real money needs at least 30 closed paper trades, a study verdict of
"candidate", and your decision.
