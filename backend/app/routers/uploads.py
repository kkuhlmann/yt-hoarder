"""The routes an upload token opens, and the only ones it does."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel
from starlette.requests import ClientDisconnect

from dependencies import get_upload_token
from models import MediaType, TaskStatus
from repositories import uploads as uploads_repo
from repositories.access_tokens import ResolvedToken
from repositories.uploads import KnownUpload, SkipReason, StoreResult, TranscriptStatus
from services.storage_quota import StorageAllowance, get_storage_allowance
from services.uploads import EMPTY_MESSAGE, UploadRequest, staged_upload, store_upload

router = APIRouter()


class UploadIdentity(BaseModel):
    username: str


class UploadResult(BaseModel):
    status: Literal['complete', 'converting', 'skipped']
    reason: SkipReason | None
    media_details_id: int
    task_id: str | None
    title: str | None
    channel: str | None
    media_type: MediaType
    transcript: TranscriptStatus | None


class UploadCheck(BaseModel):
    known: bool
    reason: SkipReason | None = None
    media_details_id: int | None = None
    title: str | None = None


class UploadStatus(BaseModel):
    media_details_id: int
    title: str | None
    channel: str | None
    media_type: MediaType
    status: Literal['converting', 'complete', 'failed', 'cancelled', 'deleted']
    message: str | None
    transcript: TranscriptStatus | None


@router.get('/ping', response_model=UploadIdentity)
async def ping(resolved: ResolvedToken = Depends(get_upload_token)):
    """Who an upload token acts as. A script's connection test.

    Authenticates by `Authorization: Bearer` with an upload token only; the session
    cookie is never accepted.
    """
    return UploadIdentity(username=resolved.user.username)


@router.get('/check', response_model=UploadCheck)
async def check_upload(
    sha256: Annotated[str, Query(pattern='^[0-9a-fA-F]{64}$')],
    resolved: ResolvedToken = Depends(get_upload_token),
):
    """Whether the file with this SHA-256 was uploaded before, without sending it.

    `reason` is what `PUT /uploads/{filename}` would skip it for: `in_library`,
    `in_progress`, or `deleted`, which `again=true` brings back.
    """
    known = await uploads_repo.find_upload(resolved.user.id, sha256.lower())
    if known is None or known.reason is None:
        return UploadCheck(known=False)
    return UploadCheck(
        known=True,
        reason=known.reason,
        media_details_id=known.media.id,
        title=known.media.title,
    )


@router.get('/{media_details_id}', response_model=UploadStatus)
async def get_upload_status(
    media_details_id: int, resolved: ResolvedToken = Depends(get_upload_token)
):
    """How an upload is doing. 404 for anything this user did not upload."""
    known = await uploads_repo.get_upload_by_id(resolved.user.id, media_details_id)
    if known is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='No such upload')
    return UploadStatus(
        media_details_id=known.media.id,
        title=known.media.title,
        channel=known.media.channel,
        media_type=known.media.media_type,
        status=_status_name(known),
        message=known.message,
        transcript=await uploads_repo.get_transcript_status(known.media.id),
    )


def _status_name(known: KnownUpload) -> str:
    if known.reason != SkipReason.IN_PROGRESS and known.unsuccessful_status is not None:
        return known.unsuccessful_status.value.lower()
    return {
        SkipReason.IN_LIBRARY: 'complete',
        SkipReason.IN_PROGRESS: 'converting',
        SkipReason.DELETED: 'deleted',
    }[known.reason]


@router.put(
    '/{filename}',
    status_code=status.HTTP_201_CREATED,
    response_model=UploadResult,
    responses={
        200: {'model': UploadResult, 'description': 'Skipped: this file was uploaded before'},
        400: {'description': 'The file is empty'},
        403: {'description': 'The storage limit is reached, or the file goes over it'},
        415: {'description': 'Not audio or video'},
        507: {'description': "The server's disk is full"},
    },
)
async def upload_media(
    request: Request,
    response: Response,
    filename: str,
    title: str | None = None,
    channel: str | None = None,
    again: bool = False,
    transcript: Annotated[
        bool,
        Query(
            description='Also make a transcript of the file, after its conversion if it needs one. '
            'A skipped file gets none.'
        ),
    ] = False,
    resolved: ResolvedToken = Depends(get_upload_token),
):
    """Store an audio or video file in the library of the token's user.

    The body is the file itself, not a form, so `curl -T show.mp3 https://host/api/uploads/`
    works. Without a `title` the file name becomes it. A file this user has uploaded before
    is skipped; `again=true` brings back one they deleted.

    A format that doesn't play in every browser answers `converting` and is converted in the
    background. `GET /uploads/{media_details_id}` says how that goes.
    """
    user_id = resolved.user.id
    allowance = await get_storage_allowance(user_id)
    _check_announced_size(request.headers.get('content-length'), allowance)

    upload = UploadRequest(
        user_id=user_id,
        filename=filename,
        title=title,
        channel=channel,
        again=again,
        transcript=transcript,
    )
    try:
        async with staged_upload(request.stream(), allowance) as staged:
            result = await store_upload(staged, upload)
    except ClientDisconnect as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail='The upload was interrupted.'
        ) from e

    if result.skip_reason is not None:
        response.status_code = status.HTTP_200_OK
    item = result.task or result.media
    transcript_status = None
    if result.skip_reason is None:
        transcript_status = await uploads_repo.get_transcript_status(result.media.id)
    return UploadResult(
        status=_result_status(result),
        reason=result.skip_reason,
        media_details_id=result.media.id,
        task_id=result.task_id,
        title=item.title,
        channel=item.channel,
        media_type=item.media_type,
        transcript=transcript_status,
    )


def _result_status(result: StoreResult) -> str:
    if result.skip_reason is not None:
        return 'skipped'
    return 'complete' if result.task.status == TaskStatus.COMPLETE else 'converting'


def _check_announced_size(content_length: str | None, allowance: StorageAllowance) -> None:
    size = int(content_length) if content_length and content_length.isdecimal() else None
    allowance.check(size or 0)
    if size == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=EMPTY_MESSAGE)
