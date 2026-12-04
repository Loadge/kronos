/*
 * Kronos bench: the freelance tasks that run in parallel, seen and driven from one screen.
 *
 * `kronosBench()` returns state and methods that the main component (app.js) spreads into
 * itself; every name starts with `bench`. The server's `now` is the clock: between two reads it
 * is advanced here by the time elapsed since the answer, and every "so far" is derived from it,
 * never from the browser's own date. Every moment sent is "YYYY-MM-DDTHH:MM", local, no zone.
 *
 * The page asks `GET /api/freelance/bench` after every action and every 30 s while the tab is
 * the Freelance one and the document is visible. `_benchBuild` turns the answer into
 * `benchV`, what the template (_tab_bench.html) draws. Every span element carries
 * `data-kind="me|machine"` and `data-id`.
 *
 * A span of a task lane is corrected afterwards: click it to open its edit row, drag a handle
 * (5 minute steps), type its times or delete it. A correction in flight lives in `benchOv`, which
 * `_benchBuild` respects, so a redraw in the middle of a drag or of a held key does not undo it.
 */

const BENCH_COLOURS = 5;          // brass, flex, paid, surplus, deficit: `.bn-c0` to `.bn-c4`
const BENCH_POLL_MS = 30000;      // how old an answer may get before it is read again
const BENCH_TICK_MS = 5000;       // how often the clock is advanced and the drawing redone
const BENCH_STILL_MIN = 120;      // my running time past this asks "Still here?"
const BENCH_STILL_KEY = 'k-bench-still';
const BENCH_MIN_WINDOW = 360;     // every lane is at least this wide, in minutes
const BENCH_STEP = 5;             // a span moves in steps of this many minutes
const BENCH_KEY_MS = 450;         // held keys on a handle make one request, this long after the last
const BENCH_TYPE_MS = 450;        // so does a time typed in segments
const BENCH_NO_PAY = { pay: false, onSubmit: '', onAccept: '', hourly: false, rate: '', hfrom: '', cap: '' };   // what a task pays, as typed
const BENCH_MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

const benchPad = n => String(n).padStart(2, '0');
// "2026-12-03T19:07[:00]" (or a bare date) as minutes of a wall clock with no zone
function benchMin(iso) {
  const long = iso.length >= 16;
  return Date.UTC(+iso.slice(0, 4), +iso.slice(5, 7) - 1, +iso.slice(8, 10),
    long ? +iso.slice(11, 13) : 0, long ? +iso.slice(14, 16) : 0) / 60000;
}
const benchIso = min => new Date(min * 60000).toISOString().slice(0, 16);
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
// minutes of a wall clock → "2 Dec 20:28"
function benchWhen(min) {
  const iso = benchIso(min);
  return `${+iso.slice(8, 10)} ${BENCH_MONTHS[+iso.slice(5, 7) - 1]} ${iso.slice(11)}`;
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
    benchDay: null,        // the day shown; null follows the server's today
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
    benchCT: {},           // what is typed in each source's "Client timer"
    benchSel: null,        // the span whose edit row is open: 'b<id>' (a block of mine) or 'm<id>' (a machine span)
    benchSelIn: null,      // the task whose lane it was picked in (a shared block is in the lane of each of its tasks)
    benchOv: null,         // a correction in flight: { key, which: 's'|'e', val (minutes of the day), lo, hi (frozen window) }
    benchTyping: false,    // a typed time waits to be saved
    _benchD: null,         // the pointer drag in progress
    _benchRaw: {},         // the spans of the last drawing by key, with their saved and their drawn ends
    _benchKeyTimer: null,
    _benchTypeTimer: null,

    // ---------- reading --------------------------------------------------
    async benchStart() {
      if (!this.benchHooked) {
        this.benchHooked = true;
        document.addEventListener('visibilitychange', () => {
          if (document.visibilityState === 'visible' && this.tab === 'freelance') this.benchStart();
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
      if (this.tab !== 'freelance' || document.visibilityState !== 'visible') { this.benchStop(); return; }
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
      const day0 = benchMin(d.day + 'T00:00'), today = d.now.slice(0, 10), isToday = d.day === today;
      const nowRel = now - day0;
      const timer = d.timer, timerMin = timer ? timer.minutes + delta : 0;
      // the tasks I am on, the one I have been on longest first
      const onTasks = timer ? (timer.tasks && timer.tasks.length ? timer.tasks : [{ task_id: timer.task_id, task_name: timer.task_name }]) : [];
      const onIds = onTasks.map(x => x.task_id), onNames = onTasks.map(x => ({ id: x.task_id, name: x.task_name }));
      const clip = (s, e) => { s = Math.max(0, s); e = Math.min(1440, e); return e > s ? [s, e] : null; };

      // every span of the day, in minutes of the day, cut to the day. `sO`/`eO` are its saved ends,
      // `sA`/`eA` the drawn ones (they differ while a correction is in flight), both uncut.
      const ov = this.benchOv;
      const over = (key, s, e) => (!ov || ov.key !== key ? [s, e] : ov.which === 's' ? [ov.val, e] : [s, ov.val]);
      const raw = [];
      for (const b of d.blocks) {
        if (!b.start_time || !b.end_time) continue;   // a block entered as hours has no place on a lane
        const sO = benchDayMin(b.start_time);
        let eO = benchDayMin(b.end_time);
        const wrapped = eO <= sO;                      // older data that crosses midnight: drawn, not corrected here
        if (wrapped) eO += 1440;
        const [sA, eA] = wrapped ? [sO, eO] : over('b' + b.id, sO, eO);
        const c = clip(sA, eA);
        if (c) {
          raw.push({
            key: 'b' + b.id, kind: 'me', id: b.id, taskId: b.task_id, names: benchNames(b), taskIds: benchNames(b).map(x => x.id),
            s: c[0], e: c[1], running: false,
            src: b, sA, eA, sO, eO, startOn: !wrapped, endOn: !wrapped, pick: !wrapped, minutes: b.minutes,
          });
        }
      }
      if (timer) {
        const sO = benchMin(timer.started_at) - day0;
        const c = clip(sO, nowRel);
        if (c) raw.push({ key: 'run', kind: 'me', id: null, taskId: timer.task_id, names: onNames, taskIds: onIds, s: c[0], e: c[1], running: true, sA: sO, eA: nowRel, sO, eO: nowRel, pick: false });
      }
      for (const t of d.tasks) {
        for (const m of t.machine_spans) {
          const sO = benchMin(m.started_at) - day0;
          const eO = m.running ? null : benchMin(m.counted_to) - day0;
          const [sA, eA] = over('m' + m.id, sO, eO === null ? nowRel : eO);
          const c = clip(sA, eA);
          if (c) {
            raw.push({
              key: 'm' + m.id, kind: 'machine', id: m.id, taskId: t.id, names: [], taskIds: [t.id], s: c[0], e: c[1], running: m.running,
              src: m, sA, eA: m.running ? null : eA, sO, eO, startOn: sO >= 0 && sO < 1440,
              endOn: eO !== null && eO >= 0 && eO < 1440, pick: true, minutes: m.minutes,
            });
          }
        }
      }
      this._benchRaw = Object.fromEntries(raw.map(r => [r.key, r]));
      const selRaw = this.benchSel ? raw.find(r => r.key === this.benchSel && r.pick && d.tasks.some(t => r.taskIds.includes(t.id) && t.state === 'open')) : null;
      if (this.benchSel && !selRaw) { this.benchSel = null; this.benchSelIn = null; }   // it was deleted, or the day changed

      // one window for every lane: from the hour of the earliest thing to the hour after the latest
      const pts = raw.flatMap(r => [r.s, r.e]);
      if (isToday && nowRel >= 0 && nowRel <= 1440) pts.push(nowRel);
      if (!pts.length) pts.push(isToday ? Math.min(Math.max(nowRel, 0), 1440) : 9 * 60);
      let lo = Math.floor(Math.min(...pts) / 60) * 60;
      let hi = Math.min(1440, (Math.floor(Math.max(...pts) / 60) + 1) * 60);   // (reassigned below while a drag is on)
      if (hi - lo < BENCH_MIN_WINDOW) {
        if (lo + BENCH_MIN_WINDOW <= 1440) hi = lo + BENCH_MIN_WINDOW;
        else { hi = 1440; lo = 1440 - BENCH_MIN_WINDOW; }
      }
      if (ov && ov.lo != null) { lo = ov.lo; hi = ov.hi; }   // a drag keeps its window, or the pointer would slip
      const pct = x => ((x - lo) / (hi - lo)) * 100;
      const css = x => `${x.toFixed(3)}%`;
      // `inTask`: the lane the span is drawn in (a block shared by two tasks is drawn in both, selected in the one picked)
      const drawn = (r, inTask = null) => ({
        key: r.key, kind: r.kind, id: r.id, running: r.running, left: css(pct(r.s)), width: css(pct(r.e) - pct(r.s)),
        sel: this.benchSel === r.key && (inTask === null || this.benchSelIn === null || this.benchSelIn === inTask),
        drag: !!(ov && ov.key === r.key),
      });
      // How far each end of a span of a task may go, in minutes of the day: never past now, never past its other
      // end minus a step, and a block of mine never into the next block of mine
      const cap = isToday ? Math.max(0, Math.min(nowRel, 1439)) : 1439;
      const lim = r => {
        const others = r.kind === 'me' ? raw.filter(o => o !== r && o.kind === 'me') : [];
        const before = Math.max(0, ...others.filter(o => o.eA <= r.sO).map(o => o.eA));
        const after = Math.min(cap, ...others.filter(o => o.sA >= r.eO).map(o => o.sA));
        const eLo = Math.max(0, r.sO + BENCH_STEP);
        return {
          s: [before, Math.max(before, (r.eO === null ? cap : r.eO) - BENCH_STEP)],
          e: [eLo, Math.max(eLo, r.kind === 'me' ? after : cap)],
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
        const times = `${benchClock(r.sO)} to ${r.eO === null ? 'now' : benchClock(r.eO)}`;
        const own = mine ? 'my' : 'machine';
        out.pick = true;
        out.aria = `${mine ? 'Mine' : 'Machine'}, ${times}, ${benchHM(r.running ? r.minutes + delta : r.minutes)}` + (others.length ? `, shared with ${others.join(' + ')}` : '');
        if (r.startOn) out.sg = { label: `Start of ${own} span, ${times}`, min: L.s[0], max: L.s[1], now: r.sA, text: benchClock(r.sA) };
        if (r.endOn && !r.running) out.eg = { label: `End of ${own} span, ${times}`, min: L.e[0], max: L.e[1], now: r.eA, text: benchClock(r.eA) };
        return out;
      };
      const nowOn = isToday && nowRel >= lo && nowRel <= hi;
      const nowLeft = css(pct(Math.min(Math.max(nowRel, lo), hi)));

      const step = hi - lo > 12 * 60 ? 240 : hi - lo > 8 * 60 ? 120 : 60;
      const ticks = [];
      for (let h = Math.ceil(lo / step) * step; h <= hi; h += step) ticks.push({ label: benchPad((h / 60) % 24), left: css(pct(h)) });

      // the tasks ("Also" is offered on the other tasks of the source I am working for only)
      const sourceOfTimer = timer ? (d.tasks.find(t => t.id === timer.task_id) || {}).source_id : null;
      const groups = [], byProject = new Map();
      for (const t of d.tasks.filter(x => x.state === 'open')) {
        let g = byProject.get(t.project_id);
        if (!g) {
          const p = d.projects.find(x => x.id === t.project_id);
          const rule = p ? this._benchActiveRule(p, d.day) : null;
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
        const edit = !pr ? null : {
          key: pr.key, who: pr.kind === 'me' ? 'you' : 'machine',
          sOn: pr.startOn, eOn: pr.endOn && !pr.running,
          start: benchClock(pr.sA), end: pr.eA === null ? '' : benchClock(pr.eA),
          sText: pr.startOn ? '' : `from ${benchWhen(day0 + pr.sA)}`,
          eText: pr.running ? 'running' : pr.endOn ? '' : `to ${benchWhen(day0 + pr.eA)}`,
        };
        const seen = running.length && running[0].last_seen_at ? benchIso(benchMin(running[0].last_seen_at)).slice(11) : null;
        g.cards.push({
          id: t.id, name: t.name, color: t.id % BENCH_COLOURS,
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
          spans, edit, nowOn, nowLeft, left, under,
          minLabel: min !== null ? `${this.fmtPlain(t.min_hours)} h` : '',
          seen, label: running.length > 1 ? running[0].label || null : null,
          aria: `${t.name}, ${benchHM(minutes)}` + (target !== null ? ` of ${benchHM(target)}` : ''),
        });
      }

      // my lane: every block of the day, whatever task it carries, and my running time
      const run = raw.find(r => r.running && r.kind === 'me');
      const myMinutes = d.blocks.reduce((a, b) => a + b.minutes, 0) + (run ? run.e - run.s : 0);
      const dayLabel = new Date(d.day + 'T12:00:00').toLocaleDateString(this.dateLocale(), { weekday: 'short', day: 'numeric', month: 'short' });
      const you = raw.filter(r => r.kind === 'me').map(r => ({ ...drawn(r), color: r.taskId == null ? null : r.taskId % BENCH_COLOURS }));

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
        const on = t.submitted_on;
        const pay = this._benchPayLine(t.pay);
        return { id: t.id, name: t.name, text: `${t.name} · ${benchHM(t.task_minutes)}` + (pay ? ` · ${pay}` : '') + (on ? ` · submitted ${+on.slice(8, 10)} ${BENCH_MONTHS[+on.slice(5, 7) - 1]}` : '') };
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
        empty: d.tasks.length === 0, groups, you, ticks, timers, submitted, lo, hi,
        youAria: `You, ${benchHM(myMinutes)} on ${dayLabel}`,
        youNowOn: nowOn, nowLeft,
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
    benchStep(n) {
      const to = benchIso(benchMin(this.benchData.day) + n * 1440).slice(0, 10);
      this.benchDay = to >= this.benchV.today ? null : to;
      this.benchEndFor = this.benchSubFor = null;
      this.benchSel = null;
      this.benchOv = null;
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
        body.at = `${this.benchData.day}T${this.benchEndAt}`;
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

    // ---------- correcting a span ---------------------------------------------
    // Select a span of a task lane: its edit row opens in the card; the same span again closes it.
    benchPick(s) {
      const same = this.benchSel === s.key && (this.benchSelIn === null || this.benchSelIn === s.inTask);
      this.benchSel = same ? null : s.key;
      this.benchSelIn = same ? null : s.inTask;
      this._benchBuild();
    },
    // Write a span's new ends and offer to put them back. `s` and `e` are minutes of the day (`e` null: it runs).
    async _benchSave(r, s, e) {
      const name = r.names.map(x => x.name).join(' + ') || this._benchTaskName(r.taskId);
      const toastText = `${name} · ${benchClock(s)} to ${e === null ? 'now' : benchClock(e)}`;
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
      const day = this.benchData.day, o = r.src;
      if (r.kind === 'me') {
        return this.api('PUT', `/api/freelance/blocks/${o.id}`, {
          date: o.date, source_id: o.source_id, start_time: exact ? o.start_time : benchClock(s),
          end_time: exact ? o.end_time : benchClock(e), notes: o.notes,
        });
      }
      const body = {
        started_at: o.started_at, ended_at: o.ended_at, end_source: o.end_source,
        last_seen_at: o.last_seen_at, noticed_at: o.noticed_at, label: o.label,
      };
      if (!exact) {
        if (s !== r.sO) body.started_at = `${day}T${benchClock(s)}`;
        if (!r.running && e !== r.eO) {
          body.ended_at = `${day}T${benchClock(e)}`;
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
      const truth = () => { const n = this._benchRaw[key]; if (n) el.value = benchClock(which === 's' ? n.sA : n.eA); };
      const r = this._benchRaw[key], v = el.value;
      if (!r || !/^\d\d:\d\d$/.test(v)) { truth(); return; }
      const m = benchDayMin(v);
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
          restore = () => {
            const body = {
              date: full.date, source_id: full.source_id, start_time: full.start_time, end_time: full.end_time,
              notes: full.notes, task_id: full.task_id, rate: full.rate,
            };
            if (full.fx_rate) body.fx_rate = full.fx_rate;
            return this.api('POST', '/api/freelance/blocks', body);
          };
        } else {
          await this.api('DELETE', `/api/freelance/machine-spans/${r.id}`);
          restore = async () => {
            const o = r.src;
            const made = await this.api('POST', `/api/freelance/tasks/${r.taskId}/machine/start`, { at: o.started_at.slice(0, 16), label: o.label });
            try {
              await this._benchWrite({ ...r, id: made.id, src: { ...o, id: made.id } }, 0, 0, true);
            } catch (err) {
              await this.api('DELETE', `/api/freelance/machine-spans/${made.id}`).catch(() => {});
              throw err;
            }
          };
        }
        this.benchSel = null;
        this.showToast(`Removed ${benchHM(r.minutes)} of ${c.name}`, 'neutral', { label: 'Undo', run: () => this._benchDo(restore) });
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
        this.showToast(`${name} off ${benchClock(r.sO)} to ${benchClock(r.eO)}`, 'neutral', { label: 'Undo', run: () => this._benchDo(restore) });
      });
    },

    // ---------- the handles -----------------------------------------------------
    // Pointer: the handle captures the pointer, the end follows it in steps of BENCH_STEP inside its limits, a
    // release saves, a cancel puts it back. The window of the lane is frozen for the drag.
    benchGripDown(ev, s, which) {
      if ((ev.pointerType === 'mouse' && ev.button !== 0) || this._benchD || this.benchOv) return;
      const grip = which === 's' ? s.sg : s.eg, el = ev.currentTarget, laneEl = el.closest('.bn-lane');
      const box = laneEl.getBoundingClientRect(), v = this.benchV;
      const left = box.left + laneEl.clientLeft, width = laneEl.clientWidth;
      const pm = v.lo + ((ev.clientX - left) / width) * (v.hi - v.lo);
      this._benchD = { pid: ev.pointerId, key: s.key, which, left, width, lo: v.lo, hi: v.hi, off: grip.now - pm, a: grip.min, b: grip.max, el };
      this.benchOv = { key: s.key, which, val: grip.now, lo: v.lo, hi: v.hi };
      try { el.setPointerCapture(ev.pointerId); } catch { /* the pointer is gone already */ }
      ev.preventDefault();
      this._benchBuild();
    },
    benchGripMove(ev) {
      const d = this._benchD;
      if (!d || ev.pointerId !== d.pid) return;
      const pm = d.lo + ((ev.clientX - d.left) / d.width) * (d.hi - d.lo);
      let val = Math.round((pm + d.off) / BENCH_STEP) * BENCH_STEP;
      val = Math.min(Math.max(val, d.a), Math.max(d.a, d.b));
      val = Math.min(Math.max(val, d.lo), d.hi);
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
      this.benchOv = { key: s.key, which, val, lo: null, hi: null };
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
      const first = this.benchV && this.benchV.projects[0];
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
      if (this.benchNewOpen) this.benchNewClose();
      else if (this.benchRuleFor !== null) this.benchRuleFor = null;
      else if (this.benchSel !== null) { this.benchSel = null; this._benchBuild(); }
      else if (this.benchEndFor !== null) this.benchEndFor = null;
      else if (this.benchSubFor !== null) this.benchSubFor = null;
      else return;
      ev.stopPropagation();
    },
  };
}
