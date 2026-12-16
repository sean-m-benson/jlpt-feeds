#!/usr/bin/env python3
"""jlpt-feeds: per-JLPT-level RSS feeds merged from Japanese podcasts.

Polls the source feeds in config.json and republishes their episodes as
five feeds (/feed/n1.xml ... /feed/n5.xml), one per JLPT level. An episode
lands in a level feed when, in order:

1. its show has fixed_levels in config.json, or
2. its title names levels (singles like "N4", ranges like "N5-N4"
   expanded to every level in the range), or
3. classifications.json (CLASSIFICATIONS_PATH) maps its guid (fallback:
   enclosure URL) to levels -- written by an external pipeline; changes
   are picked up without a restart.

Otherwise the episode is not published. Enclosures point at the original
audio; nothing is copied or re-hosted.
"""

import json
import os
import re
import threading
import time
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import formatdate, parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.sax.saxutils import escape, quoteattr

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.environ.get("CONFIG_PATH", os.path.join(HERE, "config.json"))
ART_DIR = os.path.join(HERE, "art")
CLASSIFICATIONS_PATH = os.environ.get("CLASSIFICATIONS_PATH", "/data/classifications.json")
POLL_SECONDS = int(os.environ.get("POLL_SECONDS", "1800"))
PORT = int(os.environ.get("PORT", "8080"))
LEVELS = ["N1", "N2", "N3", "N4", "N5"]
PER_SOURCE_CAP = 1500
PER_FEED_CAP = 5000
USER_AGENT = "jlpt-feeds/1.0"
ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
EPOCH = datetime.min.replace(tzinfo=timezone.utc)

_lock = threading.Lock()
_episodes = []  # all parsed episodes, newest first
_poll_gen = 0
_classifications = {}
_classifications_mtime = None
_feed_cache = {}


def parse_levels(title):
    """JLPT levels named in a title; ranges expand to every level inside."""
    text = unicodedata.normalize("NFKC", title).upper()
    found = set()
    range_spans = []
    for m in re.finditer(r"N([1-9])\s*-\s*N([1-9])", text):
        lo, hi = sorted((int(m.group(1)), int(m.group(2))))
        found.update(n for n in range(lo, hi + 1) if 1 <= n <= 5)
        range_spans.append(m.span())
    for m in re.finditer(r"N([1-5])", text):
        if not any(s <= m.start() < e for s, e in range_spans):
            found.add(int(m.group(1)))
    return {f"N{n}" for n in found}


def load_classifications():
    """Re-read classifications.json when its mtime changes."""
    global _classifications, _classifications_mtime
    try:
        mtime = os.path.getmtime(CLASSIFICATIONS_PATH)
    except OSError:
        mtime = None
    if mtime == _classifications_mtime:
        return
    data = {}
    if mtime is not None:
        try:
            with open(CLASSIFICATIONS_PATH, encoding="utf-8") as f:
                raw = json.load(f)
            data = {k: [lv for lv in v if lv in LEVELS] for k, v in raw.items()}
        except (OSError, ValueError) as e:
            print(f"classifications: keeping previous ({e})", flush=True)
            _classifications_mtime = mtime
            return
    _classifications = data
    _classifications_mtime = mtime


def episode_levels(ep):
    source = ep["source"]
    if source.get("fixed_levels"):
        return set(source["fixed_levels"])
    levels = parse_levels(ep["title"])
    if levels:
        return levels
    for key in (ep["guid"], ep["enclosure_url"]):
        if key and key in _classifications:
            return set(_classifications[key])
    return set()


def parse_pubdate(text):
    if not text:
        return None
    try:
        dt = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if dt is not None and dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def fetch_source(source):
    req = urllib.request.Request(source["feed_url"], headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as r:
        root = ET.fromstring(r.read())
    episodes = []
    for item in root.findall(".//item")[:PER_SOURCE_CAP]:
        enc = item.find("enclosure")
        if enc is None or not enc.get("url"):
            continue
        pub_raw = (item.findtext("pubDate") or "").strip()
        episodes.append({
            "source": source,
            "show": source["name"],
            "title": (item.findtext("title") or "").strip(),
            "guid": (item.findtext("guid") or "").strip(),
            "pub_raw": pub_raw,
            "pub_dt": parse_pubdate(pub_raw),
            "description": item.findtext("description") or "",
            "duration": item.findtext(f"{ITUNES}duration") or "",
            "enclosure_url": enc.get("url"),
            "enclosure_type": enc.get("type") or "audio/mpeg",
            "enclosure_length": enc.get("length") or "0",
        })
    episodes.sort(key=lambda e: e["pub_dt"] or EPOCH, reverse=True)
    return episodes


def poll(sources):
    global _episodes, _poll_gen
    while True:
        load_classifications()
        all_eps, stats = [], []
        for source in sources:
            try:
                eps = fetch_source(source)
            except Exception as e:
                print(f"poll: {source['id']} failed: {e}", flush=True)
                stats.append((source["id"], 0, 0))
                continue
            classified = sum(1 for ep in eps if episode_levels(ep))
            stats.append((source["id"], len(eps), classified))
            all_eps.extend(eps)
        all_eps.sort(key=lambda e: e["pub_dt"] or EPOCH, reverse=True)
        with _lock:
            _episodes = all_eps
            _poll_gen += 1
            _feed_cache.clear()
        for sid, seen, classified in stats:
            print(f"poll: {sid}: {seen} episodes, {classified} classified", flush=True)
        total = {lv: 0 for lv in LEVELS}
        for ep in all_eps:
            for lv in episode_levels(ep):
                total[lv] += 1
        print(f"poll: cycle done: {len(all_eps)} episodes, per level {total}", flush=True)
        time.sleep(POLL_SECONDS)


def render_feed(level, host):
    with _lock:
        key = (_poll_gen, _classifications_mtime)
        if _feed_cache.get("key") == key and level in _feed_cache:
            return _feed_cache[level]
        eps = list(_episodes)
    items = [ep for ep in eps if level in episode_levels(ep)][:PER_FEED_CAP]
    base = f"https://{host}"
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd" '
           'xmlns:atom="http://www.w3.org/2005/Atom">',
           "<channel>",
           f"<title>JLPT {level} - Japanese listening (all shows)</title>",
           f"<link>{escape(base)}/</link>",
           f'<atom:link href="{escape(base)}/feed/{level.lower()}.xml" rel="self" '
           'type="application/rss+xml"/>',
           f"<description>Japanese podcast episodes classified as JLPT {level}, "
           "merged from all source shows.</description>",
           "<language>ja</language>",
           f"<lastBuildDate>{formatdate()}</lastBuildDate>"]
    art_file = os.path.join(ART_DIR, level.lower() + ".png")
    if os.path.exists(art_file):
        art_url = f"{base}/art/{level.lower()}.png"
        out.append(f'<itunes:image href="{escape(art_url)}"/>')
        out.append(f"<image><url>{escape(art_url)}</url>"
                   f"<title>JLPT {level} - Japanese listening (all shows)</title>"
                   f"<link>{escape(base)}/</link></image>")
    for ep in items:
        out.append("<item>")
        out.append(f"<title>{escape('[' + ep['show'] + '] ' + ep['title'])}</title>")
        if ep["guid"]:
            out.append(f'<guid isPermaLink="false">{escape(ep["guid"])}</guid>')
        if ep["pub_raw"]:
            out.append(f"<pubDate>{escape(ep['pub_raw'])}</pubDate>")
        if ep["description"]:
            out.append(f"<description>{escape(ep['description'])}</description>")
        out.append(f"<enclosure url={quoteattr(ep['enclosure_url'])} "
                   f"length={quoteattr(ep['enclosure_length'])} "
                   f"type={quoteattr(ep['enclosure_type'])}/>")
        if ep["duration"]:
            out.append(f"<itunes:duration>{escape(ep['duration'])}</itunes:duration>")
        out.append("</item>")
    out.append("</channel></rss>")
    xml = "\n".join(out)
    with _lock:
        if _feed_cache.get("key") != key:
            _feed_cache.clear()
            _feed_cache["key"] = key
        _feed_cache[level] = xml
    return xml


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self._serve(send_body=True)

    def do_HEAD(self):
        self._serve(send_body=False)

    def _serve(self, send_body):
        path = self.path.split("?")[0]
        if path == "/healthz":
            body = b"ok"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if send_body:
                self.wfile.write(body)
            return
        m = re.fullmatch(r"/art/(n[1-5])\.png", path)
        if m:
            fpath = os.path.join(ART_DIR, m.group(1) + ".png")
            if not os.path.exists(fpath):
                self.send_error(404)
                return
            with open(fpath, "rb") as fh:
                body = fh.read()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if send_body:
                self.wfile.write(body)
            return
        m = re.fullmatch(r"/feed/(n[1-5])\.xml", path)
        if not m:
            self.send_error(404)
            return
        load_classifications()
        host = self.headers.get("Host", "jlpt.home.arpa")
        body = render_feed(m.group(1).upper(), host).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if send_body:
            self.wfile.write(body)

    def log_message(self, *args):
        pass


def main():
    with open(CONFIG_PATH, encoding="utf-8") as f:
        sources = json.load(f)["sources"]
    threading.Thread(target=poll, args=(sources,), daemon=True).start()
    print(f"jlpt-feeds: {len(sources)} sources, polling every {POLL_SECONDS}s, "
          f"listening on :{PORT}", flush=True)
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
