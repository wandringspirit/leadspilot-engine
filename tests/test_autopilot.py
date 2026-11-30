"""The autopilot (searches the next place and starts its campaign), the activity log and the master sheet
(app/outreach/autopilot.py, activity.py, master.py, docs/AUTOPILOT.md). A fake job manager: no real search runs."""
from __future__ import annotations

import csv
import io
import random
from datetime import timedelta

import pytest

from app.models import Job, JobStatus
from app.outreach.activity import ActivityLog
from app.outreach.autopilot import BOUNCE_LIMIT, Autopilot, AutopilotUpdate
from app.outreach.manager import OutreachError, OutreachManager
from app.outreach.master import activity_csv, campaigns_csv
from app.outreach.models import CampaignStatus, LeadStatus, LeftOut
from tests.test_outreach import TUESDAY_9AM, Clock, FakeMailbox, make_settings, plumbers_job


class FakeJobs:
    """Takes the place of JobManager: create_scrape makes a queued job; the test finishes it."""

    def __init__(self) -> None:
        self.jobs: dict[str, Job] = {}

    def create_scrape(self, query, limit, *, business="", place="", whole_area=False, filters=None, enrich=False,
                      headless=None, business_type_id="") -> Job:
        job = Job(query=query, business=business, place=place, whole_area=whole_area, limit=limit,
                  filters=filters, business_type_id=business_type_id, status=JobStatus.QUEUED)
        self.jobs[job.id] = job
        return job

    def get(self, job_id):
        return self.jobs.get(job_id)


def make_autopilot(tmp_path, **overrides):
    clock = Clock(TUESDAY_9AM)
    cfg = make_settings(tmp_path, **overrides)
    activity = ActivityLog(tmp_path / "activity.jsonl", clock=clock)
    outreach = OutreachManager(cfg, mailbox=FakeMailbox(), clock=clock, rng=random.Random(7), activity=activity)
    jobs = FakeJobs()
    pilot = Autopilot(cfg, jobs, outreach, activity, clock=clock)
    plumber = next(t for t in outreach.list_business_types() if t.name == "Plumber")
    pilot.update(AutopilotUpdate(business_type_id=plumber.id, places=["Katy, TX", "Pearland, TX"], enabled=True))
    return pilot, outreach, jobs, activity, clock


async def finish(pilot: Autopilot, jobs: FakeJobs, **kwargs) -> Job:
    """The running search finishes with the plumbers of tests/test_outreach.py."""
    job = jobs.get(pilot.state.runs[-1].job_id)
    job.rows = plumbers_job().rows
    job.status = kwargs.get("status", JobStatus.COMPLETED)
    job.finished_at = pilot.clock()
    await pilot.job_finished(job)
    return job


async def test_it_searches_the_next_place_and_starts_its_campaign(tmp_path):
    pilot, outreach, jobs, activity, _ = make_autopilot(tmp_path)
    assert pilot.state.business_type_id and pilot.state.enabled
    assert not pilot.state.runs                    # nothing yet: update() doesn't search
    await pilot.tick()
    run = pilot.state.runs[-1]
    job = jobs.get(run.job_id)
    assert (job.query, job.whole_area, job.filters.website.value, job.filters.contact.value) == \
        ("plumber in Katy, TX", True, "without", "email")
    assert pilot.status()["searching"] == "Katy, TX" and pilot.status()["next"] == "Pearland, TX"
    await pilot.tick()
    assert len(pilot.state.runs) == 1 and pilot.waiting_for == "a search is running"

    await finish(pilot, jobs)
    campaign = outreach.get(run.campaign_id)
    assert campaign.name == "Plumber · Katy, TX" and campaign.status == CampaignStatus.RUNNING
    assert run.emailing == sum(lead.status == LeadStatus.QUEUED for lead in campaign.leads) > 0
    assert [e["what"] for e in activity.entries()][:4] == \
        ["Campaign started", "Campaign created", "Search finished", "Search started"]

    # enough businesses waiting now (min 2): no new search
    pilot.update(AutopilotUpdate(min_waiting=2))
    await pilot.tick()
    assert len(pilot.state.runs) == 1 and "waiting for their first email" in pilot.waiting_for


async def test_it_holds_to_the_searches_a_day(tmp_path):
    pilot, _, jobs, _, clock = make_autopilot(tmp_path)
    pilot.update(AutopilotUpdate(searches_per_day=1))
    await pilot.tick()
    job = jobs.get(pilot.state.runs[-1].job_id)
    job.status, job.finished_at = JobStatus.COMPLETED, clock()     # found nothing
    await pilot.job_finished(job)
    await pilot.tick()
    assert len(pilot.state.runs) == 1 and "today already" in pilot.waiting_for
    clock.advance(days=1)
    await pilot.tick()
    assert [r.place for r in pilot.state.runs] == ["Katy, TX", "Pearland, TX"]


async def test_it_stops_when_emails_bounce_and_pauses_the_campaigns(tmp_path):
    pilot, outreach, jobs, activity, clock = make_autopilot(tmp_path)
    await pilot.tick()
    await finish(pilot, jobs)
    campaign = outreach.get(pilot.state.runs[-1].campaign_id)
    for lead in campaign.leads[:BOUNCE_LIMIT]:
        await outreach._send(campaign, lead, clock())
        lead.status = LeadStatus.BOUNCED
    await pilot.tick()
    assert "bounced" in pilot.state.stopped and campaign.status == CampaignStatus.PAUSED
    assert activity.entries()[0]["what"] == "Autopilot stopped"
    # saving its settings doesn't clear the stop
    pilot.update(AutopilotUpdate(min_waiting=5))
    assert AutopilotUpdate(min_waiting=1000).min_waiting == 1000      # a large buffer of businesses is fine
    assert "bounced" in pilot.state.stopped
    # switched on again (the panel's button sends just this): the old bounces don't count
    clock.advance(minutes=1)
    pilot.update(AutopilotUpdate(enabled=True))
    assert pilot.state.stopped == "" and pilot.state.enabled and pilot._recent_bounces() == 0
    assert pilot.state.on_since == clock() and activity.entries()[0]["what"] == "Autopilot on"
    # asked again while it is on: nothing changes, so the bounce count doesn't start afresh
    clock.advance(minutes=1)
    pilot.update(AutopilotUpdate(enabled=True))
    assert pilot.state.on_since == clock() - timedelta(minutes=1)


async def test_a_blocked_search_stops_it_and_a_lost_one_is_searched_again(tmp_path):
    pilot, _, jobs, _, clock = make_autopilot(tmp_path)
    await pilot.tick()
    lost = jobs.get(pilot.state.runs[-1].job_id)
    lost.status = JobStatus.INTERRUPTED                 # the panel restarted mid-search
    clock.advance(minutes=1)
    await pilot.tick()
    assert [r.place for r in pilot.state.runs] == ["Katy, TX", "Katy, TX"]
    await finish(pilot, jobs, status=JobStatus.BLOCKED)
    assert "Google blocked" in pilot.state.stopped


async def test_a_failed_search_is_searched_again_up_to_three_times(tmp_path):
    pilot, _, jobs, activity, clock = make_autopilot(tmp_path)
    pilot.update(AutopilotUpdate(searches_per_day=5))

    async def fail():
        job = jobs.get(pilot.state.runs[-1].job_id)
        job.status, job.error, job.finished_at = JobStatus.FAILED, "TargetClosedError: browser closed", clock()
        await pilot.job_finished(job)
        clock.advance(minutes=1)
        await pilot.tick()

    await pilot.tick()
    await fail()                                        # e.g. the browser didn't survive the laptop sleeping
    assert [r.place for r in pilot.state.runs] == ["Katy, TX", "Katy, TX"]
    assert pilot.state.runs[0].note.endswith("- it is searched again")
    assert activity.entries()[1]["what"] == "Search stopped"
    await fail()                                        # twice: still searched again
    assert [r.place for r in pilot.state.runs] == ["Katy, TX"] * 3
    await fail()                                        # three times in a row: on to the next place
    assert [r.place for r in pilot.state.runs] == ["Katy, TX"] * 3 + ["Pearland, TX"]
    assert not pilot.state.runs[2].note.endswith("searched again")
    # a search cancelled on purpose isn't searched again
    job = jobs.get(pilot.state.runs[-1].job_id)
    job.status, job.finished_at = JobStatus.CANCELLED, clock()
    await pilot.job_finished(job)
    assert pilot.status()["next"] == "" and not pilot.state.runs[-1].failed


def test_editing_the_places_keeps_the_next_one(tmp_path):
    pilot, *_ = make_autopilot(tmp_path)
    pilot.state.next_place = 1                          # Pearland next
    pilot.update(AutopilotUpdate(places=["Katy, TX", "Spring, TX", "Pearland, TX"]))
    assert pilot.status()["next"] == "Pearland, TX"
    with pytest.raises(OutreachError):
        pilot.update(AutopilotUpdate(business_type_id="bt_nope"))


async def test_the_master_sheet(tmp_path):
    pilot, outreach, jobs, activity, clock = make_autopilot(tmp_path)
    await pilot.tick()
    await finish(pilot, jobs)
    campaign = outreach.get(pilot.state.runs[-1].campaign_id)
    await outreach._send(campaign, campaign.leads[0], clock())
    columns, total, row = list(csv.reader(io.StringIO(campaigns_csv(outreach.list_campaigns()).decode("utf-8-sig"))))
    assert columns[:3] == ["Campaign", "Business type", "Status"]
    assert total[0] == "All campaigns (1)" and row[0] == "Plumber · Katy, TX" and row[2] == "running"
    emailed, sent = columns.index("Emailed"), columns.index("Emails sent")
    assert total[emailed] == row[emailed] == "1" and total[sent] == "1"
    log = activity_csv(activity.entries()).decode("utf-8-sig").splitlines()
    assert log[0] == "When,What,Campaign,Business,Email,Detail" and ",Email sent," in log[1]
    # the log survives a restart
    assert ActivityLog(tmp_path / "activity.jsonl").entries()[0]["what"] == "Email sent"


async def test_the_daily_table_counts_first_emails_follow_ups_and_what_came_back(tmp_path):
    from datetime import date, datetime, timedelta
    from app.outreach.master import DAILY_COLUMNS, daily_table
    from app.outreach.models import InboundEmail, SentEmail
    pilot, outreach, jobs, activity, clock = make_autopilot(tmp_path)
    await pilot.tick()
    await finish(pilot, jobs)
    campaign = outreach.get(pilot.state.runs[-1].campaign_id)
    noon = datetime(2026, 11, 2, 12).astimezone()                     # a Monday noon, the computer's own time
    a, b = campaign.leads[0], campaign.leads[1]
    a.sent = [SentEmail(step=1, sent_at=noon, message_id="1", subject="s"),
              SentEmail(step=2, sent_at=noon + timedelta(days=3), message_id="2", subject="Re: s")]
    b.sent = [SentEmail(step=1, sent_at=noon, message_id="3", subject="s")]
    a.inbound = [InboundEmail(kind="reply", received_at=noon + timedelta(days=3, hours=1)),
                 InboundEmail(kind="auto_reply", received_at=noon)]          # not counted
    b.inbound = [InboundEmail(kind="bounce", received_at=noon + timedelta(minutes=5))]
    a.site_opened_at = noon + timedelta(hours=1)
    columns, rows = daily_table([campaign], today=date(2026, 11, 6))
    assert columns == DAILY_COLUMNS
    assert [r[0] for r in rows] == ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06"]
    by_day = {r[0]: dict(zip(columns, r)) for r in rows}
    assert by_day["2026-11-02"] | {"Day": ""} == {"Day": "", "First emails": 2, "Follow-ups": 0, "Replies": 0,
                                                 "Websites opened": 1, "Bounces": 1, "Unsubscribes": 0}
    assert by_day["2026-11-05"]["Follow-ups"] == 1 and by_day["2026-11-05"]["Replies"] == 1
    assert sum(by_day["2026-11-03"][c] for c in columns[1:]) == 0          # a day without anything is still a row
    assert daily_table([]) == (DAILY_COLUMNS, [])


async def test_the_master_sheet_says_when_a_search_left_nobody_to_email(tmp_path):
    pilot, outreach, jobs, activity, clock = make_autopilot(tmp_path)
    await pilot.tick()
    await finish(pilot, jobs)
    campaign = outreach.get(pilot.state.runs[-1].campaign_id)
    campaign.status, campaign.left_out = CampaignStatus.DRAFT, [LeftOut(name=lead.business, email=lead.email,
                                                                        reason="emailed before") for lead in campaign.leads]
    campaign.leads = []
    assert campaign.nobody_to_email() and campaign.summary().left_out == len(campaign.left_out) > 0
    row = list(csv.reader(io.StringIO(campaigns_csv([campaign]).decode("utf-8-sig"))))[2]
    assert row[2] == f"nobody to email ({len(campaign.left_out)} left out)"
    campaign.left_out = []                               # a draft you are still setting up
    assert not campaign.nobody_to_email()
    assert list(csv.reader(io.StringIO(campaigns_csv([campaign]).decode("utf-8-sig"))))[2][2] == "draft"


async def test_searches_that_list_nothing_stop_it_and_are_searched_again(tmp_path):
    pilot, _, jobs, activity, clock = make_autopilot(tmp_path)
    pilot.update(AutopilotUpdate(searches_per_day=10, places=["Katy, TX", "Pearland, TX", "Tomball, TX", "Waco, TX",
                                                                  "Tyler, TX", "Bryan, TX"]))

    async def search(listed: int):
        await pilot.tick()
        job = jobs.get(pilot.state.runs[-1].job_id)
        job.status, job.finished_at, job.stats = JobStatus.COMPLETED, clock(), {"links_found": listed}
        await pilot.job_finished(job)
        clock.advance(minutes=1)

    await search(0)                                     # Google Maps listed nothing: not normal, but once is no alarm
    await search(250)                                   # a real place lists hundreds: the count starts again
    await search(0)
    await search(0)
    assert not pilot.state.stopped and pilot.state.runs[-1].note == "Google Maps listed no businesses at all"
    await search(0)                                     # three in a row: Google is quietly limiting the laptop
    assert "3 searches in a row listed no businesses" in pilot.state.stopped
    assert [e["what"] for e in activity.entries(2)] == ["Autopilot stopped", "Searches empty"]
    # the empty places are first in line again, without searching the ones between them again
    assert [a.place for a in pilot.state.again] == ["Tomball, TX", "Waco, TX", "Tyler, TX"]
    assert pilot.status()["up_next"]["place"] == "Tomball, TX" and pilot.status()["next"] == "Bryan, TX"
    pilot.update(AutopilotUpdate(enabled=True))         # switched on again: the earlier empties don't count
    await search(0)
    assert not pilot.state.stopped
    assert pilot.state.runs[-1].place == "Tomball, TX" and [a.place for a in pilot.state.again] == ["Waco, TX", "Tyler, TX"]


async def test_places_can_be_searched_again_on_their_business_types_turn(tmp_path):
    pilot, _, jobs, _, clock = make_autopilot(tmp_path)
    type_id = pilot.state.business_type_id
    pilot.update(AutopilotUpdate(searches_per_day=10, places=["Katy, TX", "Pearland, TX", "Tomball, TX"]))
    pilot.state.next_place = 2
    pilot.update(AutopilotUpdate(search_again=[{"place": " Katy,  TX ", "business_type_id": type_id},
                                               {"place": "Katy, TX", "business_type_id": type_id}]))
    assert [(a.place, a.business_type_id) for a in pilot.state.again] == [("Katy, TX", type_id)]   # once
    assert pilot.status()["up_next"]["place"] == "Katy, TX"
    await pilot.tick()
    assert jobs.get(pilot.state.runs[-1].job_id).place == "Katy, TX"
    assert pilot.state.again == [] and pilot.state.next_place == 2       # the list didn't move on or back
    with pytest.raises(OutreachError):
        pilot.update(AutopilotUpdate(search_again=[{"place": "Waco, TX", "business_type_id": "bt_nope"}]))


async def test_a_refused_web_check_is_a_problem_entry(tmp_path):
    pilot, _, jobs, activity, _ = make_autopilot(tmp_path)
    await pilot.tick()
    job = jobs.get(pilot.state.runs[-1].job_id)
    job.stats = {"links_found": 120, "web_searches": 4,
                 "web_search_off": "the search engines refused more automated searches"}
    await finish(pilot, jobs)
    refused = [e for e in activity.entries() if e["what"] == "Web check refused"]
    assert len(refused) == 1 and "refused more automated searches after 4 web search(es)" in refused[0]["detail"]
    assert not pilot.state.stopped                      # nothing stops for it
    # a search computer from before 1.26 only says it in the job's notice
    old = Job(query="roofing in Waco, TX", limit=60, stats={"web_searches": 2}, status=JobStatus.COMPLETED,
              notice="Web search stopped after 2 searches (the search engines could not be reached); the rest ...")
    pilot._web_check(old)
    assert "could not be reached after 2 web search(es)" in activity.entries()[0]["detail"]


async def test_at_the_end_of_the_list_it_starts_again_from_the_top_at_most_once_a_month(tmp_path):
    pilot, _, jobs, activity, clock = make_autopilot(tmp_path, OUTREACH_DAILY_LIMIT=30)
    pilot.update(AutopilotUpdate(searches_per_day=40))

    async def search() -> str:
        await pilot.tick()
        job = jobs.get(pilot.state.runs[-1].job_id)
        job.status, job.finished_at = JobStatus.COMPLETED, clock()     # found nothing
        await pilot.job_finished(job)
        clock.advance(minutes=1)
        return job.query

    # a list never searched from the top before: at its end it starts again right away
    assert [await search() for _ in range(3)] == ["plumber in Katy, TX", "plumber in Pearland, TX",
                                                  "plumber in Katy, TX"]
    assert activity.entries()[0]["what"] == "Search finished"
    assert any(e["what"] == "Places list from the top" for e in activity.entries())
    await search()                                                  # Pearland, the end of the list again
    await pilot.tick()
    assert "searched in the last 30 days" in pilot.waiting_for and not pilot.state.stopped
    clock.advance(days=30)
    await pilot.tick()
    assert jobs.get(pilot.state.runs[-1].job_id).query == "plumber in Katy, TX"
    assert pilot.state.next_place == 1


async def test_two_business_types_take_turns_each_with_its_own_next_place(tmp_path):
    pilot, outreach, jobs, _, clock = make_autopilot(tmp_path)
    roofer = next(t for t in outreach.list_business_types() if t.name == "Roofer")
    pilot.state.next_place = 1                          # the plumbers are further on: Pearland next
    pilot.update(AutopilotUpdate(also_type_ids=[roofer.id], searches_per_day=10))
    # both began a round of the list just now: at its end they don't start it again yet
    pilot.state.rounds = {pilot.state.business_type_id: clock(), roofer.id: clock()}
    assert [t["next"] for t in pilot.status()["turns"]] == ["Pearland, TX", "Katy, TX"]
    assert pilot.status()["up_next"] == {"business_type_name": "Plumber", "place": "Pearland, TX"}

    async def search() -> str:
        await pilot.tick()
        run = pilot.state.runs[-1]
        job = jobs.get(run.job_id)
        job.status, job.finished_at = JobStatus.COMPLETED, clock()     # found nothing
        await pilot.job_finished(job)
        clock.advance(minutes=1)
        return job.query

    assert [await search() for _ in range(3)] == ["plumber in Pearland, TX", "roofing in Katy, TX",
                                                  "roofing in Pearland, TX"]      # no place left for the plumbers
    assert pilot.state.runs[1].business_type_id == roofer.id
    assert pilot.status()["runs"][0]["business_type_name"] == "Roofer"
    await pilot.tick()
    assert "every place on the list was searched in the last 30 days" in pilot.waiting_for
    assert not pilot.state.stopped

    # a new place: each business type searches it, and a lost search is searched again for its own type
    pilot.update(AutopilotUpdate(places=["Katy, TX", "Pearland, TX", "Spring, TX"], enabled=True))
    await pilot.tick()
    lost = jobs.get(pilot.state.runs[-1].job_id)
    assert lost.query == "plumber in Spring, TX"
    lost.status = JobStatus.INTERRUPTED
    clock.advance(minutes=1)
    await pilot.tick()
    assert jobs.get(pilot.state.runs[-1].job_id).query == "roofing in Spring, TX"
    assert pilot.status()["up_next"] == {"business_type_name": "Plumber", "place": "Spring, TX"}

    # taking turns with nobody again: the roofers' place isn't kept, the plumbers' is
    pilot.update(AutopilotUpdate(also_type_ids=[]))
    assert pilot.state.also == [] and [t["name"] for t in pilot.status()["turns"]] == ["Plumber"]
    with pytest.raises(OutreachError):
        pilot.update(AutopilotUpdate(also_type_ids=["bt_nope"]))


def test_swapping_the_main_business_type_keeps_each_ones_next_place(tmp_path):
    pilot, outreach, *_ = make_autopilot(tmp_path)
    roofer = next(t for t in outreach.list_business_types() if t.name == "Roofer")
    plumber_id = pilot.state.business_type_id
    pilot.state.next_place = 1                          # the plumbers: Pearland next
    pilot.update(AutopilotUpdate(also_type_ids=[roofer.id]))
    pilot.update(AutopilotUpdate(business_type_id=roofer.id, also_type_ids=[plumber_id]))
    assert [(t["name"], t["next"]) for t in pilot.status()["turns"]] == \
        [("Roofer", "Katy, TX"), ("Plumber", "Pearland, TX")]
