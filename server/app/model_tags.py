"""Which chat model answers: the admin's choice, else each worker's own.

By default each worker answers with its own model, so a stronger GPU can run a bigger one;
an admin can make every worker use one tag instead. The embedding model is not here: it is
FILEMIND_EMBEDDING_MODEL, because changing it re-embeds every document and must be the same
on every worker, so it changes with a restart, not a click.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Capability, ModelConfig

CONFIGURABLE = (Capability.GENERATE,)
CHAT = (Capability.GENERATE, Capability.SUMMARIZE)  # both run the chat model


def chosen(session: Session, capability: Capability) -> str | None:
    return session.scalar(select(ModelConfig.tag).where(ModelConfig.capability == capability))


def generation_model(session: Session) -> str | None:
    """None: each worker uses its own model."""
    return chosen(session, Capability.GENERATE)


def required(session: Session) -> dict[Capability, str]:
    """The model each capability's tasks must run with. A capability not listed takes any."""
    needs = {Capability.EMBED: get_settings().embedding_model}
    if model := generation_model(session):
        needs.update(dict.fromkeys(CHAT, model))
    return needs
