<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/banner-dark.png">
  <img src="docs/banner-light.png" alt="Starcreed: revenue and churn for Telegram bots that sell subscriptions in Stars" width="100%">
</picture>

# Starcreed

**Revenue and churn for Telegram bots that sell subscriptions in Stars.**

Self-hosted, one command, one SQLite file. Starcreed reads the Star history your bot already has and turns it into MRR, renewals, refunds and churn. It never sits in your checkout, never sends a message, never moves a Star.

[![CI](https://github.com/Markoksa/starcreed/actions/workflows/ci.yml/badge.svg)](https://github.com/Markoksa/starcreed/actions/workflows/ci.yml)
[![MIT](https://img.shields.io/badge/licence-MIT-8a6a2f.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12-8a6a2f.svg)](pyproject.toml)

[Latest release: v1.0.2](https://github.com/Markoksa/starcreed/releases/tag/v1.0.2)

![Starcreed overview, dark](docs/screenshots/overview-desktop-dark.png)

## What it answers

- What is my MRR in Stars, with yearly and quarterly plans normalised to a month?
- Who expires in the next seven days, and how much MRR walks out with them?
- What did I refund in the last 30 days, and which payments were reversed?
- How many subscribers did I lose against the ones I had when the window opened?
- What does Telegram's balance say, and what has Fragment actually paid?

![Starcreed in use](docs/screenshots/demo.gif)

## Quick start

Start with the demo. It needs no bot and no token, and it runs the whole dashboard on a recorded sample shop:

```bash
pip install -r requirements.txt
python -m starcreed demo        # http://127.0.0.1:8000
```

Then connect your own bot. Leave the password unset and Starcreed generates a strong one, prints it once in the terminal, and stores only its hash:

```bash
python -m starcreed run         # http://127.0.0.1:8000
```

Docker, published on your own machine only:

```bash
docker build -t starcreed .
docker run -d --name starcreed -p 127.0.0.1:8000:8000 -v starcreed:/data starcreed
docker logs starcreed           # the generated password is printed once
```

The image ships the demo fixtures too, so the demo works inside the container without a token:

```bash
docker run --rm -p 127.0.0.1:8001:8001 starcreed \
  python -m starcreed demo --host 0.0.0.0 --allow-remote --port 8001
```

Open `http://127.0.0.1:8000`, sign in as `admin`, and paste a bot token from [@BotFather](https://t.me/BotFather). Starcreed calls `getMe` to check it, then pages through the bot's whole Star history, 100 transactions per page.

The password is printed once, by whichever command created the login: `demo` and `run` both print it on a fresh data folder. If you lose it, `python -m starcreed passwd` prints a new one. `passwd` is the one command that ignores `STARCREED_PASSWORD`: it takes `--password`, and with no flag it generates a random password and prints it once.

### Install from a release

Every release attaches a wheel and an sdist. The wheel is the app plus the demo fixtures, so you can skip the clone entirely:

```bash
pip install https://github.com/Markoksa/starcreed/releases/download/v1.0.2/starcreed-1.0.2-py3-none-any.whl
python -m starcreed demo        # http://127.0.0.1:8000
```

Swap `demo` for `run` when you want your own bot instead of the sample shop. If you downloaded the file from the release page instead, `pip install starcreed-1.0.2-py3-none-any.whl` from the folder that holds it does the same thing.

### What the bot token can do

A bot token is full control of that bot. Anyone holding it can read the bot's updates, send messages as the bot, change its commands, and read its Star history.

Starcreed uses the token for three read-only calls, `getStarTransactions`, `getMyStarBalance` and `getMe`, and never calls anything that writes. Treat it as a full-control credential anyway: it sits in the database, encrypted with a key file next to it, so keep `data/` private, and if you ever think it leaked, revoke it in @BotFather and paste the new one.

### Exposing it beyond localhost

Starcreed listens on `127.0.0.1` and refuses to bind anything else unless you pass `--allow-remote`. That is deliberate: the page you paste a bot token into should not be reachable from a coffee shop wifi.

If you do want it on a server, put it behind a reverse proxy with TLS (Caddy, nginx, Tailscale, Cloudflare Tunnel), keep the proxy on loopback, and use a long password. `--allow-remote` prints a warning when it starts. The container image passes it because a container has to listen on `0.0.0.0` to be reachable at all; the `-p 127.0.0.1:8000:8000` above keeps that port on your own machine.

## How it works

![Architecture](docs/architecture.svg)

Two sources, both read-only:

1. `getStarTransactions`, paged 100 at a time, on a nightly timer and on the Refresh button. This is where payments, refunds and Fragment withdrawals come from.
2. `successful_payment` updates, only if you forward them. They carry `subscription_expiration_date`, the exact renewal date for a recurring Stars subscription. Without them Starcreed works the term out from `subscription_period`.

Add the forwarding call to whatever already receives your updates:

```python
import httpx

INGEST = "https://your-host/api/ingest/<bot_id>/<secret>"   # Settings -> Payment updates

def forward_update(update: dict) -> None:
    message = update.get("message") or {}
    if "successful_payment" in message or "refunded_payment" in message:
        httpx.post(INGEST, json=update, timeout=5)
```

That URL is a **write credential**: anyone holding it can inject fake payments into your dashboard. Treat it like a password, keep it out of public repos, and rotate it by deleting and re-adding the bot if it leaks. It carries its own secret, so it needs no other auth. Do not point `setWebhook` at it directly unless the bot has no other consumer, or your bot stops receiving updates.

The login throttle counts failed attempts per client IP. Behind a reverse proxy every visitor arrives as the proxy's address, so a stranger's bad guesses can briefly lock you out too.

## The numbers, defined

| Number | How Starcreed computes it |
| --- | --- |
| MRR | Sum over active subscribers of `price × 30 / period days`. A 1,000 Star yearly plan contributes 82.19 a month, the way RevenueCat normalises MRR. |
| Active subscribers | Subscribers whose paid term ends in the future and who are not refunded. |
| Expiring in 7 days | Active subscribers whose term ends within seven days, with the MRR they represent. |
| Refunds | Refund transactions in the window, matched to the payment they reverse by charge id. That term leaves MRR, and the subscriber is rebuilt from the charges that were not refunded, so a later term stays and so does an earlier one that is still running. |
| Churn | Subscribers whose paid term ended inside the window and who have not renewed since, divided by the subscribers active when the window opened. |
| Net | Collected minus refunded, in Stars. |
| MRR movement | Terms that started in the window minus terms that lapsed, in monthly value. |
| Telegram side | Star balance from `getMyStarBalance`, plus Fragment withdrawals split into pending, succeeded and failed, with Fragment's own transaction link. |

## Plans and payloads

A Stars payment arrives with the `invoice_payload` your bot set on the invoice link. Give each plan a payload prefix (`sub_monthly`, `sub_yearly:`, anything) and Starcreed maps payments to plans, longest prefix first. Plans you add later are applied to history immediately, so you can connect the bot first and define plans afterwards.

## Tests

```bash
pip install -r requirements.txt pytest
python -m pytest -q
```

144 tests, all passing, split three ways:

- **Unit**: transaction and update normalisation, plan matching, term building, MRR/churn/expiry/refund maths, password hashing and sessions, the Bot API client against a mocked HTTP transport.
- **API**: every route, including auth, throttling, plan remapping, CSV exports, the ingest endpoint with a wrong secret, and deleting a bot.
- **End to end**: the real server started the way a user starts it, driven over HTTP through connect, sync, plan creation, ingest, export and delete, plus the demo command and a run of the README's own quick start from an empty folder.

CI runs the suite on Ubuntu and Windows, on Python 3.10, 3.11 and 3.12.

## Honest limits

- **Renewal intent is not visible.** Telegram's API does not say whether a subscriber cancelled auto-renew, so Starcreed shows when the term ends, not whether it will renew.
- **Stars have no fiat value in the API.** Every number is in Stars (XTR). If a bot reports another currency in `successful_payment`, it is listed separately; Starcreed does not invent an exchange rate.
- **`getStarTransactions` covers Stars only.** Card or crypto sales through a payment provider need the forwarding path, or a different tool.
- **One login for all bots.** Multiple bots are supported, roles and teams are not.
- **SQLite, single process.** Comfortable to a few hundred thousand transactions. Run one Starcreed instance per database; the nightly pull is a thread inside it.
- **Refund matching** relies on Telegram's rule that a refund reuses the original charge id, so a refund reverses the term that charge created and nothing else.
- **The demo is a snapshot** of a synthetic shop recorded at build time, not live Telegram data.

## Screenshots

| Mobile, dark | Mobile, light |
| --- | --- |
| ![Overview on a phone, dark](docs/screenshots/overview-mobile-dark.png) | ![Overview on a phone, light](docs/screenshots/overview-mobile-light.png) |

Subscribers, desktop:

![Subscribers](docs/screenshots/subscribers-desktop-light.png)

Transactions, desktop:

![Transactions](docs/screenshots/transactions-desktop-light.png)

## Licence

MIT. See [LICENSE](LICENSE).
