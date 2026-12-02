from database import db
from logger import logger
from models import DownloadJob, MediaType


def pick_download_job(jobs: list[DownloadJob], media_type: MediaType | None) -> DownloadJob | None:
    """The job a retry or startup recovery of a `media_type` download repeats.

    An item changed in place keeps a job for each type it has been asked for, so the newest
    of the record's type is the one; any job serves a record that names no type.
    """
    if not jobs:
        return None
    newest_first = sorted(jobs, key=lambda job: job.id or 0, reverse=True)
    if media_type is not None:
        for job in newest_first:
            if job.media_type == media_type:
                return job
    return newest_first[0]


# --- Async functions for FastAPI ---


async def add_download_job(download_job: DownloadJob) -> DownloadJob:
    async with db.get_async_session() as session:
        session.add(download_job)
        await session.commit()
        await session.refresh(download_job)
        logger.debug(f'created_download: {download_job}')
        return download_job


# --- Sync functions (job bodies run in lane threads / the ML child) ---


def sync_add_download_job(download_job: DownloadJob) -> DownloadJob:
    with db.sync_session() as session:
        session.add(download_job)
        session.flush()
        session.refresh(download_job)
        return download_job
