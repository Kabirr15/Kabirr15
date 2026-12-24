"""Refresh the red profile cards from GitHub's public data."""

import argparse
from calendar import month_abbr
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from html import escape
from html.parser import HTMLParser
import json
import math
import os
from pathlib import Path
import re
from time import sleep, time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


API = "https://api.github.com"
MONO = "'Cascadia Code', 'SFMono-Regular', Consolas, 'Liberation Mono', monospace"
DARK = {
    "bg": "#160c0e", "edge": "#382025", "ink": "#f8e9e6", "sub": "#bd9698",
    "red": "#ef2939", "grid": "#241215", "low": "#462127", "streak": "#ff6670",
    "shades": ("#271316", "#542026", "#83262e", "#bc303c", "#f34a56"),
}
LIGHT = {
    "bg": "#fbf2eb", "edge": "#ecd9d1", "ink": "#312020", "sub": "#795454",
    "red": "#d61b2a", "grid": "#efdfda", "low": "#eececb", "streak": "#b8192d",
    "shades": ("#f0dfdb", "#edb3ae", "#e47a7d", "#ca3b46", "#a91b2a"),
}

APPEAR = (
    "@keyframes appear{0%,4%,58%,63%{opacity:0}18%,52%,77%,100%{opacity:1}}"
    ".reveal{animation:appear 7.5s both;animation-delay:var(--delay,0ms)}"
)
DROP = (
    "@keyframes drop{0%,4%,58%,64%{opacity:0;transform:translateY(-18px)}"
    "22%,52%,79%,100%{opacity:1;transform:translateY(0)}}"
    ".drop{animation:drop 7.5s both;animation-delay:var(--delay)}"
)
WEEK = (
    "@keyframes week{0%,3%,57%,63%{opacity:0}21%,52%,78%,100%{opacity:1}}"
    ".week{animation:week 7.5s both;animation-delay:var(--delay)}"
)


def rate_limit_delay(error, attempt):
    if error.code not in (403, 429):
        return None
    retry_after = error.headers.get("Retry-After", "")
    if retry_after.isdecimal():
        return int(retry_after) + 1
    if error.headers.get("X-RateLimit-Remaining") == "0":
        reset = error.headers.get("X-RateLimit-Reset", "")
        if reset.isdecimal():
            return max(1, int(reset) - int(time()) + 1)
        return 60 * 2**attempt
    details = error.read(2048).decode("utf-8", errors="replace").lower()
    if error.code == 429 or "rate limit" in details or "rate limit" in str(error.reason).lower():
        return 60 * 2**attempt
    return None


def read_url(url, authenticated=True):
    headers = {"User-Agent": "github-profile-card-refresh"}
    token = os.environ.get("GH_TOKEN")
    if url.startswith(API + "/"):
        headers["Accept"] = "application/vnd.github+json"
        if token and authenticated:
            headers["Authorization"] = "Bearer " + token

    for attempt in range(3):
        delay = 2 ** attempt
        try:
            with urlopen(Request(url, headers=headers), timeout=20) as response:
                return response.read().decode("utf-8")
        except HTTPError as error:
            limit_delay = rate_limit_delay(error, attempt)
            if limit_delay is not None:
                if limit_delay > 120 or attempt == 2:
                    raise
                delay = limit_delay
            elif error.code in (403, 404) and "Authorization" in headers:
                return read_url(url, authenticated=False)
            elif error.code not in (500, 502, 503, 504) or attempt == 2:
                raise
        except URLError:
            if attempt == 2:
                raise
        sleep(delay)


def read_json(endpoint, params=None):
    url = API + endpoint
    if params:
        url += "?" + urlencode(params)
    return json.loads(read_url(url))


def public_repos(owner):
    repos = []
    page = 1
    while True:
        batch = read_json(f"/users/{quote(owner)}/repos", {"type": "owner", "per_page": 100, "page": page})
        if not isinstance(batch, list):
            raise ValueError("GitHub did not return a repository list")
        repos.extend(repo for repo in batch
                     if not repo["private"] and repo["owner"]["login"].casefold() == owner.casefold())
        if len(batch) < 100:
            return repos
        page += 1


def search_count(kind, query):
    result = read_json(f"/search/{kind}", {"q": query, "per_page": 1})
    if result["incomplete_results"]:
        raise ValueError(f"GitHub did not finish the {kind} search")
    return result["total_count"]


class CalendarParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.cells = {}
        self.tooltips = {}
        self.active_tooltip = None

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "td" and "data-date" in fields and "data-level" in fields:
            self.cells[fields["id"]] = (date.fromisoformat(fields["data-date"]), int(fields["data-level"]))
        if tag == "tool-tip" and fields.get("for", "").startswith("contribution-day-component-"):
            self.active_tooltip = fields["for"]
            self.tooltips[self.active_tooltip] = ""

    def handle_endtag(self, tag):
        if tag == "tool-tip":
            self.active_tooltip = None

    def handle_data(self, data):
        if self.active_tooltip is not None:
            self.tooltips[self.active_tooltip] += data

    def daily_counts(self):
        counts = {}
        for cell_id, (day, level) in self.cells.items():
            label = self.tooltips.get(cell_id, "")
            if re.search(r"\bNo contributions?\b", label, re.I):
                count = 0
            else:
                number = re.search(r"([\d,]+) contributions?\b", label, re.I)
                if not number:
                    raise ValueError(f"No contribution count in GitHub's calendar for {day}")
                count = int(number.group(1).replace(",", ""))
            if not 0 <= level <= 4 or bool(level) != bool(count):
                raise ValueError(f"Inconsistent GitHub calendar entry for {day}")
            counts[day] = (count, level)
        return counts


def contributions(owner, start, end):
    calendar_url = f"https://github.com/users/{quote(owner)}/contributions"
    days = [start + timedelta(days=i) for i in range((end-start).days + 1)]
    parser = CalendarParser()
    parser.feed(read_url(calendar_url))
    counts = parser.daily_counts()
    years = sorted({day.year for day in days if day not in counts})
    for year in years:
        args = urlencode({"from": f"{year}-01-01", "to": f"{year}-12-31"})
        parser = CalendarParser()
        parser.feed(read_url(calendar_url + "?" + args))
        counts.update(parser.daily_counts())
    if any(day not in counts for day in days):
        raise ValueError("GitHub's public contribution calendar did not cover the full date range")
    return [(day, *counts[day]) for day in days]


def language_percentages(languages):
    top = [(name, size) for name, size in languages.most_common() if size]
    if not top:
        return []
    if len(top) > 5:
        top = top[:4] + [("Other", sum(size for _, size in top[4:]))]
    total = sum(value for _, value in top)
    if not total:
        return []
    shares = [divmod(100 * value, total) for _, value in top]
    rounded = [whole for whole, _ in shares]
    by_fraction = sorted(range(len(top)), key=lambda i: shares[i][1], reverse=True)
    for index in by_fraction[:100 - sum(rounded)]:
        rounded[index] += 1
    return [(label, value) for (label, _), value in zip(top, rounded)]


def longest_streak(days):
    longest = []
    current = []
    for day, count, _ in days:
        if count:
            current.append(day)
            if len(current) > len(longest):
                longest = current.copy()
        else:
            current.clear()
    return longest


def collect(owner, today):
    with ThreadPoolExecutor(max_workers=4) as workers:
        repo_data = workers.submit(public_repos, owner)
        calendar_data = workers.submit(contributions, owner, today - timedelta(days=364), today)
        commits = workers.submit(search_count, "commits", f"author:{owner} is:public")
        pulls = workers.submit(search_count, "issues", f"author:{owner} is:pr is:public")
        issues = workers.submit(search_count, "issues", f"author:{owner} is:issue is:public")
        repos = repo_data.result()
        language_data = [workers.submit(read_json, f"/repos/{repo['full_name']}/languages")
                         for repo in repos if not repo["fork"]]
        languages = Counter()
        for future in language_data:
            languages.update(future.result())
        return {
            "date": today,
            "stats": (("Commits", commits.result()), ("PRs", pulls.result()), ("Issues", issues.result()),
                      ("Stars", sum(repo["stargazers_count"] for repo in repos)), ("Repos", len(repos))),
            "languages": language_percentages(languages),
            "days": calendar_data.result(),
        }


def rect(x, y, w, h, fill, radius=0, extra=""):
    return f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="{radius:g}" fill="{fill}" {extra}/>'


def label(x, y, content, size, color, bold=False, extra=""):
    return f'<text x="{x:g}" y="{y:g}" font-size="{size:g}" fill="{color}" font-weight="{700 if bold else 400}" {extra}>{escape(str(content))}</text>'


def panel(theme, width, height, title, body, style):
    edge = rect(.5, .5, width-1, height-1, theme["bg"], 13, f'stroke="{theme["edge"]}"')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}" role="img" font-family="{MONO}"><title>{escape(title)}</title>'
            f'<style>{style}@media (prefers-reduced-motion: reduce){{*{{animation:none!important}}}}</style>'
            f'{edge}{"".join(body)}</svg>\n')


def header(theme, width, title, command, info):
    return [
        rect(26, 25, 8, 8, theme["red"], 1.8),
        label(41, 35, title, 16, theme["ink"], True),
        label(52 + 9.65*len(title), 35, command, 13, theme["sub"]),
        label(width-24, 35, info, 13, theme["sub"], extra='text-anchor="end"'),
    ]


def stats_card(theme, width, values, date_label):
    pieces = header(theme, width, "stats", "public GitHub", date_label)
    pieces.append(f'<path d="M26 189H{width-26}" stroke="{theme["edge"]}"/>')
    spacing = (width-42) / len(values)
    maximum = max(value for _, value in values)
    for i, (name, value) in enumerate(values):
        x = 21 + (i + .5)*spacing
        blocks = max(1, round(9*math.log1p(value)/math.log1p(maximum))) if value else 0
        for block in range(blocks):
            color = theme["shades"][2 + min(2, block//3)]
            pieces.append(rect(x-23, 178-block*12, 46, 9, color, 1.4,
                          f'class="drop" style="--delay:{(i*4+block)*52}ms"'))
        top = 181 - max(0, blocks)*12
        pieces.append(label(x, top, f"{value:,}", 18, theme["ink"], True,
                            f'text-anchor="middle" class="reveal" style="--delay:{(i*4+blocks)*52}ms"'))
        pieces.append(label(x, 213, name, 13, theme["sub"], extra='text-anchor="middle"'))
    title = "Public GitHub statistics. " + ", ".join(f"{value:,} {name.lower()}" for name, value in values)
    title += ". Commit count is from GitHub search. Stars are received across owned public repositories."
    return panel(theme, width, 234, title, pieces, DROP+APPEAR)


def display_share(share):
    return f"{share}%" if share else "<1%"


def languages_card(theme, width, values):
    pieces = header(theme, width, "languages", "1 cell = 1%", "Public source repos")
    colors = (theme["red"], theme["shades"][2], theme["shades"][3], theme["sub"], theme["low"])
    cells = [colors[i] for i, (_, share) in enumerate(values) for _ in range(share)]
    for i in range(100):
        x, y = 26 + i%10*15.3, 58 + i//10*15.3
        pieces.append(rect(x, y, 13.3, 13.3, theme["grid"], 1.6))
        if cells:
            pieces.append(rect(x, y, 13.3, 13.3, cells[i], 1.6, f'class="reveal" style="--delay:{i*12}ms"'))
    for i, (name, share) in enumerate(values):
        y = 77 + i*30
        pieces += [rect(207, y-9, 8, 8, colors[i], 1.5),
                   label(223, y, name, 14, theme["ink"]),
                   label(width-25, y, display_share(share), 14, theme["sub"], extra='text-anchor="end"')]
    if not values:
        pieces.append(label(207, 77, "No language data", 14, theme["sub"]))
    title = "Repository language shares by bytes across public, non-fork repositories. "
    title += ", ".join(f"{name} {display_share(share)}" for name, share in values)
    return panel(theme, width, 234, title, pieces, APPEAR)


def streak_card(theme, width, days, compact):
    total = sum(count for _, count, _ in days)
    streak = set(longest_streak(days))
    pieces = header(theme, width, "streak", "365 days", f"{total:,} contributions")
    first = days[0][0]
    offset = (first.weekday()+1)%7
    pitch = (width-52)/53
    size = pitch-(1.4 if compact else 2.8)
    radius = .85 if compact else 1.8
    previous_month_x = -100
    for i, (day, count, level) in enumerate(days):
        week, weekday = divmod(i+offset, 7)
        x, y = 26 + week*pitch, 75 + weekday*pitch
        if (i == 0 or day.day == 1) and x - previous_month_x >= (36 if compact else 45) and x < width-38:
            pieces.append(label(x, 65, month_abbr[day.month], 11 if compact else 12, theme["sub"]))
            previous_month_x = x
        pieces.append(rect(x, y, size, size, theme["shades"][0], radius))
        if count:
            style = f'class="week" style="--delay:{week*21+weekday*10}ms"'
            color = theme["streak"] if day in streak else theme["shades"][level]
            pieces.append(rect(x, y, size, size, color, radius, style))
    height = 193 if compact else 241
    y = height-25
    suffix = "day" if len(streak) == 1 else "days"
    longest = f"Longest streak · {len(streak)} {suffix}"
    pieces += [label(26, y, longest, 14, theme["ink"], True),
               label(width-127, y, "Less", 11, theme["sub"]),
               label(width-24, y, "More", 11, theme["sub"], extra='text-anchor="end"')]
    pieces.extend(rect(width-94+i*8, y-8, 6.5, 6.5, color, 1)
                  for i, color in enumerate(theme["shades"]))
    title = f"GitHub contribution calendar for the last 365 days. {total:,} contributions. {longest}."
    return panel(theme, width, height, title, pieces, WEEK)


def render_cards(snapshot):
    updated = snapshot["date"]
    date_label = f"{month_abbr[updated.month]} {updated.day}, {updated.year}"
    cards = {}
    for name, theme in (("dark", DARK), ("light", LIGHT)):
        for compact, width in ((False, 431), (True, 460)):
            suffix = ("-compact" if compact else "") + f"-{name}.svg"
            cards["stats"+suffix] = stats_card(theme, width, snapshot["stats"], date_label)
            cards["languages"+suffix] = languages_card(theme, width, snapshot["languages"])
            cards["streak"+suffix] = streak_card(theme, 460 if compact else 880, snapshot["days"], compact)
    return cards


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--assets", type=Path, required=True)
    args = parser.parse_args()
    today = datetime.now(timezone.utc).date()
    snapshot = collect(args.owner, today)
    cards = render_cards(snapshot)
    args.assets.mkdir(parents=True, exist_ok=True)
    for name, content in cards.items():
        (args.assets / name).write_bytes(content.encode("utf-8"))
    print(json.dumps({
        "date": today.isoformat(),
        "stats": dict(snapshot["stats"]),
        "languages": dict(snapshot["languages"]),
        "contributions": sum(count for _, count, _ in snapshot["days"]),
        "longest_streak": len(longest_streak(snapshot["days"])),
        "active_days": sum(bool(count) for _, count, _ in snapshot["days"]),
    }))


if __name__ == "__main__":
    main()
