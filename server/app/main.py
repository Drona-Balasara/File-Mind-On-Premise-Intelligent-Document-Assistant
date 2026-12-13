from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import pipeline
from app.api import admin, auth, documents, queries, search, worker
from app.core.config import get_settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # A failed statement's error, which reaches the log, would otherwise quote its values:
    # document text, questions, password and token hashes.
    engine = create_engine(get_settings().database_url, pool_pre_ping=True, hide_parameters=True)
    app.state.sessionmaker = sessionmaker(engine, expire_on_commit=False)
    with app.state.sessionmaker() as session:
        # Documents from before embeddings, failed batches, or a new embedding model.
        pipeline.queue_missing_embeddings(session)
        session.commit()
    yield
    engine.dispose()


app = FastAPI(title="File Mind Main Server", version="0.10.0", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(worker.router)
app.include_router(documents.router)
app.include_router(search.router)
app.include_router(queries.router)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
