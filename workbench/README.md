# Discipline workbench

Static page for the alerts-only service: `index.html`, `styles.css`, and `app.js`.

The loaded book is not live trading. Treat `as_of` from the scan response as the session date. The system only alerts and never places an order.

## Fresh session

For a fresh latest session, bypass the cache:

```bash
curl -s -X POST http://127.0.0.1:8741/api/scan \
  -H 'content-type: application/json' \
  -d '{"refresh": true}'
```

Use the returned `as_of` as the session date. Opening the page does not POST `/api/scan` for AkShare.

## Where the page calls

A page on `127.0.0.1` or `localhost`, on a port other than `8741`, calls `http://<that host>:8741`. A page served from any other host calls the same origin. `?api=` overrides that address.

If the page and the API share one host, proxy `/api` to the backend so those same-origin calls work.

## Local page

From the repository root, with the API already listening on port `8741`:

```bash
python -m http.server 8765 --bind 127.0.0.1 --directory workbench
```

Open [http://127.0.0.1:8765/](http://127.0.0.1:8765/). That page calls `http://127.0.0.1:8741`.
