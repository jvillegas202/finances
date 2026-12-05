"""Fetch today's Sharesight portfolio value and save it to data/.

Runs in GitHub Actions. Needs two repository secrets:
  SHARESIGHT_CLIENT_ID, SHARESIGHT_CLIENT_SECRET
Optional variable:
  SHARESIGHT_PORTFOLIO_IDS  comma-separated ids to include (default: all portfolios)

Writes:
  data/latest.json   today's value per portfolio and per holding
  data/history.csv   one row per run (date, portfolio, currency, value)
  data/month_end_values.csv  portfolio value at each month end since Jun 2024

Uses only the standard library. Never prints the secret or the access token.
"""
import csv
import datetime as dt
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.sharesight.com"
HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")


def post_form(url, fields):
    body = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def get_json(path, token, params=None):
    url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def number(v):
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return None


def first(d, *keys):
    for k in keys:
        if isinstance(d, dict) and d.get(k) not in (None, ""):
            return d[k]
    return None


def holdings_of(valuation):
    """Pull holdings out of a valuation report, whatever its exact shape."""
    out = []
    groups = valuation.get("sub_totals") or []
    rows = list(valuation.get("holdings") or [])
    for g in groups:
        rows.extend(g.get("holdings") or [])
    for h in rows:
        out.append({
            "symbol": first(h, "symbol", "instrument_code", "code"),
            "name": first(h, "name", "instrument_name"),
            "market": first(h, "market", "market_code"),
            "quantity": number(first(h, "quantity", "units")),
            "value": number(first(h, "value", "market_value")),
        })
    return out


def main():
    cid = os.environ.get("SHARESIGHT_CLIENT_ID", "").strip()
    secret = os.environ.get("SHARESIGHT_CLIENT_SECRET", "").strip()
    if not cid or not secret:
        sys.exit("Missing SHARESIGHT_CLIENT_ID or SHARESIGHT_CLIENT_SECRET secret.")
    try:
        tok = post_form(API + "/oauth2/token", {"grant_type": "client_credentials", "client_id": cid, "client_secret": secret})
    except urllib.error.HTTPError as e:
        sys.exit(f"Sharesight refused the credentials (HTTP {e.code}). Check the two secrets.")
    token = tok.get("access_token")
    if not token:
        sys.exit("Sharesight did not return an access token.")

    wanted = {s.strip() for s in os.environ.get("SHARESIGHT_PORTFOLIO_IDS", "").split(",") if s.strip()}
    portfolios = get_json("/api/v2/portfolios.json", token).get("portfolios", [])
    today = dt.date.today().isoformat()
    result = {"fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "balance_date": today, "portfolios": []}

    for p in portfolios:
        pid = str(p.get("id"))
        if wanted and pid not in wanted:
            continue
        try:
            val = get_json(f"/api/v2/portfolios/{pid}/valuation.json", token, {"balance_date": today})
        except urllib.error.HTTPError as e:
            result["portfolios"].append({"id": pid, "name": p.get("name"), "error": f"valuation HTTP {e.code}"})
            continue
        value = number(first(val, "value", "market_value", "total_value"))
        if value is None and isinstance(val.get("totals"), dict):
            value = number(first(val["totals"], "value", "market_value"))
        result["portfolios"].append({
            "id": pid,
            "name": p.get("name"),
            "currency": first(val, "currency_code", "currency") or p.get("currency_code"),
            "value": value,
            "cash_value": number(first(val, "cash_value")),
            "holdings": holdings_of(val),
            "keys_seen": sorted(val.keys()) if value is None else None,
        })

    # Every trade since the portfolio started, for the dashboard's "Invested" figures.
    trades = []
    for p in portfolios:
        pid = str(p.get("id"))
        if wanted and pid not in wanted:
            continue
        try:
            body = get_json(f"/api/v2/portfolios/{pid}/trades.json", token, {"start_date": "2015-01-01", "end_date": today})
        except urllib.error.HTTPError as e:
            print(f"Trades for portfolio {pid} not read (HTTP {e.code}).")
            continue
        for t in body.get("trades", []):
            trades.append({
                "id": t.get("id"),
                "portfolio_id": pid,
                "date": first(t, "transaction_date", "traded_on", "date"),
                "type": str(first(t, "transaction_type", "type") or "").upper(),
                "symbol": first(t, "symbol", "instrument_code"),
                "market": first(t, "market", "market_code"),
                "quantity": number(first(t, "quantity", "units")),
                "price": number(first(t, "price")),
                "brokerage": number(first(t, "brokerage")),
                "value": number(first(t, "value", "total_value", "amount")),
                "currency": first(t, "currency_code", "instrument_currency_code", "brokerage_currency_code"),
            })
    trades.sort(key=lambda t: (str(t["date"]), str(t["id"])))

    # Extra reports for the dashboard's Investments view: saved as Sharesight returns them,
    # one file per report, so the monthly task can read the fields it needs.
    reports_dir = os.path.join(DATA, "reports")
    os.makedirs(reports_dir, exist_ok=True)
    first_trade = min((str(t["date"]) for t in trades if t.get("date")), default="2020-01-01")
    for p in portfolios:
        pid = str(p.get("id"))
        if wanted and pid not in wanted:
            continue
        calls = {
            "performance_all": (f"/api/v2/portfolios/{pid}/performance.json", {"start_date": first_trade, "end_date": today, "include_sales": "true"}),
            "payouts": (f"/api/v2/portfolios/{pid}/payouts.json", {"start_date": "2024-07-01", "end_date": today}),
            "diversity_market": (f"/api/v2/portfolios/{pid}/diversity.json", {"grouping": "market"}),
            "diversity_country": (f"/api/v2/portfolios/{pid}/diversity.json", {"grouping": "country"}),
            "diversity_industry": (f"/api/v2/portfolios/{pid}/diversity.json", {"grouping": "industry_classification"}),
            "diversity_class": (f"/api/v2/portfolios/{pid}/diversity.json", {"grouping": "investment_type"}),
        }
        for year in range(2024, int(today[:4]) + 1):
            start = "2024-07-01" if year == 2024 else f"{year}-01-01"
            end = min(f"{year}-12-31", today)
            calls[f"performance_{year}"] = (f"/api/v2/portfolios/{pid}/performance.json", {"start_date": start, "end_date": end, "include_sales": "true"})
        for name, (path, params) in calls.items():
            try:
                body = get_json(path, token, params)
            except urllib.error.HTTPError as e:
                body = {"error": f"HTTP {e.code}", "path": path, "params": params}
            with open(os.path.join(reports_dir, f"{name}.json"), "w") as f:
                json.dump(body, f, indent=1)
            print(f"Report {name}: {'error ' + body['error'] if isinstance(body, dict) and 'error' in body and 'path' in body else 'saved'}")
    # Month-end portfolio values since Jun 2024, for the dashboard's net worth history.
    # Months already saved are kept; only missing month-ends are fetched.
    me_path = os.path.join(DATA, "month_end_values.csv")
    saved = {}
    if os.path.exists(me_path):
        with open(me_path, newline="") as f:
            for r in csv.DictReader(f):
                saved[(r["portfolio_id"], r["date"])] = r
    month_ends = []
    y, m = 2024, 7
    while True:
        me = dt.date(y, m, 1) - dt.timedelta(days=1)
        if me >= dt.date.fromisoformat(today):
            break
        month_ends.append(me.isoformat())
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    for p in portfolios:
        pid = str(p.get("id"))
        if wanted and pid not in wanted:
            continue
        for me in month_ends:
            if (pid, me) in saved:
                continue
            try:
                val = get_json(f"/api/v2/portfolios/{pid}/valuation.json", token, {"balance_date": me})
            except urllib.error.HTTPError as e:
                print(f"Month-end value {me} for {pid} not read (HTTP {e.code}).")
                continue
            v = number(first(val, "value", "market_value", "total_value"))
            if v is None and isinstance(val.get("totals"), dict):
                v = number(first(val["totals"], "value", "market_value"))
            saved[(pid, me)] = {"date": me, "portfolio_id": pid, "currency": first(val, "currency_code", "currency") or p.get("currency_code"), "value": v}
    with open(me_path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["date", "portfolio_id", "currency", "value"])
        w.writeheader()
        w.writerows(sorted(saved.values(), key=lambda r: (r["date"], r["portfolio_id"])))
    print(f"Month-end values: {len(saved)} saved")

    os.makedirs(DATA, exist_ok=True)
    with open(os.path.join(DATA, "trades.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "portfolio_id", "date", "type", "symbol", "market", "quantity", "price", "brokerage", "value", "currency"])
        w.writeheader()
        w.writerows(trades)
    result["trade_count"] = len(trades)

    ok = [x for x in result["portfolios"] if x.get("value") is not None]
    currencies = {x.get("currency") for x in ok}
    result["total_value"] = round(sum(x["value"] for x in ok), 2) if ok else None
    result["total_currency"] = currencies.pop() if len(currencies) == 1 else None

    os.makedirs(DATA, exist_ok=True)
    with open(os.path.join(DATA, "latest.json"), "w") as f:
        json.dump(result, f, indent=2)
    hist = os.path.join(DATA, "history.csv")
    new = not os.path.exists(hist)
    with open(hist, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["date", "portfolio_id", "portfolio", "currency", "value"])
        for x in ok:
            w.writerow([today, x["id"], x["name"], x["currency"], x["value"]])

    print(f"Saved {len(ok)} of {len(result['portfolios'])} portfolios; total {result['total_value']} {result['total_currency'] or '(mixed currencies)'}")
    if not ok:
        sys.exit("No portfolio value found; see data/latest.json (keys_seen) to adjust the script.")


if __name__ == "__main__":
    main()
