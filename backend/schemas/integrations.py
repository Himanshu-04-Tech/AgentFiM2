"""
Pydantic v2 schemas for Mock Bank Integration & Sync Status (Day 11).
"""

from datetime import date, datetime
from typing import List, Optional
import uuid
from pydantic import BaseModel, ConfigDict, Field, model_validator


class SyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days_back: Optional[int] = Field(None, ge=1, le=90)
    date_from: Optional[date] = None
    date_to: Optional[date] = None
    inject_faults: bool = False

    @model_validator(mode="after")
    def validate_window(self) -> "SyncRequest":
        if (self.date_from is None) != (self.date_to is None):
            raise ValueError("Both date_from and date_to must be provided together.")
        if self.date_from and self.date_to and self.date_to < self.date_from:
            raise ValueError("date_to must be on or after date_from.")
        if self.days_back is not None and self.date_from is not None:
            raise ValueError("Provide either days_back or (date_from, date_to), not both.")
        return self


class SyncWindowRead(BaseModel):
    date_from: date
    date_to: date


class AccountSyncResult(BaseModel):
    id: uuid.UUID
    name: str
    fetched: int
    inserted: int
    duplicates: int
    errors: int


class SyncTotalsRead(BaseModel):
    fetched: int
    inserted: int
    duplicates: int
    errors: int


class SyncResult(BaseModel):
    batch_id: Optional[uuid.UUID] = None
    provider: str
    window: SyncWindowRead
    status: str
    accounts: List[AccountSyncResult] = Field(default_factory=list)
    totals: SyncTotalsRead
    processed_files_written: bool
    warnings: List[str] = Field(default_factory=list)


class IntegrationStatusRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    provider: str
    status: str
    last_synced_at: Optional[datetime] = None
    last_batch_id: Optional[uuid.UUID] = None
    account_count: int = 0
    last_error_code: Optional[str] = None
