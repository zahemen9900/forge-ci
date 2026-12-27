from typing import Literal

from pydantic import BaseModel

Role = Literal["viewer", "maintainer", "administrator"]


class Receipt(BaseModel, extra="forbid"):
    duplicate: bool
