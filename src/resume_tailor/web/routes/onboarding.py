"""`GET/PUT /api/onboarding`: where the first-run wizard left off (see `onboarding.py`)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from resume_tailor import config, workspace
from resume_tailor.content import onboarding
from resume_tailor.link import settings as link_settings

router = APIRouter()


class OnboardingOut(onboarding.OnboardingState):
    #: First start: ask whether the app works on this computer or on a server.
    ask_place: bool = False


class OnboardingUpdate(BaseModel):
    step: onboarding.Step | None = None
    place: Literal["here"] | None = None
    field: onboarding.Field | None = None
    completed: bool | None = None
    skipped: bool | None = None
    skipped_steps: list[onboarding.Step] | None = None
    resume_from_scratch: bool | None = None
    apply_done: bool | None = None
    guide_dismissed: bool | None = None


def _out(state: onboarding.OnboardingState) -> OnboardingOut:
    fresh = state.step == "field" and not (state.place or state.completed or state.skipped)
    return OnboardingOut(
        **state.model_dump(),
        ask_place=fresh and not config.is_server() and not link_settings.linked()
        and len(workspace.list_workspaces()) < 2,
    )


@router.get("/api/onboarding")
def get_onboarding() -> OnboardingOut:
    return _out(onboarding.load())


@router.put("/api/onboarding")
def put_onboarding(body: OnboardingUpdate) -> OnboardingOut:
    return _out(onboarding.save(**body.model_dump(exclude_none=True)))
