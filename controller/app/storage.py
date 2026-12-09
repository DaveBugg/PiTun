from typing import ClassVar

from sqlalchemy import MetaData
from sqlmodel import SQLModel


class ControllerModel(SQLModel):
    metadata: ClassVar[MetaData] = MetaData()
