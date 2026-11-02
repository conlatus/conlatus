from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession
from core.config import settings
from dal.base import BaseDAL
from dal.sqlite_dal import SQLiteDAL
from dal.firebase_dal import FirebaseDAL


def get_dal(db_session: Optional[AsyncSession] = None) -> BaseDAL:
    """
    Factory function returning the active DAL provider.
    Standardizes on SQLiteDAL for zero-dependency local execution,
    while allowing instant swap to FirebaseDAL via DATABASE_PROVIDER=firebase.
    """
    provider = settings.DATABASE_PROVIDER.lower()
    if provider == "firebase":
        return FirebaseDAL()

    if db_session is None:
        raise ValueError("SQLiteDAL requires an active AsyncSession")
    return SQLiteDAL(db_session)


__all__ = ["BaseDAL", "SQLiteDAL", "FirebaseDAL", "get_dal"]

