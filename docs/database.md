# 🦆 The DuckDB backend

The server keeps its data in [DuckDB](https://duckdb.org), an embedded SQL database: one file, `music.duckdb`, next to
`server.py` (`--db` picks another), and nothing to run besides the server. Install it once:

```bash
pip install duckdb
```

## What's in `music.duckdb`

| Table | What it holds | Key |
| --- | --- | --- |
| `datasets` | One row per set of export files that was read: whose label it had, how many files and plays, what reading them printed | `id`: SHA-256 of the files' contents |
| `raw_plays` | Every play as read from the exports: time, artist, title, album, length, service, skip, country, time zone, how it started, device | `dataset`, `seq` (the order it was read in) |
| `library_info` | Genre, year, length and album size from an Apple Music library export | `dataset` |
| `song_lyrics` | Lyrics from lrclib.net (`""` = looked, nothing found) | `(artist, title)`, primary key |
| `lyrics_analysis` | Each song's lyrics boiled down: language, word counts, mood mix | `(artist, title)`, primary key |
| `song_info` | Genre, release year, length, preview clip, Apple Music id, album size (`found = false`: looked, nothing found) | `(artist, title)`, primary key |
| `song_covers` | The cover image URL (the images themselves stay in `covers/`) | `(artist, title)`, primary key |
| `lookups` | An artist's popular songs for the concert page, with when they were fetched (setlists are never stored) | `key` |
| `imports` | Which old JSON caches were imported, and against which histories | `file` |

## Whose data is it? Datasets, not names

A dataset is one `--person`'s set of export files. Its id is a SHA-256 of what's inside the files (in the order they're
read), plus the version of the export readers and, for Apple Music, the contents of `apple_artists.csv`. File names and
folders don't count, and neither does the person's name:

- Start the server with the same Dominik files again (or someone else does, with a copy of them): the plays are taken
  from the store, without reading the files. That's the only time data is reused: when it's provably the same.
- A newer export, a file more or less, or one changed byte: a different dataset, read from the files and stored next to
  the old one. Two different "Dominik" histories never mix.
- The same files under another name: the same dataset (the name is only a label on this run).

Before a stored dataset is reused, its plays are counted; if any are missing, the files are read again. Datasets that
no run has used for 120 days are deleted.

## Everything per song: the artist and the full title

The stats merge spellings of a song ("Song", "Song - 2011 Remaster", "Song (feat. X)", "Artist & Friend") into one, so
they count together. What's looked up per song is never stored under that merged, shortened form: it's stored under
the artist and the full title exactly as the history writes them, e.g. `("Alice In Chains", "Rooster (2022 Remaster)")`
or `("Simon & Garfunkel", "The Boxer")`. A song the history spells several ways is found under any of those exact
spellings, and new lookups are saved under the spelling played most.

The old `lyrics_cache.json`, `meta_cache.json` and `covers_cache.json` are imported automatically: each entry goes under
the full names of the song it was looked up for. Entries for songs of histories that aren't loaded wait until they are.
The JSON files are no longer written; you can delete them once the import line has shown up at start.

## The stats are SQL

At start, the plays of the histories on the command line are copied into an in-memory database (`rt`). Everything the
stats group by is worked out once, in SQL:

- `rt.allp`: every play in time order, with the song, artist and album ids, the local day, hour, weekday, month and year
  in the play's own time zone (Tidal's zone name, Apple's UTC offset, otherwise `--tz` or this computer's), and the
  UTC year and month. Time-zone offsets are computed once per zone and day, not per play.
- `rt.act`: the plays the stats see (hidden artists left out), rebuilt when you hide or focus artists. Per person it
  also numbers the runs of one song, artist and album, the listening sessions (30 minutes of silence starts a new
  one) and the album runs, for all plays and for plays of 30 seconds or more (the page's two settings), so streaks,
  sessions and albums are simple `GROUP BY`s.
- `rt.tinfo`, `rt.tlyr`, `rt.twords`: music info and lyrics analyses per song, refreshed as more are looked up, so
  genres, decades, moods and lyric words are joins.

Each endpoint is a handful of SQL queries (aggregates, window functions for streaks, gaps and telepathy, `QUALIFY` for
"the top song of each…"); Python only shapes the small results into JSON. DuckDB runs queries on all cores and outside
Python's lock, so the page's requests really run side by side.

**Indexes.** The plays are stored sorted by time, so a time frame is a range DuckDB finds from each block's min/max
values (zone maps) without an index. Looking up one song's or artist's plays (the detail popup) uses an ART index on the
song id. The per-song tables have `(artist, title)` as their primary key, which DuckDB also keeps as an ART index.

## Good to know

- One server per `music.duckdb`: a second one on the same file stops with a message (use `--db` for another file).
- Stopping the server (Ctrl+C, closing the window) writes everything into the file. To start over, stop the server and
  delete `music.duckdb`; the exports are read again and the old JSON caches imported again if they're still there.
- `LOADER_VERSION` in `server.py` goes up whenever the export readers change, so old datasets are read again rather
  than reused with outdated rules.
