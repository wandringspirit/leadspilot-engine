"""The address check before a first email: the DNS check, then Reoon (app/outreach/verify.py)."""
import asyncio

import httpx

from app.config import Settings
from app.outreach.verify import VERIFALIA_URL, AddressCheck, _fetch_verifalia


def checker(answers=None, key="k-123", domain="", backup=None, user="", password=""):
    asked = []

    async def fetch(address, api_key):
        asked.append((address, api_key))
        answer = (answers or {}).get(address, {"status": "safe"})
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def domain_check(address):
        return domain

    async def fetch_verifalia(address, name, secret):
        asked.append((address, "verifalia", name, secret))
        answer = (backup or {}).get(address, {"classification": "Deliverable", "status": "Success"})
        if isinstance(answer, Exception):
            raise answer
        return answer

    cfg = Settings(_env_file=None, EMAIL_VERIFY_KEY=key, VERIFALIA_USER=user, VERIFALIA_PASSWORD=password)
    return AddressCheck(cfg, fetch=fetch, domain_check=domain_check, fetch_verifalia=fetch_verifalia), asked


def run(check, address):
    return asyncio.run(check(address))


def test_mailboxes_that_dont_exist_are_skipped():
    check, asked = checker({"gone@gmail.com": {"status": "invalid"}, "off@x.com": {"status": "disabled"},
                            "full@x.com": {"status": "inbox_full"}})
    assert run(check, "gone@gmail.com") == "the mailbox doesn't exist (checked with Reoon)"
    assert run(check, "off@x.com") == "the mailbox has been shut down (checked with Reoon)"
    assert run(check, "full@x.com") == "the mailbox is full (checked with Reoon)"
    assert asked[0] == ("gone@gmail.com", "k-123")
    assert check.status() | {"last_at": ""} == {
        "on": True, "verifiers": ["Reoon"], "checked": 3, "skipped": 3, "by": {"Reoon": 3}, "last_at": "",
        "last_by": "Reoon", "passed_over": "", "error": "", "error_at": ""}


def test_good_role_catch_all_and_unknown_addresses_are_emailed():
    check, _ = checker({"a@x.com": {"status": "safe"}, "info@x.com": {"status": "role_account"},
                        "b@any.com": {"status": "catch_all"}, "c@slow.com": {"status": "unknown"}})
    assert [run(check, a) for a in ("a@x.com", "info@x.com", "b@any.com", "c@slow.com")] == ["", "", "", ""]
    assert check.status()["skipped"] == 0


def test_a_bad_domain_is_skipped_without_asking_the_verifier():
    check, asked = checker(domain="the domain nope.example doesn't exist")
    assert run(check, "x@nope.example") == "the domain nope.example doesn't exist"
    assert asked == []


def test_without_a_key_only_the_domain_is_checked():
    check, asked = checker(key="")
    assert run(check, "a@x.com") == "" and asked == [] and check.status()["on"] is False


def test_when_the_verifier_fails_the_address_is_emailed_and_the_problem_shown():
    check, _ = checker({"a@x.com": {"status": "error", "reason": "Not enough credits"},
                        "b@x.com": httpx.ReadTimeout("slow"), "c@x.com": {"status": "what?"}})
    assert run(check, "a@x.com") == ""
    assert check.status()["error"] == "Not enough credits"
    assert run(check, "b@x.com") == "" and check.status()["error"] == "ReadTimeout"
    assert run(check, "c@x.com") == "" and "unexpected answer" in check.status()["error"]
    assert run(check, "d@x.com") == "" and check.status()["error"] == ""      # it answers again
    assert check.status()["checked"] == 1


OUT = {"status": "error", "reason": "Not enough credits available. Please recharge."}


def test_verifalia_answers_when_reoon_has_no_checks_left():
    check, asked = checker({a: OUT for a in ("a@x.com", "gone@x.com", "dea@x.com", "odd@x.com")},
                           backup={"gone@x.com": {"classification": "Undeliverable", "status": "MailboxDoesNotExist"},
                                   "dea@x.com": {"classification": "Undeliverable", "status": "MailboxIsDea"},
                                   "odd@x.com": {"classification": "Undeliverable", "status": "SomethingNew"}},
                           user="leadspilot", password="pw")
    assert run(check, "a@x.com") == ""
    assert asked == [("a@x.com", "k-123"), ("a@x.com", "verifalia", "leadspilot", "pw")]
    assert run(check, "gone@x.com") == "the mailbox doesn't exist (checked with Verifalia)"
    assert run(check, "dea@x.com") == "it is a throwaway address (checked with Verifalia)"
    assert run(check, "odd@x.com") == "it can't be delivered (checked with Verifalia)"
    status = check.status()
    assert status["error"] == "" and status["by"] == {"Verifalia": 4} and status["last_by"] == "Verifalia"
    assert status["passed_over"] == "Reoon: Not enough credits available. Please recharge."
    assert status["verifiers"] == ["Reoon", "Verifalia"]


def test_reoon_is_asked_first_and_verifalia_only_when_needed():
    check, asked = checker({"b@x.com": {"status": "invalid"}}, user="u", password="pw")
    assert run(check, "a@x.com") == "" and run(check, "b@x.com") == "the mailbox doesn't exist (checked with Reoon)"
    assert all(len(a) == 2 for a in asked) and check.status()["passed_over"] == ""


def test_risky_and_unknown_verifalia_answers_are_emailed():
    check, _ = checker(key="", user="u", password="pw", backup={
        "any@x.com": {"classification": "Risky", "status": "ServerIsCatchAll"},
        "slow@x.com": {"classification": "Unknown", "status": "MailboxValidationTimeout"}})
    assert run(check, "any@x.com") == "" and run(check, "slow@x.com") == ""
    assert check.status()["by"] == {"Verifalia": 2} and check.status()["skipped"] == 0


def test_when_both_fail_the_address_is_emailed_and_both_reasons_shown():
    check, _ = checker({"a@x.com": OUT}, user="u", password="pw",
                       backup={"a@x.com": {"error": "Not enough credits available"}})
    assert run(check, "a@x.com") == ""
    assert check.status()["error"] == ("Reoon: Not enough credits available. Please recharge.; "
                                       "Verifalia: Not enough credits available")
    check, _ = checker({"a@x.com": OUT}, user="u", password="pw", backup={"a@x.com": httpx.ConnectError("down")})
    assert run(check, "a@x.com") == "" and check.status()["error"].endswith("Verifalia: ConnectError")


def test_verifalia_needs_both_user_and_password():
    check, asked = checker(key="", user="u", password="")
    assert run(check, "a@x.com") == "" and asked == [] and check.status()["on"] is False


def fake_verifalia(*answers):
    """Verifalia's API, answering each request with the next (status, json); the requests are kept."""
    seen, queue = [], list(answers)

    def handle(request):
        seen.append(request)
        if request.method == "DELETE":
            return httpx.Response(200)
        code, body = queue.pop(0)
        return httpx.Response(code, json=body)
    return seen, httpx.MockTransport(handle)


def entry(classification, status):
    return {"overview": {"id": "job-1", "status": "Completed"},
            "entries": {"data": [{"inputData": "a@x.com", "classification": classification, "status": status}]}}


def test_verifalia_request_answer_and_cleanup():
    seen, transport = fake_verifalia((200, entry("Undeliverable", "MailboxDoesNotExist")))
    answer = asyncio.run(_fetch_verifalia("a@x.com", "u", "pw", transport=transport))
    assert answer["classification"] == "Undeliverable" and answer["status"] == "MailboxDoesNotExist"
    post, delete = seen
    assert post.method == "POST" and str(post.url).startswith(VERIFALIA_URL) and "waitTime=30000" in str(post.url)
    assert post.headers["authorization"].startswith("Basic ")
    assert b'"inputData":"a@x.com"' in post.content.replace(b" ", b"")
    assert delete.method == "DELETE" and str(delete.url) == f"{VERIFALIA_URL}/job-1"


def test_verifalia_job_still_running_is_waited_for():
    seen, transport = fake_verifalia((202, {"overview": {"id": "job-1", "status": "InProgress"}}),
                                     (200, entry("Deliverable", "Success")))
    answer = asyncio.run(_fetch_verifalia("a@x.com", "u", "pw", transport=transport))
    assert answer["classification"] == "Deliverable"
    assert [r.method for r in seen] == ["POST", "GET", "DELETE"] and "/job-1" in str(seen[1].url)


def test_verifalia_errors_are_reported_without_secrets():
    for code, why in ((402, "Not enough credits available"), (401, "wrong Verifalia user or password"),
                      (500, "HTTP 500")):
        _, transport = fake_verifalia((code, {"title": "nope"}))
        assert asyncio.run(_fetch_verifalia("a@x.com", "u", "pw", transport=transport)) == {"error": why}
