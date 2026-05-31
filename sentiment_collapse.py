"""
sentiment_collapse.py  —  Poaching Radar Signal 2  (v2)
Uses Crustdata social posts API to fetch real post text,
then runs Groq LLM to do actual sentiment analysis.

Usage:  python sentiment_collapse.py
Set in .env:
    CRUSTDATA_API_KEY=...
    GROQ_API_KEY=...
"""

import os, sys, json, datetime, requests
from dotenv import load_dotenv
load_dotenv()

CRUSTDATA_KEY = os.getenv("CRUSTDATA_API_KEY", "")
GROQ_KEY      = os.getenv("GROQ_API_KEY", "")

if not CRUSTDATA_KEY:
    sys.exit("✗ Set CRUSTDATA_API_KEY in .env")
if not GROQ_KEY:
    sys.exit("✗ Set GROQ_API_KEY in .env")

CRUSTDATA_HEADERS = {
    "authorization": f"Bearer {CRUSTDATA_KEY}",
    "content-type":  "application/json",
    "x-api-version": "2025-11-01",
}
GROQ_HEADERS = {
    "authorization": f"Bearer {GROQ_KEY}",
    "content-type":  "application/json",
}

HISTORY_FILE          = "sentiment_history.json"
RATING_DROP_THRESHOLD = 0.4
KEYWORD_SPIKE_FACTOR  = 2.5
RED_FLAGS = ["layoffs", "toxic", "restructure", "chaos", "leadership", "direction",
             "pivoting", "leaving", "culture", "burned out", "micromanagement",
             "underpaid", "no growth", "politics", "disorganized"]

# ── Input ─────────────────────────────────────────────────────────────────────
company_input = input("Enter company name: ").strip()
if not company_input:
    sys.exit("No company name provided.")

# ── Step 1: Identify company → get linkedin URL ───────────────────────────────
print(f"\n[1/4] Identifying '{company_input}' …")
r = requests.post(
    "https://api.crustdata.com/company/identify",
    headers=CRUSTDATA_HEADERS,
    json={"names": [company_input]},
    timeout=30,
)
r.raise_for_status()
matches = r.json()[0].get("matches", [])
if not matches:
    sys.exit("✗ Company not found.")

best         = sorted(matches, key=lambda m: m.get("confidence_score", 0), reverse=True)[0]
company_name = best["company_data"]["basic_info"]["name"]
company_id   = int(best["company_data"]["crustdata_company_id"])
linkedin_url = best["company_data"]["basic_info"].get("professional_network_url", "")
print(f"  ✓ {company_name}  (id={company_id})")
print(f"  ✓ LinkedIn: {linkedin_url}")

# ── Step 2: Fetch employee review ratings (for numeric score) ─────────────────
print(f"\n[2/4] Fetching review ratings …")
enrich_resp = requests.post(
    "https://api.crustdata.com/company/enrich",
    headers=CRUSTDATA_HEADERS,
    json={
        "crustdata_company_ids": [company_id],
        "fields": ["basic_info", "employee_reviews"]
    },
    timeout=30,
)
overall_rating = None
total_reviews  = 0
culture_rating = None
work_life      = None
senior_mgmt    = None

if enrich_resp.ok:
    enrich_data = enrich_resp.json()
    try:
        cd  = enrich_data[0]["matches"][0]["company_data"]
        rev = cd.get("employee_reviews", {})

        # overall_rating can be float OR dict depending on data
        raw_overall = rev.get("overall_rating")
        if isinstance(raw_overall, dict):
            overall_rating = float(raw_overall.get("rating") or raw_overall.get("value") or 0)
            total_reviews  = raw_overall.get("total_count") or raw_overall.get("count") or 0
        elif raw_overall is not None:
            overall_rating = float(raw_overall)

        def safe_float(val):
            if isinstance(val, dict):
                return float(val.get("rating") or val.get("value") or 0) or None
            return float(val) if val else None

        culture_rating = safe_float(rev.get("culture_and_values_rating"))
        work_life      = safe_float(rev.get("work_life_balance_rating"))
        senior_mgmt    = safe_float(rev.get("senior_management_rating"))

        print(f"  ✓ Overall: {overall_rating}/5.0  |  {total_reviews:,} reviews")
    except Exception as e:
        print(f"  ⚠ Could not parse review data: {e}")
else:
    print(f"  ⚠ Review fetch failed ({enrich_resp.status_code}) — continuing without rating")

# ── Step 3: Web search for recent employee sentiment (last 60 days) ───────────
# Uses Crustdata /web/search/live to find news, reviews, and chatter
print(f"\n[3/4] Searching recent employee sentiment (last 60 days) …")

since_date = (datetime.date.today() - datetime.timedelta(days=60)).isoformat()
search_queries = [
    f"{company_name} employees layoffs culture 2025",
    f"{company_name} glassdoor reviews toxic leadership",
    f"site:glassdoor.com OR site:blind.app {company_name} review",
]

web_texts = []
for query in search_queries:
    ws_resp = requests.post(
        "https://api.crustdata.com/web/search/live",
        headers=CRUSTDATA_HEADERS,
        json={"query": query, "count": 5},
        timeout=30,
    )
    if ws_resp.ok:
        results = ws_resp.json()
        items = results if isinstance(results, list) else results.get("results", [])
        for item in items:
            snippet = item.get("snippet") or item.get("description") or item.get("content") or ""
            title   = item.get("title", "")
            if snippet or title:
                web_texts.append(f"{title}: {snippet}".strip()[:600])
    else:
        print(f"  ⚠ Search failed for '{query[:40]}…' ({ws_resp.status_code})")

posts = web_texts   # reuse same variable so rest of script is unchanged
print(f"  ✓ {len(web_texts)} web snippets collected")

# ── Step 4: Groq LLM sentiment analysis ───────────────────────────────────────
print(f"\n[4/4] Running Groq sentiment analysis …")

# posts is a list of plain strings (web snippets) — use directly
post_texts = [p for p in posts if isinstance(p, str) and len(p.strip()) > 20]

groq_result = None
keyword_hits = {}
sentiment_score_llm = None

if post_texts:
    corpus = "\n\n---\n\n".join(post_texts[:20])   # send up to 20 posts

    system_prompt = """You are a talent intelligence analyst. You analyze company 
social media posts to detect early signs of organizational instability that would 
make employees likely to leave.

Respond ONLY with a valid JSON object — no markdown, no explanation. Format:
{
  "sentiment_score": <0-100, where 0=very positive/stable, 100=very negative/fracturing>,
  "overall_tone": "<positive|neutral|negative|alarming>",
  "red_flag_keywords_found": ["<keyword>", ...],
  "red_flag_count": <integer>,
  "key_themes": ["<theme1>", "<theme2>", ...],
  "instability_signals": ["<signal1>", ...],
  "recruiter_summary": "<2-sentence summary of what a recruiter should know>",
  "confidence": "<low|medium|high>"
}"""

    user_prompt = f"""Analyze these recent LinkedIn posts from {company_name} employees and/or the company page.
Look for signals of: layoffs, leadership chaos, culture deterioration, burnout, restructuring, 
direction uncertainty, toxic environment, exodus of talent.

Watch specifically for these red flag keywords: {', '.join(RED_FLAGS)}

POSTS:
{corpus}"""

    groq_resp = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers=GROQ_HEADERS,
        json={
            "model":       "llama-3.3-70b-versatile",
            "messages":    [
                {"role": "system", "content": system_prompt},
                {"role": "user",   "content": user_prompt},
            ],
            "temperature": 0.1,
            "max_tokens":  600,
        },
        timeout=30,
    )

    if groq_resp.ok:
        raw = groq_resp.json()["choices"][0]["message"]["content"].strip()
        # Strip markdown fences if present
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        try:
            groq_result = json.loads(raw)
            sentiment_score_llm = groq_result.get("sentiment_score", 0)
            for kw in (groq_result.get("red_flag_keywords_found") or []):
                keyword_hits[kw] = keyword_hits.get(kw, 0) + 1
            print(f"  ✓ LLM analysis complete — tone: {groq_result.get('overall_tone', '?')}")
        except json.JSONDecodeError:
            print(f"  ⚠ Could not parse Groq response as JSON: {raw[:200]}")
    else:
        print(f"  ✗ Groq error {groq_resp.status_code}: {groq_resp.text[:300]}")
else:
    print(f"  ℹ No post text available — skipping LLM analysis")

# ── Compute final Signal 2 score ──────────────────────────────────────────────
# Load history for rating delta
history = {}
if os.path.exists(HISTORY_FILE):
    with open(HISTORY_FILE) as f:
        history = json.load(f)

today_str    = datetime.date.today().isoformat()
key          = company_name.lower().replace(" ", "_")
past_entries = history.get(key, [])

cutoff_60    = datetime.date.today() - datetime.timedelta(days=60)
baseline_entry = None
for entry in sorted(past_entries, key=lambda x: x["date"]):
    if datetime.date.fromisoformat(entry["date"]) <= cutoff_60:
        baseline_entry = entry

if not baseline_entry and past_entries:
    baseline_entry = sorted(past_entries, key=lambda x: x["date"])[0]

if overall_rating is not None:
    past_entries.append({"date": today_str, "overall_rating": overall_rating})
    past_entries = [e for e in past_entries
                    if e["date"] >= (datetime.date.today() - datetime.timedelta(days=90)).isoformat()]
    history[key] = sorted(past_entries, key=lambda x: x["date"])
    with open(HISTORY_FILE, "w") as f:
        json.dump(history, f, indent=2)

baseline_rating = baseline_entry["overall_rating"] if baseline_entry and overall_rating else (overall_rating or 0)
baseline_date   = baseline_entry["date"] if baseline_entry else today_str
days_apart      = (datetime.date.today() - datetime.date.fromisoformat(baseline_date)).days

rating_drop = max(round((baseline_rating or 0) - (overall_rating or 0), 2), 0)

# Combine: 50% weight to LLM sentiment, 50% to rating drop
if sentiment_score_llm is not None and overall_rating is not None:
    final_sentiment_score = round((sentiment_score_llm * 0.5) + (min(rating_drop * 20, 100) * 0.5), 1)
elif sentiment_score_llm is not None:
    final_sentiment_score = float(sentiment_score_llm)
elif overall_rating is not None:
    final_sentiment_score = min(round(rating_drop * 20, 1), 100)
else:
    final_sentiment_score = 0.0

signal_triggered = (rating_drop >= RATING_DROP_THRESHOLD or
                    (sentiment_score_llm or 0) >= 60 or
                    len(keyword_hits) >= 3)

# ── Output ────────────────────────────────────────────────────────────────────
print("\n" + "═" * 60)
print(f"  🧠 SENTIMENT COLLAPSE — {company_name.upper()}")
print("═" * 60)

if overall_rating:
    print(f"  Overall rating ({baseline_date}) : {baseline_rating:.2f} → {overall_rating:.2f} / 5.0")
    print(f"  Rating drop ({days_apart}d window)     : {rating_drop:+.2f}  (trigger ≥ {RATING_DROP_THRESHOLD})")
    print(f"  Culture rating                  : {culture_rating or 'N/A'}")
    print(f"  Work-life balance               : {work_life or 'N/A'}")
    print(f"  Senior management               : {senior_mgmt or 'N/A'}")
    print(f"  Total reviews                   : {total_reviews:,}")
else:
    print(f"  Rating data                     : Not available")

print(f"")
print(f"  Posts analysed                  : {len(post_texts)}")

if groq_result:
    print(f"  LLM sentiment score             : {sentiment_score_llm} / 100")
    print(f"  Overall tone                    : {groq_result.get('overall_tone', 'N/A')}")
    print(f"  Confidence                      : {groq_result.get('confidence', 'N/A')}")
    themes = groq_result.get("key_themes") or []
    if themes:
        print(f"  Key themes                      : {', '.join(themes[:4])}")
    signals = groq_result.get("instability_signals") or []
    if signals:
        print(f"  Instability signals             :")
        for s in signals[:4]:
            print(f"    ⚠ {s}")
    red_flags_found = groq_result.get("red_flag_keywords_found") or []
    if red_flags_found:
        print(f"  Red flags found                 : {', '.join(red_flags_found)}")
    summary = groq_result.get("recruiter_summary", "")
    if summary:
        print(f"\n  💬 Recruiter summary:")
        # Word-wrap at 55 chars
        words = summary.split()
        line = "     "
        for w in words:
            if len(line) + len(w) + 1 > 58:
                print(line)
                line = "     " + w
            else:
                line += " " + w
        if line.strip():
            print(line)
else:
    print(f"  LLM sentiment score             : N/A (no posts or API error)")

print(f"")
print(f"  ── FINAL ────────────────────────────────────────────")
print(f"  Sentiment score (Signal 2)      : {final_sentiment_score} / 100")
print(f"  Status                          : {'🔴 SIGNAL TRIGGERED' if signal_triggered else '🟢 Below threshold'}")
print("═" * 60)
print(f"\n  History saved to: {HISTORY_FILE}")