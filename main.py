import os, json, re
import requests
from bs4 import BeautifulSoup
from openai import OpenAI
from ics import Calendar, Event
from dateutil import parser as dtparser

client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

EVENT_PAGES = [
    # Put your campus event/calendar URLs here:
    "https://semo.edu/events/",
]

FOOD_HINTS = [
    "free food", "food provided", "refreshments", "snacks", "pizza", "lunch",
    "dinner", "breakfast", "catering", "donuts", "cookies", "boba", "tacos",
    "meal provided", "will be served"
]

def fetch(url: str) -> str:
    r = requests.get(url, timeout=25, headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    return r.text

def html_to_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    # Keep links visible-ish
    text = soup.get_text("\n", strip=True)
    # Collapse excessive whitespace
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text

def ai_extract_events(page_text: str, source_url: str) -> list[dict]:
    schema = """
Return ONLY valid JSON: an array of events.
Each event must have:
- title: string
- start: ISO 8601 datetime (include timezone if known; if not, omit timezone)
- end: ISO 8601 datetime or null if unknown
- location: string or null
- description: string (include free food details if mentioned)
- url: string (best link; default to source_url if unsure)
- free_food_likelihood: number 0..1
- evidence: short string excerpt proving food mention (or empty)
Rules:
- If date/time is unclear, omit the event.
- Prefer events happening in the future.
"""
    prompt = f"""
You are extracting campus events from webpage text.

source_url: {source_url}

{schema}

Webpage text:
{page_text[:14000]}
"""
    resp = client.responses.create(
        model="gpt-4.1-mini",
        input=prompt,
    )
    out = resp.output_text.strip()
    events = json.loads(out)
    if not isinstance(events, list):
        return []
    # Ensure url fallback
    for e in events:
        if not e.get("url"):
            e["url"] = source_url
    return events

def keyword_boost(event: dict) -> float:
    blob = " ".join([
        str(event.get("title","")),
        str(event.get("description","")),
        str(event.get("evidence","")),
    ]).lower()
    hits = sum(1 for k in FOOD_HINTS if k in blob)
    # Boost probability a bit if keywords hit
    base = float(event.get("free_food_likelihood", 0) or 0)
    return min(1.0, base + 0.08 * min(hits, 5))

def to_ics(events: list[dict], out_path: str = "free_food_events.ics"):
    cal = Calendar()
    for e in events:
        ev = Event()
        ev.name = e["title"]
        ev.begin = dtparser.parse(e["start"])
        if e.get("end"):
            ev.end = dtparser.parse(e["end"])
        ev.location = e.get("location") or ""
        desc = (e.get("description") or "").strip()
        ev.description = f"{desc}\n\nLink: {e.get('url','')}".strip()
        cal.events.add(ev)
    with open(out_path, "w", encoding="utf-8") as f:
        f.writelines(cal.serialize_iter())

def main():
    all_events = []
    for url in EVENT_PAGES:
        html = fetch(url)
        text = html_to_text(html)
        extracted = ai_extract_events(text, url)
        all_events.extend(extracted)

    # Filter for likely free food
    kept = []
    for e in all_events:
        try:
            score = keyword_boost(e)
            if score >= 0.6:   # threshold you can tune
                e["_score"] = score
                kept.append(e)
        except Exception:
            continue

    # Deduplicate by title+start
    seen = set()
    unique = []
    for e in sorted(kept, key=lambda x: x.get("_score", 0), reverse=True):
        key = (e.get("title","").strip().lower(), e.get("start"))
        if key in seen:
            continue
        seen.add(key)
        unique.append(e)

    print(f"Found {len(unique)} likely free-food events.")
    to_ics(unique, "free_food_events.ics")
    print("Wrote: free_food_events.ics (import into Google Calendar)")

if __name__ == "__main__":
    main()