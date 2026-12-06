# Sample workbench

Static page for the alerts-only A-share discipline service. It calls `http://127.0.0.1:8741`.

This entry uses the built-in sample book. `as_of` is the sample date, currently `2024-05-06`. That book is not live market data. The system only alerts and never places an order.

## Run

From the repository root, with Python 3.11+. Use two terminals. Install once:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Start the API on this machine. `DATA_SOURCE=sample` loads the sample book, `SCAN_ON_STARTUP=1` scans it before the page opens, and the process listens on `127.0.0.1` port `8741`:

```bash
source .venv/bin/activate
DATA_SOURCE=sample SCAN_ON_STARTUP=1 HOST=127.0.0.1 PORT=8741 python -m app
```

Serve this folder:

```bash
source .venv/bin/activate
python -m http.server 8765 --bind 127.0.0.1 --directory workbench
```

Open [http://127.0.0.1:8765/](http://127.0.0.1:8765/).

The header should read 样例数据，不是真实行情 · 截至 2024-05-06 · 只提示不下单. The page reads health, the pool, alerts, charts, and taken buys from the API. With the startup scan on, the sample names are already there when the page loads. The service still never places an order.
