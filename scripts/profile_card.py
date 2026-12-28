#!/usr/bin/env python3
"""Our own GitHub profile card generator.

Safety design:
- Python standard library only, nothing to install.
- Talks only to api.github.com (and github.com contributions page
  when no token is present, for local preview).
- Photo is read from a local file in this repo, never fetched.
- Writes only profile-card.svg and the marked block in README.md.
- Uses the default Actions GITHUB_TOKEN. No personal token needed.
"""
import base64
import datetime
import html
import json
import os
import re
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = json.load(open(os.path.join(ROOT, "config.json")))
LOGIN = CONFIG["login"]
assert re.fullmatch(r"[A-Za-z0-9-]{1,39}", LOGIN), "bad login"
TOKEN = os.environ.get("GITHUB_TOKEN", "")
UA = {"User-Agent": "adarsh-profile-card", "Accept": "application/vnd.github+json"}


def http_json(url, payload=None):
    headers = dict(UA)
    if TOKEN:
        headers["Authorization"] = "Bearer " + TOKEN
    data = json.dumps(payload).encode() if payload else None
    if data:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def gql(query, variables):
    out = http_json("https://api.github.com/graphql",
                    {"query": query, "variables": variables})
    if out.get("errors"):
        raise RuntimeError(str(out["errors"])[:300])
    return out["data"]["user"]


def stats_via_graphql():
    user = gql(
        "query($l:String!){user(login:$l){createdAt followers{totalCount}"
        " pullRequests(states:[OPEN,MERGED,CLOSED]){totalCount}"
        " repositories(first:100,ownerAffiliations:OWNER,isFork:false)"
        "{nodes{stargazerCount}}}}", {"l": LOGIN})
    stars = sum(n["stargazerCount"] for n in user["repositories"]["nodes"])
    created = datetime.datetime.fromisoformat(
        user["createdAt"].replace("Z", "+00:00"))
    now = datetime.datetime.now(datetime.timezone.utc)
    days, commits, start = {}, 0, created
    while start < now:
        end = min(start + datetime.timedelta(days=365), now)
        cc = gql(
            "query($l:String!,$f:DateTime!,$t:DateTime!){user(login:$l){"
            "contributionsCollection(from:$f,to:$t){"
            "totalCommitContributions contributionCalendar{weeks{"
            "contributionDays{date contributionCount}}}}}}",
            {"l": LOGIN, "f": start.strftime("%Y-%m-%dT00:00:00Z"),
             "t": end.strftime("%Y-%m-%dT23:59:59Z")})["contributionsCollection"]
        commits += cc["totalCommitContributions"]
        for week in cc["contributionCalendar"]["weeks"]:
            for d in week["contributionDays"]:
                days[d["date"]] = d["contributionCount"]
        start = end
    return {"followers": user["followers"]["totalCount"],
            "prs": user["pullRequests"]["totalCount"], "stars": stars,
            "commits": commits, "days": days}


def stats_via_public():
    user = http_json(f"https://api.github.com/users/{LOGIN}")
    repos = http_json(
        f"https://api.github.com/users/{LOGIN}/repos?per_page=100&type=owner")
    stars = sum(r.get("stargazers_count", 0) for r in repos if not r.get("fork"))
    prs = http_json(
        "https://api.github.com/search/issues?q="
        f"type:pr+author:{LOGIN}")["total_count"]
    req = urllib.request.Request(
        f"https://github.com/users/{LOGIN}/contributions", headers=UA)
    page = urllib.request.urlopen(req, timeout=30).read().decode(
        "utf-8", "ignore")
    date_by_id = dict(re.findall(
        r'data-date="(\d{4}-\d{2}-\d{2})" id="(contribution-day-component-[^"]+)"',
        page))
    date_by_id = {v: k for k, v in date_by_id.items()}
    days = {}
    for comp_id, tip in re.findall(
            r'for="(contribution-day-component-[^"]+)"[^>]*>([^<]+)</tool-tip>',
            page):
        if comp_id in date_by_id:
            m = re.match(r"(\d+) contribution", tip)
            days[date_by_id[comp_id]] = int(m.group(1)) if m else 0
    commits = http_json(
        "https://api.github.com/search/commits?q="
        f"author:{LOGIN}")["total_count"]
    return {"followers": user["followers"], "prs": prs, "stars": stars,
            "commits": commits, "days": days}


def streaks(days):
    dates = sorted(days)
    longest = run = 0
    prev = None
    for ds in dates:
        d = datetime.date.fromisoformat(ds)
        if days[ds] > 0:
            run = run + 1 if prev and (d - prev).days == 1 else 1
            longest = max(longest, run)
            prev = d
        else:
            run, prev = 0, None
    current = 0
    d = datetime.date.today()
    if days.get(d.isoformat(), 0) == 0:
        d -= datetime.timedelta(days=1)
    while days.get(d.isoformat(), 0) > 0:
        current += 1
        d -= datetime.timedelta(days=1)
    return longest, current


def esc(v):
    return html.escape(str(v))


def tile(x, y, w, h, fill):
    return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="18" '
            f'fill="{fill}"/>')


def text(x, y, s, size=14, weight=400, fill="#e8ecf6", anchor="start"):
    return (f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" '
            f'fill="{fill}" text-anchor="{anchor}" '
            f'font-family="Segoe UI, Helvetica, Arial, sans-serif">'
            f'{esc(s)}</text>')


def stat(x, y, w, label, value, accent):
    return (tile(x, y, w, 118, "#10182e")
            + f'<rect x="{x}" y="{y}" width="{w}" height="4" rx="2" fill="{accent}"/>'
            + text(x + 18, y + 36, label, 12.5, 600, "#9fb0d0")
            + text(x + 18, y + 82, value, 34, 800, accent))


def heatmap(days, x, y):
    today = datetime.date.today()
    start = today - datetime.timedelta(weeks=52)
    start -= datetime.timedelta(days=(start.weekday() + 1) % 7)
    colours = ["#1a2340", "#14532d", "#15803d", "#22c55e", "#4ade80"]
    cell, gap = 11.8, 3.2
    out, d, col = [], start, 0
    while d <= today:
        row = (d.weekday() + 1) % 7
        count = days.get(d.isoformat(), 0)
        level = 0 if count == 0 else 1 if count <= 2 else 2 if count <= 5 \
            else 3 if count <= 8 else 4
        delay = col * 0.012
        out.append(
            f'<rect x="{x + col * (cell + gap):.1f}" '
            f'y="{y + row * (cell + gap):.1f}" width="{cell}" height="{cell}" '
            f'rx="3" fill="{colours[level]}" opacity="1">'
            f'<animate attributeName="opacity" from="0" to="1" '
            f'begin="{delay:.2f}s" dur="0.4s" fill="freeze"/></rect>')
        if row == 6:
            col += 1
        d += datetime.timedelta(days=1)
    return "".join(out)


def render(stats):
    days = stats["days"]
    longest, current = streaks(days)
    last_year = sum(v for k, v in days.items()
                    if k >= (datetime.date.today()
                             - datetime.timedelta(days=365)).isoformat())
    photo_path = os.path.join(ROOT, CONFIG["photo"])
    photo = ""
    if os.path.isfile(photo_path):
        b64 = base64.b64encode(open(photo_path, "rb").read()).decode()
        photo = (f'<defs><clipPath id="dp"><rect x="356" y="20" width="270" '
                 f'height="300" rx="18"/></clipPath></defs>'
                 f'<image href="data:image/jpeg;base64,{b64}" x="356" y="20" '
                 f'width="270" height="300" preserveAspectRatio="xMidYMid slice" '
                 f'clip-path="url(#dp)"/>')
    tags, tx = [], 44
    for tag in CONFIG["tags"]:
        w = 26 + len(tag) * 7.4
        tags.append(f'<rect x="{tx}" y="252" width="{w:.0f}" height="30" '
                    f'rx="15" fill="#1e2a4a" stroke="#e11d48"/>'
                    + text(tx + w / 2, 272, tag, 12.5, 600, "#fda4af", "middle"))
        tx += w + 10
    parts = [
        '<svg width="900" height="1020" viewBox="0 0 900 1020" '
        'xmlns="http://www.w3.org/2000/svg">',
        tile(0, 0, 900, 1020, "#070d1f"),
        # greeting
        tile(20, 20, 320, 300, "#13204a"),
        text(44, 72, "Hey, I am", 18, 400, "#b9c6e8"),
        text(44, 112, CONFIG["name"], 32, 800),
        text(44, 146, CONFIG["role"], 16, 700, "#fb7185"),
        text(44, 182, CONFIG["tagline"], 13.5, 400, "#c4cfe9"),
        text(44, 204, CONFIG.get("tagline2", ""), 13.5, 400, "#c4cfe9"),
        text(44, 232, CONFIG["location"], 13, 600, "#8fa3cc"),
        "".join(tags),
        photo or tile(356, 20, 270, 300, "#10182e"),
        # links
        tile(642, 20, 238, 142, "#0a2a52"),
        text(666, 66, "LinkedIn", 17, 700),
        text(666, 94, CONFIG["linkedin"], 12, 400, "#9fc2f0"),
        tile(642, 178, 238, 142, "#2a1454"),
        text(666, 224, "Website", 17, 700),
        text(666, 252, CONFIG["website"], 15, 700, "#d8b4fe"),
        # username strip
        tile(20, 336, 860, 72, "#10182e"),
        text(44, 366, "GitHub", 12.5, 600, "#9fb0d0"),
        text(44, 394, LOGIN, 21, 800, "#fda4af"),
        text(856, 380, "updated daily by our own workflow", 11.5, 400,
             "#7186ad", "end"),
        # stats row
        stat(20, 424, 202, "Total Stars", stats["stars"], "#facc15"),
        stat(238, 424, 202, "Followers", stats["followers"], "#c084fc"),
        stat(456, 424, 202, "Pull Requests", stats["prs"], "#60a5fa"),
        stat(674, 424, 206, "Contributions (1 yr)", last_year, "#4ade80"),
        stat(20, 558, 202, "Commits", stats["commits"], "#34d399"),
        stat(238, 558, 202, "Longest Streak (days)", longest, "#fbbf24"),
        stat(456, 558, 202, "Current Streak (days)", current, "#fb7185"),
        tile(674, 558, 206, 118, "#10182e"),
        text(692, 594, "Focus", 12.5, 600, "#9fb0d0"),
        text(692, 628, "GenAI  •  RAG", 16, 700, "#e8ecf6"),
        text(692, 654, "Agents  •  Data", 16, 700, "#e8ecf6"),
        # heatmap
        tile(20, 692, 860, 238, "#0b142c"),
        text(44, 728, "Contribution Graph", 16, 700),
        text(44, 750, "Last 12 months", 12, 400, "#8fa3cc"),
        heatmap(days, 44, 772),
        text(450, 982, "Built and owned by Adarsh Singh  •  Addy Studio",
             12.5, 500, "#5f729c", "middle"),
        "</svg>",
    ]
    return "".join(parts)


def main():
    stats = stats_via_graphql() if TOKEN else stats_via_public()
    svg = render(stats)
    with open(os.path.join(ROOT, "profile-card.svg"), "w") as f:
        f.write(svg)
    readme = os.path.join(ROOT, "README.md")
    block = ("<!--PROFILE-CARD:START-->\n"
             '<p align="center"><img src="profile-card.svg" '
             'alt="Adarsh Singh GitHub profile card" width="900"/></p>\n'
             "<!--PROFILE-CARD:END-->")
    body = open(readme).read() if os.path.isfile(readme) else ""
    if "<!--PROFILE-CARD:START-->" in body:
        body = re.sub(r"<!--PROFILE-CARD:START-->.*?<!--PROFILE-CARD:END-->",
                      block, body, flags=re.DOTALL)
    else:
        body = block + "\n\n" + body
    with open(readme, "w") as f:
        f.write(body)
    print("profile card written:", {k: v for k, v in stats.items()
                                     if k != "days"})


if __name__ == "__main__":
    main()
