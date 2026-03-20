# BotEPU

Telegram bot that monitors the EPU student portal (sinhvien.epu.edu.vn) for schedule changes, grade updates, and sends class reminders.

## Features

- Checks portal 4x/day (morning, noon, afternoon, evening)
- Notifies on schedule changes via Telegram group topics
- Notifies on grade updates
- Sends 30-min-before-class reminders, auto-deletes after class
- CAPTCHA solving via Tesseract OCR
- Only notifies on changes (no spam)

## Setup

1. Copy `.env.example` to `.env` and fill in credentials
2. Create a Telegram bot via @BotFather, get the token
3. Create a group with topics enabled, add the bot as admin
4. Get group ID and thread IDs for each topic

## Run with Docker

```bash
docker compose up -d
```

## Run locally

```bash
pip install -r requirements.txt
apt install tesseract-ocr  # Linux
python -m src.main
```

## Bot Commands

- `/status` — Show bot health
- `/check` — Trigger immediate portal check

## Project Structure

```
src/
  config.py          # Environment config loader
  database.py        # SQLite operations
  scraper.py         # EPU portal login + scraping
  crypto_utils.py    # AES password encryption
  captcha_solver.py  # Tesseract OCR for CAPTCHA
  notifier.py        # Telegram message formatting
  scheduler.py       # Job scheduling (PTB JobQueue)
  bot.py             # Bot setup + command handlers
  main.py            # Entry point
```
