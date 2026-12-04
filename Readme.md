# Listening History

A local web app for exploring and comparing Calin's and Dominik's Spotify, Tidal, and Apple Music listening histories. It provides rankings, listening insights, shared-taste comparisons, games, concert preparation, and other music statistics.

It needs [DuckDB](https://duckdb.org) (once: `pip install duckdb`). With the `calin` and `dominik` input folders
present, launch it from the repository root:

```bash
python server.py --person Calin ./calin --person Dominik ./dominik --open
```

The histories are loaded locally, the server starts on `http://127.0.0.1:8000`, and the app opens in the default browser.

## Data and speed

Everything is kept in `music.duckdb`: each person's exports are read once and reused as long as the files are the very
same (checked by their contents, never by the name), and lyrics, music info and covers are stored per song under the
artist and full song title. The stats are SQL queries, so the page loads in a few seconds. Details:
[docs/database.md](docs/database.md).

## Year in review

**🎁 Year in review** tells a year of listening as Wrapped-style slides with music: minutes, top genres, listening
age, moods, top artists, the top 10 and the top 100 songs, each slide shareable as a picture. Pick any year, the
first 5 years or the last 10. Top songs are ranked like a Formula 1 season (weekly races, 25-18-15… points), so a
one-week binge can't win the year, or switch to time listened or times played. Details and the formula: [docs/year-in-review.md](docs/year-in-review.md).

## Lyrics Arena

**🏟️ Lyrics Arena** (above Insights) is a draft for "Guess the lyrics": each of you builds a deck of songs for the
other from themed packs, floor by floor from Easy to Impossible, then you take turns guessing songs from lyric lines.
It only offers English songs with known lyrics, which the server fetches in the background, so leave it running
for a while the first time. Rules and details: [docs/lyrics-arena.md](docs/lyrics-arena.md).

## Games

**Play a game** has Higher or lower, Name that tune, Who played it more?, Song bracket, Guess the month and Which came
first?; **🎵 Hitster** and the **🎰 Rediscover roulette** have their own buttons. Reveals burst open in Hearthstone
rarities, streaks climb tiers, and every game has a **📜 Rules** button and a **🔊** sound switch. Full rules:
[docs/games.md](docs/games.md).