# Year in review

**🎁 Year in review** (next to "Play your recap") tells one calendar year of listening as a story of full-screen
slides, in the style of Spotify Wrapped 2026: an intro track, minutes listened, top genres, listening age, moods, a
time capsule, discoveries, top artists as trading cards, the top song's journey, the top 10 and the top 100 songs,
ending on a summary card. Music plays the whole way through, and the topographic map behind the slides moves with it.

## Picking a review

The start screen lists:

- **Every calendar year** with listening, newest first. The current year says "so far" until the history reaches 31 December.
- **First 5 years**: the first five calendar years of the history (Calin 2018–2022, Dominik 2016–2020).
- **10 years**: the last ten calendar years (2017–2026).

With more than one person selected on the page, you also pick whose review it is, or **Together** for everyone's plays
at once. The review counts plays of 30 seconds or more when "Ignore plays under 30 seconds" is on. Years are local
calendar years, in each play's own time zone.

## Ranking by points, time or plays

The top songs and artists are ranked by **F1 points** by default (see below). You can switch to **Minutes** (time
listened) or **Plays** (times played): plain totals over the period, where most wins.

The switch is on the start screen ("Rank the top songs by"), and at the top of the artist cards, top 10 and top 100
slides. Switching mid-story reloads the review and stays on the same slide. Everything that picks a "top" song or
artist then follows your choice:

- the top 10 and top 100 songs and the top 10 artists
- the #1 artist and the #1 song's journey
- the time capsule and the time machine
- the best new artist

The page remembers your choice. The top 10 slide also says which song would have won under the other two rankings,
when that's a different song.

## The top 100

The top 100 slide rolls up from #100 to #1 like film credits. The top 3 are large, the top 10 are numbered in colour,
and labels mark 11–25, 26–50 and 51–100. Each song shows the number it's ranked by: its points, minutes or plays.

Scrolling the list yourself stops the roll, and the story then stays on the slide until you tap outside the list or
press →. **↗ Share** on this slide makes a tall poster of all 100 songs in two columns instead of a picture of the
screen.

## Watching

- Tap the right two thirds (or press →) to go on, and the left third (or ←) to go back.
- Hold the slide (or press Space) to pause. Pausing stops the timer, the animations and the music.
- 🔊 mutes the music.
- **↗ Share** on every slide turns it into a picture without the buttons, plus a small "Year in review" mark. On a
  phone that opens the share sheet; on a computer the picture is downloaded.

Each slide plays a song that fits it:

| Slide | Song |
|---|---|
| Intro | The first song of the period |
| Genres | The #1 genre's most played song |
| Listening age | The most played song from your sweet-spot years |
| Moods | The top mood's anthem |
| Time capsule | The newest year's favourite |
| Discoveries | The new artist's top song |
| Artists | The #1 artist's top song |
| Journey and top 10 | The #1 song |
| Top 100 | The #2 song |

The clips crossfade. When a clip ends, the next top song takes over. A song without a preview clip leaves the
previous one playing.

## How the top songs and artists are ranked

Raw play counts reward binges: a song played 200 times in one weekend and never again would beat a song you loved all
year. So the review ranks songs like a Formula 1 season:

1. **Every week is a race.** In each week, Monday to Sunday, the songs are ranked by how many times you played them.
   A week that runs over New Year counts as two races, one in each year.
2. **The top 10 score points**: 25, 18, 15, 12, 10, 8, 6, 4, 2, 1. Songs tied on plays share the points of the places
   they tie for. For example, two songs tied for first each get (25 + 18) / 2.
3. **Bigger races count more.** The points are multiplied by the race's weight:

   weight = log₂(1 + contested plays)

   contested plays = the week's plays − (the leader's plays − the runner-up's plays)

   A runaway leader's lead doesn't make the race bigger; only plays that were actually fighting do. The log stops one
   huge week from outweighing many normal ones.
4. **The season's points** are the sum over all weeks of the period. Most points wins; total plays, then the earliest
   play, break ties.

Artists race the same way, each week by the plays of all their songs.

What that does:

- **The 200-in-a-row binge can't win.** It takes one race. Since its lead doesn't count toward the weight, the race is
  small unless other songs were fighting too.
- **A battle beats a solo.** Take a week of mostly one song with X plays: it wins with almost nothing contested, so
  25 × log₂(1 + few). Now take a week where two songs both had X plays: each gets 21.5 × log₂(1 + 2X + …), and both
  score more than the lone song did.
- **Second and third count.** A song that's on the podium every week can beat one that won a few weeks and then
  vanished, just as in F1.

The top songs slide shows each song's receipt: points, wins (weeks at #1), podiums (top 3) and plays. With Minutes or
Plays it shows the minutes, plays and weeks at #1 instead. The **?** next to the ranking switch explains all this in
short.

## The other numbers

| Number | How it's worked out |
|---|---|
| Minutes | All counted listening in the period, compared with the year before (for one year). |
| Top genres | The 5 genres with the most listening time, among the songs whose genre is known from music info. The slide says how much of the listening that covers when it's under 60%. |
| Listening age | Taken from the "reminiscence bump": people love the music of their late teens most. Find the 5 release years you listened to most, by time, centred on a peak year. Your listening age is the review's last year − peak + 17: you listen like someone who was 17 then. Compared with the year before. It needs at least an hour of songs with known release years. |
| Moods | The mood mix of the lyrics you heard, weighted by plays (see the Moods tab), with each top mood's most played song. The calendar shows each month's mood: the one that month had the most of compared with your usual mix, so the calendar isn't just your top mood twelve times. |
| Time capsule | For each of the last 10 release years, ending with the review's last year (2017–2026 for 2026), the song released that year with the most points in this period (then the most plays; at least 2 plays). |
| Discoveries | Artists first played in this period (by the people in the review), and the one with the most points. Shown for single years. |
| Biggest day | The day with the most listening, and its most played song. |
| Top song's journey | The #1 song's plays week by week, marking the weeks it won or reached the podium. |
| Time machine | For 5 and 10 years: each year's #1 song and #1 artist, by that year's points. |
| Your year as a book | A title from the top mood and genre, e.g. "The Heartbreak of Metal". |

## API

`GET /api/wrapped?people=0&year=2026&span=1&minplay=30&rank=points` returns everything the slides show for the
calendar years `year − span + 1` to `year`:

- `songs` is the top 100.
- `artists` is the top 10.
- `kings` is the #1 song under each of the three rankings.

`span` is 1–20. `rank` is `points` (the default), `minutes` or `plays`. Results are cached until the music info or lyrics analyses change.