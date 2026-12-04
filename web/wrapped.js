"use strict";
// Year in review: one calendar year (or the first 5, or 10 of them) told as a story of full-screen
// slides, with music. Top songs and artists come ranked by season points (see docs/year-in-review.md):
// every week is a race and the top 10 score 25, 18, 15, … points, so one binge week can't win the year.
// Every slide can be shared as an image; behind the slides runs a topographic map that moves with the music.

const WR_THEMES = {   // background, text, accent, contour lines
  lime:   ["#c8f53c", "#0c0c0c", "#0c0c0c", "rgba(12,12,12,.2)"],
  ink:    ["#0c0c0c", "#f3efe4", "#ff5b2e", "rgba(243,239,228,.14)"],
  coral:  ["#ff5b2e", "#140b08", "#140b08", "rgba(20,11,8,.2)"],
  violet: ["#5a3cff", "#f6f2ff", "#c8f53c", "rgba(246,242,255,.2)"],
  cream:  ["#f2ece0", "#111111", "#5a3cff", "rgba(17,17,17,.13)"],
  teal:   ["#0d5c55", "#e9fff7", "#c8f53c", "rgba(233,255,247,.17)"],
  pink:   ["#ff92c9", "#1b0a13", "#1b0a13", "rgba(27,10,19,.18)"],
  blue:   ["#1a3cff", "#ffffff", "#ff92c9", "rgba(255,255,255,.2)"],
};
// how the top songs and artists are ranked: [id, name, short name]
const WR_RANKS = [["points", "F1 points", "Points"], ["minutes", "Time listened", "Minutes"], ["plays", "Times played", "Plays"]];
const WR_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const wr = {pids: [], year: 0, span: 1, d: null, slides: [], i: 0, timer: null, left: 0, started: 0, paused: false,
            muted: false, audio: [], cur: 0, key: null, playlist: [], ctx: null, an: null, level: 0, raf: 0,
            theme: WR_THEMES.ink, holdT: null, held: false, req: 0, stay: false, rank: "points"};
try { wr.rank = WR_RANKS.some(r => r[0] === localStorage.getItem("music-stats-wrapped-rank"))
  ? localStorage.getItem("music-stats-wrapped-rank") : "points"; } catch { /* no storage */ }
const wrRankName = () => WR_RANKS.find(r => r[0] === wr.rank)[1];
const wrPhrase = name => name.startsWith("F1") ? name : name.toLowerCase();      // "F1 points", "time listened"
const wrRankBar = () => `<div class="wr-rank wr-ui" role="group" aria-label="Rank by">${WR_RANKS.map(([k, name, short]) =>
  `<button type="button" data-wr-rank="${k}" title="${name}" aria-pressed="${wr.rank === k}">${short}</button>`).join("")}</div>`;
const wrRankTools = () => `<div class="wr-tools-row">${wrRankBar()}<button type="button" class="wr-how q wr-ui" data-wr-how
  aria-label="How the ranking works" title="How the ranking works">?</button></div>`;

// ------------------------------------------------------------- periods --
function wrYears(pids) {
  const ps = pids.map(p => META.people[p]).filter(p => p?.first);
  if (!ps.length) return null;
  return {first: Math.min(...ps.map(p => +p.first.slice(0, 4))), last: Math.max(...ps.map(p => +p.last.slice(0, 4))),
          lastDay: ps.map(p => p.last).sort().pop()};
}
function wrPeriods(pids) {
  const r = wrYears(pids);
  if (!r) return [];
  const out = [];
  if (r.last - r.first >= 4) out.push({year: r.first + 4, span: 5, label: "First 5 years", sub: `${r.first}–${r.first + 4}`});
  if (r.last - r.first >= 5) out.push({year: r.last, span: 10, label: "10 years", sub: `${r.last - 9}–${r.last}`});
  for (let y = r.last; y >= r.first; y--)
    out.push({year: y, span: 1, label: String(y), sub: y === r.last && !r.lastDay.endsWith("12-31") ? "so far" : ""});
  return out;
}
const wrWho = pids => pids.length > 1 ? listNames(pids) : pname(pids[0]);
const wrTitle = (year, span) => span === 1 ? String(year) : `${year - span + 1}–${year}`;

// --------------------------------------------------------------- menu --
function wrOpen() {
  const dlg = $("wr");
  if (!dlg.open) dlg.showModal();
  if (!wr.pids.length || !wr.pids.every(p => state.people.includes(p))) wr.pids = [state.people[0]];
  wrStopStory();
  wrMenu();
  wrTopoStart();
}
function wrMenu() {
  wrSetTheme("ink");
  $("wr-bars").innerHTML = "";
  $("wr-frame").classList.add("menu");
  const who = state.people.length > 1
    ? `<div class="wr-who" role="group" aria-label="Whose year">${state.people.map(p => `<button type="button" data-wr-who="${p}"
        aria-pressed="${wr.pids.length === 1 && wr.pids[0] === p}">${esc(pname(p))}</button>`).join("")}
        <button type="button" data-wr-who="all" aria-pressed="${wr.pids.length > 1}">Together</button></div>` : "";
  const periods = wrPeriods(wr.pids);
  $("wr-stage").innerHTML = `<section class="wr-slide wr-menu">
    <p class="wr-eyebrow a" style="--d:0">${esc(wrWho(wr.pids))}</p>
    <h2 class="wr-mega a" style="--d:1">Year in<br>review</h2>
    ${who}
    <div class="wr-rank-menu a" style="--d:1.2"><small>Rank the top songs by</small>${wrRankBar()}</div>
    <div class="wr-periods">${periods.map((p, k) => `<button type="button" class="a${p.span > 1 ? " multi" : ""}" style="--d:${(1.4 + k * .15).toFixed(2)}"
      data-wr-year="${p.year}" data-wr-span="${p.span}"><b>${esc(p.label)}</b>${p.sub ? `<span>${esc(p.sub)}</span>` : ""}</button>`).join("")}</div>
    <p class="wr-foot a" style="--d:1.6">🎧 Sound on: the review plays your songs.</p></section>`;
}

// ------------------------------------------------------------- loading --
async function wrStart(year, span) {
  wrAudioInit();                                     // inside the click: browsers allow sound from here on
  const req = ++wr.req;
  $("wr-frame").classList.remove("menu");
  wrSetTheme("lime");
  $("wr-stage").innerHTML = `<section class="wr-slide wr-center"><p class="wr-big a">Wrapping up<br>${esc(wrTitle(year, span))}…</p></section>`;
  try {
    Object.assign(wr, {year, span});
    if (await wrLoad(req)) wrGo(0);
  } catch (e) {
    $("wr-stage").innerHTML = `<section class="wr-slide wr-center"><p class="wr-big">Couldn’t load the review.</p>
      <p>${esc(e.message)}</p><button type="button" class="wr-btn" data-wr-menu>Back</button></section>`;
  }
}

// The review of wr.year / wr.span, ranked by wr.rank, as slides. False if something newer was asked for meanwhile.
async function wrLoad(req) {
  const qs = new URLSearchParams({people: wr.pids.join(","), year: wr.year, span: wr.span,
                                  minplay: state.minplay ? 30 : 0, rank: wr.rank});
  const r = await fetch("/api/wrapped?" + qs);
  const d = await r.json();
  if (!r.ok) throw new Error(d.error || r.statusText);
  if (req !== wr.req || !$("wr").open) return false;
  wr.d = d;
  wr.playlist = d.songs.slice(0, 10).map(s => s.key);
  wr.slides = wrBuild(d);
  $("wr-bars").innerHTML = wr.slides.map(() => `<span><i></i></span>`).join("");
  return true;
}
// Switching the ranking reloads the review and stays on the same slide.
async function wrSetRank(rank) {
  if (rank === wr.rank || !WR_RANKS.some(r => r[0] === rank)) return;
  wr.rank = rank;
  try { localStorage.setItem("music-stats-wrapped-rank", rank); } catch { /* no storage */ }
  document.querySelectorAll("#wr [data-wr-rank]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.wrRank === rank)));
  if (!wr.slides.length) return;                     // on the start screen: used when a review starts
  const id = wr.slides[wr.i]?.id, req = ++wr.req;
  wrSetPaused(true);
  $("wr-frame").classList.add("busy");
  try {
    if (await wrLoad(req)) wrGo(Math.max(0, wr.slides.findIndex(s => s.id === id)));
  } catch (e) {
    toast(`Couldn't rank by ${wrPhrase(wrRankName())}: ${e.message}.`);
    wrSetPaused(false);
  } finally {
    $("wr-frame").classList.remove("busy");
  }
}

// -------------------------------------------------------------- slides --
const wrCover = (x, cls = "") => x?.cover_key
  ? `<img class="wr-cover ${cls}" src="/api/cover?k=${enc(x.cover_key)}" alt="" referrerpolicy="no-referrer" onerror="this.style.visibility='hidden'">`
  : `<span class="wr-cover ${cls} none"></span>`;
// a giant number shrinks with its length so it always fits the slide
const wrFit = v => `font-size:min(27cqw, ${(150 / Math.max(2, (+v).toLocaleString().length * .92)).toFixed(1)}cqw)`;
const wrNum = (v, dec = 0) => `<span class="wr-count" data-to="${v}" data-dec="${dec}">${(+v).toLocaleString(undefined, {maximumFractionDigits: dec})}</span>`;
const wrMins = x => `${x.minutes.toLocaleString()} min`;
const wrMetric = x => wr.rank === "minutes" ? wrMins(x) : wr.rank === "plays" ? plural(x.plays, "play") : `${x.points.toLocaleString()} pts`;
const wrAtOne = x => x.wins ? ` · ${plural(x.wins, "week")} at #1` : "";
const wrReceipt = x => wr.rank === "minutes" ? `${wrMins(x)} · ${plural(x.plays, "play")}${wrAtOne(x)}`
  : wr.rank === "plays" ? `${plural(x.plays, "play")} · ${wrMins(x)}${wrAtOne(x)}`
  : `${x.points.toLocaleString()} pts · ${plural(x.wins, "win")} · ${plural(x.podiums, "podium")} · ${plural(x.plays, "play")}`;
const wrA = (k, step = .5) => `class="a" style="--d:${(k * step).toFixed(2)}"`;

function wrBuild(d) {
  const multi = d.span > 1, T = wrTitle(d.year, d.span), who = wrWho(wr.pids), S = [];
  const per = multi ? `in ${T}` : `in ${d.year}`, bump = d.formula.bump;
  if (d.empty) {
    return [{theme: "ink", dur: 6000, html: `<section class="wr-slide wr-center"><p class="wr-big">No listening ${per}.</p>
      <button type="button" class="wr-btn" data-wr-menu>Pick another year</button></section>`}];
  }
  const top = d.songs[0], art = d.artists[0];

  // 1. the very beginning
  S.push({id: "intro", theme: "ink", dur: 8000, song: d.intro.key, share: `How my ${T} in music started`, html: `<section class="wr-slide">
    <p class="wr-eyebrow a" style="--d:0">${esc(who)} · ${multi ? (d.span === 5 ? "the first five years" : "ten years") : "year in review"}</p>
    <h2 class="wr-mega a" style="--d:.6">${multi ? "Let’s go back to the very beginning." : `${d.year}.<br>Let’s start at the very beginning.`}</h2>
    <div class="wr-track a" style="--d:2">${wrCover(d.intro)}<div><small>The first song ${multi ? "of it all" : "of the year"}, ${esc(niceDay(d.intro.day))}</small>
      <b>${esc(d.intro.title)}</b><span>${esc(d.intro.sub)}</span></div></div></section>`});

  // 2. minutes
  const pm = d.prev.minutes, change = pm ? (d.minutes - pm) / pm : null;
  const yearsBars = multi && d.years ? (() => {
    const mx = Math.max(...d.years.map(y => y.minutes)) || 1;
    return `<div class="wr-ybars">${d.years.map((y, k) => `<div ${wrA(k, .15).replace('class="a"', 'class="a grow"')}>
      <i style="height:${(y.minutes / mx * 100).toFixed(1)}%"></i><span>${String(y.year).slice(2)}</span></div>`).join("")}</div>`;
  })() : "";
  S.push({id: "minutes", theme: "lime", dur: 8000, share: `I listened to ${d.minutes.toLocaleString()} minutes of music ${per}`, html: `<section class="wr-slide">
    <p class="wr-eyebrow a" style="--d:0">In ${T} you listened for</p>
    <p class="wr-giant a wipe" style="--d:.4;${wrFit(d.minutes)}">${wrNum(d.minutes)}</p><p class="wr-unit a" style="--d:.8">minutes</p>
    <p class="wr-lead a" style="--d:1.6">That’s ${(d.minutes / 1440).toLocaleString(undefined, {maximumFractionDigits: 1})} days of nonstop music,
      on ${d.days.toLocaleString()} different days${multi ? "" : ` out of ${d.year % 4 ? 365 : 366}`}.</p>
    ${change !== null && !multi ? `<p class="wr-chip a" style="--d:2.4">${change >= 0 ? "▲" : "▼"} ${pct(Math.abs(change))} ${change >= 0 ? "more" : "less"} than ${d.prev.to}</p>` : ""}
    ${yearsBars}
    <div class="wr-stats a" style="--d:2.8"><div><b>${d.plays.toLocaleString()}</b>plays</div><div><b>${d.songs_n.toLocaleString()}</b>songs</div>
      <div><b>${d.artists_n.toLocaleString()}</b>artists</div></div></section>`});

  // 3. genres
  if (d.genres.length) {
    const g0 = d.genres[0], mx = g0.share;
    S.push({id: "genres", theme: "violet", dur: 9000, song: g0.song?.key, share: `My top genres ${per}: ${d.genres.slice(0, 3).map(g => g.genre).join(", ")}`,
      html: `<section class="wr-slide">
      <p class="wr-eyebrow a" style="--d:0">Your top genres</p>
      <h2 class="wr-mega a" style="--d:.4">${esc(g0.genre)}</h2>
      <p class="wr-lead a" style="--d:.9">led the way, out of ${plural(d.genres_n, "genre")} you played ${per}.</p>
      <ol class="wr-genres">${d.genres.map((g, k) => `<li ${wrA(1.4 + k * .35, 1)}><span class="n">${k + 1}</span>
        <span class="g">${esc(g.genre)}</span><span class="bar"><i style="--w:${(g.share / mx * 100).toFixed(1)}%"></i></span>
        <span class="p">${pct(g.share)}</span></li>`).join("")}</ol>
      ${d.genre_coverage < .6 ? `<p class="wr-foot a" style="--d:3">Genres are known for ${pct(d.genre_coverage)} of the listening so far.</p>` : ""}</section>`});
  }

  // 4. listening age
  if (d.age) {
    const a = d.age, pa = d.prev.age;
    S.push({id: "age", theme: "coral", dur: 9000, song: a.song?.key, share: `My listening age ${per}: ${a.age}`, html: `<section class="wr-slide">
      <p class="wr-eyebrow a" style="--d:0">Your listening age</p>
      <p class="wr-giant a wipe" style="--d:.5;${wrFit(a.age)}">${wrNum(a.age)}</p>
      <p class="wr-lead a" style="--d:1.3">You listened like someone who was ${bump} in ${a.peak}: your sweet spot was music from
        <b>${a.from}–${a.to}</b>${a.song ? `, like “${esc(a.song.title)}” by ${esc(a.song.sub)}` : ""}.</p>
      ${pa && !multi ? `<p class="wr-chip a" style="--d:2.2">${pa === a.age ? `Same as in ${d.prev.to}` : `${pa > a.age ? "Younger" : "Older"} than in ${d.prev.to}, when you were ${pa}`}</p>` : ""}
      <p class="wr-foot a" style="--d:2.8">We love the music of our late teens most (the “reminiscence bump”), so: ${d.to} − ${a.peak} + ${bump}.</p></section>`});
  }

  // 5. moods
  const m = d.mood;
  if (m.mix && Object.keys(m.mix).length) {
    const names = Object.fromEntries(m.moods.map(x => [x.id, x]));
    const order = Object.keys(m.mix).sort((x, y) => m.mix[y] - m.mix[x]);
    const m0 = names[order[0]], s0 = m.songs[order[0]], mx = m.mix[order[0]];
    const cal = !multi && m.months.length >= 3 ? `<div class="wr-cal a" style="--d:2.6">${WR_MONTHS.map((mo, k) => {
      const hit = m.months.find(x => +x.month.slice(5) === k + 1);
      return `<div><span>${hit ? names[hit.mood].emoji : "·"}</span><small>${mo}</small></div>`;
    }).join("")}</div><p class="wr-foot a" style="--d:3">Each month’s mood: the one it had more of than your usual.</p>` : "";
    S.push({id: "moods", theme: "pink", dur: 10000, song: s0?.key, share: `My ${T} in music felt like ${m0.name}`, html: `<section class="wr-slide">
      <p class="wr-eyebrow a" style="--d:0">Your listening moods</p>
      <h2 class="wr-mega a" style="--d:.4"><span class="wr-emoji">${m0.emoji}</span> ${esc(m0.name)}</h2>
      <p class="wr-lead a" style="--d:.9">${pct(m.mix[order[0]])} of the lyrics you heard${s0 ? `, with “${esc(s0.title)}” as its anthem` : ""}.</p>
      <div class="wr-moods">${order.map((id, k) => `<div ${wrA(1.2 + k * .2, 1)}><span>${names[id].emoji} ${esc(names[id].name)}</span>
        <span class="bar"><i style="--w:${(m.mix[id] / mx * 100).toFixed(1)}%"></i></span><span class="p">${pct(m.mix[id])}</span></div>`).join("")}</div>
      ${cal}</section>`});
  }

  // 6. the time machine (5 and 10 years): each year's champions
  if (multi && d.years?.length) {
    S.push({id: "machine", theme: "teal", dur: 6000 + d.years.length * 1100, share: `My #1 song of every year, ${T}`, html: `<section class="wr-slide">
      <p class="wr-eyebrow a" style="--d:0">Time machine</p>
      <h2 class="wr-title a" style="--d:.3">Your #1 of every year</h2>
      <ol class="wr-tm">${d.years.map((y, k) => `<li ${wrA(1 + k * .45, 1)}><span class="y">${y.year}</span>${wrCover(y.song)}
        <div><b>${esc(y.song?.title || "—")}</b><span>${esc(y.song?.sub || "")}${y.artist ? ` · top artist ${esc(y.artist.title)}` : ""}</span></div></li>`).join("")}</ol></section>`});
  }

  // 7. a song from every release year
  if (d.release_years.length >= 3) {
    const rel = d.release_years;
    S.push({id: "capsule", theme: "cream", dur: 5000 + rel.length * 900, song: rel[0].song.key, share: `My favourite song from every year, ${rel[rel.length - 1].year}–${rel[0].year}`,
      html: `<section class="wr-slide">
      <p class="wr-eyebrow a" style="--d:0">Time capsule · played ${per}</p>
      <h2 class="wr-title a" style="--d:.3">Your favourite song from every year</h2>
      <ol class="wr-rel">${rel.map((r, k) => `<li ${wrA(1 + k * .4, 1)}><span class="y">${r.year}</span>
        <div><b>${esc(r.song.title)}</b><span>${esc(r.song.sub)}</span></div></li>`).join("")}</ol></section>`});
  }

  // 8. discoveries and the biggest day (one year)
  if (!multi && (d.new_top || d.big_day)) {
    const n = d.new_top, b = d.big_day;
    S.push({id: "discover", theme: "blue", dur: 9000, song: n?.top_song?.key || b?.song?.key, share: n ? `My best new discovery of ${d.year}: ${n.title}` : `My biggest music day of ${d.year}`,
      html: `<section class="wr-slide">
      ${n ? `<p class="wr-eyebrow a" style="--d:0">${d.new_artists.toLocaleString()} artists were new to you</p>
      <p class="wr-lead a" style="--d:.4">The one that stuck:</p>
      <div class="wr-hero a" style="--d:.8">${wrCover(n, "big")}<h2 class="wr-mega">${esc(n.title)}</h2>
        <p>${plural(n.plays, "play")}${n.top_song ? `, most of all “${esc(n.top_song.title)}”` : ""}</p></div>` : ""}
      ${b ? `<div class="wr-day a" style="--d:2.2"><small>Your biggest day</small><b>${esc(niceDay(b.day))}</b>
        <span>${b.minutes.toLocaleString()} minutes${b.song ? `, mostly “${esc(b.song.title)}”` : ""}</span></div>` : ""}</section>`});
  }

  // 9. top artists, as a pack of trading cards
  if (d.artists.length) {
    const five = d.artists.slice(0, 5);
    S.push({id: "cards", theme: "ink", dur: 13000, song: art.top_song?.key, share: `My top artists ${per}: ${five.map(a => a.title).join(", ")}`, html: `<section class="wr-slide">
      <div class="wr-row a" style="--d:0"><p class="wr-eyebrow">Your top artists</p>${wrRankTools()}</div>
      <div class="wr-cards">${five.map((a, k) => `<div class="wr-card${k ? "" : " one"}" style="--k:${k};--flip:${(1.4 + (4 - k) * .75).toFixed(2)}s">
        <div class="in"><div class="back"><span>${k + 1}</span></div>
        <div class="front">${wrCover(a)}<span class="rk">#${k + 1}</span><b>${esc(a.title)}</b>
          <small>${wrMetric(a)}${wr.rank === "points" ? ` · ${plural(a.wins, "win")}` : ""}</small></div></div></div>`).join("")}</div>
      ${d.artists.length > 5 ? `<ol class="wr-rest">${d.artists.slice(5).map((a, k) => `<li ${wrA(5.4 + k * .25, 1)}><span>${k + 6}</span>${esc(a.title)}</li>`).join("")}</ol>` : ""}
</section>`});
    S.push({id: "artist", theme: "violet", dur: 9000, share: `My #1 artist ${per}: ${art.title}`, html: `<section class="wr-slide">
      <p class="wr-eyebrow a" style="--d:0">Your #1 artist</p>
      <div class="wr-hero a" style="--d:.3">${wrCover(art, "big spin")}<h2 class="wr-mega">${esc(art.title)}</h2></div>
      <div class="wr-stats a" style="--d:1.2"><div><b>${wrNum(art.minutes)}</b>minutes</div><div><b>${pct(art.share)}</b>of it all</div>
        <div><b>${art.wins}</b>weeks at #1</div></div>
      ${art.top_song ? `<p class="wr-lead a" style="--d:2">Most of all: “${esc(art.top_song.title)}”.</p>` : ""}
      <p class="wr-foot a" style="--d:2.6">${wrReceipt(art)}, on top in ${art.wins} of the ${art.weeks} weeks you played them.</p></section>`});
  }

  // 10. the top song's season, week by week
  if (top) {
    const j = d.journey, mx = Math.max(...j.map(w => w.plays), 1);
    const w0 = new Date(d.from + "-01-01T00:00"), w1 = new Date(d.to + "-12-31T00:00"), span = w1 - w0 || 1;
    const bars = j.map(w => {
      const x = (new Date(w.week + "T00:00") - w0) / span * 100;
      return `<i class="${w.rank === 1 ? "win" : w.rank <= 3 ? "pod" : ""}" style="left:${Math.max(0, Math.min(99, x)).toFixed(2)}%;--h:${(w.plays / mx * 100).toFixed(1)}%"></i>`;
    }).join("");
    const peak = j.reduce((a, w) => w.plays > a.plays ? w : a, j[0] || {plays: 0});
    S.push({id: "journey", theme: "lime", dur: 10000, song: top.key, share: `My #1 song ${per}: ${top.title} by ${top.sub}`, html: `<section class="wr-slide">
      <p class="wr-eyebrow a" style="--d:0">Your top song’s journey</p>
      <div class="wr-track big a" style="--d:.3">${wrCover(top, "big")}<div><b>${esc(top.title)}</b><span>${esc(top.sub)}</span></div></div>
      <div class="wr-journey a" style="--d:1.2">${bars}<div class="axis">${multi ? `<span>${d.from}</span><span>${d.to}</span>`
        : WR_MONTHS.filter((_, k) => k % 3 === 0).map(x => `<span>${x}</span>`).join("")}</div></div>
      <p class="wr-lead a" style="--d:2">First played ${esc(niceDay(top.first_day))}. #1 in ${plural(top.wins, "week")}, on the podium in ${top.podiums},
        biggest week ${esc(niceDay(peak.week))} with ${plural(peak.plays, "play")}.</p>
      <p class="wr-legend a" style="--d:2.4"><i class="win"></i>#1 that week <i class="pod"></i>top 3 <i></i>played</p></section>`});
  }

  // 11. the top 10 songs, counted down
  if (d.songs.length) {
    const ten = d.songs.slice(0, 10), n = ten.length;
    const alts = WR_RANKS.filter(([k]) => k !== wr.rank && d.kings?.[k] && d.kings[k].key !== top.key)
      .map(([k, name], i) => `${i ? "by" : "By"} ${wrPhrase(name)}, “${esc(d.kings[k].title)}”${i ? "" : " would have won"}`);
    S.push({id: "top10", theme: "coral", dur: 7000 + n * 900, song: top.key, share: `My top songs ${per}: ${d.songs.slice(0, 5).map(s => s.title).join(", ")}`,
      html: `<section class="wr-slide">
      <div class="wr-row a" style="--d:0"><p class="wr-eyebrow">Your top songs</p>${wrRankTools()}</div>
      <ol class="wr-top">${ten.map((s, k) => `<li class="a" style="--d:${(0.6 + (n - 1 - k) * .8).toFixed(2)}"><span class="n">${k + 1}</span>${wrCover(s)}
        <div><b>${esc(s.title)}</b><span>${esc(s.sub)}</span><small>${wrReceipt(s)}</small></div></li>`).join("")}</ol>
      ${alts.length ? `<p class="wr-foot a" style="--d:${(0.8 + n * .8).toFixed(2)}">${alts.join("; ")}.</p>` : ""}</section>`});
  }

  // 12. the top 100, rolling up from #100 to #1 like credits (scroll it yourself to stop the roll)
  if (d.songs.length > 10) {
    const L = d.songs, seps = {10: "11–25", 25: "26–50", 50: `51–${L.length}`};
    S.push({id: "top100", theme: "ink", dur: 32000, song: (L[1] || top).key, poster: true, onShow: wrRoll,
      share: `My top ${L.length} songs ${per}`, html: `<section class="wr-slide wr-100">
      <div class="wr-row a" style="--d:0"><p class="wr-eyebrow">Your top ${L.length}</p>${wrRankTools()}</div>
      <p class="wr-sub a" style="--d:.2">By ${esc(wrPhrase(wrRankName()))} · scroll to look around</p>
      <ol class="wr-hundred">${L.map((s, k) => `${seps[k] && L.length > k ? `<li class="sep">${seps[k]}</li>` : ""}
        <li class="r${k < 3 ? " podium" : k < 10 ? " ten" : ""}"><span class="n">${k + 1}</span>
        ${s.cover_key ? `<img class="wr-cover" src="/api/cover?k=${enc(s.cover_key)}" alt="" loading="lazy" referrerpolicy="no-referrer"
          onerror="this.style.visibility='hidden'">` : `<span class="wr-cover none"></span>`}
        <div><b>${esc(s.title)}</b><span>${esc(s.sub)}</span></div><span class="m">${wrMetric(s)}</span></li>`).join("")}</ol></section>`});
  }

  // 12. the summary card
  const g = d.genres[0], mo = m.mix && Object.keys(m.mix).length ? m.moods.find(x => x.id === Object.keys(m.mix).sort((x, y) => m.mix[y] - m.mix[x])[0]) : null;
  const book = mo ? `The ${mo.name} ${g ? "of " + g.genre : "Sessions"}` : null;
  S.push({id: "summary", theme: "cream", dur: 15000, song: top?.key, last: true, share: `My ${T} in music`, html: `<section class="wr-slide wr-sum">
    <div class="wr-sum-head a" style="--d:0">${wrCover(art || top, "big")}<div><small>${esc(who)}</small><b>${esc(T)}</b><span>in review</span></div></div>
    <div class="wr-sum-cols a" style="--d:.5"><div><small>Top artists</small><ol>${d.artists.slice(0, 5).map((a, k) => `<li><span>${k + 1}</span>${esc(a.title)}</li>`).join("")}</ol></div>
      <div><small>Top songs</small><ol>${d.songs.slice(0, 5).map((s, k) => `<li><span>${k + 1}</span>${esc(s.title)}</li>`).join("")}</ol></div></div>
    <p class="wr-foot a" style="--d:.8">Ranked by ${esc(wrPhrase(wrRankName()))}</p>
    <div class="wr-sum-stats a" style="--d:1"><div><small>Minutes</small><b>${d.minutes.toLocaleString()}</b></div>
      ${g ? `<div><small>Top genre</small><b>${esc(g.genre)}</b></div>` : ""}
      ${d.age ? `<div><small>Listening age</small><b>${d.age.age}</b></div>` : ""}
      ${mo ? `<div><small>Mood</small><b>${mo.emoji} ${esc(mo.name)}</b></div>` : ""}</div>
    ${book ? `<p class="wr-book a" style="--d:1.4"><small>${multi ? "These years" : "Your year"} as a book</small><i>${esc(book)}</i></p>` : ""}
    <div class="wr-end wr-ui a" style="--d:1.8"><button type="button" class="wr-btn" data-wr-again>Watch again</button>
      <button type="button" class="wr-btn ghost" data-wr-menu>Other years</button></div></section>`});
  return S;
}

// ------------------------------------------------------------ playback --
function wrGo(i) {
  if (i < 0) i = 0;
  if (i >= wr.slides.length) return;
  clearTimeout(wr.timer);
  wr.i = i;
  const s = wr.slides[i], stage = $("wr-stage");
  wrSetTheme(s.theme);
  stage.innerHTML = s.html;
  wr.stay = false;
  wrCountUp(stage);
  [...$("wr-bars").children].forEach((b, k) => {
    b.className = "";
    void b.offsetWidth;                                // restart the fill animation
    b.className = k < i ? "done" : k === i ? "now" : "";
    b.firstElementChild.style.animationDuration = s.dur + "ms";
  });
  if (s.song) wrMusic(s.song);
  else if (!wr.key && wr.playlist.length) wrMusic(wr.playlist[0]);
  const nxt = wr.slides[i + 1];
  if (nxt?.song) fetch(`/api/preview?audio=1&k=${enc(nxt.song)}`).catch(() => {});   // warm the clip
  wr.left = s.dur;
  wr.started = performance.now();
  wrSetPaused(false);
  s.onShow?.(stage);
}
// Stay on this slide (the timer stops, the music goes on) until the viewer moves on.
function wrStay() {
  wr.stay = true;
  clearTimeout(wr.timer);
  $("wr-bars").children[wr.i]?.classList.add("stay");
}
function wrRoll(stage) {
  const ol = stage.querySelector(".wr-hundred");
  if (!ol || reduceMotion()) return;
  const roll = wr.slides[wr.i].dur - 4500, wait = 1200;
  let done = 0, last = performance.now(), stopped = false;
  ol.scrollTop = ol.scrollHeight;
  const stop = () => { if (!stopped) { stopped = true; wrStay(); } };
  for (const ev of ["wheel", "touchstart", "pointerdown"]) ol.addEventListener(ev, stop, {passive: true, once: true});
  const step = now => {
    if (stopped || !ol.isConnected) return;
    if (!wr.paused) done += now - last;
    last = now;
    const p = Math.max(0, Math.min((done - wait) / roll, 1)), e = p < .5 ? 2 * p * p : 1 - (2 - 2 * p) ** 2 / 2;
    ol.scrollTop = (ol.scrollHeight - ol.clientHeight) * (1 - e);
    if (p < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
function wrNext() { if (wr.i < wr.slides.length - 1) wrGo(wr.i + 1); }
function wrArm() {
  clearTimeout(wr.timer);
  const s = wr.slides[wr.i];
  if (!s || s.last || wr.stay) return;
  wr.timer = setTimeout(wrNext, Math.max(0, wr.left));
}
function wrSetPaused(p) {
  const now = performance.now();
  if (p && !wr.paused) wr.left -= now - wr.started;
  if (!p) wr.started = now;
  wr.paused = p;
  $("wr-frame").classList.toggle("paused", p);
  $("wr-pause").textContent = p ? "▶" : "❚❚";
  $("wr-pause").setAttribute("aria-label", p ? "Play" : "Pause");
  if (p) clearTimeout(wr.timer); else wrArm();
  const a = wr.audio[wr.cur];
  if (a && a.src) { if (p) a.pause(); else if (!wr.muted) a.play().catch(() => {}); }
}
function wrStopStory() {
  clearTimeout(wr.timer);
  wr.slides = []; wr.req++;
  $("wr-frame").classList.remove("paused");
}
function wrCountUp(stage) {
  stage.querySelectorAll(".wr-count").forEach(el => {
    const to = +el.dataset.to, dec = +el.dataset.dec || 0, f = v => v.toLocaleString(undefined, {minimumFractionDigits: dec, maximumFractionDigits: dec});
    if (reduceMotion()) { el.textContent = f(to); return; }
    const delay = parseFloat(el.closest(".a")?.style.getPropertyValue("--d") || 0) * 1000 * .55, t0 = performance.now() + delay, dur = 1600;
    el.textContent = f(0);
    const step = now => {
      if (!el.isConnected || el.classList.contains("fin")) return;
      const p = Math.max(0, Math.min((now - t0) / dur, 1));
      el.textContent = f(to * (1 - Math.pow(1 - p, 4)));
      if (p < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  });
}

// --------------------------------------------------------------- music --
// Two players crossfade from song to song; a clip that ends hands over to the next top song.
function wrAudioInit() {
  if (wr.audio.length) { wr.ctx?.resume?.(); return; }
  for (let k = 0; k < 2; k++) {
    const a = new Audio();
    a.preload = "auto";
    a.addEventListener("ended", () => { if (k === wr.cur) wrMusic(wrNextSong(), true); });
    wr.audio.push(a);
  }
  try {                                                // lets the contour map move with the music
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const an = ctx.createAnalyser();
    an.fftSize = 256; an.smoothingTimeConstant = .8;
    wr.audio.forEach(a => ctx.createMediaElementSource(a).connect(an));
    an.connect(ctx.destination);
    Object.assign(wr, {ctx, an, bins: new Uint8Array(an.frequencyBinCount)});
  } catch { wr.ctx = wr.an = null; }
}
function wrNextSong() {
  const list = wr.playlist;
  if (!list.length) return null;
  const k = list.indexOf(wr.key);
  return list[(k + 1) % list.length];
}
function wrMusic(key, force = false) {
  if (!key || (key === wr.key && !force) || !wr.audio.length) return;
  wr.key = key;
  const nextI = 1 - wr.cur, a = wr.audio[nextI], old = wr.audio[wr.cur];
  a.src = `/api/preview?audio=1&k=${enc(key)}`;
  a.volume = 0;
  const go = () => {
    if (wr.key !== key) return;
    wr.cur = nextI;
    wrFade(old, 0, () => old.pause());
    wrFade(a, wr.muted ? 0 : .85);
  };
  a.addEventListener("playing", go, {once: true});
  a.addEventListener("error", () => { if (wr.key === key) wr.key = null; }, {once: true});   // no clip: keep the old song on
  if (!wr.paused && $("wr").open) a.play().catch(() => {});
}
function wrFade(a, to, done) {
  clearInterval(a._fade);
  const from = a.volume, t0 = performance.now(), dur = 900;
  a._fade = setInterval(() => {
    const p = Math.min((performance.now() - t0) / dur, 1);
    a.volume = Math.max(0, Math.min(1, from + (to - from) * p));
    if (p >= 1) { clearInterval(a._fade); done?.(); }
  }, 40);
}
function wrSilence() { wr.audio.forEach(a => { clearInterval(a._fade); a.pause(); a.removeAttribute("src"); a.load(); }); wr.key = null; }
function wrMute(m) {
  wr.muted = m;
  $("wr-mute").textContent = m ? "🔇" : "🔊";
  $("wr-mute").setAttribute("aria-pressed", String(!m));
  const a = wr.audio[wr.cur];
  if (a) { wrFade(a, m ? 0 : .85); if (!m && !wr.paused && a.src) a.play().catch(() => {}); }
}

// --------------------------------------------------- the topographic map --
// Contour lines (marching squares) of a slowly drifting height field; the music lifts a hill in it.
function wrSetTheme(name) {
  const t = WR_THEMES[name] || WR_THEMES.ink;
  wr.theme = t;
  const f = $("wr-frame");
  f.style.setProperty("--wr-bg", t[0]); f.style.setProperty("--wr-ink", t[1]);
  f.style.setProperty("--wr-acc", t[2]); f.style.setProperty("--wr-line", t[3]);
  wr.seed = (wr.seed || 0) + 1.7;
}
function wrTopoStart() {
  cancelAnimationFrame(wr.raf);
  const cv = $("wr-topo"), g = cv.getContext("2d");
  let t = 0, last = 0, hx = .62, hy = .38;
  const frame = now => {
    if (!$("wr").open) return;
    wr.raf = requestAnimationFrame(frame);
    if (now - last < 33) return;                         // ~30 frames a second is plenty
    const dt = Math.min(now - last, 100) / 1000;
    last = now;
    let lvl = 0;
    if (wr.an && !wr.paused) {
      wr.an.getByteFrequencyData(wr.bins);
      let s = 0;
      for (let k = 2; k < 40; k++) s += wr.bins[k];
      lvl = s / (38 * 255);
    }
    wr.level += (lvl - wr.level) * .25;
    if (!reduceMotion()) t += dt * (.12 + wr.level * .5);
    const W = cv.clientWidth, H = cv.clientHeight, dpr = Math.min(devicePixelRatio || 1, 2);
    if (!W || !H) return;
    if (cv.width !== Math.round(W * dpr)) { cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr); }
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, W, H);
    const cell = 13, cols = Math.ceil(W / cell) + 1, rows = Math.ceil(H / cell) + 1, sd = wr.seed || 0;
    const tx = .5 + .3 * Math.sin(sd * 1.3), ty = .45 + .25 * Math.cos(sd * .9);
    hx += (tx - hx) * .02; hy += (ty - hy) * .02;
    const v = new Float32Array(cols * rows), amp = .9 + wr.level * 2.2;
    for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
      const x = c * cell / W, y = r * cell / H * (H / W);
      const dx = c * cell / W - hx, dy = (r * cell / H - hy) * H / W;
      v[r * cols + c] = Math.sin(x * 5.1 + t + sd) * .55 + Math.sin(y * 4.3 - t * .8 + sd * .7) * .5
        + Math.sin((x + y) * 7.7 + t * 1.3) * .28 + Math.cos((x - y * .6) * 11 - t * .6 + sd) * .14
        + amp * Math.exp(-(dx * dx + dy * dy) * 9);
    }
    g.strokeStyle = wr.theme[3];
    for (let L = -1.6, n = 0; L <= 2.8; L += .22, n++) {
      g.lineWidth = n % 5 === 0 ? 1.8 : .9;
      g.beginPath();
      for (let r = 0; r < rows - 1; r++) for (let c = 0; c < cols - 1; c++) {
        const a = v[r * cols + c], b = v[r * cols + c + 1], d = v[(r + 1) * cols + c], e = v[(r + 1) * cols + c + 1];
        const idx = (a > L) | (b > L) << 1 | (e > L) << 2 | (d > L) << 3;
        if (idx === 0 || idx === 15) continue;
        const x0 = c * cell, y0 = r * cell;
        const T = [x0 + cell * (L - a) / (b - a), y0], R = [x0 + cell, y0 + cell * (L - b) / (e - b)];
        const B = [x0 + cell * (L - d) / (e - d), y0 + cell], Lf = [x0, y0 + cell * (L - a) / (d - a)];
        const seg = (p, q) => { g.moveTo(p[0], p[1]); g.lineTo(q[0], q[1]); };
        switch (idx) {
          case 1: case 14: seg(Lf, T); break;
          case 2: case 13: seg(T, R); break;
          case 3: case 12: seg(Lf, R); break;
          case 4: case 11: seg(R, B); break;
          case 6: case 9: seg(T, B); break;
          case 7: case 8: seg(Lf, B); break;
          case 5: seg(Lf, T); seg(R, B); break;
          case 10: seg(T, R); seg(Lf, B); break;
        }
      }
      g.stroke();
    }
  };
  wr.raf = requestAnimationFrame(frame);
}

// --------------------------------------------------------------- share --
// The slide as a picture (the buttons left out): shared through the phone's share sheet where there is
// one, downloaded otherwise.
async function wrShare() {
  const s = wr.slides[wr.i], frame = $("wr-frame"), was = wr.paused;
  wrSetPaused(true);
  const btn = $("wr-share");
  btn.disabled = true;
  try {
    const lib = await loadH2I();
    await Promise.all(s?.poster ? [] : [...frame.querySelectorAll("img")].map(img => {
      if (!img.src.includes("/api/cover") || img.src.includes("proxy=1")) return null;
      img.src += "&proxy=1";
      return img.decode().catch(() => { img.style.visibility = "hidden"; });
    }));
    frame.querySelectorAll(".wr-count").forEach(el => {        // the finished picture: numbers counted up
      el.classList.add("fin");
      el.textContent = (+el.dataset.to).toLocaleString(undefined, {maximumFractionDigits: +el.dataset.dec || 0});
    });
    let blob;
    if (s?.poster) {                                   // the whole top 100 on one tall picture
      const poster = wrPoster();
      try {
        blob = await lib.toBlob(poster, {pixelRatio: 2, skipFonts: true, backgroundColor: wr.theme[0],
                                         style: {position: "static", left: "0"}});
      } finally { poster.remove(); }
    } else {
      frame.classList.add("snap");
      blob = await lib.toBlob(frame, {pixelRatio: 2, skipFonts: true, backgroundColor: wr.theme[0],
        style: {margin: "0", borderRadius: "0", boxShadow: "none"},
        filter: el => !(el.nodeType === 1 && el.matches(".wr-ui, .wr-bars, .wr-tools"))});
      frame.classList.remove("snap");
    }
    const name = `year-in-review-${wrTitle(wr.year, wr.span)}-${wr.i + 1}.png`;
    const file = new File([blob], name, {type: "image/png"}), text = s?.share || `My ${wrTitle(wr.year, wr.span)} in music`;
    if (navigator.canShare?.({files: [file]})) {
      await navigator.share({files: [file], title: text, text}).catch(e => { if (e.name !== "AbortError") throw e; });
    } else {
      const url = URL.createObjectURL(blob), a = Object.assign(document.createElement("a"), {href: url, download: name});
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 5000);
      toast("Saved the image to your downloads.");
    }
  } catch (e) {
    frame.classList.remove("snap");
    toast(`Couldn't share the slide: ${e.message}.`);
  } finally {
    btn.disabled = false;
    if (!was) wrSetPaused(false);
  }
}

function wrPoster() {
  const d = wr.d, L = d.songs, half = Math.ceil(L.length / 2), el = document.createElement("div");
  el.className = "wr-poster";
  el.style.cssText = `--wr-bg:${wr.theme[0]};--wr-ink:${wr.theme[1]};--wr-acc:${wr.theme[2]}`;
  const col = (from, to) => `<ol>${L.slice(from, to).map((s, k) => `<li class="${from + k < 3 ? "top" : ""}"><span class="n">${from + k + 1}</span>
    <div><b>${esc(s.title)}</b> <i>${esc(s.sub)}</i></div></li>`).join("")}</ol>`;
  el.innerHTML = `<header><small>${esc(wrWho(wr.pids))} · ${esc(wrTitle(wr.year, wr.span))} in review</small>
    <b>Top ${L.length} songs</b><span>By ${esc(wrPhrase(wrRankName()))}</span></header>
    <div class="cols">${col(0, half)}${col(half, L.length)}</div><p class="mark">Year in review · What I listened to</p>`;
  $("wr").appendChild(el);
  return el;
}

function wrHow() {
  wrSetPaused(true);
  const f = wr.d?.formula?.points || [25, 18, 15, 12, 10, 8, 6, 4, 2, 1];
  $("wr-how-box").hidden = false;
  $("wr-how-box").innerHTML = `<div class="wr-how-card"><h3>How the ranking works</h3>
    <p>Every week is a race. Songs (and, separately, artists) are ranked by how often you played them that week,
      and the top 10 score <b>${f.join(", ")}</b> points, like Formula 1. Songs tied on plays share the points of the places they tie for.</p>
    <p>Bigger races count more: the points are multiplied by <b>log₂(1 + contested plays)</b>, the week’s plays minus the leader’s
      lead over the runner-up. A song played 200 times in one week and never again wins one race, and a small one;
      two songs battling it out make the biggest races of all.</p>
    <p>The champion is the song with the most points over the whole ${wr.span > 1 ? "period" : "year"}. Total plays break ties.</p>
    <p>Prefer plain totals? Switch to <b>Minutes</b> (time listened) or <b>Plays</b> (times played) at the top of the ranking
      slides; the whole review then ranks that way.</p>
    <button type="button" class="wr-btn" data-wr-how-close>Got it</button></div>`;
}

// -------------------------------------------------------------- events --
function wrClose() { wrStopStory(); wrSilence(); cancelAnimationFrame(wr.raf); $("wr-how-box").hidden = true; $("wr").close(); }
$("wr-open").addEventListener("click", wrOpen);
$("wr-close").addEventListener("click", wrClose);
$("wr").addEventListener("close", () => { wrStopStory(); wrSilence(); cancelAnimationFrame(wr.raf); });
$("wr-share").addEventListener("click", e => { e.stopPropagation(); wrShare(); });
$("wr-mute").addEventListener("click", e => { e.stopPropagation(); wrMute(!wr.muted); });
$("wr-pause").addEventListener("click", e => { e.stopPropagation(); if (wr.slides.length) wrSetPaused(!wr.paused); });
$("wr-how-box").addEventListener("click", e => {
  if (e.target === e.currentTarget || e.target.closest("[data-wr-how-close]")) { $("wr-how-box").hidden = true; wrSetPaused(false); }
});
document.addEventListener("keydown", e => {
  if (!$("wr").open || !wr.slides.length || !$("wr-how-box").hidden) return;
  if (e.key === "ArrowRight") { e.preventDefault(); wrNext(); }
  if (e.key === "ArrowLeft") { e.preventDefault(); wrGo(wr.i - 1); }
  if (e.key === " ") { e.preventDefault(); wrSetPaused(!wr.paused); }
});
// hold to pause, tap the left third to go back and the rest to go on
const wrStage = $("wr-stage");
wrStage.addEventListener("pointerdown", e => {
  if (!wr.slides.length || e.target.closest("button, a, .wr-hundred")) return;
  wr.held = false;
  wr.holdT = setTimeout(() => { wr.held = true; wrSetPaused(true); }, 220);
});
wrStage.addEventListener("pointerup", () => {
  clearTimeout(wr.holdT);
  if (wr.held) { wr.held = false; wrSetPaused(false); wr.skipClick = true; }
});
wrStage.addEventListener("click", e => {
  const b = e.target.closest("button");
  if (b?.dataset.wrWho !== undefined) {
    wr.pids = b.dataset.wrWho === "all" ? [...state.people] : [+b.dataset.wrWho];
    return wrMenu();
  }
  if (b?.dataset.wrYear) return wrStart(+b.dataset.wrYear, +b.dataset.wrSpan);
  if (b?.dataset.wrRank) return wrSetRank(b.dataset.wrRank);
  if (b?.hasAttribute("data-wr-menu")) { wrStopStory(); return wrMenu(); }
  if (b?.hasAttribute("data-wr-again")) return wrGo(0);
  if (b?.hasAttribute("data-wr-how")) return wrHow();
  if (b || !wr.slides.length || e.target.closest(".wr-hundred")) return;
  if (wr.skipClick) { wr.skipClick = false; return; }
  const box = wrStage.getBoundingClientRect();
  if (e.clientX - box.left < box.width / 3) wrGo(wr.i - 1); else wrNext();
});