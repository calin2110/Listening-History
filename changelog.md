# Changelog

Every future feature or behavior change must add a brief one-line entry here.

## 2026-12-04

- Top 100 — The year in review ends with your top 100 songs, rolling up from #100 to #1 like credits, scrollable, and shared as a two-column poster.
- Ranking switch — The year in review ranks by F1 points, time listened or times played, chosen on the start screen or the ranking slides and remembered.
- Year in review — Wrapped-style story for any calendar year, the first 5 years or the last 10. It covers the intro track, minutes, top genres, listening age, moods, time capsule, discoveries, artist trading cards, the top song's journey, the top 10 and a summary card, with music, a share button on every slide and a contour map that moves with the sound.
- Season points — The year in review ranks songs and artists by weekly races scoring 25-18-15-12-10-8-6-4-2-1, weighted by log₂(1 + contested plays), so a one-week binge can't win the year.

## 2026-11-22

- Arena lines, two numbers — The drafter sets both how many lines the guesser sees at first and how many in all; the points step down only with the extra lines (6 → 4 → 2 with two extra).
- Arena hum −1 — Humming costs 1 point again instead of half; after the hum there are no more lines, no wrong guesses and no power-ups: the guesser names it or gives up.
- Arena power-ups — Fifty-fifty and the song clip (Snippet) are removed as too strong; saved runs drop them.
- Arena variety — Songs drafted for a guesser in earlier runs aren't offered to them again and songs offered in their last three runs come up less, with "Forget earlier runs" on the start screen.

## 2026-11-21

- Name that tune bands — A game never plays two songs by the same band.
- Arena lines — The drafter sets how many lines (1–6) the guesser can get for each song, shown one at a time, and the song is worth less with every line in even steps from the floor's top score (6 → 4 → 2 over three lines); the sheet shows each line's points.
- Arena guesses — Each song has 3 guesses shown as hearts; wrong guesses cost no points, the third one loses the song, and "last guess", "Last line" and "Last song" are flagged on screen.
- Arena hum — The presenter can hum at any time, once per song: the song is then worth half and no more lines come; skipping or giving up while the hum is still possible asks "Are you sure you want to skip?".
- Arena power-ups — Hum it is now the 1-second Snippet, and it, Who sings?, Liner notes, Initials and Chorus come instead of the next line; Fifty-fifty is one pick; new Word count, Memory lane and Warm or cold.

## 2026-11-19

- DuckDB backend — The stats are SQL queries over a DuckDB table of every play with its local day, hour and song, artist and album ids worked out once; a first page load went from about 19 s to 3 s and a new time frame from 5.6 s to 1.5 s (needs `pip install duckdb`).
- Faster start — Each person's exports are read once into music.duckdb and reused only while the files are byte for byte the same (a SHA-256 of their contents, never the name), so a restart takes about 3 s instead of 12.
- Per-song lookups by full name — Lyrics, lyric analyses, music info and cover links are stored per artist and full song title as written in the history instead of under the shortened song key; the old JSON caches are imported automatically.
- Clean stop — Ctrl+C, closing the window or a kill saves music.duckdb completely, and a stored history whose plays don't all add up is read from the files again.

## 2026-11-17

- Game effects — The games, Hitster and the roulette get Hearthstone-style reveals (rarity sparks, charge-ups, callouts), streak tiers, floating points, rolling scores, confetti and synthesised sounds with a 🔊 switch; nothing moves with "reduce motion" on.
- Higher or lower — The hidden count is a face-down tile that flips and rolls up against a meter, close calls are rated Rare/Epic/Legendary, and shields (one every 5 in a row or per photo finish, two at most) save a run from one miss; ↑/↓/Enter work as keys.
- Game rules — Every game, Hitster and the roulette have a 📜 Rules panel, written up in docs/games.md.
- Hitster reveal — The year spins like a slot reel, the new card lights up in the timeline and a missed card shows as a ghost where it belonged.
- Which came first — The verdicts land one by one in the order you tapped.
- Name that tune fix — Switching to another game while clips are still loading no longer replaces that game with a clip error.
- Games on phones — The game tabs scroll inside their strip instead of making the whole dialog scroll sideways.

## 2026-11-16

- Hum for a point — Once all the hint lines are out, the presenter can hum the song; guessing it then is worth one point less (on screen and on the lyric sheet).
- Arena blessings — Each draft starts with a choice of three blessings, one of them with a price, like Neow in Slay the Spire.
- Hidden floor order — The Arena's floors come in a shuffled, hidden order; a pack's floor shows once you pick from it, or with the Spyglass, Compass or Second sight.
- Power-up hand — Power-ups are kept as clickable icons, treasures come after every fifth of the draft with one draft and one guessing power-up each, and there are new ones (Spyglass, Compass, Polished gem, Liner notes, Chorus, Fifty-fifty, Second chance).

## 2026-11-15

- Lyrics Arena — Adds a roguelike draft for Guess the Lyrics: themed packs of 3–5 songs over Easy, Medium, Hard and Impossible floors, with refreshes, rarities, treasure, events, a boss pack, power-ups and a scored guessing game (docs/lyrics-arena.md).
- Lyric language check — Classifies cached lyrics as English, another language, mixed or instrumental so the Arena only offers English songs.
- Arena blocklist — Lets a drafter leave a song or a whole artist out of every future draft.
- Prioritised lyric lookups — Fetches lyrics for the songs the Arena may offer before the rest of the background scan.
- Arena reveals — Packs are dealt face down and turn over one by one, with Hearthstone-style bursts and sounds for rare, epic and legendary cards (🔊 mutes them).
- Guesser-first drafts — The Arena's song order, years, recency, stories and rarity now come from the guesser's history, and songs the guesser never played are offered 6–7 times less often.
- Faster Arena start — The server prepares the Arena in the background once the page has loaded, both directions of a duel share one pass over the plays, and the page loads the songs as soon as the Arena opens.
- Cleaner Arena titles — Arena cards leave "(feat. …)", "- Live at …" and remix or version suffixes out of song titles.
- Songs you both know — The Arena only offers songs both players played at least 3 times, and on the easier floors favours the drafter's favourites.
- Easier Arena floors — Each floor now needs roughly three times as many plays from the guesser (Easy ~90+, Medium ~30+, Hard ~10+, Impossible ~3+), and songs the guesser barely knows are left out.
- Arena lyric sheets — The drafter chooses each song's lyric lines right after picking it, and every finished deck becomes a lyric sheet (lines, hints, answer, points) to write on paper, copy or print; playing on screen is now optional.

## 2026-11-13

- Games for everyone together — Name That Tune, Higher or Lower, Song Bracket, Guess the Month and Which Came First can use the shared entropy ranking of everyone selected (e.g. Calin + Dominik).
- Audible snippets — Name That Tune and Hitster skip silent or fading intros so every snippet starts where the song can be heard.

## 2026-11-09

- Hitster — Adds solo and two-player release-timeline games using 20-second previews weighted toward songs popular with every listener.
- Hitster preview playback — Fetches and decodes clips through the same Web Audio path as Name That Tune.
- Hitster card goal — Plays to 10 kept cards by default and lets players choose any goal from 2 to 25.
- Hitster album de-duplication — Limits each game pool to one song per artist and album.
- Hitster year distribution — Uses each release year once and samples years before selecting their songs.
- Hitster difficulty — Adds Easy, Medium, Hard, and Expert presets for year spacing, song obscurity, snippet length, and replays.
- Original release years — Corrects known misleading library tags and lets fresh catalog metadata replace stale values.

## 2026-10-21

- Song, album, and artist streak records — Shows one listening-time winner for consecutive plays, a day, a week, or a month.
- Streak period tabs — Switches between consecutive, daily, weekly, and monthly records.

## 2026-10-17

- Faster insights — Loads independent insight sections concurrently so quick results appear first.

## 2026-10-16

- Unusual sessions — Finds listening sessions that differ sharply from normal habits.
- Listening extras — Adds artist A–Z, title moods, one-hit wonders, telepathy, and most-in-sync days.
- Rediscover roulette — Picks a formerly loved song that has not been played for over a year.
- Which Came First — Challenges players to order songs by when they first heard them.

## 2026-10-14

- Versus mode — Compares two people's history with one artist across songs, totals, streaks, and timelines.

## 2026-10-12

- Concert preparation — Tracks concerts and builds spoiler-free prep lists from listening history and popular songs.
- Expandable insight lists — Reveals additional results without overwhelming the initial view.
- One-song cap — Limits rankings to one song per album or artist.
- Artist focus — Restricts all statistics to a selected group of artists.

## 2026-10-11

- Album insights — Shows complete listens, start-to-finish sessions, deep cuts, one-song albums, and ownership twists.
- Hidden artists — Excludes selected artists from all rankings and statistics.
- Insight prefetching — Loads insight data in the background so the panel opens faster.

## 2026-10-10

- Name That Tune improvements — Adds selectable top-song pools and avoids recently repeated clips.
- Name That Tune — Guesses songs from progressively longer preview clips.
- Song Bracket — Pits top songs against each other until one winner remains.
- Guess the Month — Identifies a month from its leading songs.
- Listening sessions — Summarizes session lengths, openers, closers, and longest sessions.
- Calendar habits — Breaks listening down by season, weekday, Friday night, and Christmas activity.
- Playback habits — Compares chosen, queued, shuffled, and autoplayed music across devices.
- Travel listening — Highlights music played away from the usual location.
- Love-hate songs — Finds frequently played songs that are also skipped often.
- Music profile — Summarizes genres, decades, nostalgia, song lengths, and listening milestones.
- Awards night — Turns standout listening statistics into shareable awards.
- Around the clock — Shows hourly listening and signature music for each three-hour daypart.
- Time travel — Finds comebacks, steady favorites, flings, slow burners, anniversaries, and who discovered songs first.
- Listening personality — Adds badges, biggest days, top music, streaks, and period-by-period eras.
- Recaps — Presents personal or shared listening highlights as an animated slideshow.
- Higher or Lower — Guesses whether one song has more plays than another.
- Who Played It More — Guesses which person listened to a shared song more.
- Apple Music import — Reads Apple Music activity, library, and daily-history exports alongside Spotify and Tidal.

## 2026-10-05

- Insight dashboard — Adds taste compatibility, streaks, listening-time heatmaps, and location summaries.
- Detail views — Shows timelines, per-person totals, lyrics, and top tracks for songs, artists, and albums.
- Discovery views — Adds rediscovery and person-difference rankings with skip and trend sorting.
- Playlist copy — Copies the current top 50 songs as a playlist-ready text list.

## 2026-10-04

- Multiple people — Imports separate histories and compares them with filters, weights, and shared-score formulas.

## 2026-09-28

- Listening dashboard — Imports Spotify and Tidal history and ranks songs with search, date, service, and duration filters.
- Artwork and lyrics — Looks up and caches cover images and song lyrics for detail viewing.
- Decay scoring — Weights recent listening more heavily with a configurable half-life.