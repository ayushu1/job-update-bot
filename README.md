# Job Update Bot for a WhatsApp Channel

Every 30 minutes it checks job sources, picks out new listings and posts one digest per category to your WhatsApp Channel. It runs for free on GitHub Actions.

| Category | Source | Key needed? |
|---|---|---|
| 🏛️ Government jobs | FreeJobAlert RSS | No |
| 💻 Tech / private jobs (India) | Adzuna API | Free key (optional) |
| 🌍 Remote jobs | RemoteOK + We Work Remotely | No |

## Important: how it posts to WhatsApp
Meta's official WhatsApp Business API **cannot post to Channels**. This bot uses **Whapi.Cloud**, a gateway that links to a WhatsApp number the way WhatsApp Web does.
- Use a **separate number** for the bot, not your personal one. Unofficial automation can get a number restricted, so avoid spamming (the defaults are gentle).
- Whapi.Cloud has a free trial. For non-stop posting you'll likely need a paid plan, so check their pricing.

## Setup (about 15 minutes)

1. **Create the WhatsApp Channel** on the bot's number (WhatsApp → Updates → + → New channel).
2. **Connect the number to Whapi.Cloud.** Sign up at whapi.cloud, create a channel and scan the QR code with the bot's WhatsApp (Linked devices). Copy your **API token**.
3. **Find your Channel ID.** In the Whapi dashboard, run `GET /newsletters`. Your channel ID looks like `120363xxxxxxxxxx@newsletter`.
4. **(Optional) Adzuna key** for India private and tech jobs: sign up free at developer.adzuna.com and copy the App ID and App Key.
5. **Make a GitHub repo** (private is fine) and upload all these files, including the `.github` folder.
6. **Add secrets** under Repo → Settings → Secrets and variables → Actions → New repository secret:
   - `WHAPI_TOKEN`
   - `WHATSAPP_CHANNEL` (the `...@newsletter` id)
   - `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` (optional)
7. **Start it.** Go to the Actions tab → *Job Update Bot* → **Run workflow**.
   - The **first run posts nothing on purpose.** It only memorises the current jobs so your channel isn't flooded with hundreds of old ones.
   - Run it once more (or wait 30 minutes), and from then on only fresh jobs get posted.

## Customising (`config.yaml`)
- `include:` posts only jobs containing these words, e.g. `["SSC", "Railway", "Bank"]`
- `exclude:` skips jobs with these words. Government updates already skip results, answer keys and admit cards.
- `max_jobs_per_post:` sets how many jobs go in each digest (default 8). Extra jobs go out in the next run.
- `footer:` is the line added at the end of every post.
- To add another RSS source, add it under a category's `sources:` as `type: rss` with its `url:`.
- To change how often it runs, edit `cron` in `.github/workflows/job-bot.yml`. The time is in UTC, and GitHub may start runs a few minutes late.

## Test without posting
```bash
pip install -r requirements.txt
DRY_RUN=1 python bot.py
```

## How it remembers
Posted job IDs are saved in `seen.json`, and the workflow commits that file back to the repo after every run. Those commits also keep GitHub from pausing the schedule for inactivity.
