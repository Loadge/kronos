/*
 * Kronos flow: the Freelance page. What came in splits into tax, spending and what is yours.
 *
 * `kronosFlow()` returns state and methods that the main component (app.js) spreads into itself; every
 * name starts with `fw`. The figures are the server's (`flow` in GET /api/freelance/summary): this file
 * only names them, puts them in order and draws the stream. `fwV` is what the page shows, built once per
 * answer by `_fwBuild`, and again when a row is left out (`fwOff`): its amount goes from its list to what is
 * yours and nothing else moves, since the share held for tax does not depend on the expenses. Its writes are the expenses and the tax payments; the page reads the summary again
 * after each one.
 */

const FW_WIDE = '(min-width: 1280px)';  // the three lists side by side; below it, one at a time
const FW_WEEKS = 6;                     // more weeks than this are grouped by month
const FW_PILE = 8;                      // coins in a pile
const FW_COINS = [100, 500, 1000, 5000, 10000, 50000];   // what a coin is worth: the first that needs few coins
const FW_MAX_COINS = 32;
const FW_POUR_MS = 480;                 // the stream going from one state to the next
const FW_JUST_MS = 900;                 // how long a row that was just paid is marked
const FW_TWICE_MS = 500;                // a second press on the same spot within this is the same press
const FW_CATS = ['reta', 'equipment', 'software', 'gestoria', 'internet', 'other'];

// How far a medallion is filled: a share that is neither nothing nor all of it never looks like either.
function fwFill(paid, total) {
  if (!(total > 0) || paid <= 0) return 0;
  const share = paid / total;
  return share > 0.999 ? 1 : Math.max(0.14, Math.min(0.84, share));
}

function kronosFlow() {
  return {
    fwV: null,            // what the page shows: { year, in, tax, spent, yours, ... }
    fwSel: 'tax',         // the list open on a phone
    fwInOpen: false,      // the weeks under "In"
    fwOpen: {},           // `${list}:${group}` -> true: the groups that are open
    // the one form of the page, over the row `key` (null: no form). Never null itself: Alpine can still run
    // effects of a form that has just been taken down, and those would read fields of null
    fwF: { key: null },
    fwBusy: null,         // the key of the row being written
    fwJust: null,         // the key of the row that was just paid
    fwOff: {},            // key -> true: the rows left out, to see what would be yours without them. Never saved
    fwCalc: false,        // the calculator is on the page
    fwWide: window.matchMedia(FW_WIDE).matches,
    _fwCur: null,         // the stream as drawn, for the next pour
    _fwRaf: 0,
    _fwRO: null,
    _fwMQ: null,

    // ---------- words -----------------------------------------------------------
    fwCats() { return FW_CATS; },
    fwCatLabel(c) {
      const es = this.isSpain();
      return { reta: es ? 'RETA' : 'Social security', equipment: 'Equipment', software: 'Software',
        gestoria: es ? 'Gestoría' : 'Accountant', internet: 'Internet', other: 'Other' }[c] || c;
    },
    // "Dec 4", with the year when it is not the one on the page
    fwDay(iso) {
      const opts = { month: 'short', day: 'numeric' };
      if (iso.slice(0, 4) !== String(this.fwV?.year ?? this.flYear)) opts.year = 'numeric';
      return new Date(iso + 'T12:00:00').toLocaleDateString(this.dateLocale(), opts);
    },
    // "€300.00 to pay" under a total that is paid in part; all or nothing is what the medallion says
    fwLeft(b) {
      const left = this._r2(b.total - b.paid);
      return b.paid > 0 && left > 0 ? `${this.fmtMoney(left)} to pay` : '';
    },
    fwYearShown() { return !!this.fwV && this.fwV.year === this.flYear; },

    // ---------- what the page shows -----------------------------------------------
    _fwBuild() {
      const s = this.flSummary, f = s?.flow;
      if (!f) return null;
      const taxes = f.tax.items.map(i => this._fwTax(i));
      const fees = f.tax.fees.map(e => this._fwExpense(e)), costs = f.spent.items.map(e => this._fwExpense(e));
      // a row that is gone (deleted, or of another year) is not left out any more
      const out = [...taxes, ...fees, ...costs].filter(r => this.fwOff[r.key]);
      this.fwOff = Object.fromEntries(out.map(r => [r.key, true]));
      const cents = x => this._r2(x) || 0;   // never a -0, which is written "-€0.00"
      const less = (total, rows) => cents(rows.reduce((a, r) => (this.fwOff[r.key] ? a - r.amount : a), total));
      const mouth = (b, rows) => {
        const total = less(b.total, rows), paid = less(b.paid, rows.filter(r => r.paid_on));
        return { total, paid, fill: fwFill(paid, total) };
      };
      const gain = out.length ? this._r2(out.reduce((a, r) => a + r.amount, 0)) : null;
      const left = gain === null ? f.left_eur : cents(f.left_eur + gain);
      const v = {
        year: s.year,
        gain,   // what the rows left out add to what is yours; null: they all count
        in: { total: f.in_eur, fill: fwFill(f.landed_eur, f.in_eur) },
        tax: mouth(f.tax, [...taxes, ...fees]),
        spent: mouth(f.spent, costs),
        // yours is in hand as far as the money has landed
        yours: { total: left, paid: f.in_eur > 0 ? Math.max(0, left) * Math.min(1, f.landed_eur / f.in_eur) : 0,
          fill: left > 0 ? fwFill(f.landed_eur, f.in_eur) : 0 },
        perHour: gain === null ? f.left_per_hour : s.total.hours > 0 ? this._r2(left / s.total.hours) : 0,
        lost: s.fx_cost_eur > 0 ? s.fx_cost_eur : 0,
      };
      v.empty = !(f.in_eur || f.tax.total || f.spent.total);
      v.weeks = this._fwWeeks(f.weeks);
      // what last year left counts in none of these figures, so there is nothing to leave out
      v.taxCarried = f.tax.carried.map(i => ({ ...this._fwTax(i), carried: true }));
      // Tax has two parts, to pay and paid: a payment that is made goes down to the second one
      v.taxesDue = taxes.filter(i => !i.paid_on);
      v.taxesPaid = taxes.filter(i => i.paid_on);
      v.feesCarried = f.tax.fees_carried.map(e => ({ ...this._fwExpense(e), carried: true }));
      ({ due: v.fees, groups: v.feeGroups } = this._fwCosts(fees));
      v.dueCarried = f.spent.carried.map(e => ({ ...this._fwExpense(e), carried: true }));
      ({ due: v.due, groups: v.spentGroups } = this._fwCosts(costs));
      v.askStart = this.isSpain() && !s.tax_inputs.start_date && f.in_eur > 0;
      v.taxNone = !(v.askStart || taxes.length || v.taxCarried.length || v.fees.length || v.feesCarried.length || v.feeGroups.length);
      v.coins = this._fwCoins(left, s.year);
      return v;
    },
    // expenses as a list draws them: those to pay, the first one first, and the paid ones by category
    _fwCosts(list) {
      const items = [...list].sort((a, b) => (a.date < b.date ? 1 : a.date > b.date ? -1 : 0));
      return {
        due: items.filter(e => !e.paid_on).reverse(),
        groups: FW_CATS.map(c => ({ key: c, id: this.fwGroup(c), items: items.filter(e => e.paid_on && e.category === c) }))
          .filter(g => g.items.length)
          .map(g => {
            const sum = rows => this._r2(rows.reduce((a, e) => a + e.amount, 0)), all = sum(g.items);
            // what of it counts; when nothing does, what was left out (struck through)
            return { ...g, all, total: sum(g.items.filter(e => !this.fwOff[e.key])) || all };
          })
          .sort((a, b) => b.all - a.all),   // by all of it: a group stays where it is under the finger
      };
    },
    // the RETA goes to the state: its list is Tax, and any other expense is in Spent
    fwListOf(category) { return category === 'reta' ? 'tax' : 'spent'; },
    fwGroup(category) { return `${this.fwListOf(category)}:${category}`; },
    _fwTax(i) {
      const ret = i.period === 'year', es = this.isSpain();
      return { ...i, key: `tax:${i.year}-${i.period}`, icon: ret ? 'renta' : 'tax',
        name: ret ? `${es ? 'Renta' : 'Tax'} ${i.year}` : `${i.period} · form 130`,
        payable: i.status === 'due' || i.status === 'late' };
    },
    fwTaxSub(i) {
      if (i.paid_on) return `paid ${this.fwDay(i.paid_on)}`;
      if (!i.deadline) return `${Math.round((this.flSummary?.set_aside_share || 0) * 100)}% of what came in`;
      return `by ${this.fwDay(i.deadline)}`;
    },
    fwDueSub(e) { return (e.date > this.todayIso() ? 'by ' : '') + this.fwDay(e.date); },
    _fwExpense(e) {
      return { ...e, key: e.id === null ? `exp:reta-${e.date}` : `exp:${e.id}` };
    },
    // A name that only repeats its category is said once: "RETA", "RETA, December".
    fwExpenseName(e) {
      const c = this.fwCatLabel(e.category);
      return e.what.toLowerCase() === c.toLowerCase() ? c : `${c}, ${e.what}`;
    },
    _fwWeeks(weeks) {
      const many = new Set(weeks.map(w => w.source_id)).size > 1;
      const rows = weeks.map(w => ({ ...w, key: `in:${w.week_start}-${w.source_id}`, name: `Week ${w.week}`,
        sub: many ? `${this._shortDay(w.week_start)}, ${w.source}` : this._shortDay(w.week_start) }));
      if (rows.length <= FW_WEEKS) return { rows, groups: [] };
      const groups = [];
      for (const r of rows) {
        const key = r.week_start.slice(0, 7);
        if (!groups.length || groups[groups.length - 1].key !== key) groups.push({ key, items: [] });
        groups[groups.length - 1].items.push(r);
      }
      return { rows: [], groups: groups.map(g => {
        const total = this._r2(g.items.reduce((a, r) => a + r.amount_eur, 0));
        const paid = g.items.filter(r => r.paid).reduce((a, r) => a + r.amount_eur, 0);
        return { ...g, total, fill: fwFill(paid, total),
          name: new Date(g.key + '-15T12:00:00').toLocaleDateString('en-US', { month: 'long' }) };
      }) };
    },
    _fwCoins(left, year) {
      const each = FW_COINS.find(c => left / c <= FW_MAX_COINS) || FW_COINS[FW_COINS.length - 1];
      const n = left > 0 ? Math.min(FW_MAX_COINS, Math.floor(left / each)) : 0;
      const piles = [];
      for (let i = 0; i < n; i += FW_PILE) piles.push(Array.from({ length: Math.min(FW_PILE, n - i) }, (_, k) => i + k));
      return { each, n, piles, key: `${year}:${each}` };   // with the same key only the coins that are new drop
    },

    // ---------- what if it did not count ------------------------------------------------
    // 'true', 'false' or 'mixed', as aria-pressed says it
    fwCounts(...rows) {
      const n = rows.filter(r => !this.fwOff[r.key]).length;
      return n === rows.length ? 'true' : n ? 'mixed' : 'false';
    },
    // a row or a whole group: out if all of it counts, back if any of it is out
    fwLeaveOut(rows) {
      const off = this.fwCounts(...rows) === 'true';
      this.fwOff = { ...this.fwOff, ...Object.fromEntries(rows.map(r => [r.key, off])) };
      this.fwV = this._fwBuild();
    },
    _fwAllCount() {
      if (this.fwV?.gain == null) return;
      this.fwOff = {};
      this.fwV = this._fwBuild();
    },
    fwCountAll() {
      this._fwAllCount();
      this.$nextTick(() => document.querySelector('[data-testid=fw-calc-btn]')?.focus({ preventScroll: true }));
    },
    fwGain() {
      const g = this.fwV.gain;
      return g ? `${g > 0 ? '+' : '−'}${this.fmtMoney(Math.abs(g))}` : '';
    },
    // a cuota gets another key when it is saved: left out before, left out after
    _fwKeepOff(key, out) { if (this.fwOff[key] && out?.id) this.fwOff = { ...this.fwOff, [`exp:${out.id}`]: true }; },

    // ---------- opening things ------------------------------------------------------
    fwToggle(key) { this.fwOpen = { ...this.fwOpen, [key]: !this.fwOpen[key] }; },
    // the page comes up on its own year with nothing half-typed from the last visit
    fwInit() {   // the page can be put up again: one listener for all of them, and every row counts
      this._fwAllCount();
      if (this._fwMQ) return;
      this._fwMQ = window.matchMedia(FW_WIDE);
      this.fwWide = this._fwMQ.matches;
      this._fwMQ.addEventListener('change', e => { this.fwWide = e.matches; });
    },
    fwSetYear(y) { this.fwF.key = null; this._fwAllCount(); this.setFlYear(y); },
    fwOpenCalc(open = !this.fwCalc) {
      this.fwCalc = open;
      if (!open) return;
      if (!this.calc.result && this.flSummary) this.calcFromYear(false);
      this.$nextTick(() => document.getElementById('fl-calc')?.scrollIntoView({ behavior: this._reduced() ? 'auto' : 'smooth', block: 'start' }));
    },
    async fwAskStart() {
      // the year that has no date, not the one Settings was left on (which it asks for by itself)
      if (this.taxYear !== this.fwV.year) await this.switchTaxYear(this.fwV.year);
      this.openFreelanceOptions('taxes');
      const seen = () => document.getElementById('tax-start');
      for (let i = 0; i < 40 && !seen(); i++) await new Promise(r => setTimeout(r, 50));
      seen()?.focus({ preventScroll: true });
    },

    // ---------- the form: an expense, or what a tax payment really was -----------------
    fwAdd() {
      const today = this.todayIso(), y = this.flYear, now = Number(today.slice(0, 4));
      const date = y === now ? today : y < now ? `${y}-12-31` : `${y}-01-01`;
      this._fwOpenForm({ key: 'exp:new', kind: 'expense', id: null, category: 'equipment', what: '', amount: '', date,
        paid: date <= today, paid_on: date < today ? date : today, ded: '100', spread: null, was: null, more: false });
    },
    fwEdit(e) {
      const day = e.paid_on || (e.date < this.todayIso() ? e.date : this.todayIso());
      this._fwOpenForm({ key: e.key, kind: 'expense', id: e.id, category: e.category, what: e.what, amount: this.fmtPlain(e.amount),
        date: e.date, paid: !!e.paid_on, paid_on: day, ded: this.fmtPlain(Math.round(e.deductible_share * 1000) / 10),
        spread: e.id === null ? null : e.spread, was: e.category, more: e.deductible_share !== 1 || !!e.spread });
    },
    fwEditTax(i) {
      this._fwOpenForm({ key: i.key, kind: 'tax', year: i.year, period: i.period, name: i.name, amount: this.fmtPlain(i.amount), paid_on: i.paid_on });
    },
    _fwOpenForm(f) {
      if (this.fwF.key === f.key) { this.fwCloseForm(); return; }
      this._fwFrom = document.activeElement;
      this.fwF = { ...f, err: '', bad: '', busy: false };
      this.$nextTick(() => {
        const el = document.querySelector('.fw-form');
        el?.querySelector('[data-first]')?.focus({ preventScroll: true });
        el?.scrollIntoView({ behavior: this._reduced() ? 'auto' : 'smooth', block: 'nearest' });
      });
    },
    fwCloseForm() {
      const from = this._fwFrom, key = this.fwF.key;
      this.fwF.key = null;
      // a row that was paid with its form open is in the other part by now: the focus goes to its name there
      this.$nextTick(() => (from?.isConnected ? from : document.querySelector(`[data-fw="${key}"] .fw-t`) || document.querySelector('.fw-add'))?.focus({ preventScroll: true }));
    },
    // The day it was paid follows its date until it is changed by hand, and never goes past today: a new expense
    // of a day to come is not paid yet.
    fwDateTyped(value) {
      const f = this.fwF, today = this.todayIso(), upTo = d => (d < today ? d : today);
      if (f.paid_on === upTo(f.date)) f.paid_on = upTo(value);
      if (f.id === null && (f.date > today) !== (value > today)) f.paid = value <= today;
      f.date = value;
    },
    async fwSave() {
      const f = this.fwF;
      if (!f.key || f.busy) return;
      const amount = this.num(f.amount);
      const fail = (msg, bad) => { f.err = msg; f.bad = bad; document.querySelector(`.fw-form [name=${bad}]`)?.focus(); };
      if (f.kind === 'tax') {
        if (isNaN(amount)) return fail('Type the amount', 'amount');
        if (!f.paid_on) return fail('Pick the day', 'paid_on');
        return this._fwWrite(f.key, f, () => this.api('PUT', `/api/freelance/tax-payments/${f.year}/${f.period}`, { paid_on: f.paid_on, amount }), `${f.name} saved`, null, `[data-fw="${f.key}"] .fw-t`);
      }
      if (!(this._r2(amount) > 0)) return fail('Type an amount above zero', 'amount');
      if (!f.date) return fail('Pick the day', 'date');
      if (f.paid && !f.paid_on) return fail('Pick the day it was paid', 'paid_on');
      const ded = this.num(f.ded);
      if (this.isSpain() && !(ded >= 0 && ded <= 100)) { f.more = true; return this.$nextTick(() => fail('Between 0 and 100%', 'ded')); }
      const body = { date: f.date, category: f.category, what: f.what.trim(), amount, paid_on: f.paid ? f.paid_on : null,
        deductible_share: Math.round(ded * 10) / 1000,
        // a new one, or one that has just become equipment, takes the server's rule
        spread: f.category !== 'equipment' ? false : f.was === 'equipment' ? f.spread : null };
      const year = Number(f.date.slice(0, 4));
      const was = f.key;   // the form has none by the time it is written
      const go = () => (f.id === null ? this.api('POST', '/api/freelance/expenses', body) : this.api('PUT', `/api/freelance/expenses/${f.id}`, body));
      return this._fwWrite(f.key, f, go, f.id === null ? 'Expense added' : 'Expense saved', out => {
        this._fwKeepOff(was, out);
        if (out.paid_on) this.fwOpen = { ...this.fwOpen, [this.fwGroup(out.category)]: true };
        if (out.paid_on && f.id === null) this._fwMark(`exp:${out.id}`, this.fwGroup(out.category));
        this.fwSel = this.fwListOf(out.category);  // on a phone, follow it to its list
        if (year !== this.flYear) this.flYear = year;  // and to its year
      }, out => (this.fwListOf(out.category) === 'spent' ? '.fw-add' : out.paid_on ? `[data-fw="${this.fwGroup(out.category)}"] .fw-gh` : `[data-fw="exp:${out.id}"] .fw-t`));
    },
    async fwDelete() {
      const f = this.fwF;
      if (!f.key || !f.id || f.busy) return;
      await this._fwWrite(f.key, f, () => this.api('DELETE', `/api/freelance/expenses/${f.id}`), 'Expense deleted');
    },

    // ---------- paid, not paid --------------------------------------------------------
    // A row that is paid leaves the list and the next one comes up under the finger: the second press of a double
    // tap would pay that one too. (A key press has no place on the screen, and its focus moves on by itself.)
    _fwTwice(ev) {
      if (!ev?.detail) return false;
      const last = this._fwPress, now = { x: ev.clientX, y: ev.clientY, t: ev.timeStamp };
      if (last && now.t - last.t < FW_TWICE_MS && Math.hypot(now.x - last.x, now.y - last.y) < 24) return true;
      this._fwPress = now;
      return false;
    },
    async fwPay(e, ev) {
      if (this._fwTwice(ev)) return;
      const today = this.todayIso();
      const body = { date: e.date, category: e.category, what: e.what, amount: e.amount, deductible_share: e.deductible_share, spread: e.spread,
        // a cuota is charged on its day, which may be behind us; anything else is paid as it is marked
        paid_on: e.expected && e.date < today ? e.date : today };
      await this._fwWrite(e.key, null, () => (e.id === null ? this.api('POST', '/api/freelance/expenses', body) : this.api('PUT', `/api/freelance/expenses/${e.id}`, body)),
        `${this.fwExpenseName(e)} paid`, out => this._fwMark(`exp:${out.id}`, this.fwGroup(out.category)), out => `[data-fw="${this.fwGroup(out.category)}"] .fw-gh`);
    },
    async fwPayTax(i, ev) {
      if (this._fwTwice(ev)) return;
      const url = `/api/freelance/tax-payments/${i.year}/${i.period}`;
      if (i.paid_on) return this._fwWrite(i.key, null, () => this.api('DELETE', url), `${i.name} not paid`, null, `[data-fw="${i.key}"] .fw-pay`);
      return this._fwWrite(i.key, null, () => this.api('PUT', url, { paid_on: this.todayIso(), amount: i.amount }), `${i.name} paid`, () => this._fwMark(i.key), `[data-fw="${i.key}"] .medal-btn`);
    },
    _fwMark(...keys) {
      this.fwJust = keys;
      clearTimeout(this._fwJustT);
      this._fwJustT = setTimeout(() => { this.fwJust = null; }, FW_JUST_MS);
    },
    fwIsJust(key) { return !!this.fwJust?.includes(key); },
    // one write at a time, and another row's waits its turn: the page reads the summary again, the toast offers Undo
    async _fwWrite(key, form, run, said, after = null, next = '.fw-add') {
      while (this.fwBusy) {
        if (this.fwBusy === key) return;
        await this._fwDone;
      }
      if (form && (this.fwF !== form || form.key !== key)) return;  // closed while it waited
      this.fwBusy = key;
      let done;
      this._fwDone = new Promise(r => { done = r; });
      if (form) { form.busy = true; form.err = form.bad = ''; }
      try {
        const out = await run();
        if (form && this.fwF === form) form.key = null;
        after?.(out);
        await this.loadFlSummary(this.flYear);
        this.showToast(said, 'neutral');
        this.$nextTick(() => {
          if (form || document.activeElement === document.body || document.activeElement.closest('[aria-hidden="true"]')) {
            (document.querySelector(typeof next === 'function' ? next(out) : next) || document.querySelector('.fw-in > button'))?.focus({ preventScroll: true });
          }
        });
      } catch (e) {
        if (form && this.fwF === form && form.key) form.err = e.message; else this.error = e.message;
      } finally {
        this.fwBusy = null;
        if (form) form.busy = false;
        done();
      }
    },

    // ---------- the stream --------------------------------------------------------------
    // What came in runs down and splits in three. The width of a branch is its money; its solid part is paid,
    // its striped part is not yet.
    _fwTarget() {
      const v = this.fwV;
      if (!v) return [0, 0, 0, 0, 0, 0];
      const t = Math.max(v.in.total, v.tax.total + v.spent.total) || 1;
      return [v.tax, v.spent, v.yours].flatMap(b => [b.paid / t, Math.max(0, b.total - b.paid) / t]);
    },
    fwStreamInit(el) {
      this._fwRO?.disconnect();
      this._fwCur = null;
      this._fwRO = new ResizeObserver(() => {
        if (!el.isConnected) return;
        cancelAnimationFrame(this._fwRaf);
        this._fwCur = this._fwTarget();
        this._fwDraw(el, this._fwCur);
      });
      this._fwRO.observe(el);
    },
    fwPour(el) {
      const to = this._fwTarget(), from = this._fwCur;
      cancelAnimationFrame(this._fwRaf);
      if (!from || this._reduced() || document.hidden) { this._fwCur = to; this._fwDraw(el, to); return; }
      const t0 = performance.now();
      const step = now => {
        const p = Math.min(1, Math.max(0, (now - t0) / FW_POUR_MS)), e = 1 - (1 - p) ** 3;
        this._fwCur = from.map((x, i) => x + (to[i] - x) * e);
        this._fwDraw(el, this._fwCur);
        if (p < 1) this._fwRaf = requestAnimationFrame(step);
      };
      this._fwRaf = requestAnimationFrame(step);
    },
    _fwDraw(el, f) {
      const W = el.clientWidth, H = el.clientHeight;
      if (!W || !H) return;
      const gap = this.fwWide ? 30 : 6, col = (W - 2 * gap) / 3;
      const wide = [f[0] + f[1], f[2] + f[3], f[4] + f[5]];
      const k = Math.min(0.7, (col - 6) / (Math.max(...wide, 0.001) * W));  // the branches narrow on their way down
      const n = x => x.toFixed(1);
      let x = 0, out = '';
      [[f[0], f[1], 'tax'], [f[2], f[3], 'spent'], [f[4], f[5], 'yours']].forEach(([paid, due, name], i) => {
        let to = i * (col + gap) + col / 2 - (paid + due) * W * k / 2;
        for (const [part, striped] of [[paid, false], [due, true]]) {
          if (part <= 0.0005) continue;
          const w = part * W, wTo = w * k, m = H * 0.52, m2 = H * 0.39;
          const d = `M${n(x)} 0C${n(x)} ${n(m)} ${n(to)} ${n(m2)} ${n(to)} ${H}L${n(to + wTo)} ${H}C${n(to + wTo)} ${n(m2)} ${n(x + w)} ${n(m)} ${n(x + w)} 0Z`;
          out += `<path d="${d}" fill="url(#fw-g-${name})"${striped ? ' mask="url(#fw-stripes)"' : ''}/>`;
          x += w; to += wTo;
        }
      });
      const grad = name => `<linearGradient id="fw-g-${name}" x1="0" y1="0" x2="0" y2="1"><stop class="fw-s-in" offset=".04"/><stop class="fw-s-${name}" offset=".62"/></linearGradient>`;
      el.setAttribute('viewBox', `0 0 ${W} ${H}`);
      el.innerHTML = `<defs>${grad('tax')}${grad('spent')}${grad('yours')}<pattern id="fw-hatch" width="9" height="9" patternTransform="rotate(25)" patternUnits="userSpaceOnUse"><rect width="9" height="9" fill="#555"/><rect width="4.5" height="9" fill="#bbb"/></pattern><mask id="fw-stripes"><rect width="${W}" height="${H}" fill="url(#fw-hatch)"/></mask></defs>${out}`;
    },
  };
}
