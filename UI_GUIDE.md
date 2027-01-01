# Kronos UI guide

This guide holds the rules that keep every page of Kronos looking and behaving the same. `DESIGN.md` says how Kronos looks (colours, type, motion); this file says how information is presented, so the pages do not drift apart again. Read it before any UI change, and update it in the same change when a rule moves.

The rules come from the audit of 2026-11-05 (Phase 39) and from well-known usability guidance, cited at the end of each rule. Where a rule is a decision of Miguel's and not a convention, it says so.

# The rules at a glance

1. The same thing looks the same, sits in the same place and uses the same words on every page.
2. Every page starts with one page head: the title on the left, the controls on the right.
3. In the head, the controls go in a fixed order: the page's own buttons, then the Employee/Freelance pill, then the year selector.
4. Exports are small buttons in the head, never a block at the bottom of the page.
5. One primary button per view, and every primary button looks like "Create entry".
6. Numbers have one format per kind: hours, money, percent, dates.
7. Page titles outside a card all look like "Calculator"; titles inside a card are card titles.
8. Hints are the exception: if a label is clear, nothing explains it.
9. An empty list says what is missing and offers one action.
10. The tie marks the employee side and the bolt the freelance side, wherever both appear. Icons are Kronos's own, never an emoji.

# Words you will meet

These are the terms used in design circles, with what each means in Kronos.

- Design token: a named value that records one design decision, such as `--k-brass` for the accent colour. A component uses the name, never the raw hex.
- Semantic token: a token named by its role (`--k-muted`, `--k-deficit`) and not by its look (`--grey-500`).
- Design system: the standards plus the reusable pieces that make many screens consistent. In Kronos it is `DESIGN.md`, this guide and `styles.css`.
- Style guide: the visual rules (colour, type, tone). Kronos keeps it in `DESIGN.md`.
- Pattern: a solved layout problem that is reused, such as the page head or the "+ Add" opener.
- Page head: the top block of a page, with the title on the left and the controls on the right (`.page-head`).
- Primary action: the one main button of a view, such as "Create entry". Everything else is secondary.
- Secondary button: a lower-weight action, drawn as an outline (`secondary outline`, `.head-btn`).
- Ghost button: a button with no fill at all. Kronos does not use it any more.
- Destructive button: an action that deletes or cannot be undone (`.btn-danger`), always confirmed first.
- Drag handle: six dots at the start of a row (`.grip`) that put a list in your order. A mouse or a finger grabs it at once, with no hold; the arrow keys move the row one place. It is at least 24px each way, and 30x38px on a phone. Day templates, Income sources and live Accounts have one.
- Account boxes: four boxes after an income source's name (`.chain`, `.slot`), the accounts its payouts usually go through, in order. A box fills from a list that opens on a click, a tap or a key (arrows move, Escape closes); the X empties it; each change is saved at once. An account is in a chain once, a chain has no holes, and on a phone the boxes take a line of their own. An account's name in the Accounts card is a chip (`.acct-chip`, not an archived one) that is dragged into a box: a mouse after 5px, a finger after holding it 300 ms, so that a swipe on a name still scrolls (no `touch-action` on the chip). A copy follows the pointer, the boxes breathe, the one under the pointer is lit, and a drop anywhere else changes nothing. The chip is not focusable: the list of a box is the way for a keyboard. Its tooltip, "Drag into a box above", is its only text.
- Payout cell: the money of one source and one week, in Weeks (`_pay_cell.html`, `payRow`). A row with no payout and no draft is shut: it shows one "Pay out" button (`.pay-open`, the outline of Confirm) and its hours and estimate. "Pay out" opens the cell and Confirm, with the focus in the first field. An opened row with nothing typed shuts again when the focus leaves it, or on Escape, which gives the focus back to "Pay out". A row with a draft is open, after a reload too, and a paid row is never shut. Shutting hides the fields; it never clears a draft. On a phone a shut row is one line: the source, its hours and estimate, and "Pay out". One line per account of the source's chain (`.payc-l`, 2rem tall): the account's mark, the amount with an X inside its box (`.clr`, clears what was typed), the account's select. A typed amount stays as typed and the lines after it follow it; an amount that was not typed is muted and italic. The Gap is level with the first line and the DIFF chip with the last. The figures are the server's (a preview a moment after the last key); nothing is saved until the row's Confirm button. What was typed and not confirmed is kept in the browser (`k-pay-drafts`) until Confirm or the round arrow beside it (`.pay-undo`, "Discard changes"); Confirm is an outline (`.calm`) on an unsaved row nobody touched and solid, with the small coin, once something changed. A saved row without a draft shows its "paid out" badge where Confirm was, with Delete under it, on each source's line. Delete shuts the row again and gives the focus to its "Pay out". Only a paid row carries a badge: an unpaid row says nothing about waiting, and a week of several sources says "paid out" or "part paid out" once one is paid. A Confirm that saved drops the seal of Kronos where the button was (`.seal`, in `.tail-top`, hiding the badge and Delete meanwhile): it rings and gives the line a small thud as it lands, the coins fly from it once, then it leaves and the badge inks in. Two seals can run at once; with reduced motion there is none.
- Payouts waiting: one chip in the Freelance card of Days ("18 payouts waiting · open Weeks", `payWaitList`). It counts the rows of Weeks that are over, have blocks and no payout; Weeks marks the same rows from the same list (`data-waiting`). It opens Weeks on the Freelance side with those rows in view. With nothing waiting there is no chip. A payout is confirmed in Weeks only.
- Block rows: the blocks of an open week in Weeks › Freelance (`tr.blk`), one per block under the week's lines. From 901px the column header sticks to the page, so the table's wrap must not scroll and a row that does not fit would scroll the whole page. Between 901 and 1279px the rows give up columns instead: Start and End (`.blk-time`) up to 1279px, and Rate and Amount (`.blk-rate`) too below 1024px. Hours, the euros and the note always stay; the rest is in the block's form.
- Exception to the autosave rule: a payout is saved by Confirm, the only thing in Kronos that is not saved as you type. Typing only draws a preview.
- History card (Settings → General → History): a ledger (DESIGN.md), newest first: each day engraved once, each change a plate with who made it, its name, its number and what changed in small muted text, and its time at the end; its one button says what it does ("Undo", or "Redo" for an undo). A change that was undone is struck through with an "undone by #n" pill. A refused undo shows a deficit box above the list with each reason and an "Undo #n first" button beside it. The save toast's action is "Undo" for a few seconds after any change, unless the toast has an action of its own.
- Segmented control: a short row of exclusive options that switch the view of the same data. The Employee/Freelance pill is one (`.seg-toggle`).
- Tabs: navigation between separate sections. The top navigation is made of tabs.
- Toggle (switch): one on/off setting that applies at once, such as "Tarifa plana".
- Chip or pill: a small rounded label that states something and can be clicked (`.fl-jump`, `.update-pill`).
- Tabular figures: digits that all have the same width, so columns of numbers line up (`.metric`).
- Empty state: what a list or chart shows when it has no data yet.
- Progressive disclosure: showing the common things first and hiding the rare ones behind one control ("+ Add break", "+ Add note").
- Microcopy: the small texts of the interface, such as button labels, hints and errors.
- Sentence case: only the first word and proper names are capitalised ("Add break", not "Add Break").
- Visual hierarchy: size, weight and colour tell the eye what matters first.
- Interface inventory: every distinct button, tab and table of the app shown side by side, so the differences stand out.

# Page anatomy

Every tab starts with `<header class="page-head">`. The title is on the left. The controls are in `.page-head-controls`, on the right, in this order from left to right:

1. The page's own buttons, all `.head-btn`: a shortcut ("Freelance options"), the PDF of Weeks, search or the exports. The exports of Year are one "Export" menu (`.head-btn`, `.exp-menu`), not one pill each: its items are "CSV", "JSON", "Freelance CSV" and "Payouts CSV" (with the bolt), the last two only with an income source. Freelance has the same menu with its two CSV files, and there the shortcut to the options and the menu are icon buttons (`.head-ic`), each with an accessible name and a tooltip ("Freelance options", "Export"). It is a menu button in the WAI-ARIA sense: Enter, Space and the arrows open it, the arrows, Home and End move, Escape closes it and gives the focus back to the button, and a click outside or a choice closes it. Search in Weeks is an icon ("Search notes") that opens its field, also with the / key; the field closes when it is left empty and stays open while it holds text. The one page whose main action is a creation, Tasks, has it here as its primary button, "+ New task" (`btn-action`), after the three controls of its tape: "Zoom out", "Zoom in" and "Now" (`head-btn`).
2. The Employee/Freelance pill, when the page has both sides (Weeks and Year today). It is one choice for the whole app (`side`, kept in the browser as `kronos.side`): picking Freelance on Year shows Freelance on Weeks, and it is still there after a reload. One partial draws it (`_side_pill.html`), and a page with a single side (Dashboard, Plan, Days, Tasks, Freelance, Settings) does not draw it. With no income source there is no pill and the employee side is shown, whatever is stored. Its knob slides between the two halves (180 ms, off under reduced motion).
3. The year selector (`.year-step`, plus "All" in Weeks).

On a phone the controls row spans the whole head and wraps, but the year selector stays at the right edge. After the head come the content blocks, each one a card or a section with a title.

Year, after its head: Year at a glance, Balance over time with the Range card, the Weekday pattern and the Daily surplus, the Years table and Records. The legend of Year at a glance names only the colours of the year shown, and the grid has no week numbers. The Range card shows four figures of the side the pill chose (Employee: Balance, Net worked, Target, Per work day; Freelance: Billed, Hours, € / h gross, € / h yours) and the rest behind "More", which stays open while the range changes. The Years table is drawn from two years of data on. Records show two lines, the longest day and the longest positive streak, and "All records" opens the rest. "Reset zoom" is there only while the chart is zoomed.

Rule 3 is Miguel's decision (2026-11-05): a user who learned where the pill is on one page must find it in the same place on the others. Nielsen's heuristic "consistency and standards" asks for exactly this, and Jakob's law adds that people expect an app to work like the others they already know. Primer's PageHeader follows the same layout, with the actions at the top right.

# Buttons

- One primary button per view. It uses `button.btn-action` (brass fill, 6px radius, bold); the full-width variant is `.btn-action.btn-action--block` (Create entry). Where a view has two cards, the second one's action is a brass outline, as "+ Add block" and "Commit" are.
- Secondary buttons are `secondary outline`, and in the head `.head-btn`. An opener such as "+ Add break" is secondary too.
- Labels start with a verb and use sentence case. Use "Add" to put something in a list and "Create" for a new entry of the main ledger; do not mix them for the same action.
- A destructive action uses `.btn-danger` and asks for confirmation.
- Pick the control by what it does: tabs move between sections, a segmented control switches the view of the same data (two to five options), a toggle is for an on/off setting that applies at once.

# Numbers and dates

Kronos has one helper per kind of number in `app.js`. Never format by hand in a template.

- Hours: `fmtHours` for totals (trailing zeros trimmed: 34.5h) and `formatSurplus` for signed deltas (always two decimals: +24.50h). This is Miguel's decision.
- Money: `fmtMoney`, always with cents and a thousands mark: €1,289.71 in the default format. Inside a chart a label may round (`fmtMoney0`: €1,290) because it has no room for cents. A coin keeps up to 8 decimals with the trailing zeros trimmed and its code after the number: 0.0105 BTC.
- A payout has one line per account of its chain (see "Payout cell"). Under the last one, "= €877.94" appears only for an account not in euros. A payout that arrived in another currency than its source gets a small chip with the percentage ("DIFF -7.4%") whose tooltip is one sentence ("€70.19 less than billed"). A row in a single currency gets no chip.
- Tooltips and help chips list what you can do, action first and then its effect, one short line each ("Drag bar to adjust work time"). A status chip says only its conclusion. `test_no_tooltip_or_help_is_a_paragraph` fails on any line over 90 characters.
- Number format: one setting (Settings > General, "Country and format") governs every number the app prints and every number typed into a text field, such as the Calculator, a payout, an exchange rate and "worth €". It is one of `1,234.56` (the default), `1.234,56`, `1 234,56` and `1'234.56`. The digits are made as ever and only the two separators change (`swapMarks`), and what is typed is read in the chosen format (`parseNum`). The Calculator has no Spanish decimals of its own any more: it follows the setting like everything else. This is Miguel's decision (2026-11-07).
- Compact exceptions, on purpose: the weekday averages under the Weekday pattern bars keep one decimal (+0.7h) because the cell is narrow.
- Numbers use the `.metric` class, so the digits are tabular and the columns line up, and numeric columns are right-aligned.
- Dates have two forms, and the form follows what the reader is doing (Miguel, 2026-11-05). Where the reader looks things up, scans a column or sorts (Weeks, the Records, the exports), the date is exact and sortable: ISO, `2026-11-05`. Where the reader takes in a card or a label in passing (the Dashboard, Plan, Days, chips), the date is short and carries the weekday, which is what places it in the week: "Thu, Nov 5". A table needs a fixed width and an order that sorts, a card is read like a sentence. Never mix the two forms inside one block.

MDN documents tabular figures and `Intl.NumberFormat`, the helper the formatters use.

# On a phone

A phone is not a small desktop, and it is held in one hand. The tabs are a bar at the bottom of the screen, under the thumb, with an icon over each label. Tasks is always in it, so the bar has six tabs, and seven once an income source exists (Freelance); at 375px a column is 53px and every label stays on one line. In Days the day's result and its main button are a dock just above that bar, so the action is always in reach; Delete stays in the form, away from the thumb. Both step aside while the keyboard is up, but not for a time or date field, which opens the phone's own picker. They come back when the press that ends the typing is over, so a button at the foot of the screen gets its press. Days shows the year as twelve letters instead of twelve mini months, and folds its legend. A table with more columns than fit becomes rows of two lines: line 1 says what the row is and holds the numbers that matter, line 2 holds the detail, and nothing is dropped. Weeks and the Plan ledger work this way. The column headers go, and with them sorting by clicking a header, because a phone has no room for them. The whole row is the tap target, so the pencil goes too. Nothing that matters scrolls sideways: the heatmap is the one deliberate exception, because a year does not fit. A control is at least 24px each way, which is the WCAG 2.2 minimum; a link inside a sentence is exempt. When two blocks sit side by side on a desktop, the one that explains the main chart comes right after it on a phone, as the Range card does in Analytics.

# Titles, hints and empty states

- A title outside a card is an h2 in `.section-header.an-head`, 1.25rem, like "Calculator". Inside a card it is `.card-title h3`.
- A hint line is the exception. If a label is clear, nothing explains it. When the information is still worth having, it moves to a "?" (`.q-chip`) beside the label or the card title: one short line, action or conclusion first, with an accessible name that carries the same line. In Settings every hint under a setting works this way. A warning stays in the page, in bold ("This cannot be undone."). Task-critical information never lives only in a tooltip.
- An empty state says "No <things> yet." plus at most one link with a short verb phrase: "No sources yet. Add one". No explanation sentence.
- Optional fields hide behind one opener, at most one level deep.
- A sentence that explains a figure or a rule is a "?" chip (`.q-chip`) of one short line, not text on the page. A warning stays as text.
- A group of settings that are set once folds into one opener whose label says what is set (`.calc-fold`, a `<details>`): "Assumptions · USD · 220 days · 2.25 h". The results stay outside it.

# The marks and the kinds of day

The tie marks the employee side, the bolt the freelance side and the nut the General group of Settings. They go on the pill, on titles and buttons that exist for one side only (the Freelance exports, the Settings navigation, "Balance over time") and on the Dashboard blocks that sit next to each other. They are decoration plus a quick signal, so they are `aria-hidden` and the accessible name stays plain ("Employee", "Freelance").

- Every icon is a symbol of `_icons.html` and is drawn with a macro of `_medal.html`: `mark()` for a mark beside a name, `icon()` for a tool, `medal()` for an idea with a state. An emoji changes its look with each system, so none is used.
- A kind of day is written with `day_pill()`: its medallion and its name. On a phone the row of a work day in Weeks shows the medallion alone, and the name stays for a screen reader.
- A kind of day is picked with `day_picks()`: five radios with their icon, in Days, in Plan and in the form for many days. The arrow keys move the choice.
- An icon is never the only label of a button, with these exceptions, which carry an accessible name and a tooltip: the search and the PDF of Weeks, the export of Year, the options, the export and the eye of a row of Freelance, and the shortcuts and the settings of the header.

# Freelance

The Freelance tab (`_tab_freelance.html`, `flow.js`, `.fw-*`) answers four questions and nothing else: what came in, what to hold for tax, what was spent and what is left. A later change that touches it keeps these rules.

- "In" is the one big figure. It opens the weeks behind it, and from 7 weeks on they are grouped by month.
- Below it the money splits in three: Tax, Spent and Yours. Each one is a "mouth" (medallion, name and figure) over its list. From 1280px the three lists are open (a narrower column has no room for a name beside its amount), and below that one list shows at a time, and its mouth is the button that opens it.
- Tax is everything that goes to the state: the 130s, the return and the RETA (Social Security abroad). The RETA goes on top of the share that is held, its rows come before the quarters, and its icon is red also in the expense form. An expense that becomes RETA moves to Tax, and on a phone the page follows it there.
- The state is drawn, not written (`DESIGN.md`, "The enamel"). The only words about it are a date ("paid Oct 12", "by Feb 1") and, under a total that is paid in part, what is left ("€300.00 to pay").
- "Mark paid" is there only when the payment can be made. A quarter that is still running shows its deadline instead, because its figure can still move. Every write has an Undo in the toast. A second press on the same spot within half a second is the same press: the next row has come up there, and it must not be paid by a double tap.
- A figure that is not paid yet is Kronos's estimate, and once it is paid it is what was really paid. The page says "estimate" once, at the foot.
- What is still to pay goes first, the oldest day on top, and what is paid is grouped by category under it. Tax says so with two small headings, "To pay" and "Paid", because the RETA can be in both: a payment that is made goes down to the second one. Under "From 2025" the year takes the place of "To pay". The amounts of a list end on one right edge, so the arrow of a group goes after its name.
- An expense is written in the list, in the form that "+ Add expense" opens. Its name, its day and whether it is paid are in view, and the deductible share is behind "+ Deductible".
- Every row of Tax and Spent, every group and every line of a group ends in an eye. It leaves the row out: grey, its amount struck through, and its money in Yours, with "+€20.00" under it. It is a question and not a change: nothing is written, and another year, another page or a reload count everything again. A row that is out cannot be paid, and its "Mark paid" keeps its room, so no row moves under the finger. The eye of a group in part is dashed and brings all of it back. "Count all", at the foot, is there only while something is out.
- What was left to pay from the year before sits under its own small heading, "From 2025", and does not count in this year's figures.
- The Calculator is behind its button, at the foot of the page.
- With a country other than Spain there are no quarters, no "alta" and no deductible share: Tax is one line for the year.

# Tasks

The Tasks tab (`_tab_tape.html`, `tape.js`, `.tp-*`; `#tasks`, key T, after Year and before Freelance) is a tape on which time is written by hand. Nothing runs: there is no clock, no "I'm here", no Run or Done, no "Still here?", no chip with running time and no client timer. A later screen that touches it keeps these rules.

- The head has its zoom buttons ("Zoom out", "Zoom in"), "Now" and the primary "New task" ("+ New task", only "+" on a phone). With no income source the page says so in one line with a link to the options, and "New task" is off. With a source and no project, one line says "No project yet. Make one.", and the form can make the project and the task together.
- The tape is one strip that scrolls left and right (wheel, trackpad, touch, dragging the empty tape, the keys), inside a bezel of the year dial's brass and knurling (`--k-metal-*`). It opens with now in view, and it asks for 14 more days when it is scrolled near an end, without moving. A tape dragged with the mouse and let go while moving goes on by itself and slows down with the year dial's friction (`TAPE_FRICTION`); a press, the wheel or a key stops it, holding it still before letting go leaves it where it is, and under reduced motion it never goes on. An end of a block is grabbed within 10px inside it (a third of a narrow block) and 5px outside it, and there the cursor is `ew-resize`; a block 30px wide or more shows two notches at its ends under the pointer and when picked. There is no pointer, no legend and no hint line. Zoom has four steps (0.25, 0.5, 1 and 2 px a minute).
- One lane per task, with its name at the left (its letter chip alone on a phone). My blocks are on the upper row and the machine's on the lower row, striped. A lane is hatched before the task started and after it was submitted. A block ahead of now is a plan: dashed, and it counts nothing. A block on several tasks is one block, drawn on each lane with a light line along its foot.
- Time is written by a double click (a double tap) on a lane: 30 minutes centred there, in steps of 5, mine on the upper row and the machine's on the lower. A block is dragged to move it and by its ends to resize it, in steps of 5. A refusal puts it back and the page's one message line says why, with the API's own sentence. The message line says conclusions only ("Merged with the machine block 14:00-15:30").
- Under the tape, the picked task: its one figure ("3:20 / 6:00", or the hours alone without a target), its range, Submit and Delete task, all on one line, and under it the list of its blocks, oldest first. Submit is the one solid brass button of the panel. The list is a ledger (`DESIGN.md`, "The ledger"): the day is said once, engraved over the lines of that day ("Sat 5 Dec"), and each block is a plate with a spine of its task's colour, solid for mine, striped for the machine's and dashed for a plan. From 641px every line shows its fields: start, end, the kind as a mark and a word ("You", "Machine") that a click turns over, one chip per task, note or label, the hours in brass (muted, with "plan", on a plan) and a cross that deletes; the picked line adds its day ("Sat 5 Dec", a list of the days loaded) and Split. The range is the same kind of fields ("Start", day and time, then "open" or the submission). The list is a table: a field has the same width on every line, and a line without one (no end day, no chips, no "plan") leaves its room, so every column starts where the one above it does. A field that takes the focus picks its block, and after a save the focus stays in the list. On a phone the range is a text ("Mon 7 Dec 09:00 - open") that opens to be typed, a block is a line of text, and only the picked one shows the fields. A submitted task shows Accepted, Rejected, Reopen and what it pays, through `fmtMoney`. Delete task asks once, naming what goes ("Delete task A and its 4 blocks?"), and "Cancel" has the focus.
- Keys. On the tape: Left and Right scroll an hour, N goes to now. On a lane's name: B adds a block of mine at the first free half hour before now, Shift+B a machine block. On a block: Enter picks it, Left and Right move it 5 minutes, Shift+Left and Shift+Right move its end, Alt+Left and Alt+Right its start, M turns it into the other kind, S splits it, Delete removes it, Escape lets go of it. Blocks are buttons in time order, every field has an accessible name and the focus is never lost after a redraw.
- Motion is for three moments only: a merge, a task deleted and a submit, plus the tape going on after a throw. Dragging and picking make none, and none of it runs under reduced motion. Nothing in `.tp-*` has a transition.
- One colour per task, from `--k-task-0` to `--k-task-6` by its position. Hours are `h:mm` through one formatter (`tapeHM`). The server's `now` is the clock, and the plan flag, the figure and the money come from the API, never from the browser's date.
- Tests: `tests/e2e/test_tasks_tape.py` drives it on a server with a frozen clock, and `tests/e2e/test_ui_geometry.py` measures it at 1280 and 375px (controls of 24px, 44px for what a finger taps, the names on the rows of their lanes).

# Decisions log

- 2026-11-05: the Employee/Freelance pill sits in the page head, left of the year, on every page that has it. It replaced the tab strip of Days.
- 2026-11-05: in Days > Freelance a week's numbers are always on screen, and the arrow only shows or hides its days. On a wide screen a one-source week is a single line.
- 2026-11-06: Days > Employee works the same way, and its week numbers sit under the table's own columns, which hold still when a week opens.
- 2026-11-06: in Days, a strip with one tick per week (the bezel) replaces Expand all and Collapse all. Press a tick to open its week and jump to it, drag to open or close several, and use the chip's + and - for all of them.
- 2026-11-06: in Log, a day being edited is left on the calendar: click it again, or click another day. The ← button and the "New entry" and "Edit <date>" subtitle are gone, and unsaved changes are discarded without asking.
- 2026-11-06: a pass over every page: one primary per view, brass in place of Pico's blue, days-off rows readable at 4.5:1, Plan's figures as three cards with small drawings, the Calculator on one grid, Settings using the whole width.
- 2026-11-06: on a phone the tabs moved to a bar at the bottom of the screen, and Log got a dock with the result and Create entry. One brass line marks the active tab on every width and slides between tabs.
- 2026-11-06: the logo (or Y) opens the year dial, a full-screen dialog with no page head, because it is an instrument and not a page.
- 2026-11-06: in Log a day can be dragged on the day ribbon, and the time fields stay as the precise editor. A drag never saves: Create entry and Save changes are still the only writes.
- 2026-11-05: exports are `.head-btn` pills in the head with short names. The bottom "Export" blocks went away.
- 2026-11-05: hours keep trimmed totals and two-decimal deltas; money always has cents; the calculator uses Spanish decimals.
- 2026-11-05: tab counts ("65 days", "4 blocks") were removed; tabs are named, not counted.
- 2026-11-05: five hints were removed by name: "hover a day · click to open it in Log", "for the range shown", "Billed · 2026", the "still to bill over ... weeks" line and the calculator's "hourly, daily, net yearly" sentence.
- 2026-11-05: every primary button takes the look of "+ Add block".
- 2026-11-05: dates keep two forms on purpose, ISO for lookup and short for glancing (see Numbers and dates).
- 2026-11-05: Kronos is dark only: the light theme and its switch were removed.
- 2026-11-05: the "ahead overall" line under the title was removed; the Dashboard hero already says it.
- 2026-11-05: the screenshot baselines, the aria snapshots and the accessibility scan joined the pipeline, and `/ui-review` became the look before PROD.
- 2026-11-11: Day templates, Income sources and Accounts are put in order by hand with a dotted handle, and that order is the one of every list and picker that shows them. The handle has no hint line: only its tooltip, "Drag to reorder".
- 2026-11-12: each income source shows four boxes of accounts, and the "Paid into", "Paid from" and "Use" selects are gone. A box is filled from a list or emptied by its X; no hint line, only the labels.
- 2026-11-12: an account is also put in a box by dragging its name (mouse at once, finger after holding 300 ms). The name's tooltip, "Drag into a box above", is the only text.
- 2026-11-12: the payout cell is one line per account of the chain, and a payout is saved by its Confirm button, not as you type (the one exception to the autosave rule). Delete is a small button that offers Undo.
- 2026-11-12: a payout row's draft is kept in the browser until Confirm or its arrow; Confirm is an outline until something changes; each source line of a week shows its own "paid out" badge.
- 2026-11-14: a Confirm in Weeks drops the seal of Kronos where the button was; it becomes the "paid out" badge. When that Confirm gave a source its first account, the ribbon says "<Account> is now the first account of <Source>".
- 2026-11-17: between 901 and 1279px the block rows of Weeks › Freelance drop Start and End, and below 1024px Rate and Amount too, so the page never scrolls sideways and the column header keeps sticking. Miguel chose this over letting the table scroll, from a mockup of both.
- 2026-12-14: Plan and Settings say less. The Balance card keeps its figure and the selector and its sentence is a "?". The vacation and drafted cards are one "Drafted" card. The note for new drafts is a "+ Add note" opener. Settings hints are "?" chips, the Fun zone has one line per action, and the title no longer carries "· Employee".
- 2026-12-08: the list of a task is a ledger (a heading per day, a plate with a spine per block, the hours in brass) and its head is one line; `DESIGN.md` has the style for the other lists.
- 2026-12-08: on Tasks every line of the list shows its fields on a wide screen, the tape can be thrown, and an end of a block has a wider grip with its own cursor.
- 2026-12-07: Tasks is a tape written by hand, with no live clock anywhere; motion on that page is only a merge, a submit and a deleted task.
- 2026-12-26: on Freelance every row of Tax and Spent has an eye that leaves it out, to see what would be yours without it (Miguel).
- 2026-12-26: the RETA goes from Spent to Tax on Freelance, because it is paid to the state (Miguel).
- 2026-12-26: a `var(--name)` with no fallback must name something that exists (`test_ui_rules.py`): the toast had asked for a colour that was not there, so the page was read through it.
- 2026-12-25: Freelance is written again around four figures (in, tax, spent, yours), with an icon and a colour for each and the state drawn in the medallion. The strip "The year to Dec 31", the chart of the months, the source chips, the 130 cards and Settings > Projection are gone. Miguel chose it ("Caudal") from a mockup of three.
- 2026-12-14: on Freelance the Calculator shows three results and folds its assumptions and its breakdown into two openers, and "check with an adviser" is said once, at the foot.
- 2026-12-05: the Employee/Freelance pill is one choice for Weeks and Year, kept in the browser; a task can be deleted from its card with the time on it, and a span can be cut in two.

# Look at it

Tests that read the markup cannot see a label that sits off-centre in its button, a name that wraps onto two lines or a line of text that came back. Those were found by eye, after the tests were green. So every UI change is looked at before it is called done, and that is a rule of the workspace (`software/AGENTS.md`, "UI validation"), not a preference.

1. Shoot every screen you touched on a desktop and on a phone (`python bin/kctl.py shot "/#<tab>" --out .artifacts/x.png`, add `--viewport phone`) and open the images. Say what you saw. The desktop shot is 1280px wide. The phone shot is 390px wide, because kctl has those two sizes only, while the audit below measures at 375px. The tabs are `dashboard`, `plan`, `days`, `weeks`, `year`, `freelance` and `settings`.
2. Run `tests/e2e/test_ui_geometry.py`. It measures every tab at both widths: the text of a control sits in its middle, no label takes two lines, no text is clipped, the page does not scroll sideways. It has a positive control, a test that must report a deliberately broken button, so it cannot pass by measuring nothing.
3. A change adds the assertion for what it touched, and one bad style is planted to see the audit turn red.

Three more tools watch what the geometry audit cannot.

- Screenshot baselines (`tests/e2e/test_ui_snapshots.py`) compare eleven screens (the seven tabs at 1280px and four of them at 375px) pixel by pixel with an approved picture, drawn from the demo data on a frozen day. They notice what nobody wrote a rule for. The pictures are Linux pictures, because text renders differently on Windows, so they are made in the same image as the pipeline: `make snapshots` compares and `make snapshots-update` replaces them. When a change is meant to move a screen, update the baseline in the same commit and open the new picture before committing it. A red run leaves the expected picture, the new one and their diff in `.artifacts/snapshot_failures/`, and the pipeline keeps them as job artifacts.
- Aria snapshots (`tests/e2e/test_ui_aria.py`) pin the header and the head of every page by role and name. They run on any system with no picture to maintain, and an extra child fails, so a line that comes back under the title or a control added without a decision is caught here.
- The accessibility scan (`tests/e2e/test_ui_a11y.py`) runs axe on every tab at both widths. What it found on the day it was added is in `tests/e2e/a11y_known.json` and explained in `docs/a11y_report.md`. A new serious finding fails, and an entry that no longer happens fails too, so the list can only shrink.

Before pressing PROD on a phase that changes the UI, ask for `/ui-review`: a reviewer who has not seen the change looks at every page against this guide. It advises, it does not block.

A framework's defaults can undo your CSS silently: Pico styles `a[role=button]` with more weight than a plain class, which is how the new export pills ended up off-centre. When a control looks wrong, compare its computed style with what you wrote.

# Before you ship a UI change

Answer yes or no. Any "no" is a reason to stop.

1. Does the page start with the standard page head, with the controls in the fixed order?
2. Is there at most one primary button in view?
3. Does every colour, spacing and size come from a token and not from a raw value?
4. Do all numbers go through the shared helpers, with `.metric`?
5. Are button labels verb-first, in sentence case, and the same verb for the same action as elsewhere?
6. Did you choose tabs, segmented control or toggle by what the control does?
7. Does every list, table and chart have an empty state with at most one action?
8. Is anything important only in a tooltip, or behind more than one opener?
9. Does reduced motion still turn the animation off? (Kronos is dark only: there is no theme to check.)
10. Did you open the screenshots (1280px and 375px) next to the neighbouring page, does `test_ui_geometry.py` pass, and did `make snapshots` show only what you meant to change?
11. Did you update this guide or `DESIGN.md` if a pattern changed?

# How the guide is enforced

- `tests/e2e/test_ui_pagehead.py` walks every tab and asserts that it has one page head, that the title comes first, that the year selector is the last control, that the pill comes after the page's buttons and just before the year, that the pill keeps its height between Weeks and Year, and that the controls end at the right edge of the head.
- `tests/e2e/test_ui_geometry.py` measures the drawn boxes on every tab at 1280px and 375px: centred text, one line, no clipping, no sideways scroll, no theme switch and no line under the title.
- `tests/e2e/test_ui_snapshots.py`, `tests/e2e/test_ui_aria.py` and `tests/e2e/test_ui_a11y.py` are described in "Look at it".
- `tests/e2e/test_reorder.py` drags the handle with a mouse, a finger and the keyboard, and `tests/e2e/test_ui_geometry.py` measures it: size, centred dots, no sideways scroll, no name on more lines than before.
- `tests/e2e/test_chain_boxes.py` fills and empties the account boxes with a mouse, a finger and the keyboard, and `tests/e2e/test_ui_geometry.py` measures them: size, centred contents, no clipped text, no sideways scroll with the list shut or open.
- `tests/e2e/test_chain_drag.py` drags an account's name into a box with a mouse and with a finger, and `tests/e2e/test_payout_chain_cell.py` types, clears, confirms and deletes in the payout cell.
- `tests/e2e/test_v56_notes.py` reads every tooltip and help chip of every tab (`test_no_tooltip_or_help_is_a_paragraph`) and fails on a line over 90 characters.
- `tests/e2e/test_ui_consistency.py` asserts the export names in the head, the removed hints and that the primary buttons share one look.
- `tests/unit/test_ui_rules.py` reads the templates and fails on a bottom "Export" block, the old export names, a second primary-button class, a ghost button, money without cents outside a chart, a hand-made number format, an h3 as page-level title and any hint from the removed list.
- To see the app's buttons, tabs and heads side by side, run `python bin/kctl.py up --seed`, then `python bin/kctl.py shot "/#<tab>"` for each tab, and compare them. Do it by hand before each UI phase. The screenshot baselines already run in the pipeline (`test_ui_snapshots.py`, in the `e2e` job, on Linux, and a red run keeps its pictures as job artifacts), but they compare each screen with its own approved picture, so they do not see two pages that disagree with each other.

# Sources

- Nielsen Norman Group: ten usability heuristics, consistency and standards, Jakob's law, tabs, toggle switches, tooltips, progressive disclosure, empty states and icon usability (nngroup.com).
- Primer (GitHub): PageHeader and Button components (primer.style).
- GOV.UK Design System: button and table components, and the A-to-Z style guide (design-system.service.gov.uk).
- Atlassian design system: empty states and language (atlassian.design).
- MDN: `font-variant-numeric` and `Intl.NumberFormat`.
