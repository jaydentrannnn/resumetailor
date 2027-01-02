"""The laptop's Settings page. The connection code only ever travels in."""

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, SecretStr, ValidationError

from resume_tailor import config
from resume_tailor.infra import secret_store
from resume_tailor.link import client_side, laptop_copy, settings
from resume_tailor.link.remote import Problem
from resume_tailor.web import pdf_engine


def _laptop() -> None:
    if config.is_server():
        raise HTTPException(404, "Not found")


router = APIRouter(prefix="/api/home-server", dependencies=[Depends(_laptop)])


class _Connect(BaseModel):
    code: SecretStr
    #: The copy to keep, when both sides hold something.
    keep: laptop_copy.Side | None = None
    accept_notice: bool = False


@router.get("")
def home_server() -> client_side.State:
    return client_side.state()


@router.post("/connect")
def connect(body: Annotated[Any, Body()] = None) -> client_side.State:
    # FastAPI's default validation response would echo invalid input, including secrets.
    try:
        wanted = _Connect.model_validate(body)
    except ValidationError:
        raise HTTPException(422, "Paste the full connection code.") from None
    try:
        return client_side.connect(
            wanted.code.get_secret_value(), wanted.keep, accept_notice=wanted.accept_notice
        )
    except (OSError, secret_store.SecretStoreError):
        raise HTTPException(409, "We couldn’t save the connection. Try again.") from None
    except settings.LinkError as exc:
        raise HTTPException(422, str(exc)) from None
    except Problem as exc:
        raise HTTPException(409, str(exc)) from None


@router.post("/sync")
def sync() -> client_side.State:
    try:
        return client_side.sync_once()
    except Problem as exc:
        raise HTTPException(409, str(exc)) from None


@router.delete("")
def disconnect() -> client_side.State:
    try:
        state = client_side.disconnect()
        pdf_engine.measure_if_needed()
        return state
    except (OSError, secret_store.SecretStoreError):
        raise HTTPException(409, "We couldn’t remove the connection.") from None
