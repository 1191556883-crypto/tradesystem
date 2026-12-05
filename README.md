# A-share discipline alerts

A small HTTP service that watches Shanghai and Shenzhen names and tells you when your own rules say **observe** or **buy**. It never places an order. There is no broker client, no exchange trading adapter, and no order route. Sell rules are out of scope for V1.

上证综指 (`000001.SH`) and the equal-weight A-share average are attached to every pool row, every alert, and every buy the market suppressed. They do not decide who enters the observe pool. A buy alert also requires both series to be 好 on that session. A 15-minute golden cross while either series is not 好 is kept, with `blocked_by_market`, so the workbench can show 被市场条件拦住.

The default process loads a built-in synthetic book so it runs with no network and no credentials. Point `DATA_SOURCE` at AkShare when you want live bars.

## Run

From the repository root, with Python 3.11+:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pytest
python -m app
```

The service listens on `http://127.0.0.1:8741`. Interactive docs are at `http://127.0.0.1:8741/docs`.

Sample mode scans once on startup. No restart, env flag, or parameter switch is required to see the cases below. Prices are not market history. Extra rising names are in the book only to keep the equal-weight average 好; they do not enter the pool. STAR, Beijing, ST, halted, and off-list ETF names stay out.

The latest session is 好 on both series, so `GET /api/regime` stays risk-on. The blocked buy is an earlier session inside the same pool spell.

### Sample cases

| Case | Symbol | How to see it |
| --- | --- | --- |
| 开通路径. One observe alert and one 15-minute buy. The cross session has both series 好. | `000001.SZ`, `300001.SZ`, `512480.SH` | `GET /api/alerts?type=buy`. Active pool: `GET /api/pool` (also includes `601318.SH`). |
| Market-blocked buy. Still in the pool. A later 15-minute golden cross, inside the 10-trading-day TTL, while 上证综指 (`000001.SH`) is not 好 and the equal-weight average still is. | `601318.SH` 样例市场拦截 | `GET /api/alerts?type=buy_suppressed` and `GET /api/alerts?type=all`. `blocked_by_market` is true, `block_reason` is `market`, `block_label` is `被市场条件拦住`. Both series are on the alert (`close`, `ma`, `good`). `GET /api/alerts?type=buy&symbol=601318.SH` is empty. 15-minute bars: `GET /api/charts/601318.SH/15m`. |
| 成交额均值低于门槛. Does not enter. | `600000.SH` 样例成交额不足 | `GET /api/rejections?symbol=600000.SH`. `reasons` contains `turnover_below`. `detail.average_turnover` is below `detail.min_avg_turnover`. Not in `GET /api/pool?status=all`. |
| 近端仍在创新低. A fresh N-day low inside the last `no_new_low_days` sessions (default 3). Does not enter. | `000009.SZ` 样例近端创新低 | `GET /api/rejections?symbol=000009.SZ`. `reasons` contains `recent_new_low`. `detail.recent_new_low` is true and `detail.no_new_low_days` is 3. Daily bars: `GET /api/charts/000009.SZ/daily`. |
| 放量不在底部区间. Volume-up day whose close is above the bottom zone. Does not enter. | `600009.SH` 样例放量不在底部 | `GET /api/rejections?symbol=600009.SH`. `reasons` contains `bottom_zone`. `detail.volume_expanded_outside_zone` is true. Daily bars: `GET /api/charts/600009.SH/daily`. |
| Left the pool because the close broke the stage low stored at entry. | `000008.SZ` 样例跌破阶段低点 | `GET /api/pool?status=exited_stage_low` (also `status=all`). `status` is `exited_stage_low`, `exit_reason` is `close_below_stage_low`, and `exit_close` is strictly below `stage_low`. It still has an observe alert: `GET /api/alerts?type=observe&symbol=000008.SZ`. It has no buy. Daily bars: `GET /api/charts/000008.SZ/daily`. |

`GET /api/rejections` lists every eligible name that never entered, with `reasons`, `summary`, and `detail`. Pass `symbol` to read one name. A name that entered and later exited is a pool row, not a rejection.

```bash
curl -s 'http://127.0.0.1:8741/api/alerts?type=buy'
curl -s 'http://127.0.0.1:8741/api/alerts?type=buy_suppressed'
curl -s 'http://127.0.0.1:8741/api/alerts?type=all'
curl -s 'http://127.0.0.1:8741/api/rejections?symbol=600000.SH'
curl -s 'http://127.0.0.1:8741/api/rejections?symbol=000009.SZ'
curl -s 'http://127.0.0.1:8741/api/rejections?symbol=600009.SH'
curl -s 'http://127.0.0.1:8741/api/pool?status=exited_stage_low'
```

## Configure the process

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATA_SOURCE` | `sample` | `sample` or `akshare` |
| `HOST` | `0.0.0.0` | Bind address |
| `PORT` | `8741` | Bind port |
| `SCAN_ON_STARTUP` | on for `sample`, off for `akshare` | `1` or `0` |
| `STATE_PATH` | `data/state.json` | Last saved rule parameters |
| `CACHE_DIR` | `data/cache` | AkShare response cache |
| `MAX_SYMBOLS` | `80` | AkShare fetch cap, before the ETF list is added |
| `HISTORY_CALENDAR_DAYS` | `360` | How far back daily history is requested |
| `AKSHARE_ADJUST` | `qfq` | `qfq`, `hfq`, or empty for no adjustment |
| `AKSHARE_PAUSE_SECONDS` | `0.2` | Pause between AkShare calls |
| `AKSHARE_RETRIES` | `2` | Extra attempts after a failed call |

Rule thresholds are not environment variables. Read them with `GET /api/params` and change them with `PUT /api/params`. A PUT recomputes the pool and the alerts from the cached bars. Changing the ETF list, the index symbol, or the average-price source also reloads market data (`refresh` is forced for those fields).

`rsi_threshold` must be greater than 0. `0` and any negative value are rejected. `buy_slow_period` must be greater than `buy_fast_period` (both 5 is rejected). Either mistake is HTTP 422 with a validation message, not a 500, and the stored parameters stay as they were.

```bash
curl -s http://127.0.0.1:8741/api/params
curl -s -X PUT http://127.0.0.1:8741/api/params \
  -H 'content-type: application/json' \
  -d '{"volume_multiplier": 2.0}'
curl -s -X POST http://127.0.0.1:8741/api/scan \
  -H 'content-type: application/json' \
  -d '{"refresh": true}'
```

`refresh: true` bypasses the AkShare disk cache. Sample data ignores it and rebuilds the same book.

Every numeric threshold below is a field on that parameter object. The comparisons themselves are the V1 rules and do not change when you edit the numbers.

## API

CORS is open so a separate workbench can call this from another origin. Nothing here requires a login.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health`, `/api/health` | Process up, `orders_enabled: false`, last scan counts |
| `GET` | `/api/params` | Current rule parameters, including `tech_etfs` |
| `PUT` | `/api/params` | Partial update, then recompute |
| `GET` | `/api/pool?status=active` | Pool spells. `status` is `active`, `expired`, `exited_stage_low`, or `all` |
| `GET` | `/api/alerts?type=observe` | Alerts. `type` is `observe`, `buy`, `buy_suppressed`, or `all`. Optional `symbol`, `limit`, `offset` |
| `GET` | `/api/rejections` | Names that never entered the pool, with `reasons`, `summary`, and `detail`. Optional `symbol` |
| `POST` | `/api/scan` | Run the daily pass and the 15-minute pass. Body: `{"refresh": false}` |
| `GET` | `/api/regime` | Latest reference snapshot for 上证综指 and the average price |
| `GET` | `/api/charts/{symbol}/daily` | Daily bars for one symbol: OHLC, volume, RSI. Optional `rsi_period` |
| `GET` | `/api/charts/{symbol}/15m` | 15-minute bars for one symbol: OHLC, volume, RSI. Optional `rsi_period` |

`orders_enabled` is always `false`. OpenAPI has no order, broker, or trade path.

Every alert and every pool spell includes:

- `rule_id` — `observe.v1.entry` or `buy.v1.ma_golden_cross_15m`
- `market_snapshot` — the trigger bar, indicator values, and nearby K-line context
- `param_snapshot` — the parameter values used to compute it
- `regime_snapshot` — both series at the trigger session (`close`, `ma`, `ma_prev`, `good`) and `risk_on` (true only when both are 好). A market-blocked cross also sets `blocked_by_market`, `block_reason` (`market`), and `block_label` (`被市场条件拦住`)

Alerts are newest first.

## Locked V1 rules

### Universe, applied before any signal

- Shanghai and Shenzhen main board, plus ChiNext (`300` / `301`). STAR Market (`688` / `689`, 科创板) is out. Beijing Stock Exchange (北交所) is out: `8xxxxx`, `43xxxx`, and the current `92xxxx` range.
- Plus `tech_etfs`. Those symbols skip the board filter and still have to pass turnover and the halt check. Removing one from the list removes it from the universe on the next recompute.
- Liquidity: average daily turnover (成交额, CNY) over `turnover_lookback` sessions, including the evaluation session, must be `>= min_avg_turnover`. Default 20 sessions and 50,000,000. The average is never filled in from price × volume. A missing 成交额 skips the name.
- Names that are `ST`, `*ST`, `S*ST`, or `SST` are out.
- Halted names are out. A name is halted when the data source says so, or when its latest bar has zero volume and zero turnover.

### Stage low (阶段低点)

The stage low on a session is the lowest **low** of the last `new_low_lookback` sessions, including that session. Default 20. It is not a separate decline-wave low. The same `new_low_lookback` is used for the price new-low test and for the BIAS new-low comparison.

There is no "fell X% over Y days" input. The decline is the volume-down day that also prints this new low.

### Observe-pool entry (daily bars)

Entry is automatic on the session that completes the pattern. All of the following have to be true. The signal session is `T`. `K` is `consecutive_bottom_days` (default 3). The volume-down day is the session immediately before those K sessions (`V = T - K`).

1. **放量下跌 on V.** Yin candle (`close < open`), and volume `>= volume_multiplier` times the average volume of the previous `volume_avg_lookback` sessions (V itself is excluded). Defaults 1.5 and 20. V's **low** is also a fresh N-day low: strictly below the lowest low of the previous N sessions. A tie is not a new low.
2. **BIAS divergence on V.** `BIAS = (close - MA) / MA` with `bias_ma_period` (default 20). Price made an N-day low, and BIAS did not: BIAS is not strictly below the minimum BIAS of the previous N sessions.
3. **Bottom zone on each of the K sessions after V.** `close <= stage_low * (1 + bottom_zone_ratio)`. Default ratio `0.10`, so the close may sit at most 10% above that session's own stage low. Exactly 10% is inside. Above 10% is out. The zone test uses the **close**.
4. **Each of those K sessions** also has volume at or above the same multiple of its own prior average.
5. **RSI on T.** Wilder RSI(`rsi_period`) is strictly below `rsi_threshold` and strictly above the previous session. Defaults 14 and 30.
6. **No fresh N-day low in the last `no_new_low_days` sessions** (default 3, i.e. `T-2`, `T-1`, and `T`). With the defaults, that window is exactly the K bottom-zone sessions, and the climax low sits on V, one session before it. If any of those recent sessions still prints a new low, the name does not enter, even when volume, RSI, and BIAS all pass. Raising `no_new_low_days` far enough to include V blocks entry, because V is itself a new low.

A name already in the pool is not re-tested for entry. After it leaves, a later completion of the pattern can enter again, starting the next session (not on the same session it exited).

### Pool life

- The entry session counts as day 1. The name stays for `pool_ttl_trading_days` sessions (default 10), so the 10th session is still inside and the 11th is expired before that session's buy scan.
- The stage low stored on the spell is the N-day low **on the entry session**. Later sessions compare their close to that snapshot. A close strictly below it leaves the pool (`exited_stage_low`). A close equal to it stays. The snapshot is required because the N-day low includes that session's own low, so a close cannot be below the same session's stage low.
- "Trading days" follow the index calendar (上证综指 `000001.SH` by default). A halt that simply omits a bar still consumes a market session. If the index series is missing, the calendar falls back to the union of loaded bars and the index leg is unavailable. Names can still enter the pool. Buy alerts stay off until both series can be scored as 好.
- The entry is known at the cash close (15:00). Fifteen-minute bars at or before that close are not buy candidates. The exit session's 15-minute bars still are, because the stage-low break is only known at that close. The following session is not.

### Buy alert (15-minute bars)

All three have to be true on the session of the 15-minute bar:

- The symbol is still inside an observe spell. A golden cross on anything else is ignored.
- The fast simple moving average crosses from at or below the slow average to above it.
- The market is 好: **both** 上证综指 and the equal-weight A-share average are 好. If either series is not 好 or is unavailable, no buy alert is written. The cross is stored as `buy_suppressed` with the 15-minute snapshot and both series, and `blocked_by_market` is true.

`buy_fast_period` and `buy_slow_period` (default 5 and 20) are **bar counts on the 15-minute series**, not 5 and 20 trading days converted into bars. Daily observe conditions are not checked again.

### 好

Each series is scored on its own. 好 means the close is **at or above** its `regime_ma_period` average (default 20), including an exact touch (`close >= MA`). The slope of that average is not part of the test. `regime_require_ma_not_declining` defaults to false; set it true to also require `MA today >= MA yesterday`. `risk_on` on a snapshot is true only when both series are 好. Pool entry does not read it.

- Index, default `000001.SH` (上证综指). This is not 沪深300 and not the stock `000001.SZ`. Change `index_symbol`. Bare `000001` on the index field is stored as `000001.SH`. Bare `000001` as a stock symbol stays `000001.SZ`.
- Average price, default mode `equal_weight_proxy`. This is the arithmetic mean of daily closes of eligible A-shares, excluding ST/*ST and halted names. A halted session is left out of that day and is not filled in. ETFs are not in the average. Liquidity is not required, so a quiet eligible name still counts. AkShare does not publish the exchange 两市平均股价 as a historical series, and in `akshare` mode the average is only as broad as the names actually fetched (the turnover cap plus anything that cleared the board filters inside that cap). It is a proxy.
- Set `average_price_mode` to `symbol` and `average_price_symbol` to a series AkShare can load as an index, for example `000985.SH` (中证全指). That index is cap-weighted, not equal-weight. The loader is the swap point: `app/data/average_price.py` builds the proxy, and the AkShare provider fills a symbol series when that mode is selected.

A weak index, a weak average, or a missing series does not stop a valid stock from entering the pool. It does stop buy alerts. The cross is still returned as a suppressed buy. The snapshot is stored on the pool row, on every observe alert, and on every buy or suppressed-buy record. `good` is `null` and `status` is `unavailable` when a series cannot be scored; that leg is not 好.

Chart reads use the same `rsi_period` as the observe rule unless the request passes `rsi_period`. A bar that was not loaded is omitted. RSI is `null` until the period can be computed. Nothing is filled in.

## Data sources and missing data

`DATA_SOURCE=sample` builds a weekday calendar (not the real exchange calendar) and hand-made price paths. The three happy-path names complete the observe pattern and print one 5/20 cross on the next session, while both series are 好. `601318.SH` crosses on a later session inside the pool TTL, after 上证综指 has been pulled below its MA. `000008.SZ` enters and then closes under its entry stage low. `600000.SH`, `000009.SZ`, and `600009.SH` never enter; `GET /api/rejections` says why. Prices are not market history. The soft index session is calibrated for the default `regime_ma_period` of 20.

`DATA_SOURCE=akshare` uses the current AkShare endpoints:

- Spot list, ST board, and the day's halt table: `stock_zh_a_spot_em`, `stock_zh_a_st_em`, `stock_tfp_em`
- Daily bars: `stock_zh_a_hist_em` for stocks, `fund_etf_hist_em` for symbols on `tech_etfs`
- 15-minute bars: `stock_zh_a_hist_min_em` or `fund_etf_hist_min_em`, and only for names that entered the pool
- Index and optional average-price symbol: `index_zh_hist_em`

Daily stock and ETF prices default to forward adjustment (`qfq`) so a split does not look like a new low. 成交额 is stored as the source reported it.

AkShare mode does not download every listed name. It keeps the top `MAX_SYMBOLS` eligible names by the latest spot 成交额, then always adds `tech_etfs`. The real 20-session turnover rule still runs after the download, so a name can clear the spot screen and still be rejected. The first live scan is slow; later scans reuse `data/cache` until you POST `{"refresh": true}` or change the universe fields.

What happens when data is missing:

| Situation | Result |
| --- | --- |
| Spot list cannot be loaded | Scan status `degraded`, empty universe, warning `provider_unavailable`. No alerts. |
| One symbol's history call fails or returns nothing | That symbol is skipped. Warning `provider_error` or `missing_bars`. Other symbols continue. |
| 成交额 missing on the turnover window | Warning `missing_turnover`. The name is not evaluated. Amount is not invented. |
| History too short for the lookbacks | No entry. The last session is counted under `insufficient_history`. |
| Index history missing | Index leg `unavailable`. Calendar falls back to loaded bars. Pool entry still runs. Buy alerts stay off. |
| Average-price series missing | That leg is `unavailable`. Pool entry still runs. Buy alerts stay off. |
| No 15-minute bars for a pool name | Observe alert remains. Warning `missing_intraday`. No buy alert and no suppressed-buy record. Eastmoney's 15-minute history is a recent window, so an older cross inside a long pool spell may simply not be present. |
| Chart symbol is not in the loaded book | `GET /api/charts/...` returns an empty `bars` list. No prices are invented. |
| ST list or halt calendar call fails | Warning, and the scan still drops `ST` names and zero-volume spot rows. |

## Layout

```
app/domain/   indicators, universe, observe entry, pool, buy cross, regime
app/data/     sample book, equal-weight proxy, AkShare provider
app/services/ replay and the parameter store
app/api/      HTTP routes
tests/        rule engine, pool, regime, replay, API, no-order check
```

`pytest` does not call the network. It drives the rule functions and the sample book.
