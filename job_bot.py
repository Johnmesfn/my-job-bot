import json
import os
import requests

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
SEEN_FILE = "seen_jobs.json"

INCLUDE_KEYWORDS = [
    "backend", "back-end", "api", "database", "sql", "oracle", "postgres",
    "mysql", "python", "go", "golang", "full stack", "fullstack", "web developer",
    "frontend", "front-end", "software developer", "automation", "data",
    "application support", "technical support", "project coordinator", "scrum"
]
PART_TIME_KEYWORDS = [
    "part-time", "part time", "contract", "freelance", "flexible", "hourly", "async"
]
EXCLUDE_KEYWORDS = [
    "call center", "cold call", "telemarketer", "voice support",
    "phone support", "inbound call", "outbound call", "wireshark",
    "packet capture", "cisco", "ccna", "routing", "switching", "noc engineer"
]
RESTRICTED_LOCATIONS = [
    "us only", "usa only", "united states only", "uk only",
    "canada only", "eu only", "australia only"
]

HEADERS = {"User-Agent": "Mozilla/5.0"}

def load_seen():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, "r") as f:
            return set(json.load(f))
    return set()

def save_seen(seen):
    with open(SEEN_FILE, "w") as f:
        json.dump(list(seen)[-500:], f, indent=2)

def score_job(title, desc="", loc="", job_type=""):
    text = f"{title} {desc} {job_type}".lower()
    if any(b in text for b in EXCLUDE_KEYWORDS):
        return 0
    if any(r in loc.lower() for r in RESTRICTED_LOCATIONS):
        return 0
    if not any(g in text for g in INCLUDE_KEYWORDS):
        return 0
    return 3 if any(pt in text for pt in PART_TIME_KEYWORDS) else 1

def fetch_jobs():
    jobs = []
    # 1. Remotive
    for cat in ["software-dev", "data", "qa", "product"]:
        try:
            r = requests.get(f"https://remotive.com/api/remote-jobs?category={cat}", headers=HEADERS, timeout=15)
            for j in r.json().get("jobs", []):
                s = score_job(j.get("title", ""), j.get("description", ""), j.get("candidate_required_location", ""), j.get("job_type", ""))
                if s > 0:
                    jobs.append({
                        "score": s,
                        "source": "Remotive",
                        "title": j.get("title", ""),
                        "company": j.get("company_name", ""),
                        "type": j.get("job_type", "Remote"),
                        "location": j.get("candidate_required_location", "Worldwide") or "Worldwide",
                        "url": j.get("url", "")
                    })
        except Exception as e:
            print(f"[Remotive] {e}")

    # 2. Jobicy
    try:
        r = requests.get("https://jobicy.com/api/v2/remote-jobs?count=50", headers=HEADERS, timeout=15)
        for j in r.json().get("jobs", []):
            jt = ", ".join(j.get("jobType", []))
            s = score_job(j.get("jobTitle", ""), j.get("jobExcerpt", ""), j.get("jobGeo", ""), jt)
            if s > 0:
                jobs.append({
                    "score": s,
                    "source": "Jobicy",
                    "title": j.get("jobTitle", ""),
                    "company": j.get("companyName", ""),
                    "type": jt or "Remote",
                    "location": j.get("jobGeo", "Worldwide") or "Worldwide",
                    "url": j.get("url", "")
                })
    except Exception as e:
        print(f"[Jobicy] {e}")

    # 3. Arbeitnow
    try:
        r = requests.get("https://www.arbeitnow.com/api/job-board-api", headers=HEADERS, timeout=15)
        for j in r.json().get("data", []):
            if not j.get("remote", False):
                continue
            jt = ", ".join(j.get("job_types", []))
            s = score_job(j.get("title", ""), j.get("description", ""), j.get("location", ""), jt)
            if s > 0:
                jobs.append({
                    "score": s,
                    "source": "Arbeitnow",
                    "title": j.get("title", ""),
                    "company": j.get("company_name", ""),
                    "type": jt or "Remote",
                    "location": j.get("location", "Remote") or "Remote",
                    "url": j.get("url", "")
                })
    except Exception as e:
        print(f"[Arbeitnow] {e}")

    return jobs

def send_telegram(job):
    tag = "⭐ PART-TIME / CONTRACT" if job["score"] >= 3 else "💼 REMOTE"
    msg = (
        f"{tag}\n"
        f"<b>{job['title']}</b>\n"
        f"🏢 {job['company']} ({job['source']})\n"
        f"🌍 {job['location']} | 🕒 {job['type']}\n"
        f"🔗 {job['url']}"
    )
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    requests.post(url, json={"chat_id": CHAT_ID, "text": msg, "parse_mode": "HTML", "disable_web_page_preview": True}, timeout=10)

if __name__ == "__main__":
    seen = load_seen()
    new_jobs = [j for j in fetch_jobs() if j["url"] not in seen]
    new_jobs.sort(key=lambda x: x["score"], reverse=True)

    # Cap at 10 messages per run so your Telegram doesn't get spammed on day 1
    for job in new_jobs[:10]:
        send_telegram(job)
        seen.add(job["url"])

    save_seen(seen)
    print(f"Sent {min(len(new_jobs), 10)} new jobs.")
