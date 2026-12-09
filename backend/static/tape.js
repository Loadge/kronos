/*
 * Kronos tape: the Tasks page. Time is written by hand on a strip that scrolls left and right.
 * Nothing runs: every block and machine span has a start and an end, and one ahead of now is a plan.
 *
 * `kronosTape()` returns state and methods that the main component (app.js) spreads into itself;
 * every name starts with `tape`. The server's `now` is the clock: the page asks
 * `GET /api/freelance/bench?from&to` for the days it has loaded (14 more on either side when the
 * tape is scrolled near an end), and every figure, plan flag and amount comes from that answer.
 * Inside this file a moment is a number: minutes of a wall clock with no zone (`tapeMin`), counted
 * from the midnight of the first loaded day (`origin`) when drawn.
 *
 * What is drawn (`tapeV`) is rebuilt from the answer by `_tapeBuild`; a correction in flight (a drag, held
 * keys) lives in `tapeOv`, which the drawing respects, so a redraw does not undo it.
 */

const TAPE_ZOOMS = [0.25, 0.5, 1, 2];   // pixels per minute
const TAPE_ZOOM0 = 1;
const TAPE_STEP = 5;                    // a block moves in steps of this many minutes
const TAPE_NEW = 30;                    // minutes of a block made by a double click
const TAPE_MORE_DAYS = 14;              // days asked for when the tape is scrolled near an end
const TAPE_EDGE_PX = 500;               // "near an end"
const TAPE_FIRST_BACK = 7;              // days loaded before today at first
const TAPE_FIRST_AHEAD = 7;             // and after
const TAPE_POLL_MS = 30000;
const TAPE_KEY_MS = 400;                // held keys make one request, this long after the last
const TAPE_FX_MS = 900;                 // how long a merge or a submit is marked
const TAPE_GONE_MS = 260;               // a deleted task's lane folds for this long
const TAPE_TAP_MS = 350;                // two taps this close are a double tap
const TAPE_COLOURS = 7;                 // `.tp-c0` to `.tp-c6`, by the task's position
const TAPE_MIN_W = 10;                  // a block is never drawn narrower than this (px)
const TAPE_GRIP = 10;                   // an end is grabbed this far into a block (px), a third of it at most
const TAPE_GRIP_OUT = 5;                // and this far outside it
const TAPE_GRIPS_W = 30;                // a block this wide shows its grips
const TAPE_FRICTION = 0.955;            // a thrown tape keeps this much of its speed each frame, as the dial does
const TAPE_THROW_MIN = 0.02;            // px/ms: slower than this it is at rest
const TAPE_THROW_MAX = 6;
const TAPE_STILL_MS = 90;               // held still this long before letting go: no throw
const TAPE_WIDE = '(min-width: 641px)'; // every line of the list shows its fields
const TAPE_DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const TAPE_MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

const tapePad = n => String(n).padStart(2, '0');
// "2026-12-03T19:07[:00]" (or a bare date) as minutes of a wall clock with no zone
function tapeMin(iso) {
  const long = iso.length >= 16;
  return Date.UTC(+iso.slice(0, 4), +iso.slice(5, 7) - 1, +iso.slice(8, 10),
    long ? +iso.slice(11, 13) : 0, long ? +iso.slice(14, 16) : 0) / 60000;
}
const tapeIso = min => new Date(min * 60000).toISOString().slice(0, 16);
const tapeDate = min => tapeIso(min).slice(0, 10);
const tapeDayStart = min => Math.floor(min / 1440) * 1440;
// the one formatter of the page: 200 -> "3:20"
function tapeHM(min) {
  const m = Math.max(0, Math.round(min));
  return `${Math.floor(m / 60)}:${tapePad(m % 60)}`;
}
const tapeClock = min => {
  const x = ((Math.round(min) % 1440) + 1440) % 1440;
  return `${tapePad(Math.floor(x / 60))}:${tapePad(x % 60)}`;
};
const tapeDayText = min => {
  const d = new Date(min * 60000);
  return `${TAPE_DAYS[d.getUTCDay()]} ${d.getUTCDate()}`;
};
const tapeStamp = min => `${tapeDayText(min)} ${tapeClock(min)}`;
const tapeDayLong = min => `${tapeDayText(min)} ${TAPE_MONTHS[new Date(min * 60000).getUTCMonth()]}`;
const tapeStampLong = min => {
  const d = new Date(min * 60000);
  return `${TAPE_DAYS[d.getUTCDay()]} ${d.getUTCDate()} ${TAPE_MONTHS[d.getUTCMonth()]} ${tapeClock(min)}`;
};
// a span as a line says it: "Mon 7 09:00 to 11:00", "Mon 7 23:00 to Tue 8 01:30"
const tapeSpanText = (s, e) => `${tapeStamp(s)} to ${tapeDate(s) === tapeDate(e) || (e % 1440 === 0 && e - s <= 1440 && tapeDate(e - 1) === tapeDate(s)) ? tapeClock(e) : tapeStamp(e)}`;
const tapeLetter = i => (i < 26 ? String.fromCharCode(65 + i) : String(i + 1));
const tapeSnap = m => Math.round(m / TAPE_STEP) * TAPE_STEP;

function kronosTape() {
  return {
    // ---------- tape ---------------------------------------------------
    tapeData: null,        // the last answer of GET /api/freelance/bench
    tapeV: null,           // what it draws (see _tapeBuild)
    tapeTicks: [],         // the ruler's labels in view
    tapeFrom: '',          // the first and last day loaded, "YYYY-MM-DD"
    tapeTo: '',
    tapeZ: TAPE_ZOOM0,
    tapeBase: 0,           // the server's `now` of that answer, in minutes
    tapeAt: 0,             // performance.now() when it came
    tapeSeq: 0,            // an answer that is overtaken by a newer one is dropped
    tapePicked: null,      // the task picked
    tapeSel: null,         // the block picked: 'b<id>' (mine) or 'm<id>' (a machine block)
    tapeMsg: '',           // the page's one message line
    tapeMsgOk: false,
    tapeOv: null,          // a correction in flight: { kind, id, task, s, e }
    tapeLoading: false,    // days are being added at an end
    tapeNewOpen: false,
    tapeNewForm: { project: '', name: '', pname: '', source: '' },
    tapeRangeOpen: false,
    tapeDel: null,         // the question "Delete task A and its 4 blocks?": { id, text }
    tapeGone: null,        // the task whose lane is folding away
    tapeFx: null,          // what is marked for a moment: { kind: 'merge'|'submit', key }
    _tapeD: null,          // the pointer drag in progress
    _tapeTimer: null,
    _tapeKeyTimer: null,
    _tapeFxTimer: null,
    _tapeHooked: false,
    _tapeRaf: 0,
    _tapeItems: {},        // the blocks of the last drawing by key, as saved
    _tapeTap: null,
    _tapeAddedAt: null,
    _tapeSaving: null,
    _tapeKeyFlush: null,   // the key move waiting for TAPE_KEY_MS, to send now
    _tapeLast: null,       // the newest read of the bench, as a promise
    _tapeGlideRaf: 0,      // the tape is still moving after being thrown
    tapeWide: window.matchMedia(TAPE_WIDE).matches,

    // ---------- reading ------------------------------------------------
    async tapeStart() {
      if (!this._tapeHooked) {
        this._tapeHooked = true;
        document.addEventListener('visibilitychange', () => {
          // back on the page: read again where the tape is, without losing the place
          if (document.visibilityState !== 'visible' || this.tab !== 'tasks') return;
          if (!this._tapeTimer) this._tapeTimer = setInterval(() => this._tapeTick(), TAPE_POLL_MS);
          this.tapeLoad();
        });
      }
      if (!this._tapeTimer) this._tapeTimer = setInterval(() => this._tapeTick(), TAPE_POLL_MS);
      this.tapeFrom = '';
      this.tapeTo = '';
      await this.tapeLoad(true);
    },
    _tapeTick() {
      if (this.tab !== 'tasks' || document.visibilityState !== 'visible') {
        clearInterval(this._tapeTimer);
        this._tapeTimer = null;
        return;
      }
      const a = document.activeElement;
      if (this.tapeOv || this._tapeD || (a && a.matches && a.matches('input, select, textarea'))) return;
      this.tapeLoad();
    },
    tapeNowMin() {
      return this.tapeBase + Math.floor((performance.now() - this.tapeAt) / 60000);
    },
    tapeLoad(first = false) {
      const read = this._tapeRead(first);
      this._tapeLast = read;
      return read;
    },
    async _tapeRead(first) {
      const seq = ++this.tapeSeq;
      let data;
      try {
        const q = this.tapeFrom ? `?from=${this.tapeFrom}&to=${this.tapeTo}` : '';
        data = await this.api('GET', '/api/freelance/bench' + q);
        if (first) {
          const today = tapeMin(data.now.slice(0, 10));
          const from = tapeDate(today - TAPE_FIRST_BACK * 1440), to = tapeDate(today + TAPE_FIRST_AHEAD * 1440);
          this.tapeFrom = from;
          this.tapeTo = to;
          if (data.from !== from || data.to !== to) data = await this.api('GET', `/api/freelance/bench?from=${from}&to=${to}`);
        }
      } catch (e) {
        if (seq === this.tapeSeq) this.tapeSay(e.message);
        return;
      }
      if (seq !== this.tapeSeq) return;
      this.tapeData = data;
      this.tapeBase = tapeMin(data.now);
      this.tapeAt = performance.now();
      if (!data.tasks.some(t => t.id === this.tapePicked)) { this.tapePicked = data.tasks.length ? data.tasks[0].id : null; this.tapeSel = null; }
      this._tapeBuild();
      if (this.tapeSel && !this._tapeItems[this.tapeSel]) { this.tapeSel = null; this._tapeBuild(); }
      if (first) {
        this.$nextTick(() => { this.tapeGoto(this.tapeNowMin()); this._tapeRuler(); });
      } else {
        this.$nextTick(() => this._tapeRuler());
      }
    },
    tapeSay(text, ok = false) {
      this.tapeMsg = text || '';
      this.tapeMsgOk = !!ok && !!text;
    },
    _tapeEl() { return this.$refs.tapeScroll || document.querySelector('.tp-scroll'); },
    // the window changed size: the list shows fields on every line or only on the picked one
    tapeFit() {
      const wide = window.matchMedia(TAPE_WIDE).matches;
      if (wide !== this.tapeWide) this.tapeWide = wide;
      this._tapeRuler();
    },

    // ---------- drawing ------------------------------------------------
    _tapeBuild() {
      const d = this.tapeData;
      if (!d) { this.tapeV = null; return; }
      const px = TAPE_ZOOMS[this.tapeZ];
      const origin = tapeMin(this.tapeFrom + 'T00:00');
      const days = Math.round((tapeMin(this.tapeTo + 'T00:00') - origin) / 1440) + 1;
      const now = this.tapeNowMin();
      const tasks = d.tasks;
      const letterOf = new Map(tasks.map((t, i) => [t.id, tapeLetter(i)]));
      const byId = new Map(tasks.map(t => [t.id, t]));

      // every block of mine once (a shared one is on several tasks), every machine block of the tasks
      const items = {};
      for (const t of tasks) {
        for (const b of t.blocks) {
          if (!b.start_time || !b.end_time || items['b' + b.id]) continue;
          const day = tapeMin(b.date + 'T00:00');
          const s = day + (+b.start_time.slice(0, 2)) * 60 + +b.start_time.slice(3, 5);
          const e = day + (+b.end_time.slice(0, 2)) * 60 + +b.end_time.slice(3, 5);
          items['b' + b.id] = {
            key: 'b' + b.id, kind: 'me', id: b.id, s, e, planned: b.planned, tasks: b.task_ids.filter(i => byId.has(i)),
            notes: b.notes || '', source: t.source_id,
          };
        }
        for (const m of t.machine_spans) {
          items['m' + m.id] = {
            key: 'm' + m.id, kind: 'machine', id: m.id, s: tapeMin(m.started_at), e: tapeMin(m.ended_at), planned: m.planned,
            tasks: [t.id], notes: m.label || '', source: t.source_id,
          };
        }
      }
      this._tapeItems = items;
      // the days a Day field offers: the ones loaded, and the field's own day when it is outside them
      const dayList = [];
      for (let i = 0; i < days; i++) dayList.push({ v: tapeDate(origin + i * 1440), t: tapeDayLong(origin + i * 1440) });
      const daysWith = v => (!v || dayList.some(x => x.v === v) ? dayList
        : [...dayList, { v, t: tapeDayLong(tapeMin(v)) }].sort((a, b) => (a.v < b.v ? -1 : 1)));

      const ov = this.tapeOv;
      const shown = it => (ov && ov.kind === it.kind && ov.id === it.id ? { ...it, s: ov.s, e: ov.e } : it);
      const all = Object.values(items).map(shown).sort((a, b) => a.s - b.s || a.id - b.id);

      const lanes = tasks.map((t, i) => {
        const mine = all.filter(it => it.tasks.includes(t.id));
        const started = tapeMin(t.started_at);
        const ended = t.submitted_at ? tapeMin(t.submitted_at) : null;
        const picked = t.id === this.tapePicked;
        return {
          id: t.id, name: t.name, letter: '', colour: t.position % TAPE_COLOURS,
          picked, state: t.state, done: t.state !== 'open', gone: this.tapeGone === t.id,
          pre: Math.max(0, Math.min((started - origin) * px, days * 1440 * px)),
          post: ended === null ? null : Math.max(0, (ended - origin) * px),
          fxSubmit: !!(this.tapeFx && this.tapeFx.kind === 'submit' && this.tapeFx.key === 't' + t.id),
          items: mine.map(it => {
            const others = it.tasks.filter(x => x !== t.id).map(x => byId.get(x).name);
            const width = Math.max((it.e - it.s) * px, TAPE_MIN_W);
            const sel = this.tapeSel === it.key;
            return {
              key: `${it.key}-${t.id}`, id: it.id, kind: it.kind, task: t.id, item: it.key,
              left: (it.s - origin) * px, width, planned: it.planned, shared: it.tasks.length > 1, sel,
              cls: `tp-c${t.position % TAPE_COLOURS} ${it.kind === 'me' ? 'is-me' : 'is-machine'}` + (it.planned ? ' is-plan' : '')
                + (it.tasks.length > 1 ? ' is-shared' : '') + (sel ? ' is-sel' : '') + (width >= TAPE_GRIPS_W ? ' has-grips' : '')
                + (this.tapeFx && this.tapeFx.kind === 'merge' && this.tapeFx.key === it.key ? ' tp-fx-merge' : ''),
              tab: picked ? 0 : -1,
              aria: `${it.kind === 'me' ? 'Mine' : 'Machine'}, ${tapeSpanText(it.s, it.e)}, ${tapeHM(it.e - it.s)}`
                + (it.planned ? ', planned' : '') + (others.length ? `, shared with ${others.join(' + ')}` : ''),
            };
          }),
        };
      });
      // the letter of each lane, by the task's place in the list
      lanes.forEach((l, i) => { l.letter = tapeLetter(i); });

      const pt = byId.get(this.tapePicked) || null;
      let panel = null;
      if (pt) {
        let lastDay = '';
        const rows = all.filter(it => it.tasks.includes(pt.id)).map(it => {
          const day = tapeDate(it.s), endDay = tapeDate(it.e);
          // the day is said once, over the first line of it
          const head = day === lastDay ? '' : tapeDayLong(it.s);
          lastDay = day;
          const sel = this.tapeSel === it.key;
          return {
            key: it.key, kind: it.kind, id: it.id, sel, head,
            plate: `tp-c${pt.position % TAPE_COLOURS} ${it.kind === 'me' ? 'is-me' : 'is-machine'}${it.planned ? ' is-plan' : ''}`,
            kindText: it.kind === 'me' ? 'You' : 'Machine', kindTitle: it.kind === 'me' ? 'Turn into a machine block' : 'Turn into a block of mine',
            text: `${tapeSpanText(it.s, it.e)} · ${it.kind === 'me' ? 'you' : 'machine'}`
              + (it.tasks.length > 1 ? ` · ${it.tasks.map(x => letterOf.get(x)).join(' ')}` : '')
              + ` · ${tapeHM(it.e - it.s)}${it.planned ? ' planned' : ''}`,
            day, days: daysWith(day), start: tapeClock(it.s), end: tapeClock(it.e), endDay, endDays: daysWith(endDay),
            endDayShown: endDay !== day && it.e % 1440 !== 0,
            note: it.notes, dur: tapeHM(it.e - it.s), planned: it.planned,
            chips: it.kind !== 'me' ? [] : tasks.filter(x => x.source_id === it.source && (x.state === 'open' || it.tasks.includes(x.id)))
              .map(x => ({ id: x.id, name: x.name, letter: letterOf.get(x.id), cls: it.tasks.includes(x.id) ? `is-on tp-c${x.position % TAPE_COLOURS}` : '', on: it.tasks.includes(x.id), last: it.tasks.length === 1 && it.tasks.includes(x.id) })),
          };
        });
        const counted = pt.counted_minutes, target = pt.target_minutes;
        const startedAt = tapeMin(pt.started_at);
        panel = {
          id: pt.id, name: pt.name, state: pt.state, verdict: pt.verdict, submitted: pt.state !== 'open',
          figure: target ? `${tapeHM(counted)} / ${tapeHM(target)}` : tapeHM(counted),
          met: !!target && counted >= target,
          pays: pt.state !== 'open' ? this.fmtMoney(pt.pays, pt.currency) : '',
          range: pt.submitted_at ? `${tapeStampLong(startedAt)} - ${tapeStampLong(tapeMin(pt.submitted_at))}` : `${tapeStampLong(startedAt)} - open`,
          startDay: tapeDate(startedAt), startTime: tapeClock(startedAt), startDays: daysWith(tapeDate(startedAt)),
          endDays: daysWith(pt.submitted_at ? tapeDate(tapeMin(pt.submitted_at)) : ''),
          endDay: pt.submitted_at ? tapeDate(tapeMin(pt.submitted_at)) : '', endTime: pt.submitted_at ? tapeClock(tapeMin(pt.submitted_at)) : '',
          fx: !!(this.tapeFx && this.tapeFx.kind === 'submit' && this.tapeFx.key === 't' + pt.id),
          rows,
          // what the columns of the list need room for, so every line has the same ones
          anyEndDay: rows.some(r => r.endDayShown), anyPlan: rows.some(r => r.planned),
          chipsMax: Math.max(0, ...rows.map(r => (r.chips.length > 1 ? r.chips.length : 0))),
        };
      }
      this.tapeV = {
        px, origin, width: days * 1440 * px, dayPx: 1440 * px, hourPx: 60 * px, nowLeft: (now - origin) * px,
        lanes, panel, canNew: this.liveSources().length > 0,
        projects: d.projects.filter(p => !p.archived),
        zoomIn: this.tapeZ < TAPE_ZOOMS.length - 1, zoomOut: this.tapeZ > 0,
      };
    },

    // the ruler's labels for what is in view, and a screen on each side
    _tapeRuler() {
      const v = this.tapeV, el = this._tapeEl();
      if (!v || !el) { this.tapeTicks = []; return; }
      const px = v.px, cw = el.clientWidth || 600;
      const lo = Math.max(0, Math.floor((el.scrollLeft - cw) / px / 60) * 60), hi = (el.scrollLeft + cw * 2) / px;
      const stride = px >= 1 ? 60 : px >= 0.5 ? 180 : 360;
      const out = [];
      for (let m = Math.ceil(lo / stride) * stride; m <= hi; m += stride) {
        const t = v.origin + m, midnight = m % 1440 === 0;
        out.push({ key: m, left: m * px + 3, text: midnight ? tapeDayText(t) : tapeClock(t), day: midnight });
      }
      this.tapeTicks = out;
    },
    tapeScroll() {
      if (this._tapeRaf) return;
      this._tapeRaf = requestAnimationFrame(() => {
        this._tapeRaf = 0;
        this._tapeRuler();
        this._tapeEdge();
      });
    },
    // near an end: ask for more days there, and keep the tape where it was
    async _tapeEdge() {
      const el = this._tapeEl(), v = this.tapeV;
      if (!el || !v || this.tapeLoading || !this.tapeFrom) return;
      const left = el.scrollLeft < TAPE_EDGE_PX, right = el.scrollWidth - el.scrollLeft - el.clientWidth < TAPE_EDGE_PX;
      if (!left && !right) return;
      this.tapeLoading = true;
      const oldOrigin = v.origin;
      if (left) this.tapeFrom = tapeDate(tapeMin(this.tapeFrom) - TAPE_MORE_DAYS * 1440);
      else this.tapeTo = tapeDate(tapeMin(this.tapeTo) + TAPE_MORE_DAYS * 1440);
      await this.tapeLoad();
      if (left && this.tapeV) {
        // Alpine has drawn the new width by now; the tape moves by what was added in front of it,
        // from where it is: it may have gone on moving while the days were read
        el.scrollLeft += (oldOrigin - this.tapeV.origin) * this.tapeV.px;
        this._tapeRuler();
      }
      this.tapeLoading = false;
    },
    tapeGoto(min) {
      const el = this._tapeEl(), v = this.tapeV;
      if (!el || !v) return;
      this._tapeGlideStop();
      el.scrollLeft = (min - v.origin) * v.px - el.clientWidth / 2;
    },
    tapeNow() { this.tapeGoto(this.tapeNowMin()); },
    tapeZoom(step) {
      const el = this._tapeEl(), v = this.tapeV;
      if (!el || !v) return;
      const next = this.tapeZ + step;
      if (next < 0 || next >= TAPE_ZOOMS.length) return;
      const mid = v.origin + (el.scrollLeft + el.clientWidth / 2) / v.px;
      this.tapeZ = next;
      this._tapeBuild();
      this.$nextTick(() => { this.tapeGoto(mid); this._tapeRuler(); });
    },

    // ---------- picking ------------------------------------------------
    tapePickTask(id) {
      this.tapePicked = id;
      this.tapeSel = null;
      this.tapeRangeOpen = false;
      this.tapeDel = null;
      this.tapeSay('');
      this._tapeBuild();
    },
    tapePick(item, task) {
      this.tapePicked = task;
      this.tapeSel = item;
      this.tapeDel = null;
      this.tapeSay('');
      this._tapeBuild();
    },
    // a field of a line has the focus: its block is the picked one
    tapeRowFocus(key) {
      if (this.tapeSel === key) return;
      this.tapeSel = key;
      this.tapeDel = null;
      this._tapeBuild();
    },
    // a line of the list: pick it and bring it into view
    tapePickLine(row) {
      this.tapePick(row.key, this.tapePicked);
      const it = this._tapeItems[row.key], el = this._tapeEl(), v = this.tapeV;
      if (it && el && v) {
        const l = (it.s - v.origin) * v.px, r = (it.e - v.origin) * v.px;
        if (l < el.scrollLeft || r > el.scrollLeft + el.clientWidth) el.scrollLeft = (l + r) / 2 - el.clientWidth / 2;
      }
    },
    tapeFocusItem(key, task) {
      this.$nextTick(() => {
        const el = document.querySelector(`.tp-lane[data-task="${task}"] .tp-bl[data-item="${key}"]`) || document.querySelector(`.tp-bl[data-item="${key}"]`);
        if (el) el.focus();
        else this.tapeFocusLab(task);
      });
    },
    tapeFocusLab(task) {
      this.$nextTick(() => {
        const el = document.querySelector(`.tp-lab[data-task="${task}"]`) || document.querySelector('.tp-new');
        if (el) el.focus();
      });
    },
    _tapeFxOn(kind, key) {
      this.tapeFx = { kind, key };
      this._tapeBuild();
      clearTimeout(this._tapeFxTimer);
      this._tapeFxTimer = setTimeout(() => { this.tapeFx = null; this._tapeBuild(); }, TAPE_FX_MS);
    },

    // ---------- writing ------------------------------------------------
    _tapeTask(id) { return this.tapeData.tasks.find(t => t.id === id); },
    // "Merged with the machine block 14:00-15:30": the blocks a write swallowed, told by their old times
    _tapeMerged(ids, before) {
      const was = (ids || []).map(i => before['m' + i]).filter(Boolean);
      if (!ids || !ids.length) return '';
      if (was.length === 1) return `Merged with the machine block ${tapeClock(was[0].s)}-${tapeClock(was[0].e)}`;
      return `Merged with ${ids.length} machine blocks`;
    },
    // Write a block of mine or a machine block as it should be; a refusal puts it back and says why
    async tapeWrite(item, s, e) {
      const it = this._tapeItems[item.key || item];
      if (!it) return;
      // one save at a time, in the order they were made: a later one never lands first
      const earlier = this._tapeSaving;
      let saved;
      this._tapeSaving = new Promise(r => { saved = r; });
      await earlier;
      const before = this._tapeItems;
      const task = this.tapePicked;
      let said = '', fx = null;
      try {
        if (it.kind === 'me') {
          const day = tapeDayStart(s);
          let end = e;
          if (end === day + 1440) end = day + 1439;
          if (s < day || end > day + 1439) throw new Error('A block of mine stays within one day');
          await this.api('PUT', `/api/freelance/blocks/${it.id}`, {
            date: tapeDate(s), source_id: it.source, start_time: tapeClock(s), end_time: tapeClock(end), notes: it.notes || null,
          });
        } else {
          const out = await this.api('PUT', `/api/freelance/machine-spans/${it.id}`, { started_at: tapeIso(s), ended_at: tapeIso(e), label: it.notes || null });
          said = this._tapeMerged(out.merged, before);
          if (said) fx = 'm' + it.id;
        }
        it.s = s; it.e = e;   // saved: the next key or drag starts from here, read again or not
        this.tapeSay(said, true);
      } catch (err) {
        this.tapeSay(err.message);
      }
      saved();
      // a later drag of the same block may have drawn over this one already: leave that
      await this._tapeSettle();
      const ov = this.tapeOv;
      if (ov && ov.id === it.id && ov.kind === it.kind && ov.s === s && ov.e === e) { this.tapeOv = null; this._tapeBuild(); }
      if (fx) this._tapeFxOn('merge', fx);
      this._tapeRestoreRows();
      // the block may have been redrawn under the focus (a merge gives it another id): give it back, but
      // only when nothing has it. A save that ends late never takes it from where the user has gone since.
      const key = it.key, at = document.activeElement;
      if (this._tapeItems[key] && (!at || at === document.body)) this.tapeFocusItem(key, task);
    },
    // the newest read of the bench, once no newer one has started: what is drawn is what is saved.
    // A read overtaken by a newer one draws nothing, so a focus given after it finds no block.
    async _tapeSettle() {
      await this.tapeLoad();
      for (let last = this._tapeLast; last; last = this._tapeLast === last ? null : this._tapeLast) await last;
    },
    // a move made with the keys waits TAPE_KEY_MS for more keys: a split, a turn or a delete pressed
    // in that time sends it first, so it acts on the block where the keys left it
    _tapeFlushKeys() {
      const f = this._tapeKeyFlush;
      if (!f) return;
      clearTimeout(this._tapeKeyTimer);
      this._tapeKeyFlush = null;
      f();
    },
    // a refusal leaves what was typed in a field: put the saved value back
    _tapeRestoreRows() {
      this.$nextTick(() => {
        document.querySelectorAll('.tp-row [data-v], .tp-rangeform [data-v]').forEach(i => { if (i.value !== i.dataset.v) i.value = i.dataset.v; });
      });
    },
    // the fields of the picked line: Day, Start, End (and End day) read together
    tapeRowEdit(ev, key) {
      const row = ev.target.closest('.tp-row');
      const q = l => row.querySelector(`[aria-label="${l}"]`);
      const it = this._tapeItems[key];
      // the Day field is on the picked line only: a line that is not picked keeps the day of its block
      const dayEl = q('Day'), day = dayEl ? dayEl.value : it ? tapeDate(it.s) : '';
      const st = q('Start').value, en = q('End').value, ed = q('End day');
      if (!day || !st || !en) { this._tapeRestoreRows(); return; }
      const s = tapeMin(`${day}T${st}`), e = tapeMin(`${ed && ed.value ? ed.value : day}T${en}`);
      if (e <= s) { this.tapeSay('The end must be after the start'); this._tapeRestoreRows(); return; }
      if (it && it.s === s && it.e === e) return;
      this.tapeWrite(it, s, e);
    },
    async tapeNote(ev, key) {
      const it = this._tapeItems[key];
      if (!it) return;
      const text = ev.target.value.trim();
      if (text === (it.notes || '')) return;
      it.notes = text;
      await this.tapeWrite(it, it.s, it.e);
    },
    async tapeKind(ev, key) {
      const want = ev.target.value, it = this._tapeItems[key], task = this.tapePicked;
      if (!it || want === it.kind) return;
      this._tapeFlushKeys();
      const before = this._tapeItems;
      let to = null, said = '';
      try {
        if (want === 'machine') {
          const out = await this._tapeTurn(() => this.api('POST', `/api/freelance/blocks/${it.id}/to-machine`, { task_id: task }));
          said = this._tapeMerged(out.span.merged, before);
          to = 'm' + out.span.id;
        } else {
          const out = await this._tapeTurn(() => this.api('POST', `/api/freelance/machine-spans/${it.id}/to-mine`));
          to = 'b' + out[0].id;
        }
        this.tapeSay(said, true);
        this.tapeSel = to;
      } catch (err) {
        this.tapeSay(err.message);
      }
      await this._tapeSettle();
      if (!to) { ev.target.value = it.kind; return; }
      if (said) this._tapeFxOn('merge', to);
      this.tapeFocusItem(to, task);
    },
    async tapeChip(key, chip) {
      const it = this._tapeItems[key], task = this.tapePicked;
      if (!it) return;
      if (chip.on && chip.last) { this.tapeSay('A block needs a task'); return; }
      try {
        await this.api(chip.on ? 'DELETE' : 'POST', `/api/freelance/blocks/${it.id}/tasks/${chip.id}`);
        this.tapeSay('');
      } catch (err) {
        this.tapeSay(err.message);
      }
      await this.tapeLoad();
      if (!this._tapeItems[key] || !this._tapeItems[key].tasks.includes(task)) this.tapeSel = null;
      this._tapeBuild();
      this.$nextTick(() => {
        const el = document.querySelector(`.tp-chip[data-task="${chip.id}"]`);
        if (el) el.focus();
      });
    },
    async tapeSplit(key) {
      const it = this._tapeItems[key], task = this.tapePicked;
      if (!it) return;
      this._tapeFlushKeys();
      try {
        const out = await this._tapeTurn(() => this.api('POST', it.kind === 'me' ? `/api/freelance/blocks/${it.id}/split` : `/api/freelance/machine-spans/${it.id}/split`, {}));
        this.tapeSay('');
        this.tapeSel = (it.kind === 'me' ? 'b' : 'm') + out[0].id;
      } catch (err) {
        this.tapeSay(err.message);
      }
      await this._tapeSettle();
      if (this.tapeSel) this.tapeFocusItem(this.tapeSel, task);
    },
    // A write of the tape waits for the ones made before it: Submit pressed right after a Delete or a drag
    // reaches the server after them, never ahead (it was refused for a plan that was already gone).
    async _tapeTurn(fn) {
      const earlier = this._tapeSaving;
      let done;
      this._tapeSaving = new Promise(r => { done = r; });
      await earlier;
      try { return await fn(); } finally { done(); }
    },
    async tapeDelete(key) {
      const it = this._tapeItems[key], task = this.tapePicked;
      if (!it) return;
      this._tapeFlushKeys();
      try {
        await this._tapeTurn(() => this.api('DELETE', it.kind === 'me' ? `/api/freelance/blocks/${it.id}` : `/api/freelance/machine-spans/${it.id}`));
        this.tapeSay('');
        this.tapeSel = null;
      } catch (err) {
        this.tapeSay(err.message);
      }
      await this._tapeSettle();
      this.tapeFocusLab(task);
    },
    // a block of mine, or a machine block, written where the tape was double-clicked or the key was pressed
    async tapeAdd(task, kind, s, e) {
      const t = this._tapeTask(task);
      if (!t) return;
      let said = '', key = null;
      try {
        if (kind === 'me') {
          const day = tapeDayStart(s);
          if (s < day) { s = day; e = s + TAPE_NEW; }
          if (e > day + 1439) { e = day + 1439; s = e - TAPE_NEW; }
          const out = await this.api('POST', '/api/freelance/blocks', {
            date: tapeDate(s), source_id: t.source_id, task_id: task, start_time: tapeClock(s), end_time: tapeClock(e),
          });
          key = 'b' + out.id;
        } else {
          const before = this._tapeItems;
          const out = await this.api('POST', `/api/freelance/tasks/${task}/machine-spans`, { started_at: tapeIso(s), ended_at: tapeIso(e) });
          key = 'm' + out.id;
          said = this._tapeMerged(out.merged, before);
        }
        this.tapeSay(said, true);
        this.tapePicked = task;
        this.tapeSel = key;
      } catch (err) {
        this.tapeSay(err.message);
        key = null;
      }
      await this._tapeSettle();
      if (key && said) this._tapeFxOn('merge', key);
      if (key) this.tapeFocusItem(key, task);
    },
    // the first free half hour that ends at or before now (the key on a lane's label)
    tapeAddFree(task, kind) {
      const t = this._tapeTask(task);
      if (!t) return;
      const started = tapeMin(t.started_at);
      const mine = Object.values(this._tapeItems).filter(i => i.kind === 'me');
      const lastAt = this.tapeNowMin();   // floored to the step below: never past now
      for (let end = lastAt - (lastAt % TAPE_STEP); end - TAPE_NEW >= Math.max(started, lastAt - 14 * 1440); end -= TAPE_STEP) {
        const s = end - TAPE_NEW;
        if (tapeDayStart(s) !== tapeDayStart(end - 1)) continue;
        if (kind === 'me' && mine.some(i => i.s < end && s < i.e)) continue;
        this.tapeAdd(task, kind, s, end);
        return;
      }
      this.tapeSay('No free half hour before now');
    },

    // ---------- tasks --------------------------------------------------
    tapeNewToggle() {
      if (this.tapeNewOpen) { this.tapeNewClose(); return; }
      const ps = this.tapeV ? this.tapeV.projects : [];
      const src = this.liveSources().find(s => s.is_default) || this.liveSources()[0];
      this.tapeNewForm = { project: ps.length ? ps[0].id : 'new', name: '', pname: '', source: src ? String(src.id) : '' };
      this.tapeNewOpen = true;
      this.$nextTick(() => { const el = this.$refs.tapeNewName; if (el) el.focus(); });
    },
    tapeNewClose() {
      this.tapeNewOpen = false;
      this.$nextTick(() => { const el = document.querySelector('.tp-new'); if (el) el.focus(); });
    },
    async tapeNewSave() {
      const f = this.tapeNewForm, name = f.name.trim();
      if (!name) { this.tapeSay('A task needs a name'); return; }
      try {
        let pid = f.project;
        if (pid === 'new') {
          const pname = f.pname.trim();
          if (!pname) { this.tapeSay('A project needs a name'); return; }
          const p = await this.api('POST', '/api/freelance/projects', { source_id: +f.source, name: pname });
          pid = p.id;
        }
        const t = await this.api('POST', '/api/freelance/tasks', { project_id: +pid, name });
        this.tapeSay('');
        this.tapeNewOpen = false;
        this.tapePicked = t.id;
        this.tapeSel = null;
        await this.tapeLoad();
        this.tapeNow();
        this.tapeFocusLab(t.id);
      } catch (err) {
        this.tapeSay(err.message);
      }
    },
    async tapeSubmit() {
      const id = this.tapePicked;
      try {
        await this._tapeTurn(() => this.api('POST', `/api/freelance/tasks/${id}/submit`, {}));
        this.tapeSay('');
        await this.tapeLoad();
        this._tapeFxOn('submit', 't' + id);
      } catch (err) {
        this.tapeSay(err.message);
      }
    },
    async tapeVerdict(verdict) {
      const id = this.tapePicked, t = this._tapeTask(id);
      try {
        if (t.verdict === verdict) {
          await this.api('POST', `/api/freelance/tasks/${id}/reopen`);
        } else {
          if (t.verdict) await this.api('POST', `/api/freelance/tasks/${id}/reopen`);
          await this.api('POST', `/api/freelance/tasks/${id}/verdict`, { verdict });
        }
        this.tapeSay('');
      } catch (err) {
        this.tapeSay(err.message);
      }
      await this.tapeLoad();
    },
    async tapeReopen() {
      const id = this.tapePicked;
      try {
        let t = this._tapeTask(id);
        for (let i = 0; i < 2 && t.state !== 'open'; i++) t = await this.api('POST', `/api/freelance/tasks/${id}/reopen`);
        this.tapeSay('');
      } catch (err) {
        this.tapeSay(err.message);
      }
      await this.tapeLoad();
    },
    async tapeRangeEdit(ev) {
      const id = this.tapePicked, row = ev.target.closest('.tp-rangeform');
      const q = l => row.querySelector(`[aria-label="${l}"]`);
      const t = this._tapeTask(id);
      const body = {};
      const sd = q('Task start day').value, st = q('Task start time').value;
      if (sd && st) { const m = `${sd}T${st}`; if (m !== tapeIso(tapeMin(t.started_at))) body.started_at = m; }
      const ed = q('Submitted day'), et = q('Submitted time');
      if (ed && et && ed.value && et.value && t.submitted_at) { const m = `${ed.value}T${et.value}`; if (m !== tapeIso(tapeMin(t.submitted_at))) body.submitted_at = m; }
      if (!Object.keys(body).length) return;
      // in the order they were typed: the answer to an earlier field never lands over a later one
      const earlier = this._tapeSaving;
      let saved;
      this._tapeSaving = new Promise(r => { saved = r; });
      await earlier;
      try {
        await this.api('PUT', `/api/freelance/tasks/${id}`, body);
        this.tapeSay('');
      } catch (err) {
        this.tapeSay(err.message);
      }
      await this.tapeLoad();
      this._tapeRestoreRows();
      saved();
    },
    async tapeDelAsk() {
      const id = this.tapePicked, t = this._tapeTask(id);
      try {
        const full = await this.api('GET', `/api/freelance/tasks/${id}`);
        const own = full.blocks.filter(b => !(b.task_ids && b.task_ids.length > 1)).length + full.machine_spans.length;
        this.tapeDel = { id, text: own ? `Delete ${t.name} and its ${own} block${own === 1 ? '' : 's'}?` : `Delete ${t.name}?` };
        this.$nextTick(() => { const el = document.querySelector('.tp-del-no'); if (el) el.focus(); });
      } catch (err) {
        this.tapeSay(err.message);
      }
    },
    tapeDelNo() {
      const id = this.tapeDel && this.tapeDel.id;
      this.tapeDel = null;
      if (id) this.$nextTick(() => { const el = document.querySelector('.tp-del'); if (el) el.focus(); });
    },
    async tapeDelYes() {
      const id = this.tapeDel.id;
      this.tapeDel = null;
      try {
        await this.api('DELETE', `/api/freelance/tasks/${id}?with_time=true`);
      } catch (err) {
        this.tapeSay(err.message);
        return;
      }
      this.tapeSay('');
      const quiet = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      this.tapeGone = id;
      this._tapeBuild();
      if (!quiet) await new Promise(r => setTimeout(r, TAPE_GONE_MS));
      this.tapeGone = null;
      this.tapeSel = null;
      await this.tapeLoad();
      this.tapeFocusLab(this.tapePicked);
    },

    // ---------- the pointer --------------------------------------------
    _tapeAt(ev) {
      const v = this.tapeV, inner = document.querySelector('.tp-in');
      return v.origin + (ev.clientX - inner.getBoundingClientRect().left) / v.px;
    },
    _tapeLaneAt(ev) {
      return [...document.querySelectorAll('.tp-lane')].find(l => {
        const r = l.getBoundingClientRect();
        return ev.clientY >= r.top && ev.clientY < r.bottom && ev.clientX >= r.left && ev.clientX <= r.right;
      });
    },
    // What the pointer would take hold of: a block by its middle ('move') or by an end ('start', 'end').
    // An end is a strip inside the block and a few pixels outside it, wider under a finger.
    _tapeGrip(ev) {
      const touch = ev.pointerType === 'touch', inside = touch ? TAPE_GRIP * 1.6 : TAPE_GRIP, outside = touch ? TAPE_GRIP_OUT * 2 : TAPE_GRIP_OUT;
      const hit = ev.target.closest && ev.target.closest('.tp-bl');
      if (hit) {
        const r = hit.getBoundingClientRect(), x = ev.clientX - r.left, edge = Math.min(inside, r.width / 3);
        return { bl: hit, mode: x < edge ? 'start' : x > r.width - edge ? 'end' : 'move' };
      }
      const lane = this._tapeLaneAt(ev);
      let best = null;
      for (const bl of lane ? lane.querySelectorAll('.tp-bl') : []) {
        const r = bl.getBoundingClientRect();
        if (ev.clientY < r.top || ev.clientY >= r.bottom) continue;
        const before = r.left - ev.clientX, after = ev.clientX - r.right;
        const gap = before > 0 ? before : after;
        if (gap >= 0 && gap <= outside && (!best || gap < best.gap)) best = { bl, mode: before > 0 ? 'start' : 'end', gap };
      }
      return best;
    },
    _tapeMark(name, on) {
      const inner = document.querySelector('.tp-in'), el = this._tapeEl();
      if (inner) inner.classList.toggle(name, on);
      if (el && name === 'is-drag') el.classList.toggle(name, on);
    },
    tapeLeave() {
      if (!this._tapeD) this._tapeMark('is-grip', false);
    },
    tapeDown(ev) {
      if (!this.tapeV || (ev.pointerType === 'mouse' && ev.button !== 0)) return;
      this._tapeGlideStop();
      const grip = this._tapeGrip(ev), el = this._tapeEl();
      if (grip) {
        const bl = grip.bl, ov = this.tapeOv;
        let it = this._tapeItems[bl.dataset.item];
        // still being saved from the last drag: go on from where that left it, not from what is stored
        if (it && ov && ov.kind === it.kind && ov.id === it.id) it = { ...it, s: ov.s, e: ov.e };
        this.tapePick(bl.dataset.item, +bl.dataset.task);
        this._tapeD = { block: true, it, task: +bl.dataset.task, x0: ev.clientX, id: ev.pointerId, moved: false, mode: grip.mode };
        this._tapeMark('is-grip', grip.mode !== 'move');
        return;
      }
      const lane = this._tapeLaneAt(ev);
      this._tapeD = {
        block: false, x0: ev.clientX, left0: el.scrollLeft, id: ev.pointerId, moved: false, lane: lane ? +lane.dataset.task : null,
        touch: ev.pointerType === 'touch', v: 0, lastT: ev.timeStamp, lastX: ev.clientX,
      };
    },
    tapeMove(ev) {
      const d = this._tapeD;
      if (!d) {
        // over an end of a block the cursor says so, before anything is pressed
        if (ev.pointerType === 'mouse' && this.tapeV) { const g = this._tapeGrip(ev); this._tapeMark('is-grip', !!g && g.mode !== 'move'); }
        return;
      }
      if (ev.pointerId !== d.id) return;
      const dx = ev.clientX - d.x0;
      if (!d.moved && Math.abs(dx) < 3) return;
      if (!d.block) {
        if (d.touch) return;           // a finger scrolls the tape by itself
        if (!d.moved) { document.querySelector('.tp-in').setPointerCapture(ev.pointerId); d.moved = true; this._tapeMark('is-drag', true); }
        this._tapeEl().scrollLeft = d.left0 - dx;
        // how fast it goes, for when it is let go
        const dt = ev.timeStamp - d.lastT;
        if (dt > 0) { d.v = d.v * 0.6 + ((ev.clientX - d.lastX) / dt) * 0.4; d.lastT = ev.timeStamp; d.lastX = ev.clientX; }
        return;
      }
      if (!d.moved) { document.querySelector('.tp-in').setPointerCapture(ev.pointerId); d.moved = true; this._tapeMark('is-drag', d.mode === 'move'); }
      const dm = tapeSnap(dx / this.tapeV.px), it = d.it;
      let s = it.s, e = it.e;
      if (d.mode === 'move') { s += dm; e += dm; }
      else if (d.mode === 'start') s = Math.min(it.s + dm, it.e - TAPE_STEP);
      else e = Math.max(it.e + dm, it.s + TAPE_STEP);
      this.tapeOv = { kind: it.kind, id: it.id, s, e };
      this._tapeBuild();
    },
    tapeUp(ev) {
      const d = this._tapeD;
      this._tapeD = null;
      if (!d) return;
      this._tapeMark('is-drag', false);
      if (d.block) {
        const ov = this.tapeOv;
        if (d.moved && ov && (ov.s !== d.it.s || ov.e !== d.it.e)) this.tapeWrite(d.it, ov.s, ov.e);
        else { this.tapeOv = null; this._tapeBuild(); }
        return;
      }
      if (d.moved) {
        // thrown: it goes on by itself and slows down
        if (ev.timeStamp - d.lastT <= TAPE_STILL_MS) this._tapeGlide(-d.v);
        return;
      }
      if (d.lane !== null && d.lane !== this.tapePicked) this.tapePickTask(d.lane);
      if (ev.pointerType === 'touch' && d.lane !== null) {
        const t = this._tapeTap, now = Date.now();
        if (t && now - t.at < TAPE_TAP_MS && Math.abs(t.x - ev.clientX) < 24 && Math.abs(t.y - ev.clientY) < 24) {
          this._tapeTap = null;
          this._tapeAddAt(ev);
        } else this._tapeTap = { at: now, x: ev.clientX, y: ev.clientY };
      }
    },
    // `v` is the speed of the scroll in pixels a millisecond
    _tapeGlide(v) {
      const el = this._tapeEl();
      const quiet = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      v = Math.max(-TAPE_THROW_MAX, Math.min(TAPE_THROW_MAX, v));
      this._tapeGlideStop();
      if (!el || quiet || Math.abs(v) < TAPE_THROW_MIN) return;
      let last = performance.now(), rest = 0;
      const step = now => {
        const dt = Math.min(now - last, 50);
        last = now;
        rest += v * dt;
        v *= Math.pow(TAPE_FRICTION, dt / 16.67);
        const whole = Math.trunc(rest), was = el.scrollLeft;
        if (whole) { el.scrollLeft = was + whole; rest -= whole; }
        // at rest, or at an end of what is loaded
        if (Math.abs(v) < TAPE_THROW_MIN || (whole && el.scrollLeft === was)) { this._tapeGlideRaf = 0; return; }
        this._tapeGlideRaf = requestAnimationFrame(step);
      };
      this._tapeGlideRaf = requestAnimationFrame(step);
    },
    _tapeGlideStop() {
      if (this._tapeGlideRaf) cancelAnimationFrame(this._tapeGlideRaf);
      this._tapeGlideRaf = 0;
    },
    tapeCancel() {
      this._tapeMark('is-drag', false);
      this._tapeMark('is-grip', false);
      this._tapeD = null;
      this.tapeOv = null;
      this._tapeBuild();
    },
    tapeDbl(ev) {
      if (ev.target.closest('.tp-bl')) return;
      this._tapeAddAt(ev);
    },
    _tapeAddAt(ev) {
      // a double tap can also arrive as a double click: one block, not two
      const was = this._tapeAddedAt;
      if (was && Date.now() - was.at < 500 && Math.abs(was.x - ev.clientX) < 24 && Math.abs(was.y - ev.clientY) < 24) return;
      const lane = this._tapeLaneAt(ev);
      if (!lane) return;
      this._tapeAddedAt = { at: Date.now(), x: ev.clientX, y: ev.clientY };
      const r = lane.getBoundingClientRect(), kind = ev.clientY - r.top > r.height / 2 ? 'machine' : 'me';
      const s = tapeSnap(this._tapeAt(ev) - TAPE_NEW / 2);
      this.tapeAdd(+lane.dataset.task, kind, s, s + TAPE_NEW);
    },
    tapeWheel(ev) {
      if (Math.abs(ev.deltaY) <= Math.abs(ev.deltaX) || ev.ctrlKey) return;
      ev.preventDefault();
      this._tapeGlideStop();
      this._tapeEl().scrollLeft += ev.deltaY;
    },

    // ---------- the keyboard -------------------------------------------
    // Tape (focused): Left and Right scroll an hour, N goes to now. A lane's name: B adds a block of mine
    // at the first free half hour before now, Shift+B a machine block. A block: Enter picks it, Left and Right
    // move it 5 minutes, Shift+Left and Shift+Right move its end, Alt+Left and Alt+Right its start, M turns it
    // into the machine's or mine, S splits it, Delete removes it, Escape lets go of it.
    tapeKey(ev) {
      const t = ev.target;
      if (t.closest('input, select, textarea') || ev.ctrlKey || ev.metaKey) return;
      const key = ev.key, stop = () => { ev.preventDefault(); ev.stopPropagation(); };
      if (key === 'Escape') {
        if (this.tapeNewOpen) { stop(); this.tapeNewClose(); }
        else if (this.tapeDel) { stop(); this.tapeDelNo(); }
        else if (this.tapeSel) { stop(); this.tapeSel = null; this._tapeBuild(); }
        return;
      }
      const bl = t.closest('.tp-bl');
      if (bl) {
        const item = bl.dataset.item, task = +bl.dataset.task;
        if (this.tapeSel !== item || this.tapePicked !== task) this.tapePick(item, task);
        if (key === 'ArrowLeft' || key === 'ArrowRight') {
          stop();
          this._tapeNudge(item, (key === 'ArrowLeft' ? -1 : 1) * TAPE_STEP, ev.shiftKey ? 'end' : ev.altKey ? 'start' : 'move');
        } else if (key === 'm' || key === 'M') {
          stop();
          this.tapeKind({ target: { value: this._tapeItems[item].kind === 'me' ? 'machine' : 'me' } }, item);
        } else if (key === 's' || key === 'S') { stop(); this.tapeSplit(item); }
        else if (key === 'Delete' || key === 'Backspace') { stop(); this.tapeDelete(item); }
        return;
      }
      const lab = t.closest('.tp-lab');
      if (lab && (key === 'b' || key === 'B') && !ev.altKey) { stop(); this.tapeAddFree(+lab.dataset.task, ev.shiftKey ? 'machine' : 'me'); return; }
      if (t.classList.contains('tp-scroll')) {
        if (key === 'ArrowLeft' || key === 'ArrowRight') { stop(); this._tapeGlideStop(); t.scrollLeft += (key === 'ArrowLeft' ? -1 : 1) * 60 * this.tapeV.px; }
        else if (key === 'n' || key === 'N') { stop(); this.tapeNow(); }
      }
    },
    _tapeNudge(item, delta, mode) {
      const it = this._tapeItems[item];
      if (!it) return;
      const cur = this.tapeOv && this.tapeOv.kind === it.kind && this.tapeOv.id === it.id ? this.tapeOv : { s: it.s, e: it.e };
      let { s, e } = cur;
      if (mode === 'move') { s += delta; e += delta; }
      else if (mode === 'end') e = Math.max(e + delta, s + TAPE_STEP);
      else s = Math.min(s + delta, e - TAPE_STEP);
      this.tapeOv = { kind: it.kind, id: it.id, s, e };
      this._tapeBuild();
      clearTimeout(this._tapeKeyTimer);
      this._tapeKeyFlush = () => {
        const ov = this.tapeOv;
        if (ov && (ov.s !== it.s || ov.e !== it.e)) this.tapeWrite(it, ov.s, ov.e);
        else { this.tapeOv = null; this._tapeBuild(); }
      };
      this._tapeKeyTimer = setTimeout(() => this._tapeFlushKeys(), TAPE_KEY_MS);
    },
  };
}
