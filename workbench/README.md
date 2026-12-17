# Discipline workbench

Static page for the alerts-only service: `index.html`, `styles.css`, and `app.js`.

The loaded book is not live trading. The system only alerts and never places an order.

`as_of` is the loaded session. The page does not call it 上一交易日. A scan is shown as the latest closed trading day only when the backend reports all of these, on `GET /api/health` or `GET /api/regime` (top level or under `session`): `stock_as_of`, `index_as_of`, `average_as_of`, `dates_agree: true`, and `latest_closed_trading_day`. The three dates must be the same, that date must equal `latest_closed_trading_day`, and `GET /api/charts/000001.SH/daily` must contain bars. The page does not pick the newest stock or index bar itself. If those fields are missing, the dates disagree, or the index series is empty, the page shows 数据不完整 and hides buy prompts. If the shared date is earlier than `latest_closed_trading_day`, it shows 数据过期 and hides buy prompts.

## Fresh session

For a fresh latest session, bypass the cache:

```bash
curl -s -X POST http://127.0.0.1:8741/api/scan \
  -H "Authorization: Basic $(printf '%s' "$AUTH_USERNAME:$AUTH_PASSWORD" | base64)" \
  -H 'content-type: application/json' \
  -d '{"refresh": true}'
```

The scan call requires the write login. A call without it is HTTP 401 and does not scan.

The returned `as_of` is the loaded session, not by itself the latest closed trading day. Opening the page does not POST `/api/scan` for AkShare.

## Where the page calls

The API process serves this page at `/`. The page calls that same origin. `?api=` overrides the address.

重新扫描, 保存并重算, and 记下：已按提示买入 send the login the person typed. The password stays in that browser session. It is not in these files. A write with no login is HTTP 401 and changes nothing.

## Local page

From the repository root, with the API listening:

Open [http://127.0.0.1:8741/](http://127.0.0.1:8741/).
