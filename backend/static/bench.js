/*
 * Kronos bench: the freelance tasks that run in parallel, seen and driven from one screen (the Tasks tab).
 *
 * `kronosBench()` returns state and methods that the main component (app.js) spreads into
 * itself; every name starts with `bench`. The server's `now` is the clock: between two reads it
 * is advanced here by the time elapsed since the answer, and every "so far" is derived from it,
 * never from the browser's own date. Every moment sent is "YYYY-MM-DDTHH:MM", local, no zone.
 * Inside this file a moment is a number: minutes of a wall clock with no zone (`benchMin`).
 *
 * The page asks `GET /api/freelance/bench` after every action and every 30 s while the tab is
 * the Tasks one and the document is visible. `_benchBuild` turns the answer into
 * `benchV`, what the template (_tab_bench.html) draws. Every span element carries
 * `data-kind="me|machine"` and `data-id`.
 *
 * Every lane shares one time axis, from the earliest start of the open tasks to now. A stretch of
 * more than `BENCH_FOLD_MIN` minutes in which nothing happens is folded into a narrow strip
 * (`benchAxis`); `benchX` maps a moment to a place on the axis and `benchT` a place to a moment.
 *
 * A span of a task lane is corrected afterwards: click it to open its edit row, drag a handle
 * (5 minute steps), type its times or delete it. A correction in flight lives in `benchOv`, which
 * `_benchBuild` respects, so a redraw in the middle of a drag or of a held key does not undo it,
 * and which holds the axis as it was when the correction began, so nothing slips under the pointer.
 */

const BENCH_COLOURS = 5;          // brass, flex, paid, surplus, deficit: `.bn-c0` to `.bn-c4`
const BENCH_POLL_MS = 30000;      // how old an answer may get before it is read again
const BENCH_TICK_MS = 5000;       // how often the clock is advanced and the drawing redone
const BENCH_STILL_MIN = 120;      // my running time past this asks "Still here?"
const BENCH_STILL_KEY = 'k-bench-still';
const BENCH_MIN_WINDOW = 360;     // the axis holds at least this many minutes of real time
const BENCH_FOLD_MIN = 180;       // nothing for longer than this (minutes) is folded
const BENCH_FOLD_KEEP = 20;       // minutes of real time kept on each side of a fold
const BENCH_FOLD_W = 4.5;         // the width of a fold, in % of the lane (less when there are many)
const BENCH_PAD = 8;              // the axis runs this many minutes past now, so the end of a span at now is not on the edge
const BENCH_STEP = 5;             // a span moves in steps of this many minutes
const BENCH_NEW = 30;             // minutes of a block made by a double click
const BENCH_SPLIT_MIN = 10;       // a span shorter than this (minutes) is not cut
const BENCH_SEAM_MS = 900;        // how long the seam of a fresh cut is animated
const BENCH_GONE_MS = 240;        // a deleted task's card collapses for this long
const BENCH_KEY_MS = 450;         // held keys on a handle make one request, this long after the last
const BENCH_TYPE_MS = 450;        // so does a time typed in segments
const BENCH_TAP_MS = 350;         // two taps this close are a double tap
const BENCH_NO_PAY = { pay: false, onSubmit: '', onAccept: '', hourly: false, rate: '', hfrom: '', cap: '' };   // what a task pays, as typed
const BENCH_WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

const benchPad = n => String(n).padStart(2, '0');
// "2026-12-03T19:07[:00]" (or a bare date) as minutes of a wall clock with no zone
function benchMin(iso) {
  const long = iso.length >= 16;
  return Date.UTC(+iso.slice(0, 4), +iso.slice(5, 7) - 1, +iso.slice(8, 10),
    long ? +iso.slice(11, 13) : 0, long ? +iso.slice(14, 16) : 0) / 60000;
}
const benchIso = min => new Date(min * 60000).toISOString().slice(0, 16);
const benchDate = min => benchIso(min).slice(0, 10);
// The one formatter of the bench: 126 → "2:06"
function benchHM(min) {
  const m = Math.max(0, Math.round(min));
  return `${Math.floor(m / 60)}:${benchPad(m % 60)}`;
}
// "HH:MM" → minutes of the day
const benchDayMin = hm => +hm.slice(0, 2) * 60 + +hm.slice(3, 5);
// minutes of a day (any number, even past midnight) → "HH:MM"
function benchClock(min) {
  const x = ((Math.round(min) % 1440) + 1440) % 1440;
  return `${benchPad(Math.floor(x / 60))}:${benchPad(x % 60)}`;
}
// a moment → "Tue 2", and with its time "Tue 2 19:07"
function benchDay(min) {
  const d = new Date(min * 60000);
  return `${BENCH_WEEKDAYS[d.getUTCDay()]} ${d.getUTCDate()}`;
}
const benchDT = min => `${benchDay(min)} ${benchClock(min)}`;
// a moment as the page says it: the time alone on `today`, with its day on any other
const benchStamp = (min, today) => (benchDate(min) === today ? benchClock(min) : benchDT(min));
// a span as the page says it: "07:07 to 07:16", "Mon 9 20:28 to Tue 10 01:12", "09:00 to now"
function benchSpanText(s, e, today) {
  if (e === null) return `${benchStamp(s, today)} to now`;
  return `${benchStamp(s, today)} to ${benchDate(e) === benchDate(s) ? benchClock(e) : benchDT(e)}`;
}
// A task's log as the Markdown table `bin/kronos.py task log` prints
function benchLogTable(rows) {
  const lines = ['| Day | Start | End | Who | Minutes | Note |', '| --- | --- | --- | --- | --- | --- |'];
  for (const r of rows) {
    const start = r.start ? r.start.slice(11, 16) : '';
    let end = r.running ? 'running' : (r.end ? r.end.slice(11, 16) : '');
    if (r.end && r.start && r.end.slice(0, 10) !== r.start.slice(0, 10)) end = `${r.end.slice(0, 10)} ${end}`;
    lines.push(`| ${r.date} | ${start} | ${end} | ${r.kind} | ${r.minutes} | ${r.label || ''} |`);
  }
  return lines.join('\n');
}
// What is typed in the client timer: "1:30", "2" (hours), "" (none, null); NaN when it is neither
function benchParse(text) {
  const t = String(text ?? '').trim();
  if (t === '') return null;
  let m = /^(\d{1,2}):([0-5]\d)$/.exec(t);
  if (m) return +m[1] * 60 + +m[2];
  m = /^(\d{1,2})$/.exec(t);
  return m ? +m[1] * 60 : NaN;
}

// The axis every lane shares: from `lo` to `hi`, where `points` are the [start, end] of everything
// that happens. A stretch over BENCH_FOLD_MIN with nothing in it becomes a fold, with BENCH_FOLD_KEEP
// minutes of real time kept on each side. Returns { lo, hi, map }, `map` being the pieces left to right
// as { a, b, f, x0, x1 }: moments a to b (a fold when `f`) at x0 to x1, in % of the lane. With no fold the axis is
// at least BENCH_MIN_WINDOW wide (it starts earlier than `lo`, which stays in `from`).
function benchAxis(points, lo, hi) {
  const all = points.map(p => [Math.max(lo, p[0]), Math.min(hi, p[1])]).filter(p => p[1] >= p[0]);
  all.push([lo, lo], [hi, hi]);
  all.sort((p, q) => p[0] - q[0]);
  const segs = [];
  let from = lo, end = lo;
  for (const [s, e] of all) {
    if (s - end > BENCH_FOLD_MIN) {
      segs.push({ a: from, b: end + BENCH_FOLD_KEEP, f: false });
      segs.push({ a: end + BENCH_FOLD_KEEP, b: s - BENCH_FOLD_KEEP, f: true });
      from = s - BENCH_FOLD_KEEP;
    }
    end = Math.max(end, e);
  }
  segs.push({ a: from, b: hi, f: false });
  const real = segs.filter(g => !g.f).reduce((n, g) => n + g.b - g.a, 0);
  const folds = segs.filter(g => g.f).length;
  if (!folds && real < BENCH_MIN_WINDOW) segs[0].a -= BENCH_MIN_WINDOW - real;   // a young task still gets room to be drawn
  const w = folds ? Math.min(BENCH_FOLD_W, 40 / folds) : 0;
  const scale = (100 - folds * w) / segs.filter(g => !g.f).reduce((n, g) => n + g.b - g.a, 0);
  let x = 0;
  const map = segs.map(g => {
    const width = g.f ? w : (g.b - g.a) * scale;
    const piece = { ...g, x0: x, x1: x + width };
    x += width;
    return piece;
  });
  return { lo: map[0].a, hi, from: lo, map };
}
// a moment → its place on the axis, in % (a moment inside a fold is placed along its strip)
function benchX(map, m) {
  for (const g of map) {
    if (m <= g.b) return g.x0 + ((Math.max(m, g.a) - g.a) / (g.b - g.a)) * (g.x1 - g.x0);
  }
  return 100;
}
// a place on the axis (in %) → its moment; a place in a fold is the nearer end of it
function benchT(map, x) {
  for (const g of map) {
    if (x <= g.x1) {
      if (g.f) return x < (g.x0 + g.x1) / 2 ? g.a : g.b;
      return g.a + ((x - g.x0) / (g.x1 - g.x0)) * (g.b - g.a);
    }
  }
  return map[map.length - 1].b;
}
const benchInFold = (map, x) => map.some(g => g.f && x > g.x0 && x < g.x1);

// The tasks of a block of mine, as [{ id, name }]: its first, then the ones it is shared with
function benchNames(b) {
  if (b.task_id == null) return [];
  return [{ id: b.task_id, name: b.task_name }, ...(b.also || []).map(a => ({ id: a.task_id, name: a.task_name }))];
}

function kronosBench() {
  return {
    // ---------- bench ----------------------------------------------------
    benchData: null,       // the last answer of GET /api/freelance/bench
    benchV: null,          // what it draws (see _benchBuild)
    benchDay: null,        // the day of the client timer; null follows the server's today
    benchBase: 0,          // the server's `now` of that answer, in minutes
    benchAt: 0,            // performance.now() when it came
    benchNow: 0,           // the clock here: benchBase plus what has elapsed since
    benchSeq: 0,           // a read that is overtaken by a newer one is dropped
    benchTimerId: null,
    benchHooked: false,
    benchBusy: false,
    benchNewOpen: false,
    benchNew: { name: '', project: '', pname: '', source: '', counts: false, min: '', target: '', ...BENCH_NO_PAY },
    benchRuleFor: null,    // the project whose rule card is open
    benchRule: { from: '', counts: false, min: '', target: '', ...BENCH_NO_PAY },
    benchEndFor: null,     // the task whose "Done" row is open
    benchEndAt: '',
    benchSubFor: null,     // the task whose "Submit anyway?" row is open
    benchLeftAt: '',
    benchStartFor: null,   // the task whose start is being moved
    benchStartAt: '',
    benchCT: {},           // what is typed in each source's "Client timer"
    benchSel: null,        // the span whose edit row is open: 'b<id>' (a block of mine) or 'm<id>' (a machine span)
    benchSelIn: null,      // the task whose lane it was picked in (a shared block is in the lane of each of its tasks)
    benchOv: null,         // a correction in flight: { key, which: 's'|'e', val (a moment), axis (frozen) }
    benchTyping: false,    // a typed time waits to be saved
    benchDelFor: null,     // the task whose "Delete task?" row is open
    benchDelText: '',      // its question
    benchGone: null,       // the task that was just deleted: its card is collapsing
    benchSeam: null,       // the two halves of a span just cut, { l, r } (their keys), while the seam opens
    _benchD: null,         // the pointer drag in progress
    _benchRaw: {},         // the spans of the last drawing by key, with their saved and their drawn ends
    _benchKeyTimer: null,
    _benchSeamTimer: null,
    _benchTypeTimer: null,
    _benchAdded: null,     // where and when a block was last made by a double click or a double tap: { at, x }
    _benchTap: null,       // the last tap on a lane: { at, x, y }

    // ---------- reading --------------------------------------------------
    async benchStart() {
      if (!this.benchHooked) {
        this.benchHooked = true;
        document.addEventListener('visibilitychange', () => {
          if (document.visibilityState === 'visible' && this.tab === 'tasks') this.benchStart();
        });
      }
      if (!this.benchTimerId) this.benchTimerId = setInterval(() => this._benchTick(), BENCH_TICK_MS);
      await this.benchLoad();
    },
    benchStop() {
      if (this.benchTimerId) clearInterval(this.benchTimerId);
      this.benchTimerId = null;
    },
    async benchLoad(forceSource = null) {
      const seq = ++this.benchSeq;
      let data;
      try {
        data = await this.api('GET', '/api/freelance/bench' + (this.benchDay ? `?day=${this.benchDay}` : ''));
      } catch (e) {
        if (seq === this.benchSeq) this.error = e.message;
        return;
      }
      if (seq !== this.benchSeq) return;
      this.benchData = data;
      this.benchBase = benchMin(data.now);
      this.benchAt = performance.now();
      this.benchNow = this.benchBase;
      this._benchSyncInputs(forceSource);
      this._benchBuild();
    },
    _benchTick() {
      if (this.tab !== 'tasks' || document.visibilityState !== 'visible') { this.benchStop(); return; }
      if (!this.benchData) return;
      if (performance.now() - this.benchAt >= BENCH_POLL_MS) { this.benchLoad(); return; }
      this.benchNow = this.benchBase + Math.floor((performance.now() - this.benchAt) / 60000);
      this._benchBuild();
    },
    // The typed client timers follow the server, except one that is being typed in
    _benchSyncInputs(force) {
      const typing = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.benchCt : null;
      const next = { ...this.benchCT };
      for (const c of this.benchData.client_timer) {
        if (String(c.source_id) === typing && String(c.source_id) !== String(force)) continue;
        next[c.source_id] = c.minutes == null ? '' : benchHM(c.minutes);
      }
      this.benchCT = next;
    },

    // ---------- drawing --------------------------------------------------
    _benchActiveRule(p, day) {
      const rules = [...p.rules].sort((a, b) => (a.valid_from < b.valid_from ? -1 : 1));
      return [...rules].reverse().find(r => r.valid_from <= day) || rules[0] || null;
    },
    _benchRuleLine(rule) {
      if (!rule) return 'my time only';
      const parts = [rule.counts_machine ? 'machine counts' : 'my time only'];
      if (rule.min_hours) parts.push(`minimum ${this.fmtPlain(rule.min_hours)} h`);
      if (rule.target_hours) parts.push(`target ${this.fmtPlain(rule.target_hours)} h`);
      const pays = this._benchPaysText(rule);
      if (pays) parts.push(pays);
      return parts.join(' · ');
    },
    // what a per-task rule pays, in the words the CLI uses: "pays 100 on submit, 400 on acceptance, 50/h from 6 h to 8 h"
    _benchPaysText(rule) {
      if (!rule.pay_per_task) return '';
      const n = v => this.fmtPlain(v), parts = [];
      if (rule.on_submit != null) parts.push(`${n(rule.on_submit)} on submit`);
      if (rule.on_accept != null) parts.push(`${n(rule.on_accept)} on acceptance`);
      if (rule.hourly_rate != null) {
        let h = `${n(rule.hourly_rate)}/h`;
        if (rule.hourly_from != null) h += ` from ${n(rule.hourly_from)} h`;
        if (rule.hourly_cap != null) h += ` ${rule.hourly_from != null ? 'to' : 'up to'} ${n(rule.hourly_cap)} h`;
        parts.push(h);
      }
      return 'pays ' + (parts.join(', ') || 'per task');
    },
    // what a task has earned, as one short text; nothing for a rule by the hour or a task with nothing to say yet
    _benchPayLine(pay) {
      if (!pay || !pay.per_task) return '';
      if (pay.unpaid_reason) return `Unpaid: ${pay.unpaid_reason}`;
      const parts = [];
      if (pay.earned || pay.pending) parts.push(`${this.fmtMoney(pay.earned, pay.currency)} earned`);
      if (pay.pending) parts.push(`${this.fmtMoney(pay.pending, pay.currency)} on acceptance`);
      return parts.join(' · ');
    },
    _benchBuild() {
      const d = this.benchData;
      if (!d) { this.benchV = null; return; }
      const now = this.benchNow, delta = Math.max(0, now - this.benchBase);
      const today = d.now.slice(0, 10), isToday = d.day === today;
      const timer = d.timer, timerMin = timer ? timer.minutes + delta : 0;
      // the tasks I am on, the one I have been on longest first
      const onTasks = timer ? (timer.tasks && timer.tasks.length ? timer.tasks : [{ task_id: timer.task_id, task_name: timer.task_name }]) : [];
      const onIds = onTasks.map(x => x.task_id), onNames = onTasks.map(x => ({ id: x.task_id, name: x.task_name }));
      const openTasks = d.tasks.filter(t => t.state === 'open');
      const startOf = new Map(d.tasks.map(t => [t.id, benchMin(t.started_at)]));

      // every span of the range, in moments. `sO`/`eO` are its saved ends, `sA`/`eA` the drawn ones (they
      // differ while a correction is in flight); `s`/`e` are what the lane draws.
      const ov = this.benchOv;
      const over = (key, s, e) => (!ov || ov.key !== key ? [s, e] : ov.which === 's' ? [ov.val, e] : [s, ov.val]);
      const raw = [];
      for (const b of d.blocks) {
        if (!b.start_time || !b.end_time) continue;   // a block entered as hours has no place on a lane
        const dayStart = benchMin(b.date + 'T00:00');
        const sO = dayStart + benchDayMin(b.start_time);
        let eO = dayStart + benchDayMin(b.end_time);
        const wrapped = eO <= sO;                      // older data that crosses midnight: drawn, not corrected here
        if (wrapped) eO += 1440;
        const [sA, eA] = wrapped ? [sO, eO] : over('b' + b.id, sO, eO);
        if (eA > sA) {
          raw.push({
            key: 'b' + b.id, kind: 'me', id: b.id, taskId: b.task_id, names: benchNames(b), taskIds: benchNames(b).map(x => x.id),
            s: sA, e: eA, running: false, src: b, sA, eA, sO, eO, pick: !wrapped, minutes: b.minutes, dayStart,
          });
        }
      }
      if (timer) {
        const sO = benchMin(timer.started_at);
        if (now > sO) raw.push({ key: 'run', kind: 'me', id: null, taskId: timer.task_id, names: onNames, taskIds: onIds, s: sO, e: now, running: true, sA: sO, eA: now, sO, eO: now, pick: false });
      }
      for (const t of openTasks) {
        for (const m of t.machine_spans) {
          const sO = benchMin(m.started_at);
          const eO = m.running ? null : benchMin(m.counted_to);
          const [sA, eA] = over('m' + m.id, sO, eO === null ? now : eO);
          if (eA > sA) {
            raw.push({
              key: 'm' + m.id, kind: 'machine', id: m.id, taskId: t.id, names: [], taskIds: [t.id], s: sA, e: eA, running: m.running,
              src: m, sA, eA: m.running ? null : eA, sO, eO, pick: true, minutes: m.minutes,
            });
          }
        }
      }
      this._benchRaw = Object.fromEntries(raw.map(r => [r.key, r]));
      const selRaw = this.benchSel ? raw.find(r => r.key === this.benchSel && r.pick && openTasks.some(t => r.taskIds.includes(t.id))) : null;
      if (this.benchSel && !selRaw) { this.benchSel = null; this.benchSelIn = null; }   // it was deleted

      // one axis for every lane: from the earliest start of the open tasks to now, long quiet stretches folded.
      // A correction in flight keeps the axis it began with.
      let axis = ov && ov.axis ? ov.axis : null;
      if (!axis) {
        const lo = openTasks.length ? Math.min(...openTasks.map(t => startOf.get(t.id))) : (d.from ? benchMin(d.from) : now);
        const pts = raw.map(r => [r.s, r.e]);
        for (const t of openTasks) pts.push([startOf.get(t.id), startOf.get(t.id)]);
        pts.push([now, now]);
        axis = benchAxis(pts, lo, now + BENCH_PAD);
      }
      const place = m => benchX(axis.map, Math.min(Math.max(m, axis.lo), axis.hi));
      const css = x => `${x.toFixed(3)}%`;
      // `inTask`: the lane the span is drawn in (a block shared by two tasks is drawn in both, selected in the one picked)
      const drawn = (r, inTask = null) => ({
        key: r.key, kind: r.kind, id: r.id, running: r.running, left: css(place(r.s)), width: css(place(r.e) - place(r.s)),
        sel: this.benchSel === r.key && (inTask === null || this.benchSelIn === null || this.benchSelIn === inTask),
        drag: !!(ov && ov.key === r.key),
        seam: this.benchSeam ? (this.benchSeam.l === r.key ? 'l' : this.benchSeam.r === r.key ? 'r' : null) : null,
      });
      // How far each end of a span of a task may go: never past now, never before its task began, never past its
      // other end minus a step and, for a block of mine, never out of its day nor into the next block of mine
      const lim = r => {
        const mine = r.kind === 'me';
        const others = mine ? raw.filter(o => o !== r && o.kind === 'me') : [];
        const floor = Math.max(mine ? r.dayStart : -Infinity, ...r.taskIds.map(id => startOf.get(id)).filter(x => x != null));
        const ceil = mine ? Math.min(now, r.dayStart + 1439) : now;
        const before = Math.max(floor, ...others.filter(o => o.eA <= r.sO).map(o => o.eA));
        const after = Math.min(ceil, ...others.filter(o => o.sA >= r.eO).map(o => o.sA));
        const eLo = Math.max(floor, r.sO + BENCH_STEP);
        return {
          s: [before, Math.max(before, (r.eO === null ? ceil : r.eO) - BENCH_STEP)],
          e: [eLo, Math.max(eLo, mine ? after : ceil)],
        };
      };
      // a span of a task lane: a button to select it and a handle on each end that can be moved here
      const lane = (r, inTask) => {
        const out = drawn(r, inTask);
        const others = r.names.filter(x => x.id !== inTask).map(x => x.name);
        out.inTask = inTask;
        out.shared = others.length > 0;
        if (!r.pick) return out;
        const L = lim(r), mine = r.kind === 'me';
        const times = benchSpanText(r.sO, r.eO, today);
        const own = mine ? 'my' : 'machine';
        out.pick = true;
        out.aria = `${mine ? 'Mine' : 'Machine'}, ${times}, ${benchHM(r.running ? r.minutes + delta : r.minutes)}` + (others.length ? `, shared with ${others.join(' + ')}` : '');
        if (r.sA >= axis.lo) out.sg = { label: `Start of ${own} span, ${times}`, min: L.s[0], max: L.s[1], now: r.sA, text: benchStamp(r.sA, today) };
        if (!r.running && r.eA <= axis.hi) out.eg = { label: `End of ${own} span, ${times}`, min: L.e[0], max: L.e[1], now: r.eA, text: benchStamp(r.eA, today) };
        return out;
      };
      const nowLeft = css(place(now));

      // the days: a dashed line and the day at every midnight (the midnights inside one fold are one line, at the
      // fold, named for the last day), and a band behind every other day
      const mids = [];
      for (let m = (Math.floor(axis.lo / 1440) + 1) * 1440; m <= axis.hi; m += 1440) {
        const g = axis.map.find(x => m >= x.a && m <= x.b);
        if (!g || !g.f) { mids.push({ left: css(place(m)), label: benchDay(m), end: place(m) > 80 }); continue; }
        const last = mids[mids.length - 1];
        if (last && last.fold === g.a) { last.label = benchDay(m); continue; }
        mids.push({ left: css((g.x0 + g.x1) / 2), label: benchDay(m), fold: g.a, end: (g.x0 + g.x1) / 2 > 80 });
      }
      const bands = [];
      for (let k = Math.floor(axis.lo / 1440); k * 1440 < axis.hi; k++) {
        if (k % 2) continue;
        const a = Math.max(axis.lo, k * 1440), b = Math.min(axis.hi, (k + 1) * 1440);
        if (place(b) - place(a) > 0.01) bands.push({ left: css(place(a)), width: css(place(b) - place(a)) });
      }
      const folds = axis.map.filter(g => g.f).map(g => ({ left: css(g.x0), width: css(g.x1 - g.x0), label: benchHM(g.b - g.a) }));

      // the tasks ("Also" is offered on the other tasks of the source I am working for only)
      const sourceOfTimer = timer ? (d.tasks.find(t => t.id === timer.task_id) || {}).source_id : null;
      const groups = [], byProject = new Map();
      for (const t of openTasks) {
        let g = byProject.get(t.project_id);
        if (!g) {
          const p = d.projects.find(x => x.id === t.project_id);
          const rule = p ? this._benchActiveRule(p, today) : null;
          g = { id: t.project_id, title: `${t.source_name} / ${t.project_name}`, rule: this._benchRuleLine(rule), ruleOf: rule, cards: [] };
          byProject.set(t.project_id, g);
          groups.push(g);
        }
        const mine = onIds.includes(t.id);
        const running = t.machine_spans.filter(m => m.running);
        const machine = running.length > 0;
        const live = mine || (t.counts_machine && machine);
        const minutes = t.task_minutes + (live ? delta : 0);
        const min = t.min_hours ? t.min_hours * 60 : null, target = t.target_hours ? t.target_hours * 60 : null;
        const den = target ?? min;
        const under = min !== null && minutes < min;
        let left = null;
        if (under) left = { text: `${benchHM(min - minutes)} to the minimum`, cls: 'deficit' };
        else if (target !== null && minutes < target) left = { text: `${benchHM(target - minutes)} to the target`, cls: 'muted' };
        else if (min !== null || target !== null) left = { text: 'Ready to submit', cls: 'surplus' };
        const spans = raw.filter(r => r.taskIds.includes(t.id)).map(r => lane(r, t.id));
        const pr = selRaw && selRaw.taskIds.includes(t.id) && (this.benchSelIn === null || this.benchSelIn === t.id) ? selRaw : null;
        let edit = null;
        if (pr) {
          const dt = !(benchDate(pr.sA) === today && (pr.running || benchDate(pr.eA) === today));   // a day other than today needs a date
          const shared = pr.names.length > 1;
          edit = {
            key: pr.key, kind: pr.kind, dt,
            eOn: !pr.running,
            start: dt ? benchIso(pr.sA) : benchClock(pr.sA),
            end: pr.eA === null ? '' : dt ? benchIso(pr.eA) : benchClock(pr.eA),
            canKind: !shared && !pr.running,
            kindTip: shared ? 'Shared blocks stay yours' : 'Still running',
            canSplit: !pr.running && pr.eA - pr.sA >= BENCH_SPLIT_MIN,
            splitTip: pr.running ? 'Still running' : pr.eA - pr.sA >= BENCH_SPLIT_MIN ? 'Cut in two (S)' : 'Under 10 minutes',
          };
        }
        const seen = running.length && running[0].last_seen_at ? benchIso(benchMin(running[0].last_seen_at)).slice(11) : null;
        const began = startOf.get(t.id);
        g.cards.push({
          id: t.id, name: t.name, color: t.id % BENCH_COLOURS, gone: this.benchGone === t.id,
          also: !mine && !!timer && sourceOfTimer === t.source_id,
          state: mine && machine ? 'you + machine' : mine ? 'you' : machine ? 'machine' : 'paused',
          mine, machine,
          hours: benchHM(minutes), target: target !== null ? benchHM(target) : null,
          gauge: den ? {
            fill: css(Math.min(100, (minutes / den) * 100)),
            notch: min !== null ? css(Math.min(100, (min / den) * 100)) : null,
            met: min !== null && minutes >= min,
            flag: target !== null,
          } : null,
          spans, edit, nowLeft,
          from: benchDT(began), startIso: benchIso(began), pre: css(place(began)), preOn: place(began) > 0.05,
          startOpen: this.benchStartFor === t.id,
          left, under,
          minLabel: min !== null ? `${this.fmtPlain(t.min_hours)} h` : '',
          seen, label: running.length > 1 ? running[0].label || null : null,
          aria: `${t.name}, ${benchHM(minutes)}` + (target !== null ? ` of ${benchHM(target)}` : ''),
        });
      }

      // my lane: every block of mine of the axis, whatever task it carries, and my running time
      const myMinutes = raw.filter(r => r.kind === 'me' && r.e > axis.lo).reduce((a, r) => a + (r.running ? r.e - r.s : r.minutes), 0);
      const dayLabel = new Date(d.day + 'T12:00:00').toLocaleDateString(this.dateLocale(), { weekday: 'short', day: 'numeric', month: 'short' });
      const you = raw.filter(r => r.kind === 'me' && r.e > axis.lo).map(r => ({ ...drawn(r), color: r.taskId == null ? null : r.taskId % BENCH_COLOURS }));

      const timers = d.client_timer.map(c => {
        const mineMin = c.my_minutes + (isToday && timer && sourceOfTimer === c.source_id ? delta : 0);
        const gap = c.minutes == null ? null : c.minutes - mineMin;
        return {
          source_id: c.source_id, name: c.source_name, mine: benchHM(mineMin),
          gap: gap == null ? null : gap === 0 ? 'They match' : `${benchHM(Math.abs(gap))} ${gap > 0 ? 'more' : 'less'} on the client timer`,
          gapCls: gap === 0 ? 'surplus' : 'muted',
        };
      });

      const submitted = d.tasks.filter(t => t.state === 'submitted').map(t => {
        const pay = this._benchPayLine(t.pay);
        return { id: t.id, name: t.name, text: `${t.name} · ${benchHM(t.task_minutes)}` + (pay ? ` · ${pay}` : '') + (t.submitted_at ? ` · submitted ${benchDT(benchMin(t.submitted_at))}` : '') };
      });

      let chip = { text: 'On no task', cls: '' };
      if (timer) chip = { text: `On ${onTasks.map(x => x.task_name).join(' + ')} · ${benchHM(timerMin)}`, cls: 'is-on' };
      else if (d.all_waiting) chip = { text: 'Every machine running: stop the client timer', cls: 'is-wait' };

      let still = null;
      if (timer && timerMin > BENCH_STILL_MIN && this._benchStillSeen() !== timer.started_at) {
        still = { since: benchIso(benchMin(timer.started_at)).slice(11), so: benchHM(timerMin) };
        if (!this.benchLeftAt) this.benchLeftAt = benchIso(now).slice(11);
      }

      this.benchV = {
        today, day: d.day, dayLabel, canNext: d.day < today, chip, still,
        empty: d.tasks.length === 0, groups, you, timers, submitted, axis, mids, bands, folds, nowLeft,
        ticks: [{ left: '0%', label: benchDT(axis.lo) }, { left: nowLeft, label: 'now' }],
        youAria: `You, ${benchHM(myMinutes)} since ${benchDT(axis.from)}`,
        projects: d.projects.filter(p => !p.archived).map(p => ({ id: String(p.id), label: `${p.source_name} / ${p.name}` })),
      };
    },
    _benchStillSeen() {
      try { return sessionStorage.getItem(BENCH_STILL_KEY); } catch { return null; }
    },

    // ---------- doing ----------------------------------------------------
    // One action: run it, show the API's refusal as the page's toast, read the bench again.
    async _benchDo(fn, source = null) {
      if (this.benchBusy) return false;
      this.benchBusy = true;
      let ok = true;
      try { await fn(); } catch (e) { ok = false; this.showToast(e.message, 'deficit'); }
      finally { this.benchBusy = false; }
      await this.benchLoad(source);
      if (ok) this._benchRefreshYear();
      return ok;
    },
    // The blocks a stop or a submit made also belong to the year below and to the other tabs
    _benchRefreshYear() {
      this._flStale = true;
      if (!this.hasFreelance()) return;
      this.loadFlSummary();
      this.api('GET', '/api/freelance/blocks').then(b => { this.blocks = b; }).catch(() => {});
      this.loadTaskMoney();
    },
    // The day of the client timer, one day at a time, never past today
    benchStep(n) {
      const to = benchIso(benchMin(this.benchData.day) + n * 1440).slice(0, 10);
      this.benchDay = to >= this.benchV.today ? null : to;
      return this.benchLoad();
    },
    // "I'm here": on this task only; pressed on a task I am on, I leave that one and the others go on
    benchHere(c) {
      return this._benchDo(() => (c.mine
        ? this.api('POST', '/api/freelance/timer/stop', { task_id: c.id })
        : this.api('POST', `/api/freelance/tasks/${c.id}/here`, {})));
    },
    // "Also": on this task too, at the same time as the ones I am on
    benchAlso(c) {
      return this._benchDo(() => this.api('POST', `/api/freelance/tasks/${c.id}/here`, { also: true }));
    },
    benchMachine(c) {
      if (c.machine) {
        this.benchSubFor = null;
        this.benchEndFor = this.benchEndFor === c.id ? null : c.id;
        if (this.benchEndFor !== null) this.benchEndAt = benchIso(this.benchNow).slice(11);
        return null;
      }
      return this._benchDo(() => this.api('POST', `/api/freelance/tasks/${c.id}/machine/start`, {}));
    },
    benchEnd(c, how) {
      const body = how === 'seen' ? { source: 'seen' } : { source: 'typed' };
      if (how === 'time') {
        if (!/^\d\d:\d\d$/.test(this.benchEndAt)) { this.showToast('Pick the time it ended', 'deficit'); return null; }
        body.at = `${this.benchV.today}T${this.benchEndAt}`;
      }
      const q = c.label ? `?label=${encodeURIComponent(c.label)}` : '';
      return this._benchDo(async () => {
        await this.api('POST', `/api/freelance/tasks/${c.id}/machine/end${q}`, body);
        this.benchEndFor = null;
      });
    },
    benchSubmit(c) {
      if (c.under && this.benchSubFor !== c.id) {
        this.benchEndFor = null;
        this.benchSubFor = c.id;
        return null;
      }
      return this.benchSubmitGo(c);
    },
    benchSubmitGo(c) {
      return this._benchDo(async () => {
        await this.api('POST', `/api/freelance/tasks/${c.id}/submit`, {});
        this.benchSubFor = null;
      });
    },
    benchVerdict(t, verdict) {
      return this._benchDo(() => this.api('POST', `/api/freelance/tasks/${t.id}/verdict`, { verdict }));
    },
    benchReopen(t) {
      return this._benchDo(() => this.api('POST', `/api/freelance/tasks/${t.id}/reopen`, {}));
    },
    async benchCtSave(c) {
      const minutes = benchParse(this.benchCT[c.source_id]);
      if (Number.isNaN(minutes)) {
        this.showToast('Type the client timer as h:mm', 'deficit');
        this._benchSyncInputs(c.source_id);
        return;
      }
      await this._benchDo(
        () => this.api('PUT', '/api/freelance/client-timer', { source_id: c.source_id, date: this.benchData.day, minutes }),
        c.source_id,
      );
    },
    benchStillHere() {
      try { sessionStorage.setItem(BENCH_STILL_KEY, this.benchData.timer.started_at); } catch { /* storage may be blocked */ }
      this._benchBuild();
    },
    benchLeft() {
      if (!/^\d\d:\d\d$/.test(this.benchLeftAt)) { this.showToast('Pick the time you left', 'deficit'); return null; }
      // the latest moment with that time of day that is not in the future
      let at = benchMin(`${this.benchV.today}T${this.benchLeftAt}`);
      if (at > this.benchNow) at -= 1440;
      return this._benchDo(() => this.api('POST', '/api/freelance/timer/stop', { at: benchIso(at) }));
    },

    // ---------- where a task starts ---------------------------------------------
    benchStartToggle(c) {
      const open = this.benchStartFor === c.id;
      this.benchStartFor = open ? null : c.id;
      if (!open) this.benchStartAt = c.startIso;
    },
    benchStartEdit(c, ev) {
      const el = ev.target;
      clearTimeout(this._benchTypeTimer);
      this.benchTyping = true;
      this._benchTypeTimer = setTimeout(() => this._benchStartGo(c.id, el), BENCH_TYPE_MS);
    },
    async _benchStartGo(id, el) {
      this.benchTyping = false;
      const t = this.benchData.tasks.find(x => x.id === id);
      if (!t) return;
      const was = t.started_at.slice(0, 16), v = el.value;
      if (!/^\d{4}-\d\d-\d\dT\d\d:\d\d$/.test(v)) { el.value = was; return; }
      if (v === was) return;
      const ok = await this._benchDo(async () => {
        await this.api('PUT', `/api/freelance/tasks/${id}`, { started_at: v });
        this.benchStartFor = null;
        this.showToast(`${t.name} · from ${benchDT(benchMin(v))}`, 'neutral', { label: 'Undo', run: () => this._benchDo(() => this.api('PUT', `/api/freelance/tasks/${id}`, { started_at: was })) });
      });
      if (!ok) el.value = was;
    },

    // ---------- correcting a span ---------------------------------------------
    // Select a span of a task lane: its edit row opens in the card; the same span again closes it.
    benchPick(s) {
      const same = this.benchSel === s.key && (this.benchSelIn === null || this.benchSelIn === s.inTask);
      this.benchSel = same ? null : s.key;
      this.benchSelIn = same ? null : s.inTask;
      this._benchBuild();
    },
    // Write a span's new ends and offer to put them back. `s` and `e` are moments (`e` null: it runs).
    async _benchSave(r, s, e) {
      const name = r.names.map(x => x.name).join(' + ') || this._benchTaskName(r.taskId);
      const toastText = `${name} · ${benchSpanText(s, e, this.benchV.today)}`;
      return this._benchDo(async () => {
        await this._benchWrite(r, s, e, false);
        this.showToast(toastText, 'neutral', { label: 'Undo', run: () => this._benchDo(() => this._benchWrite(r, r.sO, r.eO, true)) });
      });
    },
    _benchTaskName(id) {
      const t = this.benchData.tasks.find(x => x.id === id);
      return t ? t.name : '';
    },
    // `exact` writes the span as it was read (the Undo), whatever the ends say
    _benchWrite(r, s, e, exact) {
      const o = r.src;
      if (r.kind === 'me') {
        if (!exact && benchDate(e) !== benchDate(s)) throw new Error('A block of mine stays within one day');
        return this.api('PUT', `/api/freelance/blocks/${o.id}`, {
          date: exact ? o.date : benchDate(s), source_id: o.source_id, start_time: exact ? o.start_time : benchClock(s),
          end_time: exact ? o.end_time : benchClock(e), notes: o.notes,
        });
      }
      const body = {
        started_at: o.started_at, ended_at: o.ended_at, end_source: o.end_source,
        last_seen_at: o.last_seen_at, noticed_at: o.noticed_at, label: o.label,
      };
      if (!exact) {
        if (s !== r.sO) body.started_at = benchIso(s);
        if (!r.running && e !== r.eO) {
          body.ended_at = benchIso(e);
          if (o.end_source === 'seen') body.end_source = 'typed';
        }
      }
      return this.api('PUT', `/api/freelance/machine-spans/${o.id}`, body);
    },
    // The times typed in the edit row save once they stop changing (a time field fires per segment)
    benchEditTime(c, which, ev) {
      const el = ev.target;
      clearTimeout(this._benchTypeTimer);
      this.benchTyping = true;
      this._benchTypeTimer = setTimeout(() => this._benchEditGo(c.edit.key, which, el), BENCH_TYPE_MS);
    },
    async _benchEditGo(key, which, el) {
      this.benchTyping = false;
      const dated = el.type === 'datetime-local';
      const truth = () => {
        const n = this._benchRaw[key];
        if (n) el.value = (dated ? benchIso : benchClock)(which === 's' ? n.sA : n.eA);
      };
      const r = this._benchRaw[key], v = el.value;
      if (!r || !(dated ? /^\d{4}-\d\d-\d\dT\d\d:\d\d$/ : /^\d\d:\d\d$/).test(v)) { truth(); return; }
      const m = dated ? benchMin(v) : Math.floor(r.sO / 1440) * 1440 + benchDayMin(v);
      if (m === (which === 's' ? r.sO : r.eO)) return;
      if (this.benchBusy) { truth(); return; }
      const ok = await this._benchSave(r, which === 's' ? m : r.sO, which === 'e' ? m : r.eO);
      if (!ok) truth();
    },
    // The value of a time input: what the page says, except while it is being typed in
    benchVal(el, v) {
      return document.activeElement === el ? el.value : v;
    },
    benchDelete(c) {
      const r = c.edit ? this._benchRaw[c.edit.key] : null;
      if (!r) return null;
      if (r.kind === 'me' && r.src.also && r.src.also.length > 0) {
        return this._benchTaskOff(r, this.benchSelIn !== null && r.taskIds.includes(this.benchSelIn) ? this.benchSelIn : r.taskId);
      }
      return this._benchDo(async () => {
        let restore;
        if (r.kind === 'me') {
          const full = await this.api('GET', `/api/freelance/blocks/${r.id}`);
          await this.api('DELETE', `/api/freelance/blocks/${r.id}`);
          restore = () => this._benchRestoreBlock(full);
        } else {
          await this.api('DELETE', `/api/freelance/machine-spans/${r.id}`);
          restore = () => this._benchRestoreSpan(r.taskId, r.src);
        }
        this.benchSel = null;
        this.showToast(`Removed ${benchHM(r.minutes)} of ${c.name}`, 'neutral', { label: 'Undo', run: () => this._benchDo(restore) });
      });
    },
    // A block as it was read, written again (its task, its rate and its notes included)
    _benchRestoreBlock(full) {
      const body = {
        date: full.date, source_id: full.source_id, start_time: full.start_time, end_time: full.end_time,
        notes: full.notes, task_id: full.task_id, rate: full.rate,
      };
      if (full.fx_rate) body.fx_rate = full.fx_rate;
      return this.api('POST', '/api/freelance/blocks', body);
    },
    // A machine span as it was read, written again with every old field
    async _benchRestoreSpan(taskId, o) {
      const cut = v => (v ? v.slice(0, 16) : null);
      return this.api('POST', `/api/freelance/tasks/${taskId}/machine-spans`, {
        started_at: cut(o.started_at), ended_at: cut(o.ended_at), end_source: o.end_source,
        last_seen_at: cut(o.last_seen_at), noticed_at: cut(o.noticed_at), label: o.label,
      });
    },

    // A shared block is not deleted: only the task of the lane it was picked in comes off it, and Undo puts it back
    _benchTaskOff(r, taskId) {
      const name = (r.names.find(x => x.id === taskId) || {}).name || '';
      const first = r.src.task_id === taskId;
      return this._benchDo(async () => {
        const full = await this.api('GET', `/api/freelance/blocks/${r.id}`);
        const left = await this.api('DELETE', `/api/freelance/blocks/${r.id}/tasks/${taskId}`);
        const restore = async () => {
          if (first) {
            // it was the first task: it comes back as the first, and the one that took its place stays on as another
            await this.api('PUT', `/api/freelance/blocks/${r.id}`, {
              date: full.date, source_id: full.source_id, start_time: full.start_time, end_time: full.end_time,
              notes: full.notes, task_id: taskId,
            });
            if (left.task_id != null) await this.api('POST', `/api/freelance/blocks/${r.id}/tasks/${left.task_id}`, {});
          } else {
            await this.api('POST', `/api/freelance/blocks/${r.id}/tasks/${taskId}`, {});
          }
        };
        this.benchSel = null;
        this.benchSelIn = null;
        this.showToast(`${name} off ${benchSpanText(r.sO, r.eO, this.benchV.today)}`, 'neutral', { label: 'Undo', run: () => this._benchDo(restore) });
      });
    },

    // ---------- whose time it is ---------------------------------------------------
    // A span of mine becomes the machine's and the other way round, with the same start and end: the new one is
    // written first and the old one deleted after, so a failure loses nothing. One toast, with Undo.
    benchKind(c, kind) {
      const r = c.edit ? this._benchRaw[c.edit.key] : null;
      if (!r || r.kind === kind || r.running || r.names.length > 1) return null;
      const where = benchSpanText(r.sO, r.eO, this.benchV.today);
      const name = c.name;
      return this._benchDo(async () => {
        let undo;
        if (kind === 'machine') {
          const full = await this.api('GET', `/api/freelance/blocks/${r.id}`);
          const made = await this.api('POST', `/api/freelance/tasks/${r.taskId}/machine-spans`, { started_at: benchIso(r.sO), ended_at: benchIso(r.eO), end_source: 'typed' });
          try {
            await this.api('DELETE', `/api/freelance/blocks/${r.id}`);
          } catch (err) {
            await this.api('DELETE', `/api/freelance/machine-spans/${made.id}`).catch(() => {});
            throw err;
          }
          this.benchSel = 'm' + made.id;
          undo = async () => {
            const back = await this._benchRestoreBlock(full);
            await this.api('DELETE', `/api/freelance/machine-spans/${made.id}`).catch(async err => {
              await this.api('DELETE', `/api/freelance/blocks/${back.id}`).catch(() => {});
              throw err;
            });
            this.benchSel = 'b' + back.id;
          };
        } else {
          const o = r.src;
          const made = await this.api('POST', `/api/freelance/tasks/${r.taskId}/my-time`, { start: benchIso(r.sO), end: benchIso(r.eO) });
          const added = made.filter(b => b.action === 'added');
          try {
            await this.api('DELETE', `/api/freelance/machine-spans/${r.id}`);
          } catch (err) {
            for (const b of added) await this.api('DELETE', `/api/freelance/blocks/${b.id}`).catch(() => {});
            throw err;
          }
          this.benchSel = 'b' + made[0].id;
          undo = async () => {
            const back = await this._benchRestoreSpan(r.taskId, o);
            for (const b of added) {
              await this.api('DELETE', `/api/freelance/blocks/${b.id}`).catch(async err => {
                await this.api('DELETE', `/api/freelance/machine-spans/${back.id}`).catch(() => {});
                throw err;
              });
            }
            this.benchSel = 'm' + back.id;
          };
        }
        this.showToast(`${name} · ${where} is ${kind === 'machine' ? "the machine's" : 'yours'}`, 'neutral', { label: 'Undo', run: () => this._benchDo(undo) });
      });
    },

    // ---------- cutting a span in two -------------------------------------------------
    // The server cuts at the middle, to 5 minutes; the second half comes selected. Undo makes one span of the two
    // again from existing calls, in the order that loses no time: a block cannot overlap, so its second half goes
    // first and the first is stretched back (the second comes back if that fails); a machine span is stretched
    // first and its second half goes after.
    benchSplit(c) {
      const r = c.edit ? this._benchRaw[c.edit.key] : null;
      if (!r || !c.edit.canSplit || r.running) return null;
      const mine = r.kind === 'me';
      return this._benchDo(async () => {
        const halves = await this.api('POST', mine ? `/api/freelance/blocks/${r.id}/split` : `/api/freelance/machine-spans/${r.id}/split`, {});
        const second = halves[1];
        this.benchSel = (mine ? 'b' : 'm') + second.id;
        this._benchSeamOn((mine ? 'b' : 'm') + r.id, this.benchSel);
        const undo = async () => {
          const now = mine ? await this.api('GET', `/api/freelance/blocks/${second.id}`) : null;
          if (mine) {
            if (now.start_time !== second.start_time || now.end_time !== second.end_time) throw new Error('The halves were changed since: Undo left them as they are');
            await this.api('DELETE', `/api/freelance/blocks/${second.id}`);
            try {
              await this._benchWrite(r, r.sO, r.eO, true);
            } catch (err) {
              await this._benchRestoreBlock(second).then(back => Promise.all((second.also || []).map(a => this.api('POST', `/api/freelance/blocks/${back.id}/tasks/${a.task_id}`, {})))).catch(() => {});
              throw err;
            }
            this.benchSel = 'b' + r.id;
          } else {
            const spans = await this.api('GET', `/api/freelance/tasks/${r.taskId}`);
            const live = spans.machine_spans.find(m => m.id === second.id);
            if (!live || live.started_at !== second.started_at || live.ended_at !== second.ended_at) throw new Error('The halves were changed since: Undo left them as they are');
            await this._benchWrite(r, r.sO, r.eO, true);
            await this.api('DELETE', `/api/freelance/machine-spans/${second.id}`);
            this.benchSel = 'm' + r.id;
          }
          this.benchSeam = null;
        };
        this.showToast('Split', 'neutral', { label: 'Undo', run: () => this._benchDo(undo) });
      });
    },
    _benchSeamOn(l, r) {
      clearTimeout(this._benchSeamTimer);
      this.benchSeam = { l, r };
      this._benchSeamTimer = setTimeout(() => { this.benchSeam = null; this._benchBuild(); }, BENCH_SEAM_MS);
    },
    // "S" on a selected span cuts it; with nothing selected the key is the page's own (Settings)
    benchSplitKey(ev) {
      if (ev.ctrlKey || ev.altKey || ev.metaKey || this.benchDelFor !== null) return;
      const t = ev.target, tag = t && t.tagName ? t.tagName.toUpperCase() : '';
      if (['INPUT', 'TEXTAREA', 'SELECT'].includes(tag) || (t && t.isContentEditable)) return;
      const card = this.benchV ? this.benchV.groups.flatMap(g => g.cards).find(x => x.edit) : null;
      if (!card) return;
      ev.preventDefault();
      ev.stopPropagation();
      this.benchSplit(card);
    },

    // ---------- deleting a task -----------------------------------------------------
    // The question counts what the server will take: the blocks that are only this task's and its machine spans; a
    // block shared with another task stays on it. My running time on it is discarded, not made a block.
    async benchDeleteOpen(t) {
      if (this.benchBusy) return;
      let d;
      try { d = await this.api('GET', `/api/freelance/tasks/${t.id}`); } catch (e) { this.showToast(e.message, 'deficit'); return; }
      const n = d.blocks.filter(b => (b.also || []).length === 0 && b.task_name === d.name).length, m = d.machine_spans.length;
      const items = [];
      if (n) items.push(`${items.length ? '' : 'its '}${n} block${n === 1 ? '' : 's'}`);
      if (m) items.push(`${items.length ? '' : 'its '}${m} machine span${m === 1 ? '' : 's'}`);
      if (d.running_since) items.push('the time running on it');
      let list = '';
      if (items.length === 1) list = ` and ${items[0]}`;
      else if (items.length > 1) list = `, ${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`;
      this.benchDelText = `Delete ${d.name}${list}?`;
      this.benchDelFor = t.id;
      this.$nextTick(() => { const b = document.querySelector(`[data-del-cancel="${t.id}"]`); if (b) b.focus(); });
    },
    benchDeleteCancel() {
      const id = this.benchDelFor;
      this.benchDelFor = null;
      this.$nextTick(() => { const b = document.querySelector(`[data-del-open="${id}"]`); if (b) b.focus(); });
    },
    benchDeleteGo(t) {
      return this._benchDo(async () => {
        await this.api('DELETE', `/api/freelance/tasks/${t.id}?with_time=true`);
        this.benchDelFor = null;
        if (this.benchSel !== null) this.benchSel = null;
        this.benchGone = t.id;
        this._benchBuild();
        const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        if (!reduced) await new Promise(res => setTimeout(res, BENCH_GONE_MS));
        this.showToast(`Deleted ${t.name}`, 'neutral');
      }).then(ok => {
        this.benchGone = null;
        if (ok) this.$nextTick(() => { const b = document.querySelector('.bn-new'); if (b) b.focus(); });
        return ok;
      });
    },

    // ---------- making time ---------------------------------------------------------
    // A block of mine of BENCH_NEW minutes on a task: centred on `centre` (a moment), or ending now when it is null.
    // Never before the task began, never past now. The API's refusal (an overlap, the range) is the toast.
    benchAdd(id, centre) {
      const t = this.benchData.tasks.find(x => x.id === id);
      if (!t || t.state !== 'open') return null;
      const lo = benchMin(t.started_at), hi = this.benchNow;
      let s, e;
      if (centre !== null) {
        s = Math.round(centre / BENCH_STEP) * BENCH_STEP - BENCH_NEW / 2;
        e = s + BENCH_NEW;
        if (e > hi) { e = hi; s = e - BENCH_NEW; }
        if (s < lo) { s = lo; e = Math.min(hi, s + BENCH_NEW); }
      } else {
        const last = Math.max(lo, ...Object.values(this._benchRaw).filter(r => r.kind === 'me' && r.eA <= hi).map(r => r.eA));
        e = hi;
        s = Math.max(hi - BENCH_NEW, last);
      }
      if (e <= s) { this.showToast('No room before now', 'deficit'); return null; }
      return this._benchDo(async () => {
        const made = await this.api('POST', `/api/freelance/tasks/${id}/my-time`, { start: benchIso(s), end: benchIso(e) });
        const added = made.filter(b => b.action === 'added');
        this.benchSel = 'b' + made[0].id;
        this.benchSelIn = id;
        const undo = async () => { for (const b of added) await this.api('DELETE', `/api/freelance/blocks/${b.id}`); };
        this.showToast(`${t.name} · ${benchSpanText(s, e, this.benchV.today)}`, 'neutral', { label: 'Undo', run: () => this._benchDo(undo) });
      });
    },
    // The moment under a pointer on a lane; null in a fold
    _benchAtX(lane, clientX) {
      const box = lane.getBoundingClientRect();
      const x = ((clientX - (box.left + lane.clientLeft)) / lane.clientWidth) * 100;
      const map = this.benchV.axis.map;
      return benchInFold(map, x) ? null : benchT(map, x);
    },
    // Double click on an empty part of a lane
    benchLaneAdd(ev, c) {
      if (this._benchD || this.benchOv || ev.target.closest('.bn-sp')) return null;
      if (this._benchDouble(ev)) return null;   // the double tap made it already
      const at = this._benchAtX(ev.currentTarget, ev.clientX);
      if (at === null) return null;
      this._benchAdded = { at: performance.now(), x: ev.clientX };
      return this.benchAdd(c.id, at);
    },
    // A double tap makes a double click too: the second one, in the same place, is not a second block
    _benchDouble(ev) {
      const was = this._benchAdded;
      return !!was && performance.now() - was.at < 700 && Math.abs(ev.clientX - was.x) < 30;
    },
    // Double tap, for a finger: a second tap close to the first, on an empty part of the lane
    benchLaneTap(ev, c) {
      if (ev.pointerType === 'mouse' || this._benchD || this.benchOv || ev.target.closest('.bn-sp')) { this._benchTap = null; return null; }
      const last = this._benchTap, at = performance.now();
      if (!last || at - last.at > BENCH_TAP_MS || Math.hypot(ev.clientX - last.x, ev.clientY - last.y) > 30) {
        this._benchTap = { at, x: ev.clientX, y: ev.clientY };
        return null;
      }
      this._benchTap = null;
      const moment = this._benchAtX(ev.currentTarget, ev.clientX);
      if (moment === null || this._benchDouble(ev)) return null;
      this._benchAdded = { at, x: ev.clientX };
      return this.benchAdd(c.id, moment);
    },
    // Keyboard, with the lane itself focused: Enter or "+" adds a block that ends now
    benchLaneKey(ev, c) {
      if (ev.target !== ev.currentTarget || ev.ctrlKey || ev.altKey || ev.metaKey) return null;
      if (ev.key !== 'Enter' && ev.key !== '+') return null;
      ev.preventDefault();
      return this.benchAdd(c.id, null);
    },

    // ---------- the handles -----------------------------------------------------
    // Pointer: the handle captures the pointer, the end follows it in steps of BENCH_STEP inside its limits, a
    // release saves, a cancel puts it back. The axis is frozen for the drag.
    benchGripDown(ev, s, which) {
      if ((ev.pointerType === 'mouse' && ev.button !== 0) || this._benchD || this.benchOv) return;
      const grip = which === 's' ? s.sg : s.eg, el = ev.currentTarget, laneEl = el.closest('.bn-lane');
      const box = laneEl.getBoundingClientRect(), axis = this.benchV.axis;
      const left = box.left + laneEl.clientLeft, width = laneEl.clientWidth;
      const pm = benchT(axis.map, ((ev.clientX - left) / width) * 100);
      this._benchD = { pid: ev.pointerId, key: s.key, which, left, width, axis, off: grip.now - pm, a: grip.min, b: grip.max, el };
      this.benchOv = { key: s.key, which, val: grip.now, axis };
      try { el.setPointerCapture(ev.pointerId); } catch { /* the pointer is gone already */ }
      ev.preventDefault();
      this._benchBuild();
    },
    benchGripMove(ev) {
      const d = this._benchD;
      if (!d || ev.pointerId !== d.pid) return;
      const pm = benchT(d.axis.map, ((ev.clientX - d.left) / d.width) * 100);
      let val = Math.round((pm + d.off) / BENCH_STEP) * BENCH_STEP;
      val = Math.min(Math.max(val, d.a), Math.max(d.a, d.b));
      val = Math.min(Math.max(val, d.axis.lo), d.axis.hi);
      if (this.benchOv && val !== this.benchOv.val) {
        this.benchOv = { ...this.benchOv, val };
        this._benchBuild();
      }
    },
    benchGripUp(ev) {
      const d = this._benchD;
      if (!d || ev.pointerId !== d.pid) return null;
      this._benchD = null;
      try { d.el.releasePointerCapture(ev.pointerId); } catch { /* already let go */ }
      return this._benchSettle();
    },
    // The browser took the gesture (or it was cut short): the span goes back
    benchGripCancel(ev) {
      const d = this._benchD;
      if (!d || ev.pointerId !== d.pid) return;
      this._benchD = null;
      this.benchOv = null;
      this._benchBuild();
    },
    // Keyboard: Left/Right move a step, Shift three, Home/End go to the limit; one request per burst
    benchGripKey(ev, s, which) {
      if (ev.ctrlKey || ev.altKey || ev.metaKey || this._benchD) return;
      const grip = which === 's' ? s.sg : s.eg;
      const dir = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[ev.key] || 0;
      if (!dir && ev.key !== 'Home' && ev.key !== 'End') return;
      ev.preventDefault();
      const here = this.benchOv && this.benchOv.key === s.key && this.benchOv.which === which ? this.benchOv.val : grip.now;
      const n = ev.shiftKey ? 3 : 1;
      let val;
      if (ev.key === 'Home') val = grip.min;
      else if (ev.key === 'End') val = grip.max;
      else val = dir > 0 ? Math.floor(here / BENCH_STEP) * BENCH_STEP + n * BENCH_STEP : Math.ceil(here / BENCH_STEP) * BENCH_STEP - n * BENCH_STEP;
      val = Math.min(Math.max(val, grip.min), Math.max(grip.min, grip.max));
      if (val === here) return;
      this.benchOv = { key: s.key, which, val, axis: (this.benchOv && this.benchOv.axis) || this.benchV.axis };
      this._benchBuild();
      clearTimeout(this._benchKeyTimer);
      this._benchKeyTimer = setTimeout(() => this._benchSettle(), BENCH_KEY_MS);
    },
    // Save what is in flight, or drop it when it came back to where it was
    async _benchSettle() {
      const ov = this.benchOv;
      if (!ov) return;
      if (this.benchBusy) { this._benchKeyTimer = setTimeout(() => this._benchSettle(), 100); return; }
      const r = this._benchRaw[ov.key];
      if (!r || ov.val === (ov.which === 's' ? r.sO : r.eO)) { this.benchOv = null; this._benchBuild(); return; }
      await this._benchSave(r, ov.which === 's' ? ov.val : r.sO, ov.which === 'e' ? ov.val : r.eO);
      const now = this.benchOv;
      if (now && now.key === ov.key && now.val !== ov.val) { this._benchSettle(); return; }   // moved on meanwhile
      this.benchOv = null;
      this._benchBuild();
    },

    // ---------- the log ---------------------------------------------------------
    async benchCopyLog(id) {
      try {
        const rows = await this.api('GET', `/api/freelance/tasks/${id}/log`);
        await navigator.clipboard.writeText(benchLogTable(rows));
        this.showToast('Log copied', 'neutral');
      } catch {
        this.showToast('Could not copy the log', 'deficit');
      }
    },

    // ---------- the rule card and the new-task card -----------------------
    _benchHours(text, what) {
      if (String(text ?? '').trim() === '') return null;
      const n = this.num(text);
      if (!(n > 0)) throw new Error(`${what} must be a number above 0`);
      return n;
    },
    // an amount or hours typed in a field: null when empty, an error with the field's name when it is not a number
    _benchNumber(text, what, zeroOk) {
      if (String(text ?? '').trim() === '') return null;
      const n = this.num(text);
      if (!(zeroOk ? n >= 0 : n > 0)) throw new Error(`${what} must be a number ${zeroOk ? 'from 0 up' : 'above 0'}`);
      return n;
    },
    // the six fields of what a task pays, from a card's inputs
    _benchPayBody(r) {
      if (!r.pay) return { pay_per_task: false };
      return {
        pay_per_task: true,
        on_submit: this._benchNumber(r.onSubmit, 'On submit', true),
        on_accept: this._benchNumber(r.onAccept, 'On acceptance', true),
        hourly_rate: r.hourly ? this._benchNumber(r.rate, 'Rate per hour', false) : null,
        hourly_from: r.hourly ? this._benchNumber(r.hfrom, 'From hour', true) : null,
        hourly_cap: r.hourly ? this._benchNumber(r.cap, 'Up to hour', false) : null,
      };
    },
    _benchPayFields(r) {
      const f = v => (v == null ? '' : this.fmtPlain(v));
      return {
        pay: !!(r && r.pay_per_task), onSubmit: r ? f(r.on_submit) : '', onAccept: r ? f(r.on_accept) : '',
        hourly: !!(r && r.hourly_rate != null), rate: r ? f(r.hourly_rate) : '', hfrom: r ? f(r.hourly_from) : '', cap: r ? f(r.hourly_cap) : '',
      };
    },
    benchHourlyOff(m) {
      Object.assign(m, { hourly: false, rate: '', hfrom: '', cap: '' });
    },
    benchRuleOpen(g) {
      if (this.benchRuleFor === g.id) { this.benchRuleFor = null; return; }
      const r = g.ruleOf;
      this.benchRule = {
        from: this.benchV.today,
        counts: !!(r && r.counts_machine),
        min: r && r.min_hours ? this.fmtPlain(r.min_hours) : '',
        target: r && r.target_hours ? this.fmtPlain(r.target_hours) : '',
        ...this._benchPayFields(r),
      };
      this.benchRuleFor = g.id;
    },
    benchRuleSave(g) {
      return this._benchDo(async () => {
        const r = this.benchRule;
        await this.api('POST', `/api/freelance/projects/${g.id}/rules`, {
          valid_from: r.from,
          counts_machine: r.counts,
          min_hours: this._benchHours(r.min, 'Minimum hours'),
          target_hours: this._benchHours(r.target, 'Target hours'),
          ...this._benchPayBody(r),
        });
        this.benchRuleFor = null;
      });
    },
    benchNewToggle() {
      if (this.benchNewOpen) { this.benchNewClose(); return; }
      if (!this.benchV) return;
      const first = this.benchV.projects[0];
      const src = this.defaultSource();
      this.benchNew = {
        name: '', project: first ? first.id : 'new', pname: '',
        source: src ? String(src.id) : '', counts: false, min: '', target: '', ...BENCH_NO_PAY,
      };
      this.benchNewOpen = true;
      this.$nextTick(() => { if (this.$refs.benchNewName) this.$refs.benchNewName.focus(); });
    },
    benchNewClose() {
      this.benchNewOpen = false;
      this.$nextTick(() => { const b = document.querySelector('.bn-new'); if (b) b.focus(); });
    },
    benchNewSave() {
      const n = this.benchNew, name = n.name.trim();
      if (!name) { this.showToast('Name the task', 'deficit'); return null; }
      return this._benchDo(async () => {
        let projectId = n.project;
        if (projectId === 'new') {
          const pname = n.pname.trim();
          if (!pname) throw new Error('Name the project');
          if (!n.source) throw new Error('Pick an income source');
          const made = await this.api('POST', '/api/freelance/projects', {
            source_id: +n.source, name: pname,
            rule: {
              valid_from: this.benchV.today, counts_machine: n.counts,
              min_hours: this._benchHours(n.min, 'Minimum hours'),
              target_hours: this._benchHours(n.target, 'Target hours'),
              ...this._benchPayBody(n),
            },
          });
          projectId = made.id;
        }
        await this.api('POST', '/api/freelance/tasks', { project_id: +projectId, name });
        this.benchNewClose();
      });
    },
    // Escape closes what is open, the new-task card first, and stops there: the page's own Escape
    // (blur the field, go home) only gets the key when nothing of the bench was open
    benchEsc(ev) {
      if (this.benchDelFor !== null) this.benchDeleteCancel();
      else if (this.benchNewOpen) this.benchNewClose();
      else if (this.benchRuleFor !== null) this.benchRuleFor = null;
      else if (this.benchStartFor !== null) this.benchStartFor = null;
      else if (this.benchSel !== null) { this.benchSel = null; this._benchBuild(); }
      else if (this.benchEndFor !== null) this.benchEndFor = null;
      else if (this.benchSubFor !== null) this.benchSubFor = null;
      else return;
      ev.stopPropagation();
    },
  };
}
