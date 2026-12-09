from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

BoxId = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]


class Grants(BaseModel):
    model_config = ConfigDict(extra="forbid")
    devices: list[BoxId] = Field(max_length=100)


class IssueBrowser(Grants):
    label: str = Field(min_length=1, max_length=80, pattern=r"\S")
    csr: str = Field(max_length=4096)


class UpdateGrants(Grants):
    revision: int = Field(ge=1)


class RoleChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["admin", "user"]


class InviteMember(RoleChange):
    device_id: BoxId
    wg_address: str | None = Field(default=None, max_length=18, pattern=r"^[0-9.]+/32$")
