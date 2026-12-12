from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api import admin, auth, documents, search, worker
from app.core.config import get_settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    engine = create_engine(get_settings().database_url, pool_pre_ping=True)
    app.state.sessionmaker = sessionmaker(engine, expire_on_commit=False)
    yield
    engine.dispose()


app = FastAPI(title="File Mind Main Server", version="0.5.0", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(worker.router)
app.include_router(documents.router)
app.include_router(search.router)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
