from datetime import timedelta

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, create_engine, select

from src.api import router as api_router
from src.database import db
from src.main import app
from src.services import ytmusic as ytmusic_service


class FakeYTMusic:
    def __init__(self):
        self.songs = {
            "vid_rock_1": {
                "playabilityStatus": {"status": "OK"},
                "videoDetails": {
                    "videoId": "vid_rock_1",
                    "title": "Everlong",
                    "author": "Foo Fighters",
                    "channelId": "chan_ff",
                    "lengthSeconds": "250",
                    "viewCount": "5000000",
                    "isLiveContent": False,
                },
                "microformat": {
                    "microformatDataRenderer": {"uploadDate": "1997-05-20"}
                },
            },
            "vid_rock_1_mv": {
                "playabilityStatus": {"status": "OK"},
                "videoDetails": {
                    "videoId": "vid_rock_1_mv",
                    "title": "Everlong",
                    "author": "Foo Fighters",
                    "channelId": "chan_ff",
                    "lengthSeconds": "252",
                    "viewCount": "9000000",
                    "isLiveContent": False,
                },
                "microformat": {
                    "microformatDataRenderer": {"uploadDate": "1997-05-20"}
                },
            },
            "vid_chill_1": {
                "playabilityStatus": {"status": "OK"},
                "videoDetails": {
                    "videoId": "vid_chill_1",
                    "title": "Midnight Drift",
                    "author": "LoFi Beats",
                    "channelId": "chan_lofi",
                    "lengthSeconds": "150",
                    "viewCount": "50000",
                    "isLiveContent": False,
                },
                "microformat": {
                    "microformatDataRenderer": {"uploadDate": "2023-08-10"}
                },
            },
        }

    def get_song(self, video_id: str) -> dict:
        return self.songs[video_id]


@pytest.fixture()
def test_session(monkeypatch):
    test_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    db.create_db_and_tables(test_engine)

    def _override_session():
        with Session(test_engine) as session:
            yield session

    monkeypatch.setattr(db, "engine", test_engine)
    monkeypatch.setattr(api_router, "engine", test_engine)
    app.dependency_overrides[db.get_session] = _override_session

    with Session(test_engine) as session:
        yield session

    app.dependency_overrides.clear()


def _seed_sample_tracks(session: Session, monkeypatch):
    fake_client = FakeYTMusic()
    votes_map = {
        "vid_rock_1": {
            "like_count": 950,
            "dislike_count": 50,
            "like_ratio": 0.95,
            "view_count": 5_000_000,
        },
        "vid_rock_1_mv": {
            "like_count": 960,
            "dislike_count": 40,
            "like_ratio": 0.96,
            "view_count": 9_000_000,
        },
        "vid_chill_1": {
            "like_count": 700,
            "dislike_count": 300,
            "like_ratio": 0.70,
            "view_count": 50_000,
        },
    }
    monkeypatch.setattr(
        ytmusic_service,
        "fetch_video_votes",
        lambda vid: votes_map[vid],
    )

    tracks = [
        {
            "videoId": "vid_rock_1",
            "title": "Everlong",
            "artists": [{"name": "Foo Fighters", "id": "chan_ff"}],
            "videoType": "MUSIC_VIDEO_TYPE_ATV",
            "isExplicit": False,
            "_genres": ["rock"],
        },
        {
            "videoId": "vid_rock_1_mv",
            "title": "Everlong",
            "artists": [{"name": "Foo Fighters", "id": "chan_ff"}],
            "videoType": "MUSIC_VIDEO_TYPE_OMV",
            "isExplicit": False,
            "_genres": ["rock"],
        },
        {
            "videoId": "vid_chill_1",
            "title": "Midnight Drift",
            "artists": [{"name": "LoFi Beats", "id": "chan_lofi"}],
            "videoType": "MUSIC_VIDEO_TYPE_ATV",
            "isExplicit": True,
            "_genres": ["chill"],
        },
    ]

    return ytmusic_service.ingest_tracks(
        session,
        tracks,
        ytmusic=fake_client,
        fetch_ratings=True,
        max_workers=1,
    )


def test_ingest_deduplicates_song_across_video_versions(test_session, monkeypatch):
    result = _seed_sample_tracks(test_session, monkeypatch)
    assert result["added"] == 3

    songs = test_session.exec(select(db.Song)).all()
    videos = test_session.exec(select(db.Video)).all()
    assert len(songs) == 2
    assert len(videos) == 3


def test_random_filters_and_permanent_exclusion(test_session, monkeypatch):
    _seed_sample_tracks(test_session, monkeypatch)
    client = TestClient(app)

    # Filter by genre + min_like_ratio + year
    res = client.get(
        "/api/random",
        params={
            "installation_id": "inst-1",
            "genres": "rock",
            "min_like_ratio": 0.9,
            "max_year": 2000,
            "auto_seed": False,
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["title"] == "Everlong"
    assert data["like_ratio"] >= 0.9

    # Permanently exclude Everlong (blocks both official_audio and music_video versions)
    excl = client.post(
        "/api/exclude",
        json={"installation_id": "inst-1", "song_id": data["song_id"]},
    )
    assert excl.status_code == 200

    # Even with history_days=0, excluded song is never returned again
    res_after = client.get(
        "/api/random",
        params={
            "installation_id": "inst-1",
            "genres": "rock",
            "history_days": 0,
            "auto_seed": False,
        },
    )
    assert res_after.status_code == 404

    # Verify excluded list and restore
    listed = client.get("/api/excluded", params={"installation_id": "inst-1"})
    assert listed.status_code == 200
    assert len(listed.json()["items"]) == 1

    removed = client.delete(
        f"/api/excluded/{data['song_id']}",
        params={"installation_id": "inst-1"},
    )
    assert removed.status_code == 200
    assert removed.json()["removed"] is True


def test_exclude_explicit_and_history_cleanup(test_session, monkeypatch):
    _seed_sample_tracks(test_session, monkeypatch)
    client = TestClient(app)

    # Explicit chill track should be filtered out when exclude_explicit=true
    res = client.get(
        "/api/random",
        params={
            "installation_id": "inst-2",
            "genres": "chill",
            "exclude_explicit": True,
            "auto_seed": False,
        },
    )
    assert res.status_code == 404

    # Old history entry gets cleaned up via bulk delete
    video = test_session.exec(select(db.Video)).first()
    test_session.add(
        db.SelectionHistory(
            installation_id="inst-2",
            song_id=video.song_id,
            video_id=video.id,
            selected_at=db.utcnow() - timedelta(days=45),
        )
    )
    test_session.commit()

    cleanup = client.post("/api/history/cleanup", params={"history_days": 30})
    assert cleanup.status_code == 200
    assert cleanup.json()["deleted"] == 1


def test_kpop_genre_matching_does_not_match_generic_pop():
    moods = [
        {"title": "Pop", "params": "p_pop"},
        {"title": "K-Pop", "params": "p_kpop"},
        {"title": "J-Pop", "params": "p_jpop"},
    ]
    matched = ytmusic_service._match_moods_for_genre(moods, "k-pop")
    assert [m["title"] for m in matched] == ["K-Pop"]

    matched_no_hyphen = ytmusic_service._match_moods_for_genre(moods, "kpop")
    assert [m["title"] for m in matched_no_hyphen] == ["K-Pop"]

    # If K-Pop isn't in mood list, it must NOT fall back to generic "Pop"
    only_pop = [{"title": "Pop", "params": "p_pop"}]
    assert ytmusic_service._match_moods_for_genre(only_pop, "k-pop") == []
