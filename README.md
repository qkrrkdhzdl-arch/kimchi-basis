# Kimchi Basis

An AI trading agent for HSK Chain that prices the gap between Korean KRW books and
HSKSwap, then refuses to trade whenever that gap does not pay for the trip.

Built for **HSK Chain Horizon Hackathon, Seoul, Track 1 (AI Agent Trading)**.

Paper mode only. No key is read, no order is sent, no funds move.

---

## 1. The idea in one paragraph

The same bitcoin has two prices in Seoul every minute. One is on a Korean exchange in
KRW, the other is on an offshore DEX in USDT. Most agents on this track wrap a risk
vault around a generic swap signal. This one trades the one edge that exists because
the agent is sitting in Seoul: the Korean book is rich relative to HSKSwap, and the
gap can be measured from public data every few seconds. The work is not spotting the
gap. The work is deciding, at a specific size and a specific pool, whether the gap
survives the pool fee on both legs, the price impact to walk the book, gas on both
transactions, and the ten seconds between the quote and the fill. Most of the time it
does not, and the agent writes down why.

## 2. What is actually live

| Part | Status | Source |
|---|---|---|
| Korean price | live | Upbit public ticker and order book (`api.upbit.com`), cross-checked against Bithumb |
| USD reference | live | ECB rate via `frankfurter.dev`, with a second provider as fallback |
| HSKSwap price at size | live | `QuoterV2.quoteExactInputSingle` on HSK Chain mainnet, chain id 177 |
| Pool identity and depth | live | `UniswapV3Factory.getPool`, `slot0`, `liquidity`, and a size ladder of quotes |
| Gas cost | live | `eth_gasPrice`, and the HSK price read from the WHSK/USDT pool |
| Decisions and refusals | live | computed, stored in SQLite, shown in the dashboard |
| Fills, positions, PnL | **simulated** | `PaperBroker`, filled at the price the quoter returned for that size |
| `BasisOracle` contract | compiled and tested, **not deployed** | `contracts/BasisOracle.sol` |
| On-chain swap sending | **not wired** | `basis/executors.py` builds the calldata and refuses to broadcast |

## 3. The premium has two layers

This is the part most basis dashboards miss, and it changes what an on-chain agent can
actually capture.

```
fiat leg   : Upbit KRW-USDT  /  ECB USD-KRW  - 1     -> how expensive a dollar already is in Korea
asset leg  : Upbit KRW-BTC   / (HSKSwap USD-BTC x ECB rate)  - 1
```

On 2026-11-28 at 02:10 KST, live:

```
Upbit KRW-USDT      1,353.0 KRW
ECB USD-KRW         1,334.9
fiat leg            +135.6 bps        dollars already cost 1.36% more in Korea
Upbit KRW-BTC       81,264,000 KRW
HSKSwap WBTC mid    59,120.70 USD
asset leg (true USD) +240.1 bps
```

An agent that already holds USDT on HSK Chain can only bank the **asset leg priced at
the book's own USDT rate**, which was +115.1 bps here, not the 240 bps the raw numbers
suggest. That is why the entry price in this agent is always `Upbit KRW / Upbit KRW-USDT`
and never `Upbit KRW / ECB`. The fiat leg is reported because it tells a reader when the
whole Korean book is rich rather than this one coin.

## 4. The cost model, with every line named

The dashboard shows a gross number, a cost stack, and a net number. All three are kept
separate so a refusal can be audited.

| Cost | Where it comes from | Typical on HSKSwap |
|---|---|---|
| Pool fee, in | pool fee tier (0.3% here), already inside the quoter output | 30 bps |
| Price impact, in | quoter output against `slot0` mid at the intended size | 8 to 45 bps |
| Pool fee and impact, out | a second quote, selling the position back | 30 to 45 bps |
| Gas, both legs | `eth_gasPrice` x 160k gas x HSK price, over the trade notional | 0.2 to 2 bps |
| Staleness margin | fixed 15 bps, the agent's own assumption | 15 bps |
| Bridge leg | 0 by default, exposed for a cross-venue exit | 0 bps |

The insight that makes this project different from a premium ticker: **impact is a
function of size**, so the edge is a function of size. At a 60 USD order the WBTC/USDT
pool on HSK Chain fills 43.7 bps worse than its mid, and the round trip costs about
90 bps before gas. A 115 bps gross gap becomes roughly 34 bps net. At a 590 USD order the
same gap is negative. The agent therefore re-quotes at the size it decided to trade
instead of cost-accounting the size it happened to probe.

### A recorded session

![recorded session](docs/figures/session-2026-11-28.png)

29 cycles recorded live on 2026-11-28 between 02:45 and 02:52 KST. The gross basis ran
between 29 and 67 bps while the net after cost stayed between -31 and +6 bps, so the agent
refused all 29 entries and wrote down the number that stopped each one. At 02:06 the same
day, with the gross at 115 bps, the same code bought at a net of 65.6 bps. A visible premium
and a tradeable premium are different numbers, and most of the time the difference is the
whole gap.

## 5. One cycle, step by step

```
1  read block number, refuse if chain id != 177
2  Upbit tickers and order book (BTC, ETH, USDT)          + Bithumb cross-check
3  ECB USD-KRW                                            + fallback provider
4  for each asset: factory.getPool -> slot0 mid -> quote ladder -> depth
5  gross basis  = korean fair USD / executable buy price
6  costs        = round trip at the intended size
7  features     = persistence over the last 20 samples, z-score, price volatility
8  decision     = exit rules first, then entry rules      (policy.py)
9  risk         = 11 named limits, each with its own refusal string (risk.py)
10 fill         = paper broker at the executable price, gas charged in USD
11 record       = observation, decision, fill, equity, event   (SQLite)
```

A feed failure never produces a trade. Three consecutive failures trip a circuit breaker
that only a human `resume` clears.

## 6. Risk guards

Every guard has a test, and every refusal is stored with the limit that caused it.

| Guard | Default | What it stops |
|---|---|---|
| `max_trade_usd` | 60 | one order taking too much of a thin pool |
| `max_position_usd` | 200 | exposure building up across cycles |
| `min_net_edge_bps` | 25 | trading a gap that only looks like one |
| `max_slippage_bps` | 100 | entering when the book is too thin for the size |
| `max_pool_share_pct` | 20 | being the depth rather than using it |
| `max_trades_per_hour` | 6 | overtrading a noisy print |
| `cooldown_after_loss_s` | 600 | revenge trading after a stop |
| `max_daily_loss_usd` | 40 | a bad day turning into a bad week |
| `max_drawdown_pct` | 6 | slow bleed from accumulated small losses |
| `max_quote_age_s` | 20 | acting on a stale Korean print |
| kill switch | off | everything, instantly, from the dashboard |

Limits live in SQLite, so a restart cannot hand the agent a fresh daily loss budget.
The daily loss and drawdown figures survive a crash for the same reason.

## 7. Conversational control

Track 1 asks for a conversational interface for position, PnL, and adjusting size,
frequency, risk appetite and assets. The parser is deterministic, because a misheard
sentence about money should fail visibly instead of being interpreted creatively.

```
status                         equity, position, per asset gross basis and depth
pnl                            realised today, drawdown, each open position
why                            the last recorded reason per asset
size 80                        per-trade cap in USD
position 300                   total exposure cap
edge 40                        minimum net edge in bps
slippage 80                    impact cap in bps
frequency 4                    trades per hour
risk 0.55                      risk appetite, 0 to 1
assets BTC                     watch BTC only
pause / resume                 kill switch

Korean works: 크기 80, 보유 한도 300, 최소 수익 40, 슬리피지 80, 빈도 4, 위험도 0.55,
자산 이더, 멈춰, 재개, 왜
```

Anything the parser cannot map comes back with the list of things it can do.

## 8. Quickstart

No dependencies for the agent itself. Python 3.11 or newer, standard library only.

```bash
python -m basis verify          # chain id, pools, live quotes, gas
python -m basis snapshot        # one observation from both books
python -m basis paper --minutes 10 --interval 10
python -m basis serve --port 8787     # dashboard at 127.0.0.1:8787
python -m basis report          # ledger summary from SQLite
python -m basis chat "why"      # one instruction, one answer
python -m basis oracle          # calldata for BasisOracle.publish
python -m basis plan --asset BTC --usd 60   # dry-run HSKSwap calldata
```

Optional, for the language layer (it only writes the desk note, it cannot size a trade):

```bash
export BASIS_LLM_BASE=https://api.openai.com/v1
export BASIS_LLM_KEY=...
export BASIS_LLM_MODEL=...
```

Without those variables the deterministic narration in `policy.narrate` is used.

## 9. Tests

```bash
python -m pytest -q                       # 85 passed
pip install web3 eth-tester py-evm py-solc-x   # enables the 8 contract tests
```

What is covered: keccak against pycryptodome vectors, selector constants, ABI encoding,
Uniswap V3 mid price from a recorded `slot0`, quoter size ladders from a recorded pool,
the cost model, position sizing ceilings, every risk guard, broker accounting and replay,
engine decisions against a recorded live snapshot (BUY, HOLD, stale quote, kill switch,
snapshot failure), the chat parser in English and Korean, SQLite persistence, and the
oracle contract on an in-memory EVM (publisher allowlist, stale rejection, range checks,
pause, ring buffer order). CI runs the agent suite on Python 3.11 and 3.12 and the contract
suite on a separate job.

The engine tests read `fixtures/snapshot.json`, a real observation recorded at block
30,725,976. Nothing in the suite needs the network.

## 10. BasisOracle

`contracts/BasisOracle.sol` publishes each measurement on HSK Chain so that a decision can
be checked after the fact, and so that other HSK agents can read the same basis instead of
rebuilding the pipeline.

- One ring of 32 observations per asset, oldest overwritten, no unbounded loop.
- Publisher allowlist, owner pause, strict monotonic timestamps, +-1000% bounds on basis.
- Every row carries the publisher, the chain block it was measured at, and the wall clock.
- `latest`, `at`, `history`, `isFresh`, `observationCount` for consumers.

Compiled with `solc 0.8.24`, `evm_version = cancun`. Deployment is not done yet: the
operator key is not in this repository and the demo will run on testnet first.

```bash
python scripts/deploy_oracle.py        # needs BASIS_RPC and BASIS_PRIVATE_KEY
python -m basis oracle --oracle 0x...  # calldata to publish the current observation
```

## 11. What this prototype is not

- It is not a live fund. Fills are paper, marked at the DEX mid, stress-tested at the bid.
- It does not bridge assets or move anything across the Korean border. The Korean venue
  is a price reference, not an execution leg, and the cross-border exit remains a
  configurable cost rather than a built feature.
- It does not short. It buys the on-chain leg when it is cheap against Korea and closes
  when the gap closes, stops out, or times out at 6 hours.
- It does not claim a backtest beyond the observation window. The included ledger has
  minutes of data, not months, and the README says so instead of fitting a curve.
- Verified facts only: every address, fee tier and price quoted above was read from the
  chain or the venue at the time stated, and `python -m basis verify` re-checks them.

## 12. Track 1 checklist

| Requirement | Where |
|---|---|
| AI agent that trades on a DEX such as HSKSwap | `basis/engine.py`, `basis/venues/hskswap.py` |
| Watches market and on chain data for its own signals | Upbit, Bithumb, ECB, HSK RPC, pool state |
| Finds the opportunity and executes | `basis/policy.py`, `basis/broker.py`, `basis/executors.py` |
| Spread and arbitrage capture in real time | the basis cycle, 10 to 15 second cadence |
| Stop loss and risk rules that keep it alive | `basis/risk.py`, 11 limits, tested |
| Conversational position, PnL, and parameter control | `basis/chat.py`, dashboard chat box |
| Built on HSK Chain | chain id 177, HSKSwap contracts, `BasisOracle.sol` |

## 13. Layout

```
basis/
  config.py        venues, assets, limits, fee defaults
  keccak.py        keccak-256 in pure Python, with vectors
  rpc.py           JSON-RPC, chain guard, ABI helpers
  venues/upbit.py  Korean book and cross-check
  venues/fx.py     USD reference
  venues/hskswap.py factory, slot0 mid, quote ladders, gas
  market.py        one snapshot of both books
  cost.py          round trip cost, position sizing
  signal.py        persistence, z-score, confidence
  policy.py        exit rules, entry rules, narration
  risk.py          the governor
  broker.py        paper fills and accounting
  store.py         SQLite ledger
  engine.py        the cycle
  chat.py          conversational control
  dashboard.py     HTTP server and JSON API
  executors.py     HSKSwap calldata, refuses to broadcast
  oracle.py        BasisOracle calldata
  cli.py           command line
web/index.html     dashboard, no external assets
contracts/         BasisOracle.sol, ABI, bytecode, EVM tests
fixtures/          recorded live snapshot and pool state
scripts/           fixture recording, oracle deployment
tests/             the suite
```

## 14. Disclaimer

This is a hackathon prototype and not investment advice. Algorithmic trading on thin
pools loses money quickly; the defaults here are sized for a demonstration, not for a
balance you care about. Korean exchange access, foreign exchange rules and tax treatment
differ from the model in this repository, which deliberately keeps the Korean venue as a
price reference only.

MIT licensed.
