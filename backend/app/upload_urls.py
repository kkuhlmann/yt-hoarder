_PREFIX = 'upload:'


def upload_url(user_id: int, sha256: str) -> str:
    """The made-up MediaDetails.url of a file this user uploaded, by the hash of its bytes."""
    return f'{_PREFIX}{user_id}:{sha256}'


def is_upload_url(url: str) -> bool:
    return url.strip().lower().startswith(_PREFIX)
