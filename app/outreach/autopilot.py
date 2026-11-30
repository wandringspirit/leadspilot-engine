"""Autopilot: finds businesses and starts their campaigns by itself (docs/AUTOPILOT.md).

It works through a list of places for one business type - or for several taking turns (``also``: Roofer,
Plumber, Roofer …), each through the same places with its own *next place*. Every ``TICK_S`` it looks whether the
running campaigns are about to run out of businesses to email - fewer than ``min_waiting`` waiting
for their first email - and if so searches the next place on the list: the whole area, businesses
without a website that have an email. When the search finishes it makes the campaign
("Roofer · Katy, TX", the business type's emails, a website for each business) and starts it.

It holds back:

* at most ``searches_per_day`` searches a day (this computer's day - India), one at a time;
* while a campaign was paused because of the mailbox (a refused login …) or the mailbox settings
  have a problem;
* and it stops itself - pausing the running campaigns too - when ``BOUNCE_LIMIT`` of the last
  ``BOUNCE_WINDOW`` businesses emailed since it was switched on bounced, or Google blocked a
  search. Switching it on again starts the bounce count afresh.
* It also stops - without pausing anything - when ``EMPTY_LIMIT`` searches in a row since it was switched on
  listed no businesses at all: a real place lists hundreds, so that is Google quietly limiting the search
  computer (no captcha). Those places are searched again first.

A search whose web check (DuckDuckGo / Bing, for websites Google Maps doesn't list) was refused is a
*Web check refused* entry: its businesses were checked only by their email domain and social page.

Its settings and runs are ``data/autopilot.json``; what it did goes into the activity log.
"""
from __future__ import annotations

import asyncio
import logging
import re
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from pydantic import BaseModel, Field

from app.config import Settings
from app.filters import ContactFilter, SearchFilters, WebsiteFilter
from app.jobs import ACTIVE_STATES, JobManager
from app.models import Job, JobStatus, build_query
from app.outreach.activity import ActivityLog
from app.outreach.manager import OutreachError, OutreachManager
from app.outreach.models import CampaignCreate, CampaignStatus, LeadStatus

log = logging.getLogger(__name__)

TICK_S = 60
BOUNCE_WINDOW = 20
BOUNCE_LIMIT = 2
#: searches in a row that list no businesses at all before it stops (Google quietly limiting the search)
EMPTY_LIMIT = 3
#: the web-check part of a job's notice (app/jobs.py PlaceFilter.notice), from a search computer before 1.26
_WEB_NOTICE = re.compile(r"Web search (?:did not work|stopped after \d+ search(?:es)?) \(([^)]*)\)")
RUNS_KEPT = 200
#: a search that ended this way is searched again (e.g. the browser didn't survive the laptop sleeping) - until
#: FAILS_BEFORE_SKIP of that place's searches in a row failed: then the next place. A cancelled search was
#: stopped on purpose.
RETRIED = {JobStatus.FAILED, JobStatus.INTERRUPTED}
FAILS_BEFORE_SKIP = 3
#: ROLE=sender: a search whose search computer hasn't reported for this long is given up (and searched again)
REMOTE_SILENCE_S = 20 * 60
#: at the end of the list a business type starts again from the top - new businesses open, others drop their
#: website - but not sooner than this after its last round began (a short list isn't searched over and over)
ROUND_MIN_DAYS = 30
#: the most places the list can hold
MAX_PLACES = 10000

#: Texas first: Houston's suburbs, Dallas–Fort Worth, San Antonio, Austin
DEFAULT_PLACES = [
    "Katy, TX", "Sugar Land, TX", "Pearland, TX", "The Woodlands, TX", "Spring, TX", "Cypress, TX",
    "League City, TX", "Pasadena, TX",
    "Dallas, TX", "Fort Worth, TX", "Arlington, TX", "Plano, TX", "Frisco, TX", "McKinney, TX", "Denton, TX",
    "San Antonio, TX", "New Braunfels, TX", "Austin, TX", "Round Rock, TX", "Georgetown, TX",
]


def search_filters() -> SearchFilters:
    """No website (a Facebook page doesn't count, nor one only found on the web), has an email."""
    return SearchFilters(website=WebsiteFilter.WITHOUT, contact=ContactFilter.EMAIL, profiles_as_no_website=True,
                         search_web=True)


class AutopilotRun(BaseModel):
    place: str
    job_id: str = ""
    started_at: datetime
    finished_at: datetime | None = None
    found: int = 0                       # businesses the search found
    campaign_id: str = ""
    emailing: int = 0                    # of them, in the campaign
    note: str = ""
    failed: bool = False                 # ended with an error (RETRIED): searched again once
    empty: bool = False                  # Google Maps listed no businesses at all
    business_type_id: str = ""           # whose search ('' = before 1.27.3: the main business type's)


class AutopilotAgain(BaseModel):
    """A place searched again before the list goes on (its search failed or listed nothing)."""
    place: str = Field(min_length=1, max_length=120)
    business_type_id: str = Field(min_length=1, max_length=40)


class AutopilotTurn(BaseModel):
    """Another business type taking turns with the main one, through the same places."""
    business_type_id: str
    next_place: int = 0                  # its own index into places


class AutopilotState(BaseModel):
    enabled: bool = False
    business_type_id: str = ""
    places: list[str] = Field(default_factory=lambda: list(DEFAULT_PLACES))
    next_place: int = 0                  # index into places (the main business type's)
    also: list[AutopilotTurn] = Field(default_factory=list)   # business types taking turns with the main one
    turn: int = 0                        # whose search is next: 0 = business_type_id, 1 = also[0] …
    rounds: dict[str, datetime] = Field(default_factory=dict)   # business type -> when it last started the list
                                                                # again from the top
    again: list[AutopilotAgain] = Field(default_factory=list)   # searched before the next place, on its type's turn
    min_waiting: int = 10
    searches_per_day: int = 10
    limit: int = 60                      # businesses wanted per search
    stopped: str = ""                    # why it stopped itself ('' = it didn't)
    on_since: datetime | None = None     # bounces before this don't count
    runs: list[AutopilotRun] = Field(default_factory=list)


class AutopilotUpdate(BaseModel):
    enabled: bool | None = None
    business_type_id: str | None = Field(None, max_length=40)
    also_type_ids: list[str] | None = Field(None, max_length=20,
                                            description="Business types taking turns with the main one")
    places: list[str] | None = Field(None, max_length=MAX_PLACES,
                                     description="Searched in this order, e.g. 'Katy, TX'")
    next_place: int | None = Field(None, ge=0, description="Index of the next place to search")
    search_again: list[AutopilotAgain] | None = Field(None, max_length=50,
                                                      description="Places searched again before the next place, "
                                                                  "each on its business type's turn")
    min_waiting: int | None = Field(None, ge=1, le=5000)
    searches_per_day: int | None = Field(None, ge=1, le=40)
    limit: int | None = Field(None, ge=1, le=500)


class Autopilot:
    def __init__(self, cfg: Settings, jobs: JobManager, outreach: OutreachManager, activity: ActivityLog, *,
                 clock: Callable[[], datetime] | None = None) -> None:
        self.cfg = cfg
        self.jobs = jobs
        self.outreach = outreach
        self.activity = activity
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.state = self._load()
        self.waiting_for = ""            # why it isn't searching right now (for the panel)
        self._task: asyncio.Task | None = None
        self._busy = asyncio.Lock()

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------
    @property
    def _file(self) -> Path:
        return self.cfg.DATA_DIR / "autopilot.json"

    def _load(self) -> AutopilotState:
        if self._file.is_file():
            try:
                return AutopilotState.model_validate_json(self._file.read_text(encoding="utf-8"))
            except Exception as exc:  # noqa: BLE001
                log.warning("unreadable %s (%s) - the autopilot starts switched off", self._file, exc)
        state = AutopilotState()
        roofer = next((t for t in self.outreach.business_types.values() if t.name.lower() == "roofer"), None)
        state.business_type_id = roofer.id if roofer else ""
        return state

    def _save(self) -> None:
        self.state.runs = self.state.runs[-RUNS_KEPT:]
        self._file.parent.mkdir(parents=True, exist_ok=True)
        partial = self._file.with_suffix(".json.part")
        partial.write_text(self.state.model_dump_json(indent=1), encoding="utf-8")
        partial.replace(self._file)

    def update(self, req: AutopilotUpdate) -> dict:
        state = self.state
        # each business type's next place goes with it (e.g. the main one and one taking turns swap)
        progress = {**{t.business_type_id: t.next_place for t in state.also},
                    state.business_type_id: state.next_place}
        if req.business_type_id is not None:
            if req.business_type_id not in self.outreach.business_types:
                raise OutreachError("business type not found", 404)
            if req.business_type_id != state.business_type_id and req.business_type_id in progress:
                state.next_place = progress[req.business_type_id]
            state.business_type_id = req.business_type_id
        if req.also_type_ids is not None:
            unknown = [t for t in req.also_type_ids if t not in self.outreach.business_types]
            if unknown:
                raise OutreachError("business type not found", 404)
            state.also = [AutopilotTurn(business_type_id=t, next_place=progress.get(t, 0))
                          for t in dict.fromkeys(req.also_type_ids)]
        state.also = [t for t in state.also if t.business_type_id != state.business_type_id]
        if req.places is not None:
            places = [" ".join(p.split()) for p in req.places if p.strip()]
            if places != state.places:               # the next place stays next where it is still listed
                def kept_next(index: int) -> int:
                    upcoming = state.places[index] if index < len(state.places) else ""
                    return places.index(upcoming) if upcoming in places else index
                state.next_place = kept_next(state.next_place)
                for turn in state.also:
                    turn.next_place = kept_next(turn.next_place)
                state.places = places
        for again in req.search_again or []:
            if again.business_type_id not in self.outreach.business_types:
                raise OutreachError("business type not found", 404)
            self._search_again(" ".join(again.place.split()), again.business_type_id)
        for field in ("next_place", "min_waiting", "searches_per_day", "limit"):
            value = getattr(req, field)
            if value is not None:
                setattr(state, field, value)
        state.next_place = min(state.next_place, len(state.places))
        for turn in state.also:
            turn.next_place = min(turn.next_place, len(state.places))
        # a stopped autopilot is still ``enabled``, so switching it on has to count as a change
        if req.enabled is not None and (req.enabled != state.enabled or (req.enabled and state.stopped)):
            state.enabled = req.enabled
            if req.enabled:
                if not state.business_type_id:
                    state.enabled = False
                    raise OutreachError("pick the business type the autopilot looks for")
                state.stopped, state.on_since = "", self.clock()
            self.activity.add("Autopilot on" if state.enabled else "Autopilot off", "by you")
            log.info("Autopilot switched %s", "on" if state.enabled else "off")
        self._save()
        return self.status()

    # ------------------------------------------------------------------
    # What the panel shows
    # ------------------------------------------------------------------
    def status(self) -> dict:
        state = self.state
        business_type = self.outreach.business_types.get(state.business_type_id)
        running = self._running_run()
        name = self._name
        up = self._up_next()
        return {
            **state.model_dump(mode="json", exclude={"runs"}),
            "business_type_name": business_type.name if business_type else "",
            "next": state.places[state.next_place] if state.next_place < len(state.places) else "",
            # every business type it looks for, the main one first, with its own next place
            "turns": [{"business_type_id": type_id, "name": name(type_id), "next_place": self._next_of(type_id),
                       "next": state.places[i] if (i := self._next_of(type_id)) < len(state.places) else ""}
                      for type_id in self._order()],
            "up_next": {"business_type_name": name(up[0]), "place": up[1]} if up else None,
            "waiting": self.waiting(),
            "searches_today": self.searches_today(self.clock()),
            "searching": running.place if running else "",
            "searching_for": name(self._type_of(running)) if running else "",
            "searching_job_id": running.job_id if running else "",
            "holding": self.waiting_for,
            "runs": [{**run.model_dump(mode="json"), "business_type_name": name(self._type_of(run))}
                     for run in reversed(state.runs[-30:])],
        }

    # ------------------------------------------------------------------
    # Taking turns: each business type has its own next place in the same list
    # ------------------------------------------------------------------
    def _order(self) -> list[str]:
        """The business types it looks for, the main one first; a deleted one is skipped."""
        state = self.state
        return [state.business_type_id] + [t.business_type_id for t in state.also
                                           if t.business_type_id in self.outreach.business_types
                                           and t.business_type_id != state.business_type_id]

    def _type_of(self, run: AutopilotRun) -> str:
        return run.business_type_id or self.state.business_type_id

    def _name(self, type_id: str) -> str:
        business_type = self.outreach.business_types.get(type_id)
        return business_type.name if business_type else ""

    def _next_of(self, type_id: str) -> int:
        state = self.state
        if type_id == state.business_type_id:
            return state.next_place
        turn = next((t for t in state.also if t.business_type_id == type_id), None)
        return turn.next_place if turn else len(state.places)

    def _set_next(self, type_id: str, index: int) -> None:
        state = self.state
        if type_id == state.business_type_id:
            state.next_place = index
        for turn in state.also:
            if turn.business_type_id == type_id and type_id != state.business_type_id:
                turn.next_place = index

    def _up_next(self) -> tuple[str, str, int | None] | None:
        """Whose search is next and where: from ``turn`` on, the first business type with a place to search
        again or a place left - or at the end of the list, one that may start it again from the top
        (``ROUND_MIN_DAYS``). The index is None for a place searched again (the list doesn't move on)."""
        order, places = self._order(), self.state.places
        for k in range(len(order)):
            type_id = order[(self.state.turn + k) % len(order)]
            again = next((a for a in self.state.again if a.business_type_id == type_id), None)
            if again is not None:
                return type_id, again.place, None
            if (index := self._next_of(type_id)) < len(places):
                return type_id, places[index], index
            if self._may_start_again(type_id):
                return type_id, places[0], 0
        return None

    def _may_start_again(self, type_id: str) -> bool:
        if not self.state.places:
            return False
        began = self.state.rounds.get(type_id)
        return began is None or (self.clock() - began).days >= ROUND_MIN_DAYS

    def _first_in_line(self, run: AutopilotRun) -> None:
        """The run's place is searched again on its business type's next turn - without going back in the list,
        which would search every place after it again too."""
        self._search_again(run.place, self._type_of(run))

    def _search_again(self, place: str, type_id: str) -> None:
        if not any(a.place == place and a.business_type_id == type_id for a in self.state.again):
            self.state.again.append(AutopilotAgain(place=place, business_type_id=type_id))

    def waiting(self) -> int:
        """Businesses of running campaigns still waiting for their first email."""
        return sum(lead.status == LeadStatus.QUEUED for c in self.outreach.campaigns.values()
                   if c.status == CampaignStatus.RUNNING for lead in c.leads)

    def searches_today(self, now: datetime) -> int:
        """Searches started on this computer's day (yours - India on the cloud server and the laptop)."""
        today = now.astimezone().date()
        return sum(run.started_at.astimezone().date() == today for run in self.state.runs)

    def _running_run(self) -> AutopilotRun | None:
        for run in reversed(self.state.runs):
            if run.finished_at is None:
                job = self.jobs.get(run.job_id)
                if job is not None and job.status in ACTIVE_STATES:
                    return run
        return None

    # ------------------------------------------------------------------
    # The loop
    # ------------------------------------------------------------------
    def start_loop(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop(), name="autopilot")

    async def stop_loop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _loop(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:  # noqa: BLE001 - the loop must survive anything
                log.exception("Autopilot: unexpected error")
            await asyncio.sleep(TICK_S)

    async def tick(self) -> None:
        async with self._busy:
            self.waiting_for = await self._tick(self.clock())

    async def _tick(self, now: datetime) -> str:
        """One look; returns why it didn't search ('' when it did)."""
        state = self.state
        if self.cfg.ROLE == "sender" and self.jobs.expire_remote(now, REMOTE_SILENCE_S):
            # the search computer slept or lost its connection: job_finished puts the place first in line
            # again - only then may the next search start
            return "the search computer stopped reporting"
        self._close_lost_runs(now)
        if not state.enabled:
            return "switched off"
        if state.stopped:
            return state.stopped
        bounced = self._recent_bounces()
        if bounced >= BOUNCE_LIMIT:
            self._stop(f"{bounced} of the last {BOUNCE_WINDOW} businesses emailed bounced - check the addresses "
                       "and the mailbox, then switch the autopilot on again", pause_campaigns=True)
            return state.stopped
        if self._running_run():
            return "a search is running"
        problems = self.outreach.problems()
        if problems:
            return "the mailbox settings: " + " · ".join(problems)
        paused = [c for c in self.outreach.campaigns.values() if c.status == CampaignStatus.PAUSED and c.error]
        if paused:
            return f"campaign “{paused[0].name}” was paused: {paused[0].error}"
        waiting = self.waiting()
        if waiting >= state.min_waiting:
            return f"{waiting} businesses are waiting for their first email"
        if self.searches_today(now) >= state.searches_per_day:
            return f"{state.searches_per_day} search(es) today already"
        if self.outreach.business_types.get(state.business_type_id) is None:
            self._stop("its business type was deleted - pick one")
            return state.stopped
        up = self._up_next()
        if up is None:
            if not state.places:
                self._stop("the list of places is empty - add places")
                return state.stopped
            return (f"every place on the list was searched in the last {ROUND_MIN_DAYS} days - add more places "
                    "(it starts the list again from the top after that)")
        type_id, place, index = up
        if index is None:                                     # a place searched again: the list stays where it is
            state.again = [a for a in state.again if not (a.place == place and a.business_type_id == type_id)]
        elif self._next_of(type_id) >= len(state.places):     # the end of the list: from the top again
            state.rounds[type_id] = now
            self.activity.add("Places list from the top", f"{self._name(type_id)}: every place on the list has been "
                                                          "searched - starting again with the first")
            log.info("Autopilot: %s starts the list of places again from the top", self._name(type_id))
        order = self._order()
        state.turn = (order.index(type_id) + 1) % len(order)       # the next business type's turn
        if index is not None:
            self._set_next(type_id, index + 1)
        business_type = self.outreach.business_types[type_id]
        job = self.jobs.create_scrape(build_query(business_type.search or business_type.name, place), state.limit,
                                      business=business_type.search or business_type.name, place=place,
                                      whole_area=True, filters=search_filters(), business_type_id=business_type.id)
        state.runs.append(AutopilotRun(place=place, job_id=job.id, started_at=now, business_type_id=type_id))
        self._save()
        self.activity.add("Search started", f"{job.query} (whole area, no website, has an email)")
        log.info("Autopilot: searching %r (%d businesses waiting)", job.query, waiting)
        return ""

    def _close_lost_runs(self, now: datetime) -> None:
        """A search that stopped without telling us (the panel restarted mid-search): search it again."""
        changed = False
        for run in self.state.runs:
            if run.finished_at is not None:
                continue
            job = self.jobs.get(run.job_id)
            if job is not None and job.status in ACTIVE_STATES:
                continue
            if job is not None and job.finished_at is not None and (job.status != JobStatus.INTERRUPTED
                                                                     or job.remote):
                continue                                 # finished; job_finished is on its way
            run.finished_at, run.note = now, "the search didn't finish (the panel stopped?) - it is searched again"
            self._first_in_line(run)
            changed = True
        if changed:
            self._save()

    def _requeue(self, run: AutopilotRun) -> bool:
        """Put a failed search's place first in line again - unless FAILS_BEFORE_SKIP in a row have failed."""
        run.failed = True
        fails = 0
        for earlier in reversed([r for r in self.state.runs
                                 if r.place == run.place and self._type_of(r) == self._type_of(run)]):
            if not earlier.failed:
                break
            fails += 1
        if fails >= FAILS_BEFORE_SKIP or run.place not in self.state.places:
            return False
        self._first_in_line(run)
        return True

    def _empty_in_a_row(self) -> int:
        """Finished searches since it was switched on that listed nothing, counted back from the last one."""
        since, count = self.state.on_since, 0
        for run in reversed(self.state.runs):
            if run.finished_at is None or run.failed or (since is not None and run.started_at < since):
                continue
            if not run.empty:
                break
            count += 1
        return count

    def _searched_again(self, count: int) -> None:
        """The last ``count`` empty searches' places come first in line again (for their business type)."""
        for run in [r for r in self.state.runs if r.empty][-count:]:
            self._first_in_line(run)

    def _web_check(self, job: Job) -> None:
        """A *Web check refused* entry (a problem email) when the search's web searches were refused."""
        why = job.stats.get("web_search_off", "")
        if not why and (m := _WEB_NOTICE.search(job.notice or "")):
            why = m.group(1)
        if why:
            self.activity.add("Web check refused",
                              f"{job.query}: {why} after {job.stats.get('web_searches', 0)} web search(es) - the "
                              "businesses after that were checked only by their email domain and social page")

    def _recent_bounces(self) -> int:
        since = self.state.on_since
        emailed = [lead for c in self.outreach.campaigns.values() for lead in c.leads
                   if lead.sent and (since is None or lead.sent[0].sent_at >= since)]
        emailed.sort(key=lambda lead: lead.sent[0].sent_at, reverse=True)
        return sum(lead.status == LeadStatus.BOUNCED for lead in emailed[:BOUNCE_WINDOW])

    def _stop(self, reason: str, *, pause_campaigns: bool = False) -> None:
        self.state.stopped = reason
        self._save()
        paused = self.outreach.pause_running(f"Paused by the autopilot: {reason}") if pause_campaigns else 0
        self.activity.add("Autopilot stopped", reason + (f" ({paused} campaign(s) paused)" if paused else ""))
        log.warning("Autopilot stopped: %s", reason)

    # ------------------------------------------------------------------
    # A search finished
    # ------------------------------------------------------------------
    async def job_finished(self, job: Job) -> None:
        """Called for every finished job (main.py); acts on the autopilot's own."""
        run = next((r for r in self.state.runs if r.job_id == job.id and r.finished_at is None), None)
        if run is None:
            return
        async with self._busy:
            await self._finished(run, job)

    async def _finished(self, run: AutopilotRun, job: Job) -> None:
        run.finished_at, run.found = self.clock(), len(job.rows)
        if job.status == JobStatus.BLOCKED:
            run.note = "Google blocked the search"
            self._save()
            self.activity.add("Search blocked", f"{job.query}: {job.error or 'Google showed its captcha'}")
            self._stop("Google blocked a search (its “unusual traffic” check) - wait a day, then switch it on again")
            return
        if job.status != JobStatus.COMPLETED:
            run.note = f"the search {job.status.value}" + (f": {job.error}" if job.error else "")
            if job.status in RETRIED and self._requeue(run):
                run.note += " - it is searched again"
            self._save()
            self.activity.add("Search stopped", f"{job.query}: {run.note}")
            return
        self.activity.add("Search finished", f"{job.query}: {len(job.rows)} business(es) without a website found")
        self._web_check(job)
        if job.stats.get("links_found", -1) == 0:        # no stats (an older search computer): not counted
            run.empty, run.note = True, "Google Maps listed no businesses at all"
            empties = self._empty_in_a_row()
            if empties >= EMPTY_LIMIT:
                self._searched_again(empties)
                self.activity.add("Searches empty", f"{empties} searches in a row listed no businesses at all "
                                                    f"(the last: {job.query})")
                self._stop(f"{empties} searches in a row listed no businesses at all - Google is probably limiting "
                           "the laptop: wait a day, then switch it on again (those places are searched first)")
            self._save()
            return
        if not job.rows:
            run.note = "nothing found"
            self._save()
            return
        business_type = self.outreach.business_types.get(job.business_type_id)
        try:
            campaign = await self.outreach.create(
                CampaignCreate(job_ids=[job.id], business_type_id=job.business_type_id,
                               name=f"{business_type.name if business_type else 'Businesses'} · {run.place}"), [job])
        except OutreachError as exc:
            run.note = f"no campaign: {exc}"
            self._save()
            self.activity.add("Campaign not made", f"{job.query}: {exc}")
            return
        run.campaign_id = campaign.id
        run.emailing = sum(lead.status == LeadStatus.QUEUED for lead in campaign.leads)
        if not run.emailing:
            run.note = "every business was left out (emailed before, no address of its own …)"
            self._save()
            return
        try:
            await self.outreach.start(campaign)
            run.note = "started"
        except OutreachError as exc:
            run.note = f"not started: {exc}"
            self.activity.add("Campaign not started", str(exc), campaign=campaign.name)
        self._save()
