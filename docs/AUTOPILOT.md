# Autopilot and the master sheet

The autopilot finds businesses and starts their campaigns by itself. The master sheet in Google
Drive shows every campaign and everything that happened. Code: `app/outreach/autopilot.py`,
`app/outreach/activity.py`, `app/outreach/master.py`.

## 1. What the autopilot does

```mermaid
flowchart LR
    look["every minute: fewer than 10 businesses<br/>waiting for a first email?"] -->|yes| search["search the next place<br/>(whole area, no website, has an email)"]
    search --> done["search finished"]
    done --> campaign["campaign “Roofer · Katy, TX”<br/>a website for each business"]
    campaign --> start["started: the emails go out<br/>in the send window, under the daily limit"]
    look -->|no| look
```

It works through **a list of places** for **one business type** (Roofer). It starts with Houston's
suburbs, then Dallas–Fort Worth, San Antonio and Austin; you can edit the list. Each search looks
at the whole area for businesses **without a website that have an email**, like the search form
with *Whole area*, *No website* and *Has an email*. When the search finishes, the autopilot makes
the campaign with the business type's emails and starts it. Businesses that were emailed before,
or are in another campaign, are left out as usual ([OUTREACH.md](OUTREACH.md)). Each business gets
its website ([SITES.md](SITES.md)), and its first email waits until the website is online.

It searches only when the running campaigns are about to run out of businesses to email, so
websites aren't built weeks before anyone is emailed and Google Maps isn't searched more than
needed.

**Taking turns.** It can look for more than one business type: tick them under *Takes turns with*
(`also`). The searches then alternate – Roofer in the next roofer place, Plumber in the next plumber
place, Roofer … – each type working through the **same list of places** with its **own next place**
(a type added later starts at the top of the list), and each place's campaign gets that type's emails
and website. A type with no place left is skipped; when none has a place left the autopilot stops.
The searches-a-day limit and *waiting for a first email* count all types together. A failed or lost
search is searched again for its own type.

| Setting | Default | Meaning |
| --- | --- | --- |
| business type | Roofer | what it looks for, and the emails its campaigns use |
| `also` | none | business types taking turns with it, each with its own `next_place` |
| places | 20 Texas places | searched in this order; *next* is the next one; up to 10,000. At the end of the list a business type starts again from the top (new businesses open, others drop their website) – at most once every 30 days (`rounds`) |
| `min_waiting` | 10 | search when fewer businesses than this wait for their first email (two days at 5 a day); up to 5,000 |
| `searches_per_day` | 10 | at most this many searches a day (this computer's day – India), one at a time; up to 40 |
| `limit` | 60 | businesses wanted per search |

With a cloud server (`ROLE=sender`, [CLOUD.md](CLOUD.md)) the autopilot runs there, and its searches
wait until the search computer (the laptop) takes them: while it's closed, nothing new is searched, and
campaigns keep sending. A search whose laptop goes quiet for 20 minutes (asleep, offline) ends as
*interrupted* and counts as a failed search: the place is searched again.

### When it holds back

- a search is running;
- the mailbox settings have a problem, or a campaign was paused because of the mailbox;
- enough businesses are waiting, or today's searches are used up.

The panel shows which one applies.

### When it stops itself

The autopilot switches itself off, says why, and writes it in the activity log when:

- **2 of the last 20 businesses emailed bounced.** It also pauses the running campaigns, because
  bounces hurt the mailbox's reputation. Check the addresses and the mailbox, then switch it on
  again; bounces from before that don't count. The campaigns it paused stay paused until you start
  them, and it won't search for more while they are.
- **Google blocked a search** (its *unusual traffic* check). Wait a day, then switch it on again.
- **3 searches in a row listed no businesses at all** (since it was switched on). A real place lists
  hundreds of roofers even when none is new (Amarillo: 203), so this is Google quietly limiting the laptop
  without showing its captcha. Nothing is paused; those places are first in line again. Wait a day, then
  switch it on again. Its alert is *Searches empty*.

A search whose **web check was refused** – DuckDuckGo and Bing, which look for websites Google Maps doesn't
list, refused or couldn't be reached – is a *Web check refused* alert. Nothing stops for it, but the
businesses after that were checked only by their email domain and social page, so a few may have a
website after all.
- the list of places is empty, or its business type was deleted.

When every business type has searched the whole list and began it less than 30 days ago, it waits ("every
place on the list was searched in the last 30 days") instead of stopping, and goes on by itself.

A search that didn't finish (the panel was closed during it) is searched again. So is one that failed with an error (say the browser didn't survive the laptop sleeping, or its internet connection dropped so Google Maps never loaded), until it has failed three times in a row: then the next place is searched. A search you cancelled isn't searched again. Each try counts toward the searches a day.

A place searched again waits in `again` and goes first on its business type's next turn; the list itself neither moves on nor goes back, so the places after it aren't searched twice. To search older places again (say ones that failed before 1.30.1 and were taken as empty), send `PATCH /api/autopilot` with `{"search_again": [{"place": "Plano, TX", "business_type_id": "bt_..."}]}`.

### Every day, on its own

The autopilot, the emails and the follow-ups run inside the panel, so they only happen while the
panel runs on this computer:

- `start.bat --autostart` starts the panel when you sign in to Windows, with **no window** and without
  opening the browser (`--no-autostart` undoes it). Since 1.24.1 it runs through `start-hidden.vbs`: a
  minimised window got closed by mistake, which stopped the panel. Its log is `data/logs/panel.log`; to stop
  it, use *⏻ Stop* in the panel.
- `start.bat --weekday-start` adds a Windows Task Scheduler task that starts the panel at 18:00
  (the computer's time) Monday to Friday unless it is already running, or as soon as the computer is
  awake after that. A closed window then costs at most a few hours, not a day of emails
  (`--no-weekday-start` removes it). In India 18:00 is half an hour before the send window opens.
- How the panel stopped is in `data/logs/panel.log`: *the window was closed*, *exited normally* (Stop
  button or Ctrl+C) or *unexpectedly with exit code …*, after the panel's own log lines.
- While the panel runs, Windows doesn't go to sleep (`KEEP_AWAKE`, on by default); the screen still
  turns off. Closing a laptop's lid can still put it to sleep, depending on its power settings.
- Missed while the computer was off? The emails go out once the panel runs again, in the send
  window.

## 2. The activity log

Every event is a line in `data/activity.jsonl`:

- searches started, finished or blocked;
- campaigns made, started, paused or finished;
- every email sent or refused;
- every reply, automatic reply, bounce and unsubscribe;
- the autopilot switched on or off, or stopping itself.

The Outreach tab shows the newest, and `GET /api/activity` returns them.

## 3. The master sheet

**Leads Pilot - Master sheet** is a Google Sheet in `DRIVE_FOLDER` (`app/drive/sheets.py`). It is
updated within about 5 minutes of a change while Drive is connected and `DRIVE_AUTO_UPLOAD` is on – by
the cloud server when there is one, never by the laptop searching for it ([CLOUD.md](CLOUD.md)). The
Campaigns and Activity tabs can also be downloaded as CSV from the Outreach tab.

| Tab | What's in it |
| --- | --- |
| **Status** (first) | how things stand, a row each: *Updated* (when it was written – an old time means the panel isn't running), *Sending* (the next email, today's count), *Today* and *Yesterday* (emails sent, replies, websites opened, bounces, unsubscribes), *Campaigns*, *Calls* (how many to phone, call-backs due, interested, and the best time to call in your time), *Autopilot*, *Laptop* (its last check-in, on the cloud server), *Google Drive*, *Backup* (the last daily backup), *Problems (last day)*. A row that needs a look starts with ⚠ and is red. The same as the daily summary email ([OUTREACH.md §8](OUTREACH.md#8-emails-to-you-about-the-panel-appoutreachalertspy)) |
| **Calls** (second) | the businesses to phone, in order – a row per business that was emailed and has a phone number (one per number; not those that unsubscribed): #, Business, Phone, Town, Website (its preview), Last email, Opened website, Emails, **Outcome**, **Call back on**, **Notes**, Campaign, Lead. The three orange columns are yours – see below. Numbered first: call-backs that are due, then businesses not called yet (those that opened their website, tapped or replied first, then the newest), then *No answer* / *Left voicemail*. Call-backs for later and finished calls come last, unnumbered. Rows are green for Interested / Signed up, yellow for Call back, blue for no answer, grey for Not interested / Wrong number |
| **Campaigns** | an **All campaigns** row, then a row per campaign: Status, Created, Started, Businesses, Emailed, Waiting, In sequence, Replied, No reply, Bounced, Unsubscribed, Bad address, Skipped, Left out, Opened website, Tapped, Emails sent, Last email, and a link to its results file. Rows are green while running, yellow when paused, blue when finished |
| **Activity** | the activity log, newest first: When, What, Campaign, Business, Email, Detail. Replies are green, emails sent blue, bounces / refusals / pauses / stops red, campaigns made or started yellow, searches lilac, website visits, taps and call outcomes teal, test copies grey |

The panel makes it once and formats it once: a purple header row that stays at the top, filter
buttons, column widths and the colour rules. After that it only writes the values. Don't type into
it, because every update replaces the values; use a copy, or the filters, to work with it – except the
Calls tab's **Outcome** (a dropdown: No answer, Left voicemail, Call back, Interested, Not interested, Wrong
number, Signed up), **Call back on** (a date – double-click for a calendar) and **Notes**. The panel reads those
back within a minute, before every write, and keeps them with the business (`app/outreach/calls.py`). A new
outcome goes in the Activity tab (*Call*); **Interested**, **Not interested** and **Signed up** stop that
business's automatic emails. Calls are made by you: US law treats AI and recorded voices on sales calls to
mobile phones as robocalls, which need written consent first.
`data/master_sheet.json` remembers which sheet it is. Delete the sheet in Drive and a new one is
made.

It needs the **Google Sheets API** switched on in the Google Cloud project of `GOOGLE_CLIENT_ID`
(*APIs & Services › Library › Google Sheets API › Enable*). Until it is on, the master sheet is saved
as CSV files, `Leads Pilot - status.csv`, `Leads Pilot - calls.csv`, `Leads Pilot - campaigns.csv` and `Leads Pilot - activity.csv`, and the Outreach
tab says so. The panel tries the Sheets API again every 10 minutes and switches over by itself.

Each campaign's own results file, with one row per business, stays in `<business type>/Outreach/`
([DRIVE.md](DRIVE.md)). Times are the computer's.

## 4. API

`GET /api/autopilot`, `PATCH /api/autopilot`, `GET /api/activity`,
`GET /api/master/status.csv`, `GET /api/master/campaigns.csv`, `GET /api/master/activity.csv`
([API.md](API.md#autopilot)).

### A list that never runs out

`deploy/build_places.py` builds the list from GeoNames' towns of 5,000+ people
(`cities5000.zip` from download.geonames.org, CC BY 4.0 – data by GeoNames, geonames.org): towns of
10,000+ people (not parts of towns), each state or province giving its largest town not yet listed in
turn, so the list moves around the country. `--skip` leaves out what is on the list already. Since
19 Nov 2026 the live list has every US town of 10,000+ (about 4,300 places) after the hand-picked ones;
at the end it starts again from the top (above).
