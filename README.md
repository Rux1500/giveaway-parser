# Giveaway Parser

![Python](https://img.shields.io/badge/python-3.11+-blue.svg)
![Telethon](https://img.shields.io/badge/Telethon-async-2ca5e0.svg)
![aiogram](https://img.shields.io/badge/aiogram-3-2ca5e0.svg)
![Gemini](https://img.shields.io/badge/AI-Gemini-4285f4.svg)
![License](https://img.shields.io/badge/license-MIT-green.svg)

> **Real-time scoring engine for Telegram giveaways.** Listens to 350+ channels, ranks every drop by reward, odds and legitimacy, summarises with Gemini, and serves a personalised digest.

## What it does

- **Real-time ingest** from 350+ Telegram channels via Telethon, with FloodWait recovery and session rotation.
- **Scoring engine** — every post graded by `(estimated reward, win probability, legitimacy signals, channel reputation)` into a 0-100 score.
- **AI summaries** — Gemini condenses the post into one line a human can act on in 3 seconds.
- **CoinGecko-aware reward valuation** — crypto rewards are converted to USD on the fly so a "1000 PEPE" giveaway and a "$50 USDT" giveaway compare apples to apples.
- **Premium global search** — operators can search across the whole 350-channel firehose with filters (min reward, deadline, type).
- **Operator bot** built on `aiogram 3` for digest delivery, premium upgrades, and reminders before deadlines.

## Architecture

```
Telegram channels (350+)
        │
        │  Telethon listener (async pool, session rotation)
        ▼
   ┌────────────┐
   │  scanner   │ ─── extract structured candidates
   ├────────────┤
   │ ai_analyzer│ ─── Gemini summary + intent classification
   ├────────────┤
   │  analyzer  │ ─── scoring engine (reward × odds × legitimacy)
   ├────────────┤
   │  rates     │ ─── CoinGecko → USD valuation
   ├────────────┤
   │  database  │ ─── SQLite with indexed search
   └─────┬──────┘
         │
         ▼
   ┌──────────────┐                ┌─────────────────────┐
   │  reminder    │                │   aiogram bot UI    │
   │  notifier    │ ◀────────────▶ │   /search /digest   │
   │  batcher     │                │   premium tier      │
   └──────────────┘                └─────────────────────┘
```

## Modules

| File | Role |
|---|---|
| `main.py` | Process orchestrator — boots scanner, listener, bot, reminder loop. |
| `scanner.py` | Round-robin channel polling and message ingest. |
| `monitor.py` | Live Telethon event loop and FloodWait recovery. |
| `ai_analyzer.py` | Gemini prompt + parser for one-line summaries. |
| `analyzer.py` | Scoring engine — reward × odds × legitimacy. |
| `batcher.py` | Coalesces bursts of new posts into digestable batches. |
| `bot_commands.py` / `bot_callbacks.py` | aiogram 3 handlers for the user-facing bot. |
| `database.py` | SQLite schema, indexed search, dedupe. |
| `notifier.py` | Outbound message formatting and rate-limit-safe delivery. |
| `reminder.py` | Pre-deadline pings to subscribers who saved the giveaway. |
| `rates.py` | CoinGecko fetch + cache. |
| `search.py` | Cross-channel global search with filters. |
| `config.py` | Channel registry, scoring weights, Gemini prompts. |

## Why this exists

Hundreds of "giveaway" Telegram channels spam low-value, low-odds, often-fake drops. Finding the few legitimate, high-EV giveaways manually is hopeless. Giveaway Parser replaces that hour-a-day grind with a single AI-scored feed.

## Stack

- **Python 3.11**, async-first
- **Telethon** for channel ingest (user account API)
- **aiogram 3** for the operator bot
- **Gemini** for summaries and intent classification
- **SQLite** with FTS for fast cross-channel search
- **CoinGecko API** for crypto reward valuation

## Privacy

Production deployment uses a private Telegram session not tracked here. The repository ships **no `.env`, no session files, no channel registry**. Drop in your own `config.py` and `.env` (templates inline) to run locally.

## License

MIT.

## Isolated example and regression checks

Text counts accept ungrouped digits or exact thousands groups with ordinary, no-break, or narrow no-break spaces. The Telegram-native media path is unchanged. Parser tests use only the Python standard library; no login, session, or service access is needed.

Run `python -m unittest discover -s tests -v` from the repository root.
