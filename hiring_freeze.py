"""
hiring_freeze.py  —  Poaching Radar Signal 3
Usage:  python hiring_freeze.py
Set:    CRUSTDATA_API_KEY in .env

How it works:
  - Fetches current open job count + headcount via /company/enrich
  - Saves snapshot to hiring_history.json
  - Compares current openings vs 30-day-old snapshot to detect ≥60% drop
  - Saves output to CSV
"""
import os, sys, csv, json, datetime, requests
from dotenv import load_dotenv
load_dotenv()

API_KEY = os.getenv("CRUSTDATA_API_KEY", "")
if not API_KEY:
    sys.exit("✗ Set CRUSTDATA_API_KEY in .env")

HEADERS = {
    "authorization": f"Bearer {API_KEY}",
    "content-type":  "application/json",
    "x-api-version": "2025-11-01",
}

HISTORY_FILE     = "hiring_history.json"
DROP_THRESHOLD   = 0.60   # 60% drop = hiring freeze
WINDOW_DAYS      = 30     # compare current vs 30 days ago

# ── Input ─────────────────────────────────────────────────────────────────────
company_input = input("Enter company name: ").strip()
if not company_input:
    sys.exit("No company name provided.")

# ── Step 1: Identify company ──────────────────────────────────────────────────
print(f"\n[1/3] Identifying '{company_input}' …")
r = requests.post("https://api.crustdata.com/company/identify",
                  headers=HEADERS, json={"names": [company_input]}, timeout=30)
r.raise_for_status()
matches = r.json()[0].get("matches", [])
if not matches:
    sys.exit("✗ Company not found.")

best         = sorted(matches, key=lambda m: m.get("confidence_score", 0), reverse=True)[0]
company_name = best["company_data"]["basic_info"]["name"]
company_id   = int(best["company_data"]["crustdata_company_id"])
print(f"  ✓ {company_name}  (id={company_id})")

# ── Step 2: Fetch hiring + headcount data ─────────────────────────────────────
print(f"\n[2/3] Fetching hiring & headcount data …")
resp = requests.post(
    "https://api.crustdata.com/company/enrich",
    headers=HEADERS,
    json={"crustdata_company_ids": [company_id], "fields": ["hiring", "headcount"]},
    timeout=30,
)
if not resp.ok:
    print(f"  ✗ API error {resp.status_code}: {resp.text[:300]}")
    sys.exit(1)

cd        = resp.json()[0]["matches"][0]["company_data"]
hiring    = cd.get("hiring", {})
headcount = cd.get("headcount", {})

current_openings    = hiring.get("openings_count", 0) or 0
openings_growth_pct = hiring.get("openings_growth_percent", {}) or {}
recent_jobs         = hiring.get("recent_openings", []) or []
headcount_total     = headcount.get("total", 0) or 0
headcount_growth    = (headcount.get("growth_percent") or {}).get("mom", None)

print(f"  ✓ Open roles    : {current_openings}")
print(f"  ✓ Headcount     : {headcount_total:,}")
print(f"  ✓ HC growth MoM : {headcount_growth}%")

# ── Step 3: Load history + compute 30-day delta ───────────────────────────────
print(f"\n[3/3] Computing Signal 3 …")

history = {}
if os.path.exists(HISTORY_FILE):
    with open(HISTORY_FILE) as f:
        history = json.load(f)

today_str    = datetime.date.today().isoformat()
key          = company_name.lower().replace(" ", "_")
past_entries = history.get(key, [])

# Find snapshot closest to 30 days ago
cutoff_30    = datetime.date.today() - datetime.timedelta(days=WINDOW_DAYS)
baseline     = None
for entry in sorted(past_entries, key=lambda x: x["date"]):
    if datetime.date.fromisoformat(entry["date"]) <= cutoff_30:
        baseline = entry
if not baseline and past_entries:
    baseline = sorted(past_entries, key=lambda x: x["date"])[0]

# Save today's snapshot
past_entries.append({
    "date": today_str,
    "openings": current_openings,
    "headcount": headcount_total,
})
# Keep 90 days of history
cutoff_90 = (datetime.date.today() - datetime.timedelta(days=90)).isoformat()
past_entries = [e for e in past_entries if e["date"] >= cutoff_90]
history[key] = sorted(past_entries, key=lambda x: x["date"])
with open(HISTORY_FILE, "w") as f:
    json.dump(history, f, indent=2)

# Compute drop
if baseline:
    prior_openings = baseline["openings"]
    days_apart     = (datetime.date.today() - datetime.date.fromisoformat(baseline["date"])).days
    if prior_openings > 0:
        drop_pct = (prior_openings - current_openings) / prior_openings
    else:
        drop_pct = 0.0
else:
    prior_openings = current_openings
    days_apart     = 0
    drop_pct       = 0.0

# Cross-reference: freeze + headcount declining = not backfilling (worse signal)
headcount_declining = headcount_growth is not None and headcount_growth < 0
freeze_triggered    = drop_pct >= DROP_THRESHOLD
not_backfilling     = freeze_triggered and headcount_declining

# Hiring freeze score (0–100)
freeze_score = min(round(drop_pct * 100, 1), 100)

# ── Output ────────────────────────────────────────────────────────────────────
print("\n" + "═" * 55)
print(f"  🧊 HIRING FREEZE — {company_name.upper()}")
print("═" * 55)
print(f"  Prior openings  ({baseline['date'] if baseline else 'N/A'}) : {prior_openings}")
print(f"  Current openings ({today_str}) : {current_openings}")
print(f"  Drop ({days_apart}d window)              : {drop_pct*100:.1f}%  (trigger ≥ 60%)")
print(f"  Headcount                         : {headcount_total:,}  (MoM: {headcount_growth}%)")
print(f"  Not backfilling                   : {'⚠ YES' if not_backfilling else 'No'}")
print(f"  Freeze score                      : {freeze_score} / 100")
print(f"  Status          : {'🔴 SIGNAL TRIGGERED' if freeze_triggered else '🟢 Below threshold'}")
if not_backfilling:
    print(f"  ⚠  CRITICAL: Freeze + headcount decline = team is shrinking, not replacing")
print("═" * 55)

if recent_jobs:
    print(f"\n  Last open roles ({min(len(recent_jobs), 5)} of {len(recent_jobs)}):")
    for job in recent_jobs[:5]:
        title = job if isinstance(job, str) else job.get("title", str(job))
        print(f"    • {title}")

# ── Save to CSV ───────────────────────────────────────────────────────────────
safe     = "".join(c if c.isalnum() else "_" for c in company_name)
csv_file = f"{safe}_hiring_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"

with open(csv_file, "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=[
        "company", "date", "current_openings", "prior_openings",
        "drop_pct", "window_days", "headcount", "headcount_mom_growth",
        "freeze_triggered", "not_backfilling", "freeze_score",
    ])
    w.writeheader()
    w.writerow({
        "company":            company_name,
        "date":               today_str,
        "current_openings":   current_openings,
        "prior_openings":     prior_openings,
        "drop_pct":           round(drop_pct, 4),
        "window_days":        days_apart,
        "headcount":          headcount_total,
        "headcount_mom_growth": headcount_growth,
        "freeze_triggered":   freeze_triggered,
        "not_backfilling":    not_backfilling,
        "freeze_score":       freeze_score,
    })

print(f"\n  CSV saved to    : {csv_file}")
print(f"  History saved to: {HISTORY_FILE}")
