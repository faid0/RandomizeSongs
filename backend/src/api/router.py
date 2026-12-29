from datetime import date, datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func
from sqlmodel import Session, select

from src.database.db import (
    Artist,
    ExcludedSong,
    Genre,
    SelectionHistory,
    Song,
    SongArtist,
    SongGenre,
    Video,
    cleanup_history,
    count_eligible_songs,
    engine,
    exclude_song,
    get_random_song,
    get_session,
    normalize_text,
    reset_catalog,
    unexclude_song,
)
from src.services.ytmusic import (
    ensure_video_in_db,
    list_available_genres,
    sync_catalog,
)


# --------------------------------------------------
# Router
# --------------------------------------------------

router = APIRouter(prefix="/api", tags=["api"])


# --------------------------------------------------
# Request & response schemas
# --------------------------------------------------

class RandomSongResponse(BaseModel):
    song_id: int
    video_id: int
    youtube_video_id: str
    url: str
    title: str
    artists: list[str]
    genres: list[str]
    album_name: str | None = None
    duration_seconds: int | None = None
    release_date: date | None = None
    thumbnail_url: str | None = None
    video_type: str
    view_count: int | None = None
    like_count: int | None = None
    dislike_count: int | None = None
    like_ratio: float | None = None
    is_explicit: bool | None = None


class SyncResponse(BaseModel):
    added: int
    updated: int
    skipped: int
    total_verified: int


class StatsResponse(BaseModel):
    total_songs: int
    total_artists: int
    total_videos: int
    verified_videos: int
    total_genres: int
    history_entries: int
    excluded_songs: int


class GenresResponse(BaseModel):
    genres: list[str]


class ExcludeRequest(BaseModel):
    installation_id: str
    song_id: int | None = None
    youtube_video_id: str | None = None
    reason: str | None = None


class ExcludedSongItem(BaseModel):
    song_id: int
    title: str
    artists: list[str]
    youtube_video_id: str | None = None
    reason: str | None = None
    excluded_at: datetime


class ExcludedListResponse(BaseModel):
    items: list[ExcludedSongItem]


class UnexcludeResponse(BaseModel):
    removed: bool


class CleanupResponse(BaseModel):
    deleted: int


class ResetCatalogResponse(BaseModel):
    deleted_songs: int
    kept_excluded: int


# --------------------------------------------------
# Helpers
# --------------------------------------------------

def _parse_csv_param(raw: str | None) -> list[str] | None:
    if not raw:
        return None
    items = [part.strip() for part in raw.split(",") if part.strip()]
    return items or None


def _background_sync(
    genres: list[str] | None = None,
    limit: int = 15,
    discovery_mode: str = "balanced",
) -> None:
    with Session(engine) as bg_session:
        try:
            sync_catalog(
                session=bg_session,
                genres=genres,
                limit=limit,
                discovery_mode=discovery_mode,
            )
        except Exception:
            pass


def _resolve_discovery_mode(
    popularity_mode: str,
    max_views: int | None,
) -> str:
    if popularity_mode in ("hidden_gems", "underground", "popular"):
        return popularity_mode
    if max_views is not None:
        return "underground" if max_views <= 250_000 else "hidden_gems"
    return "balanced"


def _build_song_response(
    session: Session,
    video: Video,
) -> RandomSongResponse:
    song = session.get(Song, video.song_id)
    if song is None:
        raise HTTPException(status_code=500, detail="Song record missing for video")

    artist_rows = session.exec(
        select(Artist.name)
        .join(SongArtist, SongArtist.artist_id == Artist.id)
        .where(SongArtist.song_id == song.id)
        .order_by(SongArtist.role.desc())
    ).all()

    genre_rows = session.exec(
        select(Genre.name)
        .join(SongGenre, SongGenre.genre_id == Genre.id)
        .where(SongGenre.song_id == song.id)
        .order_by(Genre.name)
    ).all()

    return RandomSongResponse(
        song_id=song.id,
        video_id=video.id,
        youtube_video_id=video.youtube_video_id,
        url=f"https://music.youtube.com/watch?v={video.youtube_video_id}",
        title=song.title,
        artists=list(artist_rows),
        genres=list(genre_rows),
        album_name=song.album_name,
        duration_seconds=video.duration_seconds or song.duration_seconds,
        release_date=song.release_date,
        thumbnail_url=song.thumbnail_url,
        video_type=video.video_type,
        view_count=video.view_count,
        like_count=video.like_count,
        dislike_count=video.dislike_count,
        like_ratio=video.like_ratio,
        is_explicit=song.is_explicit,
    )


def _count_verified_videos(session: Session) -> int:
    return session.exec(
        select(func.count(Video.id)).where(
            Video.verification_status == "verified"
        )
    ).one()


def _build_excluded_item(
    session: Session,
    entry: ExcludedSong,
) -> ExcludedSongItem | None:
    song = session.get(Song, entry.song_id)
    if song is None:
        return None

    artist_rows = session.exec(
        select(Artist.name)
        .join(SongArtist, SongArtist.artist_id == Artist.id)
        .where(SongArtist.song_id == song.id)
        .order_by(SongArtist.role.desc())
    ).all()

    video = session.exec(
        select(Video).where(Video.song_id == song.id).limit(1)
    ).first()

    return ExcludedSongItem(
        song_id=song.id,
        title=song.title,
        artists=list(artist_rows),
        youtube_video_id=video.youtube_video_id if video else None,
        reason=entry.reason,
        excluded_at=entry.excluded_at,
    )


# --------------------------------------------------
# Endpoints
# --------------------------------------------------

@router.get("/random", response_model=RandomSongResponse)
def random_song(
    background_tasks: BackgroundTasks,
    installation_id: str = Query(default="anonymous"),
    min_views: int = Query(default=10_000, ge=0),
    max_views: int | None = Query(default=None, ge=0),
    min_like_ratio: float | None = Query(default=None, ge=0.0, le=1.0),
    min_duration: int | None = Query(default=None, ge=0),
    max_duration: int | None = Query(default=None, ge=0),
    min_year: int | None = Query(default=None, ge=1900, le=2100),
    max_year: int | None = Query(default=None, ge=1900, le=2100),
    genres: str | None = Query(default=None),
    video_types: str | None = Query(default=None),
    exclude_explicit: bool = Query(default=False),
    history_days: int = Query(default=1, ge=0),
    popularity_mode: str = Query(default="balanced"),
    auto_seed: bool = Query(default=True),
    session: Session = Depends(get_session),
) -> RandomSongResponse:
    genre_list = _parse_csv_param(genres)
    video_type_list = _parse_csv_param(video_types)
    discovery_mode = _resolve_discovery_mode(popularity_mode, max_views)

    filter_kwargs = {
        "installation_id": installation_id,
        "min_views": min_views,
        "max_views": max_views,
        "min_like_ratio": min_like_ratio,
        "min_duration": min_duration,
        "max_duration": max_duration,
        "min_year": min_year,
        "max_year": max_year,
        "genres": genre_list,
        "video_types": video_type_list,
        "exclude_explicit": exclude_explicit,
        "history_days": history_days,
    }

    # In hidden_gems/underground modes, proactively fetch deeper tracks if the low-view pool is empty
    if auto_seed and popularity_mode in ("hidden_gems", "underground"):
        low_cap = 100_000 if popularity_mode == "underground" else 1_000_000
        effective_cap = min(max_views, low_cap) if max_views is not None else low_cap
        low_view_count = count_eligible_songs(
            session=session,
            **{**filter_kwargs, "max_views": effective_cap},
        )
        if low_view_count == 0:
            sync_catalog(
                session=session,
                genres=genre_list,
                limit=20,
                fetch_ratings=True,
                discovery_mode=popularity_mode,
            )

    video = get_random_song(
        session=session,
        popularity_mode=popularity_mode,
        **filter_kwargs,
    )

    # Seed from ytmusicapi automatically if no eligible songs match yet
    if video is None and auto_seed:
        sync_catalog(
            session=session,
            genres=genre_list,
            limit=20,
            fetch_ratings=True,
            discovery_mode=discovery_mode,
        )
        video = get_random_song(
            session=session,
            popularity_mode=popularity_mode,
            **filter_kwargs,
        )

    if video is None:
        raise HTTPException(
            status_code=404,
            detail="No eligible songs match your filters. Try syncing or loosening filters.",
        )

    # Top up in the background if the overall pool OR the <1M view pool is running low
    if auto_seed:
        remaining = count_eligible_songs(session=session, **filter_kwargs)
        low_pool_cap = min(max_views, 1_000_000) if max_views is not None else 1_000_000
        low_remaining = count_eligible_songs(
            session=session,
            **{**filter_kwargs, "max_views": low_pool_cap},
        )
        if remaining < 5:
            background_tasks.add_task(
                _background_sync,
                genre_list,
                15,
                discovery_mode,
            )
        elif popularity_mode in ("balanced", "hidden_gems", "underground") and low_remaining < 5:
            deep_sync_mode = (
                "underground" if popularity_mode == "underground" else "hidden_gems"
            )
            background_tasks.add_task(
                _background_sync,
                genre_list,
                15,
                deep_sync_mode,
            )

    return _build_song_response(session, video)


@router.post("/sync", response_model=SyncResponse)
def sync_songs(
    query: str | None = Query(default=None),
    genres: str | None = Query(default=None),
    country: str = Query(default="ZZ"),
    limit: int = Query(default=20, ge=1, le=100),
    include_moods: bool = Query(default=True),
    fetch_ratings: bool = Query(default=True),
    discovery_mode: str = Query(default="balanced"),
    session: Session = Depends(get_session),
) -> SyncResponse:
    genre_list = _parse_csv_param(genres)

    result = sync_catalog(
        session=session,
        query=query,
        genres=genre_list,
        country=country,
        limit=limit,
        include_moods=include_moods,
        fetch_ratings=fetch_ratings,
        discovery_mode=discovery_mode,
    )

    return SyncResponse(
        added=result["added"],
        updated=result["updated"],
        skipped=result["skipped"],
        total_verified=_count_verified_videos(session),
    )


@router.get("/genres", response_model=GenresResponse)
def get_genres(
    session: Session = Depends(get_session),
) -> GenresResponse:
    return GenresResponse(genres=list_available_genres(session))


@router.post("/exclude", response_model=ExcludedSongItem)
def add_excluded_song(
    payload: ExcludeRequest,
    session: Session = Depends(get_session),
) -> ExcludedSongItem:
    target_song_id = payload.song_id

    if target_song_id is None and payload.youtube_video_id:
        video = ensure_video_in_db(session, payload.youtube_video_id)
        if video is not None:
            target_song_id = video.song_id
        else:
            # Store a minimal placeholder so the video is excluded even if offline
            placeholder_title = f"Excluded ({payload.youtube_video_id})"
            song = Song(
                title=placeholder_title,
                normalized_title=normalize_text(placeholder_title),
            )
            session.add(song)
            session.flush()
            session.add(
                Video(
                    song_id=song.id,
                    youtube_video_id=payload.youtube_video_id,
                    video_type="official_audio",
                    verification_status="rejected",
                )
            )
            session.commit()
            target_song_id = song.id

    if target_song_id is None:
        raise HTTPException(
            status_code=400,
            detail="Provide either song_id or youtube_video_id.",
        )

    if session.get(Song, target_song_id) is None:
        raise HTTPException(status_code=404, detail="Song not found.")

    entry = exclude_song(
        session=session,
        installation_id=payload.installation_id,
        song_id=target_song_id,
        reason=payload.reason,
    )

    item = _build_excluded_item(session, entry)
    if item is None:
        raise HTTPException(status_code=500, detail="Failed to build excluded song item")
    return item


@router.get("/excluded", response_model=ExcludedListResponse)
def list_excluded_songs(
    installation_id: str = Query(default="anonymous"),
    session: Session = Depends(get_session),
) -> ExcludedListResponse:
    entries = session.exec(
        select(ExcludedSong)
        .where(ExcludedSong.installation_id == installation_id)
        .order_by(ExcludedSong.excluded_at.desc())
    ).all()

    items = [
        item
        for entry in entries
        if (item := _build_excluded_item(session, entry)) is not None
    ]
    return ExcludedListResponse(items=items)


@router.delete("/excluded/{song_id}", response_model=UnexcludeResponse)
def remove_excluded_song(
    song_id: int,
    installation_id: str = Query(default="anonymous"),
    session: Session = Depends(get_session),
) -> UnexcludeResponse:
    removed = unexclude_song(
        session=session,
        installation_id=installation_id,
        song_id=song_id,
    )
    return UnexcludeResponse(removed=removed)


@router.get("/stats", response_model=StatsResponse)
def get_stats(
    installation_id: str | None = Query(default=None),
    session: Session = Depends(get_session),
) -> StatsResponse:
    excluded_query = select(func.count(ExcludedSong.id))
    if installation_id:
        excluded_query = excluded_query.where(
            ExcludedSong.installation_id == installation_id
        )

    return StatsResponse(
        total_songs=session.exec(select(func.count(Song.id))).one(),
        total_artists=session.exec(select(func.count(Artist.id))).one(),
        total_videos=session.exec(select(func.count(Video.id))).one(),
        verified_videos=_count_verified_videos(session),
        total_genres=session.exec(select(func.count(Genre.id))).one(),
        history_entries=session.exec(
            select(func.count(SelectionHistory.id))
        ).one(),
        excluded_songs=session.exec(excluded_query).one(),
    )


@router.post("/history/cleanup", response_model=CleanupResponse)
def cleanup_selection_history(
    history_days: int = Query(default=30, ge=0),
    session: Session = Depends(get_session),
) -> CleanupResponse:
    deleted = cleanup_history(session=session, history_days=history_days)
    return CleanupResponse(deleted=deleted)


@router.post("/catalog/reset", response_model=ResetCatalogResponse)
def reset_song_catalog(
    keep_exclusions: bool = Query(default=True),
    session: Session = Depends(get_session),
) -> ResetCatalogResponse:
    result = reset_catalog(session=session, keep_exclusions=keep_exclusions)
    return ResetCatalogResponse(
        deleted_songs=result["deleted_songs"],
        kept_excluded=result["kept_excluded"],
    )
