"""The routes an upload token opens, and the only ones it does."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from dependencies import get_upload_token
from repositories.access_tokens import ResolvedToken

router = APIRouter()


class UploadIdentity(BaseModel):
    username: str


@router.get('/ping', response_model=UploadIdentity)
async def ping(resolved: ResolvedToken = Depends(get_upload_token)):
    """Who an upload token acts as. A script's connection test.

    Authenticates by `Authorization: Bearer` with an upload token only; the session
    cookie is never accepted.
    """
    return UploadIdentity(username=resolved.user.username)
