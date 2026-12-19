import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import requests
from bs4 import BeautifulSoup

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
SEEN_FILE = "seen_jobs.json"
MAX_AGE_DAYS = 14

INCLUDE_KEYWORDS = [
    "backend", "back-end", "api", "database", "sql", "oracle", "postgres",
    "mysql", "python", "go", "golang", "full stack", "fullstack", "web developer",
    "frontend", "front-end", "software developer", "software engineer", "automation",
    "data", "qa", "tester", "application support", "technical support",
    "project coordinator", "scrum", "odoo", "erp", "laravel", "node"
]

PART_TIME_KEYWORDS = [
    "part-time", "part time", "contract", "contractual", "freelance",
    "flexible", "hourly", "async", "project-based", "remote"
]

EXCLUDE_KEYWORDS = [
    "call center", "cold call", "telemarketer", "voice support",
    "phone support", "inbound call", "outbound call", "wireshark",
    "packet capture", "cisco", "ccna", "routing", "switching", "noc engineer"
]

PREFERRED_LOCATIONS = [
    "worldwide", "anywhere", "global", "remote", "emea", "africa",
    "east africa", "ethiopia", "addis", "kenya", "utc+3", "eat",
    "utc+2", "utc+1", "utc+4"
]

RESTRICTED_LOCATIONS = [
    "us only", "usa only", "united states only", "uk only",
    "canada only", "eu only", "australia only", "latam only",
    "apac only", "europe only", "germany only", "india only"
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}


def load_seen():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, "r") as f:
            return set(json.load(f))
    return set()


def save_seen(seen):
    with open(SEEN_FILE, "w") as f:
        json.dump(list(seen)[-600:], f, indent=2)


def parse_date(raw_date):
    if not raw_date:
        return "Check link", 0
    try:
        if isinstance(raw_date, (int, float)):
            dt = datetime.fromtimestamp(raw_date, tz=timezone.utc)
        else:
            s = str(raw_date).strip()
            try:
                dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            except ValueError:
                dt = parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age = max((datetime.now(timezone.utc) - dt).days, 0)
        return dt.strftime("%Y-%m-%d"), age
    except Exception:
        return str(raw_date)[:10], 0


def score_job(title, desc="", loc="", job_type="", age_days=0, is_ethiopia=False):
    if age_days > MAX_AGE_DAYS:
        return 0
    text = f"{title} {desc} {job_type}".lower()
    loc_lower = (loc or "").lower()

    if any(b in text for b in EXCLUDE_KEYWORDS):
        return 0
    if not is_ethiopia and any(r in loc_lower for r in RESTRICTED_LOCATIONS):
        return 0
    if not any(g in text for g in INCLUDE_KEYWORDS):
        return 0

    score = 3 if any(pt in text for pt in PART_TIME_KEYWORDS) else 1
    if is_ethiopia or any(p in loc_lower for p in PREFERRED_LOCATIONS):
        score += 2
    if age_days <= 3:
        score += 1
    return score


def fetch_global_jobs():
    jobs = []

    # 1. Remotive
    for cat in ["software-dev", "data", "qa", "product"]:
        try:
            r = requests.get(f"https://remotive.com/api/remote-jobs?category={cat}", headers=HEADERS, timeout=15)
            for j in r.json().get("jobs", []):
                posted, age = parse_date(j.get("publication_date"))
                s = score_job(j.get("title", ""), j.get("description", ""), j.get("candidate_required_location", ""), j.get("job_type", ""), age)
                if s > 0:
                    jobs.append({
                        "score": s, "source": "Remotive", "posted": posted,
                        "title": j.get("title", ""), "company": j.get("company_name", ""),
                        "type": j.get("job_type", "Remote") or "Remote",
                        "location": j.get("candidate_required_location", "Worldwide") or "Worldwide",
                        "url": j.get("url", "")
                    })
        except Exception as e:
            print(f"[Remotive] {e}")

    # 2. Jobicy
    try:
        r = requests.get("https://jobicy.com/api/v2/remote-jobs?count=50", headers=HEADERS, timeout=15)
        for j in r.json().get("jobs", []):
            posted, age = parse_date(j.get("pubDate"))
            jt = ", ".join(j.get("jobType", []))
            s = score_job(j.get("jobTitle", ""), j.get("jobExcerpt", ""), j.get("jobGeo", ""), jt, age)
            if s > 0:
                jobs.append({
                    "score": s, "source": "Jobicy", "posted": posted,
                    "title": j.get("jobTitle", ""), "company": j.get("companyName", ""),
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
            posted, age = parse_date(j.get("created_at"))
            jt = ", ".join(j.get("job_types", []))
            s = score_job(j.get("title", ""), j.get("description", ""), j.get("location", ""), jt, age)
            if s > 0:
                jobs.append({
                    "score": s, "source": "Arbeitnow", "posted": posted,
                    "title": j.get("title", ""), "company": j.get("company_name", ""),
                    "type": jt or "Remote",
                    "location": j.get("location", "Remote") or "Remote",
                    "url": j.get("url", "")
                })
    except Exception as e:
        print(f"[Arbeitnow] {e}")

    # 4. RemoteOK
    try:
        r = requests.get("https://remoteok.com/api", headers=HEADERS, timeout=15)
        for j in r.json()[1:]:
            posted, age = parse_date(j.get("date"))
            tags = " ".join(j.get("tags", []))
            s = score_job(j.get("position", ""), f"{j.get('description', '')} {tags}", j.get("location", ""), tags, age)
            if s > 0:
                jobs.append({
                    "score": s, "source": "RemoteOK", "posted": posted,
                    "title": j.get("position", ""), "company": j.get("company", ""),
                    "type": "Remote / Check link",
                    "location": j.get("location", "Worldwide") or "Worldwide",
                    "url": j.get("url", "")
                })
    except Exception as e:
        print(f"[RemoteOK] {e}")

    # 5. We Work Remotely
    feeds = [
        "https://weworkremotely.com/categories/remote-back-end-programming-jobs.rss",
        "https://weworkremotely.com/categories/remote-full-stack-programming-jobs.rss",
        "https://weworkremotely.com/categories/remote-devops-sysadmin-jobs.rss"
    ]
    for feed in feeds:
        try:
            r = requests.get(feed, headers=HEADERS, timeout=15)
            root = ET.fromstring(r.content)
            for item in root.findall("./channel/item"):
                title = item.findtext("title", "")
                link = item.findtext("link", "")
                region = item.findtext("region", "")
                posted, age = parse_date(item.findtext("pubDate", ""))
                s = score_job(title, "", region, "", age)
                if s > 0:
                    company, role = title.split(":", 1) if ":" in title else ("Check link", title)
                    jobs.append({
                        "score": s, "source": "WeWorkRemotely", "posted": posted,
                        "title": role.strip(), "company": company.strip(),
                        "type": "Remote / Check link",
                        "location": region or "Worldwide",
                        "url": link
                    })
        except Exception as e:
            print(f"[WWR] {e}")

    return jobs


def scrape_html_links(url, source_name, href_pattern, base_url):
    """Generic safe HTML link scraper for Ethiopian job boards."""
    results = []
    try:
        r = requests.get(url, headers=HEADERS, timeout=15)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        for a in soup.find_all("a", href=True):
            title = " ".join(a.get_text(strip=True).split())
            href = a["href"]
            if len(title) < 6 or len(title) > 120:
                continue
            if not re.search(href_pattern, href, re.I):
                continue
            s = score_job(title, "", "Ethiopia", "Check link", 0, is_ethiopia=True)
            if s > 0:
                full_url = href if href.startswith("http") else f"{base_url}{href}"
                results.append({
                    "score": s, "source": source_name, "posted": "Check link",
                    "title": title, "company": "Ethiopia / Check link",
                    "type": "Check link", "location": "Ethiopia", "url": full_url
                })
    except Exception as e:
        print(f"[{source_name}] {e}")
    return results


def fetch_ethiopia_jobs():
    jobs = []
    # 6. HaHuJobs (ICT / Software)
    jobs.extend(scrape_html_links(
        "https://www.hahu.jobs/jobs",
        "HaHuJobs",
        r"/jobs?/[a-zA-Z0-9_-]{4,}",
        "https://www.hahu.jobs"
    ))
    # 7. Ethiojobs (IT, CS & Software Engineering)
    jobs.extend(scrape_html_links(
        "https://ethiojobs.net/jobs/it-computer-science-and-software-engineering",
        "Ethiojobs",
        r"/job/[a-zA-Z0-9_-]+",
        "https://ethiojobs.net"
    ))
    # 8. Afriwork (Software Engineering & Remote/Contract)
    jobs.extend(scrape_html_links(
        "https://afriworket.com/jobs",
        "Afriwork",
        r"/jobs/[0-9a-f-]{8,}",
        "https://afriworket.com"
    ))
    # 9. Freelancer.com (Ethiopia Software Dev)
    jobs.extend(scrape_html_links(
        "https://www.freelancer.com/job-search/software-development-jobs-ethiopia/",
        "Freelancer-ET",
        r"/projects/",
        "https://www.freelancer.com"
    ))
    return jobs


def send_telegram(text):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    requests.post(url, json={
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True
    }, timeout=10)


if __name__ == "__main__":
    seen = load_seen()
    all_jobs = fetch_global_jobs() + fetch_ethiopia_jobs()

    # Deduplicate by URL
    unique_map = {}
    for j in all_jobs:
        if j["url"] and j["url"] not in seen and j["url"] not in unique_map:
            unique_map[j["url"]] = j

    new_jobs = sorted(
        unique_map.values(),
        key=lambda x: (x["score"], x["posted"] if x["posted"] != "Check link" else "0000"),
        reverse=True
    )

    for job in new_jobs[:12]:
        tag = "⭐ TOP MATCH (Part-Time / EMEA / ET)" if job["score"] >= 5 else "💼 REMOTE / ET"
        msg = (
            f"{tag}\n"
            f"<b>{job['title']}</b>\n"
            f"🏢 {job['company']}\n"
            f"📌 <b>Source:</b> {job['source']} | 📅 <b>Posted:</b> {job['posted']}\n"
            f"🌍 {job['location']} | 🕒 {job['type']}\n"
            f"🔗 {job['url']}"
        )
        send_telegram(msg)
        seen.add(job["url"])

    if new_jobs:
        linkedin_url = (
            "https://www.linkedin.com/jobs/search/"
            "?keywords=(backend%20OR%20sql%20OR%20api%20OR%20python)"
            "%20AND%20(EMEA%20OR%20Africa%20OR%20Worldwide)"
            "&f_WT=2&f_TPR=r86400&f_JT=P%2CC"
        )
        send_telegram(
            f"🔎 <b>Quick Manual Check (Fresh, Last 24h):</b>\n"
            f"• <a href=\"{linkedin_url}\">LinkedIn EMEA/Africa Remote</a>\n"
            f"• <a href=\"https://www.hahu.jobs/jobs\">HaHuJobs ICT</a> | "
            f"<a href=\"https://ethiojobs.net/jobs/it-computer-science-and-software-engineering\">Ethiojobs IT</a> | "
            f"<a href=\"https://afriworket.com/jobs\">Afriwork</a>"
        )

    save_seen(seen)
    print(f"Sent {min(len(new_jobs), 12)} new jobs.")
