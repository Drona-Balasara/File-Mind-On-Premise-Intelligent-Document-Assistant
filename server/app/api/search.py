from dataclasses import asdict

from fastapi import APIRouter

from app import retrieval
from app.api.deps import CurrentUser, SettingsDep
from app.db import SessionDep
from app.ratelimit import per_minute
from app.schemas import SearchHit, SearchIn, SearchOut

router = APIRouter(prefix="/api/search", tags=["search"])


@router.post("", dependencies=[per_minute("searches")])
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
        model=settings.embedding_model,
        top_k=body.top_k,
    )
    return SearchOut(
        mode="hybrid" if vector else "keyword",
        hits=[SearchHit(**asdict(h)) for h in hits],
    )
