from datetime import date, datetime, timedelta, timezone
import os
from pathlib import Path
import random
import re

from sqlalchemy import Index, delete, event, func, text
from sqlmodel import (
    Field,
    Session,
    SQLModel,
    create_engine,
    select,
)


# --------------------------------------------------
# Configuration
# --------------------------------------------------

BACKEND_DIR = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = BACKEND_DIR / "random_music.db"
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{DEFAULT_DB_PATH}")

connect_args = (
    {"check_same_thread": False}
    if DATABASE_URL.startswith("sqlite")
    else {}
)

engine = create_engine(
    DATABASE_URL,
    connect_args=connect_args,
)


@event.listens_for(engine, "connect")
def _set_sqlite_pragmas(dbapi_connection, _connection_record):
    if not DATABASE_URL.startswith("sqlite"):
        return
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.close()


def utcnow() -> datetime:
    # Return timezone-aware UTC timestamps (required by SQLModel >= 0.0.58).
    return datetime.now(timezone.utc)


def normalize_text(value: str) -> str:
    cleaned = re.sub(r"\s+", " ", value.strip().lower())
    return cleaned


def genre_key(value: str) -> str:
    # Normalize punctuation/spaces so "k-pop", "kpop", and "k pop" match each other.
    lowered = value.strip().lower().replace("&", "n")
    return re.sub(r"[^a-z0-9]+", "", lowered)


def _ensure_sqlite_columns(target_engine=engine) -> None:
    # Lightweight additive migration for existing local SQLite databases.
    if not str(target_engine.url).startswith("sqlite"):
        return

    migrations = {
        "song": [
            ("normalized_title", "TEXT"),
            ("is_explicit", "BOOLEAN"),
        ],
        "video": [
            ("like_count", "INTEGER"),
            ("dislike_count", "INTEGER"),
            ("like_ratio", "REAL"),
        ],
        "videostats": [
            ("like_count", "INTEGER"),
            ("dislike_count", "INTEGER"),
        ],
    }

    with target_engine.begin() as conn:
        for table_name, columns in migrations.items():
            existing = {
                row[1]
                for row in conn.execute(
                    text(f"PRAGMA table_info({table_name})")
                ).fetchall()
            }
            if not existing:
                continue
            for column_name, column_type in columns:
                if column_name not in existing:
                    conn.execute(
                        text(
                            f"ALTER TABLE {table_name} "
                            f"ADD COLUMN {column_name} {column_type}"
                        )
                    )


def create_db_and_tables(target_engine=engine):
    SQLModel.metadata.create_all(target_engine)
    _ensure_sqlite_columns(target_engine)


def get_session():
    with Session(engine) as session:
        yield session


# --------------------------------------------------
# Artists
# --------------------------------------------------

class Artist(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)

    name: str = Field(index=True)
    channel_id: str | None = Field(
        default=None,
        unique=True,
    )


# --------------------------------------------------
# Songs
# --------------------------------------------------

class Song(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)

    title: str = Field(index=True)
    normalized_title: str | None = Field(default=None, index=True)
    duration_seconds: int | None = None
    release_date: date | None = None
    album_name: str | None = None
    thumbnail_url: str | None = None
    is_explicit: bool | None = None

    created_at: datetime = Field(default_factory=utcnow)


# --------------------------------------------------
# Song <-> Artist relationship
# --------------------------------------------------

class SongArtist(SQLModel, table=True):
    song_id: int = Field(
        foreign_key="song.id",
        primary_key=True,
    )

    artist_id: int = Field(
        foreign_key="artist.id",
        primary_key=True,
    )

    role: str = Field(default="primary")


# --------------------------------------------------
# Genres
# --------------------------------------------------

class Genre(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(unique=True, index=True)


class SongGenre(SQLModel, table=True):
    song_id: int = Field(
        foreign_key="song.id",
        primary_key=True,
    )

    genre_id: int = Field(
        foreign_key="genre.id",
        primary_key=True,
    )


# --------------------------------------------------
# YouTube videos
# --------------------------------------------------

class Video(SQLModel, table=True):
    __table_args__ = (
        Index(
            "idx_video_eligibility",
            "verification_status",
            "view_count",
        ),
    )

    id: int | None = Field(default=None, primary_key=True)

    song_id: int = Field(
        foreign_key="song.id",
        index=True,
    )

    youtube_video_id: str = Field(unique=True)

    # official_audio, music_video, lyric_video, ugc
    video_type: str

    # pending, verified, rejected
    verification_status: str = Field(default="pending")

    view_count: int | None = None
    like_count: int | None = None
    dislike_count: int | None = None
    like_ratio: float | None = None
    duration_seconds: int | None = None

    discovered_at: datetime = Field(default_factory=utcnow)
    last_checked_at: datetime | None = None


# --------------------------------------------------
# Historical video statistics
# --------------------------------------------------

class VideoStats(SQLModel, table=True):
    __table_args__ = (
        Index(
            "idx_video_stats_history",
            "video_id",
            "recorded_at",
        ),
    )

    id: int | None = Field(default=None, primary_key=True)

    video_id: int = Field(
        foreign_key="video.id",
    )

    view_count: int
    like_count: int | None = None
    dislike_count: int | None = None
    recorded_at: datetime = Field(default_factory=utcnow)


# --------------------------------------------------
# Selection history
# --------------------------------------------------

class SelectionHistory(SQLModel, table=True):
    __table_args__ = (
        Index(
            "idx_selection_history",
            "installation_id",
            "selected_at",
        ),
        Index(
            "idx_selection_song",
            "song_id",
        ),
    )

    id: int | None = Field(default=None, primary_key=True)

    # Persistent UUID generated by the browser extension.
    installation_id: str

    song_id: int = Field(
        foreign_key="song.id",
    )

    video_id: int = Field(
        foreign_key="video.id",
    )

    selected_at: datetime = Field(default_factory=utcnow)


# --------------------------------------------------
# Permanently excluded songs
# --------------------------------------------------

class ExcludedSong(SQLModel, table=True):
    __table_args__ = (
        Index(
            "idx_excluded_installation_song",
            "installation_id",
            "song_id",
            unique=True,
        ),
    )

    id: int | None = Field(default=None, primary_key=True)

    installation_id: str = Field(index=True)

    song_id: int = Field(
        foreign_key="song.id",
        index=True,
    )

    reason: str | None = None
    excluded_at: datetime = Field(default_factory=utcnow)


# --------------------------------------------------
# Random selection
# --------------------------------------------------

def _build_eligible_video_filters(
    session: Session,
    installation_id: str,
    min_views: int = 10_000,
    max_views: int | None = None,
    min_like_ratio: float | None = None,
    min_duration: int | None = None,
    max_duration: int | None = None,
    min_year: int | None = None,
    max_year: int | None = None,
    genres: list[str] | None = None,
    video_types: list[str] | None = None,
    exclude_explicit: bool = False,
    history_days: int = 1,
):
    allowed_types = video_types or ["official_audio", "music_video"]

    excluded = (
        select(ExcludedSong.id)
        .where(
            ExcludedSong.installation_id == installation_id,
            ExcludedSong.song_id == Video.song_id,
        )
        .exists()
    )

    conditions = [
        Video.verification_status == "verified",
        Video.view_count >= min_views,
        Video.video_type.in_(allowed_types),
        ~excluded,
    ]

    if history_days > 0:
        cutoff = utcnow() - timedelta(days=history_days)
        recently_selected = (
            select(SelectionHistory.id)
            .where(
                SelectionHistory.installation_id == installation_id,
                SelectionHistory.song_id == Video.song_id,
                SelectionHistory.selected_at >= cutoff,
            )
            .exists()
        )
        conditions.append(~recently_selected)

    if max_views is not None:
        conditions.append(Video.view_count <= max_views)

    if min_like_ratio is not None:
        conditions.append(Video.like_ratio >= min_like_ratio)

    if min_duration is not None:
        conditions.append(Video.duration_seconds >= min_duration)

    if max_duration is not None:
        conditions.append(Video.duration_seconds <= max_duration)

    if min_year is not None:
        conditions.append(Song.release_date >= date(min_year, 1, 1))

    if max_year is not None:
        conditions.append(Song.release_date <= date(max_year, 12, 31))

    if exclude_explicit:
        conditions.append(
            (Song.is_explicit == False) | (Song.is_explicit.is_(None))  # noqa: E712
        )

    if genres:
        requested_keys = {
            genre_key(g) for g in genres if g and g.strip()
        }
        requested_raw = {
            normalize_text(g) for g in genres if g and g.strip()
        }
        if requested_keys or requested_raw:
            all_db_genres = session.exec(select(Genre)).all()
            matching_ids = [
                g.id
                for g in all_db_genres
                if g.id is not None
                and (
                    normalize_text(g.name) in requested_raw
                    or genre_key(g.name) in requested_keys
                )
            ]
            if not matching_ids:
                # Force empty match when requested genre isn't in DB yet
                conditions.append(Video.id == -1)
            else:
                genre_match = (
                    select(SongGenre.song_id)
                    .where(
                        SongGenre.song_id == Video.song_id,
                        SongGenre.genre_id.in_(matching_ids),
                    )
                    .exists()
                )
                conditions.append(genre_match)

    return conditions


def count_eligible_songs(
    session: Session,
    installation_id: str,
    min_views: int = 10_000,
    max_views: int | None = None,
    min_like_ratio: float | None = None,
    min_duration: int | None = None,
    max_duration: int | None = None,
    min_year: int | None = None,
    max_year: int | None = None,
    genres: list[str] | None = None,
    video_types: list[str] | None = None,
    exclude_explicit: bool = False,
    history_days: int = 1,
) -> int:
    conditions = _build_eligible_video_filters(
        session=session,
        installation_id=installation_id,
        min_views=min_views,
        max_views=max_views,
        min_like_ratio=min_like_ratio,
        min_duration=min_duration,
        max_duration=max_duration,
        min_year=min_year,
        max_year=max_year,
        genres=genres,
        video_types=video_types,
        exclude_explicit=exclude_explicit,
        history_days=history_days,
    )

    statement = (
        select(func.count(Video.id))
        .join(Song, Song.id == Video.song_id)
        .where(*conditions)
    )
    return session.exec(statement).one()


POPULARITY_TIERS = [
    ("underground", None, 100_000),
    ("hidden_gems", 100_000, 1_000_000),
    ("mid_tier", 1_000_000, 10_000_000),
    ("mainstream", 10_000_000, None),
]

POPULARITY_MODE_WEIGHTS = {
    "balanced": [1.0, 1.0, 1.0, 1.0],
    "hidden_gems": [3.0, 4.0, 1.0, 0.2],
    "underground": [5.0, 2.0, 0.3, 0.05],
    "popular": [0.1, 0.5, 2.0, 4.0],
}


def _tier_condition(low: int | None, high: int | None):
    clauses = []
    if low is not None:
        clauses.append(Video.view_count >= low)
    if high is not None:
        clauses.append(Video.view_count < high)
    return clauses


def get_random_song(
    session: Session,
    installation_id: str,
    min_views: int = 10_000,
    max_views: int | None = None,
    min_like_ratio: float | None = None,
    min_duration: int | None = None,
    max_duration: int | None = None,
    min_year: int | None = None,
    max_year: int | None = None,
    genres: list[str] | None = None,
    video_types: list[str] | None = None,
    exclude_explicit: bool = False,
    history_days: int = 1,
    popularity_mode: str = "balanced",
) -> Video | None:
    conditions = _build_eligible_video_filters(
        session=session,
        installation_id=installation_id,
        min_views=min_views,
        max_views=max_views,
        min_like_ratio=min_like_ratio,
        min_duration=min_duration,
        max_duration=max_duration,
        min_year=min_year,
        max_year=max_year,
        genres=genres,
        video_types=video_types,
        exclude_explicit=exclude_explicit,
        history_days=history_days,
    )

    chosen_conditions = conditions
    total = 0

    # Stratified view-tier sampling keeps high-view hits from drowning out smaller tracks
    weights = POPULARITY_MODE_WEIGHTS.get(popularity_mode)
    if weights is not None:
        non_empty_tiers: list[tuple[list, int, float]] = []
        for (_label, low, high), weight in zip(POPULARITY_TIERS, weights):
            tier_conds = [*conditions, *_tier_condition(low, high)]
            tier_count = session.exec(
                select(func.count(Video.id))
                .join(Song, Song.id == Video.song_id)
                .where(*tier_conds)
            ).one()
            if tier_count > 0:
                non_empty_tiers.append((tier_conds, tier_count, weight))

        if non_empty_tiers:
            selected_tier = random.choices(
                non_empty_tiers,
                weights=[item[2] for item in non_empty_tiers],
                k=1,
            )[0]
            chosen_conditions, total, _ = selected_tier
    else:
        total = session.exec(
            select(func.count(Video.id))
            .join(Song, Song.id == Video.song_id)
            .where(*conditions)
        ).one()

    if total == 0:
        return None

    # Random offset avoids full-table ORDER BY RANDOM() sorting.
    random_offset = random.randint(0, total - 1)
    statement = (
        select(Video)
        .join(Song, Song.id == Video.song_id)
        .where(*chosen_conditions)
        .offset(random_offset)
        .limit(1)
    )

    video = session.exec(statement).first()
    if video is None:
        return None

    history = SelectionHistory(
        installation_id=installation_id,
        song_id=video.song_id,
        video_id=video.id,
    )

    session.add(history)
    session.commit()

    return video


# --------------------------------------------------
# Song exclusions
# --------------------------------------------------

def exclude_song(
    session: Session,
    installation_id: str,
    song_id: int,
    reason: str | None = None,
) -> ExcludedSong:
    existing = session.exec(
        select(ExcludedSong).where(
            ExcludedSong.installation_id == installation_id,
            ExcludedSong.song_id == song_id,
        )
    ).first()

    if existing is not None:
        if reason is not None:
            existing.reason = reason
            session.commit()
        return existing

    entry = ExcludedSong(
        installation_id=installation_id,
        song_id=song_id,
        reason=reason,
    )
    session.add(entry)
    session.commit()
    session.refresh(entry)
    return entry


def unexclude_song(
    session: Session,
    installation_id: str,
    song_id: int,
) -> bool:
    result = session.exec(
        delete(ExcludedSong).where(
            ExcludedSong.installation_id == installation_id,
            ExcludedSong.song_id == song_id,
        )
    )
    session.commit()
    return (result.rowcount or 0) > 0


# --------------------------------------------------
# History cleanup
# --------------------------------------------------

def cleanup_history(
    session: Session,
    history_days: int = 30,
) -> int:
    cutoff = utcnow() - timedelta(days=history_days)

    result = session.exec(
        delete(SelectionHistory).where(
            SelectionHistory.selected_at < cutoff
        )
    )
    session.commit()

    return result.rowcount or 0


def reset_catalog(
    session: Session,
    keep_exclusions: bool = True,
) -> dict[str, int]:
    excluded_song_ids: set[int] = set()
    if keep_exclusions:
        excluded_song_ids = {
            song_id
            for song_id in session.exec(select(ExcludedSong.song_id)).all()
            if song_id is not None
        }
    else:
        session.exec(delete(ExcludedSong))

    session.exec(delete(SelectionHistory))

    if excluded_song_ids:
        videos_to_delete = list(
            session.exec(
                select(Video.id).where(Video.song_id.notin_(excluded_song_ids))
            ).all()
        )
        if videos_to_delete:
            session.exec(
                delete(VideoStats).where(VideoStats.video_id.in_(videos_to_delete))
            )
            session.exec(
                delete(Video).where(Video.id.in_(videos_to_delete))
            )

        session.exec(
            delete(SongGenre).where(SongGenre.song_id.notin_(excluded_song_ids))
        )
        session.exec(
            delete(SongArtist).where(SongArtist.song_id.notin_(excluded_song_ids))
        )
        deleted_songs = (
            session.exec(
                delete(Song).where(Song.id.notin_(excluded_song_ids))
            ).rowcount
            or 0
        )

        # Clean up orphaned genres & artists
        used_genre_ids = set(session.exec(select(SongGenre.genre_id)).all())
        if used_genre_ids:
            session.exec(delete(Genre).where(Genre.id.notin_(used_genre_ids)))
        else:
            session.exec(delete(Genre))

        used_artist_ids = set(session.exec(select(SongArtist.artist_id)).all())
        if used_artist_ids:
            session.exec(delete(Artist).where(Artist.id.notin_(used_artist_ids)))
        else:
            session.exec(delete(Artist))
    else:
        session.exec(delete(VideoStats))
        session.exec(delete(Video))
        session.exec(delete(SongGenre))
        session.exec(delete(SongArtist))
        deleted_songs = session.exec(delete(Song)).rowcount or 0
        session.exec(delete(Genre))
        session.exec(delete(Artist))

    session.commit()

    return {
        "deleted_songs": deleted_songs,
        "kept_excluded": len(excluded_song_ids),
    }


# --------------------------------------------------
# Database initialization
# --------------------------------------------------

if __name__ == "__main__":
    create_db_and_tables()
    print("Database initialized.")
