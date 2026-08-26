from pydantic import BaseModel, ConfigDict


class AccountIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile: str
    user_id: int
