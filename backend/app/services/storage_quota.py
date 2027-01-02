from dataclasses import dataclass

from fastapi import HTTPException, status

from repositories import users as user_repo


@dataclass(frozen=True)
class StorageAllowance:
    used_bytes: int
    limit_bytes: int | None

    def check(self, incoming_bytes: int = 0) -> None:
        """403 when the user is at their limit, or `incoming_bytes` more would go over it."""
        if self.limit_bytes is None:
            return
        if (
            self.used_bytes >= self.limit_bytes
            or self.used_bytes + incoming_bytes > self.limit_bytes
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    'message': 'Storage limit reached',
                    'storage_used_bytes': self.used_bytes,
                    'storage_limit_bytes': self.limit_bytes,
                },
            )


async def get_storage_allowance(user_id: int) -> StorageAllowance:
    user = await user_repo.get_user_by_id(user_id)
    if user is None or user.storage_limit_bytes is None:
        return StorageAllowance(used_bytes=0, limit_bytes=None)
    return StorageAllowance(
        used_bytes=await user_repo.get_user_storage_usage(user_id),
        limit_bytes=user.storage_limit_bytes,
    )
