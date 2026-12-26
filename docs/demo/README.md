# Recording the demo: `docs/demo.gif` and `docs/demo.mp4`

One script plays a tour of a **throwaway, seeded** Kronos and writes both files from the same recording. Your real data
is never involved.

| File | What it is | For |
|---|---|---|
| `docs/demo.gif` | 800 x 450, 10 fps | the README |
| `docs/demo.mp4` | 1920 x 1080, 30 fps, H.264, no sound | a post, a talk, a closer look |

The current ones were recorded at v76, on 2026-12-26.

## Record it

It needs Node 20+, ffmpeg and the project's Python dependencies.

```sh
cd docs/demo
npm install && npx playwright install chromium
node record_demo.mjs
```

The script makes a temporary database, seeds it, serves it on port 8799 (`PORT` changes it) and deletes everything at the
end. It takes some minutes: a frame costs about a third of a second.

To work on the tour, `TRY=1 node record_demo.mjs` records nothing and leaves one picture per scene in `frames/`. The scenes
are in `record()`, in order.

## The tour

About 31 seconds:

1. **Dashboard**: the balance, then the week.
2. **Days**: Tuesday 3 November is empty. The end of the bar is dragged to 18:15, the balance follows, and the entry is saved.
3. **Plan**: three days of vacation are drafted between the holidays.
4. **Year**: the year at a glance and the balance over time.
5. **Weeks**, freelance side: last week is paid out.
6. **Freelance**: what came in, split into tax, spent and yours. Then one RETA fee and one expense are marked as paid.

## How the frames are made

Time is moved by hand. Before each picture, the page's clock (timers, animation frames, dates) and every CSS animation go
forward 1/30 of a second, and the script waits for whatever the page asked the server. So the animations you see are the
real ones, and they play smoothly however slow the machine is.

- The browser's own smooth scroll runs on real time, so the script replaces it with one that runs on the page's clock.
- The pointer is drawn on the page: a picture of a page does not have one.
- The browser starts as a returning visitor, so no hint covers the page.
- Frames are taken at 2x and brought down by ffmpeg, which keeps the text crisp.

The gif uses `dither=none`: on a dark page, dithering is noise that costs megabytes and shows nothing. It keeps
256 colours, or the gradients of Freelance come out in bands. Scrolls change the whole frame, so they are most of its size.

## The data

`seed_demo.py` deletes all work entries, freelance blocks, payouts, expenses, tax payments, income sources and accounts before
writing, so it refuses to run unless `KRONOS_DATA_DIR` is set. The recorder sets it by itself.

The dates are fixed and `KRONOS_NOW` freezes the server at Wed 2026-11-04, 10:12, so the result does not depend on the day
you run it:

- Work entries from 2025-01-01 to Mon 2026-11-02, about 22 months. Tue 3 and Wed 4 November are left empty: the tour logs
  the Tuesday.
- A short note on about one work day in eight.
- Three fictional freelance sources (Lumen Studio, Kestrel Labs in USD, Pine & Quill) and 79 blocks since April. The euro
  weeks are paid out up to 25 October. USD blocks carry a fixed exchange rate, so the seed never calls the network.
- The start date (1 April 2026) with its monthly RETA, two quarters of form 130 already paid and a few expenses, one of them
  still to pay.

The screenshot tests (`tests/e2e/test_ui_snapshots.py`) use the same data: a change in the seed moves their baselines, so run
`make snapshots-update` in the same commit.
