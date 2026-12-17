# A-share discipline alerts

A small HTTP service that watches Shanghai and Shenzhen names and tells you when your own rules say **observe**, **buy**, or **sell**. It never places an order. There is no broker client, no exchange trading adapter, and no order route. `orders_enabled` stays `false`. A sell alert is a profit-taking reminder for a buy the user recorded; it is not an instruction the service acts on.

上证综指 (`000001.SH`) and the equal-weight A-share average are attached to every pool row, every alert, and every buy the market suppressed. They do not decide who enters the observe pool. A buy alert also requires both series to be 好 at the moment the buy would be emitted. A 15-minute golden cross while either series is not 好 is kept, with `blocked_by_market`, so the workbench can show 被市场条件拦住. A golden cross outside the afternoon buy window is kept the same way, with `blocked_by_time` and 被时间条件拦住.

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

The service listens on `http://127.0.0.1:8741`. Open that address in a browser. The workbench and the API are the same origin. Interactive docs are at `http://127.0.0.1:8741/docs`.

Reads load with no login. 重新扫描, 保存并重算, and 记下：已按提示买入 open a login on the page and send HTTP Basic. The account and password are typed there and kept in that browser session only. They are not written into the page.

Sample mode scans once on startup. No restart, env flag, or parameter switch is required to see the cases below. Prices are not market history. Extra rising names are in the book only to keep the equal-weight average 好; they do not enter the pool. STAR, Beijing, ST, halted, and off-list ETF names stay out.

The latest session is 好 on both series, so `GET /api/regime` stays risk-on. The market-blocked buy is an earlier session inside the same pool spell. No sell alert is present until a taken buy is recorded.

`300001.SZ` and `512480.SH` cross MA5 above MA20 on the 13:15 bar, inside the default window. Their 午后涨幅 from the 11:30 close is 20%, so the buy is marked 已大涨 and is still emitted. `000001.SZ` crosses at 09:45. That cross is stored as 被时间条件拦住. The fast average is still above the slow average at 13:15, so the buy is carried forward to that bar and marked 未大涨, because the price was already at the jumped level by the morning close. The sample index 15-minute bars lift 0.4% in the afternoon, under the 1% flag. The next session's 15-minute close is 3% above the jumped price. Recording a taken buy for one of these names then produces a sell alert and a positive 次日盈亏. Clearing the record removes the sell.

### Sample cases

| Case | Symbol | How to see it |
| --- | --- | --- |
| 开通路径. One observe alert and one 15-minute buy. The cross session has both series 好. | `000001.SZ`, `300001.SZ`, `512480.SH` | `GET /api/alerts?type=buy`. Active pool: `GET /api/pool` (also includes `601318.SH`). `000001.SZ` is the carry-forward buy at 13:15, marked 未大涨, with a separate 被时间条件拦住 record for the 09:45 cross. The other two cross at 13:15 and are marked 已大涨. |
| Market-blocked buy. Still in the pool. A later 15-minute golden cross, inside the afternoon window and the 10-trading-day TTL, while 上证综指 (`000001.SH`) is not 好 and the equal-weight average still is. | `601318.SH` 样例市场拦截 | `GET /api/alerts?type=buy_suppressed` and `GET /api/alerts?type=all`. `blocked_by_market` is true, `block_reason` is `market`, `block_label` is `被市场条件拦住`. Both series are on the alert (`close`, `ma`, `good`). `GET /api/alerts?type=buy&symbol=601318.SH` is empty. 15-minute bars: `GET /api/charts/601318.SH/15m`. |
| Morning cross outside the buy window. | `000001.SZ` | Same `buy_suppressed` list. `blocked_by_time` is true, `block_reason` is `time`, `block_label` is `被时间条件拦住`. The buy itself is the later carry-forward. |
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
| `DATA_SOURCE` | `sample` locally; `akshare` when `VERCEL` or `CURSOR_APP_ID` is set and this variable is unset | `sample` or `akshare` |
| `HOST` | `0.0.0.0` | Bind address |
| `PORT` | `8741` | Bind port |
| `SCAN_ON_STARTUP` | on for `sample`, off for `akshare` | `1` or `0` |
| `STATE_PATH` | `data/state.json` | Last saved rule parameters |
| `CACHE_DIR` | `data/cache` | AkShare response cache |
| `MAX_SYMBOLS` | `80` | AkShare fetch cap, before the ETF list is added |
| `HISTORY_CALENDAR_DAYS` | `360` | How far back daily history is requested |
| `AKSHARE_ADJUST` | `qfq` | `qfq`, `hfq`, or empty for no adjustment |
| `AKSHARE_PAUSE_SECONDS` | `0.2` | Pause between quote calls |
| `AKSHARE_RETRIES` | `2` | Extra attempts after a transient failure. A detected Eastmoney ban is not retried |
| `AKSHARE_RATE_LIMIT_COOLDOWN_SECONDS` | `300` | After a push2 ban, skip further Eastmoney quote calls for this many seconds |
| `AKSHARE_SPOT_MAX_PAGES` | `4` | Maximum ranking pages requested for the A-share list. The walk stops earlier once `MAX_SYMBOLS` eligible names are in hand |
| `AUTH_USERNAME` | unset | Login name for write requests. A non-empty name and secret are both required, or every write returns 401 |
| `AUTH_PASSWORD` | unset | Login secret for write requests. Never commit it, and do not print it in logs or responses. A blank value fails closed |
| `DISCIPLINE_WRITE_USER` | unset | Alternate login name, used only when `AUTH_USERNAME` is empty |
| `DISCIPLINE_WRITE_TOKEN` | unset | Alternate login secret, used only when `AUTH_PASSWORD` is empty. Same fail-closed rule |

Rule thresholds are not environment variables. Read them with `GET /api/params` (no login) and change them with `PUT /api/params` (login required). A PUT recomputes the pool and the alerts from the cached bars. Changing the ETF list, the index symbol, or the average-price source also reloads market data (`refresh` is forced for those fields).

### Login

Writes are closed unless a login name and a secret are both set in the environment (`AUTH_USERNAME` and `AUTH_PASSWORD`, or `DISCIPLINE_WRITE_USER` and `DISCIPLINE_WRITE_TOKEN` when the `AUTH_` pair is empty). A missing or blank secret rejects the call with HTTP 401 and does not save parameters, run a scan, or record a taken buy. GET routes stay open so a workbench can read the book. `GET /api/session` reports whether the caller is logged in and does not change anything. With no `Authorization` header it returns `authenticated: false`.

The client sends HTTP Basic authentication. The token is the UTF-8 bytes of `username:password`, base64-encoded:

```
Authorization: Basic base64(utf-8(AUTH_USERNAME + ":" + AUTH_PASSWORD))
```

These routes require that header:

| Method | Path |
| --- | --- |
| `PUT` | `/api/params` |
| `POST` | `/api/scan` |
| `POST` | `/api/taken-buys` |
| `DELETE` | `/api/taken-buys/{symbol}` |

A wrong password is the same 401 as a missing header. The body is `{"detail":"Unauthorized"}`. The secret is not echoed. `orders_enabled` stays `false`; login does not add a broker or an order route.

```bash
curl -s http://127.0.0.1:8741/api/params
curl -s -X PUT http://127.0.0.1:8741/api/params \
  -H "Authorization: Basic $(printf '%s' "$AUTH_USERNAME:$AUTH_PASSWORD" | base64)" \
  -H 'content-type: application/json' \
  -d '{"volume_multiplier": 2.0}'
curl -s -X POST http://127.0.0.1:8741/api/scan \
  -H "Authorization: Basic $(printf '%s' "$AUTH_USERNAME:$AUTH_PASSWORD" | base64)" \
  -H 'content-type: application/json' \
  -d '{"refresh": true}'
```

Keep the secret in the environment. Do not paste it into the shell history as a literal, and do not commit a `.env` file.

`rsi_threshold` must be greater than 0. `0` and any negative value are rejected. `buy_slow_period` must be greater than `buy_fast_period` (both 5 is rejected). `buy_window_start` must be earlier than `buy_window_end`. Any of these is HTTP 422 with a validation message, not a 500, and the stored parameters stay as they were. An unauthenticated PUT is HTTP 401, and the stored parameters stay as they were.

`refresh: true` bypasses the AkShare disk cache. Sample data ignores it and rebuilds the same book. The scan call itself requires the login header above.

Every numeric threshold below is a field on that parameter object. The comparisons themselves are the V1 rules and do not change when you edit the numbers.

## API

CORS is open so a separate workbench can call this from another origin. Reads do not require a login. The four write routes in the login section do.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health`, `/api/health` | Process up, `orders_enabled: false`, last scan counts |
| `GET` | `/api/params` | Current rule parameters, including `tech_etfs` |
| `PUT` | `/api/params` | Partial update, then recompute. Requires login |
| `GET` | `/api/pool?status=active` | Pool spells. `status` is `active`, `expired`, `exited_stage_low`, or `all` |
| `GET` | `/api/alerts?type=observe` | Alerts. `type` is `observe`, `buy`, `buy_suppressed`, `sell`, or `all`. Optional `symbol`, `limit`, `offset` |
| `GET` | `/api/rejections` | Names that never entered the pool, with `reasons`, `summary`, and `detail`. Optional `symbol` |
| `GET` | `/api/taken-buys` | Recorded buys with 已按提示买入 and 次日盈亏. Empty until one is recorded |
| `POST` | `/api/taken-buys` | Record that the user took a buy. Body fields below. Does not submit an order. Requires login |
| `DELETE` | `/api/taken-buys/{symbol}` | Clear that symbol's recorded buy and its sell alert. Requires login |
| `POST` | `/api/scan` | Run the daily pass and the 15-minute pass. Body: `{"refresh": false}`. Requires login |
| `GET` | `/api/regime` | Latest reference snapshot for 上证综指 and the average price |
| `GET` | `/api/charts/{symbol}/daily` | Daily bars for one symbol: OHLC, volume, RSI. Optional `rsi_period`. `000001.SH` is the 上证综指 series, not an empty stock lookup |
| `GET` | `/api/charts/{symbol}/15m` | 15-minute bars for one symbol: OHLC, volume, RSI. Optional `rsi_period`. `000001.SH` uses the loaded index 15-minute bars |

`orders_enabled` is always `false`. OpenAPI has no order, broker, or trade path.

Every alert and every pool spell includes:

- `rule_id` — `observe.v1.entry`, `buy.v1.ma_golden_cross_15m`, or `sell.v1.next_day_floating_profit`
- `market_snapshot` — the trigger bar, indicator values, and nearby K-line context
- `param_snapshot` — the parameter values used to compute it
- `regime_snapshot` — both series at the trigger session (`close`, `ma`, `ma_prev`, `good`) and `risk_on` (true only when both are 好)
- Block markers, on a suppressed buy: `blocked_by_market` with `block_reason` `market` and `block_label` `被市场条件拦住`, or `blocked_by_time` with `block_reason` `time` and `block_label` `被时间条件拦住`. A single record carries one of those reasons
- `afternoon_rally` — display-only 午后涨幅 on buy and suppressed-buy records. The same object is copied onto `market_snapshot.indicators.afternoon_rally`

`POST /api/taken-buys` accepts `symbol`, and one of `price`, `alert_id` (a buy alert; the trigger close and time are copied), or `snapshot` (`close`, or `trigger_bar.close`). `bought_at` overrides the alert time. One open record is kept per symbol. Records are stored in `data/taken_buys.json` next to the parameter file and survive a recompute.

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

### Buy alert (15-minute bars, afternoon window)

The system prompts. The user decides whether to buy.

All of the following have to be true:

- The symbol is still inside an observe spell. A golden cross on anything else is ignored.
- The fast simple moving average crosses from at or below the slow average to above it, or a cross from earlier the same session is still in effect at the first bar inside the window (fast MA strictly above slow MA). A fresh cross inside the window is not required for that carry-forward.
- The bar that would emit the buy ends inside the afternoon window. `buy_window_start` and `buy_window_end` are `HH:MM` strings, default `13:00` and `15:00`. A 15-minute bar is inside when its end clock time is greater than or equal to the start and less than or equal to the end, so the 13:15 bar and the 15:00 close are inside and the 11:30 morning close is outside. `buy_window_start` must be earlier than `buy_window_end`; an inverted pair is HTTP 422 and the stored parameters stay as they were.
- The market is 好 at that emission bar: **both** 上证综指 and the equal-weight A-share average are 好. If either series is not 好 or is unavailable, no buy alert is written. The record is `buy_suppressed` with `blocked_by_market`, `block_reason` `market`, and `block_label` `被市场条件拦住`.

A golden cross whose bar ends before `buy_window_start`, or after `buy_window_end`, does not emit a buy. It is stored as `buy_suppressed` with `blocked_by_time`, `block_reason` `time`, and `block_label` `被时间条件拦住`, including when the market is also not 好. The market label is reserved for a buy that would have been emitted inside the window. A cross after the window is not pulled back to the open. Carry-forward runs once per session, from a cross before the window to the first in-window bar, and only while the fast MA is still strictly above the slow MA. If price has fallen back by then, the time-blocked cross remains and no buy is emitted. The carried buy's `market_snapshot.indicators.carry_forward` is true and `cross_at` is the morning cross time. A cross that lands on the first in-window bar is an ordinary buy, not a carry.

`buy_fast_period` and `buy_slow_period` (default 5 and 20) are **bar counts on the 15-minute series**, not 5 and 20 trading days converted into bars. Daily observe conditions are not checked again.

### 午后涨幅 (display only)

`afternoon_rally` tells the workbench whether the name has already rallied, 是否已大涨. It does not emit a buy and it does not suppress one. A name under the threshold still buys when the window and the market switch allow it. A name at or above the threshold still buys, with the flag set.

| Field | Default | Meaning |
| --- | --- | --- |
| `afternoon_rally_threshold` | `0.01` | Inclusive fraction. `0.01` is 1% |
| `afternoon_rally_baseline` | `11:30` | Clock time of the morning-close bar |

On each buy and each suppressed buy, `afternoon_rally` carries:

- `symbol_baseline`, `symbol_price`, `symbol_change` — the name, from the baseline bar's close to the trigger close
- `index_symbol` (`000001.SH`), `index_baseline`, `index_price`, `index_change` — 上证综指, the same way, from its 15-minute bars
- `symbol_rallied`, `index_rallied` — true when that change is at or above the threshold
- `rallied` and `label` — the name only. `已大涨` or `未大涨`. The index number is context for the user

`applicable` is false, and the changes are null, when the trigger is still before the baseline (a 09:45 cross has not made an afternoon move). A missing 11:30 bar or a missing index 15-minute series leaves that leg null. The buy decision is unchanged. In `akshare` mode the index bars come from `index_zh_a_hist_min_em` when that helper is available; a failure is the warning `missing_index_intraday`.

### Sell alert (next session, after a recorded buy)

V1 sell is a reminder, not an order. If the user did not record a buy, no sell is emitted for that symbol.

`POST /api/taken-buys` records the buy (`symbol`, time, and price or snapshot). `GET /api/taken-buys` returns each record with `label` `已按提示买入` and the next session's `pnl` / `pnl_ratio` under `pnl_label` `次日盈亏`. `profitable` is true when the next price is strictly above the recorded price. `DELETE /api/taken-buys/{symbol}` clears the record.

The next session is the next date on the trading calendar after `bought_at`. The reference price is the last 15-minute close of that session when those bars exist (`next_price_source` `intraday_close`), otherwise the daily close (`daily_close`). A later session is not scanned for a catch-up sell. A missing next session leaves the P&L null and emits nothing.

A sell alert (`sell.v1.next_day_floating_profit`, `type=sell`) is emitted when `pnl_ratio` is strictly greater than `sell_min_profit_ratio` (default `0`, so any positive profit). Raising the ratio keeps a smaller gain on the position view and withholds the alert. A flat session is not a sell. The market switch does not gate it. The alert's indicators repeat `position_label`, `pnl_label`, `buy_price`, `next_price`, `pnl`, and `pnl_ratio`.

### 好

Each series is scored on its own. 好 means the close is **at or above** its `regime_ma_period` average (default 20), including an exact touch (`close >= MA`). The slope of that average is not part of the test. `regime_require_ma_not_declining` defaults to false; set it true to also require `MA today >= MA yesterday`. `risk_on` on a snapshot is true only when both series are 好. Pool entry does not read it.

- Index, default `000001.SH` (上证综指). This is not 沪深300 and not the stock `000001.SZ`. Change `index_symbol`. Bare `000001` on the index field is stored as `000001.SH`. Bare `000001` as a stock symbol stays `000001.SZ`.
- Average price, default mode `equal_weight_proxy`. This is the arithmetic mean of daily closes of eligible A-shares, excluding ST/*ST and halted names. A halted session is left out of that day and is not filled in. ETFs are not in the average. Liquidity is not required, so a quiet eligible name still counts. AkShare does not publish the exchange 两市平均股价 as a historical series, and in `akshare` mode the average is only as broad as the names actually fetched (the turnover cap plus anything that cleared the board filters inside that cap). It is a proxy.
- Set `average_price_mode` to `symbol` and `average_price_symbol` to a series AkShare can load as an index, for example `000985.SH` (中证全指). That index is cap-weighted, not equal-weight. The loader is the swap point: `app/data/average_price.py` builds the proxy, and the AkShare provider fills a symbol series when that mode is selected.

A weak index, a weak average, or a missing series does not stop a valid stock from entering the pool. It does stop buy alerts. The cross is still returned as a suppressed buy. The snapshot is stored on the pool row, on every observe alert, and on every buy or suppressed-buy record. `good` is `null` and `status` is `unavailable` when a series cannot be scored; that leg is not 好.

Chart reads use the same `rsi_period` as the observe rule unless the request passes `rsi_period`. A bar that was not loaded is omitted. RSI is `null` until the period can be computed. Nothing is filled in.

## Data sources and missing data

`DATA_SOURCE=sample` builds a weekday calendar (not the real exchange calendar) and hand-made price paths. The three happy-path names complete the observe pattern and each produce one buy on the next session, while both series are 好. `000001.SZ` crosses at 09:45 and is carried to 13:15. `300001.SZ` and `512480.SH` cross at 13:15. `601318.SH` crosses on a later session inside the pool TTL and inside the afternoon window, after 上证综指 has been pulled below its MA. `000008.SZ` enters and then closes under its entry stage low. `600000.SH`, `000009.SZ`, and `600009.SH` never enter; `GET /api/rejections` says why. The session after a happy-path buy is a higher flat 15-minute path so a recorded buy can show a next-day profit. Prices are not market history. The soft index session is calibrated for the default `regime_ma_period` of 20.

`DATA_SOURCE=akshare` reads AkShare, with Eastmoney as the primary quote host:

- A-share list: a few pages of the Eastmoney board sorted by 成交额, not `stock_zh_a_spot_em`. That helper walks about 60 push2 pages and is what gets the IP banned. `AKSHARE_SPOT_MAX_PAGES` caps the walk (default 4). It stops sooner once `MAX_SYMBOLS` eligible names are in hand. Names whose label contains `ST` / `*ST` are dropped here. The full ST-board download is another push2 crawl, so it is not requested.
- Halt table: `stock_tfp_em` for the loaded trading session, from Eastmoney's data center rather than push2. A weekend scan asks for that session (for example `2026-12-04`), not the calendar day the process woke up.
- Daily bars: one Eastmoney K-line request per symbol (stocks and `tech_etfs`). This is the same history `stock_zh_a_hist_em` / `fund_etf_hist_em` return, without a board-wide crawl.
- 15-minute bars: one Eastmoney K-line request, and only for names that entered the pool, plus 上证综指 for the 午后涨幅 leg.
- Index and optional average-price symbol: one Eastmoney K-line for that code (`1.000001` for 上证综指). `index_zh_hist_em` is not used, because it first downloads every index code.

Daily stock and ETF prices default to forward adjustment (`qfq`) so a split does not look like a new low. 成交额 is stored as the source reported it.

AkShare mode does not download every listed name. It keeps the top `MAX_SYMBOLS` eligible names by the latest 成交额, then always adds `tech_etfs`. The real 20-session turnover rule still runs after the download, so a name can clear the spot screen and still be rejected. The first live scan is slow; later scans reuse `data/cache` until you POST `{"refresh": true}` or change the universe fields. `SCAN_ON_STARTUP` stays off for `akshare` unless you set it.

### One session for stocks, 上证综指, and the average

A live scan is current only when the stocks, 上证综指 (`000001.SH`), and the average price end on the same date, and that date is the latest closed A-share session. The displayed day is that shared date. It is not the newer of the stock bars and the index.

`POST /api/scan`, `GET /api/health` (`/health` too), and `GET /api/regime` carry:

| Field | Meaning |
| --- | --- |
| `stock_as_of` | The last daily bar shared by every included stock. Null when those stocks do not end on one date |
| `index_as_of` | Last daily bar of 上证综指. Null when that series is empty |
| `average_as_of` | Last bar of the average-price series. Null when that series is empty |
| `dates_agree` | True only when the three dates are present and equal and the index series is not empty |
| `latest_closed_trading_day` | The latest A-share session whose 15:00 close (Asia/Shanghai) is already in the past |
| `index_daily_empty` | True when the 上证综指 daily series has no bars |

`as_of` is the shared date when `dates_agree` is true, including when that date is stale. When the dates differ, or the index series is empty, `as_of` is null.

| Scan | `status` | Buy alerts |
| --- | --- | --- |
| The three dates equal `latest_closed_trading_day` | `ok` (or `degraded` if the fetch itself failed) | Emitted under the V1 rules |
| The three dates agree, and that date is earlier than `latest_closed_trading_day` | `stale` | Not emitted |
| The dates differ, a date is missing, or the 上证综指 daily series is empty | `incomplete` | Not emitted |

The clock is Asia/Shanghai. A session before 15:00 is still open, so the previous trading day is the latest closed one. Weekends are closed. The 2026 weekday holidays in 上证公告〔2025〕45号 are closed. A later year uses weekdays only, so an unlisted holiday looks earlier than the latest closed day and the scan is stale rather than current.

The sample book is synthetic. Its own dates are not compared with the exchange calendar, so the bundled cases still show their buy alerts. `dates_agree` is still reported. A live `akshare` scan always uses the exchange clock.

`GET /api/charts/000001.SH/daily` and `GET /api/charts/000001.SH/15m` read the loaded index series. An empty daily chart means the index series was not loaded; the scan is `incomplete` and no buy alert is emitted.

Leave `SCAN_ON_STARTUP` unset (it is off for AkShare). Export `AUTH_USERNAME` and `AUTH_PASSWORD` in the environment, then run a scan yourself:

```bash
DATA_SOURCE=akshare SCAN_ON_STARTUP=0 python -m app
curl -s -X POST http://127.0.0.1:8741/api/scan \
  -H "Authorization: Basic $(printf '%s' "$AUTH_USERNAME:$AUTH_PASSWORD" | base64)" \
  -H 'content-type: application/json' \
  -d '{"refresh": false}'
```

A smaller first check is the same command with `MAX_SYMBOLS=3`. The ETF list is still added on top of that cap. Read `status`, `dates_agree`, `stock_as_of`, `index_as_of`, `average_as_of`, `latest_closed_trading_day`, and `warnings`. Do not treat the newest stock bar, or the newest index bar, as the trading day by itself.

### When Eastmoney rate-limits

Eastmoney's push2 hosts drop the connection after a short burst. AkShare raises `Push2RateLimitError` and does not retry, because another request extends the ban (about five minutes the first time, much longer if you keep calling). `AKSHARE_RETRIES` still covers timeouts and other transient errors. It does not retry a detected ban. The process then skips push2 for `AKSHARE_RATE_LIMIT_COOLDOWN_SECONDS` (default 300).

What the scan uses instead, in order:

1. The last cached list and bars under `data/cache`, including when `refresh` is true and the live call was just refused.
2. If nothing is cached: a Tencent turnover ranking and Tencent daily bars through AkShare, and Sina 15-minute bars (not forward-adjusted) for the pool. The warning code is `history_fallback`. Loaded bars are not a failed fetch. `status` is `ok` only when those bars share the latest closed trading day; an earlier shared session is `stale`, and buy alerts are not emitted.

When the live call is refused and there is no cache and the fallback is empty, the scan is not an empty market:

| Call | What you get |
| --- | --- |
| `POST /api/scan` | HTTP 200, `status` `degraded`, `as_of` null, `universe_size` 0, `pool` and `alerts` empty. `warnings` contains `provider_rate_limited`. The message says this empty pool is a failed fetch, not an empty market. |
| `GET /api/pool` | HTTP 200, `scan_status` `degraded`, `count` 0, `members` empty, the same warning. |
| `GET /api/alerts` | HTTP 200, `scan_status` `degraded`, `total` 0, `alerts` empty, the same warning. |
| `GET /api/health` | HTTP 200, `status` `ok` (the process is up), `scan_status` `degraded`, `orders_enabled` false, the same warning. |

`orders_enabled` stays false either way. Wait for the cooldown before posting another refresh. A second push2 request during the ban makes the block longer.

What happens when data is missing:

| Situation | Result |
| --- | --- |
| Spot list cannot be loaded | Scan status `degraded`, empty universe, warning `provider_unavailable`. No alerts. |
| Eastmoney rate-limits the list, and a cache or the Tencent fallback has bars | Not a failed fetch. Warning `universe_from_cache` or `history_fallback`. `status` is `ok` when the three dates equal the latest closed trading day, `stale` when they agree on an earlier day, and `incomplete` when they differ or the index series is empty. Buy alerts are emitted only for `ok`. |
| Eastmoney rate-limits the list, and nothing cached or fallback is available | Scan status `degraded`, warning `provider_rate_limited`. `GET /api/pool` and `GET /api/alerts` repeat `scan_status` `degraded` and that warning. The empty pool is a failed fetch, not an empty market. |
| One symbol's history call fails or returns nothing | That symbol is skipped. Warning `provider_error` or `missing_bars`. Other symbols continue. |
| 成交额 missing on the turnover window | Warning `missing_turnover`. The name is not evaluated. Amount is not invented. |
| History too short for the lookbacks | No entry. The last session is counted under `insufficient_history`. |
| Index history missing | `index_daily_empty` is true, `dates_agree` is false, and `status` is `incomplete`. The calendar falls back to loaded bars. Pool entry still runs. No buy alert is emitted. `GET /api/charts/000001.SH/daily` is empty because the index series is empty. |
| Average-price series missing | `average_as_of` is null, `dates_agree` is false, and `status` is `incomplete`. Pool entry still runs. No buy alert is emitted. |
| No 15-minute bars for a pool name | Observe alert remains. Warning `missing_intraday`. No buy alert and no suppressed-buy record. Eastmoney's 15-minute history is a recent window, so an older cross inside a long pool spell may simply not be present. While Eastmoney is in the cooldown, the same bars are read from Sina without forward adjustment; a miss is still `missing_intraday`. |
| No 15-minute bars for 上证综指 | The index leg of `afternoon_rally` is null. Warning `missing_index_intraday` in AkShare mode. Buy alerts are unchanged. Pool entry is unchanged. |
| Chart symbol is not in the loaded book | `GET /api/charts/...` returns an empty `bars` list. No prices are invented. `000001.SH` is the index series on the dataset, so a loaded 上证综指 chart is not empty. |
| ST list or halt calendar call fails | Warning, and the scan still drops `ST` names and zero-volume spot rows. |

## Layout

```
app/domain/   indicators, universe, observe entry, pool, buy window, rally annotation, sell reminder, regime
app/data/     sample book, equal-weight proxy, AkShare provider
app/services/ replay, the parameter store, and taken-buy notes
app/api/      HTTP routes
tests/        rule engine, buy window, rally flag, sell reminder, pool, regime, replay, API, login, session dates, no-order check
```

`pytest` does not call the network. It drives the rule functions and the sample book.
