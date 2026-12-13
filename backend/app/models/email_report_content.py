"""Contracts for topic selection in project email reports."""
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

from app.models.postgres import UserRole

Section = Literal["project", "run", "results", "suites", "failures", "release", "ai", "trends"]
SECTIONS: tuple[Section, ...] = get_args(Section)
Selection = Annotated[list[Section], Field(max_length=len(SECTIONS))]


class EmailReportContentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sections: Selection | None = Field(description="Selected sections, or null to follow the role defaults.")


class EmailReportContentResponse(BaseModel):
    roles: list[UserRole]
    available_sections: list[Section]
    selected_sections: list[Section]
    using_defaults: bool
    can_manage_roles: bool


class EmailReportRoleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: UserRole
    allowed_sections: Selection


class EmailReportRoleResponse(BaseModel):
    role: UserRole
    allowed_sections: list[Section]
    supported_sections: list[Section]


class EmailReportRolesResponse(BaseModel):
    roles: list[EmailReportRoleResponse]
