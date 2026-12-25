# Configuration

Environment variables:

| Var | Default | |
|---|---|---|
| `APP_PORT` | `8765` | Internal and published port |
| `TZ` | `Europe/Madrid` | Decides what "today" means everywhere in the app |
| `KRONOS_DATA_DIR` | `/app/data` (container) · `./data` (local) | Where `kronos.db` lives |
| `DATABASE_URL` | derived from `KRONOS_DATA_DIR` | Full override for the SQLAlchemy URL |
| `KRONOS_FX_URL` | the ECB's daily XML | Where the exchange rates come from (the dollar and every other currency the ECB publishes); `""` switches every fetch off (tests, an air-gapped Kronos). `KRONOS_FX_HIST90_URL` / `KRONOS_FX_HIST_URL` override the two dated documents |
| `KRONOS_CRYPTO_URL` | CoinGecko's API | Where the price of a coin comes from; `""` switches every fetch off |
| `KRONOS_HISTORY_DAYS` | `365` | How long the history of changes keeps its change sets (at most the newest 5,000 in any case) |

Everything else is runtime-editable from the Settings tab or `GET`/`PUT /api/config`, and lives
in the `settings` key-value table:

| Setting | Default | |
|---|---|---|
| `daily_target_hours` | `8.0` | Today's contracted hours per work day |
| `daily_target_timeline` | *(derived)* | JSON `[{effective_from, hours}, …]` — the date-effective target history. Editing the single field above appends to this without destroying past rows |
| `cumulative_start_date` | `2025-01-01` | Where the all-time running total begins |
| `reset_annually` | `false` | Auto-advance the cumulative start to Jan 1 each year |
| `work_week_days` | Mon–Fri | Which weekdays count toward the schedule |
| `vacation_budget_days` | `0` | Annual vacation allowance shown on the dashboard; halves allowed (`22.5`) |
| `default_start_time` · `default_end_time` | `09:00` · `17:00` | Pre-filled on the Days tab |
| `holiday_country` · `holiday_region` | *(none)* | Selection remembered for holiday import |
| `country` · `number_format` | `ES` · `en-US` | The country picks the tax module and the holidays' default; the format is how numbers are written (`en-US` 1,234.56, `es-ES` 1.234,56) |
| `profile_name` · `profile_employer` · `profile_extra` | *(empty)* | Printed in the timesheet header; blank lines are left out |
| `freelance_hours_per_week` · `freelance_days_off` | `0` · `0` | The projection to Dec 31 of `GET /api/freelance/summary`: the hours you plan to bill a week, and the days off a year (spread over it). API only since v75, no page shows it |

The freelance side keeps its own tables, edited from Settings → Freelance or the API: **income
sources** (name, hourly rate, a currency, one default and the chain of accounts it is usually
paid through; a source with blocks or payouts is archived, not deleted), the **expenses** and the
**tax payments** (written on the Freelance page), the **accounts** (name,
kind and a currency; an account a payout went through is archived, not deleted, and keeps its
currency) and the **tax inputs per year** (the gross salary of the job held at the same time,
the start date, which is the day of the "alta" (registration) and from which a monthly "RETA" fee is
expected, tarifa plana, the 20 % start-up reduction, the share of each payment set aside — 40 % by default
—, gestoría and other deductible expenses). A year without values of its own uses the latest
earlier year's. The fiscal figures themselves (RETA tramos, IRPF scales, the 130's deadlines)
live in `backend/app/data/fiscal_es.json`, one block per year; a year without a block uses the
latest earlier one, and the page says so. With a country other than Spain, only the share set
aside applies (30% when none was written).

### A note on exchange rates

Kronos never calls the European Central Bank on a timer. It asks when a view needs a rate —
Settings → Currency, the calculator in dollars — and when a block or a payout in another
currency than the euro is saved, for the rate of its own date (a weekend takes Friday's); each
document at most once an hour. The price of a coin comes from CoinGecko in the same way. The
block keeps that rate for good, editable by hand, so an old amount never moves. A block saved
while the ECB is unreachable counts its hours but not its money until you set a rate. Set
`KRONOS_FX_URL=""` to switch fetching off entirely (and `KRONOS_CRYPTO_URL=""` for the coins).

### A note on the target timeline

If you've always worked the same hours, ignore this — the single "Daily target hours" field is
all you need.

If your contract changed (say 8h → 6h in June), set it under *Advanced: my contracted hours
changed over time*. Without it, a single global target silently misprices every day on the other
side of the change, and your cumulative balance is wrong by hundreds of hours. With it, each day
resolves against the row in force on that date.
