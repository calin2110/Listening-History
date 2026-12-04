#!/usr/bin/env python3
"""
Local server for merged Spotify, Tidal and Apple Music listening history, for one or more people.

    python server.py --spotify ./spotify_export --tidal ./tidal_export
    python server.py --person Alice ./alice --person Bob ./bob_spotify ./bob_tidal.csv --open

Then open http://127.0.0.1:8000 in your browser.

Each --person takes a name and any mix of files and folders (folders are
searched recursively). Exports are recognized by name and contents:
  Spotify      streaming history .json files
  Tidal        the streaming .csv (artist_name, track_title, ...)
  Apple Music  "Apple Music Play Activity.csv", plus "Apple Music Library
               Tracks.json" and "Apple Music - Play History Daily
               Tracks.csv" from the same export to look up artists
--spotify / --tidal still work for a single person (named by --name).
Needs DuckDB (pip install duckdb); everything else is the standard library.

Data lives in music.duckdb (--db): each person's exports are read once and kept
there, identified by a SHA-256 of the files' contents, so restarts with the same
files skip reading them; lyrics, music info and cover links are kept per song,
by the artist and full song title as written. The stats are SQL queries.

API (all GET, JSON unless noted). Common parameters:
  from, to      YYYY-MM-DD (inclusive), empty = open
  people        person ids to include, e.g. 0,1 (default: everyone)
  by            plays|minutes|score: the per-person value used for joint scores
  half          decay half-life in days (0 = off)
  minplay       ignore plays shorter than this many seconds (e.g. 30)

  /api/meta       date range, years, people, counts
  /api/tracks     ranked list. Extra: q, sort, page, size, min (minutes),
                  level=track|artist|album, view=top|rediscover|d<person id>,
                  gap (days, for rediscover), w (weights), common (0/1),
                  formula=entropy|logsum|harmonic, norm (0/1)
                  sort: total|score|joint|spotify|tidal|apple|plays|last|artist|title|
                        p<id>|climb|skip_hi|skip_lo
  /api/detail     ?k=<key>: timeline, per-person stats and (for artists and
                  albums) top tracks of one item
  /api/insights   taste match, daily/consecutive song, artist and album records,
                  listening clock, places
  /api/fun        per person: badges, top songs/artists, biggest day, longest
                  streak and the top song of each period ("eras"); era=day|month|
                  quarter|half|year (default month)
  /api/clock      per person: listening per hour of the day; per 3-hour block
                  (Demon hours, Ghost hours, ...) its share, top artist and the
                  songs played unusually often in it
  /api/more       per person: sessions (openers, closers), seasons, weekdays,
                  Christmas, chosen vs served, devices, places, love-hate songs,
                  milestones
  /api/time       per person: comebacks, ever-present songs, flings, slow
                  burners, on this day; per pair: who found shared songs first
  /api/cover      ?k=<key>: the cover image, downloaded once and then served from the covers/
                  folder; s=small for a thumbnail
  /api/albums     album habits (start to finish, complete, one-song, deep cuts) and, for 2+
                  people, plot twists: songs/albums whose top listener isn't the artist's biggest fan
  /api/hidden     artists left out of all stats; add=<artist key> / remove=<key> / clear=1;
                  focus on some artists only: only=<key> / only_remove=<key> / only_clear=1
  /api/artists    ?q=<name>: artists matching a name, for the "Hide artists" picker
  /api/music      genres, decades, nostalgia, song lengths (from music info looked up so far)
  /api/preview    ?k=<track key>: {"url": 30-second preview} from the iTunes Search API;
                  audio=1 returns the clip itself
  /api/hitster    shared songs with release years and previews, weighted by shared popularity
  /api/lyrics     ?k=<track key>: {"text": "..."} or {"text": null} (cached)
  /api/extras     part=taste|sync|unusual (default: all). per person: A–Z of artists, title words (dark vs light), one-hit wonders;
                  per pair: telepathy (same song within an hour, out of nowhere), most in-sync day
  /api/moods      per person: song moods (from lyrics) overall, by time of day, season and month;
                  the words you hear most in lyrics, lyric records
  /api/arena      ?drafter=<id>&guesser=<id>[&english=0]: Lyrics Arena songs: English lyrics only,
                  difficulty tier for the guesser, rarity, story and themed packs (docs/lyrics-arena.md)
  /api/arena/lyrics  ?k=<track key>: lyrics and their language
  /api/arena/block   song=<key> or artist=<name> (undo=1): songs that don't work for the lyrics game
  /api/roulette   ?people=<id>: random songs you loved but haven't played in over a year
  /api/versus     ?a=&b=&artist=: two people, one artist: rounds, who owns which song, timelines;
                  without artist: suggested close fights
  /api/concerts   your concerts with quick stats; add=1&artist=&date=&city=&people= / remove=<id>
  /api/concert    ?id=<concert id>: songs to prepare: popular songs (Deezer/iTunes), forgotten
                  favourites, songs to learn, deep cuts (setlists are never fetched: no spoilers)
"""

import argparse
import bisect
import contextlib
import csv
import glob
import hashlib
import io
import json
import math
import mimetypes
import os
import random
import re
import signal
import sys
import threading
import time
import traceback
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from collections import Counter, OrderedDict, defaultdict, deque
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    from zoneinfo import ZoneInfo
except ImportError:                                    # Python < 3.9
    ZoneInfo = None

try:
    import duckdb
except ImportError:
    sys.exit("This server keeps its data in DuckDB. Install it once with:  pip install duckdb")

UA = "Mozilla/5.0 (music-stats local server)"
HERE = os.path.dirname(os.path.abspath(__file__))
DAY = 86400

# ---------------------------------------------------------------- matching --

def _base_norm(s):
    s = unicodedata.normalize("NFKC", s or "").casefold()
    s = s.replace("’", "'").replace("‘", "'").replace("`", "'")
    return re.sub(r"\s+", " ", s).strip()


def _strip_accents(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def norm_title(s, fuzzy):
    s = _base_norm(s)
    if fuzzy:
        s = _strip_accents(s)
        s = re.sub(r"\s*[\(\[](feat\.?|ft\.?|with|featuring)\s[^\)\]]*[\)\]]", "", s)
        s = re.sub(r"\s+-\s+[^-]*remaster[^-]*$", "", s)
        s = re.sub(r"\s*[\(\[][^\)\]]*remaster[^\)\]]*[\)\]]", "", s)
    return s.strip()


def norm_artist(s, fuzzy):
    s = _base_norm(s)
    if fuzzy:
        s = _strip_accents(s)
        s = re.split(r",|;| & | feat\.? | ft\.? | featuring ", s)[0]
    return s.strip()


def norm_album(s, fuzzy):
    s = _base_norm(s)
    if fuzzy:
        s = _strip_accents(s)
        s = re.sub(r"\s*[\(\[][^\)\]]*(deluxe|remaster|edition|expanded|anniversary|bonus)[^\)\]]*[\)\]]", "", s)
        s = re.sub(r"\s+-\s+[^-]*(deluxe|remaster|edition)[^-]*$", "", s)
    return s.strip()


def search_text(s):
    return _strip_accents(_base_norm(s))


# -------------------------------------------------------------- timestamps --

_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M",
            "%d/%m/%Y %H:%M:%S", "%m/%d/%Y %H:%M:%S", "%d.%m.%Y %H:%M:%S", "%Y-%m-%d")


def parse_ts(s):
    """Return a UTC epoch (float) or None. Naive times are treated as UTC."""
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s) if s > 0 else None
    s = str(s).strip()
    if not s:
        return None
    if s.isdigit():                                   # epoch seconds / ms
        n = int(s)
        return n / 1000 if n > 1e11 else float(n)
    d = None
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        base = re.sub(r"(\.\d+)?\s*(UTC|GMT|Z|[+-]\d\d:?\d\d)?$", "", s)
        for fmt in _FORMATS:
            try:
                d = datetime.strptime(base, fmt)
                break
            except ValueError:
                pass
    if d is None:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def iso_day(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d") if ts else None


def day_to_ts(s, end=False):
    if not s:
        return None
    d = datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
    return d + DAY if end else d                     # "to" is inclusive


# ------------------------------------------------------------ scoring bits --

# Streaming services. A play's source is its index here, and also the slot of
# its milliseconds in a record, so adding a service only means adding a name.
SOURCES = ("spotify", "tidal", "apple")
SPOTIFY, TIDAL, APPLE = range(3)
NSRC = len(SOURCES)

# The day in 3-hour blocks: (id, name, emoji); block = local hour // 3
DAYPARTS = (("demon", "Demon hours", "😈"), ("ghost", "Ghost hours", "👻"), ("sunrise", "Sunrise", "🌅"),
            ("coffee", "Coffee hours", "☕"), ("lunch", "Lunch break", "🍜"), ("drift", "Afternoon drift", "🌤️"),
            ("golden", "Golden hour", "🌇"), ("night", "Night drive", "🌙"))

# per-person record: [ms per source..., plays, score_ms, first_ts, last_ts, skips, plays_with_skip_info]
PLAYS, SCORE, FIRST, LAST, SKIPS, SKIP_N = range(NSRC, NSRC + 6)


def new_rec():
    return [0] * NSRC + [0, 0.0, math.inf, 0.0, 0, 0]


def rec_ms(r):
    """Total milliseconds of a record, across all services."""
    return sum(r[:NSRC])


def merge_rec(dst, src):
    if dst is None:
        return list(src)
    for i in (*range(NSRC), PLAYS, SCORE, SKIPS, SKIP_N):
        dst[i] += src[i]
    dst[FIRST] = min(dst[FIRST], src[FIRST])
    dst[LAST] = max(dst[LAST], src[LAST])
    return dst


MEASURES = {                                       # the per-person value joint scores use
    "plays": lambda r: r[PLAYS],
    "minutes": lambda r: rec_ms(r) / 60000,
    "score": lambda r: r[SCORE] / 60000,           # decayed minutes ("points")
}


# Joint score formulas. v = each included person's value (plays, minutes or
# points, possibly normalized), w = their weights. All give 0 when nobody played.

def joint_entropy(v, w):
    """Shared listening: sum of w_i * v_i * log(1 / P_i), P_i = v_i / sum(v).

    Each person's listening times the log of how much the song's total exceeds
    their own part; a person who barely shares the song adds almost nothing.
    """
    total = sum(v)
    if total <= 0:
        return 0.0
    return sum(wi * vi * math.log(total / vi) for vi, wi in zip(v, w) if vi > 0)


def joint_logsum(v, w):
    """Sum of w_i * log(1 + v_i): lenient, one person can carry a song."""
    return sum(wi * math.log1p(vi) for vi, wi in zip(v, w))


def joint_harmonic(v, w):
    """Weighted harmonic mean: sum(w) / sum(w_i / v_i); strict, follows the smallest side."""
    used = [(vi, wi) for vi, wi in zip(v, w) if wi > 0]
    if not used or any(vi <= 0 for vi, _ in used):
        return 0.0
    return sum(wi for _, wi in used) / sum(wi / vi for vi, wi in used)


FORMULAS = {"entropy": joint_entropy, "logsum": joint_logsum, "harmonic": joint_harmonic}
RANKABLE = {"total", "score", "joint", "plays", *SOURCES}


def cosine(a, b):
    """Cosine similarity of two sparse vectors (dicts)."""
    if not a or not b:
        return 0.0
    dot = sum(v * b[k] for k, v in a.items() if k in b)
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0


# ----------------------------------------------------------------- library --

class Level:
    """One way of grouping plays: by track, artist or album."""

    def __init__(self, name):
        self.name = name
        self.keys, self.title, self.sub, self.hay = [], [], [], []
        self.sort_a, self.sort_t, self.members = [], [], []
        self.of_track = []                             # track id -> group id (or -1)


class Library:
    """Everyone's plays, in DuckDB.

    The listening histories live in the store (Store, music.duckdb). At start-up the plays of
    the histories given on the command line are copied into the in-memory database "rt", one row
    per play, sorted by time, with everything the stats group by worked out once: the song, artist
    and album ids, the local day and hour (in the play's own time zone), the weekday, month and
    year. The stats are SQL queries over that table; Python only shapes their (small) results.

      rt.allp    every play                                         (i = position in time order)
      rt.act     the plays the stats see (without hidden artists)   (ART index on tid)
      rt.tracks  per song: artist id, album id, Christmas song or not
      rt.tinfo   per song: genre, release year, length, album size  (from music info, see MetaStore)
      rt.tlyr, rt.twords   per song: lyrics language, mood mix and words (see MoodStore)
    """

    def __init__(self, store, fuzzy=True, tz=None, tidal_local=False):
        self.store = store
        self.fuzzy = fuzzy
        self.tz = tz                                   # ZoneInfo, or None = this computer's time zone
        self.tidal_local = tidal_local
        self.people = []                               # names, index = person id
        self.key_to_id = {}
        self.keys, self.names, self.uris, self.albums, self.apple_ids = [], [], [], [], []
        self.meta_seed = {}                            # (artist, title) -> genre/year/length from Apple library exports
        self.undated = 0
        self.info_version, self.info_at = None, 0.0    # what rt.tinfo was last built from, and when
        self.sync_lock = threading.Lock()

    def person(self, name):
        if name not in self.people:
            self.people.append(name)
        return self.people.index(name)

    # ---------------------------------------------------------------- SQL --
    def q(self, sql, params=None):
        """Run a query on this thread's DuckDB connection and return all rows."""
        cur = self.store.cursor()
        return cur.execute(sql, params).fetchall() if params else cur.execute(sql).fetchall()

    def run(self, sql, params=None):
        cur = self.store.cursor()
        cur.execute(sql, params) if params else cur.execute(sql)

    # Per person, over the plays of c in time order: a new run_tid / run_art / run_alb whenever the song /
    # artist / album changes (no album also breaks the run), a new sid after 30+ minutes of silence (a
    # listening session), a new arun when the album changes or 30 minutes pass (album_stats), and acut:
    # the time of the next play if it has no album (which ends an album run without counting it).
    SEQ_COLS = ("run_tid", "run_art", "run_alb", "sid", "arun", "acut")
    SEQ_KEPT = (0, 30_000)                             # minimum play lengths rt.act has them for (the page's two)

    @staticmethod
    def seq_query(c):
        """A query: the rows of c, plus SEQ_COLS."""
        return f"""WITH seq_l AS (
                SELECT *, lag(tid) OVER w AS p_tid, lag(art) OVER w AS p_art, lag(alb) OVER w AS p_alb,
                       lag(ts) OVER w AS p_ts,
                       CASE WHEN lead(i) OVER w IS NOT NULL AND lead(alb) OVER w IS NULL THEN lead(ts) OVER w END AS acut
                FROM ({c}) WINDOW w AS (PARTITION BY pid ORDER BY i))
            SELECT * EXCLUDE (p_tid, p_art, p_alb, p_ts, acut),
                   sum(CASE WHEN tid = p_tid THEN 0 ELSE 1 END) OVER v AS run_tid,
                   sum(CASE WHEN art = p_art THEN 0 ELSE 1 END) OVER v AS run_art,
                   sum(CASE WHEN alb = p_alb THEN 0 ELSE 1 END) OVER v AS run_alb,
                   sum(CASE WHEN ts - p_ts <= 1800 THEN 0 ELSE 1 END) OVER v AS sid,
                   sum(CASE WHEN alb IS NULL OR p_alb IS NULL OR p_alb <> alb OR ts - p_ts > 1800 THEN 1 ELSE 0 END)
                       OVER v AS arun,
                   acut
            FROM seq_l WINDOW v AS (PARTITION BY pid ORDER BY i ROWS UNBOUNDED PRECEDING)"""

    def _seq(self, c, minplay_ms):
        """c (counted plays, all columns) with run, session and album-run ids. rt.act has them for every
        dated play, and for the plays of 30 s or more; a time frame only cuts runs at its edges, which
        grouping handles. Other minimum lengths change which plays follow each other: worked out here."""
        if not minplay_ms:
            return c
        if minplay_ms in self.SEQ_KEPT:
            return (f"SELECT * REPLACE ({', '.join(f'{x}_{minplay_ms // 1000} AS {x}' for x in self.SEQ_COLS)}) "
                    f"FROM ({c})")
        kept = [f"{x}_{m // 1000}" if m else x for m in self.SEQ_KEPT for x in self.SEQ_COLS]
        return self.seq_query(f"SELECT * EXCLUDE ({', '.join(kept)}) FROM ({c})")

    @staticmethod
    def frame(lo_ts, hi_ts, col="ts"):
        """SQL condition for plays in [lo_ts, hi_ts). Without a start, undated plays (time 0) count too."""
        parts = []
        if lo_ts is not None:
            parts.append(f"{col} >= {float(lo_ts)!r}::DOUBLE")
        if hi_ts is not None:
            parts.append(f"{col} < {float(hi_ts)!r}::DOUBLE")
        return " AND ".join(parts) or "TRUE"

    @staticmethod
    def ids(xs):
        """An SQL list of integer ids, e.g. (0, 1)."""
        xs = [int(x) for x in xs]
        return "(" + ", ".join(map(str, xs)) + ")" if xs else "(NULL)"

    def song_names(self, tid):
        """The ways this song is written in the histories, as (artist, full title) pairs: the usual
        spelling first. Everything looked up per song is stored under these exact names."""
        return self.spellings[tid]

    # ------------------------------------------------------------ indexing --
    def finalize(self, parts, hidden=()):
        """parts: [(dataset id, person id)] in the order given on the command line."""
        t0 = time.time()
        self.run("""CREATE OR REPLACE TABLE rt.raw AS
            SELECT r.*, p.pid, p.ord::BIGINT * 4294967296 + r.seq AS pos
            FROM raw_plays r
            JOIN (SELECT unnest($ids) AS dataset, unnest($pids) AS pid, unnest($ords) AS ord) p USING (dataset)""",
                 {"ids": [d for d, _ in parts], "pids": [p for _, p in parts], "ords": list(range(len(parts)))})

        # songs: every (artist, title) spelling, in the order they first appear in the exports
        rows = self.q("""SELECT artist, title, sum(ms + 1), min(pos),
                                arg_min(uri, pos) FILTER (WHERE uri <> ''), min(pos) FILTER (WHERE uri <> ''),
                                arg_min(apple_id, pos) FILTER (WHERE apple_id <> ''),
                                min(pos) FILTER (WHERE apple_id <> '')
                         FROM rt.raw GROUP BY artist, title ORDER BY min(pos)""")
        uri_pos, aid_pos = [], []
        var_a, var_t, var_tid = [], [], []
        for artist, title, w, _, uri, upos, aid, apos in rows:
            key = (norm_artist(artist, self.fuzzy), norm_title(title, self.fuzzy))
            tid = self.key_to_id.get(key)
            if tid is None:
                tid = self.key_to_id[key] = len(self.keys)
                self.keys.append("\t".join(key))
                self.names.append(Counter())
                self.uris.append(None)
                self.albums.append(Counter())
                self.apple_ids.append(None)
                uri_pos.append(None)
                aid_pos.append(None)
            self.names[tid][(artist, title)] += int(w)
            if uri and (uri_pos[tid] is None or upos < uri_pos[tid]):
                self.uris[tid], uri_pos[tid] = uri, upos
            if aid and (aid_pos[tid] is None or apos < aid_pos[tid]):
                self.apple_ids[tid], aid_pos[tid] = aid, apos
            var_a.append(artist)
            var_t.append(title)
            var_tid.append(tid)
        variant_tid = {(a, t): tid for a, t, tid in zip(var_a, var_t, var_tid)}
        for artist, title, album, w in self.q("""SELECT artist, title, album, sum(ms + 1) FROM rt.raw
                                                WHERE album <> '' GROUP BY ALL ORDER BY min(pos)"""):
            self.albums[variant_tid[(artist, title)]][album] += int(w)
        for artist, title, *m in self.q("""SELECT l.artist, l.title, l.genre, l.year, l.duration_ms, l.track_count, l.track_no
                                          FROM library_info l
                                          JOIN (SELECT unnest($ids) AS dataset, unnest($ords) AS ord) p USING (dataset)
                                          ORDER BY p.ord, l.seq""",
                                       {"ids": [d for d, _ in parts], "ords": list(range(len(parts)))}):
            self.meta_seed.setdefault((artist, title), dict(zip(("genre", "year", "duration_ms", "track_count",
                                                                 "track_no"), m)))

        n = len(self.keys)
        self.display = [c.most_common(1)[0][0] for c in self.names]
        self.spellings = [[n for n, _ in c.most_common()] for c in self.names]   # most played first
        self.album_name = [c.most_common(1)[0][0] if c else None for c in self.albums]

        # tracks
        tr = Level("track")
        for tid in range(n):
            a, t = self.display[tid]
            tr.keys.append(self.keys[tid])
            tr.title.append(t)
            tr.sub.append(a)
            tr.hay.append(search_text(f"{a} {t} {self.album_name[tid] or ''}"))
            tr.sort_a.append(search_text(a))
            tr.sort_t.append(search_text(t))
            tr.members.append([tid])
            tr.of_track.append(tid)

        # artists: grouped by the normalized artist part of the track key
        ar = Level("artist")
        art_ids, art_names = {}, []
        for tid in range(n):
            akey = self.keys[tid].split("\t")[0]
            gid = art_ids.get(akey)
            if gid is None:
                gid = art_ids[akey] = len(ar.keys)
                ar.keys.append("a:" + akey)
                ar.members.append([])
                art_names.append(Counter())
            ar.members[gid].append(tid)
            ar.of_track.append(gid)
            for (a, _), c in self.names[tid].items():
                art_names[gid][a] += c
        for gid, c in enumerate(art_names):
            name = c.most_common(1)[0][0]
            ar.title.append(name)
            ar.sub.append("")
            ar.hay.append(search_text(name))
            ar.sort_a.append(search_text(name))
            ar.sort_t.append(search_text(name))

        # albums: only tracks whose album is known (Spotify data has it, Tidal doesn't)
        al = Level("album")
        alb_ids = {}
        for tid in range(n):
            name = self.album_name[tid]
            if not name:
                al.of_track.append(-1)
                continue
            akey = self.keys[tid].split("\t")[0] + "\t" + norm_album(name, self.fuzzy)
            gid = alb_ids.get(akey)
            if gid is None:
                gid = alb_ids[akey] = len(al.keys)
                al.keys.append("b:" + akey)
                al.members.append([])
                artist = ar.title[ar.of_track[tid]]
                al.title.append(name)
                al.sub.append(artist)
                al.hay.append(search_text(f"{name} {artist}"))
                al.sort_a.append(search_text(artist))
                al.sort_t.append(search_text(name))
            al.members[gid].append(tid)
            al.of_track.append(gid)

        self.levels = {"track": tr, "artist": ar, "album": al}
        self.key_index = {}
        for lvl in self.levels.values():
            for i, k in enumerate(lvl.keys):
                self.key_index[k] = (lvl, i)

        self.run("""CREATE OR REPLACE TABLE rt.variants AS
                    SELECT unnest($a) AS artist, unnest($t) AS title, unnest($tid)::INTEGER AS tid""",
                 {"a": var_a, "t": var_t, "tid": var_tid})
        xmas = [bool(self.XMAS.search(self.display[t][1]) or self.XMAS.search(self.album_name[t] or ""))
                for t in range(n)]
        self.run("""CREATE OR REPLACE TABLE rt.tracks AS
                    SELECT unnest($tid)::INTEGER AS tid, unnest($art)::INTEGER AS art,
                           nullif(unnest($alb), -1)::INTEGER AS alb, unnest($xmas) AS xmas""",
                 {"tid": list(range(n)), "art": ar.of_track, "alb": al.of_track, "xmas": xmas})

        # every play, in time order (ties: the order of the exports on the command line)
        self.run("""CREATE OR REPLACE TABLE rt.allp0 AS
            SELECT (row_number() OVER (ORDER BY r.ts, r.pos) - 1)::INTEGER AS i, r.ts::DOUBLE AS ts, v.tid,
                   r.pid::SMALLINT AS pid, r.source::TINYINT AS src, r.ms::BIGINT AS ms, r.skipped::TINYINT AS skipped,
                   r.place, r.tzname, r.mode, r.device
            FROM rt.raw r JOIN rt.variants v USING (artist, title)""")
        self.run("DROP TABLE rt.raw")
        self._local_time()
        self.run("CREATE OR REPLACE TABLE rt.tinfo (tid INTEGER, genre VARCHAR, year INTEGER, duration_ms BIGINT, "
                 "track_count INTEGER)")
        moods = ", ".join(f"m_{m} DOUBLE" for m, _, _ in MOODS)
        self.run(f"CREATE OR REPLACE TABLE rt.tlyr (tid INTEGER, inst BOOLEAN, lang VARCHAR, nw INTEGER, uniq INTEGER, "
                 f"has BOOLEAN, top VARCHAR, share DOUBLE, {moods})")
        self.run("CREATE OR REPLACE TABLE rt.twords (tid INTEGER, word VARCHAR, c INTEGER)")
        self.undated = self.q("SELECT count(*) FROM rt.allp WHERE ts = 0")[0][0]

        self.credits = self._credits()
        self.credit_ms = Counter()                       # listening per credited artist name, hidden or not
        for tid, ms in self.q("SELECT tid, sum(ms) FROM rt.allp GROUP BY tid"):
            for name in self.credits[tid]:
                self.credit_ms[name] += int(ms)
        self.credit_hay = {n: search_text(t) for n, t in self.credit_title.items()}
        self.index_s = time.time() - t0
        self.set_hidden(hidden)

    def _local_time(self):
        """Local day, hour and weekday of every play, in the play's own time zone: Tidal rows carry a zone
        name, Apple rows an offset from UTC; everything else uses --tz or this computer's zone. Offsets are
        worked out once per zone and UTC day (and per play only on days a clock change happens)."""
        zones = {}

        def zone(name):
            if name == "@":                            # Tidal times that are already local: keep them as they are
                return "@"
            if name not in zones:
                z = None
                if name.startswith("offset:"):         # Apple: seconds from UTC at that moment
                    try:
                        z = timezone(timedelta(seconds=int(name[7:])))
                    except (ValueError, OverflowError):
                        z = None
                elif name and ZoneInfo:
                    try:
                        z = ZoneInfo(name)
                    except Exception:
                        z = None
                zones[name] = z or self.tz
            return zones[name]

        def offset(z, t):
            if z == "@":
                return 0
            if z is None:                              # this computer's time zone
                return time.localtime(t).tm_gmtoff
            return datetime.fromtimestamp(t, z).utcoffset().total_seconds()

        ztag = "CASE WHEN src = 1 AND $tl THEN '@' ELSE coalesce(tzname, '') END"
        zd, split = [], []
        for name, d in self.q(f"SELECT DISTINCT {ztag}, floor(ts / 86400)::INTEGER FROM rt.allp0 WHERE ts <> 0",
                              {"tl": self.tidal_local}):
            z = zone(name)
            a, b = offset(z, d * DAY), offset(z, d * DAY + DAY - 1)
            if a == b:
                zd.append((name, d, a))
            else:
                split.append((name, d))
        ioff_i, ioff = [], []
        for name, d in split:                          # a clock change that day: per play
            z = zone(name)
            for i, ts in self.q(f"SELECT i, ts FROM rt.allp0 WHERE ts <> 0 AND {ztag} = $z "
                                f"AND floor(ts / 86400)::INTEGER = $d", {"tl": self.tidal_local, "z": name, "d": d}):
                ioff_i.append(i)
                ioff.append(offset(z, ts))
        self.run("""CREATE OR REPLACE TABLE rt.zoff AS
                    SELECT unnest($z) AS z, unnest($d)::INTEGER AS d, unnest($o)::DOUBLE AS off""",
                 {"z": [x[0] for x in zd] or [""], "d": [x[1] for x in zd] or [0], "o": [x[2] for x in zd] or [0]})
        self.run("CREATE OR REPLACE TABLE rt.ioff AS SELECT unnest($i)::INTEGER AS i, unnest($o)::DOUBLE AS off",
                 {"i": ioff_i or [-1], "o": ioff or [0]})
        self.run(f"""CREATE OR REPLACE TABLE rt.allp AS
            WITH a AS (
                SELECT p.*, CASE WHEN p.ts = 0 THEN NULL ELSE p.ts + coalesce(io.off, zo.off, 0) END AS lts
                FROM rt.allp0 p
                LEFT JOIN rt.zoff zo ON zo.z = ({ztag.replace('src', 'p.src').replace('tzname', 'p.tzname')})
                                    AND zo.d = floor(p.ts / 86400)::INTEGER
                LEFT JOIN rt.ioff io ON io.i = p.i),
            b AS (SELECT *, floor(lts / 86400)::INTEGER AS le, floor(ts / 86400)::INTEGER AS ue FROM a)
            SELECT i, ts, b.tid, pid, src, ms, skipped, place, mode, device,
                   CASE WHEN lts IS NULL THEN 0 ELSE le + 719163 END AS lday,       -- date ordinal (0 = no date)
                   DATE '1970-01-01' + le AS ldate,
                   floor((lts - le * 86400.0) / 3600)::SMALLINT AS hour,
                   ((le + 719162) % 7)::SMALLINT AS wd,                             -- Monday = 0
                   year(DATE '1970-01-01' + le)::SMALLINT AS lyear,
                   month(DATE '1970-01-01' + le)::TINYINT AS lmonth,
                   (year(DATE '1970-01-01' + le) * 12 + month(DATE '1970-01-01' + le) - 1)::INTEGER AS lym,
                   year(DATE '1970-01-01' + ue)::SMALLINT AS uyear,                -- UTC
                   month(DATE '1970-01-01' + ue)::TINYINT AS umonth,
                   t.art, t.alb
            FROM b JOIN rt.tracks t USING (tid)
            ORDER BY i""", {"tl": self.tidal_local})
        for t in ("allp0", "zoff", "ioff"):
            self.run(f"DROP TABLE rt.{t}")

    # ------------------------------------------------------- hidden artists --
    def find_artists(self, q, limit=12):
        """Artists (including ones only ever featured) whose name contains q, most listened first."""
        words = search_text(q).split()
        hits = [n for n, hay in self.credit_hay.items() if all(w in hay for w in words)] if words else []
        hits.sort(key=lambda n: -self.credit_ms[n])
        return [{"key": "a:" + n, "title": self.credit_title[n], "ms": self.credit_ms[n],
                 "hidden": "a:" + n in self.hidden, "only": "a:" + n in self.only} for n in hits[:limit]]

    def is_artist_key(self, key):
        return key.startswith("a:") and key[2:] in self.credit_title

    _SPLIT = re.compile(r",|;| & | x | feat\.? | ft\.? | featuring | with ", re.I)
    _FEAT = re.compile(r"[\(\[](?:feat|ft|with|featuring)\.?\s+([^\)\]]+)[\)\]]", re.I)

    def _credits(self):
        """Per track: every artist credited (main, co-artists, "feat." in the title), normalized.
        Also collects how each name is usually written, for the "Hide artists" search."""
        out, shown = [], defaultdict(Counter)
        art = self.levels["artist"]
        for tid in range(len(self.keys)):
            main = self.keys[tid].split("\t")[0]
            names = {main}
            shown[main][art.title[art.of_track[tid]]] += 1
            for artist, title in self.names[tid]:
                parts = [x.strip() for x in self._SPLIT.split(artist) if x.strip()]
                for feat in self._FEAT.findall(title):
                    parts += [x.strip() for x in self._SPLIT.split(feat) if x.strip()]
                for x in parts:
                    n = norm_artist(x, True)
                    if n:
                        names.add(n)
                        shown[n][x] += 1
            out.append(frozenset(names))
        self.credit_title = {n: c.most_common(1)[0][0] for n, c in shown.items()}
        return out

    def set_hidden(self, keys, only=()):
        """Leave out every play of the given artists (artist keys "a:<name>"), including songs
        they're featured on; with `only`, also leave out everything not by (or featuring) those
        artists. Then rebuild rt.act and clear all caches."""
        self.hidden = sorted(k for k in keys if self.is_artist_key(k))
        self.only = sorted(k for k in only if self.is_artist_key(k) and k not in self.hidden)
        names = {k[2:] for k in self.hidden}
        keep_names = {k[2:] for k in self.only}
        drop = sorted(tid for tid, c in enumerate(self.credits)
                      if (names and c & names) or (keep_names and not c & keep_names))
        # Plus, per person and over their dated plays in time order, ids for runs of one song / artist /
        # album, listening sessions and album runs (see seq_query), for all plays and for 30 s or more,
        # so the stats only have to group by them.
        extra = ", ".join(f"s{m}.{x} AS {x}_{m // 1000}" for m in self.SEQ_KEPT[1:] for x in self.SEQ_COLS)
        joins = " ".join(f"LEFT JOIN s{m} USING (i)" for m in self.SEQ_KEPT[1:])
        ctes = "".join(f", s{m} AS ({self.seq_query(f'SELECT * FROM a WHERE ts <> 0 AND ms >= {m}')})"
                       for m in self.SEQ_KEPT[1:])
        nulls = ", ".join(["NULL"] * len(self.SEQ_COLS) * len(self.SEQ_KEPT))
        self.run(f"""CREATE OR REPLACE TABLE rt.act AS
            WITH a AS (SELECT * FROM rt.allp WHERE tid NOT IN (SELECT unnest($drop::INTEGER[]))),
            s0 AS ({self.seq_query("SELECT * FROM a WHERE ts <> 0")}) {ctes}
            SELECT s0.*, {extra} FROM s0 {joins}
            UNION ALL
            SELECT *, {nulls} FROM a WHERE ts = 0
            ORDER BY i""", {"drop": drop})
        self.run("CREATE INDEX act_tid ON rt.act (tid)")     # point lookups: one song's or artist's plays
        self.hidden_tracks = len(drop)
        self._activate()

    def _activate(self):
        # plays per track (to pick an album's cover, sort songs by how much they're played)
        self.track_n = Counter({tid: n for tid, n in self.q("SELECT tid, count(*) FROM rt.act GROUP BY tid")})

        # who ever played what (for "discover")
        self.ever = {name: [set() for _ in self.people] for name in self.levels}
        for pid, tid in self.q("SELECT DISTINCT pid, tid FROM rt.act"):
            for name, lvl in self.levels.items():
                gid = lvl.of_track[tid]
                if gid >= 0:
                    self.ever[name][pid].add(gid)

        self.person_stats = [{"name": nm, "plays": 0, "first": None, "last": None, "last_ts": 0.0}
                             for nm in self.people]
        for pid, n, first, last in self.q("SELECT pid, count(*), min(ts) FILTER (WHERE ts <> 0), "
                                          "max(ts) FILTER (WHERE ts <> 0) FROM rt.act GROUP BY pid"):
            ps = self.person_stats[pid]
            ps.update(plays=n, first=iso_day(first) if first else None, last=iso_day(last) if last else None,
                      last_ts=last or 0.0)

        self.aggregate = lru_cache(maxsize=64)(self._aggregate)
        self.level_agg = lru_cache(maxsize=64)(self._level_agg)
        self.insights = lru_cache(maxsize=32)(self._insights)
        self.fun = lru_cache(maxsize=32)(self._fun)
        self.time_travel = lru_cache(maxsize=16)(self._time)
        self.clock = lru_cache(maxsize=32)(self._clock)
        self.more = lru_cache(maxsize=16)(self._more)
        self.match = lru_cache(maxsize=32)(self._match)
        self.extras = lru_cache(maxsize=16)(self._extras)
        self.lyrics_stats = lru_cache(maxsize=16)(self._lyrics_stats)
        self.wrapped = lru_cache(maxsize=16)(self._wrapped)
        self._albums_key = None
        self._meta = self._make_meta()

    # -------------------------------------------------------- aggregation --
    def _aggregate(self, lo_ts, hi_ts, half_s=0.0, ref=0.0, minplay_ms=0):
        """{track_id: [record or None per person]} for plays in [lo_ts, hi_ts).

        With a half-life (half_s, seconds) each play adds ms * 0.5 ** (age / half_s)
        to the score, age measured back from `ref`. Plays shorter than minplay_ms
        still count toward skips but not toward listening; a record with only
        those has PLAYS == 0 and is treated as "not played".
        """
        k = math.log(2) / half_s if half_s else 0.0
        n_people = len(self.people)
        acc = {}
        rows = self.q(f"""
            SELECT tid, pid,
                   coalesce(sum(ms) FILTER (WHERE src = 0 AND ms >= $m), 0),
                   coalesce(sum(ms) FILTER (WHERE src = 1 AND ms >= $m), 0),
                   coalesce(sum(ms) FILTER (WHERE src = 2 AND ms >= $m), 0),
                   count(*) FILTER (WHERE ms >= $m),
                   coalesce(sum(ms * exp(-$k * greatest($ref - ts, 0))) FILTER (WHERE ms >= $m), 0),
                   min(ts) FILTER (WHERE ms >= $m), max(ts) FILTER (WHERE ms >= $m),
                   coalesce(sum(skipped), 0), count(skipped)
            FROM rt.act WHERE {self.frame(lo_ts, hi_ts)}
            GROUP BY tid, pid ORDER BY min(i)""", {"m": minplay_ms, "k": k, "ref": float(ref)})
        for tid, pid, s0, s1, s2, plays, score, first, last, skips, skip_n in rows:
            recs = acc.get(tid)
            if recs is None:
                recs = acc[tid] = [None] * n_people
            recs[pid] = [int(s0), int(s1), int(s2), plays, float(score),
                         first if first is not None else math.inf, last or 0.0, int(skips), skip_n]
        return acc
    def _level_agg(self, level, lo_ts, hi_ts, half_s=0.0, ref=0.0, minplay_ms=0):
        """Like aggregate, grouped by level. Returns (recs by id, best track per id, track count per id)."""
        agg = self.aggregate(lo_ts, hi_ts, half_s, ref, minplay_ms)
        if level == "track":
            return agg, {tid: tid for tid in agg}, {tid: 1 for tid in agg}
        lvl = self.levels[level]
        out, best, best_ms, count = {}, {}, {}, Counter()
        for tid, recs in agg.items():
            gid = lvl.of_track[tid]
            if gid < 0:
                continue
            dst = out.get(gid)
            if dst is None:
                dst = out[gid] = [None] * len(recs)
            for i, r in enumerate(recs):
                if r:
                    dst[i] = merge_rec(dst[i], r)
            ms = sum(rec_ms(r) for r in recs if r)
            count[gid] += 1
            if ms > best_ms.get(gid, -1):
                best_ms[gid], best[gid] = ms, tid
        return out, best, count

    # --------------------------------------------------------------- rows --
    def _rows(self, recs_by_id, sel, weights, measure, joint_fn, common, min_ms, normalize,
              discover=None, level="track", exclude=None):
        """Turn grouped records into scored rows for the selected people."""
        joint_mode = len(sel) > 1
        scale = [1.0] * len(sel)
        if normalize and joint_mode:
            tot = [0.0] * len(sel)
            for recs in recs_by_id.values():
                for j, pid in enumerate(sel):
                    if recs[pid] and recs[pid][PLAYS]:
                        tot[j] += measure(recs[pid])
            avg = sum(tot) / len(sel)
            scale = [avg / t if t > 0 else 0.0 for t in tot]
        others_ever = []
        if discover is not None:
            others_ever = [self.ever[level][o] for o in sel if o != discover]

        rows, hidden, not_common = [], 0, 0
        for gid, recs in recs_by_id.items():
            if exclude and gid in exclude:
                continue
            raw_ps = [recs[i] for i in sel]
            ps = [p if p and p[PLAYS] else None for p in raw_ps]   # only short plays = not played
            played = [p for p in ps if p]
            if not played:
                continue
            if discover is not None:
                if not (recs[discover] and recs[discover][PLAYS]) or any(gid in s for s in others_ever):
                    continue
            elif joint_mode and common and len(played) < len(ps):
                not_common += 1
                continue
            by_src = [sum(p[i] for p in played) for i in range(NSRC)]
            total = sum(by_src)
            if total < min_ms:
                hidden += 1
                continue
            rows.append({
                "id": gid, "total": total, "src": by_src,
                "plays": sum(p[PLAYS] for p in played),
                "first": min(p[FIRST] for p in played), "last": max(p[LAST] for p in played),
                "score": sum(p[SCORE] for p in played) / 60000,
                "skips": sum(p[SKIPS] for p in raw_ps if p), "skip_n": sum(p[SKIP_N] for p in raw_ps if p),
                "joint": joint_fn([measure(p) * sc if p else 0.0 for p, sc in zip(ps, scale)], weights),
                "per": ps,
            })
        return rows, hidden, not_common

    @staticmethod
    def _keyfn(sort, sel, measure, lvl):
        def skip_rate(r):
            return r["skips"] / r["skip_n"] if r["skip_n"] >= 5 else None
        keys = {
            "total": lambda r: -r["total"],
            "score": lambda r: -r["score"],
            "joint": lambda r: -r["joint"],
            **{name: (lambda i: lambda r: -r["src"][i])(i) for i, name in enumerate(SOURCES)},
            "plays": lambda r: -r["plays"],
            "last": lambda r: -r["last"],
            "artist": lambda r: (lvl.sort_a[r["id"]], lvl.sort_t[r["id"]]),
            "title": lambda r: (lvl.sort_t[r["id"]], lvl.sort_a[r["id"]]),
            # fewer than 5 plays with skip info: not enough data, goes last
            "skip_hi": lambda r: (skip_rate(r) is None, -(skip_rate(r) or 0)),
            "skip_lo": lambda r: (skip_rate(r) is None, skip_rate(r) or 0),
        }
        m = re.fullmatch(r"p(\d+)", sort or "")
        if m and int(m.group(1)) in sel:
            j = sel.index(int(m.group(1)))
            return lambda r: -(measure(r["per"][j]) if r["per"][j] else -1)
        return keys.get(sort)

    def _ranked(self, rows, sort, sel, measure, lvl):
        rows.sort(key=lambda r: -r["total"])           # tie-break for every sort
        keyfn = self._keyfn(sort, sel, measure, lvl)
        if keyfn:
            rows.sort(key=keyfn)
        return rows

    def last_ts(self, sel):
        return max((self.person_stats[p]["last_ts"] for p in sel), default=0.0)

    # -------------------------------------------------------------- query --
    def query(self, frm, to, q, sort, page, size, min_ms=0, half_days=0, people=None, weights=None,
              by="plays", common=True, formula="entropy", normalize=False, level="track",
              view="top", gap_days=365, minplay_s=0, cap=""):
        lvl = self.levels.get(level) or self.levels["track"]
        level = lvl.name
        sel = people or list(range(len(self.people)))
        weights = (list(weights or []) + [1.0] * len(sel))[:len(sel)]
        joint_mode = len(sel) > 1
        measure = MEASURES.get(by, MEASURES["plays"])
        joint_fn = FORMULAS.get(formula, joint_entropy)
        half_s = half_days * DAY
        minplay_ms = int(minplay_s * 1000)
        today_end = (int(time.time()) // DAY + 1) * DAY

        discover = None
        m = re.fullmatch(r"d(\d+)", view or "")
        if m and joint_mode and int(m.group(1)) in sel:
            discover, view = int(m.group(1)), "discover"
        elif view not in ("top", "rediscover"):
            view = "top"

        exclude, cutoff = None, None
        if view == "rediscover":
            # loved before the cutoff, not played by any of the selected people since
            cutoff = self.last_ts(sel) + 1 - gap_days * DAY
            lo_ts, hi_ts, ref = None, cutoff, cutoff
            recent, _, _ = self.level_agg(level, cutoff, None, 0.0, 0.0, minplay_ms)
            exclude = {gid for gid, recs in recent.items() if any(recs[p] and recs[p][PLAYS] for p in sel)}
        else:
            lo_ts, hi_ts = day_to_ts(frm), day_to_ts(to, end=True)
            # decay is measured back from the end of the frame, or from the end of today
            ref = min(hi_ts, today_end) if hi_ts is not None else today_end

        recs, best, count = self.level_agg(level, lo_ts, hi_ts, half_s, ref if half_s else 0.0, minplay_ms)
        args = (sel, weights, measure, joint_fn, common, min_ms, normalize, discover, level)
        rows, hidden, not_common = self._rows(recs, *args, exclude=exclude)

        default = "joint" if joint_mode else ("score" if half_s else "total")
        rank_sort = sort if (sort in RANKABLE or re.fullmatch(r"p\d+", sort or "")) else default
        rows = self._ranked(rows, rank_sort, sel, measure, lvl)
        rank = {r["id"]: i + 1 for i, r in enumerate(rows)}

        # movement vs. the previous period of the same length
        prev_rank, has_prev = {}, False
        if view == "top" and lo_ts is not None and hi_ts is not None:
            span = min(hi_ts, today_end) - lo_ts
            if span > 0:
                has_prev = True
                p_recs, _, _ = self.level_agg(level, lo_ts - span, lo_ts, half_s, lo_ts if half_s else 0.0, minplay_ms)
                p_rows, _, _ = self._rows(p_recs, *args)
                p_rows = self._ranked(p_rows, rank_sort, sel, measure, lvl)
                prev_rank = {r["id"]: i + 1 for i, r in enumerate(p_rows)}
        newcomer = len(prev_rank) + 1

        def move(gid):
            if not has_prev:
                return None
            return prev_rank.get(gid, newcomer) - rank[gid]

        if sort == "climb" and has_prev:
            rows.sort(key=lambda r: (-move(r["id"]), rank[r["id"]]))
        elif sort != rank_sort:
            rows = self._ranked(rows, sort, sel, measure, lvl)

        # "one song per album/artist": keep only the first (best-sorted) song of each
        if level == "track" and cap in ("album", "artist"):
            of = self.levels[cap].of_track
            seen, kept = set(), []
            for r in rows:
                g = of[r["id"]]
                if g >= 0 and g in seen:
                    continue
                if g >= 0:
                    seen.add(g)
                kept.append(r)
            rows = kept
            # ranks count only the songs that are left; movement vs. last period no longer lines up
            rank = {gid: i + 1 for i, gid in enumerate(sorted((r["id"] for r in rows), key=rank.get))}
            has_prev, prev_rank = False, {}

        per_person = [{"ms": 0, "plays": 0, "score": 0.0} for _ in sel]
        for r in rows:
            for j, p in enumerate(r["per"]):
                if p:
                    per_person[j]["ms"] += rec_ms(p)
                    per_person[j]["plays"] += p[PLAYS]
                    per_person[j]["score"] += p[SCORE] / 60000
        totals = {
            "tracks": len(rows), "hidden": hidden, "not_common": not_common,
            "plays": sum(r["plays"] for r in rows),
            **{name: sum(r["src"][i] for r in rows) for i, name in enumerate(SOURCES)},
            "score": sum(r["score"] for r in rows), "people": per_person,
        }

        words = search_text(q).split()
        view_rows = [r for r in rows if all(w in lvl.hay[r["id"]] for w in words)] if words else rows
        pages = max(1, -(-len(view_rows) // size))
        page = min(max(1, page), pages)
        is_new = lambda gid: has_prev and gid not in prev_rank
        items = [self._item(r, lvl, best, count, rank, move, is_new) for r in view_rows[(page - 1) * size: page * size]]

        return {"totals": totals, "matched": len(view_rows), "page": page, "pages": pages, "size": size,
                "ref": iso_day(ref - 1) if ref else None, "cutoff": iso_day(cutoff) if cutoff else None,
                "people": sel, "level": level, "view": view, "has_prev": has_prev,
                "match": self.match(lo_ts, hi_ts, tuple(sel), by, half_s, ref if half_s else 0.0, minplay_ms)
                         if joint_mode and view != "rediscover" else [],
                "items": items}

    def _item(self, r, lvl, best, count, rank, move, is_new):
        gid = r["id"]
        tid = best.get(gid, lvl.members[gid][0])
        uri = self.uris[tid] if lvl.name == "track" else None
        mv = move(gid)
        return {
            "key": lvl.keys[gid], "kind": lvl.name, "title": lvl.title[gid], "sub": lvl.sub[gid],
            "album": self.album_name[tid] if lvl.name == "track" else None,
            "cover_key": self.keys[tid], "n_tracks": count.get(gid, 0),
            "total": r["total"], **{name: r["src"][i] for i, name in enumerate(SOURCES)}, "plays": r["plays"],
            "score": round(r["score"], 2), "joint": round(r["joint"], 3),
            "first": iso_day(r["first"]), "last": iso_day(r["last"]),
            "skips": r["skips"], "skip_n": r["skip_n"],
            "rank": rank[gid], "move": mv, "new": is_new(gid),
            "per": [{"ms": rec_ms(p), "plays": p[PLAYS], "score": round(p[SCORE] / 60000, 2)}
                    if p else None for p in r["per"]],
            "spotify_url": f"https://open.spotify.com/track/{uri.split(':')[-1]}" if uri else None,
            "apple_id": self.apple_ids[tid] if lvl.name == "track" else None,
        }

    # -------------------------------------------------------- taste match --
    def _match(self, lo_ts, hi_ts, sel, by, half_s, ref, minplay_ms):
        """Cosine similarity between people's listening, on log(1 + value), for songs and artists."""
        measure = MEASURES.get(by, MEASURES["plays"])
        out = []
        vecs = {}
        for level in ("track", "artist"):
            recs, _, _ = self.level_agg(level, lo_ts, hi_ts, half_s, ref, minplay_ms)
            for pid in sel:
                vecs[(level, pid)] = {gid: math.log1p(measure(r[pid])) for gid, r in recs.items()
                                      if r[pid] and r[pid][PLAYS]}
        for i, a in enumerate(sel):
            for b in sel[i + 1:]:
                ta, tb = vecs[("track", a)], vecs[("track", b)]
                out.append({"a": a, "b": b,
                            "songs": round(cosine(ta, tb), 4),
                            "artists": round(cosine(vecs[("artist", a)], vecs[("artist", b)]), 4),
                            "shared_songs": len(ta.keys() & tb.keys())})
        return out

    # ------------------------------------------------------------- detail --
    def detail(self, key, frm, to, sel, minplay_s=0):
        found = self.key_index.get(key)
        if not found:
            return None
        lvl, gid = found
        lo_ts, hi_ts = day_to_ts(frm), day_to_ts(to, end=True)
        minplay_ms = minplay_s * 1000
        # the item's plays in the frame (uses the index on tid)
        in_frame = self.q(f"""SELECT ts, tid, pid, src, ms, skipped, hour FROM rt.act
                              WHERE tid IN {self.ids(lvl.members[gid])} AND pid IN {self.ids(sel)} AND ts <> 0
                                AND {self.frame(lo_ts, hi_ts)} ORDER BY i""")
        plays = [p for p in in_frame if p[4] >= minplay_ms]   # skips still count from in_frame
        hours = [0] * 24                                     # plays per local hour of the day
        for p in plays:
            if p[6] is not None:
                hours[p[6]] += 1

        per = {pid: {"pid": pid, "plays": 0, "ms": 0, "skips": 0, "skip_n": 0, "first": None, "last": None}
               for pid in sel}
        top = defaultdict(lambda: [0, 0])
        for t, tid, pid, src, ms, skipped, _ in in_frame:
            if skipped is not None:
                per[pid]["skip_n"] += 1
                per[pid]["skips"] += skipped
        for t, tid, pid, src, ms, skipped, _ in plays:
            p = per[pid]
            p["plays"] += 1
            p["ms"] += ms
            p["first"] = p["first"] or iso_day(t)
            p["last"] = iso_day(t)
            top[tid][0] += ms
            top[tid][1] += 1

        # timeline buckets: daily for short spans, weekly up to ~13 months, monthly beyond
        buckets, unit, series = [], "month", []
        if plays:
            start = lo_ts if lo_ts is not None else plays[0][0]
            end = min(hi_ts, time.time()) if hi_ts is not None else plays[-1][0]
            span_days = max((end - start) / DAY, 1)
            unit = "day" if span_days <= 62 else "week" if span_days <= 400 else "month"
            d0 = datetime.fromtimestamp(start, timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
            if unit == "week":
                d0 = datetime.fromtimestamp(d0.timestamp() - d0.weekday() * DAY, timezone.utc)
            if unit == "month":
                d0 = d0.replace(day=1)

            def bucket(t):
                d = datetime.fromtimestamp(t, timezone.utc)
                if unit == "month":
                    return (d.year - d0.year) * 12 + d.month - d0.month
                return int((t - d0.timestamp()) // (DAY * (7 if unit == "week" else 1)))

            n = bucket(end) + 1
            for b in range(n):
                if unit == "month":
                    y, mth = divmod(d0.month - 1 + b, 12)
                    buckets.append(f"{d0.year + y}-{mth + 1:02d}-01")
                else:
                    buckets.append(iso_day(d0.timestamp() + b * DAY * (7 if unit == "week" else 1)))
            data = {pid: ([0] * n, [0] * n) for pid in sel}
            for t, tid, pid, src, ms, *_ in plays:
                b = min(max(bucket(t), 0), n - 1)
                data[pid][0][b] += 1
                data[pid][1][b] += ms
            series = [{"pid": pid, "plays": data[pid][0], "ms": data[pid][1]} for pid in sel]

        out = {"kind": lvl.name, "key": key, "title": lvl.title[gid], "sub": lvl.sub[gid], "hours": hours,
               "unit": unit, "buckets": buckets, "series": series, "per": [per[p] for p in sel],
               "top": []}
        if lvl.name == "track":
            tid = gid
            out["album"] = self.album_name[tid]
            out["cover_key"] = self.keys[tid]
            uri = self.uris[tid]
            out["spotify_url"] = f"https://open.spotify.com/track/{uri.split(':')[-1]}" if uri else None
            out["apple_id"] = self.apple_ids[tid]
        else:
            ranked = sorted(top.items(), key=lambda kv: -kv[1][0])
            out["cover_key"] = self.keys[ranked[0][0]] if ranked else self.keys[lvl.members[gid][0]]
            out["n_tracks"] = len(top)
            out["top"] = [{"key": self.keys[tid], "title": self.display[tid][1], "sub": self.display[tid][0],
                           "ms": ms, "plays": n} for tid, (ms, n) in ranked[:12]]
        return out
    # ------------------------------------------------------ compatibility --
    COMPAT_WEIGHTS = {"songs": 0.30, "artists": 0.25, "overlap": 0.20, "top": 0.15, "rhythm": 0.10}

    def _compat(self, lo_ts, hi_ts, sel, by, half_s, ref, minplay_ms, clock):
        """Compatibility per pair of people, from five metrics in [0, 1]."""
        measure = MEASURES.get(by, MEASURES["plays"])
        tracks, _, _ = self.level_agg("track", lo_ts, hi_ts, half_s, ref, minplay_ms)
        artists, _, _ = self.level_agg("artist", lo_ts, hi_ts, half_s, ref, minplay_ms)
        match = {(m["a"], m["b"]): m for m in self.match(lo_ts, hi_ts, sel, by, half_s, ref, minplay_ms)}
        art = self.levels["artist"]

        def values(recs, pid):
            return {g: measure(r[pid]) for g, r in recs.items() if r[pid] and r[pid][PLAYS]}

        out = []
        for i, a in enumerate(sel):
            for b in sel[i + 1:]:
                va, vb = values(tracks, a), values(tracks, b)
                sa, sb = sum(va.values()), sum(vb.values())
                shared = va.keys() & vb.keys()
                # histogram intersection: how much of both people's listening is on shared songs
                overlap = sum(min(va[g] / sa, vb[g] / sb) for g in shared) if sa and sb else 0.0
                top_a = sorted(va, key=va.get, reverse=True)[:20]
                top_b = sorted(vb, key=vb.get, reverse=True)[:20]
                b_played_a = sum(1 for g in top_a if g in vb)        # of A's top 20, how many B played
                a_played_b = sum(1 for g in top_b if g in va)
                top = ((b_played_a / len(top_a)) + (a_played_b / len(top_b))) / 2 if top_a and top_b else 0.0
                rhythm = cosine({h: v for h, v in enumerate(clock[a]) if v},
                                {h: v for h, v in enumerate(clock[b]) if v})
                m = match.get((a, b), {"songs": 0.0, "artists": 0.0})
                metrics = {"songs": m["songs"], "artists": m["artists"], "overlap": overlap, "top": top, "rhythm": rhythm}
                overall = sum(self.COMPAT_WEIGHTS[k] * v for k, v in metrics.items())

                anthem = max(shared, key=lambda g: joint_entropy([va[g], vb[g]], [1, 1]), default=None)
                aa, ab = values(artists, a), values(artists, b)
                shared_art = max(aa.keys() & ab.keys(), key=lambda g: joint_entropy([aa[g], ab[g]], [1, 1]), default=None)
                out.append({
                    "a": a, "b": b, "overall": round(overall, 4),
                    "metrics": {k: round(v, 4) for k, v in metrics.items()},
                    "shared_songs": len(shared),
                    "top_counts": {"b_played_a": b_played_a, "a_top": len(top_a),
                                   "a_played_b": a_played_b, "b_top": len(top_b)},
                    "anthem": {"key": self.keys[anthem], "title": self.display[anthem][1],
                               "sub": self.display[anthem][0]} if anthem is not None else None,
                    "artist": {"key": art.keys[shared_art], "title": art.title[shared_art],
                               "cover_key": self.keys[art.members[shared_art][0]]} if shared_art is not None else None,
                })
        out.sort(key=lambda c: -c["overall"])
        return out

    # ---------------------------------------------------------------- fun --
    # Badges: (id, name, emoji, test on the person's stats, description of the number)
    BADGES = [
        ("demon", "Demon hours regular", "😈", lambda s: s["demon"] >= 0.10,
         lambda s: f"{s['demon']:.0%} of your listening happens between midnight and 3 am"),
        ("night_owl", "Night owl", "🦉", lambda s: s["night"] >= 0.15,
         lambda s: f"{s['night']:.0%} of your listening happens between midnight and 5 am"),
        ("early_bird", "Early bird", "🌅", lambda s: s["morning"] >= 0.2,
         lambda s: f"{s['morning']:.0%} of your listening happens between 5 and 9 am"),
        ("weekend", "Weekend warrior", "🎉", lambda s: s["weekend"] >= 0.4,
         lambda s: f"{s['weekend']:.0%} of your listening happens on weekends (2 days out of 7 would be 29%)"),
        ("office", "Office soundtrack", "💼", lambda s: s["work"] >= 0.5,
         lambda s: f"{s['work']:.0%} of your listening is on weekdays between 9 and 5"),
        ("loyalist", "Loyalist", "💍", lambda s: s["top10"] >= 0.3,
         lambda s: f"Your top 10 songs are {s['top10']:.0%} of everything you played"),
        ("explorer", "Explorer", "🧭", lambda s: s["songs"] >= 1000 or (s["variety"] >= 0.4 and s["plays"] >= 100),
         lambda s: f"{s['songs']:,} different songs in {s['plays']:,} plays"),
        ("superfan", "Superfan", "⭐", lambda s: s["top_artist_share"] >= 0.2,
         lambda s: f"{s['top_artist']} is {s['top_artist_share']:.0%} of your listening"),
        ("repeat", "On repeat", "🔁", lambda s: s["streak"] >= 5,
         lambda s: f"You played {s['streak_song']} {s['streak']} times in a row"),
        ("marathon", "Marathoner", "🏃", lambda s: s["best_day_ms"] >= 8 * 3600000,
         lambda s: f"{s['best_day_ms'] / 3600000:.1f} hours of music on {s['best_day']}"),
        ("skipper", "Restless thumb", "⏭️", lambda s: s["skip_n"] >= 50 and s["skip_rate"] >= 0.25,
         lambda s: f"You skip {s['skip_rate']:.0%} of songs"),
        ("patient", "Hears it out", "🧘", lambda s: s["skip_n"] >= 50 and s["skip_rate"] <= 0.05,
         lambda s: f"You skip only {s['skip_rate']:.0%} of songs"),
    ]

    ERA_UNITS = ("day", "month", "quarter", "half", "year")

    @staticmethod
    def _era_start(day, unit):
        """First day (as a date ordinal) of the era period that a day falls in."""
        d = datetime.fromordinal(day)
        if unit == "day":
            return day
        if unit == "year":
            return d.replace(month=1, day=1).toordinal()
        size = {"month": 1, "quarter": 3, "half": 6}[unit]
        return d.replace(month=(d.month - 1) // size * size + 1, day=1).toordinal()

    def _counted(self, lo_ts, hi_ts, sel, minplay_ms, cols="*"):
        """SQL for the plays that count as listening: in the frame, by the selected people, dated,
        and at least minplay_ms long."""
        return (f"SELECT {cols} FROM rt.act WHERE pid IN {self.ids(sel)} AND {self.frame(lo_ts, hi_ts)} "
                f"AND ts <> 0 AND ms >= {int(minplay_ms)}")

    ERA_SQL = {"day": "ldate", "month": "date_trunc('month', ldate)::DATE",
               "quarter": "date_trunc('quarter', ldate)::DATE", "year": "date_trunc('year', ldate)::DATE",
               "half": "make_date(lyear, CASE WHEN lmonth <= 6 THEN 1 ELSE 7 END, 1)"}

    def _fun(self, lo_ts, hi_ts, sel, minplay_ms, era="month"):
        """Per person: highlights, badges and the top song of each period ("eras")."""
        era = era if era in self.ERA_UNITS else "month"
        art = self.levels["artist"]
        c = self._counted(lo_ts, hi_ts, sel, minplay_ms)
        st = {pid: {"ms": 0, "plays": 0, "tracks": Counter(), "artists": Counter(), "night": 0, "demon": 0,
                    "morning": 0, "weekend": 0, "work": 0, "days": Counter(), "skips": 0, "skip_n": 0,
                    "streak": (0, None), "songs": 0, "n_artists": 0, "n_days": 0} for pid in sel}
        for pid, skips, skip_n in self.q(f"SELECT pid, coalesce(sum(skipped), 0), count(skipped) FROM rt.act "
                                         f"WHERE pid IN {self.ids(sel)} AND {self.frame(lo_ts, hi_ts)} GROUP BY pid"):
            st[pid].update(skips=int(skips), skip_n=skip_n)
        for pid, *v in self.q(f"""WITH c AS ({c})
                SELECT pid, sum(ms), count(*),
                       coalesce(sum(ms) FILTER (WHERE hour < 5), 0), coalesce(sum(ms) FILTER (WHERE hour < 3), 0),
                       coalesce(sum(ms) FILTER (WHERE hour >= 5 AND hour < 9), 0),
                       coalesce(sum(ms) FILTER (WHERE wd >= 5), 0),
                       coalesce(sum(ms) FILTER (WHERE wd < 5 AND hour >= 9 AND hour < 17), 0),
                       count(DISTINCT tid), count(DISTINCT art), count(DISTINCT lday)
                FROM c GROUP BY pid"""):
            st[pid].update(zip(("ms", "plays", "night", "demon", "morning", "weekend", "work", "songs", "n_artists",
                                "n_days"), map(int, v)))
        for pid, tid, ms in self.q(f"WITH c AS ({c}) SELECT pid, tid, sum(ms) FROM c GROUP BY pid, tid ORDER BY min(i)"):
            st[pid]["tracks"][tid] = int(ms)
        for pid, a, ms in self.q(f"WITH c AS ({c}) SELECT pid, art, sum(ms) FROM c GROUP BY pid, art ORDER BY min(i)"):
            st[pid]["artists"][a] = int(ms)
        for pid, day, ms in self.q(f"WITH c AS ({c}) SELECT pid, lday, sum(ms) FROM c GROUP BY pid, lday ORDER BY min(i)"):
            st[pid]["days"][day] = int(ms)
        # the longest run of one song in a row
        for pid, n, tid in self.q(f"""WITH c AS ({self._seq(c, minplay_ms)}),
                runs AS (SELECT pid, tid, count(*) AS n, min(i) AS f FROM c GROUP BY pid, run_tid, tid)
                SELECT pid, n, tid FROM (SELECT *, row_number() OVER (PARTITION BY pid ORDER BY n DESC, f) AS rn FROM runs)
                WHERE rn = 1"""):
            st[pid]["streak"] = (n, tid)
        # the day with the most plays of one song
        repeat = {pid: (day, tid, n) for pid, day, tid, n in self.q(f"""WITH c AS ({c}),
                g AS (SELECT pid, lday, tid, count(*) AS n, min(i) AS f FROM c GROUP BY ALL)
                SELECT pid, lday, tid, n FROM (SELECT *, row_number() OVER (PARTITION BY pid ORDER BY n DESC, f) AS rn FROM g)
                WHERE rn = 1""")}
        best_days = {pid: s["days"].most_common(1)[0] for pid, s in st.items() if s["days"]}
        on_best = {}
        if best_days:
            for pid, songs, tid in self.q(f"""WITH c AS ({c}),
                    b AS (SELECT unnest($p) AS pid, unnest($d) AS lday),
                    g AS (SELECT pid, tid, count(*) AS n, min(i) AS f FROM c JOIN b USING (pid, lday) GROUP BY pid, tid)
                    SELECT pid, count(*) OVER (PARTITION BY pid), tid FROM g
                    QUALIFY row_number() OVER (PARTITION BY pid ORDER BY n DESC, f) = 1""",
                                          {"p": list(best_days), "d": [d for d, _ in best_days.values()]}):
                on_best[pid] = (songs, tid)
        eras = defaultdict(list)
        for pid, start, tid, ms in self.q(f"""WITH c AS ({c}),
                g AS (SELECT pid, {self.ERA_SQL[era]} AS start, tid, sum(ms) AS ms, min(i) AS f FROM c GROUP BY ALL)
                SELECT pid, start, tid, ms FROM g
                QUALIFY row_number() OVER (PARTITION BY pid, start ORDER BY ms DESC, f) = 1
                ORDER BY pid, start"""):
            eras[pid].append(self._song(tid, start=start.isoformat(), ms=int(ms)))

        def day_str(o):
            return datetime.fromordinal(o).strftime("%Y-%m-%d")

        people = []
        for pid in sel:
            s = st[pid]
            total = s["ms"] or 1
            top_art = s["artists"].most_common(1)
            best_day = s["days"].most_common(1)
            stats = {
                "plays": s["plays"], "songs": s["songs"],
                "night": s["night"] / total, "demon": s["demon"] / total, "morning": s["morning"] / total,
                "weekend": s["weekend"] / total, "work": s["work"] / total,
                "top10": sum(v for _, v in s["tracks"].most_common(10)) / total,
                "variety": s["songs"] / max(s["plays"], 1),
                "top_artist": art.title[top_art[0][0]] if top_art else "",
                "top_artist_share": top_art[0][1] / total if top_art else 0.0,
                "streak": s["streak"][0],
                "streak_song": self.display[s["streak"][1]][1] if s["streak"][1] is not None else "",
                "best_day": (lambda d: f"{d.day} {d:%b %Y}")(datetime.fromordinal(best_day[0][0])) if best_day else "",
                "best_day_ms": best_day[0][1] if best_day else 0,
                "skip_n": s["skip_n"], "skip_rate": s["skips"] / s["skip_n"] if s["skip_n"] else 0.0,
            }
            badges = [{"id": b[0], "name": b[1], "emoji": b[2], "text": b[4](stats)}
                      for b in self.BADGES if s["plays"] and b[3](stats)]
            out = {
                "pid": pid, "ms": s["ms"], "plays": s["plays"], "songs": s["songs"],
                "artists": s["n_artists"], "days": s["n_days"],
                "top_songs": [self._song(tid, ms=ms) for tid, ms in s["tracks"].most_common(5)],
                "top_artists": [{"key": art.keys[a], "title": art.title[a], "sub": "",
                                 "cover_key": self.keys[max(art.members[a], key=lambda t: s["tracks"].get(t, 0))],
                                 "ms": ms} for a, ms in s["artists"].most_common(5)],
                "badges": badges, "stats": {k: v for k, v in stats.items() if not isinstance(v, str)},
                "best_day": None, "repeat_day": None, "streak": None,
                "eras": eras[pid],
            }
            if best_day:
                d0 = best_day[0][0]
                songs, tid = on_best.get(pid, (0, None))
                out["best_day"] = {"date": day_str(d0), "ms": best_day[0][1], "songs": songs,
                                   "top": self._song(tid) if tid is not None else None}
            if pid in repeat:
                d1, tid, n = repeat[pid]
                out["repeat_day"] = self._song(tid, date=day_str(d1), plays=n)
            if s["streak"][1] is not None and s["streak"][0] >= 2:
                out["streak"] = self._song(s["streak"][1], len=s["streak"][0])
            people.append(out)

        return {"people": people, "era": era}

    def sync_info(self, meta):
        """Copy the music info looked up so far (MetaStore) into rt.tinfo, so SQL can join it.
        Rebuilt when more songs have been looked up, at most every 10 seconds."""
        with self.sync_lock:
            if self.info_version is not None and (self.info_version == meta.version or
                                                  time.time() - self.info_at < 10):
                return
            version = meta.version
            cols = {"tid": [], "genre": [], "year": [], "d": [], "tc": []}
            for tid in range(len(self.keys)):
                m = meta.get(tid)
                if not m:
                    continue
                try:
                    year = int(m.get("year")) if m.get("year") else None
                except (TypeError, ValueError):
                    year = None
                d, tc = m.get("duration_ms"), m.get("track_count")
                cols["tid"].append(tid)
                cols["genre"].append(m.get("genre") or None)
                cols["year"].append(year)
                cols["d"].append(int(d) if isinstance(d, (int, float)) and d else None)
                cols["tc"].append(int(tc) if isinstance(tc, (int, float)) and tc else None)
            cur = self.store.cursor()
            cur.execute("BEGIN")
            try:
                cur.execute("DELETE FROM rt.tinfo")
                if cols["tid"]:
                    cur.execute("""INSERT INTO rt.tinfo SELECT unnest($tid), unnest($genre::VARCHAR[]),
                                   unnest($year::INTEGER[]), unnest($d::BIGINT[]), unnest($tc::INTEGER[])""", cols)
                cur.execute("COMMIT")
            except Exception:
                cur.execute("ROLLBACK")
                raise
            self.info_version, self.info_at = version, time.time()

    def music(self, lo_ts, hi_ts, sel, minplay_ms, meta):
        """Genres, decades and song lengths of the listening in a time frame, from the
        music info gathered so far (coverage tells how much of the listening that is)."""
        self.sync_info(meta)
        c = f"""SELECT a.i, a.pid, a.tid, a.ms, a.uyear, f.genre, f.year, f.duration_ms AS d,
                       (f.year > 1900 AND f.year <= a.uyear + 1) AS yv
                FROM ({self._counted(lo_ts, hi_ts, sel, minplay_ms)}) a LEFT JOIN rt.tinfo f USING (tid)"""
        P = {pid: {"ms": 0, "known_g": 0, "known_y": 0, "age_ms": 0, "year_ms": 0, "old_ms": 0, "len_n": 0,
                   "len_sum": 0, "full": 0, "genres": Counter(), "decades": Counter(), "genre_year": defaultdict(Counter),
                   "years": [], "finished": [], "tracks": Counter()} for pid in sel}
        for pid, *v in self.q(f"""WITH c AS ({c})
                SELECT pid, sum(ms), coalesce(sum(ms) FILTER (WHERE genre <> ''), 0),
                       coalesce(sum(ms) FILTER (WHERE yv), 0),
                       coalesce(sum(greatest(uyear - year, 0) * ms) FILTER (WHERE yv), 0),
                       coalesce(sum(year * ms) FILTER (WHERE yv), 0),
                       coalesce(sum(ms) FILTER (WHERE yv AND uyear - year >= 10), 0),
                       count(*) FILTER (WHERE d >= 60000), coalesce(sum(d) FILTER (WHERE d >= 60000), 0),
                       count(*) FILTER (WHERE d >= 60000 AND ms >= 0.9 * d)
                FROM c GROUP BY pid"""):
            P[pid].update(zip(("ms", "known_g", "known_y", "age_ms", "year_ms", "old_ms", "len_n", "len_sum", "full"),
                              map(int, v)))
        for pid, g, ms in self.q(f"WITH c AS ({c}) SELECT pid, genre, sum(ms) FROM c WHERE genre <> '' "
                                 f"GROUP BY ALL ORDER BY min(i)"):
            P[pid]["genres"][g] = int(ms)
        for pid, y, g, ms in self.q(f"WITH c AS ({c}) SELECT pid, uyear, genre, sum(ms) FROM c WHERE genre <> '' "
                                    f"GROUP BY ALL ORDER BY min(i)"):
            P[pid]["genre_year"][y][g] = int(ms)
        for pid, dec, ms in self.q(f"WITH c AS ({c}) SELECT pid, year // 10 * 10, sum(ms) FROM c WHERE yv "
                                   f"GROUP BY ALL ORDER BY min(i)"):
            P[pid]["decades"][dec] = int(ms)
        for pid, y, n, tid in self.q(f"""WITH c AS ({c}),
                g AS (SELECT pid, year, tid, count(*) AS n, min(i) AS f FROM c WHERE yv GROUP BY ALL)
                SELECT pid, year, sum(n) OVER (PARTITION BY pid, year), tid FROM g
                QUALIFY row_number() OVER (PARTITION BY pid, year ORDER BY n DESC, f) = 1 ORDER BY pid, year"""):
            P[pid]["years"].append((y, int(n), tid))
        for pid, tid, n in self.q(f"WITH c AS ({c}) SELECT pid, tid, count(*) FROM c GROUP BY ALL"):
            P[pid]["tracks"][tid] = n
        for pid, tid, d in self.q(f"""WITH c AS ({c}),
                g AS (SELECT pid, tid, max(d) AS d, min(i) AS f FROM c WHERE d >= 60000 AND ms >= 0.9 * d GROUP BY ALL)
                SELECT pid, tid, d FROM g QUALIFY row_number() OVER (PARTITION BY pid ORDER BY d DESC, f) <= 5
                ORDER BY pid, d DESC, f"""):
            P[pid]["finished"].append((tid, int(d)))
        people = []
        for pid in sel:
            q = P[pid]
            tot, ky = q["ms"] or 1, q["known_y"] or 1
            g_tot = q["known_g"] or 1
            genres = [{"genre": g, "share": v / g_tot, "ms": v} for g, v in q["genres"].most_common(12)]
            top_genres = [g["genre"] for g in genres[:6]]
            by_year = []
            for year in sorted(q["genre_year"]):
                c_ = q["genre_year"][year]
                ysum = sum(c_.values()) or 1
                by_year.append({"year": year, "top": c_.most_common(1)[0][0],
                                "shares": {g: c_[g] / ysum for g in top_genres if c_[g]}})
            oldest = next((self._song(tid, year=y) for y, n, tid in q["years"] if n >= 3), None)
            newest = next((self._song(tid, year=y) for y, n, tid in reversed(q["years"]) if n >= 3), None)
            people.append({
                "pid": pid, "coverage_genre": q["known_g"] / tot, "coverage_year": q["known_y"] / tot,
                "genres": genres, "genre_years": by_year,
                "decades": [{"decade": d, "share": v / ky} for d, v in sorted(q["decades"].items())],
                "avg_year": round(q["year_ms"] / q["known_y"]) if q["known_y"] else None,
                "avg_age": round(q["age_ms"] / q["known_y"], 1) if q["known_y"] else None,
                "old_share": q["old_ms"] / ky if q["known_y"] else None,
                "oldest": oldest, "newest": newest,
                "avg_len_ms": q["len_sum"] / q["len_n"] if q["len_n"] else None,
                "patience": q["full"] / q["len_n"] if q["len_n"] else None, "len_n": q["len_n"],
                "longest_finished": [self._song(tid, duration_ms=d, plays=q["tracks"][tid]) for tid, d in q["finished"]],
            })
        return {"people": people, "progress": meta.progress()}

    # ------------------------------------------------------------- albums --
    def album_stats(self, lo_ts, hi_ts, sel, minplay_ms, meta):
        """Album habits per person, and for 2+ people "plot twists": songs and albums whose
        top listener isn't the person who listens to that artist the most."""
        key = (lo_ts, hi_ts, sel, minplay_ms, meta.progress()["looked_up"])
        if getattr(self, "_albums_key", None) == key:
            return self._albums_val
        alb, art = self.levels["album"], self.levels["artist"]
        # album size: the track count from music info, or at least the different songs anyone played
        size = {}
        for gid, members in enumerate(alb.members):
            known = [((meta.get(t) or {}).get("track_count") or 0) for t in members]
            size[gid] = max(max(known, default=0), len(members))

        def album_item(gid, **extra):
            tid = max(alb.members[gid], key=lambda t: self.track_n[t])
            return {"key": alb.keys[gid], "title": alb.title[gid], "sub": alb.sub[gid], "cover_key": self.keys[tid],
                    "size": size[gid], **extra}

        c = self._counted(lo_ts, hi_ts, sel, minplay_ms)
        # listening runs through one album: the same album as the play before, at most 30 minutes later
        # (a song without an album in between ends the run without counting it); only runs of 4+ songs matter
        end = f"{float(hi_ts)!r}::DOUBLE" if hi_ts is not None else "'inf'::DOUBLE"
        runs_by = defaultdict(list)
        for pid, g, distinct in self.q(f"""WITH c AS ({self._seq(c, minplay_ms)})
                SELECT pid, alb, count(DISTINCT tid) FROM c WHERE alb IS NOT NULL GROUP BY pid, arun, alb
                HAVING count(DISTINCT tid) >= 4 AND NOT coalesce(arg_max(acut, i) < {end}, FALSE) ORDER BY min(i)"""):
            runs_by[pid].append((g, distinct))
        plays_by = defaultdict(lambda: defaultdict(Counter))
        for pid, g, tid, n in self.q(f"WITH c AS ({c}) SELECT pid, alb, tid, count(*) FROM c WHERE alb IS NOT NULL "
                                     f"GROUP BY ALL ORDER BY min(i)"):
            plays_by[pid][g][tid] = n

        people = []
        for pid in sel:
            plays = plays_by[pid]                          # album -> track -> plays
            runs = Counter()
            for g, distinct in runs_by[pid]:
                if distinct >= max(4, 0.6 * size[g]):
                    runs[g] += 1
            whole = [album_item(g, times=n, plays=sum(plays[g].values())) for g, n in runs.most_common(30)]
            complete, one, deep = [], [], []
            for g, c_ in plays.items():
                n, distinct, top_tid = sum(c_.values()), len(c_), c_.most_common(1)[0][0]
                top_share = c_[top_tid] / n
                if size[g] >= 5 and distinct / size[g] >= 0.8 and n >= 10:
                    complete.append((distinct / size[g], n, album_item(g, heard=distinct, plays=n)))
                if n >= 15 and size[g] >= 4 and top_share >= 0.85:
                    artist, title = self.display[top_tid]
                    one.append((n, album_item(g, plays=n, share=round(top_share, 3), song=title, song_key=self.keys[top_tid])))
                if distinct >= 5:
                    ent = -sum((v / n) * math.log(v / n) for v in c_.values()) / math.log(distinct)
                    deep.append((distinct * ent, album_item(g, heard=distinct, plays=n, top_share=round(top_share, 3),
                                                            evenness=round(ent, 3))))
            complete.sort(key=lambda x: (-x[0], -x[1]))
            one.sort(key=lambda x: -x[0])
            deep.sort(key=lambda x: -x[0])
            people.append({"pid": pid, "whole": whole, "complete": [x[2] for x in complete[:30]],
                           "one_song": [x[1] for x in one[:30]], "deep": [x[1] for x in deep[:30]],
                           "albums": len(plays)})

        twists = {"songs": [], "albums": []}
        if len(sel) > 1:
            artists, _, _ = self.level_agg("artist", lo_ts, hi_ts, 0.0, 0.0, minplay_ms)
            fans = {}
            for gid, recs in artists.items():
                v = [recs[p][PLAYS] if recs[p] else 0 for p in sel]
                tot = sum(v)
                if tot >= 30:
                    j = max(range(len(sel)), key=lambda k: v[k])
                    # a real fan: most of the artist's plays, and plenty of them
                    if v[j] / tot >= 0.6 and v[j] >= 10:
                        fans[gid] = (sel[j], v[j] / tot, v)
            for level, out in (("track", "songs"), ("album", "albums")):
                recs_by, _, _ = self.level_agg(level, lo_ts, hi_ts, 0.0, 0.0, minplay_ms)
                lvl = self.levels[level]
                found = []
                for gid, recs in recs_by.items():
                    tid = gid if level == "track" else lvl.members[gid][0]
                    a = art.of_track[tid]
                    if a not in fans:
                        continue
                    fan, fan_share, art_v = fans[a]
                    v = [recs[p][PLAYS] if recs[p] else 0 for p in sel]
                    tot = sum(v)
                    if tot < (10 if level == "track" else 20):
                        continue
                    j = max(range(len(sel)), key=lambda k: v[k])
                    if sel[j] == fan or v[j] / tot < 0.6 or v[j] < (5 if level == "track" else 8):
                        continue
                    fan_here = v[sel.index(fan)] / tot
                    surprise = fan_share - fan_here
                    item = (self._song(gid) if level == "track" else album_item(gid))
                    item.update({"artist": art.title[a], "fan": fan, "fan_share": round(fan_share, 3),
                                 "winner": sel[j], "plays": v, "artist_plays": art_v})
                    # twists where the fan did play it (just less) beat "never played it at all"
                    found.append((surprise * math.log1p(tot) * (1.0 if fan_here > 0 else 0.6), item))
                found.sort(key=lambda x: -x[0])
                twists[out] = [x[1] for x in found[:40]]
        self._albums_key, self._albums_val = key, {"people": people, "twists": twists}
        return self._albums_val
    # -------------------------------------------------------- more angles --
    XMAS = re.compile(r"christmas|xmas|santa|jingle|sleigh|mistletoe|rudolph|navidad|weihnacht|craciun|crăciun|"
                      r"noel|noël|feliz navidad|holly jolly|let it snow|silent night|o holy night|frosty|"
                      r"boże narodzenie|wesołych świąt|colinde|last christmas", re.I)
    SEASONS = (("winter", "Winter", "❄️"), ("spring", "Spring", "🌱"), ("summer", "Summer", "☀️"), ("autumn", "Autumn", "🍂"))

    def _signature(self, counts, totals, bucket_n, all_n, min_n=3, own_min=0.2, lift_min=1.5, limit=30):
        """Songs played unusually often in a bucket. counts: track -> plays in bucket,
        totals: track -> all plays, bucket_n / all_n: the person's plays in the bucket / overall."""
        share = bucket_n / all_n if all_n else 0.0
        out = []
        for tid, n_b in counts.items():
            n = totals[tid]
            own = n_b / n
            lift = own / share if share else 0.0
            if n_b >= min_n and own >= own_min and lift >= lift_min:
                out.append((n_b * min(lift, 6.0), tid, n_b, n, own))
        out.sort(reverse=True)
        return [self._song(tid, plays_here=n_b, plays=n, own=round(own, 3)) for _, tid, n_b, n, own in out[:limit]]

    def _song(self, tid, **extra):
        artist, title = self.display[tid]
        return {"key": self.keys[tid], "title": title, "sub": artist, "album": self.album_name[tid],
                "cover_key": self.keys[tid], **extra}

    def _buckets(self, c_sql, bucket_sql, sig=(3, 0.2, 1.5, 30), top_n=20, clock=False):
        """Plays grouped into buckets (seasons, weekdays, blocks of the day, devices), per person and
        bucket: the plays, the top artist, the "signature" songs (played unusually often in that bucket,
        as in _signature) and the most played songs. c_sql: the counted plays. clock=True: the top
        artist by listening time and ties broken like the clock always did (higher song id first)."""
        min_n, own_min, lift_min, limit = sig
        pre = f"""WITH c AS ({c_sql}),
            tot AS (SELECT pid, tid, count(*) AS n FROM c GROUP BY ALL),
            alln AS (SELECT pid, count(*) AS an FROM c GROUP BY pid),
            bc AS (SELECT pid, {bucket_sql} AS b, tid, count(*) AS nb, min(i) AS f FROM c
                   WHERE ({bucket_sql}) IS NOT NULL GROUP BY ALL),
            bn AS (SELECT pid, b, sum(nb) AS bn FROM bc GROUP BY ALL)"""
        out = defaultdict(lambda: {"plays": 0, "artist": None, "sig": [], "top": []})
        for pid, b, n in self.q(pre + " SELECT pid, b, bn FROM bn"):
            out[(pid, b)]["plays"] = int(n)
        for pid, b, tid, nb, n, own in self.q(pre + f"""
                , s AS (SELECT bc.pid, bc.b, bc.tid, nb, tot.n, nb / tot.n AS own,
                               (nb / tot.n) / (bn.bn / alln.an) AS lift
                        FROM bc JOIN tot USING (pid, tid) JOIN bn USING (pid, b) JOIN alln USING (pid))
                SELECT pid, b, tid, nb, n, own FROM s
                WHERE nb >= {min_n} AND own >= {own_min} AND lift >= {lift_min}
                QUALIFY row_number() OVER (PARTITION BY pid, b ORDER BY nb * least(lift, 6.0) DESC, tid DESC) <= {limit}
                ORDER BY pid, b, nb * least(lift, 6.0) DESC, tid DESC"""):
            out[(pid, b)]["sig"].append((tid, nb, n, own))
        order = "nb DESC, tid DESC" if clock else "nb DESC, f"
        for pid, b, tid, nb in self.q(pre + f""" SELECT pid, b, tid, nb FROM bc
                QUALIFY row_number() OVER (PARTITION BY pid, b ORDER BY {order}) <= {top_n}
                ORDER BY pid, b, {order}"""):
            out[(pid, b)]["top"].append((tid, nb))
        measure = "sum(ms)" if clock else "count(*)"
        for pid, b, a in self.q(f"""WITH c AS ({c_sql}),
                g AS (SELECT pid, {bucket_sql} AS b, art, {measure} AS v, min(i) AS f FROM c
                      WHERE ({bucket_sql}) IS NOT NULL GROUP BY ALL)
                SELECT pid, b, art FROM g QUALIFY row_number() OVER (PARTITION BY pid, b ORDER BY v DESC, f) = 1"""):
            out[(pid, b)]["artist"] = a
        return out

    def _bucket_songs(self, x):
        return ([self._song(tid, plays_here=nb, plays=n, own=round(own, 3)) for tid, nb, n, own in x["sig"]],
                [self._song(tid, plays_here=nb) for tid, nb in x["top"]])

    def _more(self, lo_ts, hi_ts, sel, minplay_ms):
        """Sessions, seasons, weekdays, Christmas, chosen vs served, devices, trips,
        love-hate songs (in the time frame) and milestones (whole history)."""
        art = self.levels["artist"]
        c = self._counted(lo_ts, hi_ts, sel, minplay_ms)
        people = {pid: {"pid": pid, "plays": 0} for pid in sel}
        for pid, n in self.q(f"WITH c AS ({c}) SELECT pid, count(*) FROM c GROUP BY pid"):
            people[pid]["plays"] = n

        # sessions: a gap of 30+ minutes starts a new one
        sess = f"""WITH s AS ({self._seq(c, minplay_ms)}),
            ss AS (SELECT pid, sid, min(ts) AS start, max(ts) AS stop, count(*) AS n, sum(ms) AS ms,
                          arg_min(tid, i) AS first, arg_max(tid, i) AS last, min(i) AS f FROM s GROUP BY pid, sid)"""
        info = {pid: {"count": 0, "lengths": [], "multi": 0, "longest": None} for pid in sel}
        for pid, count, lengths, multi in self.q(sess + " SELECT pid, count(*), list_sort(list(ms)), "
                                                       "count(*) FILTER (WHERE n >= 2) FROM ss GROUP BY pid"):
            info[pid].update(count=count, lengths=lengths, multi=multi)
        for pid, sid, start, stop, n, ms, tid in self.q(sess + """
                , lg AS (SELECT * FROM ss QUALIFY row_number() OVER (PARTITION BY pid ORDER BY ms DESC, f) = 1),
                tt AS (SELECT s.pid, s.tid, count(*) AS k, min(s.i) AS f FROM s JOIN lg USING (pid, sid) GROUP BY ALL)
                SELECT lg.pid, lg.sid, lg.start, lg.stop, lg.n, lg.ms, tt.tid FROM lg JOIN tt USING (pid)
                QUALIFY row_number() OVER (PARTITION BY lg.pid ORDER BY tt.k DESC, tt.f) = 1"""):
            info[pid]["longest"] = {"start": iso_day(start), "start_ts": start, "end_ts": stop, "ms": int(ms),
                                    "songs": n, "top": self._song(tid)}
        ends = defaultdict(lambda: {"openers": [], "closers": []})
        for kind, col in (("openers", "first"), ("closers", "last")):
            for pid, tid, k in self.q(sess + f""" SELECT pid, {col}, count(*) AS k FROM ss WHERE n >= 2 GROUP BY pid, {col}
                    HAVING count(*) >= 2
                    QUALIFY row_number() OVER (PARTITION BY pid ORDER BY count(*) DESC, min(f)) <= 30
                    ORDER BY pid, k DESC, min(f)"""):
                ends[pid][kind].append(self._song(tid, times=k, of=info[pid]["multi"]))
        for pid in sel:
            x, p = info[pid], people[pid]
            lengths = x["lengths"]
            p["sessions"] = {
                "count": x["count"], "median_ms": int(lengths[len(lengths) // 2]) if lengths else 0,
                "avg_songs": round(p["plays"] / x["count"], 1) if x["count"] else 0,
                "openers": ends[pid]["openers"], "closers": ends[pid]["closers"], "longest": x["longest"],
            }

        # seasons and weekdays: share, top artist, signature songs
        def buckets(stats, pid, names):
            res = []
            for b, (bid, name, emoji) in enumerate(names):
                x = stats[(pid, b)]
                all_n = people[pid]["plays"]
                sig, top = self._bucket_songs(x)
                res.append({"id": bid, "name": name, "emoji": emoji, "plays": x["plays"],
                            "share": x["plays"] / all_n if all_n else 0.0,
                            "artist": art.title[x["artist"]] if x["artist"] is not None else None,
                            "signature": sig, "top": top})
            return res
        seasons = self._buckets(c, "(lmonth % 12) // 3")
        weekdays = self._buckets(c, "wd")
        friday = self._buckets(c, "CASE WHEN (wd = 4 AND hour >= 18) OR (wd = 5 AND hour < 4) THEN 0 END",
                               sig=(2, 0.15, 1.3, 30), top_n=10)
        days = [(d.lower(), d, e) for d, e in zip(("Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
                                                    "Saturday", "Sunday"), ("😩", "🌀", "🐪", "⏳", "🎉", "🛋️", "☁️"))]
        for pid in sel:
            people[pid]["seasons"] = buckets(seasons, pid, self.SEASONS)
            people[pid]["weekdays"] = buckets(weekdays, pid, days)
            sig, top = self._bucket_songs(friday[(pid, 0)])
            people[pid]["friday"] = sig or top

        # Christmas: when it starts each year
        xm = defaultdict(list)
        for pid, year, n, first, tid in self.q(f"""WITH c AS ({c}),
                x AS (SELECT c.* FROM c JOIN rt.tracks t USING (tid) WHERE t.xmas),
                y AS (SELECT pid, lyear, count(*) AS n, min(ts) FILTER (WHERE umonth >= 9) AS first FROM x GROUP BY ALL),
                k AS (SELECT pid, lyear, tid, count(*) AS k, min(i) AS f FROM x GROUP BY ALL)
                SELECT y.pid, y.lyear, y.n, y.first, k.tid FROM y JOIN k USING (pid, lyear)
                WHERE y.first IS NOT NULL
                QUALIFY row_number() OVER (PARTITION BY y.pid, y.lyear ORDER BY k.k DESC, k.f) = 1
                ORDER BY y.pid, y.lyear"""):
            xm[pid].append({"year": year, "first": iso_day(first), "plays": n, "top": self._song(tid)})
        for pid in sel:
            people[pid]["christmas"] = xm[pid]

        # chosen vs served
        mode_ms = defaultdict(Counter)
        for pid, mode, ms in self.q(f"WITH c AS ({c}) SELECT pid, mode, sum(ms) FROM c WHERE mode IS NOT NULL "
                                    f"GROUP BY ALL ORDER BY min(i)"):
            mode_ms[pid][mode] = int(ms)
        picked, served, has_picked = defaultdict(list), defaultdict(list), set()
        for pid, tid, pk, sv, n, fp, fs in self.q(f"""WITH c AS ({c})
                SELECT pid, tid, count(*) FILTER (WHERE mode = 'picked'),
                       count(*) FILTER (WHERE mode IN ('shuffle', 'autoplay', 'flow')), count(*),
                       min(i) FILTER (WHERE mode = 'picked'),
                       -- served songs are listed shuffle first, then autoplay, then flow, each in order of first play
                       coalesce(min(i) FILTER (WHERE mode = 'shuffle'),
                                (1::BIGINT << 40) + min(i) FILTER (WHERE mode = 'autoplay'),
                                (2::BIGINT << 40) + min(i) FILTER (WHERE mode = 'flow'))
                FROM c GROUP BY ALL"""):
            if pk:
                has_picked.add(pid)
                picked[pid].append((-pk, fp, tid, pk, n))
            if sv:
                served[pid].append((-sv, fs, tid, sv, n, pk))
        for pid in sel:
            total = sum(mode_ms[pid].values())
            pk = sorted(picked[pid])[:200]
            sv = sorted(served[pid])[:300]
            people[pid]["modes"] = {
                "share": {m: mode_ms[pid][m] / total for m in MODES} if total else {},
                "known": total, "has_picked": pid in has_picked,
                "picked": [self._song(tid, plays_here=k, plays=n, own=round(k / n, 3))
                           for _, _, tid, k, n in pk if k >= 3 and k / n >= 0.5][:30],
                "served": [self._song(tid, plays_here=k, plays=n, own=round(k / n, 3))
                           for _, _, tid, k, n, p in sv if k >= 3 and k / n >= 0.8 and p == 0][:30],
            }

        # devices
        dev_ms = defaultdict(Counter)
        for pid, d, ms in self.q(f"WITH c AS ({c}) SELECT pid, device, sum(ms) FROM c WHERE device IS NOT NULL "
                                 f"GROUP BY ALL ORDER BY min(i)"):
            dev_ms[pid][d] = int(ms)
        devices = self._buckets(c, "device", sig=(3, 0.2, 1.5, 20), top_n=10)
        for pid in sel:
            total = sum(dev_ms[pid].values())
            out = []
            for d in DEVICES if total else ():
                if not dev_ms[pid][d]:
                    continue
                sig, top = self._bucket_songs(devices[(pid, d)])
                out.append({"id": d, "share": dev_ms[pid][d] / total, "ms": dev_ms[pid][d],
                            "signature": sig if len(dev_ms[pid]) > 1 else [], "top": top})
            people[pid]["devices"] = out

        # places (the page decides which one is home, after merging country codes and names)
        places = defaultdict(list)
        tops = defaultdict(list)
        for pid, pl, tid, ms in self.q(f"""WITH c AS ({c}),
                g AS (SELECT pid, place, tid, sum(ms) AS ms, min(i) AS f FROM c WHERE place <> '' GROUP BY ALL)
                SELECT pid, place, tid, ms FROM g QUALIFY row_number() OVER (PARTITION BY pid, place ORDER BY ms DESC, f) <= 5
                ORDER BY pid, place, ms DESC, f"""):
            tops[(pid, pl)].append(self._song(tid, ms=int(ms)))
        for pid, pl, ms, n, first, last, days_n in self.q(f"""WITH c AS ({c})
                SELECT pid, place, sum(ms), count(*), min(ts), max(ts), count(DISTINCT lday) FROM c WHERE place <> ''
                GROUP BY ALL ORDER BY sum(ms) DESC, min(i)"""):
            if len(places[pid]) < 15:
                places[pid].append({"place": pl, "ms": int(ms), "plays": n, "first": iso_day(first), "last": iso_day(last),
                                    "days": days_n, "top": tops[(pid, pl)]})
        for pid in sel:
            people[pid]["places"] = places[pid]

        # love-hate: skipped a lot, played anyway, across months
        lh = defaultdict(list)
        for pid, tid, skips, n_skip, plays, months in self.q(f"""
                WITH k AS (SELECT pid, tid, sum(skipped) AS skips, count(skipped) AS n_skip, min(i) AS f FROM rt.act
                           WHERE pid IN {self.ids(sel)} AND {self.frame(lo_ts, hi_ts)} AND ts <> 0 AND skipped IS NOT NULL
                           GROUP BY ALL),
                c AS ({c}),
                t AS (SELECT pid, tid, count(*) AS plays, count(DISTINCT lym) AS months FROM c GROUP BY ALL)
                SELECT pid, tid, skips, n_skip, plays, months FROM k JOIN t USING (pid, tid)
                WHERE n_skip >= 10 AND skips / n_skip >= 0.35 AND plays >= 5 AND months >= 2
                ORDER BY pid, skips * plays DESC, f"""):
            if len(lh[pid]) < 30:
                lh[pid].append(self._song(tid, skips=int(skips), skip_n=n_skip, rate=round(int(skips) / n_skip, 3),
                                          plays=plays, months=months))
        for pid in sel:
            people[pid]["lovehate"] = lh[pid]

        # milestones over the whole history
        marks_n = (1, 100, 1000, 10000, 50000, 100000, 250000, 500000)
        marks_h = (1, 10, 100, 500, 1000, 2500, 5000, 10000)
        hours = ", ".join(f"min(i) FILTER (WHERE cum >= {h * 3600000})" for h in marks_h)
        for pid in sel:
            hist = (f"SELECT i, ts, tid, row_number() OVER (ORDER BY i) AS n, "
                    f"sum(ms) OVER (ORDER BY i ROWS UNBOUNDED PRECEDING) AS cum FROM rt.act "
                    f"WHERE pid = {int(pid)} AND ts <> 0 AND ms >= {int(minplay_ms)}")
            ms_list = [{"kind": "play", "n": n, "date": iso_day(ts), "song": self._song(tid)}
                       for n, ts, tid in self.q(f"WITH h AS ({hist}) SELECT n, ts, tid FROM h "
                                                f"WHERE n IN {self.ids(marks_n)} ORDER BY n")]
            at = self.q(f"WITH h AS ({hist}) SELECT {hours} FROM h")[0]
            found = {i: (ts, tid) for i, ts, tid in self.q(f"SELECT i, ts, tid FROM rt.act WHERE i IN "
                                                          f"{self.ids([x for x in at if x is not None])}")}
            for h, i in zip(marks_h, at):
                if i is not None:
                    ts, tid = found[i]
                    ms_list.append({"kind": "hour", "n": h, "date": iso_day(ts), "song": self._song(tid)})
            people[pid]["milestones"] = sorted(ms_list, key=lambda m: (m["date"], m["kind"] == "hour"))
        return {"people": [people[pid] for pid in sel], "modes": MODES, "devices": DEVICES}

    # ----------------------------------------------------- around the clock --
    def _clock(self, lo_ts, hi_ts, sel, minplay_ms):
        """Per person: listening per hour of the day, and for each 3-hour block its share,
        top artist and "signature" songs: ones played unusually often in that block."""
        c = self._counted(lo_ts, hi_ts, sel, minplay_ms)
        hours = {pid: [0] * 24 for pid in sel}
        for pid, h, ms in self.q(f"WITH c AS ({c}) SELECT pid, hour, sum(ms) FROM c GROUP BY ALL"):
            hours[pid][h] = int(ms)
        blocks = self._buckets(c, "hour // 3", clock=True)
        art = self.levels["artist"]
        people = []
        for pid in sel:
            total = sum(blocks[(pid, b)]["plays"] for b in range(8)) or 1
            parts = []
            for b, (part_id, name, emoji) in enumerate(DAYPARTS):
                x = blocks[(pid, b)]
                sig, top = self._bucket_songs(x)
                parts.append({
                    "id": part_id, "share": x["plays"] / total, "plays": x["plays"],
                    "artist": art.title[x["artist"]] if x["artist"] is not None else None,
                    "signature": sig, "top": top,
                })
            people.append({"pid": pid, "hours": hours[pid], "plays": sum(blocks[(pid, b)]["plays"] for b in range(8)),
                           "parts": parts})
        return {"people": people, "dayparts": [{"id": i, "name": n, "emoji": e, "from": 3 * k, "to": 3 * k + 3}
                                               for k, (i, n, e) in enumerate(DAYPARTS)]}

    # --------------------------------------------------------- time travel --
    def _time(self, lo_ts, hi_ts, sel, minplay_ms, today):
        """How songs move through time: comebacks, ever-present songs, flings, slow
        burners, on this day (all history) and, for pairs, who found a song first."""
        c = self._counted(lo_ts, hi_ts, sel, minplay_ms, "pid, tid, i, ts, lym")
        rows = self.q(f"""WITH c AS ({c}),
            w AS (SELECT *, (row_number() OVER t - 1) AS k, count(*) OVER (PARTITION BY pid, tid) AS n,
                         lead(ts) OVER t AS nts FROM c WINDOW t AS (PARTITION BY pid, tid ORDER BY i)),
            base AS (SELECT pid, tid, count(*) AS n, min(ts) AS first, max(ts) AS last, arg_min(lym, i) AS first_m,
                            min(i) AS f FROM c GROUP BY ALL),
            cb AS (SELECT pid, tid, k, ts AS left_ts, nts AS back_ts FROM w WHERE k >= 1 AND k <= n - 3
                   QUALIFY row_number() OVER (PARTITION BY pid, tid ORDER BY nts - ts DESC, k) = 1),
            mo AS (SELECT pid, tid, lym, count(*) AS cnt FROM c GROUP BY ALL),
            ms AS (SELECT pid, tid, count(*) AS months, min(lym) AS m0, max(lym) AS m1 FROM mo GROUP BY ALL),
            pk AS (SELECT pid, tid, lym AS peak_m, cnt AS peak_n FROM mo
                   QUALIFY row_number() OVER (PARTITION BY pid, tid ORDER BY cnt DESC, lym) = 1),
            fw AS (SELECT pid, tid, k, count(*) OVER r AS win, min(ts) OVER r AS wstart FROM w
                   WINDOW r AS (PARTITION BY pid, tid ORDER BY ts RANGE BETWEEN {30 * DAY} PRECEDING AND CURRENT ROW)),
            fl AS (SELECT pid, tid, win, wstart FROM fw
                   QUALIFY row_number() OVER (PARTITION BY pid, tid ORDER BY win DESC, k) = 1)
            SELECT base.pid, base.tid, base.n, base.first, base.last, base.first_m, ms.months, ms.m0, ms.m1,
                   pk.peak_m, pk.peak_n, cb.k, cb.left_ts, cb.back_ts, fl.win, fl.wstart
            FROM base JOIN ms USING (pid, tid) JOIN pk USING (pid, tid) JOIN fl USING (pid, tid)
            LEFT JOIN cb USING (pid, tid)
            ORDER BY base.f""")

        def mstr(m):
            return f"{m // 12}-{m % 12 + 1:02d}"

        mine = defaultdict(list)
        for r in rows:
            mine[r[0]].append(r)
        people = []
        for pid in sel:
            last_any = max((r[4] for r in mine[pid]), default=0.0)
            comebacks, steady, flings, slow = [], [], [], []
            for _, tid, n, first, last, first_m, months, m0, m1, peak_m, peak_n, k, left, back, win, wstart in mine[pid]:
                if n < 4:
                    continue
                # comeback: the longest silence with at least 2 plays on each side
                if k is not None:
                    gap = (back - left) / DAY
                    if gap >= 60:
                        comebacks.append((gap, self._song(tid, gap_days=round(gap), left=iso_day(left),
                                                          back=iso_day(back), before=k + 1, after=n - k - 1)))
                if n >= 5:
                    steady.append(((months, n), self._song(tid, months=months, span=m1 - m0 + 1,
                                                           first=iso_day(first), last=iso_day(last), plays=n)))
                # fling: at least 10 plays, 80%+ of them within 30 days, then silent for 6+ months
                if n >= 10 and last_any - last >= 180 * DAY and win >= 0.8 * n:
                    flings.append((win, self._song(tid, window=win, plays=n, start=iso_day(wstart), last=iso_day(last))))
                # slow burner: the busiest month came 6+ months after the first play, and
                # stands out (3x the song's average month), so steady favorites don't count
                delay = peak_m - first_m
                life = m1 - m0 + 1
                if peak_n >= 8 and delay >= 6 and peak_n >= 3 * n / life:
                    slow.append((delay, self._song(tid, delay_months=delay, first=iso_day(first), peak=mstr(peak_m),
                                                   peak_plays=peak_n, plays=n)))
            top = lambda xs: [x for _, x in sorted(xs, key=lambda kv: kv[0], reverse=True)[:40]]
            people.append({"pid": pid, "comebacks": top(comebacks), "steady": top(steady),
                           "flings": top(flings), "slow": top(slow), "on_this_day": []})

        # on this day: today's date in earlier years, over the whole history
        td = datetime.fromordinal(today)
        days = []
        first_ts = self.q("SELECT min(ts) FILTER (WHERE ts <> 0) FROM rt.act")[0][0]
        first_year = datetime.fromtimestamp(first_ts, timezone.utc).year if first_ts else td.year
        for y in range(first_year, td.year):
            try:
                days.append(td.replace(year=y).toordinal())
            except ValueError:                             # 29 Feb in a non-leap year
                pass
        otd = defaultdict(list)
        if days:
            for pid, d, ms, n, songs, tid in self.q(f"""
                    WITH c AS (SELECT * FROM rt.act WHERE pid IN {self.ids(sel)} AND lday IN {self.ids(days)}
                               AND ms >= {int(minplay_ms)}),
                    d AS (SELECT pid, lday, sum(ms) AS ms, count(*) AS n, count(DISTINCT tid) AS songs FROM c GROUP BY ALL),
                    t AS (SELECT pid, lday, tid, sum(ms) AS v, min(i) AS f FROM c GROUP BY ALL)
                    SELECT d.pid, d.lday, d.ms, d.n, d.songs, t.tid FROM d JOIN t USING (pid, lday)
                    QUALIFY row_number() OVER (PARTITION BY d.pid, d.lday ORDER BY t.v DESC, t.f) = 1
                    ORDER BY d.pid, d.lday DESC"""):
                otd[pid].append({"date": datetime.fromordinal(d).strftime("%Y-%m-%d"), "ms": int(ms), "plays": n,
                                 "songs": songs, "top": self._song(tid)})
        for person in people:
            person["on_this_day"] = otd[person["pid"]]

        # who found it first: shared songs, only when both people's histories had already started
        found = []
        for a_i, a in enumerate(sel):
            for b in sel[a_i + 1:]:
                pa = {r[1]: r for r in mine[a]}
                pb = {r[1]: r for r in mine[b]}
                start = max(min((r[3] for r in mine[a]), default=0), min((r[3] for r in mine[b]), default=0))
                wins, rows_ = Counter(), []
                for tid in pa.keys() & pb.keys():
                    fa, fb = pa[tid][3], pb[tid][3]
                    if min(fa, fb) < start + 30 * DAY:             # one of you may have known it before your data starts
                        continue
                    lead = abs(fa - fb) / DAY
                    if lead < 1:
                        wins["tie"] += 1
                        continue
                    first, second = (a, b) if fa < fb else (b, a)
                    wins[first] += 1
                    both = min(pa[tid][2], pb[tid][2])
                    if both >= 3:
                        rows_.append((both, self._song(tid, first=first, second=second, lead_days=round(lead),
                                                       found=iso_day(min(fa, fb)), followed=iso_day(max(fa, fb)),
                                                       plays=[pa[tid][2], pb[tid][2]])))
                rows_.sort(key=lambda kv: kv[0], reverse=True)
                found.append({"a": a, "b": b, "wins": {str(k): v for k, v in wins.items()},
                              "since": iso_day(start + 30 * DAY), "songs": [x for _, x in rows_[:40]]})
        return {"people": people, "found": found, "today": td.strftime("%Y-%m-%d")}

    # ----------------------------------------------------------- insights --
    def _insights(self, lo_ts, hi_ts, sel, by, half_s, ref, minplay_ms):
        frame, pids = self.frame(lo_ts, hi_ts), self.ids(sel)
        clock = {pid: [0] * 168 for pid in sel}
        for pid, how, ms in self.q(f"SELECT pid, wd * 24 + hour, sum(ms) FROM rt.act WHERE pid IN {pids} AND {frame} "
                                   f"AND ms >= {int(minplay_ms)} AND ts <> 0 GROUP BY ALL"):
            clock[pid][how] = int(ms)
        places = self.q(f"""WITH c AS (SELECT * FROM rt.act WHERE pid IN {pids} AND {frame} AND ms >= {int(minplay_ms)}
                                       AND place <> ''),
                p AS (SELECT place, sum(ms) AS ms, count(*) AS n, min(i) AS f FROM c GROUP BY place),
                t AS (SELECT place, tid, sum(ms) AS v, min(i) AS f FROM c GROUP BY place, tid
                      QUALIFY row_number() OVER (PARTITION BY place ORDER BY v DESC, f) = 1)
                SELECT p.place, p.ms, p.n, t.tid FROM p JOIN t USING (place) ORDER BY p.ms DESC, p.f LIMIT 12""")

        levels = {"songs": (self.levels["track"], "tid"), "artists": (self.levels["artist"], "art"),
                  "albums": (self.levels["album"], "alb")}
        streak_modes = ("runs", "days", "weeks", "months")
        records = {pid: {mode: {name: None for name in levels} for mode in streak_modes} for pid in sel}
        for name, (lvl, col) in levels.items():
            c = self._seq(self._counted(lo_ts, hi_ts, sel, minplay_ms), minplay_ms)
            # runs: plays in a row; days, weeks (from Monday) and months: totals per period. Weeks and months
            # are summed from the days. The record is the most listening time, then plays, then the earliest.
            best = "QUALIFY row_number() OVER (PARTITION BY pid ORDER BY ms DESC, plays DESC, f) = 1"
            sql = f"""WITH c AS (SELECT i, ts, pid, ms, lday, ldate, {col} AS g, run_{col} AS run FROM ({c})
                             WHERE {col} IS NOT NULL),
                runs AS (SELECT pid, g, count(*) AS plays, sum(ms) AS ms, min(ts) AS start, max(ts) AS stop,
                                arg_min(lday, i) AS day, min(i) AS f
                         FROM c GROUP BY pid, run, g HAVING count(*) >= 2),
                d AS MATERIALIZED (SELECT pid, g, lday AS day, day(any_value(ldate)) AS mday, count(*) AS plays,
                                          sum(ms) AS ms, min(i) AS f FROM c GROUP BY pid, g, lday),
                w AS (SELECT pid, g, day - (day - 1) % 7 AS day, sum(plays) AS plays, sum(ms) AS ms, min(f) AS f
                      FROM d GROUP BY pid, g, day - (day - 1) % 7),
                m AS (SELECT pid, g, day - mday + 1 AS day, sum(plays) AS plays, sum(ms) AS ms, min(f) AS f
                      FROM d GROUP BY pid, g, day - mday + 1)
                SELECT 'runs', pid, g, plays, ms, start, stop, day FROM runs {best}
                UNION ALL SELECT 'days', pid, g, plays, ms, NULL, NULL, day FROM d {best}
                UNION ALL SELECT 'weeks', pid, g, plays, ms, NULL, NULL, day FROM w {best}
                UNION ALL SELECT 'months', pid, g, plays, ms, NULL, NULL, day FROM m {best}"""
            for mode, pid, g, plays, ms, start, stop, day in self.q(sql):
                records[pid][mode][name] = {"gid": g, "plays": plays, "ms": int(ms), "start": start, "end": stop, "day": day}

        def record_item(name, rec, run):
            if rec is None:
                return None
            lvl, gid = levels[name][0], rec["gid"]
            tid = gid if name == "songs" else lvl.members[gid][0]
            out = {"key": lvl.keys[gid], "title": lvl.title[gid], "sub": lvl.sub[gid],
                   "cover_key": self.keys[tid], "plays": rec["plays"], "ms": rec["ms"],
                   "date": datetime.fromordinal(rec["day"]).strftime("%Y-%m-%d")}
            if run:
                out.update({"start_ts": rec["start"], "end_ts": rec["end"]})
            return out

        def formatted_records(pid):
            return {mode: {name: record_item(name, records[pid][mode][name], mode == "runs")
                           for name in levels} for mode in streak_modes}

        return {
            "match": self.match(lo_ts, hi_ts, sel, by, half_s, ref, minplay_ms) if len(sel) > 1 else [],
            "compat": self._compat(lo_ts, hi_ts, sel, by, half_s, ref, minplay_ms, clock) if len(sel) > 1 else [],
            "compat_weights": self.COMPAT_WEIGHTS,
            "clock": [{"pid": pid, "ms": clock[pid]} for pid in sel],
            "places": [{"place": pl, "ms": int(ms), "plays": n,
                        "top": {"title": self.display[tid][1], "sub": self.display[tid][0]}}
                       for pl, ms, n, tid in places],
            "streaks": [{"pid": pid, **formatted_records(pid)} for pid in sel],
        }

    def meta(self):
        return dict(self._meta)

    def _make_meta(self):
        first, last, years, plays = self.q("SELECT min(ts) FILTER (WHERE ts <> 0), max(ts) FILTER (WHERE ts <> 0), "
                                           "list_sort(list(DISTINCT uyear) FILTER (WHERE ts <> 0)), count(*) "
                                           "FROM rt.act")[0]
        return {
            "first": iso_day(first) if first else None,
            "last": iso_day(last) if last else None,
            "years": years or [],
            "sources": [SOURCES[s] for s, in self.q("SELECT DISTINCT src FROM rt.allp ORDER BY src")],
            "hidden": [{"key": k, "title": self.credit_title[k[2:]]} for k in self.hidden],
            "only": [{"key": k, "title": self.credit_title[k[2:]]} for k in self.only],
            "hidden_tracks": self.hidden_tracks,
            "people": [{k: v for k, v in ps.items() if k != "last_ts"} for ps in self.person_stats],
            "tracks": len(self.keys),
            "artists": len(self.levels["artist"].keys),
            "albums": len(self.levels["album"].keys),
            "plays": plays,
            "undated_plays": self.undated,
        }

# How a play started: picked (you chose it), flow (next on the album/playlist/queue),
# shuffle, or autoplay (radio, autoplay after the queue ran out)
MODES = ("picked", "flow", "shuffle", "autoplay")
DEVICES = ("phone", "computer", "tv")                  # tv = TVs, consoles, speakers, cars


def device_kind(s):
    s = (s or "").lower()
    if not s:
        return None
    if any(w in s for w in ("cast", "sonos", "partner", "_tv", " tv", "tv ", "playstation", "xbox", "console",
                            "tesla", "android_auto", "carplay", "alexa", "echo", "speaker", "homepod", "roku")):
        return "tv"                                    # checked first: "android_tv" or a console on Linux
    if any(w in s for w in ("android", "ios", "iphone", "ipad", "phone")):
        return "phone"
    if any(w in s for w in ("windows", "os x", "osx", "mac", "linux", "web", "desktop", "chrome", "firefox")):
        return "computer"
    return None


# ----------------------------------------------------------------- loading --
#
# Everything is read through "entries": plain files, given directly or found in
# folders (searched recursively). Each export is recognized by its file name
# and CSV header, so a person's paths can be any mix of Spotify, Tidal and
# Apple Music exports.

class Entry:
    def __init__(self, path):
        self.label = path                              # shown in messages
        self.base = os.path.basename(path).lower()

    def open(self):
        return open(self.label, "rb")

    def text(self):
        return io.TextIOWrapper(self.open(), encoding="utf-8-sig", newline="")

    def header(self):
        try:
            with self.text() as fh:
                return next(csv.reader(fh), [])
        except (OSError, UnicodeDecodeError, csv.Error):
            return []


def iter_entries(paths):
    for p in paths:
        for path in sorted(glob.glob(p)) or [p]:
            if os.path.isdir(path):
                files = []
                for root, _, names in os.walk(path):
                    files += [os.path.join(root, n) for n in names]
            else:
                files = [path]
            for f in sorted(files):
                if not os.path.isfile(f):
                    print(f"  ! not found: {f}", file=sys.stderr)
                elif f.lower().endswith((".zip", ".tar.gz", ".tgz", ".tar")):
                    print(f"  ! skipping archive {f}: unzip it first", file=sys.stderr)
                else:
                    yield Entry(f)


APPLE_LIBRARY = "apple music library tracks.json"
APPLE_DAILY = "apple music - play history daily tracks.csv"


def classify(entries):
    """Sort entries into the exports we understand; everything else is ignored."""
    found = {"spotify": [], "tidal": [], "apple": [], "apple_library": [], "apple_daily": []}
    for e in entries:
        if e.base == APPLE_LIBRARY:
            found["apple_library"].append(e)
        elif e.base.endswith(".json"):
            found["spotify"].append(e)
        elif e.base == APPLE_DAILY:
            found["apple_daily"].append(e)
        elif e.base.endswith(".csv"):
            head = e.header()
            if "artist_name" in head and "track_title" in head:
                found["tidal"].append(e)
            elif "Song Name" in head and "Event Type" in head:
                found["apple"].append(e)
    return found


class Dataset:
    """One person's exports as read from the files: a row per play, for the store's raw_plays table."""
    COLS = ("ts", "artist", "title", "album", "uri", "apple_id", "ms", "source", "skipped", "place", "tzname",
            "mode", "device")

    def __init__(self, name):
        self.name = name
        self.rows = []
        self.info = {}                                 # (artist, title) -> genre/year/length from an Apple library
        self.notes = []                                # what reading the files printed, shown again on reuse
        self.missing = []                              # Apple plays without an artist: [song, album, plays]

    def say(self, msg, err=False):
        print(msg, file=sys.stderr if err else sys.stdout)
        self.notes.append([msg, err])

    def add(self, ts, artist, title, ms, source, uri=None, album=None, skipped=None, place=None,
            tzname=None, apple_id=None, mode=None, device=None):
        t = parse_ts(ts)
        self.rows.append((t if t is not None else 0.0,          # 0 = no readable date: only in "all time"
                          artist, title, album or None, uri or None, apple_id or None, int(ms or 0), source,
                          skipped, place, tzname, mode, device))


def read_person(found, ds):
    if found["spotify"]:
        load_spotify(found["spotify"], ds)
    if found["tidal"]:
        load_tidal(found["tidal"], ds)
    if found["apple"]:
        load_apple(found["apple"], found["apple_library"], found["apple_daily"], ds)
    if not (found["spotify"] or found["tidal"] or found["apple"]):
        ds.say("  ! no Spotify, Tidal or Apple Music history found in these paths", err=True)


def write_missing(name, missing):
    """apple_missing_artists_<name>.csv: Apple plays whose artist couldn't be found, to fill in by hand."""
    out = APPLE_MISSING.format(re.sub(r"[^\w-]+", "_", name))
    with open(out, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["song", "album", "artist", "plays"])
        for song, album, c in missing:
            w.writerow([song, album, "", c])
    return out


def load_spotify(entries, ds):
    n, used = 0, 0
    for f in entries:
        try:
            with f.open() as fh:
                data = json.loads(fh.read().decode("utf-8-sig"))
        except (OSError, ValueError) as e:
            ds.say(f"  ! skipping {f.label}: {e}", err=True)
            continue
        if not isinstance(data, list):
            continue
        before = n
        for e in data:
            if not isinstance(e, dict):
                continue
            artist = e.get("master_metadata_album_artist_name")
            title = e.get("master_metadata_track_name")
            ms, ts = e.get("ms_played"), e.get("ts")
            skipped = None
            if title is not None:
                skipped = 1 if (e.get("skipped") is True or e.get("reason_end") == "fwdbtn") else 0
            elif "trackName" in e:                     # older, basic export format (no skip info)
                artist, title = e.get("artistName"), e.get("trackName")
                ms, ts = e.get("msPlayed"), e.get("endTime")
            if not artist or not title:
                continue                               # podcasts, audiobooks, video
            country = e.get("conn_country")
            start = e.get("reason_start")
            mode = ("picked" if start in ("clickrow", "playbtn", "backbtn") else
                    "shuffle" if e.get("shuffle") else
                    "flow" if start in ("trackdone", "fwdbtn", "appload", "remote", "trackerror") else None)
            ds.add(ts, artist, title, int(ms or 0), SPOTIFY,
                    e.get("spotify_track_uri"), e.get("master_metadata_album_album_name"),
                    skipped, f"c:{country}" if country and country != "ZZ" else None,
                    mode=mode, device=device_kind(e.get("platform")))
            n += 1
        used += n > before
    if n:                                              # other exports (e.g. Apple's library) are .json too
        ds.say(f"  Spotify: {n:,} plays from {used} file(s)")


def load_tidal(entries, ds):
    n = 0
    for f in entries:
        with f.text() as fh:
            for row in csv.DictReader(fh):
                artist, title = row.get("artist_name"), row.get("track_title")
                if not artist or not title:
                    continue
                try:
                    ms = int(float(row.get("stream_duration_ms") or 0))
                except ValueError:
                    ms = 0
                country = (row.get("country_name") or "").strip()
                ds.add(row.get("entry_date"), artist, title, ms, TIDAL,
                        place=f"n:{country}" if country else None,
                        tzname=(row.get("time_zone") or "").strip() or None,
                        device=device_kind(row.get("client_name_from_session") or row.get("product_type")))
                n += 1
    ds.say(f"  Tidal:   {n:,} plays from {len(entries)} file(s)")


# -- Apple Music
#
# "Apple Music Play Activity.csv" logs PLAY_START / PLAY_END events, and only
# PLAY_END carries how long you listened. It has no artist column, so the
# artist comes from "Apple Music Library Tracks.json" (unzip it from the
# export's "Apple Music Library Tracks.json.zip"), then from "Apple Music -
# Play History Daily Tracks.csv" (whose descriptions read "Artist - Song"),
# then from apple_artists.csv, a file you can fill in yourself for whatever is
# still missing.

APPLE_CONTINUES = {"PLAYBACK_MANUALLY_PAUSED", "SCRUB_BEGIN", "PLAYBACK_SUSPENDED"}
APPLE_SKIPS = {"TRACK_SKIPPED_FORWARDS", "MANUALLY_SELECTED_PLAYBACK_OF_A_DIFF_ITEM"}
APPLE_OVERRIDES = "apple_artists.csv"
APPLE_MISSING = "apple_missing_artists_{}.csv"      # per person


def _k(s):
    return _base_norm(s)


class AppleArtists:
    """Finds the artist of an Apple Music play from its song and album name."""

    def __init__(self, library, daily):
        self.by_song_album = defaultdict(Counter)      # (song, album) -> artists
        self.by_song = defaultdict(Counter)            # song -> artists
        self.by_album = defaultdict(Counter)           # album -> artists
        self.daily = defaultdict(Counter)              # song -> artists (weighted by plays)
        self.ids = {}                                  # (song, album) or song -> Apple Music track id
        self.meta = {}                                 # (song, album) -> genre, year, duration from the library
        self.overrides = {}
        for f in library:
            try:
                with f.open() as fh:
                    tracks = json.loads(fh.read().decode("utf-8-sig"))
            except (OSError, ValueError) as e:
                print(f"  ! skipping {f.label}: {e}", file=sys.stderr)
                continue
            for t in tracks if isinstance(tracks, list) else []:
                title, artist, album = t.get("Title"), t.get("Artist"), t.get("Album")
                if not title or not artist:
                    continue
                self.by_song_album[(_k(title), _k(album))][artist] += 1
                self.by_song[_k(title)][artist] += 1
                if album:
                    self.by_album[_k(album)][t.get("Album Artist") or artist] += 1
                aid = t.get("Apple Music Track Identifier")
                if aid:
                    self.ids.setdefault((_k(title), _k(album)), str(aid))
                year = t.get("Track Year") or str(t.get("Release Date") or "")[:4]
                try:
                    year = int(year) if year else None
                except ValueError:
                    year = None
                dur = t.get("Track Duration")
                count, number = t.get("Track Count On Album"), t.get("Track Number On Album")
                self.meta.setdefault((_k(title), _k(album)), {
                    "genre": t.get("Genre") or None, "year": year,
                    "duration_ms": int(dur) if isinstance(dur, (int, float)) and dur > 0 else None,
                    "track_count": count if isinstance(count, int) and count > 0 else None,
                    "track_no": number if isinstance(number, int) and number > 0 else None})
        for f in daily:
            with f.text() as fh:
                for row in csv.DictReader(fh):
                    desc = row.get("Track Description") or ""
                    try:
                        plays = int(row.get("Play Count") or 1)
                    except ValueError:
                        plays = 1
                    parts = desc.split(" - ")
                    # "Artist - Song", but either side may contain " - " too: record every split
                    for i in range(1, len(parts)):
                        song = _k(" - ".join(parts[i:]))
                        self.daily[song][" - ".join(parts[:i])] += plays
                        if row.get("Track Identifier"):
                            self.ids.setdefault(song, row["Track Identifier"])
        if os.path.exists(APPLE_OVERRIDES):
            with open(APPLE_OVERRIDES, encoding="utf-8-sig", newline="") as fh:
                for row in csv.DictReader(fh):
                    if (row.get("artist") or "").strip():
                        self.overrides[(_k(row.get("song")), _k(row.get("album")))] = row["artist"].strip()

    @staticmethod
    def _one(counter):
        return next(iter(counter)) if len(counter) == 1 else None

    def find(self, song, album):
        s, a = _k(song), _k(album)
        if (s, a) in self.overrides:
            return self.overrides[(s, a)]
        hit = (self._one(self.by_song_album.get((s, a), ()))
               or self._one(self.by_song.get(s, ()))
               or self._one(self.daily.get(s, ())))
        if hit:
            return hit
        # several artists have a song with this name: prefer one known for this album,
        # then whoever this person played it from most
        cands = Counter(self.by_song.get(s, {})) + Counter(self.daily.get(s, {}))
        on_album = self.by_album.get(a, {})
        for artist, _ in cands.most_common():
            if artist in on_album:
                return artist
        if cands:
            return cands.most_common(1)[0][0]
        return self._one(self.by_album.get(a, ())) if a else None

    def track_id(self, song, album):
        return self.ids.get((_k(song), _k(album))) or self.ids.get(_k(song))


def load_apple(entries, library, daily, ds):
    events = []
    for f in entries:
        with f.text() as fh:
            for row in csv.DictReader(fh):
                if row.get("Event Type") != "PLAY_END" or row.get("Media Type", "AUDIO") != "AUDIO":
                    continue
                song = row.get("Song Name")
                if not song:
                    continue
                start = parse_ts(row.get("Event Start Timestamp") or row.get("Event Timestamp")
                                 or row.get("Event End Timestamp"))
                try:
                    ms = max(int(float(row.get("Play Duration Milliseconds") or 0)), 0)
                    pos = int(float(row.get("Start Position In Milliseconds") or 0))
                except ValueError:
                    ms, pos = 0, 0
                auto, shuffle = row.get("Auto Play") or "", row.get("Shuffle Play") or ""
                mode = ("autoplay" if auto.startswith("AUTO_ON") or row.get("Container Type") == "RADIO" else
                        "shuffle" if shuffle == "SHUFFLE_ON" else
                        "flow" if shuffle == "SHUFFLE_OFF" else None)
                device = device_kind(" ".join(row.get(c) or "" for c in ("Device Type", "Source Type", "Device OS Name")))
                events.append((start or 0.0, song, row.get("Album Name") or "", ms, pos,
                               row.get("End Reason Type") or "", row.get("IP Country Code") or "",
                               row.get("UTC Offset In Seconds") or "", mode, device))
    events.sort(key=lambda e: e[0])

    # Pausing or seeking ends an event, and resuming starts a new one at the same
    # spot. Stitch those back together so one listen counts as one play.
    plays = []
    for e in events:
        start, song, album, ms, pos, reason = e[:6]
        last = plays[-1] if plays else None
        if (last and pos > 1000 and last["song"] == song and last["album"] == album
                and last["reason"] in APPLE_CONTINUES and 0 <= start - last["start"] < 12 * 3600):
            last["ms"] += ms
            last["reason"] = reason
            continue
        plays.append({"start": start, "song": song, "album": album, "ms": ms, "reason": reason,
                      "country": e[6], "offset": e[7], "mode": e[8], "device": e[9]})
    stitched = len(events) - len(plays)

    artists = AppleArtists(library, daily)
    n, missing = 0, Counter()
    for p in plays:
        artist = artists.find(p["song"], p["album"])
        if not artist:
            missing[(p["song"], p["album"])] += 1
            continue
        country = p["country"].strip()
        ds.add(p["start"] or None, artist, p["song"], p["ms"], APPLE,
               album=p["album"] or None, skipped=1 if p["reason"] in APPLE_SKIPS else 0,
               place=f"c:{country}" if country else None,
               tzname=f"offset:{p['offset']}" if p["offset"].lstrip("-").isdigit() else None,
               apple_id=artists.track_id(p["song"], p["album"]), mode=p["mode"], device=p["device"])
        m = artists.meta.get((_k(p["song"]), _k(p["album"])))
        if m and (artist, p["song"]) not in ds.info:
            ds.info[(artist, p["song"])] = m
        n += 1
    ds.say(f"  Apple:   {n:,} plays from {len(entries)} file(s) "
           f"({stitched:,} paused or seeked fragments joined into their plays)")
    if not library:
        ds.say(f"  ! Apple Music Library Tracks.json not found next to the play activity: "
               f"artists can only come from the daily tracks file", err=True)
    if missing:
        total = sum(missing.values())
        ds.missing = [[song, album, c] for (song, album), c in missing.most_common()]
        out = write_missing(ds.name, ds.missing)
        ds.say(f"  ! {total:,} Apple plays ({len(missing):,} songs) skipped: artist unknown. They're listed in "
               f"{out}; fill in the artist column, save it as {APPLE_OVERRIDES} and restart.", err=True)


# ------------------------------------------------------------------- store --
#
# music.duckdb keeps two things between runs:
#
#   1. The listening histories as read from the exports, one "dataset" per --person's set of export
#      files. A dataset's id is a SHA-256 of the files' contents (plus the reader's version and, for
#      Apple Music, apple_artists.csv), so the plays are only reused when the files are byte for byte
#      the same. A name proves nothing: two different "Dominik" exports are two datasets, and the same
#      files under two names are one. Reading a 500,000-play history takes a while; reusing it doesn't.
#   2. Everything looked up per song (lyrics, music info, cover URLs), keyed by the artist and the full
#      song title exactly as the history writes them, never by a shortened or merged form.

LOADER_VERSION = 1                                     # bump when the export readers change: exports are read again
DATASET_KEEP_DAYS = 120                                # datasets nobody used for this long are deleted

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS datasets (
        id VARCHAR PRIMARY KEY, label VARCHAR, files INTEGER, plays INTEGER, loader INTEGER,
        notes VARCHAR, created TIMESTAMP DEFAULT current_timestamp, used TIMESTAMP DEFAULT current_timestamp)""",
    """CREATE TABLE IF NOT EXISTS raw_plays (
        dataset VARCHAR, seq INTEGER, ts DOUBLE, artist VARCHAR, title VARCHAR, album VARCHAR, uri VARCHAR,
        apple_id VARCHAR, ms BIGINT, source TINYINT, skipped TINYINT, place VARCHAR, tzname VARCHAR,
        mode VARCHAR, device VARCHAR)""",
    # (no index on raw_plays: rows are stored dataset by dataset, so DuckDB's per-block min/max already
    # skips the others, and an ART index there was seen to go stale after an unclean stop)
    "DROP INDEX IF EXISTS raw_plays_dataset",
    """CREATE TABLE IF NOT EXISTS library_info (
        dataset VARCHAR, seq INTEGER, artist VARCHAR, title VARCHAR, genre VARCHAR, year INTEGER,
        duration_ms BIGINT, track_count INTEGER, track_no INTEGER)""",
    """CREATE TABLE IF NOT EXISTS song_lyrics (
        artist VARCHAR, title VARCHAR, lyrics VARCHAR, updated TIMESTAMP, PRIMARY KEY (artist, title))""",
    """CREATE TABLE IF NOT EXISTS song_info (
        artist VARCHAR, title VARCHAR, found BOOLEAN, genre VARCHAR, year INTEGER, duration_ms BIGINT,
        preview VARCHAR, apple_id VARCHAR, track_count INTEGER, track_no INTEGER, source VARCHAR, tried BOOLEAN,
        updated TIMESTAMP, PRIMARY KEY (artist, title))""",
    """CREATE TABLE IF NOT EXISTS lyrics_analysis (
        artist VARCHAR, title VARCHAR, version INTEGER, analysis VARCHAR, PRIMARY KEY (artist, title))""",
    """CREATE TABLE IF NOT EXISTS song_covers (
        artist VARCHAR, title VARCHAR, url VARCHAR, updated TIMESTAMP, PRIMARY KEY (artist, title))""",
    """CREATE TABLE IF NOT EXISTS lookups (key VARCHAR PRIMARY KEY, value VARCHAR, fetched DOUBLE)""",
    """CREATE TABLE IF NOT EXISTS imports (file VARCHAR PRIMARY KEY, size BIGINT, mtime DOUBLE, rows INTEGER,
        datasets VARCHAR, imported TIMESTAMP DEFAULT current_timestamp)""",
)


class Store:
    def __init__(self, path):
        self.path = path
        try:
            self.con = duckdb.connect(path)
        except duckdb.IOException as e:
            sys.exit(f"Can't open {path}: {e}\nIs the server already running? Stop it first, or use --db for "
                     f"another file.")
        self.con.execute("ATTACH ':memory:' AS rt")      # this run's plays: rebuilt at every start (Library)
        self.local = threading.local()
        self.cursors, self.cursors_lock = [], threading.Lock()   # every thread's connection, closed on exit
        self.lock = threading.Lock()                     # one writer at a time
        for sql in SCHEMA:
            self.con.execute(sql)

    def cursor(self):
        """This thread's connection (DuckDB connections aren't shared between threads)."""
        c = getattr(self.local, "cur", None)
        if c is None:
            c = self.local.cur = self.con.cursor()
            with self.cursors_lock:
                self.cursors = [x for x in self.cursors if x[0].is_alive()] + [(threading.current_thread(), c)]
        return c

    def q(self, sql, params=None):
        cur = self.cursor()
        return (cur.execute(sql, params) if params else cur.execute(sql)).fetchall()

    def write(self, sql, params=None):
        with self.lock:
            cur = self.cursor()
            cur.execute(sql, params) if params else cur.execute(sql)

    def close(self):
        """Write everything into the file (no write-ahead log left behind) and let go of it."""
        try:
            self.con.execute("CHECKPOINT")
        except Exception:
            pass
        for _, c in self.cursors:
            try:
                c.close()
            except Exception:
                pass
        self.cursors, self.local = [], threading.local()
        try:
            self.con.close()
        except Exception:
            pass
        self.con = None

    # -- datasets
    def dataset(self, did):
        """(notes, plays) of a stored dataset, or None. Only trusted when every play is still there."""
        rows = self.q("SELECT notes, plays FROM datasets WHERE id = ?", [did])
        if not rows:
            return None
        have = self.q("SELECT count(*) FILTER (WHERE dataset = $d) FROM raw_plays", {"d": did})[0][0]
        if have != rows[0][1]:
            print(f"  ! {self.path} holds {have:,} of this history's {rows[0][1]:,} plays: reading the files again",
                  file=sys.stderr)
            return None
        self.write("UPDATE datasets SET used = current_timestamp WHERE id = ?", [did])
        return json.loads(rows[0][0] or "{}"), rows[0][1]

    def add_dataset(self, did, ds, files):
        cols = list(zip(*ds.rows)) if ds.rows else [[] for _ in Dataset.COLS]
        params = {"id": did, "seq": list(range(len(ds.rows)))}
        params.update({c: list(v) for c, v in zip(Dataset.COLS, cols)})
        info = list(ds.info.items())
        with self.lock:
            cur = self.cursor()
            cur.execute("BEGIN")
            try:
                cur.execute("DELETE FROM raw_plays WHERE dataset = ?", [did])
                cur.execute("DELETE FROM library_info WHERE dataset = ?", [did])
                cur.execute("DELETE FROM datasets WHERE id = ?", [did])
                if ds.rows:
                    cur.execute("""INSERT INTO raw_plays SELECT $id, unnest($seq), unnest($ts::DOUBLE[]),
                                   unnest($artist::VARCHAR[]), unnest($title::VARCHAR[]), unnest($album::VARCHAR[]),
                                   unnest($uri::VARCHAR[]), unnest($apple_id::VARCHAR[]), unnest($ms::BIGINT[]),
                                   unnest($source::TINYINT[]), unnest($skipped::TINYINT[]), unnest($place::VARCHAR[]),
                                   unnest($tzname::VARCHAR[]), unnest($mode::VARCHAR[]), unnest($device::VARCHAR[])""",
                                params)
                if info:
                    m = [x[1] for x in info]
                    cur.execute("""INSERT INTO library_info SELECT $id, unnest($seq), unnest($a::VARCHAR[]),
                                   unnest($t::VARCHAR[]), unnest($g::VARCHAR[]), unnest($y::INTEGER[]),
                                   unnest($d::BIGINT[]), unnest($tc::INTEGER[]), unnest($tn::INTEGER[])""",
                                {"id": did, "seq": list(range(len(info))), "a": [x[0][0] for x in info],
                                 "t": [x[0][1] for x in info], "g": [x.get("genre") for x in m],
                                 "y": [x.get("year") for x in m], "d": [x.get("duration_ms") for x in m],
                                 "tc": [x.get("track_count") for x in m], "tn": [x.get("track_no") for x in m]})
                cur.execute("INSERT INTO datasets (id, label, files, plays, loader, notes) VALUES (?, ?, ?, ?, ?, ?)",
                            [did, ds.name, files, len(ds.rows), LOADER_VERSION,
                             json.dumps({"notes": ds.notes, "missing": ds.missing,
                                         "missing_file": APPLE_MISSING.format(re.sub(r"[^\w-]+", "_", ds.name))},
                                        ensure_ascii=False)])
                cur.execute("COMMIT")
            except Exception:
                cur.execute("ROLLBACK")
                raise

    def prune(self, keep):
        """Delete datasets nobody has used for DATASET_KEEP_DAYS days (newer exports replaced them)."""
        old = [r[0] for r in self.q(f"SELECT id FROM datasets WHERE used < current_timestamp - INTERVAL "
                                    f"{DATASET_KEEP_DAYS} DAY")
               if r[0] not in keep]
        if old:
            with self.lock:
                cur = self.cursor()
                for did in old:
                    cur.execute("DELETE FROM raw_plays WHERE dataset = ?", [did])
                    cur.execute("DELETE FROM library_info WHERE dataset = ?", [did])
                    cur.execute("DELETE FROM datasets WHERE id = ?", [did])
            print(f"  Removed {len(old)} listening histories nobody used for {DATASET_KEEP_DAYS} days from {self.path}")


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fingerprint(found):
    """The dataset id of a person's exports: what's in the files (in the order they're read), never their
    names or where they are."""
    h = hashlib.sha256(f"music-stats exports, reader v{LOADER_VERSION}\n".encode())
    n = 0
    for kind in ("spotify", "tidal", "apple", "apple_library", "apple_daily"):
        for e in found[kind]:
            h.update(f"{kind} {file_sha256(e.label)}\n".encode())
            n += 1
    if found["apple"] and os.path.exists(APPLE_OVERRIDES):     # filled-in artists change what's read
        h.update(f"overrides {file_sha256(APPLE_OVERRIDES)}\n".encode())
    return h.hexdigest(), n


class SongCache:
    """One kind of per-song lookup (lyrics, music info, cover URLs) in a table of the store, keyed by
    (artist, full title) exactly as the history writes them: "Simon & Garfunkel" stays "Simon &
    Garfunkel" and "Song - 2011 Remaster" stays the full title. A song the history spells several
    ways is found under any of those exact spellings and saved under its usual one. A row with no
    value means "looked it up, nothing there"."""

    def __init__(self, store, table, cols, encode, decode):
        self.store, self.table, self.cols, self.encode = store, table, cols, encode
        self.lock = threading.Lock()
        self.data = {}
        self.pending = {}
        for row in store.q(f"SELECT artist, title, {', '.join(cols)} FROM {table}"):
            self.data[(row[0], row[1])] = decode(row[2:])

    def __len__(self):
        return len(self.data)

    def get(self, pair):
        with self.lock:
            return pair in self.data, self.data.get(pair)

    def song(self, lib, tid):
        """(found, value) for a song, under any of its spellings, the usual one first."""
        pair, value = self.song_pair(lib, tid)
        return pair is not None, value

    def song_pair(self, lib, tid):
        """(the spelling it was found under, value), or (None, None)."""
        with self.lock:
            for pair in lib.song_names(tid):
                if pair in self.data:
                    return pair, self.data[pair]
        return None, None

    def set(self, pair, value, flush=True):
        with self.lock:
            self.data[pair] = value
            self.pending[pair] = value
        if flush:
            self.flush()

    def flush(self):
        with self.lock:
            items, self.pending = list(self.pending.items()), {}
        if not items:
            return
        rows = [self.encode(v) for _, v in items]
        params = {"a": [p[0] for p, _ in items], "t": [p[1] for p, _ in items]}
        sel = []
        for j, (col, typ) in enumerate(self.cols.items()):
            params[f"c{j}"] = [r[j] for r in rows]
            sel.append(f"unnest($c{j}::{typ}[])")
        self.store.write(f"INSERT OR REPLACE INTO {self.table} (artist, title, {', '.join(self.cols)}, updated) "
                         f"SELECT unnest($a::VARCHAR[]), unnest($t::VARCHAR[]), {', '.join(sel)}, current_timestamp",
                         params)

    def import_json(self, lib, path, datasets):
        """Import of an old JSON cache (keyed by the shortened "artist<TAB>title" key): each entry goes under
        the full names of the song it was looked up for, unless that song already has one. Entries can only
        be matched to songs in the histories loaded, so it runs again when other histories are loaded."""
        if not path or not os.path.exists(path):
            return 0
        st = os.stat(path)
        full = os.path.abspath(path)
        done = self.store.q("SELECT size, mtime, datasets FROM imports WHERE file = ?", [full])
        before = set((done[0][2] or "").split(",")) - {""} if done else set()
        if done and done[0][0] == st.st_size and abs(done[0][1] - st.st_mtime) < 1e-3 and set(datasets) <= before:
            return 0
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as e:
            print(f"  ! couldn't read {path}: {e}", file=sys.stderr)
            return 0
        n = 0
        for key, value in data.items():
            tid = lib.key_to_id.get(tuple(key.split("\t", 1)))
            if tid is None or self.song(lib, tid)[0]:
                continue
            self.set(lib.display[tid], value, flush=False)
            n += 1
        self.flush()
        if done and (done[0][0] != st.st_size or abs(done[0][1] - st.st_mtime) >= 1e-3):
            before = set()                             # the file changed: only these histories are covered
        self.store.write("INSERT OR REPLACE INTO imports (file, size, mtime, rows, datasets) VALUES (?, ?, ?, ?, ?)",
                         [full, st.st_size, st.st_mtime, n, ",".join(sorted(before | set(datasets)))])
        return n


INFO_COLS = {"genre": "VARCHAR", "year": "INTEGER", "duration_ms": "BIGINT", "preview": "VARCHAR",
             "apple_id": "VARCHAR", "track_count": "INTEGER", "track_no": "INTEGER", "source": "VARCHAR",
             "tried": "BOOLEAN"}


def _int_or_none(v):
    try:
        return int(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def info_encode(m):
    if not m:
        return [False] + [None] * len(INFO_COLS)
    return [True] + [_int_or_none(m.get(k)) if t in ("INTEGER", "BIGINT") else
                     (bool(m.get(k)) if t == "BOOLEAN" else (str(m[k]) if m.get(k) is not None else None))
                     for k, t in INFO_COLS.items()]


def info_decode(row):
    if not row[0]:
        return None
    return {k: v for k, v in zip(INFO_COLS, row[1:]) if v is not None or k == "preview"}


def lyrics_cache(store):
    return SongCache(store, "song_lyrics", {"lyrics": "VARCHAR"}, lambda v: [v], lambda r: r[0])


def info_cache(store):
    return SongCache(store, "song_info", {"found": "BOOLEAN", **INFO_COLS}, info_encode, info_decode)


def cover_cache(store):
    return SongCache(store, "song_covers", {"url": "VARCHAR"}, lambda v: [v], lambda r: r[0])


class Lookups:
    """Other web lookups (an artist's popular songs for the concert page), with the time they were fetched."""

    def __init__(self, store):
        self.store = store

    def get(self, key):
        rows = self.store.q("SELECT value, fetched FROM lookups WHERE key = ?", [key])
        if not rows:
            return False, None
        return True, {"t": rows[0][1], "v": json.loads(rows[0][0])}

    def set(self, key, value):
        self.store.write("INSERT OR REPLACE INTO lookups VALUES (?, ?, ?)",
                         [key, json.dumps(value["v"], ensure_ascii=False), value["t"]])

    def save(self):
        pass

    def drop(self, prefix):
        self.store.write("DELETE FROM lookups WHERE starts_with(key, ?)", [prefix])


# ------------------------------------------------------------------ caches --

NET = threading.BoundedSemaphore(4)                    # max parallel outgoing requests


class CoverFiles:
    """Cover images saved on disk, one file per image URL, so each cover is downloaded only once
    (albums share a file). Served to the page from here instead of from Spotify or Apple."""
    MAGIC = ((b"\xff\xd8", "image/jpeg"), (b"\x89PNG", "image/png"), (b"RIFF", "image/webp"), (b"GIF8", "image/gif"))

    def __init__(self, folder):
        self.folder = folder
        os.makedirs(folder, exist_ok=True)

    def _path(self, url):
        return os.path.join(self.folder, hashlib.sha1(url.encode()).hexdigest()[:24] + ".img")

    def get(self, url):
        """(bytes, content type), downloading the image the first time."""
        path = self._path(url)
        try:
            with open(path, "rb") as f:
                body = f.read()
        except FileNotFoundError:
            with NET:
                req = urllib.request.Request(url, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=10) as r:
                    body = r.read(5_000_000)
            tmp = f"{path}.{threading.get_ident()}.tmp"
            with open(tmp, "wb") as f:
                f.write(body)
            os.replace(tmp, path)                          # never leaves half a file behind
        ctype = next((t for m, t in self.MAGIC if body.startswith(m)), "image/jpeg")
        return body, ctype


def http_json(url, retries=3, timeout=15, headers=None):
    for attempt in range(retries):
        try:
            with NET:
                req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code in (403, 429, 503) and attempt < retries - 1:
                time.sleep(4 * (attempt + 1))
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            if attempt < retries - 1:
                time.sleep(2)
                continue
            raise
    return None


def lookup_cover(uri, artist, title, apple_id=None):
    if apple_id:                                       # exact match by Apple Music track id
        d = http_json("https://itunes.apple.com/lookup?" + urllib.parse.urlencode({"id": apple_id}),
                      retries=1, timeout=6)
        art = ((d or {}).get("results") or [{}])[0].get("artworkUrl100")
        if art:
            return art.replace("100x100bb", "600x600bb")
    if uri:
        tid = uri.split(":")[-1]
        d = http_json("https://open.spotify.com/oembed?url=" +
                      urllib.parse.quote(f"https://open.spotify.com/track/{tid}", safe=""), retries=1, timeout=6)
        if d and d.get("thumbnail_url"):
            return d["thumbnail_url"]
    q = urllib.parse.urlencode({"term": f"{artist} {title}", "entity": "song", "limit": 5})
    # fail fast: covers block browser connections while they load; a miss is retried next time
    d = http_json("https://itunes.apple.com/search?" + q, retries=1, timeout=6)
    if not d or not d.get("results"):
        return None
    a = search_text(artist)
    best = next((r for r in d["results"] if search_text(r.get("artistName", "")).startswith(a[:6])),
                d["results"][0])
    art = best.get("artworkUrl100")
    return art.replace("100x100bb", "600x600bb") if art else None


def lookup_lyrics(artist, title):
    clean = re.sub(r"\s*[\(\[](feat|ft|with)\.?\s[^\)\]]*[\)\]]", "", title, flags=re.I)
    clean = re.sub(r"\s+-\s+.*remaster.*$", "", clean, flags=re.I)
    for params in ({"artist_name": artist, "track_name": clean}, {"q": f"{artist} {clean}"}):
        res = http_json("https://lrclib.net/api/search?" + urllib.parse.urlencode(params)) or []
        hit = (next((x for x in res if x.get("plainLyrics")), None)
               or next((x for x in res if x.get("syncedLyrics")), None)
               or next((x for x in res if x.get("instrumental")), None))
        if hit:
            if hit.get("instrumental"):
                return "This track is instrumental."
            if hit.get("plainLyrics"):
                return hit["plainLyrics"]
            return re.sub(r"^\[[^\]]*\]\s?", "", hit["syncedLyrics"], flags=re.M)
    return ""                                          # looked, nothing found




# ------------------------------------------------------------- music info --
#
# Genre, release year, length and a 30-second preview per song, from Apple's free
# iTunes Search API. It allows about 20 requests a minute, so a background thread
# works through songs in order of how much they're played (yours first) and caches
# the results in meta_cache.json. Songs in an Apple Music library export already
# carry genre, year and length and need no request for those.

def _meta_from_itunes(r):
    year = str(r.get("releaseDate") or "")[:4]
    return {"genre": r.get("primaryGenreName") or None, "year": int(year) if year.isdigit() else None,
            "duration_ms": r.get("trackTimeMillis") or None, "preview": r.get("previewUrl") or None,
            "apple_id": str(r["trackId"]) if r.get("trackId") else None,
            "track_count": r.get("trackCount") or None, "track_no": r.get("trackNumber") or None}


# Original single years where a library tag or later album release is misleading.
RELEASE_YEAR_CORRECTIONS = {
    "bring me the horizon\tdarkside": 2023,
}


class MetaStore:
    PAUSE = 3.2                                        # seconds between requests, ~19 a minute

    def __init__(self, lib, cache):
        self.lib, self.cache = lib, cache              # cache: SongCache (song_info), keyed by full names
        self.cv = threading.Condition()
        self.done = 0
        self.running = False
        self.version = 0                               # goes up with every song looked up (Library.sync_info)
        self.order = []
        for pair, m in lib.meta_seed.items():          # from the Apple library export, under Apple's names
            m = {k: v for k, v in m.items() if v is not None}
            hit, old = self.cache.get(pair)
            if not hit or not old:
                self.cache.set(pair, dict(m, source="library"), flush=False)
            elif any(v and not old.get(k) for k, v in m.items()):   # fill in fields added later (album sizes)
                self.cache.set(pair, {**old, **{k: v for k, v in m.items() if v and not old.get(k)}}, flush=False)
        self.cache.flush()

    def get(self, tid):
        m = self.cache.song(self.lib, tid)[1]
        key = self.lib.keys[tid]
        if m and key in RELEASE_YEAR_CORRECTIONS:
            return dict(m, year=RELEASE_YEAR_CORRECTIONS[key])
        return m

    def _set(self, tid, m):
        self.cache.set(self.lib.display[tid], m)
        self.version += 1

    def start(self):
        self.order = [tid for tid, in self.lib.q("SELECT tid FROM rt.act GROUP BY tid ORDER BY sum(ms) DESC, min(i)")]
        self.running = True
        threading.Thread(target=self._run, daemon=True).start()

    def progress(self):
        known = sum(1 for tid in self.order if self.cache.song(self.lib, tid)[0])
        return {"looked_up": known, "total": len(self.order), "running": self.running}

    def _todo(self):
        for tid in self.order:
            hit, m = self.cache.song(self.lib, tid)
            if not hit or (m and m.get("source") == "library" and m.get("apple_id") is None and not m.get("tried")):
                yield tid

    def _run(self):
        while True:
            batch, todo = [], self._todo()
            for tid in todo:
                if self.lib.apple_ids[tid]:
                    batch.append(tid)
                    if len(batch) >= 150:
                        break
                elif not batch:
                    self.fetch(tid)
                    break
            else:
                if not batch:
                    self.running = False
                    with self.cv:
                        self.cv.wait(timeout=300)  # sleep until asked for a preview
                    self.running = True
                    continue
            if batch:
                self._fetch_ids(batch)
            time.sleep(self.PAUSE)

    def _fetch_ids(self, tids, interactive=False):
        try:
            d = http_json("https://itunes.apple.com/lookup?" + urllib.parse.urlencode(
                {"id": ",".join(self.lib.apple_ids[t] for t in tids), "entity": "song"}),
                retries=1 if interactive else 2, timeout=8 if interactive else 15)
        except Exception:
            if not interactive:
                time.sleep(60)                         # probably rate limited: the background thread backs off
            return
        found = {str(r.get("trackId")): r for r in (d or {}).get("results", []) if r.get("wrapperType") == "track"}
        for tid in tids:
            r = found.get(self.lib.apple_ids[tid])
            old = self.cache.song(self.lib, tid)[1] or {}
            new = _meta_from_itunes(r) if r else {}
            self._set(tid, {**{k: v for k, v in old.items() if v}, **{k: v for k, v in new.items() if v},
                            "preview": new.get("preview") or old.get("preview"), "tried": True,
                            "source": old.get("source", "itunes")} if (r or old) else None)

    def fetch(self, tid, interactive=False):
        """Look one song up by name. Returns its info (or None). Interactive lookups
        (someone is waiting, e.g. for a game clip) fail fast instead of backing off."""
        artist, title = self.lib.display[tid]
        clean = re.sub(r"\s*[\(\[](feat|ft|with)\.?\s[^\)\]]*[\)\]]", "", title, flags=re.I)
        clean = re.sub(r"\s+-\s+.*remaster.*$", "", clean, flags=re.I)
        try:
            d = http_json("https://itunes.apple.com/search?" + urllib.parse.urlencode(
                {"term": f"{artist} {clean}", "entity": "song", "limit": 10}),
                retries=1 if interactive else 2, timeout=8 if interactive else 10)
        except Exception:
            if not interactive:
                time.sleep(60)
            return None
        want_a, want_t = search_text(norm_artist(artist, True)), search_text(norm_title(clean, True))
        best = None
        for r in (d or {}).get("results", []):
            ra = search_text(r.get("artistName", ""))
            rt = search_text(norm_title(r.get("trackName", ""), True))
            if not (ra.startswith(want_a[:6]) or want_a in ra):
                continue                               # wrong artist: better no info than wrong info
            if rt == want_t:
                best = r
                break
            if best is None and (rt.startswith(want_t) or want_t.startswith(rt)):
                best = r
        old = self.cache.song(self.lib, tid)[1] or {}
        if best:
            new = _meta_from_itunes(best)
            m = {**{k: v for k, v in old.items() if v and k != "tried"}, **{k: v for k, v in new.items() if v},
                 "preview": new["preview"] or old.get("preview"),
                 "tried": True, "source": old.get("source", "itunes")}
        else:
            m = dict(old, tried=True) if old else None
        self._set(tid, m)
        return m

    def preview(self, tid):
        m = self.get(tid)
        if m and m.get("preview"):
            return m["preview"]
        if m and m.get("tried"):
            return None
        if self.lib.apple_ids[tid]:                     # exact lookup by Apple Music id first
            self._fetch_ids([tid], interactive=True)
            m = self.get(tid)
            if m and m.get("preview"):
                return m["preview"]
        m = self.fetch(tid, interactive=True)
        return m.get("preview") if m else None

# --------------------------------------------------------- hidden artists --

def load_hidden(path):
    """Artist keys saved by the page's "Hide artists" list."""
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as fh:
            return [x["key"] if isinstance(x, dict) else str(x) for x in json.load(fh)]
    except (OSError, ValueError, KeyError) as e:
        print(f"  ! couldn't read {path}: {e}", file=sys.stderr)
        return []


def save_hidden(path, lib):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(lib.meta()["hidden"], fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


# ---------------------------------------------------------------- concerts --
# "Prepare for the concert": upcoming shows you enter on the page (saved to concerts.json),
# and the artist's popular songs (Deezer, falling back to iTunes), matched against your own history.
# Setlists are deliberately never looked at: no spoilers.

class ConcertStore:
    def __init__(self, path):
        self.path, self.lock = path, threading.Lock()
        self.items = []
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    self.items = [c for c in json.load(fh) if c.get("id") and c.get("artist") and c.get("date")]
            except (OSError, ValueError) as e:
                print(f"  ! couldn't read {path}: {e}", file=sys.stderr)

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.items, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def all(self):
        with self.lock:
            return [dict(c) for c in self.items]

    def get(self, cid):
        with self.lock:
            return next((dict(c) for c in self.items if c["id"] == cid), None)

    def add(self, artist, date, city, people):
        c = {"id": hashlib.sha1(f"{artist}|{date}|{time.time()}".encode()).hexdigest()[:10],
             "artist": artist, "date": date, "city": city, "people": people}
        with self.lock:
            self.items.append(c)
            self._save()
        return c

    def remove(self, cid):
        with self.lock:
            self.items = [c for c in self.items if c["id"] != cid]
            self._save()


def _song_norm(s):
    """Title for matching a popular song to your plays: no feat., remaster, live, version."""
    s = norm_title(s, True)
    s = re.sub(r"\s*[\(\[][^\)\]]*(live|version|edit|mix|mono|stereo|acoustic|demo|session)[^\)\]]*[\)\]]", "", s)
    s = re.sub(r"\s+-\s+.*(live|version|edit|mix|remaster|mono|stereo|acoustic|demo|session).*$", "", s)
    s = s.replace("&", "and")
    return re.sub(r"[^\w]+", " ", s).strip()


def fetch_popular(artist):
    """The artist's most popular songs: Deezer's top tracks, or an iTunes search as a fallback."""
    want = norm_artist(artist, True)
    try:
        d = http_json("https://api.deezer.com/search/artist?" + urllib.parse.urlencode({"q": artist, "limit": 10}),
                      retries=2, timeout=8) or {}
        found = d.get("data") or []
        best = next((a for a in found if norm_artist(a.get("name", ""), True) == want), None) or (found[0] if found else None)
        if best:
            top = http_json(f"https://api.deezer.com/artist/{best['id']}/top?limit=30", retries=2, timeout=8) or {}
            songs = [{"title": t.get("title_short") or t.get("title"), "full": t.get("title"),
                      "preview": t.get("preview") or None,
                      "cover": ((t.get("album") or {}).get("cover_medium")) or None}
                     for t in top.get("data") or [] if t.get("title")]
            if songs:
                return {"source": "Deezer", "artist": best.get("name"), "picture": best.get("picture_medium"),
                        "fans": best.get("nb_fan"), "songs": songs}
    except Exception as e:
        print(f"  ! Deezer lookup for {artist} failed: {e}", file=sys.stderr)
    d = http_json("https://itunes.apple.com/search?" + urllib.parse.urlencode(
        {"term": artist, "entity": "song", "attribute": "artistTerm", "limit": 60}), retries=2, timeout=8) or {}
    songs, seen = [], set()
    for r in d.get("results") or []:
        if norm_artist(r.get("artistName", ""), True) != want:
            continue
        k = _song_norm(r.get("trackName", ""))
        if k and k not in seen:
            seen.add(k)
            songs.append({"title": r.get("trackName"), "full": r.get("trackName"), "preview": r.get("previewUrl"),
                          "cover": (r.get("artworkUrl100") or "").replace("100x100bb", "250x250bb") or None})
    return {"source": "iTunes", "artist": artist, "picture": None, "fans": None, "songs": songs[:25]}


def concert_prep(lib, artist, pids, concert_day, popular):
    """Everything the concert page shows for one artist and the people going."""
    MIN_MS, DAYS90, FORGOT = 30_000, 90 * DAY, 120 * DAY
    n = norm_artist(artist, True)
    art = lib.levels["artist"]
    tids = [t for t, c in enumerate(lib.credits) if n in c]
    gid_of = {k: i for i, k in enumerate(art.keys)}
    main_gid = gid_of.get("a:" + n, -1)
    concert_ts = day_to_ts(concert_day) or time.time()

    by_artist = [Counter() for _ in pids]              # main-artist listening, to rank this artist
    last_any = [0.0] * len(pids)
    times = [defaultdict(list) for _ in pids]          # track -> play times (this artist only)
    ms_of = [Counter() for _ in pids]
    idx = {p: j for j, p in enumerate(pids)}
    base = f"SELECT * FROM rt.allp WHERE pid IN {lib.ids(pids)} AND ms >= {MIN_MS} AND ts <> 0"
    for pid, g, ms in lib.q(f"WITH c AS ({base}) SELECT pid, art, sum(ms) FROM c GROUP BY ALL"):
        by_artist[idx[pid]][g] = int(ms)
    for pid, last in lib.q(f"WITH c AS ({base}) SELECT pid, max(ts) FROM c GROUP BY pid"):
        last_any[idx[pid]] = last
    for pid, tid, t, ms in lib.q(f"WITH c AS ({base}) SELECT pid, tid, ts, ms FROM c WHERE tid IN {lib.ids(tids)} ORDER BY i"):
        j = idx[pid]
        times[j][tid].append(t)
        ms_of[j][tid] += ms

    # several versions of one song (live, remaster…) count together for matching
    by_title = defaultdict(list)
    for tid in tids:
        by_title[_song_norm(lib.display[tid][1])].append(tid)

    def plays_of(j, tids_):
        return sum(len(times[j][t]) for t in tids_)

    def last_of(j, tids_):
        return max((times[j][t][-1] for t in tids_ if times[j][t]), default=0.0)

    def item(title, tids_, **extra):
        best = max(tids_, key=lambda t: sum(len(times[j][t]) for j in range(len(pids)))) if tids_ else None
        out = {"title": title, "key": lib.keys[best] if best is not None else None,
               "plays": [plays_of(j, tids_) for j in range(len(pids))],
               "last": [iso_day(last_of(j, tids_)) if last_of(j, tids_) else None for j in range(len(pids))],
               "spotify": (f"https://open.spotify.com/track/{lib.uris[best].split(':')[-1]}"
                           if best is not None and lib.uris[best] else None), **extra}
        return out

    pop_items, pop_keys = [], set()
    for i, s in enumerate((popular or {}).get("songs") or []):
        k = _song_norm(s["title"])
        if not k or k in pop_keys:
            continue
        pop_keys.add(k)
        pop_items.append(item(s["title"], by_title.get(k, []), rank=len(pop_items) + 1,
                              preview=s.get("preview"), cover=s.get("cover")))
    likely = pop_items[:10]                            # their 10 most popular songs

    people = []
    for j, pid in enumerate(pids):
        ref = min(last_any[j] or concert_ts, concert_ts)   # "lately" means the end of this person's data
        songs = []
        for k, ts_ in by_title.items():
            all_t = sorted(t for tid in ts_ for t in times[j][tid])
            if all_t:
                songs.append((k, ts_, all_t))
        total = sum(len(x[2]) for x in songs)
        first = min((x[2][0] for x in songs), default=0.0)
        last = max((x[2][-1] for x in songs), default=0.0)
        rank = None
        if main_gid >= 0 and by_artist[j][main_gid]:
            mine = by_artist[j][main_gid]
            rank = 1 + sum(1 for g, v in by_artist[j].items() if v > mine and g >= 0)
        forgotten, repeat, deep = [], [], []
        for k, ts_, all_t in songs:
            nplays, recent = len(all_t), sum(1 for t in all_t if t > ref - DAYS90)
            title = lib.display[max(ts_, key=lambda t: len(times[j][t]))][1]
            if nplays >= 5 and all_t[-1] < ref - FORGOT:
                forgotten.append((nplays, item(title, ts_, days_since=int((ref - all_t[-1]) // DAY))))
            if recent >= 3:
                repeat.append((recent, item(title, ts_, recent=recent)))
            if nplays >= 5 and k not in pop_keys:
                deep.append((nplays, item(title, ts_)))
        learn = [x for x in pop_items if x["plays"][j] < 3]
        known = sum(1 for x in likely if x["plays"][j] >= 3)
        people.append({
            "pid": pid, "plays": total, "ms": sum(ms_of[j].values()), "songs": len(songs),
            "first": iso_day(first) if first else None, "last": iso_day(last) if last else None,
            "rank": rank, "ready": {"known": known, "of": len(likely)},
            "forgotten": [x for _, x in sorted(forgotten, key=lambda x: -x[0])][:30],
            "repeat": [x for _, x in sorted(repeat, key=lambda x: -x[0])][:20],
            "deep": [x for _, x in sorted(deep, key=lambda x: -x[0])][:20],
            "learn": learn[:30],
        })

    shared = []
    if len(pids) > 1:
        for k, ts_ in by_title.items():
            v = [plays_of(j, ts_) for j in range(len(pids))]
            if min(v) >= 3:
                title = lib.display[max(ts_, key=lambda t: plays_of(0, [t]) + plays_of(1, [t]))][1]
                shared.append((min(v), item(title, ts_)))
        shared.sort(key=lambda x: -x[0])

    # past shows: did it change how much you listen? 30 days before vs after
    after = None
    if concert_ts < time.time():
        after = []
        for j in range(len(pids)):
            b = sum(1 for ts_ in times[j].values() for t in ts_ if concert_ts - 30 * DAY <= t < concert_ts)
            a = sum(1 for ts_ in times[j].values() for t in ts_ if concert_ts + DAY <= t < concert_ts + 31 * DAY)
            after.append({"before": b, "after": a, "has_data": last_any[j] >= concert_ts + 31 * DAY})

    return {"artist_known": bool(tids), "people_full": people, "popular": pop_items,
            "shared": [x for _, x in shared][:30],
            "after": after}


def concert_summary(lib, artist, pids):
    """Quick numbers for the concert list: plays and songs per person going."""
    n = norm_artist(artist, True)
    tids = [t for t, c in enumerate(lib.credits) if n in c]
    got = {}
    if tids:
        got = {pid: (k, s) for pid, k, s in lib.q(f"""SELECT pid, count(*), count(DISTINCT tid) FROM rt.allp
                                                      WHERE tid IN {lib.ids(tids)} AND pid IN {lib.ids(pids)}
                                                      AND ms >= 30000 GROUP BY pid""")}
    return [{"pid": pid, "plays": got.get(pid, (0, 0))[0], "songs": got.get(pid, (0, 0))[1]} for pid in pids]


# ------------------------------------------------------------------ extras --
# More fun: your A–Z of artists, the words in your song titles (and how dark they are),
# one-hit wonders, and for two people: telepathy (the same song within an hour, out of nowhere)
# and your most in-sync day. Plus the rediscover roulette.

TITLE_STOP = set("""a an the and or of to in on at for with from by is are was be it its it's i i'm im me my you your
you're we our us he she his her they them this that these those not no don't dont do just so up out down all
what when where who how why can can't cant will won't got get let oh yeah la na feat ft remix version live edit like song
mix remastered remaster radio acoustic pt part ii iii vs x de el la le les der die das und von over away want take way into back""".split())
DARK = re.compile(r"\b(death|dead|die|dying|kill|killer|blood|bleed|hell|demon|devil|grave|funeral|pain|hate|"
                  r"war|dark|darkness|black|nightmare|scream|fear|knife|bullet|suicide|sin|sinner|chaos|ghost|"
                  r"cold|broken|bury|burial|corpse|doom|evil|curse|cursed|venom|poison|tod|tot|sterben|hölle)\b", re.I)
LIGHT = re.compile(r"\b(love|lover|sun|sunshine|happy|happiness|light|smile|heaven|summer|dance|dancing|sweet|"
                   r"baby|honey|dream|dreams|kiss|beautiful|shine|golden|paradise|joy|good|friend|friends|fly|"
                   r"liebe|sonne|angel)\b", re.I)


def _letter(name):
    c = _strip_accents(name.strip())[:1].upper()
    if not c:
        return None
    return c if "A" <= c <= "Z" else "#"


def _extras(self, lo_ts, hi_ts, sel, minplay_ms, part="all"):
    """part: taste (A–Z, title words, one-hit wonders), sync (telepathy, in-sync days), unusual (sessions),
    or all. Each part is its own request, so the page can show the quick ones first."""
    art = self.levels["artist"]
    if part == "unusual":
        return {"people": [{"pid": pid, "unusual": self._unusual(lo_ts, hi_ts, pid, minplay_ms)} for pid in sel]}
    pairs = []
    if part in ("sync", "all") and len(sel) > 1:
        for ai in range(len(sel)):
            for bi in range(ai + 1, len(sel)):
                pairs.append(self._sync_pair(lo_ts, hi_ts, sel[ai], sel[bi], minplay_ms))
    if part == "sync":
        return {"pairs": pairs}
    c = self._counted(lo_ts, hi_ts, sel, minplay_ms)
    art_ms, art_top, art_n, plays = defaultdict(Counter), defaultdict(dict), defaultdict(Counter), defaultdict(Counter)
    for pid, g, ms, n in self.q(f"WITH c AS ({c}) SELECT pid, art, sum(ms), count(*) FROM c GROUP BY ALL ORDER BY min(i)"):
        art_ms[pid][g], art_n[pid][g] = int(ms), n
    for pid, g, tid, n in self.q(f"""WITH c AS ({c}),
            t AS (SELECT pid, art, tid, count(*) AS n, min(i) AS f FROM c GROUP BY ALL)
            SELECT pid, art, tid, n FROM t QUALIFY row_number() OVER (PARTITION BY pid, art ORDER BY n DESC, f) = 1"""):
        art_top[pid][g] = (tid, n)
    for pid, tid, n in self.q(f"WITH c AS ({c}) SELECT pid, tid, count(*) FROM c GROUP BY ALL ORDER BY min(i)"):
        plays[pid][tid] = n
    people = []
    for pid in sel:
        total = sum(plays[pid].values())

        # A–Z: the top artist for each first letter
        letters = {}
        for g, ms in art_ms[pid].most_common():
            L = _letter(art.title[g])
            if not L:
                continue
            x = letters.setdefault(L, {"letter": L, "artist": art.title[g], "ms": ms, "n": 0,
                                       "cover_key": self.keys[art_top[pid][g][0]]})
            x["n"] += 1

        # words in song titles, weighted by plays
        words, dark, light = Counter(), 0, 0
        for tid, n in plays[pid].items():
            ws, is_dark, is_light = self.title_words(tid)
            for w in ws:
                words[w] += n
            dark += n if is_dark else 0
            light += n if is_light else 0
        top_words = [{"word": w, "plays": n} for w, n in words.most_common(24)]

        # one-hit wonders: artists you only know for one song
        ohw = []
        for g, n_art in art_n[pid].items():
            tid, n = art_top[pid][g]
            if n >= 15 and n / n_art >= 0.9:
                ohw.append((n, self._song(tid, plays=n, share=round(n / n_art, 3), artist_plays=n_art)))
        ohw.sort(key=lambda x: -x[0])

        people.append({"pid": pid, "letters": sorted(letters.values(), key=lambda x: x["letter"]),
                       "missing": [L for L in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if L not in letters],
                       "words": top_words, "plays": total,
                       "dark": round(dark / total, 4) if total else 0.0, "light": round(light / total, 4) if total else 0.0,
                       "one_hit": [x for _, x in ohw[:30]]})
        if part == "all":
            people[-1]["unusual"] = self._unusual(lo_ts, hi_ts, pid, minplay_ms)
    return {"people": people, "pairs": pairs}


def _title_words(self, tid):
    """The words of a song title (without "(feat. …)" and "- Remastered"), and whether it sounds dark / light."""
    cache = self.__dict__.setdefault("_title_cache", {})
    hit = cache.get(tid)
    if hit is None:
        clean = re.sub(r"[\(\[].*?[\)\]]|\s-\s.*$", "", self.display[tid][1])
        ws = [w for w in set(re.findall(r"[^\W\d_][\w']+", clean.lower())) if len(w) > 2 and w not in TITLE_STOP]
        hit = cache[tid] = (ws, bool(DARK.search(clean)), bool(LIGHT.search(clean)))
    return hit


def _telepathy_sql(self, a, b, where, table="rt.act"):
    """Plays of a and b that came "out of nowhere" (not played for 30+ days by that person) within an hour
    of the other person's own out-of-nowhere play of the same song: (i, ts, tid, pid, lday, other's ts)."""
    return f"""WITH c AS (SELECT i, ts, tid, pid, lday FROM {table} WHERE pid IN ({int(a)}, {int(b)}) AND {where}),
        f AS (SELECT *, lag(ts) OVER (PARTITION BY pid, tid ORDER BY i) AS prev FROM c),
        g AS (SELECT *, (prev IS NULL OR ts - prev > {30 * DAY}) AS fresh FROM f),
        h AS (SELECT *,
                last_value(CASE WHEN pid = {int(a)} THEN ts END IGNORE NULLS) OVER w AS la,
                last_value(CASE WHEN pid = {int(a)} THEN fresh END IGNORE NULLS) OVER w AS fa,
                last_value(CASE WHEN pid = {int(b)} THEN ts END IGNORE NULLS) OVER w AS lb,
                last_value(CASE WHEN pid = {int(b)} THEN fresh END IGNORE NULLS) OVER w AS fb
              FROM g WINDOW w AS (PARTITION BY tid ORDER BY i ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING)),
        e AS (SELECT i, ts, tid, pid, lday, CASE WHEN pid = {int(a)} THEN lb ELSE la END AS lq,
                     CASE WHEN pid = {int(a)} THEN fb ELSE fa END AS fq, fresh FROM h)
        SELECT i, ts, tid, pid, lday, lq FROM e WHERE fresh AND lq IS NOT NULL AND ts - lq <= 3600 AND fq"""


def _sync_pair(self, lo_ts, hi_ts, a, b, minplay_ms):
    """Telepathy: both played the same song within an hour, neither having played it for 30+ days.
    In sync: the day the two of you played the most of the same songs."""
    where = f"{self.frame(lo_ts, hi_ts)} AND ms >= {int(minplay_ms)} AND ts <> 0"
    events, seen = [], set()
    for i, t, tid, p, lday, lq in self.q(self._telepathy_sql(a, b, where) + " ORDER BY i"):
        k = (tid, lday)
        if k not in seen:
            seen.add(k)
            events.append({**self._song(tid), "first": b if p == a else a, "second": p,
                           "minutes": max(1, round((t - lq) / 60)), "day": iso_day(t)})
    best, shared_days = None, 0
    for d, na, nb, common in self.q(f"""
            WITH d AS (SELECT DISTINCT pid, lday, tid FROM rt.act WHERE pid IN ({int(a)}, {int(b)}) AND {where}),
            s AS (SELECT lday, count(*) FILTER (WHERE pid = {int(a)}) AS na, count(*) FILTER (WHERE pid = {int(b)}) AS nb
                  FROM d GROUP BY lday),
            x AS (SELECT da.lday, count(*) AS common FROM d da JOIN d db ON da.lday = db.lday AND da.tid = db.tid
                  WHERE da.pid = {int(a)} AND db.pid = {int(b)} GROUP BY da.lday)
            SELECT lday, na, nb, common FROM s JOIN x USING (lday) ORDER BY lday"""):
        shared_days += 1
        if na >= 5 and nb >= 5:
            score = common / (na + nb - common)
            if not best or (score, common) > best[0]:
                best = ((score, common), d)
    sync = None
    if best:
        (score, n), d = best
        common = [tid for tid, in self.q(f"""SELECT tid FROM rt.act WHERE pid = {int(a)} AND lday = {int(d)} AND {where}
                                            INTERSECT SELECT tid FROM rt.act WHERE pid = {int(b)} AND lday = {int(d)}
                                            AND {where}""")]
        sync = {"day": datetime.fromordinal(d).date().isoformat(), "share": round(score, 3), "common": n,
                "songs": [self._song(tid) for tid in sorted(common, key=lambda t: -self.track_n[t])[:6]]}
    events.reverse()                          # newest first
    return {"a": a, "b": b, "telepathy": events[:40], "telepathy_n": len(events), "shared_days": shared_days, "sync": sync}


def _roulette(self, pid, minplay_ms, n=40):
    """Songs you loved (8+ plays) but haven't played in over a year, by the end of your history."""
    rows = self.q(f"SELECT tid, count(*), max(ts) FROM rt.act WHERE pid = {int(pid)} AND ts <> 0 "
                  f"AND ms >= {int(minplay_ms)} GROUP BY tid ORDER BY min(i)")
    end = max((r[2] for r in rows), default=0.0)
    cands = [(tid, k, last) for tid, k, last in rows if k >= 8 and last < end - 365 * DAY]
    if not cands:
        return []
    pickd = random.sample(cands, min(n, len(cands)))
    return [self._song(tid, plays=k, last=iso_day(last), years=round((end - last) / (365 * DAY), 1))
            for tid, k, last in pickd]


def _unusual(self, lo_ts, hi_ts, pid, minplay_ms, limit=30):
    """Listening sessions (30+ minutes of silence starts a new one) that don't look like you:
    off your usual taste, full of songs you'd never played, at an hour you're rarely up,
    much longer than usual, one song on loop, or a deep dive into an artist you never touch otherwise."""
    art = self.levels["artist"]
    c = self._counted(lo_ts, hi_ts, (pid,), minplay_ms)
    total_ms = self.q(f"WITH c AS ({c}) SELECT coalesce(sum(ms), 0) FROM c")[0][0]
    if not total_ms:
        return []
    hour_n = Counter({h: n for h, n in self.q(f"WITH c AS ({c}) SELECT hour, count(*) FROM c GROUP BY hour")})
    art_n = Counter({g: n for g, n in self.q(f"WITH c AS ({c}) SELECT art, count(*) FROM c GROUP BY art")})
    pre = f"""WITH c AS ({c}),
        s AS ({self._seq(c, minplay_ms)}),
        am AS (SELECT art, sum(ms) AS ms FROM c GROUP BY art),
        fe AS (SELECT tid, min(i) AS fi FROM rt.act WHERE pid = {int(pid)} AND ts <> 0 GROUP BY tid),
        ss AS (SELECT sid, count(*) AS n, sum(s.ms) AS ms, min(ts) AS start, max(ts) AS stop, arg_max(s.ms, i) AS last_ms,
                      arg_min(hour, i) AS hour, arg_min(lday, i) AS lday,
                      count(*) FILTER (WHERE am.ms / {float(total_ms)!r} < 0.005) AS strange,
                      count(*) FILTER (WHERE fe.fi = s.i) AS new_n
               FROM s JOIN am USING (art) JOIN fe USING (tid) GROUP BY sid HAVING count(*) >= 5),
        tt AS (SELECT sid, tid, count(*) AS k, min(i) AS f FROM s WHERE sid IN (SELECT sid FROM ss) GROUP BY ALL),
        ta AS (SELECT sid, art, count(*) AS k, min(i) AS f FROM s WHERE sid IN (SELECT sid FROM ss) GROUP BY ALL)"""
    stats = []
    for sid, n, ms, start, stop, last_ms, hour, lday, strange, new_n, tid, k, g, kg in self.q(pre + """
            , t1 AS (SELECT * FROM tt QUALIFY row_number() OVER (PARTITION BY sid ORDER BY k DESC, f) = 1),
            a1 AS (SELECT * FROM ta QUALIFY row_number() OVER (PARTITION BY sid ORDER BY k DESC, f) = 1)
            SELECT ss.sid, n, ms, start, stop, last_ms, hour, lday, strange, new_n, t1.tid, t1.k, a1.art, a1.k
            FROM ss JOIN t1 USING (sid) JOIN a1 USING (sid) ORDER BY ss.sid"""):
        stats.append({"sid": sid, "n": n, "ms": int(ms), "start": start, "off": strange / n, "new": new_n / n,
                      "new_n": new_n, "dur": stop - start + last_ms / 1000, "hour": hour, "lday": lday,
                      "top": (tid, k), "dive": (g, kg)})
    if len(stats) < 10:
        return []
    all_hours = sum(hour_n.values()) or 1

    def pctl(key):
        vals = sorted(x[key] for x in stats)
        return lambda v: bisect.bisect_left(vals, v) / len(vals)
    p_off, p_new, p_dur = pctl("off"), pctl("new"), pctl("dur")
    med_dur = sorted(x["dur"] for x in stats)[len(stats) // 2]

    out = []
    for x in stats:
        tags, score = [], 0.0
        if x["off"] >= 0.6 and p_off(x["off"]) >= 0.9:
            tags.append({"kind": "off", "emoji": "🧭", "text": f"{round(x['off'] * 100)}% of it by artists you almost never play"})
            score += 2 * x["off"]
        if x["new_n"] >= 5 and x["new"] >= 0.5 and p_new(x["new"]) >= 0.9:
            tags.append({"kind": "new", "emoji": "🆕", "text": f"{x['new_n']} songs you’d never played before"})
            score += 2 * x["new"]
        if x["hour"] is not None and hour_n[x["hour"]] / all_hours < 0.015:
            tags.append({"kind": "hour", "emoji": "🌙" if x["hour"] < 7 or x["hour"] >= 22 else "⏰",
                         "text": f"started at {x['hour']}:00, when you almost never listen"})
            score += 1.0
        if x["dur"] >= 3 * med_dur and p_dur(x["dur"]) >= 0.98 and x["dur"] >= 3 * 3600:
            tags.append({"kind": "long", "emoji": "🏃", "text": f"a {x['dur'] / 3600:.1f}-hour marathon "
                                                                 f"({round(x['dur'] / max(med_dur, 1))}× your usual)"})
            score += 1.5
        tid, k = x["top"]
        if k >= 6 and k / x["n"] >= 0.6:
            tags.append({"kind": "loop", "emoji": "🔁", "text": f"“{self.display[tid][1]}” {k} times"})
            score += 1.5
        g, kg = x["dive"]
        if kg >= 5 and kg / art_n[g] >= 0.8:
            tags.append({"kind": "dive", "emoji": "🕳️", "text": f"a deep dive into {art.title[g]}: "
                                                                 f"{round(kg / art_n[g] * 100)}% of all your plays of them"})
            score += 2.0
        if tags:
            out.append((score + 0.1 * math.log1p(x["n"]), x, tags))
    out.sort(key=lambda z: -z[0])
    out = out[:limit]
    # the top songs and artists, only for the sessions that made the list
    shown = self.ids(x["sid"] for _, x, _ in out)
    songs, artists = defaultdict(list), defaultdict(list)
    for sid, tid, k in self.q(pre + f""" SELECT sid, tid, k FROM tt WHERE sid IN {shown}
            QUALIFY row_number() OVER (PARTITION BY sid ORDER BY k DESC, f) <= 5 ORDER BY sid, k DESC, f"""):
        songs[sid].append(self._song(tid, plays_here=k))
    for sid, g in self.q(pre + f""" SELECT sid, art FROM ta WHERE sid IN {shown}
            QUALIFY row_number() OVER (PARTITION BY sid ORDER BY k DESC, f) <= 3 ORDER BY sid, k DESC, f"""):
        artists[sid].append(art.title[g])
    return [{"start": iso_day(x["start"]), "day": datetime.fromordinal(x["lday"]).date().isoformat(),
             "hour": x["hour"], "songs": x["n"], "ms": x["ms"], "tags": tags,
             "artists": artists[x["sid"]], "top": songs[x["sid"]]} for _, x, tags in out]


Library._extras, Library._sync_pair, Library._roulette, Library._unusual = _extras, _sync_pair, _roulette, _unusual
Library.title_words, Library._telepathy_sql = _title_words, _telepathy_sql


# ------------------------------------------------------------------- moods --
# Song moods come from the lyrics (lrclib.net, the same source as the lyrics popup): a background
# thread fetches the lyrics of the songs you play most, politely (one song at a time, with a pause),
# and keeps them in lyrics_cache.json. Each song gets a mood mix from a small word list per mood,
# in English and German (other languages are recognised and left without a mood).

MOODS = (("sad", "Heartbreak", "💔"), ("angry", "Rage", "😡"), ("dark", "Darkness", "🖤"), ("love", "Love", "❤️"),
         ("party", "Party", "🎉"), ("hope", "Hope", "🌅"), ("defiant", "Defiance", "💪"))
_MOOD_WORDS = {
    "sad": """sad sadness cry cries crying cried tears tear alone lonely loneliness goodbye goodbyes miss missing
        lost lose losing broken heartbreak heartache hurt hurts hurting empty sorrow regret regrets grief sorry apart
        gone fade fading faded cold colder wept weep mourn mourning numb tired hollow ache aching memories memory
        remember forgotten forget leaving left rain falling fall fell
        traurig weinen tränen allein einsam vermissen verloren schmerz kalt leer vergessen abschied""",
    "angry": """hate hated hatred rage raging fight fighting fought kill killing killed scream screaming screamed war
        burn burning revenge anger angry fury furious destroy destroyed destruction violence violent enemy enemies
        fuck fucking damn bitch smash crush break breaking bullet bullets gun guns knife blade attack beast
        hass hassen wut krieg kampf töten zerstören feuer brennen rache""",
    "dark": """death dead die dying darkness dark hell demon demons devil grave graves blood bleed bleeding nightmare
        nightmares shadow shadows evil curse cursed coffin sin sins sinner abyss doom ghost ghosts haunt haunted
        poison venom corpse funeral bury buried decay rot rotting grim reaper serpent satan wicked
        tod tot sterben blut hölle teufel dunkel dunkelheit grab schatten böse sünde""",
    "love": """love loved loving lover lovers heart hearts kiss kisses kissing baby darling honey hold holding touch
        together forever beautiful desire mine yours sweet sweetheart embrace romance tender babe
        liebe lieben liebst herz küss küssen kuss schatz zusammen""",
    "party": """dance dancing danced party tonight drink drinking drunk club fun wild shake celebrate crazy music
        move moving groove jump bounce weekend dj beat beats floor bottle shots
        tanz tanzen party trinken feiern""",
    "hope": """hope hoping light sun sunshine rise rising free freedom dream dreams dreaming peace home believe sky
        heaven morning smile smiling heal healing shine shining better tomorrow alive bright golden wings fly
        hoffnung licht sonne frei freiheit traum träume himmel morgen leben""",
    "defiant": """stand standing strong stronger power powerful survive surviving survivor control unbreakable
        rebel rebellion riot resist king kings queen crown throne glory victory win winning warrior warriors
        louder never conquer unstoppable fearless defy defiant march army legion pride
        stark stärker kämpfen niemals sieg macht""",
}
MOOD_LEX = {}
for _m, _ws in _MOOD_WORDS.items():
    for _w in _ws.split():
        MOOD_LEX.setdefault(_w, []).append(_m)
_LANG_STOP = {
    "en": set("the and you i to a me my it is in of that your on we be for this all so what with no don't not are".split()),
    "de": set("ich und die der du nicht das ist ein mich mir es zu sie wir in dich dir den so auf mit was sein".split()),
    "pl": set("i nie się to w na jest że mnie ja ty jak co tak mi już do czy by ale".split()),
    "ro": set("și nu în că eu tu mă ce pe la cu o un de să e te mai sunt".split()),
    "es": set("y que de no el la en me te lo mi tu es un una por con se yo".split()),
    "fr": set("je et le la les tu de que pas un une est dans mon ne me te pour".split()),
}
LYRIC_STOP = TITLE_STOP | set().union(*_LANG_STOP.values()) | set("""ooh oh ah uh hey yeah whoa na la da ya
    i'll i've i'd you'll you've you'd we'll we're they're there's that's what's ain't gonna wanna gotta cause
    'cause em im ive youre its dont cant wont didnt doesnt isnt wasnt aint one two now never ever every
    some more only than then there here their they them been have has had was were would could should
    can will just like got get know see say said tell make made come go going gone take way back still
    ich du er sie es wir ihr nicht und oder aber den dem des ein eine einen einem mein dein sein kein noch
    nur schon auch wie wo wenn dann denn doch hab habe hat bin bist sind war will kann""".split())


def analyze_lyrics(text):
    """{lang, inst, n, uniq, words: {word: count} (top 80), mood: {mood: share}} for one song's lyrics."""
    if not text:
        return None
    if text.strip() == "This track is instrumental.":
        return {"inst": True, "lang": None, "n": 0, "uniq": 0, "words": {}, "mood": {}}
    words = re.findall(r"[^\W\d_]+(?:'[^\W\d_]+)?", text.lower())
    if not words:
        return None
    counts = Counter(words)
    lang = max(_LANG_STOP, key=lambda l: sum(counts[w] for w in _LANG_STOP[l]))
    hits = Counter()
    if lang in ("en", "de"):
        for w, c in counts.items():
            for m in MOOD_LEX.get(w, ()):
                hits[m] += min(c, 4)                   # a chorus repeated ten times counts a bit, not ten times
    tot = sum(hits.values())
    mood = {m: round(v / tot, 3) for m, v in hits.items()} if tot >= 3 else {}
    top = Counter({w: c for w, c in counts.items() if len(w) > 2 and w not in LYRIC_STOP}).most_common(80)
    return {"inst": False, "lang": lang, "n": len(words), "uniq": len(counts), "words": dict(top), "mood": mood}


class MoodStore:
    PAUSE = 1.5                                        # seconds between songs: lrclib is a free community service
    ANALYZER = 1                                       # bump when analyze_lyrics changes: songs are analysed again

    def __init__(self, lib, lyrics):
        self.lib, self.lyrics = lib, lyrics
        self.cache = {}                                # track id -> analysis (or None: no lyrics)
        self.lock = threading.Lock()
        # analyses of the stored lyrics, kept in the store under the same (artist, full title)
        self.saved = {(a, t): json.loads(x) for a, t, x in lib.store.q(
            "SELECT artist, title, analysis FROM lyrics_analysis WHERE version = ?", [self.ANALYZER])}
        self.unsaved = {}
        self.running, self.version, self.enabled = False, 0, False
        self.urgent = deque()                          # songs to look up before the rest (lyrics arena)
        self.synced, self.synced_version = {}, None    # what rt.tlyr / rt.twords hold
        # songs worth looking up, most played first
        self.order = [tid for tid, in lib.q("SELECT tid FROM rt.allp WHERE ms >= 30000 GROUP BY tid "
                                            "HAVING count(*) >= 3 ORDER BY count(*) DESC, min(i)")]

    def song(self, tid):
        """The analysis for a song, if its lyrics have been looked up."""
        with self.lock:
            if tid in self.cache:
                return self.cache[tid]
        pair, text = self.lyrics.song_pair(self.lib, tid)
        if pair is None:
            return None
        with self.lock:
            known = pair in self.saved
            a = self.saved.get(pair)
        if not known:
            a = analyze_lyrics(text)
        with self.lock:
            if not known:
                self.saved[pair] = self.unsaved[pair] = a
            self.cache[tid] = a
        return a

    def save(self):
        with self.lock:
            items, self.unsaved = list(self.unsaved.items()), {}
        if items:
            self.lib.store.write("""INSERT OR REPLACE INTO lyrics_analysis SELECT unnest($a::VARCHAR[]),
                                    unnest($t::VARCHAR[]), $v, unnest($x::VARCHAR[])""",
                                 {"a": [p[0] for p, _ in items], "t": [p[1] for p, _ in items], "v": self.ANALYZER,
                                  "x": [json.dumps(x, ensure_ascii=False) for _, x in items]})

    def start(self):
        self.enabled = self.running = True
        threading.Thread(target=self._run, daemon=True).start()

    def prioritize(self, tids):
        """Look these songs up next (the lyrics arena asks for songs it may offer but couldn't check yet)."""
        if not self.enabled:
            return                                     # --no-lyrics-scan: only fetch what someone opens
        with self.lock:
            queued = set(self.urgent)
            self.urgent.extend(t for t in tids if t not in queued and not self.lyrics.song(self.lib, t)[0])
            restart = not self.running and self.urgent
            if restart:
                self.running = True
        if restart:
            threading.Thread(target=self._run, daemon=True).start()

    def _todo(self):
        def urgent():
            while True:
                with self.lock:
                    if not self.urgent:
                        return
                    tid = self.urgent.popleft()
                yield tid
        for tid in self.order:
            yield from urgent()
            yield tid
        yield from urgent()

    def progress(self):
        done = sum(1 for tid in self.order if self.lyrics.song(self.lib, tid)[0])
        return {"done": done, "total": len(self.order), "running": self.running}

    def _run(self):
        n = 0
        for tid in self._todo():
            if self.lyrics.song(self.lib, tid)[0]:
                continue
            artist, title = self.lib.display[tid]
            try:
                text = lookup_lyrics(artist, title)
            except Exception:
                time.sleep(30)                         # offline or rate-limited: back off, try the next one later
                continue
            self.lyrics.set((artist, title), text)
            with self.lock:
                self.cache.pop(tid, None)
                self.saved.pop((artist, title), None)
            n += 1
            if n % 25 == 0:
                self.version += 1                      # lets cached mood stats refresh as more songs come in
            time.sleep(self.PAUSE)
        self.version += 1
        with self.lock:
            self.running = bool(self.urgent)
        if self.running:                               # asked for more while finishing up
            threading.Thread(target=self._run, daemon=True).start()

    def sync(self):
        """Copy the lyrics analyses into rt.tlyr (language, length, mood mix per song) and rt.twords
        (the words of each song's lyrics), so the mood stats are SQL joins. Only songs whose analysis
        changed since last time are written."""
        lib = self.lib
        with lib.sync_lock:
            if self.synced_version == self.version:
                return
            version = self.version
            changed = {}
            for tid in range(len(lib.keys)):
                a = self.song(tid)
                if a is not self.synced.get(tid):
                    changed[tid] = a
            self.save()
            if not changed:
                self.synced_version = version
                return
            L = {k: [] for k in ("tid", "inst", "lang", "nw", "uniq", "has", "top", "share", *MOOD_IDS)}
            W = {"tid": [], "word": [], "c": []}
            for tid, a in changed.items():
                if not a:
                    continue
                L["tid"].append(tid)
                L["inst"].append(a["inst"])
                L["lang"].append(a["lang"])
                L["nw"].append(a["n"])
                L["uniq"].append(a["uniq"])
                L["has"].append(bool(a["mood"]))
                top = max(a["mood"].items(), key=lambda kv: kv[1]) if a["mood"] else (None, None)
                L["top"].append(top[0])
                L["share"].append(top[1])
                for m in MOOD_IDS:
                    L[m].append(float(a["mood"].get(m, 0.0)))
                if not a["inst"]:
                    for w, c in a["words"].items():
                        W["tid"].append(tid)
                        W["word"].append(w)
                        W["c"].append(c)
            cur = lib.store.cursor()
            cur.execute("BEGIN")
            try:
                gone = list(changed)
                cur.execute("DELETE FROM rt.tlyr WHERE tid IN (SELECT unnest($t::INTEGER[]))", {"t": gone})
                cur.execute("DELETE FROM rt.twords WHERE tid IN (SELECT unnest($t::INTEGER[]))", {"t": gone})
                if L["tid"]:
                    moods = ", ".join(f"unnest(${m}::DOUBLE[])" for m in MOOD_IDS)
                    cur.execute(f"""INSERT INTO rt.tlyr SELECT unnest($tid::INTEGER[]), unnest($inst::BOOLEAN[]),
                                    unnest($lang::VARCHAR[]), unnest($nw::INTEGER[]), unnest($uniq::INTEGER[]),
                                    unnest($has::BOOLEAN[]), unnest($top::VARCHAR[]), unnest($share::DOUBLE[]), {moods}""", L)
                if W["tid"]:
                    cur.execute("INSERT INTO rt.twords SELECT unnest($tid::INTEGER[]), unnest($word::VARCHAR[]), "
                                "unnest($c::INTEGER[])", W)
                cur.execute("COMMIT")
            except Exception:
                cur.execute("ROLLBACK")
                raise
            self.synced.update(changed)
            self.synced_version = version


MOOD_IDS = tuple(m for m, _, _ in MOODS)


def mood_mix(store, tids_plays):
    """Weighted mood shares over (track, plays) pairs, plus the share of plays that had a mood."""
    acc, with_mood, total = Counter(), 0, 0
    for tid, n in tids_plays:
        total += n
        a = store.song(tid)
        if a and a["mood"]:
            with_mood += n
            for m, v in a["mood"].items():
                acc[m] += v * n
    return ({m: round(acc[m] / with_mood, 4) for m, _, _ in MOODS} if with_mood else {}), with_mood, total


def _mix_sql(group):
    """SQL: per person and group, the plays, the plays with a mood and the sum of each mood share."""
    sums = ", ".join(f"coalesce(sum(m_{m}) FILTER (WHERE has), 0)" for m in MOOD_IDS)
    return f"SELECT pid, {group}, count(*), count(*) FILTER (WHERE has), {sums} FROM c GROUP BY ALL"


def _mix(with_mood, sums):
    return {m: round(v / with_mood, 4) for m, v in zip(MOOD_IDS, sums)} if with_mood else {}


def _lyrics_stats(self, lo_ts, hi_ts, sel, minplay_ms, store, version):
    """Moods and lyrics words for each person: mood mix, top songs per mood, moods by time of day,
    by season and by month, the words you hear most, and a few lyric records."""
    store.sync()
    c = f"""WITH c AS (SELECT a.i, a.pid, a.tid, a.hour, a.lyear, a.lmonth, l.tid IS NOT NULL AS analysed, l.inst,
                              l.lang, l.nw, l.uniq, coalesce(l.has, FALSE) AS has, l.top, l.share,
                              {", ".join(f"l.m_{m}" for m in MOOD_IDS)}
                       FROM ({self._counted(lo_ts, hi_ts, sel, minplay_ms)}) a LEFT JOIN rt.tlyr l USING (tid))"""
    P = {pid: {"plays": 0, "with_mood": 0, "analysed": 0, "inst": 0, "heard": 0, "vocab": 0, "mix": {},
               "parts": {}, "seasons": {}, "months": [], "langs": [], "words": [], "top": defaultdict(list),
               "wordy": [], "rep": []} for pid in sel}
    for pid, _, total, wm, *sums in self.q(c + " " + _mix_sql("0")):
        P[pid].update(plays=total, with_mood=wm, mix=_mix(wm, sums))
    for pid, b, total, wm, *sums in self.q(c + " " + _mix_sql("hour // 3").replace("FROM c", "FROM c WHERE hour IS NOT NULL")):
        P[pid]["parts"][b] = (_mix(wm, sums), total, wm)
    for pid, s, total, wm, *sums in self.q(c + " " + _mix_sql("(lmonth % 12) // 3")):
        P[pid]["seasons"][s] = (_mix(wm, sums), total, wm)
    for pid, y, m, total, wm, *sums in self.q(c + " " + _mix_sql("lyear, lmonth").replace("GROUP BY ALL",
                                                                                            "GROUP BY ALL ORDER BY 2, 3")):
        if wm >= 10:
            P[pid]["months"].append({"month": f"{y:04d}-{m:02d}", "mix": _mix(wm, sums), "with_mood": wm})
    for pid, analysed, inst, heard in self.q(c + """ SELECT pid, count(*) FILTER (WHERE analysed),
            count(*) FILTER (WHERE inst), coalesce(sum(nw) FILTER (WHERE NOT inst), 0) FROM c GROUP BY pid"""):
        P[pid].update(analysed=analysed, inst=inst, heard=int(heard))
    for pid, lang, n in self.q(c + " SELECT pid, lang, count(*) FROM c WHERE analysed AND NOT inst "
                                   "GROUP BY ALL ORDER BY pid, count(*) DESC, min(i)"):
        P[pid]["langs"].append({"lang": lang, "plays": n})
    per_tid = c + """, t AS (SELECT pid, tid, count(*) AS n, min(i) AS f, any_value(nw) AS nw, any_value(uniq) AS uniq,
                                    any_value(top) AS top, any_value(share) AS share
                             FROM c WHERE analysed AND NOT inst GROUP BY ALL)"""
    for pid, vocab in self.q(per_tid + " SELECT t.pid, count(DISTINCT w.word) FROM t JOIN rt.twords w USING (tid) GROUP BY t.pid"):
        P[pid]["vocab"] = vocab
    for pid, w, n in self.q(per_tid + """ , ws AS (SELECT t.pid, w.word, sum(least(w.c, 3) * t.n) AS n, min(t.f) AS f
                                                  FROM t JOIN rt.twords w USING (tid) GROUP BY ALL)
            SELECT pid, word, n FROM ws QUALIFY row_number() OVER (PARTITION BY pid ORDER BY n DESC, f, word) <= 60
            ORDER BY pid, n DESC, f, word"""):
        P[pid]["words"].append({"word": w, "n": int(n)})
    for pid, top, tid, n, share in self.q(per_tid + """ SELECT pid, top, tid, n, share FROM t WHERE top IS NOT NULL
            QUALIFY row_number() OVER (PARTITION BY pid, top ORDER BY n DESC, share DESC, tid DESC) <= 12
            ORDER BY pid, top, n DESC, share DESC, tid DESC"""):
        P[pid]["top"][top].append(self._song(tid, plays=n, share=share))
    for pid, tid, nw in self.q(per_tid + """ SELECT pid, tid, nw FROM t WHERE nw >= 80
            QUALIFY row_number() OVER (PARTITION BY pid ORDER BY nw DESC, tid DESC) <= 5 ORDER BY pid, nw DESC, tid DESC"""):
        P[pid]["wordy"].append(self._song(tid, words=nw))
    for pid, tid, nw, uniq in self.q(per_tid + """ SELECT pid, tid, nw, uniq FROM t WHERE nw >= 80
            QUALIFY row_number() OVER (PARTITION BY pid ORDER BY uniq / nw, f) <= 5 ORDER BY pid, uniq / nw, f"""):
        P[pid]["rep"].append(self._song(tid, words=nw, unique=uniq))
    people = []
    for pid in sel:
        p = P[pid]
        parts = []
        for b, (part_id, name, emoji) in enumerate(DAYPARTS):
            mx, tot, wm = p["parts"].get(b, ({}, 0, 0))
            parts.append({"id": part_id, "name": name, "emoji": emoji, "mix": mx, "plays": tot, "with_mood": wm})
        seasons = []
        for s, (sid, name, emoji) in enumerate(self.SEASONS):
            mx, tot, wm = p["seasons"].get(s, ({}, 0, 0))
            seasons.append({"id": sid, "name": name, "emoji": emoji, "mix": mx, "plays": tot, "with_mood": wm})
        people.append({
            "pid": pid, "plays": p["plays"], "with_mood": p["with_mood"], "analysed": p["analysed"], "mix": p["mix"],
            "top": dict(p["top"]), "parts": parts, "seasons": seasons, "months": p["months"],
            "words": p["words"], "heard": p["heard"], "vocab": p["vocab"], "instrumental": p["inst"],
            "langs": p["langs"], "wordiest": p["wordy"], "repetitive": p["rep"],
        })
    return {"moods": [{"id": m, "name": n, "emoji": e} for m, n, e in MOODS], "people": people,
            "progress": store.progress()}


Library._lyrics_stats = _lyrics_stats


# ----------------------------------------------------------------- wrapped --
# The year in review: one calendar year (or 5 or 10 of them) of one or more people, told as a story.
#
# Top songs and artists are ranked like a Formula 1 season, not by raw plays. Every week is a race:
# the songs are ranked by their plays that week, and the top 10 get 25, 18, 15, 12, 10, 8, 6, 4, 2, 1
# points (songs tied on plays share the points of the places they tie for). The points are multiplied
# by how big the race was: log2(1 + contested plays), where contested plays are that week's plays
# minus the leader's lead over the runner-up. A song played 200 times in one week and never again
# wins one race, and since its lead doesn't make the race any bigger, not even a big one. Two songs
# fighting it out make the biggest races. The season's champion is the song with the most points;
# total plays, then the earliest play, break ties. Artists race the same way, by the plays of all
# their songs.

F1_POINTS = (25, 18, 15, 12, 10, 8, 6, 4, 2, 1)
# the year in review can also rank by plain listening time or plain play count (columns of _standings' s)
RANKINGS = {"points": "score DESC, plays DESC, f", "minutes": "ms DESC, plays DESC, f", "plays": "plays DESC, ms DESC, f"}
REMINISCENCE_AGE = 17          # people love the music of their late teens most: the "reminiscence bump"


def _f1_sql(c_sql, key):
    """SQL (a WITH list ending in `pts`) scoring every week as a race between the values of `key`:
    pts(lyear, w, k, n, ms, f, rk, tie, p, wgt) = plays, listening, first play, rank, how many share it,
    points and the week's weight. Weeks are cut at the year boundary, so every race is inside one year."""
    return f"""WITH c AS ({c_sql}),
        wk AS (SELECT lyear, date_trunc('week', ldate) AS w, {key} AS k, count(*) AS n, sum(ms) AS ms, min(i) AS f
               FROM c WHERE {key} IS NOT NULL GROUP BY ALL),
        r AS (SELECT *, rank() OVER (PARTITION BY lyear, w ORDER BY n DESC) AS rk,
                     count(*) OVER (PARTITION BY lyear, w, n) AS tie FROM wk),
        wt AS (SELECT lyear, w, sum(n) - max(n) + coalesce(max(n) FILTER (WHERE rk > 1 OR tie > 1), 0) AS contested
               FROM r GROUP BY ALL),
        pts AS (SELECT r.*, coalesce(list_sum(list_slice({list(F1_POINTS)}, rk, rk + tie - 1)), 0) / tie AS p,
                       log2(1 + contested) AS wgt
                FROM r JOIN wt USING (lyear, w))"""


def _standings(self, c_sql, key, limit=10, by_year=False, rank="points"):
    """The season's standings: [(k, score, plays, ms, wins, podiums, top10 weeks, weeks played)],
    best first (by points, or by listening time or plays: see RANKINGS), for the whole period or
    ({year: [...]} with by_year) per year."""
    grp = "lyear, k" if by_year else "k"
    order = RANKINGS[rank]
    rows = self.q(_f1_sql(c_sql, key) + f"""
        , s AS (SELECT {grp}, sum(p * wgt) AS score, sum(n) AS plays, sum(ms) AS ms,
                       count(*) FILTER (WHERE rk = 1) AS wins, count(*) FILTER (WHERE rk <= 3) AS podiums,
                       count(*) FILTER (WHERE rk <= 10) AS top10, count(*) AS weeks, min(f) AS f
                FROM pts GROUP BY {grp})
        SELECT {grp}, score, plays, ms, wins, podiums, top10, weeks FROM s
        QUALIFY row_number() OVER ({'PARTITION BY lyear ' if by_year else ''}ORDER BY {order}) <= {int(limit)}
        ORDER BY {'lyear, ' if by_year else ''}{order}""")
    if not by_year:
        return [(k, float(sc), int(n), int(ms), w, pod, t10, wk) for k, sc, n, ms, w, pod, t10, wk in rows]
    out = defaultdict(list)
    for y, k, sc, n, ms, w, pod, t10, wk in rows:
        out[y].append((k, float(sc), int(n), int(ms), w, pod, t10, wk))
    return out


def _listening_age(self, c_sql, end_year):
    """How old you listen, by the reminiscence bump: the 5 release years you listened to most (by time)
    are centred on `peak`; people love the music of their late teens most, so you listen like someone
    who was 17 in `peak`. Plus the most played song from those years. None without enough known release years."""
    rows = self.q(f"""WITH c AS ({c_sql})
        SELECT f.year, sum(c.ms) FROM c JOIN rt.tinfo f USING (tid)
        WHERE f.year > 1900 AND f.year <= c.lyear + 1 GROUP BY ALL""")
    by_year = {int(y): int(ms) for y, ms in rows}
    known = sum(by_year.values())
    if known < 3_600_000:                                # under an hour of songs with a known year
        return None
    peak = max(by_year, key=lambda y: (sum(by_year.get(y + d, 0) for d in range(-2, 3)), y))
    window = sum(by_year.get(peak + d, 0) for d in range(-2, 3))
    avg = sum(y * ms for y, ms in by_year.items()) / known
    hit = self.q(f"""WITH c AS ({c_sql}) SELECT c.tid FROM c JOIN rt.tinfo f USING (tid)
                     WHERE f.year BETWEEN {peak - 2} AND {peak + 2} GROUP BY c.tid ORDER BY count(*) DESC, min(c.i) LIMIT 1""")
    return {"age": max(end_year - peak + REMINISCENCE_AGE, 5), "peak": peak, "from": peak - 2, "to": peak + 2,
            "window_share": window / known, "avg_year": round(avg), "known_ms": known,
            "song": self._song(hit[0][0]) if hit else None}


def _wrapped(self, end_year, span, sel, minplay_ms, meta, meta_version, moods, mood_version, rank="points"):
    """Everything the year in review shows, for the calendar years end_year - span + 1 .. end_year, with the
    top songs and artists ranked by `rank` (see RANKINGS)."""
    self.sync_info(meta)
    moods.sync()
    y0, y1 = end_year - span + 1, end_year
    art = self.levels["artist"]

    def counted(a, b):
        return (f"SELECT i, pid, tid, art, ms, ts, ldate, lday, lyear, lmonth, hour FROM rt.act "
                f"WHERE pid IN {self.ids(sel)} AND ts <> 0 AND ms >= {int(minplay_ms)} AND lyear BETWEEN {a} AND {b}")
    c = counted(y0, y1)

    tot = self.q(f"""WITH c AS ({c}) SELECT count(*), coalesce(sum(ms), 0), count(DISTINCT tid), count(DISTINCT art),
                     count(DISTINCT lday), min(ldate), max(ldate) FROM c""")[0]
    plays, ms, n_songs, n_artists, n_days, first_day, last_day = tot
    if not plays:
        return {"year": end_year, "span": span, "from": y0, "to": y1, "empty": True}

    def receipt(row, song=True):
        k, score, n, ms_, wins, podiums, top10, weeks = row
        rec = {"points": round(score), "plays": n, "minutes": round(ms_ / 60000), "wins": wins,
               "podiums": podiums, "top10": top10, "weeks": weeks}
        if song:
            return self._song(k, **rec)
        tid = self._artist_top(c, k)
        return {"title": art.title[k], "key": art.keys[k], "cover_key": self.keys[tid] if tid is not None else None,
                "top_song": self._song(tid) if tid is not None else None, **rec}

    song_rows = _standings(self, c, "tid", 100, rank=rank)            # the top 100
    songs = [receipt(r) for r in song_rows]
    artists = [receipt(r, False) for r in _standings(self, c, "art", rank=rank)]
    for a in artists:                                    # how much of the listening went to this artist
        a["share"] = a["minutes"] * 60000 / ms

    # what each way of ranking would have crowned (to show what the choice changes)
    s_all = _f1_sql(c, "tid") + """, s AS (SELECT k AS tid, sum(p * wgt) AS score, sum(n) AS plays, sum(ms) AS ms,
                                         min(f) AS f FROM pts GROUP BY k)"""
    kings = {}
    for how, tid, score, n, ms_ in self.q(s_all + " " + " UNION ALL ".join(
            f"(SELECT '{how}', tid, score, plays, ms FROM s ORDER BY {order} LIMIT 1)" for how, order in RANKINGS.items())):
        kings[how] = self._song(tid, points=round(float(score)), plays=int(n), minutes=round(ms_ / 60000))

    # the champion's season: its plays week by week, and where it finished each week
    journey = []
    if songs:
        tid0 = song_rows[0][0]
        for w, n, rk in self.q(_f1_sql(c, "tid") + f" SELECT w, n, rk FROM pts WHERE k = {int(tid0)} ORDER BY w"):
            journey.append({"week": w.date().isoformat() if hasattr(w, "date") else w.isoformat(), "plays": n,
                            "rank": rk})
        first = self.q(f"WITH c AS ({c}) SELECT min(ldate) FROM c WHERE tid = {int(tid0)}")[0][0]
        songs[0]["first_day"] = first.isoformat() if first else None

    # the first song of the period (Wrapped's "intro track") and the biggest day
    tid_first, day_first = self.q(f"WITH c AS ({c}) SELECT tid, ldate FROM c ORDER BY i LIMIT 1")[0]
    big = self.q(f"""WITH c AS ({c}), d AS (SELECT ldate, sum(ms) AS ms, count(*) AS n FROM c GROUP BY ldate
                     ORDER BY ms DESC, ldate LIMIT 1)
                     SELECT d.ldate, d.ms, d.n, (SELECT tid FROM c WHERE c.ldate = d.ldate GROUP BY tid
                                                 ORDER BY count(*) DESC, min(i) LIMIT 1) FROM d""")[0]

    # artists heard for the first time (by these people) in the period, best first
    fresh = (f"art IN (SELECT art FROM rt.act WHERE pid IN {self.ids(sel)} AND ts <> 0 AND ms >= {int(minplay_ms)} "
             f"GROUP BY art HAVING min(lyear) >= {y0})")
    new = self.q(f"WITH c AS ({c}) SELECT count(DISTINCT art) FROM c WHERE {fresh}")[0][0]
    new_top = None
    for a in _standings(self, f"{c} AND {fresh}", "art", 1, rank=rank):
        new_top = receipt(a, False)

    # genres, by listening time, of the songs whose genre is known
    g_rows = self.q(f"""WITH c AS ({c}) SELECT f.genre, sum(c.ms) FROM c JOIN rt.tinfo f USING (tid)
                        WHERE f.genre <> '' GROUP BY ALL ORDER BY 2 DESC, min(c.i)""")
    g_known = sum(int(x) for _, x in g_rows) or 1
    genres = [{"genre": g, "share": int(x) / g_known, "minutes": round(int(x) / 60000)} for g, x in g_rows[:5]]
    for g in genres:
        g["song"] = None
        hit = self.q(f"""WITH c AS ({c}) SELECT c.tid FROM c JOIN rt.tinfo f USING (tid) WHERE f.genre = $g
                         GROUP BY c.tid ORDER BY count(*) DESC, min(c.i) LIMIT 1""", {"g": g["genre"]})
        if hit:
            g["song"] = self._song(hit[0][0])

    # listening age, now and the period before
    age = _listening_age(self, c, y1)
    prev_c = counted(y0 - span, y1 - span)
    prev_ms = self.q(f"WITH c AS ({prev_c}) SELECT coalesce(sum(ms), 0) FROM c")[0][0]
    prev_age = _listening_age(self, prev_c, y1 - span) if prev_ms else None

    # the top song of each recent release year in this period, by the chosen ranking
    ry0, ry1 = y1 - 9, y1
    rel = []
    for yr, tid, score, n, ms_ in self.q(s_all + f""" SELECT f.year, s.tid, s.score, s.plays, s.ms FROM s
            JOIN rt.tinfo f USING (tid) WHERE f.year BETWEEN {ry0} AND {ry1} AND s.plays >= 2
            QUALIFY row_number() OVER (PARTITION BY f.year ORDER BY {RANKINGS[rank]}) = 1
            ORDER BY f.year DESC"""):
        rel.append({"year": yr, "song": self._song(tid, points=round(float(score)), plays=int(n),
                                                   minutes=round(ms_ / 60000))})

    # moods from the lyrics: the mix, the songs that sound most like the top moods, and the mood of each month
    lyr = f"""WITH c AS (SELECT a.i, a.pid, a.tid, a.lyear, a.lmonth, coalesce(l.has, FALSE) AS has, l.top, l.share,
                                {", ".join(f"l.m_{m}" for m in MOOD_IDS)}
                         FROM ({c}) a LEFT JOIN rt.tlyr l USING (tid))"""
    sums = ", ".join(f"coalesce(sum(m_{m}) FILTER (WHERE has), 0)" for m in MOOD_IDS)
    _, wm, *s = self.q(lyr + f" SELECT count(*), count(*) FILTER (WHERE has), {sums} FROM c")[0]
    mix = _mix(wm, s)
    mood = {"mix": mix, "coverage": wm / plays, "moods": [{"id": m, "name": n, "emoji": e} for m, n, e in MOODS],
            "months": [], "songs": {}}
    if mix:
        for m in sorted(mix, key=lambda m: -mix[m])[:3]:
            hit = self.q(lyr + f""" SELECT tid, count(*) AS n, any_value(share) FROM c WHERE top = '{m}'
                                    GROUP BY tid ORDER BY n DESC, min(i) LIMIT 1""")
            if hit:
                mood["songs"][m] = self._song(hit[0][0], plays=hit[0][1])
        for y, mo, n, wmm, *ss in self.q(lyr + f""" SELECT lyear, lmonth, count(*), count(*) FILTER (WHERE has), {sums}
                                                 FROM c GROUP BY ALL ORDER BY 1, 2"""):
            mm = _mix(wmm, ss)
            if wmm >= 10:                            # the month's mood: the one most above the period's usual
                top = max(mm, key=lambda m: (mm[m] / mix[m] if mix[m] else 0, m))
                mood["months"].append({"month": f"{y:04d}-{mo:02d}", "mood": top, "mix": mm})

    out = {
        "year": end_year, "span": span, "from": y0, "to": y1, "empty": False,
        "minutes": round(ms / 60000), "plays": plays, "songs_n": n_songs, "artists_n": n_artists, "days": n_days,
        "first_day": first_day.isoformat(), "last_day": last_day.isoformat(),
        "prev": {"minutes": round(prev_ms / 60000), "age": prev_age["age"] if prev_age else None,
                 "from": y0 - span, "to": y1 - span},
        "rank": rank, "songs": songs, "artists": artists, "kings": kings, "journey": journey,
        "intro": self._song(tid_first, day=day_first.isoformat()),
        "big_day": {"day": big[0].isoformat(), "minutes": round(big[1] / 60000), "plays": big[2],
                    "song": self._song(big[3]) if big[3] is not None else None},
        "new_artists": new, "new_top": new_top,
        "genres": genres, "genres_n": len(g_rows), "genre_coverage": g_known / ms if g_rows else 0,
        "age": age, "release_years": rel, "mood": mood,
        "formula": {"points": list(F1_POINTS), "bump": REMINISCENCE_AGE},
    }

    if span > 1:                                         # the time machine: each year's champions
        ys = _standings(self, c, "tid", 1, by_year=True, rank=rank)
        ya = _standings(self, c, "art", 1, by_year=True, rank=rank)
        mins = dict(self.q(f"WITH c AS ({c}) SELECT lyear, round(sum(ms) / 60000) FROM c GROUP BY lyear"))
        gy = {y: g for y, g in self.q(f"""WITH c AS ({c}) SELECT c.lyear, f.genre FROM c JOIN rt.tinfo f USING (tid)
                    WHERE f.genre <> '' GROUP BY c.lyear, f.genre
                    QUALIFY row_number() OVER (PARTITION BY c.lyear ORDER BY sum(c.ms) DESC, min(c.i)) = 1""")}
        out["years"] = [{"year": y, "minutes": int(mins.get(y, 0)), "genre": gy.get(y),
                         "song": receipt(ys[y][0]) if ys.get(y) else None,
                         "artist": receipt(ya[y][0], False) if ya.get(y) else None}
                        for y in range(y0, y1 + 1) if mins.get(y)]
    return out


def _artist_top(self, c_sql, g):
    """The artist's most played song in the counted plays c_sql (or None)."""
    hit = self.q(f"WITH c AS ({c_sql}) SELECT tid FROM c WHERE art = {int(g)} GROUP BY tid ORDER BY count(*) DESC, "
                 f"min(i) LIMIT 1")
    return hit[0][0] if hit else None


Library._wrapped = _wrapped
Library._artist_top = _artist_top


# ------------------------------------------------------------------ versus --
# Two people, one artist: who's the bigger fan? A few rounds (plays, hours, songs, fan since,
# streak, biggest day, loyalty, lately), who owns which song, and both timelines.

def versus_suggestions(lib, a, b, lo_ts, hi_ts, limit=10):
    """Artists both people play, closest fights first (weighted by how much they're played)."""
    art = lib.levels["artist"]
    out = []
    for g, na, nb in lib.q(f"""SELECT art, count(*) FILTER (WHERE pid = {int(a)}), count(*) FILTER (WHERE pid = {int(b)})
                               FROM rt.allp WHERE pid IN ({int(a)}, {int(b)}) AND ms >= 30000 AND ts <> 0
                               AND {lib.frame(lo_ts, hi_ts)}
                               GROUP BY art ORDER BY min(i) FILTER (WHERE pid = {int(a)}) NULLS LAST"""):
        if min(na, nb) >= 10:
            close = 1 - abs(na - nb) / (na + nb)
            out.append((close * math.log1p(na + nb), {"artist": art.title[g], "a": na, "b": nb}))
    out.sort(key=lambda x: -x[0])
    return [x for _, x in out[:limit]]


def _data_span(lib, pid):
    first, last = lib.q(f"SELECT min(ts), max(ts) FROM rt.allp WHERE pid = {int(pid)} AND ts <> 0")[0]
    return (first, last) if first else (0.0, 0.0)


def versus(lib, artist, a, b, lo_ts, hi_ts, overlap=False):
    n = artist[2:] if artist.startswith("a:") else norm_artist(artist, True)
    if n not in lib.credit_title:
        return None
    span = {pid: _data_span(lib, pid) for pid in (a, b)}
    both = (max(span[a][0], span[b][0]), min(span[a][1], span[b][1]) + 1)
    if overlap and both[0] < both[1]:                # only the time both histories cover
        lo_ts = both[0] if lo_ts is None else max(lo_ts, both[0])
        hi_ts = both[1] if hi_ts is None else min(hi_ts, both[1])
    tids = [t for t, c in enumerate(lib.credits) if n in c]
    art = lib.levels["artist"]
    gid_of = {k: i for i, k in enumerate(art.keys)}
    main_gid = gid_of.get("a:" + n, -1)
    side = {pid: {"plays": 0, "ms": 0, "first": 0.0, "last": 0.0, "songs": Counter(), "days": Counter(),
                  "months": Counter(), "all_ms": 0, "by_artist": Counter(), "data_first": span[pid][0],
                  "data_last": span[pid][1], "night": 0}
            for pid in (a, b)}
    base = (f"SELECT * FROM rt.allp WHERE pid IN ({int(a)}, {int(b)}) AND ts <> 0 AND ms >= 30000 "
            f"AND {lib.frame(lo_ts, hi_ts)}")
    for pid, g, ms in lib.q(f"WITH c AS ({base}) SELECT pid, art, sum(ms) FROM c GROUP BY ALL ORDER BY min(i)"):
        side[pid]["by_artist"][g] = int(ms)
        side[pid]["all_ms"] += int(ms)
    for t, tid, pid, ms, ldate, hour in lib.q(f"WITH c AS ({base}) SELECT ts, tid, pid, ms, ldate, hour FROM c "
                                              f"WHERE tid IN {lib.ids(tids)} ORDER BY i"):
        s = side[pid]
        s["plays"] += 1
        s["ms"] += ms
        s["first"] = s["first"] or t
        s["last"] = t
        s["songs"][tid] += 1
        s["days"][ldate.toordinal()] += 1
        s["months"][ldate.strftime("%Y-%m")] += 1
        if hour is not None and hour < 4:
            s["night"] += 1

    # "lately" is the 90 days before both histories end (or the end of the time frame)
    ref = min(side[a]["data_last"], side[b]["data_last"])
    if hi_ts is not None:
        ref = min(ref, hi_ts)
    lately = {pid: 0 for pid in (a, b)}
    for pid, k in lib.q(f"""SELECT pid, count(*) FROM rt.allp WHERE pid IN ({int(a)}, {int(b)}) AND tid IN {lib.ids(tids)}
                            AND ms >= 30000 AND ts > {float(ref - 90 * DAY)!r}::DOUBLE AND ts <= {float(ref)!r}::DOUBLE
                            GROUP BY pid"""):
        lately[pid] = k

    def streak(days):
        best, cur, prev = 0, 0, None
        for d in sorted(days):
            cur = cur + 1 if prev is not None and d == prev + 1 else 1
            best, prev = max(best, cur), d
        return best

    def rank(s):
        mine = s["by_artist"].get(main_gid, 0)
        return 1 + sum(1 for g, v in s["by_artist"].items() if v > mine and g >= 0) if mine else None

    rounds = []

    def rnd(rid, label, va, vb, fa=None, fb=None, lower=False, counts=True, note=""):
        if va == vb or (not va and not vb):
            win = None
        else:
            win = (a if va < vb else b) if lower else (a if va > vb else b)
        rounds.append({"id": rid, "label": label, "a": va, "b": vb, "fa": fa, "fb": fb, "winner": win,
                       "counts": counts, "note": note})

    A, B = side[a], side[b]
    rnd("plays", "🎧 Plays", A["plays"], B["plays"])
    rnd("hours", "⏱️ Time listened", A["ms"], B["ms"])
    rnd("songs", "📚 Songs explored", len(A["songs"]), len(B["songs"]))
    # fan since: earlier wins, unless it's only because the other person's history starts later
    if A["first"] and B["first"]:
        early, late = (a, b) if A["first"] <= B["first"] else (b, a)
        unfair = side[early]["first"] < side[late]["data_first"] - 30 * DAY
        close = abs(A["first"] - B["first"]) < 14 * DAY
        rnd("since", "🕰️ Fan since", A["first"], B["first"], iso_day(A["first"]), iso_day(B["first"]), lower=True,
            counts=not unfair and not close,
            note=f"{lib.people[late]}’s history only starts {iso_day(side[late]['data_first'])}" if unfair
            else "within two weeks of each other" if close else "")
    else:
        rnd("since", "🕰️ Fan since", 1 if A["first"] else 0, 1 if B["first"] else 0,
            iso_day(A["first"]) if A["first"] else None, iso_day(B["first"]) if B["first"] else None)
    rnd("streak", "🔥 Longest streak", streak(A["days"]), streak(B["days"]))
    da, db = A["days"].most_common(1), B["days"].most_common(1)
    rnd("day", "📅 Biggest day", da[0][1] if da else 0, db[0][1] if db else 0,
        datetime.fromordinal(da[0][0]).date().isoformat() if da else None,
        datetime.fromordinal(db[0][0]).date().isoformat() if db else None)
    la = A["ms"] / A["all_ms"] if A["all_ms"] else 0.0
    lb = B["ms"] / B["all_ms"] if B["all_ms"] else 0.0
    rnd("loyal", "💘 Share of all listening", round(la, 4), round(lb, 4), rank(A), rank(B))
    rnd("lately", "📈 Lately", lately[a], lately[b], note=f"the 90 days before {iso_day(ref - 1)}")
    rnd("night", "🌙 After midnight", A["night"], B["night"], counts=False, note="12–4 am, just for fun")

    score = {a: sum(1 for r in rounds if r["counts"] and r["winner"] == a),
             b: sum(1 for r in rounds if r["counts"] and r["winner"] == b)}

    # who owns which song
    owned, only_a, only_b = [], [], []
    for tid in set(A["songs"]) | set(B["songs"]):
        va, vb = A["songs"][tid], B["songs"][tid]
        item = lib._song(tid, plays=[va, vb])
        if va and vb:
            owned.append((va + vb, item))
        elif va >= 3:
            only_a.append((va, item))
        elif vb >= 3:
            only_b.append((vb, item))
    for xs in (owned, only_a, only_b):
        xs.sort(key=lambda x: -x[0])
    fav = lambda s: lib._song(s["songs"].most_common(1)[0][0], plays=s["songs"].most_common(1)[0][1]) if s["songs"] else None

    months = sorted(set(A["months"]) | set(B["months"]))
    if months:                                         # fill the gaps so the timeline is to scale
        y, m = map(int, months[0].split("-"))
        end, months = months[-1], []
        while True:
            k = f"{y:04d}-{m:02d}"
            months.append(k)
            if k >= end:
                break
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    uneven = abs(span[a][0] - span[b][0]) > 90 * DAY or abs(span[a][1] - span[b][1]) > 90 * DAY
    return {"artist": lib.credit_title[n], "key": "a:" + n, "a": a, "b": b, "rounds": rounds, "score": score,
            "overlap": overlap, "uneven": uneven, "both_from": iso_day(both[0]), "both_to": iso_day(both[1] - 1),
            "fav": {"a": fav(A), "b": fav(B)},
            "owned": [x for _, x in owned[:40]], "only_a": [x for _, x in only_a[:30]], "only_b": [x for _, x in only_b[:30]],
            "shared_songs": len(owned),
            "timeline": [{"month": k, "a": A["months"][k], "b": B["months"][k]} for k in months]}


# ------------------------------------------------------------ lyrics arena --
# A draft for "Guess the lyrics", played like a roguelike arena run (rules: docs/lyrics-arena.md).
# The drafter is offered themed packs of 3-5 songs and keeps one per pick, building a deck the
# guesser has to recognise from lyric lines. This part finds the songs: English lyrics only (the
# language would give the band away), never instrumentals, spread over the whole history instead
# of the last few months, each with a difficulty tier for the guesser, a rarity and a story.
# The draft itself (packs, refreshes, power-ups, scoring) runs in the page: web/arena.js.

ARENA_TIERS = ("easy", "medium", "hard", "impossible")
ARENA_TIER_MIN = (6.5, 5.0, 3.5, 2.0)                  # guesser familiarity needed for easy / medium / hard / impossible
ARENA_MIN_PLAYS = 3                                    # it's a game for two: both of you have played every song this often
ARENA_RARITIES = ("common", "rare", "epic", "legendary")
ARENA_INSTRUMENTAL_GENRES = {"Soundtrack", "Video Game", "Instrumental", "New Age", "Original Score",
                             "Classical", "Ambient", "Score"}
YEAR_S = 365.25 * DAY

_EN_WORDS = set("""the and you i to a me my it is in of that your on we be for this all so what with no don't not are
    i'm it's can just like know when love oh now there they she he was but if never will get got one down
    up out time feel way see make go do say let come back want need cause wanna gonna into from yeah
    an at as by or am im ive i've i'll i'd you're you've you'll we're they're there's that's what's ain't
    us our them their his her him who how why where here then than been have has had were would could
    should may might must shall over under again only more some any every each other another such
    life world night day eyes heart mind soul away still take give tell think thought said told keep
    hold fall falling burn fire light dark dead die alive kill blood pain inside alone home baby girl boy
    man men god hell heaven end start try cry run fight lie lies truth free fear hate stay leave gone
    nothing everything something anything nobody everybody someone anyone always forever tonight
    little big new old good bad right wrong left last first long""".split())
_FILLERS = {"na", "la", "da", "ba", "sha", "doo", "dum", "oh", "ooh", "ah", "uh", "hey", "yo", "woah", "whoa"}
_OTHER_WORDS = {l: set(w.split()) - _EN_WORDS - _FILLERS for l, w in {
    "de": "ich und die der du nicht das ist ein mich mir es zu sie wir dich dir den auf mit sein eine einen dem des "
          "auch noch nur wie wo wenn dann denn doch hab habe hat bin bist sind war kann mein dein kein immer nie "
          "alles ja nein was",
    "fi": "ja on ei se en että mä sä mun sun kun niin vaan mitä mutta kuin jos nyt minä sinä hän me te he olen "
          "olet oli ole tää tämä tuo sen sitä mua sua mulle sulle kaikki vain vielä jo siis myös",
    "sv": "och att det är jag du som en på med inte har för av till den mig dig vi så men om ska kan vill när här "
          "där mitt ditt aldrig alltid",
    "no": "og jeg er det du ikke en på som til med har for meg deg vi så men skal kan vil når her der aldri",
    "nl": "de het een en ik je niet dat is van op te zijn mijn wat we maar met voor als ze hij nog naar",
    "pl": "i nie się to w na jest że mnie ja ty jak co tak mi już do czy by ale jestem jesteś będzie może mam "
          "masz tylko tu tam gdzie kiedy bo",
    "ro": "și nu în că eu tu mă ce pe la cu o un de să e te mai sunt ești am ai fost vreau",
    "es": "y que de no el la en me te lo mi tu es un una por con se yo para como pero más todo",
    "fr": "je et le la les tu de que pas un une est dans mon ne me te pour qui sur ce il elle nous vous",
    "it": "e che di non il la un una per mi ti si sono io tu con ma come più del della",
    "pt": "e que de não o a um uma eu você me te se para com mas por meu minha",
    "cs": "a je se na to že v jsem ty já jak už do co by mi tak ale jsi",
    "hu": "és a az hogy nem egy is de én te meg már ha mint van csak",
    "hr": "i je se u na da ne što sam si me te kao ali ja ti mi bi su ću će nije sve kad",
}.items()}
_ACCENTED = set("äöüßåøæłąęśźżćńóșțăâîéèêàçñõãíúýěščřžůőűœđ")
_NONLATIN = re.compile(r"[Ѐ-ӿ぀-ヿ一-鿿가-힯֐-ۿ]")
_INSTRUMENTAL_TEXT = re.compile(r"^\s*(\[?\s*instrumental\s*\]?\.?|this track is instrumental\.)\s*$", re.I)
_PLACEHOLDER_TEXT = re.compile(r"^\s*artist:.*\n\s*album:.*\n\s*title:.*$", re.I | re.S)
_VERSION_WORDS = r"remaster(?:ed)?|live|version|edit|re-?mix|rmx|mix|mono|stereo|acoustic|demo|session"
_TITLE_EXTRAS = (re.compile(rf"\s+-\s+[^-]*\b(?:{_VERSION_WORDS})\b.*$", re.I),
                 re.compile(rf"\s*[\(\[][^\)\]]*\b(?:{_VERSION_WORDS}|feat\.?|ft\.?|featuring)(?![\w])[^\)\]]*[\)\]]", re.I))


def arena_title(title):
    """A title the way you'd say it in the game: no "- 2012 Remaster", "(feat. …)" or "- Live at …"."""
    s = title
    for rx in _TITLE_EXTRAS:
        s = rx.sub("", s)
    return s.strip() or title


_WORD_RX = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?")
_ACCENTED_RX = re.compile("[" + "".join(sorted(_ACCENTED)) + "]")
_WORD_LANGS = {}                                       # word -> the languages whose common words include it
for _lang, _words in _OTHER_WORDS.items():
    for _w in _words:
        _WORD_LANGS.setdefault(_w, []).append(_lang)


def lyrics_language(text):
    """What a song's lyrics are, for the lyrics game: "en", another language code ("de", "fi", "pl"…),
    "mixed" (English with a lot of another language), "instrumental", or None (no usable lyrics:
    nothing found, a placeholder, or under 25 words)."""
    if not text:
        return None
    text = text.replace("\r", "")
    if _INSTRUMENTAL_TEXT.match(text):
        return "instrumental"
    if _PLACEHOLDER_TEXT.match(text):
        return None
    lines = [l for l in text.split("\n") if l.strip()]
    if lines and sum(" / " in l for l in lines) / len(lines) >= 0.4:
        text = "\n".join(l.split(" / ", 1)[0] for l in lines)   # "original / translation": judge the original
    low = text.lower().replace("’", "'")
    words = _WORD_RX.findall(low)
    if len(words) < 25:
        return None
    letters = (sum(map(len, words)) - sum("'" in w for w in words)) or 1   # letters, without the apostrophes
    if len(_NONLATIN.findall(low)) / letters > 0.1:
        return "other"
    n = len(words)
    en, hits = 0, dict.fromkeys(_OTHER_WORDS, 0)
    for w, c in Counter(words).items():
        if w in _EN_WORDS:
            en += c
        for lang in _WORD_LANGS.get(w, ()):
            hits[lang] += c
    en /= n
    best = max(hits, key=hits.get)
    other = hits[best] / n
    accented = len(_ACCENTED_RX.findall(low)) / letters
    if en >= 0.4 and other < 0.08:                     # clearly English (a name with an umlaut doesn't matter)
        return "en"
    if en >= 0.15 and other < en / 3 and accented < 0.015:
        return "en"
    if en >= 0.15:
        return "mixed"
    return best if other >= 0.04 or accented >= 0.015 else "other"


def _ym(ts):
    return datetime.fromtimestamp(ts).strftime("%b %Y") if ts else None


class ArenaStore:
    """The lyrics arena's songs: language checks of the cached lyrics, the list of songs and artists
    marked as not working for the game (arena_blocklist.json), and the song pool per drafter/guesser."""

    def __init__(self, lib, lyrics, meta, moods, path):
        self.lib, self.lyrics, self.meta, self.moods, self.path = lib, lyrics, meta, moods, path
        self.lock = threading.Lock()
        self.busy = threading.Lock()                   # one history pass at a time (the others wait and reuse it)
        self.lang = {}                                 # track id -> (lyrics text identity, language)
        self.songs, self.artists = set(), set()        # blocked track keys / normalized artist names
        self.version = 0
        self.pools = OrderedDict()
        self.histories = {}                            # (person, person) -> arena_history()
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    d = json.load(fh)
                self.songs, self.artists = set(d.get("songs", [])), set(d.get("artists", []))
            except (OSError, ValueError) as e:
                print(f"  ! couldn't read {path}: {e}", file=sys.stderr)

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"songs": sorted(self.songs), "artists": sorted(self.artists)}, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def block(self, song=None, artist=None, undo=False):
        with self.lock:
            target = self.songs if song else self.artists
            value = song or norm_artist(artist, True)
            (target.discard if undo else target.add)(value)
            self._save()
            self.version += 1
            self.pools.clear()

    def blocklist(self):
        lib = self.lib
        names = {k: lib.display[lib.key_to_id[tuple(k.split("\t", 1))]] for k in self.songs
                 if tuple(k.split("\t", 1)) in lib.key_to_id}
        return {"songs": [{"key": k, "title": names[k][1], "sub": names[k][0]} for k in sorted(self.songs) if k in names],
                "artists": [{"key": a, "title": lib.credit_title.get(a, a)} for a in sorted(self.artists)]}

    def language(self, tid):
        """The language of a song's cached lyrics, or "unknown" when they haven't been fetched yet."""
        hit, text = self.lyrics.song(self.lib, tid)
        if not hit:
            return "unknown"
        old = self.lang.get(tid)
        if old and old[0] is text:
            return old[1]
        lang = lyrics_language(text)
        self.lang[tid] = (text, lang)
        return lang

    def history(self, a, b):
        """The two people's plays, boiled down (arena_history). It only depends on the listening
        histories, so it's worked out once per pair and shared by both directions of a duel."""
        key = (min(a, b), max(a, b))
        if key not in self.histories:
            with self.busy:
                if key not in self.histories:
                    self.histories[key] = arena_history(self.lib, *key)
        return self.histories[key]

    def pool(self, drafter, guesser, english_only=True):
        key = (drafter, guesser, english_only, self.version, len(self.lyrics.data), tuple(self.lib.hidden))
        with self.lock:
            if key in self.pools:
                self.pools.move_to_end(key)
                return self.pools[key]
        out = arena_pool(self, drafter, guesser, english_only)
        with self.lock:
            self.pools[key] = out
            while len(self.pools) > 4:
                self.pools.popitem(last=False)
        return out

    def warm_up(self, idle=None, lock=None):
        """Runs once in the background after the server starts: checks the language of every cached
        lyric and works out the first two people's pool, so the Arena opens without a wait. It waits
        until the page has loaded its stats (idle() is true), so it doesn't slow that down."""
        try:
            give_up = time.time() + 300
            while idle and not idle() and time.time() < give_up:
                time.sleep(1)
            t0 = time.time()
            for tid in range(len(self.lib.keys)):
                self.language(tid)
            if len(self.lib.people) >= 2:
                with lock.read() if lock else contextlib.nullcontext():   # like a request: not while data is rebuilt
                    self.pool(0, 1)                    # also reads every song's moods once
            if time.time() - t0 > 5:
                print(f"  Lyrics Arena ready ({time.time() - t0:.0f}s)")
        except Exception as e:                         # never let the warm-up take the server down
            print(f"  ! Lyrics Arena warm-up failed: {e}", file=sys.stderr)


def _arena_facts(lst, ymd):
    """One person's plays of one song [(time, local day, hour)] -> the facts the packs and stories use."""
    n = len(lst)
    years = Counter(ymd[x[1]][0] for x in lst)
    days = Counter(x[1] for x in lst)
    best_day, best_day_n = days.most_common(1)[0]
    j, win, win_at = 0, 0, (lst[0][0], lst[0][0])      # the densest 60 days
    for k in range(n):
        while lst[k][0] - lst[j][0] > 60 * DAY:
            j += 1
        if k - j + 1 > win:
            win, win_at = k - j + 1, (lst[j][0], lst[k][0])
    gap, gap_end = 0.0, 0
    for k in range(1, n):
        g = lst[k][0] - lst[k - 1][0]
        if g > gap:
            gap, gap_end = g, k
    months = Counter(ymd[x[1]][1] for x in lst)
    return {"n": n, "first": lst[0][0], "last": lst[-1][0], "years": years,
            "peak": years.most_common(1)[0][0], "day": best_day, "day_n": best_day_n,
            "win": win, "win_at": win_at, "gap": gap, "after_gap": n - gap_end if gap_end else 0,
            "night": sum(1 for x in lst if 0 <= x[2] < 4),
            "summer": sum(months[m] for m in (6, 7, 8)), "winter": sum(months[m] for m in (12, 1, 2))}


def arena_history(lib, a, b):
    """One SQL pass over the history for two people: per person and song the facts the packs and stories
    use (plays, first and last play, plays per year, the biggest day, the densest 60 days, the longest
    gap, night / summer / winter plays), the songs in the order each person first played them, when
    each history ends, and telepathy (both reached for a song within an hour, after neither had played
    it for a month). Plays under 30 s don't count. Hidden and blocked songs are left out later, per pool."""
    MIN_MS = 30_000
    win_s = 60 * DAY
    c = f"SELECT i, ts, tid, pid, lday, lyear, lmonth, hour FROM rt.allp WHERE pid IN ({int(a)}, {int(b)}) " \
        f"AND ts <> 0 AND ms >= {MIN_MS}"
    facts = {a: {}, b: {}}
    first_seen = {a: [], b: []}
    end = {a: 0.0, b: 0.0}
    years = defaultdict(Counter)
    for pid, tid, y, k in lib.q(f"WITH c AS ({c}) SELECT pid, tid, lyear, count(*) FROM c GROUP BY ALL ORDER BY pid, tid, lyear"):
        years[(pid, tid)][y] = k
    for (pid, tid, n, first, last, night, summer, winter, win, wstart, wend, day, day_n, gap, gap_k) in lib.q(f"""
            WITH c AS ({c}),
            w AS (SELECT *, (row_number() OVER t - 1) AS k, ts - lag(ts) OVER t AS gap,
                         count(*) OVER r AS win, min(ts) OVER r AS wstart
                  FROM c WINDOW t AS (PARTITION BY pid, tid ORDER BY i),
                                r AS (PARTITION BY pid, tid ORDER BY ts RANGE BETWEEN {win_s} PRECEDING AND CURRENT ROW)),
            base AS (SELECT pid, tid, count(*) AS n, min(ts) AS first, max(ts) AS last, min(i) AS f,
                            count(*) FILTER (WHERE hour >= 0 AND hour < 4) AS night,
                            count(*) FILTER (WHERE lmonth IN (6, 7, 8)) AS summer,
                            count(*) FILTER (WHERE lmonth IN (12, 1, 2)) AS winter
                     FROM c GROUP BY ALL),
            wn AS (SELECT pid, tid, win, wstart, ts AS wend FROM w
                   QUALIFY row_number() OVER (PARTITION BY pid, tid ORDER BY win DESC, k) = 1),
            dy AS (SELECT pid, tid, lday, count(*) AS dn FROM c GROUP BY pid, tid, lday
                   QUALIFY row_number() OVER (PARTITION BY pid, tid ORDER BY count(*) DESC, min(i)) = 1),
            gp AS (SELECT pid, tid, gap, k FROM w WHERE gap > 0
                   QUALIFY row_number() OVER (PARTITION BY pid, tid ORDER BY gap DESC, k) = 1)
            SELECT base.pid, base.tid, n, first, last, night, summer, winter, win, wstart, wend, dy.lday, dn, gp.gap, gp.k
            FROM base JOIN wn USING (pid, tid) JOIN dy USING (pid, tid) LEFT JOIN gp USING (pid, tid)
            ORDER BY base.f"""):
        yc = years[(pid, tid)]
        facts[pid][tid] = {"n": n, "first": first, "last": last, "years": yc,
                           "peak": yc.most_common(1)[0][0], "day": day, "day_n": day_n,
                           "win": win, "win_at": (wstart, wend), "gap": gap or 0.0,
                           "after_gap": n - gap_k if gap_k else 0,
                           "night": night, "summer": summer, "winter": winter}
        first_seen[pid].append(tid)
        end[pid] = max(end[pid], last)
    telepathy = {}
    if a != b:
        for i, t, tid, p, lday, lq in lib.q(lib._telepathy_sql(a, b, f"ts <> 0 AND ms >= {MIN_MS}", "rt.allp")
                                            + " ORDER BY i"):
            if tid not in telepathy:
                telepathy[tid] = (max(1, round((t - lq) / 60)), iso_day(t))
    return {"facts": facts, "end": end, "first_seen": first_seen, "telepathy": telepathy}


def arena_pool(store, D, G, english_only=True):
    """Every song that can go into a lyrics-arena deck drafted by person D for person G, with its
    difficulty tier, rarity, story and the themed packs ("categories") it belongs to. Both of you have
    played every song at least ARENA_MIN_PLAYS times: you play it together, the drafter presents it
    and sings along. Beyond that, everything is seen from the guesser's side: the tier, the rarity and
    the stories come from G's history, and the packs rank songs by G's plays."""
    lib, meta, moods = store.lib, store.meta, store.moods
    names = (lib.people[D], lib.people[G])
    h = store.history(D, G)
    hidden = {k[2:] for k in lib.hidden} | store.artists
    drop = {tid for tid, c in enumerate(lib.credits) if c & hidden} if hidden else set()
    drop |= {lib.key_to_id[tuple(k.split("\t", 1))] for k in store.songs if tuple(k.split("\t", 1)) in lib.key_to_id}
    FD, FG, end = h["facts"][D], h["facts"][G], h["end"]
    first_seen = {who: [t for t in h["first_seen"][who] if t not in drop] for who in (D, G)}
    telepathy = {t: v for t, v in h["telepathy"].items() if t not in drop}

    # ---- lyrics: language per song, and per artist for songs whose lyrics aren't fetched yet
    main_artist = [k.split("\t", 1)[0] for k in lib.keys]
    candidates = (set(FD) | set(FG)) - drop
    lang = {tid: store.language(tid) for tid in candidates}
    by_artist = defaultdict(Counter)
    for tid, l in lang.items():
        if l != "unknown":
            by_artist[main_artist[tid]][l or "none"] += 1

    def usable(tid):
        """'en' (checked), 'en?' (not fetched yet, but the artist sings in English), or None."""
        l = lang[tid]
        if l == "unknown":
            m = meta.get(tid) or {}
            c = by_artist.get(main_artist[tid], Counter())
            known = sum(c.values())
            if m.get("genre") in ARENA_INSTRUMENTAL_GENRES or (known and c["instrumental"] / known >= 0.5):
                return None
            if known >= 2 and c["en"] / known >= 0.8:
                return "en?"
            if not english_only and (not known or c["en"] / known < 0.8):
                return "?"
            return None
        if l in (None, "instrumental"):
            return None
        if l == "en":
            return "en"
        return None if english_only else l

    F = {tid: (FD.get(tid), FG.get(tid)) for tid in candidates}

    def familiarity(f, pid):
        """How well someone knows a song: log2(1 + plays), fading with the years since they last played it
        (halved after four years: a song you played to death years ago is still in your head)."""
        if not f:
            return 0.0
        return math.log2(1 + f["n"]) / (1 + (end[pid] - f["last"]) / YEAR_S / 4)

    pool, tier_of, fam = [], {}, {}
    for tid in candidates:
        fd, fg = F[tid]
        nd, ng = (fd or {}).get("n", 0), (fg or {}).get("n", 0)
        if nd < ARENA_MIN_PLAYS or ng < ARENA_MIN_PLAYS or not usable(tid):
            continue
        fam_g = familiarity(fg, G)
        tier = next((i for i, least in enumerate(ARENA_TIER_MIN) if fam_g >= least), None)
        if tier is None:
            continue                                   # the guesser barely knows it: no fun
        tier_of[tid], fam[tid] = tier, fam_g
        pool.append(tid)
    in_pool = set(pool)

    # ---- the packs
    cats = []                                          # {id, family, name, emoji, rar, weight, desc, songs: [tid], stories}

    def cat(cid, family, name, emoji, rar, weight, desc, ranked, story=None, extra=None):
        songs = [t for t in ranked if t in in_pool]
        if len(songs) >= 3:
            cats.append({"id": cid, "family": family, "name": name, "emoji": emoji, "rar": rar, "weight": weight,
                         "desc": desc, "songs": songs, "story": story, **(extra or {})})

    nD, nG = names
    P = lambda tid, who: (F[tid][0 if who == D else 1] or {})
    cnt = lambda tid, who: P(tid, who).get("n", 0)
    ago = lambda tid, who: (end[who] - P(tid, who).get("last", end[who])) / YEAR_S
    by_g = lambda ts: sorted(ts, key=lambda t: (-cnt(t, G), -cnt(t, D)))   # the guesser's plays decide the order

    def share_g(t, key):
        n = cnt(t, G)
        return P(t, G).get(key, 0) / n if n else 0

    cat("forgotten_g", "forgotten_g", f"{nG}’s forgotten favourites", "💭", 2, 1.0,
        f"Songs {nG} played at least 15 times but not once in the last year of their history, and {nD} has played too.",
        sorted((t for t in pool if cnt(t, G) >= 15 and ago(t, G) >= 1 and cnt(t, D) >= 1), key=lambda t: -cnt(t, G)),
        lambda t: f"{nG} played it {cnt(t, G)}×, last in {_ym(P(t, G)['last'])}")
    cat("forgotten_d", "forgotten_d", f"{nD}’s old favourites", "🧳", 1, 0.6,
        f"Songs {nD} played at least 15 times but not in the last year, and {nG} knows too.",
        sorted((t for t in pool if cnt(t, D) >= 15 and ago(t, D) >= 1 and cnt(t, G) >= 1), key=lambda t: -cnt(t, D)),
        lambda t: f"{nD} played it {cnt(t, D)}×, last in {_ym(P(t, D)['last'])}; {nG} {cnt(t, G)}×")

    # the guesser's all-time top: ranked among everything they played, not only what's in the pool
    g_rank = {t: i + 1 for i, t in enumerate(sorted((t for t in candidates if cnt(t, G) >= 20), key=lambda t: -cnt(t, G)))}
    cat("top_g", "top_g", f"{nG}’s all-time favourites", "🏆", 0, 0.6, f"{nG}’s most played songs ever.",
        sorted((t for t in pool if g_rank.get(t, 10 ** 9) <= 200), key=lambda t: g_rank[t]),
        lambda t: f"{nG}’s #{g_rank[t]} song of all time ({cnt(t, G)} plays)")

    end_year = {who: datetime.fromtimestamp(end[who]).year if end[who] else 0 for who in (D, G)}
    for who, fam_id, emoji, weight in ((G, "year_g", "🗓️", 1.0), (D, "year_d", "📼", 0.6)):
        name = lib.people[who]
        years = Counter()
        for t in pool:
            for y, k in P(t, who).get("years", {}).items():
                if k >= 4:
                    years[y] += 1
        for y in sorted(years):
            if y >= end_year[who]:
                continue                               # the current year is what you already think of
            ranked = sorted((t for t in pool if P(t, who).get("years", {}).get(y, 0) >= 4),
                            key=lambda t: -P(t, who)["years"][y])[:80]
            rank = {t: i + 1 for i, t in enumerate(ranked)}
            ranked = [t for t in ranked if not (who == G and ago(t, G) < 0.5 and cnt(t, G) >= 3 and y < end_year[G] - 1)]
            if who == D:
                ranked = [t for t in ranked if cnt(t, G) >= 1]   # the drafter's year, but songs the guesser knows
            old = end_year[who] - y >= 4
            cat(f"{fam_id}:{y}", fam_id, f"{name}’s {y}", emoji, 2 if old and who == G else 1, weight,
                f"The songs {name} played most in {y}.", ranked,
                (lambda y, rank, who=who, name=name:
                 lambda t: f"{name}’s #{rank[t]} song of {y} ({P(t, who)['years'][y]} plays that year)")(y, rank),
                {"year": y, "rank": rank})

    release = defaultdict(list)
    genre = defaultdict(list)
    for t in pool:
        m = meta.get(t) or {}
        try:
            y = int(m.get("year") or 0)
        except (TypeError, ValueError):
            y = 0
        if 1950 <= y <= datetime.now().year + 1:
            release[y].append(t)
        if m.get("genre"):
            genre[m["genre"]].append(t)
    for y, ts in sorted(release.items()):
        if len(ts) >= 8:
            cat(f"release:{y}", "release", f"{y} vibes", "📅", 0, 1.0, f"Songs released in {y}.", by_g(ts),
                None, {"year": y})
    decades = defaultdict(list)
    for y, ts in release.items():
        decades[y // 10 * 10].extend(ts)
    for dec, ts in sorted(decades.items()):
        if dec < datetime.now().year // 10 * 10:          # the current decade is no throwback
            cat(f"decade:{dec}", "decade", f"{dec}s throwbacks", "📻", 0, 0.6, f"Songs released in the {dec}s.",
                by_g(ts), None, {"year": dec})
    for g, ts in sorted(genre.items()):
        if len(ts) >= 30 and g not in ARENA_INSTRUMENTAL_GENRES:
            cat(f"genre:{g}", "genre", g, "🎛️", 0, 0.4, f"Songs Apple Music files under {g}.", by_g(ts))

    cat("shared", "shared", "Shared anthems", "🤝", 0, 1.0, "Songs both of you played at least 10 times.",
        by_g(t for t in pool if cnt(t, D) >= 10 and cnt(t, G) >= 10))
    cat("g_more", "g_more", f"More {nG}’s than {nD}’s", "🎁", 0, 0.6,
        f"Songs you both know, but {nG} played at least three times as often.",
        sorted((t for t in pool if cnt(t, G) >= 3 * cnt(t, D)), key=lambda t: -cnt(t, G)),
        lambda t: f"{nG} {cnt(t, G)}×, {nD} {cnt(t, D)}×")

    def fling(t):
        f = P(t, G)
        return f and f["n"] >= 8 and f["win"] / f["n"] >= 0.75 and end[G] - f["win_at"][1] >= YEAR_S
    fling_story = lambda t: (lambda f: f"{nG}: {f['win']} of {f['n']} plays between {_ym(f['win_at'][0])} "
                                       f"and {_ym(f['win_at'][1])}")(P(t, G))
    cat("flings", "flings", f"{nG}’s one-season flings", "🌞", 2, 0.8,
        f"Songs {nG} played over and over for two months, at least a year ago, and then hardly again.",
        sorted((t for t in pool if fling(t)), key=lambda t: -P(t, G)["win"]), fling_story)

    # 719163 = the day number of 1 Jan 1970: a binge counts when it was a year before the guesser's last play
    binged = lambda t: (lambda f: f and f["day_n"] >= 5 and end[G] / DAY + 719163 - f["day"] >= 365)(P(t, G))
    # the guesser's biggest one-day binges, measured against their own habits (some people loop a song
    # 100 times a day, others never pass 15): of the songs in the pool, the top 10 are legendary, the next
    # 20 epic and the next 50 rare
    binges = sorted((t for t in pool if binged(t)), key=lambda t: -P(t, G)["day_n"])[:80]
    binge_level = {t: 3 if i < 10 else 2 if i < 30 else 1 for i, t in enumerate(binges)}
    binge_story = lambda t: (lambda f, d: f"{nG} played it {f['day_n']}× in one day ({d.day} {d:%b %Y})")(
        P(t, G), datetime.fromordinal(P(t, G)["day"]))
    cat("binge", "binge", f"{nG} on repeat", "🔁", 2, 0.8,
        f"{nG}’s biggest one-day binges: songs played over and over in a single day, a year or more ago.",
        binges, binge_story)

    art_plays = defaultdict(Counter)                   # main artist -> {person: plays}
    art_songs = defaultdict(list)
    for t in candidates:
        a = main_artist[t]
        art_plays[a][D] += cnt(t, D)
        art_plays[a][G] += cnt(t, G)
        art_songs[a].append(t)
    shared_artists = {a for a, c in art_plays.items() if c[D] >= 30 and c[G] >= 30}
    top5 = {a: set(by_g(art_songs[a])[:5]) for a in shared_artists}
    cat("deep_cuts", "deep_cuts", "Deep cuts", "💎", 1, 0.8,
        f"Songs by bands you both love that aren’t among the five {nG} plays most.",
        by_g(t for t in pool if main_artist[t] in shared_artists and t not in top5[main_artist[t]]))
    cat("big_hits", "big_hits", "The hits of bands you share", "🎸", 0, 0.8,
        f"The songs {nG} plays most by bands you both love.",
        by_g(t for a in shared_artists for t in top5[a] if t in in_pool))

    albums = defaultdict(list)
    for t in pool:
        if lib.album_name[t]:
            albums[(main_artist[t], norm_album(lib.album_name[t], True))].append(t)
    for (a, al), ts in albums.items():
        if len(ts) >= 4 and sum(cnt(t, G) for t in ts) >= 30:
            cat(f"album:{a}\t{al}", "album", lib.album_name[ts[0]], "💿", 1, 0.7,
                f"Songs from one album by {lib.display[ts[0]][0]}: guess which track it is.", by_g(ts),
                None, {"same_artist": True})
    by_art = defaultdict(list)
    for t in pool:
        by_art[main_artist[t]].append(t)
    for a, ts in by_art.items():
        if len(ts) >= 5 and art_plays[a][G] >= 15:
            cat(f"artist:{a}", "artist", f"All {lib.display[ts[0]][0]}", "🎤", 0, 0.7,
                f"Only songs by {lib.display[ts[0]][0]}.", by_g(ts), None, {"same_artist": True})

    cat("night", "night", f"{nG}’s demon hours", "🌙", 1, 0.6, f"Songs {nG} mostly plays between midnight and 4 am.",
        sorted((t for t in pool if share_g(t, "night") >= 0.5 and P(t, G).get("night", 0) >= 5),
               key=lambda t: -share_g(t, "night")),
        lambda t: f"{round(share_g(t, 'night') * 100)}% of {nG}’s plays were between midnight and 4 am")
    for key, cid, label, emoji, months in (("summer", "summer", "summer songs", "☀️", "June to August"),
                                           ("winter", "winter", "winter songs", "❄️", "December to February")):
        cat(cid, cid, f"{nG}’s {label}", emoji, 0, 0.4, f"Songs {nG} mostly plays from {months}.",
            sorted((t for t in pool if share_g(t, key) >= 0.6 and cnt(t, G) >= 6), key=lambda t: -share_g(t, key)),
            lambda t, key=key, months=months: f"{round(share_g(t, key) * 100)}% of {nG}’s plays were from {months}")
    for who, cid, emoji, rar, weight in ((G, "firsts_g", "🐣", 2, 0.8), (D, "firsts_d", "🥚", 1, 0.5)):
        order = {t: i for i, t in enumerate(first_seen[who][:300])}
        cat(cid, cid, f"{lib.people[who]}’s first discoveries", emoji, rar, weight,
            f"Among the first 300 songs in {lib.people[who]}’s history.",
            sorted((t for t in order if t in in_pool and (who == G or cnt(t, G) >= 1)), key=lambda t: order[t]),
            (lambda who: lambda t: f"One of the first songs in {lib.people[who]}’s history ({_ym(P(t, who)['first'])})")(who))
    comeback = lambda t: (lambda f: f and f["gap"] >= YEAR_S and f["after_gap"] >= 2)(P(t, G))
    cat("comebacks", "comebacks", f"{nG}’s comebacks", "🔙", 1, 0.6,
        f"Songs {nG} went back to after more than a year without them.",
        sorted((t for t in pool if comeback(t)), key=lambda t: -P(t, G)["gap"]),
        lambda t: f"{nG} came back to it after {P(t, G)['gap'] / YEAR_S:.1f} years")
    if D != G:
        cat("telepathy", "telepathy", "Telepathy", "🔮", 3, 1.0,
            "Songs you both put on within an hour of each other, after neither had played them for a month.",
            sorted(telepathy, key=lambda t: telepathy[t][1], reverse=True),
            lambda t: f"You both put it on within {telepathy[t][0]} min on {telepathy[t][1]}")
        for a, b, cid in ((D, G, "crossover_dg"), (G, D, "crossover_gd")):
            ts = [t for t in pool if cnt(t, a) >= 5 and cnt(t, b) >= 5 and P(t, b)["first"] - P(t, a)["first"] >= 30 * DAY]
            cat(cid, "crossover", f"{lib.people[a]} got {lib.people[b]} into these", "🧬", 1, 0.6,
                f"Songs {lib.people[a]} played first and {lib.people[b]} picked up more than a month later.",
                sorted(ts, key=lambda t: -(P(t, b)["first"] - P(t, a)["first"])),
                (lambda a, b: lambda t: f"{lib.people[a]} found it in {_ym(P(t, a)['first'])}, "
                                        f"{lib.people[b]} started in {_ym(P(t, b)['first'])}")(a, b))
    one_hit = lambda t, least: cnt(t, G) >= least and cnt(t, G) / max(1, art_plays[main_artist[t]][G]) >= 0.9
    cat("one_hit", "one_hit", "One-hit wonders", "🦄", 1, 0.5, f"The one song of an artist that {nG} actually plays.",
        by_g(t for t in pool if one_hit(t, 10)), lambda t: f"The only {lib.display[t][0]} song {nG} plays ({cnt(t, G)}×)")
    if moods:
        by_mood = defaultdict(list)
        for t in pool:
            a = moods.song(t)
            if a and a.get("mood"):
                m, v = max(a["mood"].items(), key=lambda kv: kv[1])
                if v >= 0.45:
                    by_mood[m].append(t)
        for m, label, emoji in MOODS:
            cat(f"mood:{m}", "mood", f"{label} songs", emoji, 0, 0.5, f"Songs whose lyrics are mostly about {label.lower()}.",
                by_g(by_mood.get(m, [])))
    cat("wildcard", "wildcard", "Wildcard", "🎲", 0, 0.8, "Anything from the whole history, every year equally likely.",
        by_g(pool))

    # ---- rarity: how special the song's story is for the guesser (Hearthstone colours)
    year_rank = defaultdict(dict)                      # track -> {year: G's rank that year}, past years only
    g_years = Counter()
    for t in pool:
        for y, k in P(t, G).get("years", {}).items():
            if k >= 4 and y < end_year[G]:
                g_years[y] += 1
    for y in g_years:
        ranked = sorted((t for t in pool if P(t, G).get("years", {}).get(y, 0) >= 4), key=lambda t: -P(t, G)["years"][y])
        for i, t in enumerate(ranked[:30]):
            year_rank[t][y] = i + 1
    first100 = {who: set(first_seen[who][:100]) for who in (D, G)}

    def rarity_of(t):
        best = [0, None]

        def up(r, text):
            if r > best[0]:
                best[0], best[1] = r, text
        fg = F[t][1]
        if t in telepathy:
            up(3, f"Telepathy: you both put it on within {telepathy[t][0]} min on {telepathy[t][1]}")
        if t in first100[D] and t in first100[G]:
            up(3, "One of the first 100 songs in both your histories")
        if not fg:
            return best                                # the guesser never played it: nothing special for them
        if t in binge_level:
            up(binge_level[t], binge_story(t))
        for y, r in sorted(year_rank.get(t, {}).items(), key=lambda yr: yr[1]):
            old = end_year[G] - y >= 3
            text = f"{nG}’s #{r} song of {y} ({fg['years'][y]} plays that year)"
            if r == 1 and old and ago(t, G) >= 2:
                up(3, text + ", then silence")
            elif r <= 10 and old:
                up(2, text)
            else:
                up(1, text)
        if t in first100[G]:
            up(1, f"One of the first 100 songs in {nG}’s history ({_ym(fg['first'])})")
        if fg["n"] >= 40 and ago(t, G) >= 1:
            up(2 if fg["n"] >= 100 else 1, f"{nG} played it {fg['n']}×, last in {_ym(fg['last'])}")
        if fling(t):
            up(2, fling_story(t))
        if fg["gap"] >= 2 * YEAR_S and fg["after_gap"] >= 3:
            up(1, f"{nG} came back to it after {fg['gap'] / YEAR_S:.1f} years")
        if one_hit(t, 20):
            up(1, f"The only {lib.display[t][0]} song {nG} plays ({fg['n']}×)")
        if fg["n"] >= 8 and fg["night"] / fg["n"] >= 0.7:
            up(1, f"{round(fg['night'] / fg['n'] * 100)}% of {nG}’s plays were between midnight and 4 am")
        return best

    rarity, story = {}, {}
    for t in pool:
        rarity[t], story[t] = rarity_of(t)
    cat("legends", "legends", "Legends", "✨", 3, 1.0, "Only legendary songs: the rarest stories in your history.",
        by_g(t for t in pool if rarity[t] == 3))

    # ---- the response: songs as compact rows, packs as lists of row numbers
    idx = {t: i for i, t in enumerate(pool)}
    songs = []
    for t in pool:
        fd, fg = F[t]
        m = meta.get(t) or {}
        artist, title = lib.display[t]
        songs.append({
            "k": lib.keys[t], "t": arena_title(title), "a": artist, "al": lib.album_name[t], "y": m.get("year"), "g": m.get("genre"),
            "tier": tier_of[t], "fam": round(fam[t], 2), "rar": rarity.get(t, 0), "story": story.get(t),
            "p": [(fd or {}).get("n", 0), (fg or {}).get("n", 0)],
            "first": [_ym((fd or {}).get("first")), _ym((fg or {}).get("first"))],
            "last": [_ym((fd or {}).get("last")), _ym((fg or {}).get("last"))],
            # the year the guesser played it most (the drafter's, if the guesser never did): packs spread over these
            "era": (fg or fd)["peak"],
            "recent": bool(fg and end[G] - fg["last"] <= 60 * DAY),   # the guesser played it in the last two months
            "lang": usable(t),
        })
    tiers = Counter(tier_of[t] for t in pool)
    return {
        "drafter": D, "guesser": G, "names": list(names), "english_only": english_only,
        "tiers": [{"id": ARENA_TIERS[i], "songs": tiers[i]} for i in range(4)],
        "songs": songs,
        "categories": [{k: v for k, v in c.items() if k not in ("songs", "story", "rank")}
                       | {"songs": [idx[t] for t in c["songs"]]}
                       | ({"stories": [c["story"](t) for t in c["songs"]]} if c["story"] else {})
                       for c in cats],
        "lyrics": moods.progress() if moods else None,
        "unchecked": sum(1 for s in songs if s["lang"] == "en?"),
    }


# ------------------------------------------------------------------ server --

class BadParam(ValueError):
    pass


class ReadWriteLock:
    """Many readers at once (stats requests), one writer alone (changing hidden artists)."""

    def __init__(self):
        self.cv = threading.Condition()
        self.readers = 0
        self.writing = False

    def read(self):
        lock = self

        class Ctx:
            def __enter__(self):
                with lock.cv:
                    while lock.writing:
                        lock.cv.wait()
                    lock.readers += 1

            def __exit__(self, *exc):
                with lock.cv:
                    lock.readers -= 1
                    lock.cv.notify_all()
        return Ctx()

    def write(self):
        lock = self

        class Ctx:
            def __enter__(self):
                with lock.cv:
                    while lock.writing:
                        lock.cv.wait()
                    lock.writing = True              # new readers wait from here on
                    while lock.readers:
                        lock.cv.wait()

            def __exit__(self, *exc):
                with lock.cv:
                    lock.writing = False
                    lock.cv.notify_all()
        return Ctx()


class Handler(BaseHTTPRequestHandler):
    server_version = "MusicStats/2.0"
    lib = covers = cover_files = lyrics = web_root = meta = None
    clips, clip_lock = OrderedDict(), threading.Lock()   # recent preview clips
    data_lock = ReadWriteLock()
    hidden_path = "hidden_artists.json"
    UNLOCKED = {"/api/cover", "/api/lyrics", "/api/preview",   # don't touch the play data, and can be slow
                "/api/concerts", "/api/concert",                  # (these two take the read lock themselves)
                "/api/arena/lyrics", "/api/arena/block"}
    arena = None
    concerts = concert_cache = None
    verbose = False
    flight_lock, in_flight, last_busy = threading.Lock(), 0, time.time()   # stats requests being worked on

    @classmethod
    def idle(cls):
        """No stats request running, and none for 3 seconds: the page has what it needs."""
        with cls.flight_lock:
            return cls.in_flight == 0 and time.time() - cls.last_busy > 3

    def log_message(self, fmt, *args):
        if self.verbose:
            super().log_message(fmt, *args)

    def send(self, code, body=b"", ctype="application/json; charset=utf-8", headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, obj, code=200, headers=None):
        self.send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), headers=headers)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        qs = dict(urllib.parse.parse_qsl(url.query))
        try:
            route = {
                "/api/meta": self.api_meta, "/api/tracks": self.api_tracks,
                "/api/detail": self.api_detail, "/api/insights": self.api_insights, "/api/fun": self.api_fun, "/api/time": self.api_time, "/api/clock": self.api_clock, "/api/more": self.api_more, "/api/albums": self.api_albums, "/api/hidden": self.api_hidden, "/api/artists": self.api_artists, "/api/music": self.api_music, "/api/preview": self.api_preview, "/api/hitster": self.api_hitster,
                "/api/concerts": self.api_concerts, "/api/concert": self.api_concert, "/api/versus": self.api_versus,
                "/api/extras": self.api_extras, "/api/roulette": self.api_roulette, "/api/moods": self.api_moods,
                "/api/cover": self.api_cover, "/api/lyrics": self.api_lyrics,
                "/api/arena": self.api_arena, "/api/arena/lyrics": self.api_arena_lyrics,
                "/api/arena/block": self.api_arena_block, "/api/wrapped": self.api_wrapped,
            }.get(url.path)
            if route:
                if url.path in self.UNLOCKED:
                    return route(qs)
                if url.path == "/api/hidden" and set(qs) & {"add", "remove", "clear", "only", "only_remove", "only_clear"}:
                    with Handler.data_lock.write():        # rebuilds the data: nobody reads meanwhile
                        return route(qs)
                t0 = time.time()
                with Handler.flight_lock:
                    Handler.in_flight += 1
                try:
                    with Handler.data_lock.read():         # stats requests run side by side
                        route(qs)
                finally:
                    with Handler.flight_lock:
                        Handler.in_flight -= 1
                        Handler.last_busy = time.time()
                took = time.time() - t0
                if took >= 1.0:                            # so you can tell which part of the page is slow
                    print(f"  slow: {url.path}{'?part=' + qs['part'] if qs.get('part') else ''} took {took:.1f}s")
                return
            if url.path.startswith("/api/"):
                return self.send_json({"error": "Unknown endpoint"}, 404)
            return self.static(url.path)
        except BadParam as e:
            self.send_json({"error": f"Bad parameter: {e}"}, 400)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            traceback.print_exc()
            try:
                self.send_json({"error": str(e)}, 500)
            except Exception:
                pass

    # -- parameter parsing shared by the endpoints
    def common(self, qs):
        try:
            for k in ("from", "to"):
                if qs.get(k):
                    datetime.strptime(qs[k], "%Y-%m-%d")
        except ValueError:
            raise BadParam("dates must be YYYY-MM-DD")
        people = []
        try:
            for x in (qs.get("people") or "").split(","):
                if x.strip():
                    pid = int(x)
                    if not 0 <= pid < len(self.lib.people):
                        raise ValueError
                    if pid not in people:
                        people.append(pid)
        except ValueError:
            raise BadParam("people must be existing person ids, e.g. 0,1")
        return {
            "frm": qs.get("from") or None, "to": qs.get("to") or None,
            "people": people or list(range(len(self.lib.people))),
            "by": qs.get("by") if qs.get("by") in MEASURES else "plays",
            "half_days": self.num(qs, "half", 0, 0),
            "minplay_s": self.num(qs, "minplay", 0, 0, 600),
        }

    @staticmethod
    def num(qs, key, default, lo=None, hi=None, cast=float):
        try:
            v = cast(qs.get(key) or default)
        except ValueError:
            raise BadParam(f"{key} must be a number")
        if lo is not None:
            v = max(v, lo)
        if hi is not None:
            v = min(v, hi)
        return v

    # -- endpoints
    def api_meta(self, qs):
        self.send_json(self.lib.meta())

    def api_tracks(self, qs):
        c = self.common(qs)
        try:
            weights = [float(x) for x in (qs.get("w") or "").split(",") if x.strip()]
        except ValueError:
            raise BadParam("w must be comma-separated numbers")
        self.send_json(self.lib.query(
            c["frm"], c["to"], qs.get("q", ""), qs.get("sort", "total"),
            self.num(qs, "page", 1, 1, cast=int), self.num(qs, "size", 48, 1, 500, cast=int),
            self.num(qs, "min", 0, 0) * 60000, c["half_days"], c["people"], weights, c["by"],
            qs.get("common", "1") != "0", qs.get("formula", "entropy"), qs.get("norm", "0") == "1",
            qs.get("level", "track"), qs.get("view", "top"), self.num(qs, "gap", 365, 1),
            c["minplay_s"], qs.get("cap", "")))

    def api_detail(self, qs):
        c = self.common(qs)
        d = self.lib.detail(qs.get("k", ""), c["frm"], c["to"], c["people"], c["minplay_s"])
        if d is None:
            return self.send_json({"error": "Unknown item"}, 404)
        lvl, gid = self.lib.key_index[qs.get("k", "")]
        tids = lvl.members[gid] if lvl.name != "track" else [gid]
        mix, with_mood, _ = mood_mix(self.moods, [(t, max(1, self.lib.track_n[t])) for t in tids])
        if mix:
            d["mood"] = {"mix": mix, "moods": [{"id": m, "name": n, "emoji": e} for m, n, e in MOODS]}
        self.send_json(d)

    def api_fun(self, qs):
        c = self.common(qs)
        self.send_json(self.lib.fun(day_to_ts(c["frm"]), day_to_ts(c["to"], end=True), tuple(c["people"]),
                                    int(c["minplay_s"] * 1000), qs.get("era", "month")))

    def api_music(self, qs):
        c = self.common(qs)
        self.send_json(self.lib.music(day_to_ts(c["frm"]), day_to_ts(c["to"], end=True), tuple(c["people"]),
                                      int(c["minplay_s"] * 1000), self.meta))

    def api_hitster(self, qs):
        """Songs everybody selected has played, with cached release years and previews.
        Weight favors songs that are popular with every person, not only one heavy listener."""
        c = self.common(qs)
        people = c["people"]
        if len(people) < 2:
            raise BadParam("Hitster needs at least two selected listening histories")
        recs = self.lib.aggregate(day_to_ts(c["frm"]), day_to_ts(c["to"], end=True),
                                  0.0, 0.0, int(c["minplay_s"] * 1000))
        by_album = {}
        max_year = datetime.now().year + 1
        for tid, per in recs.items():
            plays = [per[pid][PLAYS] if per[pid] else 0 for pid in people]
            if not all(plays):
                continue
            m = self.meta.get(tid) or {}
            try:
                year = int(m.get("year") or 0)
            except (TypeError, ValueError):
                continue
            if not (1900 <= year <= max_year) or not m.get("preview"):
                continue
            artist, title = self.lib.display[tid]
            # The least-listening person sets the base; total popularity breaks close ties.
            weight = min(plays) * math.log1p(sum(plays))
            song = {"key": self.lib.keys[tid], "cover_key": self.lib.keys[tid],
                    "title": title, "sub": artist, "year": year,
                    "weight": round(weight, 3), "plays": plays}
            album = self.lib.album_name[tid]
            album_key = ((norm_artist(artist, True), norm_album(album, True)) if album
                         else ("track", self.lib.keys[tid]))
            previous = by_album.get(album_key)
            if previous is None or song["weight"] > previous["weight"]:
                by_album[album_key] = song
        songs = list(by_album.values())
        songs.sort(key=lambda s: (-s["weight"], search_text(s["sub"]), search_text(s["title"])))
        # Keep strong choices from every available year instead of letting recent, heavily
        # played years fill the response before the game gets a chance to distribute them.
        per_year, balanced = Counter(), []
        for song in songs:
            if per_year[song["year"]] >= 12:
                continue
            per_year[song["year"]] += 1
            balanced.append(song)
        self.send_json({"people": people, "songs": balanced})

    def api_preview(self, qs):
        tid = self._track_key(qs)
        if tid is None:
            return
        url = self.meta.preview(tid)
        if not url:
            return self.send_json({"error": "No preview found"}, 404)
        if qs.get("audio") == "1":                        # the clip itself, same-origin, so the page can cut it precisely
            with Handler.clip_lock:
                hit = Handler.clips.get(url)
                if hit:
                    Handler.clips.move_to_end(url)
            if not hit:
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": UA})
                    with urllib.request.urlopen(req, timeout=15) as r:   # not limited by NET: a different server
                        hit = (r.read(8_000_000), r.headers.get("Content-Type", "audio/mp4"))
                except Exception as e:
                    return self.send_json({"error": f"Couldn't fetch the clip: {e}"}, 502)
                with Handler.clip_lock:
                    Handler.clips[url] = hit
                    while len(Handler.clips) > 60:     # keep the last 60 clips in memory (~1 MB each)
                        Handler.clips.popitem(last=False)
            return self.send(200, hit[0], hit[1], {"Cache-Control": "public, max-age=86400"})
        self.send_json({"url": url})

    def api_artists(self, qs):
        self.send_json({"artists": self.lib.find_artists(qs.get("q", ""))})

    def api_hidden(self, qs):
        """Hidden artists: ?add=<artist key> / ?remove=<key> / ?clear=1 (saved to a file).
        Focus ("only these artists"): ?only=<key> / ?only_remove=<key> / ?only_clear=1 (until restart).
        Always returns the current lists."""
        keys, only = set(self.lib.hidden), set(self.lib.only)
        for param in ("add", "only"):
            if qs.get(param) and not self.lib.is_artist_key(qs[param]):
                raise BadParam(f"{param} must be an artist key, like a:radiohead")
        if qs.get("add"):
            keys.add(qs["add"])
            only.discard(qs["add"])
        if qs.get("remove"):
            keys.discard(qs["remove"])
        if qs.get("clear") == "1":
            keys = set()
        if qs.get("only"):
            only.add(qs["only"])
            keys.discard(qs["only"])
        if qs.get("only_remove"):
            only.discard(qs["only_remove"])
        if qs.get("only_clear") == "1":
            only = set()
        if keys != set(self.lib.hidden) or only != set(self.lib.only):
            t0 = time.time()
            saved = keys != set(self.lib.hidden)
            self.lib.set_hidden(keys, only)
            if saved:
                save_hidden(Handler.hidden_path, self.lib)
            m = self.lib.meta()
            print(f"Hidden: {', '.join(x['title'] for x in m['hidden']) or 'none'}; "
                  f"only: {', '.join(x['title'] for x in m['only']) or 'everyone'} "
                  f"({self.lib.hidden_tracks:,} songs left out, {time.time() - t0:.1f}s)")
        m = self.lib.meta()
        self.send_json({"hidden": m["hidden"], "only": m["only"], "hidden_tracks": m["hidden_tracks"]})

    def api_extras(self, qs):
        c = self.common(qs)
        part = qs.get("part", "all")
        if part not in ("all", "taste", "sync", "unusual"):
            raise BadParam("part must be taste, sync, unusual or all")
        self.send_json(self.lib.extras(day_to_ts(c["frm"]), day_to_ts(c["to"], end=True), tuple(c["people"]),
                                       int(c["minplay_s"] * 1000), part))

    def api_moods(self, qs):
        c = self.common(qs)
        self.send_json(self.lib.lyrics_stats(day_to_ts(c["frm"]), day_to_ts(c["to"], end=True), tuple(c["people"]),
                                             int(c["minplay_s"] * 1000), self.moods, self.moods.version))

    def api_wrapped(self, qs):
        """?people=<ids>&year=<last calendar year>&span=<how many years, 1-20>&minplay=<seconds>
        &rank=points|minutes|plays (how the top songs and artists are ranked; default points)"""
        c = self.common(qs)
        rank = qs.get("rank") or "points"
        if rank not in RANKINGS:
            raise BadParam("rank must be points, minutes or plays")
        year = int(self.num(qs, "year", datetime.now().year, 1990, datetime.now().year + 1))
        span = int(self.num(qs, "span", 1, 1, 20))
        self.send_json(self.lib.wrapped(year, span, tuple(c["people"]), int(c["minplay_s"] * 1000),
                                        self.meta, self.meta.version, self.moods, self.moods.version, rank))

    def api_roulette(self, qs):
        c = self.common(qs)
        self.send_json({"songs": self.lib._roulette(c["people"][0], int(c["minplay_s"] * 1000))})

    def api_versus(self, qs):
        """?a=<person id>&b=<person id>&artist=<name or a:key> (plus from/to); without artist: suggestions."""
        c = self.common(qs)
        try:
            a, b = int(qs.get("a", 0)), int(qs.get("b", 1))
        except ValueError:
            raise BadParam("a and b must be person ids")
        if a == b or not (0 <= a < len(self.lib.people) and 0 <= b < len(self.lib.people)):
            raise BadParam("pick two different people")
        lo, hi = day_to_ts(c["frm"]), day_to_ts(c["to"], end=True)
        if not (qs.get("artist") or "").strip():
            if qs.get("overlap") == "1":
                (fa, la), (fb, lb) = _data_span(self.lib, a), _data_span(self.lib, b)
                if max(fa, fb) < min(la, lb):
                    lo = max(lo or 0, fa, fb)
                    hi = min(hi or float("inf"), min(la, lb) + 1)
            return self.send_json({"suggestions": versus_suggestions(self.lib, a, b, lo, hi)})
        d = versus(self.lib, qs["artist"].strip(), a, b, lo, hi, qs.get("overlap") == "1")
        if d is None:
            return self.send_json({"error": f"Nobody has played {qs['artist'].strip()}"}, 404)
        self.send_json(d)

    # -- concerts
    def _people_param(self, qs):
        pids = []
        for x in (qs.get("people") or "").split(","):
            if x.strip().isdigit() and int(x) < len(self.lib.people) and int(x) not in pids:
                pids.append(int(x))
        return pids or list(range(len(self.lib.people)))

    def _concert_pids(self, c):
        pids = [self.lib.people.index(n) for n in c.get("people") or [] if n in self.lib.people]
        return pids or list(range(len(self.lib.people)))

    def api_concerts(self, qs):
        """Upcoming (and past) concerts. add=1&artist=&date=YYYY-MM-DD&city=&people=0,1 / remove=<id>."""
        if qs.get("add"):
            artist, date = (qs.get("artist") or "").strip(), qs.get("date") or ""
            if not artist:
                raise BadParam("artist is required")
            try:
                datetime.strptime(date, "%Y-%m-%d")
            except ValueError:
                raise BadParam("date must be YYYY-MM-DD")
            n = norm_artist(artist, True)
            artist = self.lib.credit_title.get(n, artist)      # the name as it appears in your history
            self.concerts.add(artist, date, (qs.get("city") or "").strip()[:80],
                              [self.lib.people[p] for p in self._people_param(qs)])
        if qs.get("remove"):
            self.concerts.remove(qs["remove"])
        today = datetime.now().date().isoformat()
        out = []
        with Handler.data_lock.read():
            for c in sorted(self.concerts.all(), key=lambda c: c["date"]):
                pids = self._concert_pids(c)
                days = (datetime.strptime(c["date"], "%Y-%m-%d").date() - datetime.now().date()).days
                out.append({**c, "people": pids, "days": days, "past": c["date"] < today,
                            "stats": concert_summary(self.lib, c["artist"], pids)})
        self.send_json({"concerts": out})

    def _cached(self, key, max_age, fetch):
        """External lookups for concerts, kept for a few days (stale copies are used if the lookup fails)."""
        hit, v = self.concert_cache.get(key)
        if hit and v and time.time() - v.get("t", 0) < max_age:
            return v["v"], None
        try:
            val = fetch()
            self.concert_cache.set(key, {"t": time.time(), "v": val})
            self.concert_cache.save()
            return val, None
        except Exception as e:
            return (v or {}).get("v"), str(e)

    def api_concert(self, qs):
        c = self.concerts.get(qs.get("id", ""))
        if not c:
            return self.send_json({"error": "No such concert"}, 404)
        popular, pop_err = self._cached("pop:" + c["artist"], 3 * DAY, lambda: fetch_popular(c["artist"]))
        with Handler.data_lock.read():
            pids = self._concert_pids(c)
            prep = concert_prep(self.lib, c["artist"], pids, c["date"], popular)
        days = (datetime.strptime(c["date"], "%Y-%m-%d").date() - datetime.now().date()).days
        self.send_json({**c, "people": pids, "days": days, **prep,
                        "picture": (popular or {}).get("picture"), "fans": (popular or {}).get("fans"),
                        "popular_source": (popular or {}).get("source"),
                        "errors": {"popular": pop_err} if pop_err else {}})

    def api_albums(self, qs):
        c = self.common(qs)
        self.send_json(self.lib.album_stats(day_to_ts(c["frm"]), day_to_ts(c["to"], end=True), tuple(c["people"]),
                                       int(c["minplay_s"] * 1000), self.meta))

    def api_more(self, qs):
        c = self.common(qs)
        self.send_json(self.lib.more(day_to_ts(c["frm"]), day_to_ts(c["to"], end=True), tuple(c["people"]),
                                     int(c["minplay_s"] * 1000)))

    def api_clock(self, qs):
        c = self.common(qs)
        self.send_json(self.lib.clock(day_to_ts(c["frm"]), day_to_ts(c["to"], end=True), tuple(c["people"]),
                                      int(c["minplay_s"] * 1000)))

    def api_time(self, qs):
        c = self.common(qs)
        self.send_json(self.lib.time_travel(day_to_ts(c["frm"]), day_to_ts(c["to"], end=True), tuple(c["people"]),
                                            int(c["minplay_s"] * 1000), datetime.now().toordinal()))

    def api_insights(self, qs):
        c = self.common(qs)
        lo_ts, hi_ts = day_to_ts(c["frm"]), day_to_ts(c["to"], end=True)
        half_s = c["half_days"] * DAY
        today_end = (int(time.time()) // DAY + 1) * DAY
        ref = (min(hi_ts, today_end) if hi_ts is not None else today_end) if half_s else 0.0
        self.send_json(self.lib.insights(lo_ts, hi_ts, tuple(c["people"]), c["by"], half_s, ref,
                                         int(c["minplay_s"] * 1000)))

    def _track_key(self, qs):
        found = self.lib.key_index.get(qs.get("k", ""))
        if not found:
            self.send_json({"error": "Unknown item"}, 404)
            return None
        lvl, gid = found
        tid = gid if lvl.name == "track" else lvl.members[gid][0]
        return tid

    def api_cover(self, qs):
        tid = self._track_key(qs)
        if tid is None:
            return
        hit, url = self.covers.song(self.lib, tid)
        if not hit:
            artist, title = self.lib.display[tid]
            try:
                url = lookup_cover(self.lib.uris[tid], artist, title, self.lib.apple_ids[tid])
            except Exception as e:
                return self.send_json({"error": f"Cover lookup failed: {e}"}, 503, {"Cache-Control": "no-store"})
            self.covers.set((artist, title), url)
        if url:
            if qs.get("s") == "small":                    # thumbnails for tiny squares (eras grid)
                url = url.replace("600x600bb", "100x100bb").replace("/ab67616d00001e02", "/ab67616d00004851")
            # served from the covers folder (downloaded once), which also keeps it same-origin
            # so cards can be saved as images
            try:
                body, ctype = self.cover_files.get(url)
            except Exception as e:
                if qs.get("proxy") == "1":
                    return self.send_json({"error": f"Couldn't fetch the cover: {e}"}, 502)
                return self.send(302, headers={"Location": url, "Cache-Control": "no-store"})
            self.send(200, body, ctype, {"Cache-Control": "public, max-age=2592000, immutable"})
        else:
            self.send_json({"error": "No cover found"}, 404, {"Cache-Control": "public, max-age=86400"})

    # -- lyrics arena (web/arena.js, rules in docs/lyrics-arena.md)
    def api_arena(self, qs):
        """?drafter=<id>&guesser=<id>[&english=0]: the songs a draft can offer, with tiers, rarities and packs."""
        try:
            d, g = int(qs.get("drafter", 0)), int(qs.get("guesser", 1))
        except ValueError:
            raise BadParam("drafter and guesser must be person ids")
        n = len(self.lib.people)
        if not (0 <= d < n and 0 <= g < n) or d == g:
            raise BadParam("drafter and guesser must be two different people")
        out = self.arena.pool(d, g, qs.get("english", "1") != "0")
        unchecked = [self.lib.key_to_id[tuple(s["k"].split("\t", 1))] for s in out["songs"] if s["lang"] == "en?"]
        self.moods.prioritize(unchecked)               # check these songs' lyrics next, in the background
        self.send_json({**out, "blocked": self.arena.blocklist()})

    def api_arena_lyrics(self, qs):
        """?k=<track key>: the lyrics (fetched from lrclib.net if needed) and what language they're in."""
        tid = self._track_key(qs)
        if tid is None:
            return                                     # (already answered: unknown song)
        hit, text = self.lyrics.song(self.lib, tid)
        if not hit:
            artist, title = self.lib.display[tid]
            try:
                text = lookup_lyrics(artist, title)
            except Exception as e:
                return self.send_json({"error": f"Couldn't reach lrclib.net: {e}"}, 502)
            self.lyrics.set((artist, title), text)
        self.send_json({"text": text or None, "lang": lyrics_language(text) if text else None})

    def api_arena_block(self, qs):
        """song=<track key> or artist=<name>, undo=1 to take it back: songs that don't work for the lyrics game."""
        if qs.get("song") or qs.get("artist"):
            self.arena.block(song=qs.get("song"), artist=qs.get("artist"), undo=qs.get("undo") == "1")
        self.send_json(self.arena.blocklist())

    def api_lyrics(self, qs):
        found = self.lib.key_index.get(qs.get("k", ""))
        if not found or found[0].name != "track":
            return self.send_json({"error": "Lyrics are only available for songs"}, 404)
        tid = found[1]
        hit, text = self.lyrics.song(self.lib, tid)
        if not hit:
            artist, title = self.lib.display[tid]
            try:
                text = lookup_lyrics(artist, title)
            except Exception as e:
                return self.send_json({"error": f"Couldn't reach lrclib.net: {e}"}, 502)
            self.lyrics.set((artist, title), text)
        self.send_json({"text": text or None})

    # -- static files
    def static(self, path):
        rel = urllib.parse.unquote(path).lstrip("/") or "index.html"
        full = os.path.realpath(os.path.join(self.web_root, rel))
        if not full.startswith(self.web_root + os.sep) or not os.path.isfile(full):
            return self.send_json({"error": "Not found"}, 404)
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as fh:
            self.send(200, fh.read(), ctype, {"Cache-Control": "no-cache"})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--person", nargs="+", action="append", default=[], metavar=("NAME", "PATH"),
                    help="a person's name followed by their export files and/or folders "
                         "(Spotify, Tidal and Apple Music are recognized automatically); "
                         "repeat for each person")
    ap.add_argument("--spotify", nargs="*", default=[], help="Spotify JSON files and/or folders (for --name)")
    ap.add_argument("--tidal", nargs="*", default=[], help="Tidal CSV files and/or folders (for --name)")
    ap.add_argument("--name", default="Me", help="whose data --spotify/--tidal are (default: Me)")
    ap.add_argument("--tz", help="time zone for the listening clock, e.g. Europe/Bucharest "
                                 "(default: this computer's; Tidal rows use their own time_zone column)")
    ap.add_argument("--tidal-times-local", action="store_true",
                    help="Tidal's entry_date is already local time (don't convert it for the clock)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--web", default=os.path.join(HERE, "web"), help="folder with index.html, app.js, style.css")
    ap.add_argument("--db", default="music.duckdb",
                    help="the DuckDB file with the imported histories and everything looked up per song")
    ap.add_argument("--covers-dir", default="covers", help="folder where cover images are saved after the first download")
    ap.add_argument("--covers-cache", default="covers_cache.json", help="old cover cache, imported once into --db")
    ap.add_argument("--lyrics-cache", default="lyrics_cache.json", help="old lyrics cache, imported once into --db")
    ap.add_argument("--meta-cache", default="meta_cache.json", help="old music info cache, imported once into --db")
    ap.add_argument("--hidden", default="hidden_artists.json", help="artists left out of all stats (edited from the page)")
    ap.add_argument("--concerts", default="concerts.json", help="your upcoming concerts (edited from the page)")
    ap.add_argument("--arena-blocklist", default="arena_blocklist.json",
                    help="songs and artists marked as not working for the Lyrics Arena (edited from the page)")
    ap.add_argument("--no-lyrics-scan", action="store_true",
                    help="don't fetch lyrics in the background (song moods and lyric words then only cover "
                         "songs whose lyrics you opened)")
    ap.add_argument("--no-music-info", action="store_true", help="don't look up genres/years/previews in the background")
    ap.add_argument("--strict", action="store_true",
                    help="exact name matching (don't merge 'feat.'/'Remastered'/accent variants)")
    ap.add_argument("--open", action="store_true", help="open the page in your browser")
    ap.add_argument("-v", "--verbose", action="store_true", help="log every request")
    args = ap.parse_args()
    if not args.spotify and not args.tidal and not args.person:
        ap.error("give --person NAME PATH... (repeatable), or --spotify / --tidal")

    tz = None
    if args.tz:
        if not ZoneInfo:
            ap.error("--tz needs Python 3.9+")
        try:
            tz = ZoneInfo(args.tz)
        except Exception:
            ap.error(f"unknown time zone: {args.tz}")

    store = Store(args.db)
    lib = Library(store, fuzzy=not args.strict, tz=tz, tidal_local=args.tidal_times_local)
    blocks = [(args.name, args.spotify + args.tidal)] if args.spotify or args.tidal else []
    for name, *paths in args.person:
        if not paths:
            ap.error(f"--person {name}: give at least one file or folder after the name")
        blocks.append((name, paths))
    parts = []
    t0 = time.time()
    for name, paths in blocks:
        pid = lib.person(name)
        print(f"{name}:")
        found = classify(iter_entries(paths))
        did, files = fingerprint(found)
        known = store.dataset(did)
        if known:                                      # the very same files were read before: reuse them
            notes, plays = known
            out = write_missing(name, notes["missing"]) if notes.get("missing") else None
            for msg, err in notes.get("notes", []):
                if out and notes.get("missing_file"):
                    msg = msg.replace(notes["missing_file"], out)
                print(msg, file=sys.stderr if err else sys.stdout)
            print(f"  (same files as before: {plays:,} plays taken from {args.db})")
        else:
            ds = Dataset(name)
            read_person(found, ds)
            store.add_dataset(did, ds, files)
        parts.append((did, pid))
    store.prune({d for d, _ in parts})
    t1 = time.time()
    hidden = load_hidden(args.hidden)
    lib.finalize(parts, hidden)
    Handler.hidden_path = args.hidden
    m = lib.meta()
    print(f"Indexed {m['tracks']:,} songs, {m['artists']:,} artists, {m['albums']:,} albums "
          f"in DuckDB in {time.time() - t1:.1f}s (histories ready in {t1 - t0:.1f}s); "
          f"history {m['first']} to {m['last']}")
    if lib.undated:
        print(f"  ! {lib.undated:,} plays had no readable date; they only count toward 'all time'")
    if lib.hidden:
        print(f"Hidden artists: {', '.join(h['title'] for h in m['hidden'])} ({lib.hidden_tracks:,} songs left out)")

    Handler.lib = lib
    Handler.covers = cover_cache(store)
    Handler.cover_files = CoverFiles(args.covers_dir)
    Handler.lyrics = lyrics_cache(store)
    info = info_cache(store)
    for cache, path, what in ((Handler.covers, args.covers_cache, "cover links"), (Handler.lyrics, args.lyrics_cache, "lyrics"),
                              (info, args.meta_cache, "music info entries")):
        n = cache.import_json(lib, path, [d for d, _ in parts])
        if n:
            print(f"  Imported {n:,} {what} from {path} into {args.db} (under each song's full artist and title)")
    Handler.meta = MetaStore(lib, info)
    Handler.moods = MoodStore(lib, Handler.lyrics)
    threading.Thread(target=Handler.moods.sync, daemon=True).start()   # mood tables, before the page asks
    if not args.no_lyrics_scan:
        Handler.moods.start()
    Handler.concerts = ConcertStore(args.concerts)
    Handler.arena = ArenaStore(lib, Handler.lyrics, Handler.meta, Handler.moods, args.arena_blocklist)
    warm = threading.Timer(10, Handler.arena.warm_up, args=(Handler.idle, Handler.data_lock))   # once the page has loaded
    warm.daemon = True
    warm.start()
    Handler.concert_cache = Lookups(store)
    Handler.concert_cache.drop("set:")                 # never keep setlists around
    if not args.no_music_info:
        Handler.meta.start()
    Handler.web_root = os.path.realpath(args.web)
    Handler.verbose = args.verbose
    if not os.path.isfile(os.path.join(Handler.web_root, "index.html")):
        sys.exit(f"Can't find index.html in {Handler.web_root} (use --web to point at it)")

    def stop(*_):                                      # closing the window / kill: still save the store cleanly
        raise KeyboardInterrupt
    for sig in ("SIGTERM", "SIGBREAK", "SIGHUP"):
        if hasattr(signal, sig):
            try:
                signal.signal(getattr(signal, sig), stop)
            except (ValueError, OSError):
                pass

    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f"http://{'127.0.0.1' if args.host in ('0.0.0.0', '') else args.host}:{args.port}/"
    print(f"Serving on {url}  (Ctrl+C to stop)")
    if args.open:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping, saving caches…")
    finally:
        srv.server_close()
        store.close()
        sys.stdout.flush()
        sys.stderr.flush()
        # everything is saved; skip the interpreter's teardown, where DuckDB's Python binding prints
        # "nanobind: leaked ..." noise about its own objects
        os._exit(0)


if __name__ == "__main__":
    main()