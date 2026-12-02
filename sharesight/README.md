# Sharesight daily value

Saves the value of your Sharesight portfolio, and every trade, once a day, so the "Where my money goes" dashboard and the Balances sheet can show your Stake holdings without typing them in.

## How it works

1. A GitHub Action runs `sharesight/sync.py` every day at 06:17 UTC (and whenever you press **Run workflow**).
2. The script signs in to the Sharesight API with your app's credentials (OAuth client credentials) and reads each portfolio's valuation for today.
3. It writes `sharesight/data/latest.json` (value per portfolio and holding) adds a line to `sharesight/data/history.csv`, and writes every trade to `sharesight/data/trades.csv`, then commits them.
4. The monthly "Joint expenses monthly check" scheduled task copies the latest value into the **Stake (Sharesight value)** row of the Balances sheet, which the dashboard reads.

## Setup

1. In this repo: **Settings → Secrets and variables → Actions → New repository secret**, add
   - `SHARESIGHT_CLIENT_ID`
   - `SHARESIGHT_CLIENT_SECRET`
2. Optional: under **Variables**, add `SHARESIGHT_PORTFOLIO_IDS` (comma-separated) if you only want some portfolios. Leave it out to include all.
3. **Actions → Sharesight daily value → Run workflow** to test. A green run means `sharesight/data/latest.json` now holds today's value.

The credentials only ever live in GitHub secrets. The script never prints them or the access token.

## If the run fails

- "refused the credentials": check the two secrets match what Sharesight sent.
- "No portfolio value found": open `sharesight/data/latest.json`; `keys_seen` lists the fields Sharesight returned, so the script can be pointed at the right one.
