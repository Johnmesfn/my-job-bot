import html
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from bs4 import BeautifulSoup

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
RESET_SEEN = os.environ.get("RESET_SEEN", "false").lower() == "true"

SEEN_FILE = "seen_jobs.json"
MAX_AGE_DAYS = 14
MAX_ALERTS = 12

KEYWORDS = (
    "sdet", "qa", "quality assurance", "test automation", "automation engineer",
    "robot framework", "backend", "back-end", "golang", "go developer", "python",
    "api", "database", "sql", "oracle", "postgres", "data engineer", "etl",
    "software engineer", "software developer", "full stack", "fullstack",
    "frappe", "erpnext", "erp", "odoo", "ci/cd", "devops", "scrum",
    "business analyst", "application support", "technical support"
)
PART_TIME_WORDS = ("part-time", "part time", "contract", "freelance", "async", "hourly")
BLOCK_TITLE_WORDS = (
    "events", "growth", "marketing", "sales", "recruiter", "designer",
    "copywriter", "call center", "cold call", "wireshark", "cisco", "ccna", "noc"
)
BLOCK_REGIONS = (
    "us only", "usa", "united states", "u.s.", "americas", "north america",
    "canada", "uk only", "uk based", "united kingdom", "eu only", "europe only",
    "australia", "latam", "apac", "india only", "london"
)
BOOST_REGIONS = ("worldwide", "anywhere", "global", "emea", "africa", "ethiopia", "utc+3", "eat")

HEADERS = {"User-Agent": "Mozilla/5.0"}

TELEGRAM_SESSION = requests.Session()
_retry = Retry(
    total=4,
    backoff_factor=1.5,
    status_forcelist=(429, 500, 502, 503, 504),
    allowed_methods=("POST",),
    raise_on_status=False,
)
TELEGRAM_SESSION.mount("https://", HTTPAdapter(pool_connections=2, pool_maxsize=4, max_retries=_retry))


def load_seen():
    if RESET_SEEN or not os.path.exists(SEEN_FILE):
        return set()
    try:
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return set(data) if isinstance(data, list) else set()
    except Exception:
        return set()


def save_seen(seen):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(list(seen)[-600:], f, indent=2)


def parse_age_and_date(raw):
    if not raw:
        return "Recent", 0
    try:
        dt = (
            datetime.fromtimestamp(raw, tz=timezone.utc)
            if isinstance(raw, (int, float))
            else parsedate_to_datetime(str(raw))
            if "," in str(raw)
            else datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        )
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age = max((datetime.now(timezone.utc) - dt).days, 0)
        return dt.strftime("%Y-%m-%d"), age
    except Exception:
        return str(raw)[:10], 0


def evaluate_job(title, company, location, job_type="", desc="", raw_date=None, allow_local_et=False):
    title_l = (title or "").lower()
    loc_l = (location or "").lower()
    text_l = f"{title_l} {job_type.lower()} {desc.lower()}"

    if any(w in title_l for w in BLOCK_TITLE_WORDS):
        return None
    if not allow_local_et and (any(r in loc_l for r in BLOCK_REGIONS) or any(r in title_l for r in BLOCK_REGIONS)):
        return None
    if not any(k in title_l for k in KEYWORDS):
        return None

    posted, age = parse_age_and_date(raw_date)
    if age > MAX_AGE_DAYS:
        return None

    score = 3 if any(p in text_l for p in PART_TIME_WORDS) else 1
    if allow_local_et or any(r in loc_l for r in BOOST_REGIONS):
        score += 2
    if age <= 3:
        score += 1

    return {
        "score": score,
        "title": title.strip(),
        "company": (company or "Check link").strip(),
        "location": (location or "Worldwide").strip(),
        "type": (job_type or "Remote").strip(),
        "posted": posted,
    }


def fetch_all():
    jobs = []

    # JSON APIs
    for cat in ("software-dev", "data", "qa", "product"):
        try:
            resp = requests.get(
                f"https://remotive.com/api/remote-jobs?category={cat}",
                headers=HEADERS,
                timeout=20,
            )
            resp.raise_for_status()
            for j in resp.json().get("jobs", []):
                item = evaluate_job(
                    j.get("title"),
                    j.get("company_name"),
                    j.get("candidate_required_location"),
                    j.get("job_type"),
                    j.get("description", ""),
                    j.get("publication_date"),
                )
                if item:
                    jobs.append({**item, "source": "Remotive", "url": j.get("url", "")})
        except Exception as e:
            print(f"[Remotive] {e}")

    try:
        resp = requests.get("https://jobicy.com/api/v2/remote-jobs?count=50", headers=HEADERS, timeout=20)
        resp.raise_for_status()
        for j in resp.json().get("jobs", []):
            item = evaluate_job(
                j.get("jobTitle"),
                j.get("companyName"),
                j.get("jobGeo"),
                ", ".join(j.get("jobType", [])),
                j.get("jobExcerpt", ""),
                j.get("pubDate"),
            )
            if item:
                jobs.append({**item, "source": "Jobicy", "url": j.get("url", "")})
    except Exception as e:
        print(f"[Jobicy] {e}")

    try:
        resp = requests.get("https://www.arbeitnow.com/api/job-board-api", headers=HEADERS, timeout=20)
        resp.raise_for_status()
        for j in resp.json().get("data", []):
            if not j.get("remote"):
                continue
            item = evaluate_job(
                j.get("title"),
                j.get("company_name"),
                j.get("location"),
                ", ".join(j.get("job_types", [])),
                j.get("description", ""),
                j.get("created_at"),
            )
            if item:
                jobs.append({**item, "source": "Arbeitnow", "url": j.get("url", "")})
    except Exception as e:
        print(f"[Arbeitnow] {e}")

    try:
        resp = requests.get("https://remoteok.com/api", headers=HEADERS, timeout=20)
        resp.raise_for_status()
        for j in resp.json()[1:]:
            tags = " ".join(j.get("tags", []))
            item = evaluate_job(
                j.get("position"),
                j.get("company"),
                j.get("location"),
                tags,
                j.get("description", ""),
                j.get("date"),
            )
            if item:
                jobs.append({**item, "source": "RemoteOK", "url": j.get("url", "")})
    except Exception as e:
        print(f"[RemoteOK] {e}")

    # WWR RSS
    wwr_feeds = (
        "https://weworkremotely.com/categories/remote-back-end-programming-jobs.rss",
        "https://weworkremotely.com/categories/remote-full-stack-programming-jobs.rss",
        "https://weworkremotely.com/categories/remote-devops-sysadmin-jobs.rss",
    )
    for feed in wwr_feeds:
        try:
            resp = requests.get(feed, headers=HEADERS, timeout=20)
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
            for el in root.findall("./channel/item"):
                raw_title = el.findtext("title", "")
                company, title = raw_title.split(":", 1) if ":" in raw_title else ("Check link", raw_title)
                item = evaluate_job(
                    title,
                    company,
                    el.findtext("region", "Worldwide"),
                    "Remote",
                    "",
                    el.findtext("pubDate"),
                )
                if item:
                    jobs.append({**item, "source": "WWR", "url": el.findtext("link", "")})
        except Exception as e:
            print(f"[WWR] {e}")

    # Ethiopian boards (longer timeout; failures are skipped without aborting)
    et_boards = (
        ("HaHuJobs", "https://www.hahu.jobs/jobs", r"/jobs?/[a-zA-Z0-9_-]{4,}", "https://www.hahu.jobs"),
        ("Ethiojobs", "https://ethiojobs.net/jobs/it-computer-science-and-software-engineering", r"/job/[a-zA-Z0-9_-]+", "https://ethiojobs.net"),
        ("Afriwork", "https://afriworket.com/jobs", r"/jobs/[0-9a-f-]{8,}", "https://afriworket.com"),
    )
    for source, url, pattern, base in et_boards:
        try:
            resp = requests.get(url, headers=HEADERS, timeout=30)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")
            for a in soup.find_all("a", href=True):
                title = " ".join(a.get_text(strip=True).split())
                if 6 <= len(title) <= 120 and re.search(pattern, a["href"], re.I):
                    item = evaluate_job(title, "Ethiopia", "Ethiopia", "Check link", allow_local_et=True)
                    if item:
                        full_url = a["href"] if a["href"].startswith("http") else f"{base}{a['href']}"
                        jobs.append({**item, "source": source, "url": full_url})
        except Exception as e:
            print(f"[{source}] {e}")

    return jobs


def send_job(job):
    url = job.get("url", "")
    if url.startswith("http://"):
        url = "https://" + url[7:]

    tier = "TOP" if job["score"] >= 5 else "FIT"
    text = (
        f"[{tier}] <code>{html.escape(job['source'])}</code>\n"
        f"<b>{html.escape(job['title'])}</b>\n"
        f"{html.escape(job['company'])} | {html.escape(job['location'])}\n"
        f"Posted: {html.escape(job['posted'])} | {html.escape(job['type'])}"
    )
    payload = {
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if url.startswith("https://"):
        payload["reply_markup"] = {"inline_keyboard": [[{"text": "[>] Apply Now", "url": url}]]}

    endpoint = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    for attempt in range(1, 4):
        try:
            resp = TELEGRAM_SESSION.post(endpoint, json=payload, timeout=25)
            if resp.ok:
                return True
            print(f"[Telegram] {resp.status_code}: {resp.text}")
            if resp.status_code == 429:
                retry_after = int(resp.json().get("parameters", {}).get("retry_after", 5))
                time.sleep(retry_after)
                continue
            return False
        except requests.RequestException as e:
            print(f"[Telegram attempt {attempt}/3] {e}")
            time.sleep(2 * attempt)
    return False


if __name__ == "__main__":
    seen = load_seen()
    deduped = {}
    for j in fetch_all():
        if j["url"] and j["url"] not in seen and j["url"] not in deduped:
            deduped[j["url"]] = j

    batch = sorted(deduped.values(), key=lambda x: (x["score"], x["posted"]), reverse=True)[:MAX_ALERTS]
    sent_count = 0
    for job in batch:
        if send_job(job):
            seen.add(job["url"])
            sent_count += 1
        time.sleep(0.5)

    save_seen(seen)
    print(f"Sent {sent_count}/{len(batch)} jobs (reset_seen={RESET_SEEN}).")
