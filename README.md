# Poaching Radar

Real-time talent intelligence — identify fracturing engineering teams before anyone else.



## Signals Implemented

| Signal | Weight | Script | Status |
|--------|--------|--------|--------|
| Departure Velocity | 35% | `departure_velocity.py` | Done |
| Sentiment Collapse | 25% | `sentiment_collapse.py` | Done |
| Hiring Freeze | 20% | `hiring_freeze.py` | Done |


---

## Setup

### 1. Create environment

```bash
git clone <repo>
cd cd
uv venv
.venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Configure `.env`

```env
CRUSTDATA_API_KEY=your_crustdata_key_here
GROQ_API_KEY=your_groq_key_here
```

Get a Crustdata API key at [crustdata.com](https://crustdata.com/demo).
Get a free Groq API key at [console.groq.com](https://console.groq.com).

### 3. Run a signal

```bash
python departure_velocity.py
python sentiment_collapse.py
python hiring_freeze.py
```

Each script prompts `Enter company name:` — type any company (e.g. `Vercel`, `Oracle`).

---

## Scripts

### `departure_velocity.py` — Signal 1 (35%)

Detects senior and junior employees leaving within a rolling 60-day window.

**API calls:**
1. `POST /company/identify` — resolves company name to Crustdata ID
2. `POST /person/search` — finds people whose past role at this company ended within 60 days

**Seniority weights:**

| Tier | Examples | Weight |
|------|----------|--------|
| VP / C-Suite | CEO, CTO, Founder, VP | 3.0 |
| Manager / Director | Director, Manager, Head of | 1.5 |
| Senior IC | Senior, Staff, Principal, Lead | 1.0 |
| Mid-level | Engineer, Analyst, Designer | 0.6 |
| Junior / Entry | Junior, Intern, Associate | 0.3 |

Trigger: weighted departure score >= 4.0

**Output CSV columns:** `name`, `past_role_title`, `current_title`, `tier`, `seniority_weight`, `departure_date`, `days_since_departure`, `years_at_company`, `linkedin_url`, `department`, `location`, `company`

---

### `sentiment_collapse.py` — Signal 2 (25%)

Detects declining employee sentiment by combining Glassdoor ratings with LLM analysis of recent web chatter.

**API calls:**
1. `POST /company/identify` — get company ID
2. `POST /company/enrich` with `employee_reviews` — current ratings
3. `POST /web/search/live` x3 — recent Glassdoor/Blind/news snippets (last 60 days)
4. Groq `llama-3.3-70b` — analyzes snippets for red flags

**Score formula:**
```
Sentiment Score = (LLM score * 0.5) + (rating_drop * 20 * 0.5)
```

Triggers if: LLM score >= 60, or rating drop >= 0.4 pts, or 3+ red flag keywords found.

**Rating history:** Saves a snapshot to `sentiment_history.json` on every run. The 60-day rating delta populates once enough history exists — run weekly for best results.

**Red flags watched:** `layoffs`, `toxic`, `restructure`, `chaos`, `leadership`, `burned out`, `micromanagement`, `no growth`, `disorganized`

---

### `hiring_freeze.py` — Signal 3 (20%)

Detects silent hiring freezes by tracking open job posting counts over time.

**API calls:**
1. `POST /company/identify` — resolve company
2. `POST /company/enrich` with `hiring` + `headcount` — current open roles and headcount

**Logic:**
- Saves a snapshot of open role count to `hiring_history.json`
- Compares current count against the 30-day-old snapshot
- If headcount MoM is also declining: flags as "not backfilling" (critical)

Trigger: open postings drop >= 60% vs 30-day snapshot

**Output CSV columns:** `company`, `date`, `current_openings`, `prior_openings`, `drop_pct`, `window_days`, `headcount`, `headcount_mom_growth`, `freeze_triggered`, `not_backfilling`, `freeze_score`

---

## History Files

| File | Used by | Contents |
|------|---------|----------|
| `sentiment_history.json` | Signal 2 | Weekly rating snapshots per company |
| `hiring_history.json` | Signal 3 | Job posting count snapshots per company |

Both are auto-generated. The longer you run, the more accurate the deltas.

---

## Tech Stack

| Layer | Tool |
|-------|------|
| Language | Python 3.13 |
| Package manager | uv |
| Data API | Crustdata |
| LLM | Groq (llama-3.3-70b-versatile) |
| Output | CSV + JSON history files |
| Config | .env via python-dotenv |

---

## File Structure

```
cd/
├── departure_velocity.py    # Signal 1 — who left recently
├── sentiment_collapse.py    # Signal 2 — are employees unhappy
├── hiring_freeze.py         # Signal 3 — are they still hiring
├── sentiment_history.json   # rating snapshots (auto-generated)
├── hiring_history.json      # job posting snapshots (auto-generated)
├── requirements.txt
├── .env                     # API keys (never commit)
└── poaching_radar.md        # full product spec and signal weights
```
