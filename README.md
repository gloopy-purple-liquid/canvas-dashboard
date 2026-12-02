# Canvas Dashboard

A faster, cleaner view of your Canvas LMS assignments and schedule. Designed for parent/observer accounts — shows today's class schedule with Zoom links, assignments due with submission status and grades, and overdue work that still needs to be submitted.

It also runs a simple **daily checklist flow**:

1. Each morning the app drafts the student's day from Canvas (live classes, homepage tasks, assignments due).
2. A parent opens **`/review`** on their phone, adds anything the parser missed (every addition is logged to `misses.jsonl` to help improve the parser), and taps **Send to student**.
3. The student sees only the checked list at **`/`** — a calm checklist with a "N things left, then you're done" finish line and Join buttons near class time. **`/print`** renders the same list as a paper checklist.
4. Optional Home Assistant notifications: "list ready" and a deadline nudge for parents, and class-time prompts for the student.

| Route | Who | What |
|---|---|---|
| `/` | student | today's published checklist |
| `/review` | parent (PIN) | check, add, edit, publish the day's list |
| `/print` | parent (PIN) | printable checklist |
| `/dashboard` | parent | the original Canvas dashboard |

## Quick start (Docker)

```bash
docker run -d \
  -p 5001:5001 \
  -e CANVAS_BASE_URL=https://yourschool.instructure.com \
  -e CANVAS_TOKEN=your_token_here \
  -v canvas-dashboard-data:/config \
  --name canvas-dashboard \
  ghcr.io/gloopy-purple-liquid/canvas-dashboard:latest
```

Then open [http://localhost:5001](http://localhost:5001).

## Environment variables

| Variable | Required | Description |
|---|---|---|
| `CANVAS_BASE_URL` | Yes | Your school's Canvas URL, e.g. `https://school.instructure.com` |
| `CANVAS_TOKEN` | Yes | Canvas API access token (see below) |
| `PORT` | No | Port to listen on (default: `5001`) |
| `REVIEW_PIN` | Recommended | PIN for `/review` and `/print`. If unset, those pages are open. |
| `SECRET_KEY` | Recommended | Signs the parent login cookie. Set a long random string so logins survive restarts. |
| `TZ_NAME` | No | Local timezone (default `America/Los_Angeles`) |
| `HA_URL` / `HA_TOKEN` | No | Home Assistant URL and long-lived token. Enables notifications. |
| `HA_PARENT_NOTIFY` | No | Comma-separated notify services for parents, e.g. `mobile_app_parent_phone` |
| `HA_STUDENT_NOTIFY` | No | Notify service for the student's device. Leave empty to send no student notifications. |
| `PUBLIC_URL` | No | Base URL used in notification links, e.g. `http://192.168.1.10:5001` |
| `DRAFT_TIME` / `CHECK_DEADLINE` | No | `HH:MM`, defaults `06:30` / `08:30` |
| `CLASS_LEAD_MIN` | No | Minutes before class to prompt the student (default `5`) |

Display names are optional and live in `/config/settings.json`, e.g. `{"student_name": "Sam", "pet_name": ""}`.

Keep the container at **one gunicorn worker** (the default in the Dockerfile): the notification scheduler runs as a thread in that worker.

## Getting a Canvas API token

1. Log in to Canvas
2. Go to **Account → Settings**
3. Scroll to **Approved Integrations** and click **+ New Access Token**
4. Give it a name and click **Generate Token**
5. Copy the token — you won't be able to see it again

Works with both student and parent/observer accounts. Observer accounts automatically resolve to the observed student's submissions and missing assignments.

## Persisting data

Hidden courses and assignments, daily drafts, published lists, check-offs, the miss log and `settings.json` all live in `/config` inside the container. Mount a volume to keep them across restarts:

```bash
# Named volume (recommended)
-v canvas-dashboard-data:/config

# Or bind mount to a local directory
-v /path/to/local/dir:/config
```

Without a volume, all of this resets when the container restarts.

## Building locally

```bash
docker build -t canvas-dashboard .
docker run -d \
  -p 5001:5001 \
  -e CANVAS_BASE_URL=https://yourschool.instructure.com \
  -e CANVAS_TOKEN=your_token_here \
  ghcr.io/gloopy-purple-liquid/canvas-dashboard:latest
```

## Running without Docker

Requires Python 3.10+.

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# Create a .env file
echo "CANVAS_BASE_URL=https://yourschool.instructure.com" > .env
echo "CANVAS_TOKEN=your_token_here" >> .env

python app.py
```

## Running tests

```bash
source venv/bin/activate
pytest tests/
```
