# jlpt-feeds

Per-JLPT-level RSS feeds merged from Sean's Japanese podcasts.

## Why

Japanese learning podcasts pitch at a level, but no podcast app can give
you "everything at N4" across shows. This service republishes episodes
from a fixed set of source feeds as five level feeds, so a podcast app
can subscribe to exactly one level.

## How it works

- Polls the source feeds in `config.json` every 30 minutes
(`POLL_SECONDS`), caches episodes in memory.
- Classifies each episode, in order:
1. `fixed_levels` in `config.json` for by-design shows (e.g. the JLPT
N3 past-exam listening show, N4＆N5ながラジオ).
2. Levels named in the episode title: singles (`N4`) and ranges
(``, `N5–N4`) expanded to every level in the range — a range
episode appears in each of its level feeds.
3. `classifications.json` (path from `CLASSIFICATIONS_PATH`, default
`/data/classifications.json`): a JSON object mapping episode guid
(fallback: enclosure URL) to a list of levels, e.g.
`{"<guid>": ["N4"]}`. Written by an external classification
pipeline; the service re-reads it when it changes, no restart.
4. Otherwise the episode is not published.
- Serves `GET /feed/n1.xml` … `/feed/n5.xml`: RSS 2.0 + iTunes tags,
newest first, capped at the 1000 most recent episodes per level. Item
titles are prefixed with the show name (`[Japanese with Shun] …`);
enclosures point at the original audio — nothing is copied or
re-hosted.
- `GET /healthz` returns 200.
- Python 3 standard library only; single-file app (`app.py`).

## Run

```sh
docker build -t jlpt-feeds.
docker run -p 8080:8080 -v jlpt-data:/data jlpt-feeds
# or: PORT=8080 python3 app.py
```

Then subscribe to e.g. `http://localhost:8080/feed/n4.xml` in a podcast
app.

## Tests

```sh
python3 -m unittest discover -s tests
```
