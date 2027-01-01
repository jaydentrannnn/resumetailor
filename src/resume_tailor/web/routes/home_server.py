"""The laptop's Settings page. The connection code only ever travels in."""

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, SecretStr, ValidationError

from resume_tailor import config
from resume_tailor.infra import secret_store
from resume_tailor.link import client_side, settings
from resume_tailor.link.remote import Problem


def _laptop() -> None:
    if config.is_server():
        raise HTTPException(404, "Not found")


router = APIRouter(prefix="/api/home-server", dependencies=[Depends(_laptop)])


class _Connect(BaseModel):
    code: SecretStr


@router.get("")
def home_server() -> client_side.State:
    return client_side.state()


@router.post("/connect")
def connect(body: Annotated[Any, Body()] = None) -> client_side.State:
    # FastAPI's default validation response would echo invalid input, including secrets.
    try:
        code = _Connect.model_validate(body).code.get_secret_value()
    except ValidationError:
        raise HTTPException(422, "Paste the full connection code.") from None
    try:
        return client_side.connect(code)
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
        return client_side.disconnect()
    except (OSError, secret_store.SecretStoreError):
        raise HTTPException(409, "We couldn’t remove the connection.") from None
