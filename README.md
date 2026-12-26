# Auto-Post & Content Rewards Hub

Upload a video **once**, automatically publish it to **YouTube Shorts, Facebook Reels, Instagram Reels, and TikTok**, capture every live link, and queue them for **Content Rewards** submission — online **or** offline.

## Quick Start (Windows)

Double-click `start.bat` (or run from terminal):

```powershell
cd C:\Users\HIFJUR\.gemini\antigravity\scratch\auto-post-rewards
copy .env.example .env
python -m uvicorn app.main:app --host 127.0.0.1 --port 8787
```

Open **http://127.0.0.1:8787**.

By default, `.env` starts with `DRY_RUN=true`, so you can immediately upload any video and test the entire workflow (queue → post → link collection → JSON/CSV export → mark submitted) with zero API keys.

---

## How "Online or Offline" Works

1. **No internet right now (local offline queue):**
   - Upload through the web dashboard **or** drop a video directly into `./inbox/`.
   - Optional: drop a matching `<same-name>.json` file (see `inbox_example_metadata.json`) for title, caption, hashtags, platforms, campaign name, and Content Rewards URL.
   - When internet is unavailable, live jobs are stored safely as `offline_waiting` in SQLite (`data/queue.db`) and **automatically resume & publish** when internet returns.
2. **Your PC is turned off (24/7 cloud mode):**
   - Deploy this folder to any VPS / cloud server with Docker:
     ```bash
     cp .env.example .env
     # edit .env with your API keys and DRY_RUN=false
     docker compose up -d --build
     ```
   - Upload from your phone/browser once, shut your PC off, and the server posts everything and sends the live links to your **Telegram** or **Discord**!

---

## Going Live with Social Media APIs

Edit `.env` and set `DRY_RUN=false`:

| Platform | Required `.env` Keys | Notes |
| :--- | :--- | :--- |
| **YouTube Shorts** | `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, `YOUTUBE_REFRESH_TOKEN` | Google Cloud OAuth2 (`youtube.upload` scope). Auto-adds `#Shorts`. |
| **Facebook Reels** | `FACEBOOK_PAGE_ID`, `FACEBOOK_PAGE_ACCESS_TOKEN` | Meta Graph API 3-phase `video_reels` upload. |
| **Instagram Reels** | `INSTAGRAM_USER_ID`, `INSTAGRAM_ACCESS_TOKEN`, `PUBLIC_BASE_URL` | Requires Business/Creator account + public URL so Meta can fetch `/media/{id}`. |
| **TikTok** | `TIKTOK_ACCESS_TOKEN` | Content Posting API v2 (`video.publish` scope). Unaudited apps post as `SELF_ONLY` until approved. |

---

## Content Rewards Link Hub

Every posted video URL is automatically saved to:
- SQLite database (`data/queue.db`)
- JSON export (`data/posted_links.json`)
- CSV export (`data/posted_links.csv`)

From the dashboard you can **Copy Link**, **Open Campaign**, and **Mark Submitted**. If your rewards platform exposes an official API/webhook (no anti-bot bypass), set `REWARDS_WEBHOOK_URL` (and optional `REWARDS_WEBHOOK_SECRET`) in `.env` to auto-submit live links.

You can also connect `DISCORD_WEBHOOK_URL`, `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`, or `ON_POST_WEBHOOK_URL` (for n8n / Make / Zapier / Google Sheets) to receive every posted URL immediately.
