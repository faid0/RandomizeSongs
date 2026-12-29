from fastapi import APIRouter, FastAPI

app = FastAPI()


@app.get("/")
async def root():
    return {"message": "Hello World"}

# make all following run under /api
router = APIRouter(prefix="/api", tags=["api"])

app.include_router(router)

@router.get("/random")
async def random_song():
    # Implement your logic to return a random song here
    return {"song": "Random Song Title"}