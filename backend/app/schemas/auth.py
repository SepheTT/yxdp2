"""Auth schemas: CurrentUser identity + request/response models."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from pydantic import BaseModel, Field


@dataclass
class CurrentUser:
    """Canonical user identity object returned by get_current_user().

    Replaces bare user_id string throughout the system.
    """

    user_id: str
    role: str  # admin / member / viewer
    display_name: str
    auth_method: str  # jwt / api_key / mcp / debug
    access_profile: str = "standard"
    department: Optional[str] = None
    is_department_head: bool = False
    is_clinical_reviewer: bool = False

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


# ── Login ──


class LoginRequest(BaseModel):
    username: str
    password: str


class LoginResponse(BaseModel):
    token: str
    user_id: str
    username: str
    display_name: Optional[str] = None
    role: str
    access_profile: str = "standard"


# ── User Profile ──


class MeResponse(BaseModel):
    user_id: str
    username: str
    display_name: Optional[str] = None
    email: Optional[str] = None
    role: str
    access_profile: str = "standard"
    department: Optional[str] = None
    is_department_head: bool = False
    created_at: str


class UpdateMeRequest(BaseModel):
    display_name: Optional[str] = None
    email: Optional[str] = None


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str = Field(min_length=6)


# ── API Tokens ──


class CreateApiTokenRequest(BaseModel):
    name: str = "default"


class ApiTokenResponse(BaseModel):
    token_id: str
    name: str
    token_prefix: str
    created_at: str
    last_used_at: Optional[str] = None
    revoked: bool


class CreateApiTokenResponse(BaseModel):
    token_id: str
    name: str
    token_prefix: str
    plain_token: str  # only returned once at creation
