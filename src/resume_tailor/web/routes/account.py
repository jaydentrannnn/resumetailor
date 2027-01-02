"""`/api/account`: what the person using the app may know and do about their own account.

The only routes that answer before a member has accepted the notice (`web/security.py`).
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from resume_tailor import config
from resume_tailor.accounts import ai_access, permissions, spending, storage, store
from resume_tailor.web import access, security
from resume_tailor.web.admin_schemas import Account, AiStatus, SignedOut

router = APIRouter(prefix="/api/account")


def _ai(person_id: str, allowed: permissions.Permissions) -> AiStatus:
    if allowed.ai != "granted":
        return AiStatus(access=allowed.ai)
    return AiStatus(
        access="granted", models=ai_access.usable_models(allowed),
        monthly_usd=allowed.monthly_usd, used_usd=spending.usage(person_id).usd,
    )


@router.get("")
def account(request: Request) -> Account:
    if not config.is_server():
        return Account(server=False)
    visit: security.Visit = request.scope[security.VISIT_KEY]
    person = store.find(visit.person.id)
    allowed = permissions.of(person.id)
    return Account(
        server=True, name=person.name, role=person.role, admin_page=visit.admin_page,
        notice_needed=person.notice_needed, ai=_ai(person.id, allowed),
        mail_allowed=allowed.mail, job_search_allowed=allowed.job_search,
        nightly_allowed=allowed.nightly, nightly_limit=allowed.nightly_limit,
        storage_mb=allowed.storage_mb, storage_used_mb=storage.used_mb(person.id),
    )


@router.post("/accept-notice")
def accept_notice(request: Request) -> Account:
    if config.is_server():
        store.accept_notice(config.current_person())
    return account(request)


@router.post("/sign-out")
def sign_out(request: Request) -> SignedOut:
    """End this browser's sign-in. One made by Cloudflare is ended there, for every
    browser of this person: the page goes to the address in the answer."""
    if not config.is_server():
        return SignedOut()
    visit: security.Visit = request.scope[security.VISIT_KEY]
    if visit.public:
        store.sign_out(visit.person.id, "browser")
        return SignedOut(sign_out_url=access.logout_url(request.headers.get("host", "")))
    store.end_session(request.cookies.get(security.COOKIE_NAME, ""))
    return SignedOut()
