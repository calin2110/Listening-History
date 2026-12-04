# 🎮 Games

The rules of every game in **Play a game** (Higher or lower, Name that tune, Who played it more?, Song bracket,
Guess the month, Which came first?), of **🎵 Hitster** and of the **🎰 Rediscover roulette**. Each of them has a
**📜 Rules** button in its top bar that shows the same rules, and a **🔊** button for the sound effects. The
Lyrics Arena has its own page: [lyrics-arena.md](lyrics-arena.md).

All games use the people and the time frame picked on the main page. Best scores are kept in this browser.

- [Effects and sound](#effects-and-sound)
- [Higher or lower](#higher-or-lower)
- [Name that tune](#name-that-tune)
- [Who played it more?](#who-played-it-more)
- [Song bracket](#song-bracket)
- [Guess the month](#guess-the-month)
- [Which came first?](#which-came-first)
- [Hitster](#hitster)
- [Rediscover roulette](#rediscover-roulette)
- [For developers](#for-developers)

## Effects and sound

The games borrow the Lyrics Arena's Hearthstone feel:

- **Rarities.** Reveals are rated like Hearthstone cards: **Rare** (blue sparks and a ring), **Epic** (purple, two
  rings, a callout) and **Legendary** (gold: the card charges up and shakes, then explodes with rays, a flash, a boom
  and a callout). What counts as rare depends on the game, below.
- **Streaks.** Answers in a row climb four tiers, shown in a badge above the game that changes colour:

  | In a row | Tier |
  | --- | --- |
  | 3 | 🔥 On fire (blue) |
  | 5 | ⚡ Unstoppable (purple) |
  | 8 | 👑 Legendary (gold, glowing) |
  | 12 | 🌌 Godlike (rainbow) |

  Reaching a tier calls it out with sparks and a longer run of notes.
- **Points** float up as "+1", "+6"… from the score.
- **Wrong answers** shake and buzz; a lost run gets a falling "game over" tune.
- **Endings.** The final score rolls up like a slot machine. A new best score, a perfect game or a Legendary run
  ends in gold confetti and a fanfare.
- **Sound.** All sounds are made in the browser (no files). 🔊 in a game's top bar turns them off and on for all the
  games, Hitster and the roulette at once; the song clips themselves keep playing.
- **Reduce motion.** With "reduce motion" on in the system settings nothing moves or explodes: numbers land at once,
  reveals happen at once, only the sounds stay.

## Higher or lower

How long can you keep guessing whether the next song was played more or less?

**Setup.** *Whose plays?* One person, or everyone selected together (their plays added up). The songs are that
choice's top 200 in the time frame, shuffled.

**A turn.**

1. The left card shows a song and how many times it was played. The right card shows another song; its count is a
   face-down tile with a gold "?".
2. Guess **▲ More plays** or **▼ Fewer plays** (keys: ↑ and ↓).
3. A drumroll, the tile flips and the count rolls up. The meter under the cards shows the left song's count as a mark
   and the right one's as a bar, so you see it pass the mark or stop short.
4. **Right**: +1 to your streak, and the right card slides over to become the next left card (**Next song**, or
   Enter). Exactly the same count also counts as right. **Wrong**: the streak is over, unless you have a shield.

**How close was it?** The closer the two counts, the rarer the reveal. The frequencies are for two random songs of a
top 200 (measured on Calin's and Dominik's histories):

| The two counts | Reveal | How often |
| --- | --- | --- |
| more than 15% apart | Common | about 7 in 10 |
| within 15% | **Rare** | about 1 in 5 |
| within 5% | **Epic**, "Close call!" (charges up a little) | about 1 in 12 |
| within 1%, or a tie | **Legendary**, "Photo finish!" (charges up, gold explosion) | about 1 in 40 |

**🛡️ Shields.**

- You earn a shield at every 5 in a row (5, 10, 15…), and one for every photo finish you call right.
- You can hold 2 at most; the two slots are next to your streak.
- A wrong answer with a shield breaks the shield instead of ending the run: your streak doesn't grow, but it goes on
  with the next song.

**Score.** The number of right answers in the run. The best is kept for each person (and for everyone together);
beating it calls out "New best!". If you get through all 200 songs, the run is cleared.

## Name that tune

Heardle style: name the song from the shortest possible clip.

**Setup.** *Whose songs?* One person, or everyone together. *From the top* 100, 200, 300 or 500 songs of the time
frame. Songs from your last few games go to the back of the line, so they don't come straight back. A game is 10
songs, each by a different band; songs without a preview clip are skipped automatically.

**A round.**

1. ▶ plays the clip, starting where the song gets audible (silent intros are skipped). Replay it as often as you like.
2. The clip grows after every miss or skip: 0.1 s → 0.2 s → 0.5 s → 1 s → 2 s → 5 s.
3. Type the title. Suggestions come from your top 500. Typos are forgiven (about one letter in five), and "feat. …",
   "- Remastered", "(Live)", "&"/"and" and a leading "The" don't matter. "Artist - Title" works too.
4. A wrong guess or a skip moves to the next clip and plays it at once. After the 5 s clip, a miss loses the song.
5. The song is revealed and plays for 30 s.

**Points.**

| Got it at | 0.1 s | 0.2 s | 0.5 s | 1 s | 2 s | 5 s |
| --- | --- | --- | --- | --- | --- | --- |
| Points | 6 | 5 | 4 | 3 | 2 | 1 |
| Reveal | **Legendary** "Insane!" | **Epic** "Incredible!" | **Epic** "Great ear!" | **Rare** "Nice!" | **Rare** "Got it!" | "Phew!" |

The best game is 60 points. Songs named in a row climb the streak tiers. At the end you get a grid to share: 🟩 the
clip you got it on, 🟥 the ones before, ⬜ the ones you didn't need, ⬛ a missed song.

## Who played it more?

For two or more people.

- Songs everyone selected has played, from the shared top 200 of the time frame, and only songs with one clear winner
  (no ties). Up to 10 rounds.
- Pick the person who played the song more. Everyone's count rolls up as a bar in their colour; the winner gets a 👑.
- 1 point for every right pick. Top two counts within 5%: **Epic** "Close call!"; within 1%: **Legendary** "Photo finish!".
- Right picks in a row climb the streak tiers. 10 out of 10 is perfect. The best is kept for each group of people.

## Song bracket

Your top songs fight it out, March Madness style. There are no wrong answers.

- The top 16 songs of the time frame (8 or 4 if there are fewer), seeded by rank: 1 v 16, 8 v 9, 5 v 12, 4 v 13…, so
  the favourites meet late.
- Tap the song you like more: it lights up and goes through, the other one drops out. Rounds: round of 16,
  quarter-finals, semi-finals, final; each new round is announced, and dots show the matches left in it.
- **Upset!** (Epic) when a song seeded 4 or more places lower knocks out a higher seed.
- The champion charges up and explodes in gold. Each person's champion is kept in this browser, and the final screen
  shows the others' (🤝 when two of you crowned the same song).

## Guess the month

- You see the top 5 songs of a month. Which month was it?
- Months come from the time frame (at least 4 months with listening are needed); with everyone together, any month
  someone listened in.
- 4 options, one right. 1 point for each right answer, 5 rounds. A wrong answer makes the right month glow.
- Right answers in a row climb the streak tiers; 5 out of 5 is perfect.

## Which came first?

- Four songs from your top 300 of the time frame, first played at least a month apart from each other.
- Tap them oldest first; each tap stamps a number on the card. **Undo** takes back the last tap.
- When all four are numbered, the verdicts land one by one in the order you tapped: green in the right place, red
  not, with the date of the first play.
- 1 point for every card in the right place: 4 per round, 20 in a game of 5 rounds. All four right is a **Perfect
  order!** (Epic), and perfect rounds count towards the streak tiers.

## Hitster

Hear a song, then place it on your timeline of release years.

**Setup.**

- Songs shared by the people selected on the main page (at least two), with a preview clip. Every song in a game has
  a different release year, and only one song per album can come up.
- **Solo**: build one timeline. **2 players**: take turns, each with your own timeline.
- **Cards to win**: 2 to 25 (10 by default). Everyone starts with the same starting card, which anchors the timeline
  and doesn't count.

**A turn.**

1. ▶ plays the mystery song (the "?" pulses while it plays). No title, artist, cover or year until you place it.
2. Tap the gap where it belongs: before, between or after the cards on your timeline.
3. A drumroll, and the year spins like a slot reel before it lands. If it fits the gap (the same year as a neighbour
   counts), you keep the card and it lights up in your timeline; a card from the same year as its neighbour is called
   out as **Same year!** (Epic). If not, it's gone, and a red ghost card shows where it belonged.
4. In 2-player mode the turn passes, right or wrong.

**Difficulty.**

| Level | Snippet | Plays | Songs |
| --- | --- | --- | --- |
| Easy | 20 s | unlimited | widely spaced years, popular songs |
| Medium | 15 s | 3 | balanced years, normal song weighting |
| Hard | 10 s | 2 | nearby years, less-played songs |
| Expert | 6 s | 1 | tightly clustered years, obscure songs |

**Winning.** The first to keep the target number of cards wins (solo: you finish the timeline), with confetti and a
fanfare. Placements in a row climb the streak tiers.

## Rediscover roulette

- The wheel holds songs with 8 or more plays that then went quiet for over a year.
- 🎰 spins it: covers fly past, ticking, and slow down until one lands. The longer it was forgotten, the rarer the
  landing: **Rare** under 3 years, **Epic** "Long lost!" from 3 years, **Legendary** "Buried treasure!" from 5 years.
- ▶ Preview plays it, *Open song* shows its full history. Spin as often as you like; there's no score.

## For developers

- `web/fx.js` has the shared effects: `fxPlay(name)` for the synthesised sounds (`FX_SFX`), `fxBurst`, `fxCallout`,
  `fxFloat`, `fxShake`, `fxPulse`, `fxConfetti`, `fxCountUp`, `fxRoll`, the streak tiers (`FX_TIERS`, `fxStreak`,
  `fxStreakBadge`), `fxCloseness` for the close-call rarity and `fxFinal` for end screens. The overlay for the sparks
  lives inside the open dialog, since dialogs sit in the browser's top layer. The sound setting is kept in
  `localStorage` (`music-stats-game-sound`).
- `web/rules.js` has the rules text (`GAME_RULES`) and the 📜 panel; a dialog gets one with a
  `data-rules="game|hitster|roulette"` button. The text reads numbers like the clip lengths, the shield rule and
  Hitster's difficulty levels from the game code, so it stays right when they change.
- Tuning: `HILO_SHIELD_EVERY` and `HILO_SHIELD_MAX` (fun.js), `TUNE_CALLS` (more.js), `FX_TIERS` and the thresholds in
  `fxCloseness` (fx.js).
