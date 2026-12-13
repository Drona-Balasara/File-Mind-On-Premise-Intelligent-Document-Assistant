"""Which model each capability uses: the admin's choice, else the default.

EMBED: one model for the whole cluster, or vectors could not be compared. The default is
FILEMIND_EMBEDDING_MODEL. GENERATE: by default each worker answers with its own model, so a
stronger GPU can run a bigger one; an admin can make every worker use one tag instead.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Capability, ModelConfig

CONFIGURABLE = (Capability.EMBED, Capability.GENERATE)


def chosen(session: Session, capability: Capability) -> str | None:
    return session.scalar(select(ModelConfig.tag).where(ModelConfig.capability == capability))


def default(capability: Capability) -> str | None:
    return get_settings().embedding_model if capability == Capability.EMBED else None


def embedding_model(session: Session) -> str:
    return chosen(session, Capability.EMBED) or get_settings().embedding_model


def generation_model(session: Session) -> str | None:
    """None: each worker uses its own model."""
    return chosen(session, Capability.GENERATE)
