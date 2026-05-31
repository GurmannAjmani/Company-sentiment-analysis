"""
departure_velocity.py  —  Poaching Radar Signal 1  (v4)
Usage:  python departure_velocity.py
Set:    export CRUSTDATA_API_KEY=your_key
"""

import os, sys, csv, datetime, requests
from dotenv import load_dotenv
load_dotenv()

# ── Config ────────────────────────────────────────────────────────────────────
API_KEY   = os.getenv("CRUSTDATA_API_KEY", "YOUR_API_KEY_HERE")
WINDOW    = 60    # rolling days to look back
THRESHOLD = 4.0   # weighted score that fires the alert

HEADERS = {
    "authorization": f"Bearer {API_KEY}",
    "content-type":  "application/json",
    "x-api-version": "2025-11-01",
}

WEIGHTS = {
    "chief": 3.0, "ceo": 3.0, "cto": 3.0, "coo": 3.0, "cfo": 3.0,
    "vice president": 3.0, " vp ": 3.0, "founder": 3.0, "president": 3.0,
    "director": 1.5, "manager": 1.5, "head of": 1.5,
    "principal": 1.0, "staff": 1.0, "senior": 1.0, "lead": 1.0,
    "engineer": 0.6, "developer": 0.6, "analyst": 0.6, "designer": 0.6,
    "specialist": 0.6, "scientist": 0.6, "product manager": 0.6,
    "junior": 0.3, "associate": 0.3, "intern": 0.3,
    "graduate": 0.3, "trainee": 0.3, "entry": 0.3,
}

LEVEL_WEIGHTS = {
    "C_LEVEL": 3.0, "EXECUTIVE": 3.0, "VP": 3.0, "PARTNER": 3.0,
    "DIRECTOR": 1.5, "MANAGER": 1.5,
    "SENIOR": 1.0, "STAFF": 1.0, "PRINCIPAL": 1.0, "LEAD": 1.0,
    "MID": 0.6, "MID_SENIOR": 0.6,
    "ENTRY": 0.3, "JUNIOR": 0.3, "INTERN": 0.3, "TRAINING": 0.3,
}

TIER_LABEL = {3.0: "VP/C-Suite", 1.5: "Manager/Director",
              1.0: "Senior IC", 0.6: "Mid-level", 0.3: "Junior/Entry"}

# ── Helpers ───────────────────────────────────────────────────────────────────
def parse_date(s):
    """Parse ISO date string robustly, return date or None."""
    if not s:
        return None
    s = str(s)[:10]
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%m-%d-%Y"):
        try:
            return datetime.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None

def years_between(start, end):
    """Compute fractional years between two date objects."""
    if not start or not end:
        return None
    delta = end - start
    return round(delta.days / 365.25, 1)

def find_past_role(past_roles, company_id, company_name):
    """
    Find the best matching past role for a given company.
    Tries crustdata_company_id first, then company_id, then name match.
    Returns the role with the LATEST end_date if multiple matches exist
    (handles people who rejoined the same company).
    """
    candidates = []
    for r in past_roles:
        # Check both possible ID field names
        cid = r.get("crustdata_company_id") or r.get("company_id")
        if cid and int(cid) == company_id:
            candidates.append(r)

    if not candidates:
        # Fallback: name match (case-insensitive, partial)
        cn_lower = company_name.lower()
        for r in past_roles:
            role_co = (r.get("name") or r.get("company_name") or "").lower()
            if cn_lower in role_co or role_co in cn_lower:
                candidates.append(r)

    if not candidates:
        return {}

    # If multiple stints, pick the one with the latest end_date
    def end_key(r):
        d = parse_date(r.get("end_date"))
        return d or datetime.date.min

    return max(candidates, key=end_key)

# ── Input ─────────────────────────────────────────────────────────────────────
if API_KEY == "YOUR_API_KEY_HERE":
    print("⚠  Set CRUSTDATA_API_KEY before running.\n")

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
company_id   = int(best["company_data"]["crustdata_company_id"])
company_name = best["company_data"]["basic_info"]["name"]
print(f"  ✓ {company_name}  (id={company_id})")

# ── Step 2: Fetch departures ──────────────────────────────────────────────────
print(f"\n[2/3] Fetching departures in the last {WINDOW} days …")
cutoff = (datetime.date.today() - datetime.timedelta(days=WINDOW)).isoformat()

payload = {
    "filters": {
        "op": "and",
        "conditions": [
            {
                "field": "experience.employment_details.past.company_id",
                "type":  "=",
                "value": company_id
            },
            {
                "field": "experience.employment_details.end_date",
                "type":  ">",
                "value": cutoff
            },
        ]
    },
    "fields": [
        "basic_profile",
        "experience.employment_details",
        "social_handles",
    ],
    "sorts":  [{"field": "metadata.updated_at", "order": "desc"}],
    "limit":  100,
}

profiles, cursor = [], None
while True:
    if cursor:
        payload["cursor"] = cursor
    resp = requests.post("https://api.crustdata.com/person/search",
                         headers=HEADERS, json=payload, timeout=30)
    if not resp.ok:
        print(f"\n  ✗ API error {resp.status_code}:\n{resp.text}\n")
        sys.exit(1)

    data    = resp.json()
    batch   = data.get("profiles", [])
    profiles.extend(batch)
    cursor  = data.get("next_cursor")
    print(f"  … {len(profiles)} / {data.get('total_count', '?')}")
    if not cursor or not batch or len(profiles) >= 300:
        break

print(f"  ✓ {len(profiles)} profiles fetched")

# ── Step 3: DEBUG — print raw past roles for first 3 profiles ─────────────────
# Remove this block once you're happy with the output
print("\n── DEBUG: raw past role fields for first 3 profiles ──")
for p in profiles[:3]:
    name = p.get("basic_profile", {}).get("name", "?")
    past = p.get("experience", {}).get("employment_details", {}).get("past", [])
    if isinstance(past, dict):
        past = [past]
    print(f"\n  {name}")
    for i, r in enumerate(past[:5]):  # show up to 5 past roles
        cid  = r.get("crustdata_company_id") or r.get("company_id")
        co   = r.get("name") or r.get("company_name", "?")
        titl = r.get("title", "?")
        sd   = r.get("start_date", "?")
        ed   = r.get("end_date", "?")
        yrs  = r.get("years_at_company_raw", "?")
        print(f"    [{i}] id={cid}  co={co}  title={titl}  {sd}→{ed}  yrs={yrs}")
print("\n── END DEBUG ──\n")

# ── Step 4: Process profiles ──────────────────────────────────────────────────
print(f"[3/3] Processing …")
today       = datetime.date.today()
cutoff_date = today - datetime.timedelta(days=WINDOW)
rows        = []

for p in profiles:
    bp  = p.get("basic_profile", {})
    sh  = p.get("social_handles", {})
    emp = p.get("experience", {}).get("employment_details", {})

    name          = bp.get("name", "")
    current_title = bp.get("current_title") or bp.get("headline", "")
    loc           = bp.get("location", {})
    location      = (loc.get("full_location") or loc.get("city", "")) if isinstance(loc, dict) else str(loc)
    department    = (bp.get("normalized_title") or {}).get("department", "")
    linkedin_url  = (sh.get("professional_network_identifier") or {}).get("profile_url", "")

    past_roles = emp.get("past", [])
    if isinstance(past_roles, dict):
        past_roles = [past_roles]

    past_role = find_past_role(past_roles, company_id, company_name)

    role_title    = past_role.get("title") or current_title
    seniority_lvl = past_role.get("seniority_level", "")

    # Departure date — end_date of matched past role
    departure_date_raw = past_role.get("end_date", "")
    departure_date     = str(departure_date_raw or "")[:10]
    dep_date_obj       = parse_date(departure_date)

    # Client-side date guard
    if dep_date_obj and dep_date_obj < cutoff_date:
        continue

    # Years at company — compute from dates if raw field is 0 or missing
    yrs_raw    = past_role.get("years_at_company_raw")
    start_obj  = parse_date(past_role.get("start_date"))
    end_obj    = dep_date_obj or today

    if yrs_raw and float(yrs_raw) > 0:
        years_at_co = yrs_raw
    else:
        years_at_co = years_between(start_obj, end_obj) or ""

    # Seniority weight
    t      = " " + (role_title or "").lower() + " "
    weight = next((w for kw, w in WEIGHTS.items() if kw in t),
                  LEVEL_WEIGHTS.get((seniority_lvl or "").upper(), 0.2))
    tier   = TIER_LABEL.get(weight, "Unknown")

    days_since = (today - dep_date_obj).days if dep_date_obj else ""

    rows.append({
        "name":                 name,
        "past_role_title":      role_title,
        "current_title":        current_title,
        "seniority":            seniority_lvl,
        "tier":                 tier,
        "department":           department,
        "location":             location,
        "linkedin_url":         linkedin_url,
        "departure_date":       departure_date,
        "years_at_company":     years_at_co,
        "seniority_weight":     weight,
        "weighted_score":       round(weight, 2),
        "days_since_departure": days_since,
        "company":              company_name,
    })

# ── Write CSV ─────────────────────────────────────────────────────────────────
safe     = "".join(c if c.isalnum() else "_" for c in company_name)
csv_file = f"{safe}_departures_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
FIELDS   = ["name","past_role_title","current_title","seniority","tier","department",
            "location","linkedin_url","departure_date","years_at_company",
            "seniority_weight","weighted_score","days_since_departure","company"]

with open(csv_file, "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=FIELDS)
    w.writeheader()
    w.writerows(rows)

# ── Summary ───────────────────────────────────────────────────────────────────
score       = sum(r["weighted_score"] for r in rows)
tier_counts = {}
for r in rows:
    tier_counts[r["tier"]] = tier_counts.get(r["tier"], 0) + 1

print("\n" + "═" * 55)
print(f"  🚨 DEPARTURE VELOCITY — {company_name.upper()}")
print("═" * 55)
print(f"  Window         : Last {WINDOW} days")
print(f"  Total exits    : {len(rows)}")
for t in ["VP/C-Suite","Manager/Director","Senior IC","Mid-level","Junior/Entry","Unknown"]:
    if tier_counts.get(t):
        print(f"    {t:<22}: {tier_counts[t]}")
print(f"  Weighted score : {score:.2f}  (trigger ≥ {THRESHOLD})")
print(f"  Status         : {'🔴 SIGNAL TRIGGERED' if score >= THRESHOLD else '🟢 Below threshold'}")
print(f"\n  CSV            : {csv_file}")
print("═" * 55)

if rows:
    print("\nTop departures:")
    for r in sorted(rows, key=lambda x: x["seniority_weight"], reverse=True)[:10]:
        days_lbl = f"{r['days_since_departure']}d ago" if r["days_since_departure"] != "" else "?"
        yrs_lbl  = f"{r['years_at_company']}y" if r["years_at_company"] != "" else "?"
        print(f"  • {r['name']:<26} {r['past_role_title']:<35} [{r['tier']}]  {yrs_lbl} tenure  {days_lbl}")