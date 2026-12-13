from dataclasses import asdict

from fastapi import APIRouter

from app import model_tags, retrieval
from app.api.deps import CurrentUser, SettingsDep
from app.db import SessionDep
from app.schemas import SearchHit, SearchIn, SearchOut

router = APIRouter(prefix="/api/search", tags=["search"])


@router.post("")
def search(
    body: SearchIn, user: CurrentUser, session: SessionDep, settings: SettingsDep
) -> SearchOut:
    """Find the passages of your documents that best match a question."""
    vector = retrieval.embed_query(session, settings, body.query)
    hits = retrieval.search(
        session,
        user.id,
        body.query,
        vector,
        model=model_tags.embedding_model(session),
        top_k=body.top_k,
    )
    return SearchOut(
        mode="hybrid" if vector else "keyword",
        hits=[SearchHit(**asdict(h)) for h in hits],
    )
