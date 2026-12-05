"""Is there a mailbox behind an address? Asked once, just before a business's first email (docs/OUTREACH.md).

Bounces hurt the mailbox's reputation: over about 2 % of the emails sent, Google starts filing them as spam,
and the autopilot stops at 2 bounces in 20. ``domains.domain_problem`` (free, DNS only) catches domains that
can't receive email; this asks an email verifier whether the mailbox itself exists. Checking that ourselves
would need port 25, which Oracle Cloud and home internet both block.

Two verifiers, asked in turn: Reoon (reoon.com, free: 20 checks a day) in "power" mode, the one that asks the
mail server, with ``EMAIL_VERIFY_KEY``; then, only when Reoon can't answer (its free checks are used up, a
timeout, a bad key), Verifalia (verifalia.com, free: 25 checks a day, renewed at midnight GMT) with a
Verifalia user's ``VERIFALIA_USER`` / ``VERIFALIA_PASSWORD``. Either is optional; with neither only the DNS
check runs.

Skipped: a mailbox that doesn't exist, is shut down or full, a throwaway address, a spam trap (Reoon's
``invalid``, ``disabled``, ``disposable``, ``spamtrap``, ``inbox_full``; anything Verifalia classes
``Undeliverable``). Sent: good addresses, role accounts (info@ …), catch-all domains (they take any name -
can't tell) and unknown answers. When no verifier can answer, the address counts as fine (only a clear "no"
skips a business) and the problem shows in the master sheet's Status tab.

Reoon's key travels in the URL and Verifalia's password in a header, so nothing here logs a URL, a header or
an httpx error's text.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Awaitable, Callable

import httpx

from app.config import Settings
from app.outreach.domains import domain_problem

log = logging.getLogger(__name__)

VERIFY_URL = "https://emailverifier.reoon.com/api/v1/verify"
TIMEOUT_S = 120                 # power mode asks the mail server: "a few seconds to more than a minute"
SKIP = {
    "invalid": "the mailbox doesn't exist",
    "disabled": "the mailbox has been shut down",
    "disposable": "it is a throwaway address",
    "spamtrap": "it is a spam trap",
    "inbox_full": "the mailbox is full",
}
SEND = {"safe", "role_account", "catch_all", "unknown"}

VERIFALIA_URL = "https://api.verifalia.com/v2.7/email-validations"
VERIFALIA_WAIT_MS = 30000       # the most the API waits for a job before answering "202: still running"
VERIFALIA_ERRORS = {401: "wrong Verifalia user or password", 402: "Not enough credits available",
                    403: "the Verifalia user may not verify addresses", 429: "too many requests"}
VERIFALIA_WHY = {               # Verifalia's status -> why the business is skipped (others: "it can't be delivered")
    "MailboxDoesNotExist": "the mailbox doesn't exist",
    "MailboxHasInsufficientStorage": "the mailbox is full",
    "DomainIsWellKnownDea": "it is a throwaway address",
    "MailboxIsDea": "it is a throwaway address",
    "MailExchangerIsWellKnownDea": "it is a throwaway address",
    "MailExchangerIsHoneypot": "it is a spam trap",
    "DomainDoesNotExist": "the domain doesn't exist",
    "DomainHasNullMx": "the domain takes no email",
    "DomainIsMisconfigured": "the domain can't receive email",
    "MailExchangerIsParked": "the domain is parked",
}
VERIFALIA_CLASSES = {"Deliverable", "Risky", "Unknown", "Undeliverable"}

Fetch = Callable[[str, str], Awaitable[dict]]
FetchVerifalia = Callable[[str, str, str], Awaitable[dict]]
Verdict = tuple[str, str]       # ("skip", why) · ("send", "") · ("error", why the verifier couldn't answer)


async def _fetch(address: str, key: str) -> dict:
    async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
        response = await client.get(VERIFY_URL, params={"email": address, "key": key, "mode": "power"})
        if response.status_code >= 400:
            try:
                reason = str(response.json().get("reason") or "")
            except ValueError:
                reason = ""
            return {"status": "error", "reason": reason or f"HTTP {response.status_code}"}
        return response.json()


def _entry(job: dict) -> dict | None:
    entries = job.get("entries")
    if isinstance(entries, dict):
        entries = entries.get("data")
    return entries[0] if isinstance(entries, list) and entries and isinstance(entries[0], dict) else None


async def _fetch_verifalia(address: str, user: str, password: str,
                           transport: httpx.AsyncBaseTransport | None = None) -> dict:
    """The job's one entry (``classification``, ``status`` …), or ``{"error": why}``."""
    deadline = time.monotonic() + TIMEOUT_S
    async with httpx.AsyncClient(timeout=VERIFALIA_WAIT_MS / 1000 + 15, auth=(user, password),
                                 transport=transport) as client:
        response = await client.post(VERIFALIA_URL, params={"waitTime": VERIFALIA_WAIT_MS},
                                     json={"entries": [{"inputData": address}], "quality": "Standard"})
        job_id = ""
        while True:
            if response.status_code >= 400:
                return {"error": VERIFALIA_ERRORS.get(response.status_code, f"HTTP {response.status_code}")}
            job = response.json() if response.content else {}
            job_id = str((job.get("overview") or {}).get("id") or job_id)
            entry = _entry(job) if response.status_code == 200 else None
            if entry is None and response.status_code == 200 and job_id:
                entries = await client.get(f"{VERIFALIA_URL}/{job_id}/entries")
                entry = _entry({"entries": entries.json()}) if entries.status_code == 200 else None
            if entry is not None:
                try:            # the address isn't kept at Verifalia longer than needed (best effort)
                    await client.delete(f"{VERIFALIA_URL}/{job_id}")
                except httpx.HTTPError:
                    pass
                return entry
            if not job_id or time.monotonic() > deadline:
                return {"error": "Verifalia didn't finish in time" if job_id else "unexpected answer from Verifalia"}
            response = await client.get(f"{VERIFALIA_URL}/{job_id}", params={"waitTime": VERIFALIA_WAIT_MS})


class AddressCheck:
    """``await check(address)`` - why not to email it ('' = go ahead); the manager's ``check_domain``."""

    def __init__(self, cfg: Settings, fetch: Fetch = _fetch, domain_check=domain_problem,
                 clock: Callable[[], datetime] | None = None,
                 fetch_verifalia: FetchVerifalia = _fetch_verifalia) -> None:
        self.cfg = cfg
        self.fetch = fetch
        self.fetch_verifalia = fetch_verifalia
        self.domain_check = domain_check
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.checked = 0            # since the panel started
        self.skipped = 0
        self.by: dict[str, int] = {}    # verifier -> addresses it answered for
        self.last_at = ""
        self.last_by = ""           # the verifier that answered last
        self.passed_over = ""       # why the verifiers before it couldn't ('' = the first one answered)
        self.last_error = ""        # every verifier's last failure, '' once one answers again
        self.last_error_at = ""

    def _verifiers(self) -> list[tuple[str, Callable[[str], Awaitable[Verdict]]]]:
        verifiers = []
        if self.cfg.EMAIL_VERIFY_KEY.strip():
            verifiers.append(("Reoon", self._reoon))
        if self.cfg.VERIFALIA_USER.strip() and self.cfg.VERIFALIA_PASSWORD.strip():
            verifiers.append(("Verifalia", self._verifalia))
        return verifiers

    @property
    def on(self) -> bool:
        return bool(self._verifiers())

    async def _reoon(self, address: str) -> Verdict:
        answer = await self.fetch(address, self.cfg.EMAIL_VERIFY_KEY.strip())
        status = str(answer.get("status") or "").lower()
        if status in SKIP:
            return "skip", SKIP[status]
        if status in SEND:
            return "send", ""
        return "error", str(answer.get("reason") or f"unexpected answer {status!r}")[:200]

    async def _verifalia(self, address: str) -> Verdict:
        answer = await self.fetch_verifalia(address, self.cfg.VERIFALIA_USER.strip(),
                                            self.cfg.VERIFALIA_PASSWORD.strip())
        if answer.get("error"):
            return "error", str(answer["error"])[:200]
        verdict, status = str(answer.get("classification") or ""), str(answer.get("status") or "")
        if verdict not in VERIFALIA_CLASSES:
            return "error", f"unexpected answer {verdict!r}"[:200]
        if verdict == "Undeliverable":
            return "skip", VERIFALIA_WHY.get(status, "it can't be delivered")
        return "send", ""

    async def __call__(self, address: str) -> str:
        problem = await self.domain_check(address)
        verifiers = self._verifiers()
        if problem or not verifiers:
            return problem
        now = self.clock().isoformat(timespec="seconds")
        failed: list[tuple[str, str]] = []
        for name, ask in verifiers:
            try:
                verdict, why = await ask(address.strip())
            except (httpx.HTTPError, ValueError) as exc:
                verdict, why = "error", type(exc).__name__
            if verdict == "error":
                failed.append((name, why))
                continue
            self.checked += 1
            self.by[name] = self.by.get(name, 0) + 1
            self.last_at, self.last_by, self.last_error, self.last_error_at = now, name, "", ""
            self.passed_over = "; ".join(f"{n}: {w}" for n, w in failed)
            if verdict == "skip":
                self.skipped += 1
                return f"{why} (checked with {name})"
            return ""
        return self._failed(failed[0][1] if len(failed) == 1 else "; ".join(f"{n}: {w}" for n, w in failed), now)

    def _failed(self, why: str, now: str) -> str:
        if why != self.last_error:
            log.warning("Email verifier: couldn't check an address (%s) - it is emailed anyway", why)
        self.last_error, self.last_error_at = why, now
        return ""

    def status(self) -> dict:
        return {"on": self.on, "verifiers": [name for name, _ in self._verifiers()], "checked": self.checked,
                "skipped": self.skipped, "by": dict(self.by), "last_at": self.last_at, "last_by": self.last_by,
                "passed_over": self.passed_over, "error": self.last_error, "error_at": self.last_error_at}
