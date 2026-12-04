#!/usr/bin/env python3
"""Build cryptomageddon.com into dist/.

Fetches the feeds listed in config/feeds.json, keeps the items that are on
topic, and renders one static page plus an RSS feed of the collected
headlines. Uses the Python standard library only, so there is nothing to
install.

  python3 build.py                    # live build into dist/
  python3 build.py --offline          # use tests/fixtures/<feed id>.xml instead of the network
  python3 build.py --out preview --now 2026-12-02T23:30:00Z
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import email.utils
import html
import json
import math
import re
import shutil
import string
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent
USER_AGENT = "CryptomageddonBot/1.0 (+https://cryptomageddon.com)"
MAX_FEED_BYTES = 8 * 1024 * 1024
TRACKING_PARAM = re.compile(r"^(utm_.*|fbclid|gclid|mc_cid|mc_eid)$", re.I)
TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
UTC = dt.timezone.utc


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def esc(value) -> str:
    return html.escape(str(value), quote=True)


# --------------------------------------------------------------------------
# Fetching and parsing
# --------------------------------------------------------------------------

def fetch(url: str, timeout: int = 20) -> bytes:
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, */*;q=0.5",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(MAX_FEED_BYTES + 1)
    if len(data) > MAX_FEED_BYTES:
        raise ValueError("feed is larger than the size limit")
    return data


def local(tag) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def child(el, *names):
    for c in el:
        if local(c.tag) in names:
            return c
    return None


def text_of(el) -> str:
    return "" if el is None else "".join(el.itertext()).strip()


def clean_text(s: str) -> str:
    s = html.unescape(TAG_RE.sub(" ", s or ""))
    return WS_RE.sub(" ", s).strip()


def parse_date(s: str):
    s = (s or "").strip()
    if not s:
        return None
    d = None
    try:
        d = email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError, IndexError):
        pass
    if d is None:
        try:
            d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=UTC)
    return d.astimezone(UTC)


def safe_url(u: str):
    """Return a cleaned http(s) URL, or None for anything else (javascript:, data:, ...)."""
    u = (u or "").strip()
    try:
        p = urllib.parse.urlsplit(u)
    except ValueError:
        return None
    if p.scheme.lower() not in ("http", "https") or not p.netloc:
        return None
    query = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True)
             if not TRACKING_PARAM.match(k)]
    return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc, p.path, urllib.parse.urlencode(query), ""))


def entry_link(el) -> str:
    for c in el:
        if local(c.tag) != "link":
            continue
        href = c.get("href")
        if href:
            if c.get("rel", "alternate") == "alternate":
                return href.strip()
            continue
        if (c.text or "").strip():
            return c.text.strip()
    guid = child(el, "guid", "id")
    if guid is not None and guid.get("isPermaLink", "true") != "false":
        g = (guid.text or "").strip()
        if g.startswith(("http://", "https://")):
            return g
    return ""


def parse_feed(data: bytes, feed: dict) -> list[dict]:
    root = ET.fromstring(data)
    items = []
    for el in root.iter():
        if local(el.tag) not in ("item", "entry"):
            continue
        title = clean_text(text_of(child(el, "title")))
        link = safe_url(entry_link(el))
        date = None
        for name in ("pubdate", "published", "updated", "date", "issued"):
            date = parse_date(text_of(child(el, name)))
            if date:
                break
        summary = clean_text(text_of(child(el, "description", "summary", "content", "encoded")))
        if not (title and link and date):
            continue
        items.append({
            "title": title, "link": link, "date": date, "summary": summary[:2000],
            "source": feed["name"], "feed_id": feed["id"],
        })
    return items


def make_matcher(keywords: list[str]):
    pat = "|".join(re.escape(k) for k in sorted(keywords, key=len, reverse=True))
    return re.compile(rf"(?<!\w)(?:{pat})(?!\w)", re.I)


def norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()


def dedupe(items: list[dict]) -> list[dict]:
    """Drop repeats by link or title, keeping the earliest copy (usually the original publisher)."""
    seen, out = set(), []
    for it in sorted(items, key=lambda i: i["date"]):
        keys = {it["link"].rstrip("/").lower(), norm_title(it["title"])}
        if keys & seen:
            continue
        seen |= keys
        out.append(it)
    return out


def select(items, now, max_age_days, max_items, max_per_feed):
    cutoff = now - dt.timedelta(days=max_age_days)
    for it in items:
        it["date"] = min(it["date"], now)  # clamp feeds that publish slightly in the future
    fresh = sorted((i for i in items if i["date"] >= cutoff), key=lambda i: i["date"], reverse=True)
    per_feed, out = {}, []
    for it in fresh:
        n = per_feed.get(it["feed_id"], 0)
        if n >= max_per_feed:
            continue
        per_feed[it["feed_id"]] = n + 1
        out.append(it)
        if len(out) >= max_items:
            break
    return out


def collect(feeds, site, offline: bool, fixtures_dir: Path):
    matcher = make_matcher(site["keywords"])

    def one(feed):
        if offline:
            path = fixtures_dir / f"{feed['id']}.xml"
            if not path.exists():
                return feed, [], "no fixture"
            data = path.read_bytes()
        else:
            data = fetch(feed["url"])
        items = parse_feed(data, feed)
        if feed.get("filter"):
            items = [i for i in items if matcher.search(f"{i['title']} {i['summary']}")]
        return feed, items, None

    results, failures = [], []
    active = [f for f in feeds if f.get("enabled", True)]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(one, f): f for f in active}
        for fut in concurrent.futures.as_completed(futures):
            feed = futures[fut]
            try:
                _, items, note = fut.result()
            except Exception as exc:  # one bad feed must not sink the build
                failures.append(feed["id"])
                log(f"  ! {feed['id']}: {type(exc).__name__}: {exc}")
                continue
            log(f"  {feed['id']}: {len(items)} items" + (f" ({note})" if note else ""))
            results.extend(items)
    return results, failures


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------

def month_day(d) -> str:
    return f"{d:%B} {d.day}"


def render_headlines(items, now) -> str:
    if not items:
        return ('<p class="empty">No headlines came in on the last update. '
                'The site checks its sources again every three hours.</p>')
    out, current = [], None
    for it in items:
        day = it["date"].date()
        if day != current:
            if current is not None:
                out.append("</ul></section>")
            current = day
            label = month_day(day) + (f", {day.year}" if day.year != now.year else "")
            out.append(f'<section class="day"><h3><time datetime="{day.isoformat()}">{esc(label)}</time></h3><ul>')
        out.append(
            f'<li><a href="{esc(it["link"])}" rel="noopener nofollow">{esc(it["title"])}</a>'
            f'<span class="src">{esc(it["source"])}</span></li>'
        )
    out.append("</ul></section>")
    return "\n".join(out)


def timeline_label(date_str: str) -> tuple[str, str]:
    """Return (year, label) for 'YYYY', 'YYYY-MM' or 'YYYY-MM-DD'."""
    parts = date_str.split("-")
    year = parts[0]
    if len(parts) == 1:
        return year, ""
    month = dt.date(int(year), int(parts[1]), 1)
    if len(parts) == 2:
        return year, f"{month:%B}"
    return year, f"{month:%B} {int(parts[2])}"


def render_timeline(entries) -> str:
    entries = sorted(entries, key=lambda e: e["date"], reverse=True)
    out, year_open = [], None
    for e in entries:
        year, label = timeline_label(e["date"])
        if year != year_open:
            if year_open is not None:
                out.append("</ol>")
            out.append(f'<h3 class="year">{esc(year)}</h3><ol class="events">')
            year_open = year
        url = safe_url(e.get("url", ""))
        title = esc(e["title"])
        if url:
            title = f'<a href="{esc(url)}" rel="noopener">{title}</a>'
        when = f'<time datetime="{esc(e["date"])}">{esc(label)}</time>' if label else ""
        note = f'<p>{esc(e["note"])}</p>' if e.get("note") else ""
        out.append(f"<li>{when}<h4>{title}</h4>{note}</li>")
    if year_open is not None:
        out.append("</ol>")
    return "\n".join(out)


def days_until(target: dt.datetime, now: dt.datetime) -> int:
    return max(0, math.ceil((target - now).total_seconds() / 86400))


def render_countdowns(countdowns, now) -> tuple[str, str]:
    """Return (hero html, secondary html)."""
    rendered = []
    for c in countdowns:
        target = dt.datetime.fromisoformat(c["date"]).replace(tzinfo=UTC)
        url = safe_url(c.get("url", ""))
        source = f' <a href="{esc(url)}" rel="noopener">Source</a>' if url else ""
        rendered.append((c, target, source))
    if not rendered:
        return "", ""
    c, target, source = rendered[0]
    hero = (
        f'<div class="primary"><p class="count"><span class="num" data-countdown="{esc(target.isoformat())}">'
        f'{days_until(target, now):,}</span>'
        f'<span class="what">days {esc(c["label"])}</span></p>'
        f'<p class="why">{esc(c.get("note", ""))}{source}</p></div>'
    )
    rest = []
    for c, target, source in rendered[1:]:
        rest.append(
            f'<li><span class="num" data-countdown="{esc(target.isoformat())}">{days_until(target, now):,}</span> '
            f'days {esc(c["label"])}.{source}</li>'
        )
    return hero, ('<ul class="more-clocks">' + "".join(rest) + "</ul>") if rest else ""


STATUS_CLASS = {"Built in": "built", "Partial": "partial", "Proposal": "proposal", "None yet": "none"}


def render_chains(chains) -> str:
    rows = []
    for ch in chains:
        url = safe_url(ch.get("url", ""))
        name = esc(ch["name"])
        if url:
            name = f'<a href="{esc(url)}" rel="noopener">{name}</a>'
        cls = STATUS_CLASS.get(ch["status"], "none")
        rows.append(
            f'<tr><th scope="row">{name}</th>'
            f'<td><span class="status {cls}">{esc(ch["status"])}</span></td>'
            f'<td>{esc(ch["note"])}</td></tr>'
        )
    return "\n".join(rows)


def render_sale(site) -> str:
    target = site.get("sale_url") or ""
    contact = site.get("sale_contact") or ""
    if contact and not target:
        target = f"mailto:{contact}?subject=" + urllib.parse.quote(f"Inquiry about {site['domain']}")
    if not target:
        return ""
    if not (target.startswith("mailto:") or safe_url(target)):
        return ""
    return (f'<p class="sale">{esc(site["domain"])} is available for acquisition. '
            f'<a href="{esc(target)}">Make an inquiry</a></p>')


def render_rss(items, site, now) -> bytes:
    rss = ET.Element("rss", version="2.0")
    ch = ET.SubElement(rss, "channel")
    ET.SubElement(ch, "title").text = site["title"]
    ET.SubElement(ch, "link").text = site["base_url"]
    ET.SubElement(ch, "description").text = site["tagline"]
    ET.SubElement(ch, "lastBuildDate").text = email.utils.format_datetime(now)
    for it in items:
        node = ET.SubElement(ch, "item")
        ET.SubElement(node, "title").text = f"{it['title']} ({it['source']})"
        ET.SubElement(node, "link").text = it["link"]
        ET.SubElement(node, "guid", isPermaLink="true").text = it["link"]
        ET.SubElement(node, "pubDate").text = email.utils.format_datetime(it["date"])
    return b'<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(rss, encoding="utf-8")


def build(out_dir: Path, now: dt.datetime, offline: bool = False,
          max_age_days: int | None = None, fixtures_dir: Path | None = None) -> dict:
    site = load_json(ROOT / "config/site.json")
    feeds = load_json(ROOT / "config/feeds.json")
    timeline = load_json(ROOT / "data/timeline.json")
    countdowns = load_json(ROOT / "data/countdowns.json")
    chains = load_json(ROOT / "data/chains.json")

    log(f"Fetching {len(feeds)} feeds{' (offline fixtures)' if offline else ''}...")
    raw, failures = collect(feeds, site, offline, fixtures_dir or ROOT / "tests/fixtures")
    items = select(dedupe(raw), now,
                   max_age_days or site.get("max_age_days", 45),
                   site.get("max_items", 60), site.get("max_per_feed", 8))
    log(f"Kept {len(items)} headlines; {len(failures)} feed(s) failed.")

    hero_clock, more_clocks = render_countdowns(countdowns, now)
    page = string.Template((ROOT / "templates/page.html").read_text(encoding="utf-8")).substitute(
        title=esc(site["title"]),
        description=esc(site["description"]),
        tagline=esc(site["tagline"]),
        base_url=esc(site["base_url"]),
        css=(ROOT / "templates/style.css").read_text(encoding="utf-8"),
        js=(ROOT / "templates/script.js").read_text(encoding="utf-8"),
        updated_iso=esc(now.isoformat(timespec="seconds")),
        updated_label=esc(f"{month_day(now)}, {now:%H:%M} UTC"),
        hero_clock=hero_clock,
        more_clocks=more_clocks,
        headlines=render_headlines(items, now),
        timeline=render_timeline(timeline),
        chains=render_chains(chains),
        chains_asof=esc(site.get("chains_as_of", "")),
        sale=render_sale(site),
        year=now.year,
    )

    if out_dir.exists():
        shutil.rmtree(out_dir)
    shutil.copytree(ROOT / "static", out_dir)
    (out_dir / "index.html").write_text(page, encoding="utf-8")
    (out_dir / "feed.xml").write_bytes(render_rss(items, site, now))
    (out_dir / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f'<url><loc>{esc(site["base_url"])}/</loc><lastmod>{now.date().isoformat()}</lastmod></url></urlset>\n',
        encoding="utf-8")
    return {"items": len(items), "failures": failures, "feeds": len(feeds)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="dist", help="output folder (default: dist)")
    ap.add_argument("--offline", action="store_true", help="read tests/fixtures instead of fetching")
    ap.add_argument("--now", help="pretend the build runs at this ISO time (for previews)")
    ap.add_argument("--max-age-days", type=int, help="override how far back headlines go")
    args = ap.parse_args(argv)

    now = parse_date(args.now) if args.now else dt.datetime.now(UTC).replace(microsecond=0)
    result = build(ROOT / args.out, now, args.offline, args.max_age_days)

    # Refuse to publish an empty page: if nothing came in, fail so the
    # previous deployment stays live.
    if result["items"] == 0:
        log("No headlines at all; failing so the last good version stays online.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
