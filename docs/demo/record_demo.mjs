/**
 * Records the README's demo, twice from the same recording:
 *   docs/demo.gif   800 px, 10 fps, for the README
 *   docs/demo.mp4   1920x1080, 30 fps, H.264, for a post or a talk
 *
 *   cd docs/demo && npm install && npx playwright install chromium && node record_demo.mjs
 *
 * It makes a throwaway database with `seed_demo.py`, serves it on a spare port with "now" on Wed 4 Nov 2026 at
 * 10:12, and throws both away at the end. It needs Python with the project's dependencies, and ffmpeg.
 *
 * Time is moved by hand, one frame at a time: the page's clock (timers, animation frames, dates) and every CSS
 * animation go forward 1/30 s, the page answers what it asked the server, and then the frame is taken. The
 * animations are the real ones and play smoothly however slow the machine is.
 *
 *   TRY=1   no video: one picture per scene in ./frames, to work on the tour quickly
 */

import { chromium } from 'playwright';
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..', '..');
const PYTHON = process.env.PYTHON || 'python';
const PORT = Number(process.env.PORT || 8799);
const URL = `http://127.0.0.1:${PORT}`;
const NOW = '2026-11-04T10:12:00+01:00';
const FPS = 30;
const DT = 1000 / FPS;
// 1280 px: the header fits in one row, and Days and Freelance have their three columns
const VIEWPORT = { width: 1280, height: 720 };
const TRY = !!process.env.TRY;
const FRAMES = path.join(HERE, 'frames');

const LOG_DAY = '2026-11-03'; // the day the seed leaves empty
const PAID_WEEK = 'W44'; // the last week that is over, and the only one of its source left to pay
const DRAFT_DAYS = ['2026-12-28', '2026-12-29', '2026-12-30'];

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const ease = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);

// ------------------------------------------------------------------ the app, on a throwaway database

const work = fs.mkdtempSync(path.join(os.tmpdir(), 'kronos-demo-'));
const env = {
  ...process.env,
  KRONOS_DATA_DIR: work,
  KRONOS_NOW: NOW,
  KRONOS_FX_URL: '',
  TZ: 'Europe/Madrid',
  PYTHONUTF8: '1',
  PYTHONPATH: path.join(ROOT, 'backend'),
};
delete env.DATABASE_URL;

function python(...args) {
  const r = spawnSync(PYTHON, args, { cwd: ROOT, env, encoding: 'utf8' });
  if (r.status !== 0) throw new Error(`${args.join(' ')}\n${r.stdout}${r.stderr}`);
}

async function serve() {
  try {
    await fetch(URL);
  } catch {
    python('-m', 'alembic', 'upgrade', 'head');
    python(path.join('docs', 'demo', 'seed_demo.py'));
    const args = ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', String(PORT), '--no-access-log'];
    const child = spawn(PYTHON, args, { cwd: path.join(ROOT, 'backend'), env, stdio: 'ignore' });
    for (let i = 0; i < 300; i++) {
      try {
        if ((await fetch(`${URL}/api/version`)).ok) return child;
      } catch {
        await sleep(200);
      }
    }
    child.kill();
    throw new Error('the server did not start');
  }
  throw new Error(`port ${PORT} is taken: set PORT`);
}

// ------------------------------------------------------------------ what the page gets before it loads

const CURSOR_SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" width="22" height="22">' +
  '<path d="M3 1.5 L3 16 L6.6 12.6 L9 18 L11.6 16.9 L9.2 11.7 L14 11.5 Z" ' +
  'fill="#fff" stroke="#111" stroke-width="1.1" stroke-linejoin="round"/></svg>';

function prepare(svg) {
  // a returning visitor: no hint covers the page
  for (const k of ['k-dial-hint', 'k-locale-hint']) localStorage.setItem(k, '1');

  // how many answers the page is waiting for
  window.__waiting = 0;
  const fetch_ = window.fetch;
  window.fetch = async (...a) => {
    window.__waiting++;
    try {
      const r = await fetch_(...a);
      await r.clone().arrayBuffer();
      return r;
    } finally {
      window.__waiting--;
    }
  };

  // the browser's own smooth scroll runs on real time: this one runs on the page's clock
  const glide = (to) => {
    const from = window.scrollY, t0 = performance.now(), ms = 420;
    const step = () => {
      const t = Math.min(1, (performance.now() - t0) / ms);
      window.scrollTo(0, from + (to - from) * (1 - (1 - t) ** 3));
      if (t < 1) requestAnimationFrame(step);
    };
    if (Math.abs(to - from) > 1) requestAnimationFrame(step);
  };
  const into = Element.prototype.scrollIntoView;
  Element.prototype.scrollIntoView = function (o) {
    if (o?.behavior !== 'smooth') return into.call(this, o);
    const from = window.scrollY;
    into.call(this, { ...o, behavior: 'instant' });
    const to = window.scrollY;
    window.scrollTo(0, from);
    glide(to);
  };
  const scrollTo_ = window.scrollTo.bind(window);
  window.scrollTo = (a, b) => (a?.behavior === 'smooth' ? glide(a.top ?? window.scrollY) : typeof a === 'object' ? scrollTo_(a) : scrollTo_(a, b));

  // every CSS animation and transition is held, and goes forward with the frames
  const at = new WeakMap();
  window.__forward = (dt) => {
    for (const a of document.getAnimations()) {
      if (a.playState === 'finished') continue;
      const t = at.has(a) ? at.get(a) + dt : 0;
      if (!at.has(a)) a.pause();
      at.set(a, t);
      const end = a.effect.getComputedTiming().endTime;
      if (t >= end) a.finish();
      else a.currentTime = t;
    }
  };

  // the pointer: pictures of a page do not have one
  window.__pos = { x: 640, y: 420 };
  window.__pointer = (x, y, down) => {
    let el = document.getElementById('__pointer');
    if (!el) {
      el = document.createElement('div');
      el.id = '__pointer';
      el.innerHTML = svg;
      el.setAttribute('aria-hidden', 'true');
      el.style.cssText =
        'position:fixed;z-index:2147483647;left:0;top:0;margin:-3px 0 0 -3px;pointer-events:none;line-height:0;' +
        'filter:drop-shadow(0 1px 2px rgba(0,0,0,.6))';
      document.documentElement.appendChild(el);
    }
    window.__pos = { x, y };
    el.style.transform = `translate(${x}px, ${y}px) scale(${down ? 0.82 : 1})`;
  };
}

// ------------------------------------------------------------------ the recording

/** ffmpeg, taking one PNG after the other into a lossless file. */
function recorder(file) {
  const args = ['-y', '-loglevel', 'error', '-f', 'image2pipe', '-framerate', String(FPS), '-c:v', 'png', '-i', '-'];
  const p = spawn('ffmpeg', [...args, '-c:v', 'libx264rgb', '-preset', 'ultrafast', '-qp', '0', file], {
    stdio: ['pipe', 'inherit', 'inherit'],
  });
  const closed = new Promise((ok, no) => p.on('close', (c) => (c === 0 ? ok() : no(new Error(`ffmpeg: ${c}`)))));
  return {
    add: (png) => new Promise((ok) => (p.stdin.write(png) ? ok() : p.stdin.once('drain', ok))),
    end: () => (p.stdin.end(), closed),
  };
}

function encode(master, name, args) {
  const out = path.join(ROOT, 'docs', name);
  const r = spawnSync('ffmpeg', ['-y', '-loglevel', 'error', '-i', master, ...args, out], { stdio: 'inherit' });
  if (r.status !== 0) throw new Error(`ffmpeg failed on ${name}`);
  console.log(`docs/${name}: ${(fs.statSync(out).size / 1e6).toFixed(1)} MB`);
}

async function record(browser, master) {
  const context = await browser.newContext({
    viewport: VIEWPORT,
    deviceScaleFactor: 2, // taken at 2x and brought down by ffmpeg: crisp text
    colorScheme: 'dark',
    reducedMotion: 'no-preference',
    locale: 'en-GB', // 24 h time fields
    timezoneId: 'Europe/Madrid',
  });
  await context.addInitScript(prepare, CURSOR_SVG);
  const page = await context.newPage();
  page.on('pageerror', (e) => console.error('page error:', e.message));
  await page.clock.install({ time: new Date(NOW) });
  await page.goto(`${URL}/#dashboard`, { waitUntil: 'networkidle' });
  await page.evaluate(() => document.fonts.ready);
  await page.clock.pauseAt(new Date(Date.parse(NOW) + 60_000));

  const video = TRY ? null : recorder(master);
  let frames = 0;

  /** The page has every answer it asked for. */
  const answered = async () => {
    for (let quiet = 0; quiet < 2; ) {
      quiet = (await page.evaluate(() => window.__waiting)) === 0 ? quiet + 1 : 0;
      if (quiet < 2) await sleep(4);
    }
  };
  let owed = 0;
  /** One frame: 1/30 s of the page's time. */
  const frame = async () => {
    owed += DT;
    const ms = Math.floor(owed);
    owed -= ms;
    await page.clock.runFor(ms);
    await answered();
    await page.evaluate((dt) => window.__forward(dt), DT);
    if (video) await video.add(await page.screenshot({ animations: 'allow' }));
    frames++;
  };
  const hold = async (s) => {
    for (let i = 0; i < Math.round(s * FPS); i++) await frame();
  };
  const scene = async (name) => {
    console.log(`${(frames / FPS).toFixed(1).padStart(5)} s  ${name}`);
    if (TRY) await page.screenshot({ path: path.join(FRAMES, `${name}.png`) });
  };

  const point = (x, y, down = false) => page.evaluate(([a, b, d]) => window.__pointer(a, b, d), [x, y, down]);
  /** The pointer goes to a place, as a hand does; `scroll` moves the page at the same time. */
  const go = async (x, y, s, { down = false, scroll = null } = {}) => {
    const from = await page.evaluate(() => ({ ...window.__pos, top: window.scrollY }));
    const n = Math.max(1, Math.round(s * FPS));
    for (let i = 1; i <= n; i++) {
      const k = ease(i / n);
      const px = from.x + (x - from.x) * k, py = from.y + (y - from.y) * k;
      if (scroll !== null) await page.evaluate((v) => window.scrollTo(0, v), from.top + (scroll - from.top) * k);
      await page.mouse.move(px, py);
      await point(px, py, down);
      await frame();
    }
  };
  const middle = async (locator) => {
    const b = await locator.boundingBox();
    if (!b) throw new Error(`not on the page: ${locator}`);
    return { x: b.x + b.width / 2, y: b.y + b.height / 2 };
  };
  const press = async ({ x, y }) => {
    await page.mouse.down();
    await point(x, y, true);
    await frame();
    await frame();
    await page.mouse.up();
    await point(x, y);
    await frame();
  };
  /** The pointer goes to a control and presses it; the page scrolls on the way when it is out of sight. */
  const click = async (locator, s = 0.5) => {
    const at = await middle(locator);
    const { top, end } = await page.evaluate(() => ({
      top: window.scrollY,
      end: document.documentElement.scrollHeight - window.innerHeight,
    }));
    let to = null;
    if (at.y > VIEWPORT.height - 60 || at.y < 60) {
      to = Math.round(Math.min(end, Math.max(0, top + at.y - VIEWPORT.height * 0.6)));
      at.y -= to - top;
      s += 0.4;
    }
    await go(at.x, at.y, s, { scroll: to });
    await press(at);
  };
  /** Scroll so that `y` of the page is at the top, the pointer resting where it is. */
  const scroll = async (y, s) => {
    const p = await page.evaluate(() => window.__pos);
    await go(p.x, p.y, s, { scroll: y });
  };
  const bottom = () => page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight);
  /** To a tab, from wherever the page is: it goes back to the top on the way. */
  const tab = async (name, s = 0.6) => {
    const at = await middle(page.getByRole('tab', { name, exact: true }));
    const top = await page.evaluate(() => window.scrollY);
    await go(at.x, at.y + top, s, { scroll: 0 });
    await press({ x: at.x, y: at.y + top });
  };

  // -- 1. Dashboard: the balance, and the week
  await point(640, 420);
  await page.mouse.move(640, 420);
  await hold(1.2);
  await scene('1-dashboard');
  await scroll(await bottom(), 0.9);
  await hold(1.0);
  await scene('1-dashboard-end');

  // -- 2. Days: yesterday is empty; the bar is pulled to 18:15, and the entry is saved
  await tab('Days');
  await hold(0.4);
  await click(page.locator(`.log-cal-day[aria-label="${LOG_DAY}"]`), 0.6);
  await hold(0.5);
  await scene('2-days');
  const grip = await middle(page.locator('.dr-grip--end'));
  await go(grip.x, grip.y, 0.6);
  await page.mouse.down();
  await point(grip.x, grip.y, true);
  await frame();
  await go(grip.x + 34, grip.y, 0.9, { down: true });
  await hold(0.2);
  await page.mouse.up();
  await point(grip.x + 34, grip.y);
  await hold(0.4);
  await scene('2-days-dragged');
  await click(page.getByRole('button', { name: 'Create entry' }), 0.6);
  await hold(1.4);
  await scene('2-days-saved');

  // -- 3. Plan: three days off between the holidays, hollow until they come
  await tab('Plan');
  await hold(0.4);
  await click(page.getByLabel('Next month'), 0.5);
  await hold(0.2);
  for (const d of DRAFT_DAYS) await click(page.locator(`[data-pdate='${d}']`), 0.3);
  await hold(1.0);
  await scene('3-plan');

  // -- 4. Year
  await tab('Year');
  await hold(1.4);
  await scene('4-year');

  // -- 5. Weeks: the last week is paid out
  await tab('Weeks');
  await hold(0.3);
  await click(page.locator('.side-pill').getByRole('radio', { name: 'Freelance' }), 0.5);
  await hold(0.4);
  const week = page.locator('tbody', { has: page.locator('.wk-main', { hasText: PAID_WEEK }) });
  await click(week.getByTestId('pay-open').first(), 0.6);
  await hold(0.6);
  await scene('5-weeks');
  await click(week.getByTestId('pay-confirm').first(), 0.6);
  await hold(1.8);
  await scene('5-weeks-paid');

  // -- 6. Freelance: what came in, in three; two things to pay are paid
  await tab('Freelance');
  await hold(1.3);
  await scene('6-freelance');
  await scroll(await page.evaluate(() => document.querySelector('#fw-tax').getBoundingClientRect().top - 330), 0.9);
  await hold(0.6);
  await scene('6-freelance-lists');
  await click(page.locator('#fw-tax .fw-pay').first(), 0.5);
  await hold(1.0);
  await click(page.locator('#fw-spent .fw-pay').first(), 0.5);
  await hold(2.2);
  await scene('6-freelance-paid');

  await video?.end();
  await context.close();
  console.log(`${frames} frames, ${(frames / FPS).toFixed(1)} s`);
}

if (TRY) {
  fs.rmSync(FRAMES, { recursive: true, force: true });
  fs.mkdirSync(FRAMES, { recursive: true });
}
const server = await serve();
const browser = await chromium.launch();
try {
  const master = path.join(work, 'demo.mkv');
  await record(browser, master);
  if (!TRY) {
    // `dither=none`: on a dark page dithering is noise that costs megabytes and shows nothing
    // and with fewer than 256 colours the gradients of Freelance come out in bands
    const palette = '[a]palettegen=stats_mode=full:max_colors=256[p];[b][p]paletteuse=dither=none:diff_mode=rectangle';
    encode(master, 'demo.gif', ['-vf', `fps=10,scale=800:-1:flags=lanczos,split[a][b];${palette}`, '-loop', '0']);
    encode(master, 'demo.mp4', [
      ...['-vf', 'scale=1920:1080:flags=lanczos,format=yuv420p', '-c:v', 'libx264', '-preset', 'slow', '-crf', '16'],
      ...['-profile:v', 'high', '-movflags', '+faststart', '-map_metadata', '-1', '-an'],
    ]);
  }
} finally {
  await browser.close();
  server.kill();
  await sleep(500);
  fs.rmSync(work, { recursive: true, force: true, maxRetries: 5, retryDelay: 300 });
}
