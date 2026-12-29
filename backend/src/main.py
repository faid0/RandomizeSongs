from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlmodel import Session

from src.api.router import router
from src.database.db import cleanup_history, create_db_and_tables, engine


# --------------------------------------------------
# App lifecycle
# --------------------------------------------------

@asynccontextmanager
async def lifespan(_app: FastAPI):
    create_db_and_tables()
    with Session(engine) as session:
        cleanup_history(session, history_days=30)
    yield


# --------------------------------------------------
# App initialization
# --------------------------------------------------

app = FastAPI(
    title="RandomizeSongs API",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=(
        r"^(https://music\.youtube\.com"
        r"|http://(localhost|127\.0\.0\.1)(:\d+)?"
        r"|(chrome|moz)-extension://.*)$"
    ),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
async def root():
    return {"message": "RandomizeSongs API is running"}


app.include_router(router)
