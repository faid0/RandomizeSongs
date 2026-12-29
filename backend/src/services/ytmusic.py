from concurrent.futures import ThreadPoolExecutor
from datetime import date
import json
import random
from typing import Any
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from sqlmodel import Session, select
from ytmusicapi import YTMusic

from src.database.db import (
    Artist,
    Genre,
    Song,
    SongArtist,
    SongGenre,
    Video,
    VideoStats,
    genre_key,
    normalize_text,
    utcnow,
)


# --------------------------------------------------
# Client & constants
# --------------------------------------------------

RYD_API_URL = "https://returnyoutubedislikeapi.com/votes"
RYD_TIMEOUT_SECONDS = 4.0

VIDEO_TYPE_MAP = {
    "MUSIC_VIDEO_TYPE_ATV": "official_audio",
    "MUSIC_VIDEO_TYPE_OMV": "music_video",
    "MUSIC_VIDEO_TYPE_OFFICIAL_SOURCE_MUSIC": "official_audio",
}

DEFAULT_GENRES = [
    "pop",
    "rock",
    "hip-hop",
    "chill",
    "indie",
    "electronic",
    "jazz",
    "metal",
    "r&b",
    "lo-fi",
    "classical",
    "latin",
]

_cached_mood_categories: list[dict[str, str]] | None = None


def get_ytmusic() -> YTMusic:
    return YTMusic()


# --------------------------------------------------
# Parsing helpers
# --------------------------------------------------

def map_video_type(
    raw_type: str | None,
    title: str,
    fallback: str = "official_audio",
) -> str:
    if raw_type in VIDEO_TYPE_MAP:
        return VIDEO_TYPE_MAP[raw_type]

    if raw_type == "MUSIC_VIDEO_TYPE_UGC":
        if "lyric" in title.lower():
            return "lyric_video"
        return "ugc"

    return fallback


def parse_view_count(value: Any) -> int | None:
    if value is None:
        return None

    if isinstance(value, int):
        return value

    text = str(value).strip().upper().replace(",", "")
    if not text:
        return None

    # Strip trailing labels like "1.2M views" or "450K plays"
    text = text.split()[0]

    multipliers = {
        "K": 1_000,
        "M": 1_000_000,
        "B": 1_000_000_000,
    }

    suffix = text[-1]
    if suffix in multipliers:
        try:
            return int(float(text[:-1]) * multipliers[suffix])
        except ValueError:
            return None

    try:
        return int(text)
    except ValueError:
        return None


def parse_duration_seconds(
    track: dict[str, Any],
    song_details: dict[str, Any] | None = None,
) -> int | None:
    if song_details:
        length = song_details.get("videoDetails", {}).get("lengthSeconds")
        if length is not None:
            try:
                return int(length)
            except (TypeError, ValueError):
                pass

    if isinstance(track.get("duration_seconds"), int):
        return track["duration_seconds"]

    duration_text = track.get("duration") or track.get("length")
    if isinstance(duration_text, str) and ":" in duration_text:
        parts = duration_text.split(":")
        try:
            total = 0
            for part in parts:
                total = total * 60 + int(part)
            return total
        except ValueError:
            return None

    return None


def parse_release_date(song_details: dict[str, Any] | None) -> date | None:
    if not song_details:
        return None

    microformat = song_details.get("microformat", {}).get(
        "microformatDataRenderer",
        {},
    )
    raw_date = microformat.get("uploadDate") or microformat.get("publishDate")
    if not isinstance(raw_date, str) or len(raw_date) < 10:
        return None

    try:
        return date.fromisoformat(raw_date[:10])
    except ValueError:
        return None


def extract_thumbnail_url(
    track: dict[str, Any],
    song_details: dict[str, Any] | None = None,
) -> str | None:
    thumbnails = track.get("thumbnails") or track.get("thumbnail") or []
    if not thumbnails and song_details:
        thumbnails = (
            song_details.get("videoDetails", {})
            .get("thumbnail", {})
            .get("thumbnails", [])
        )

    if isinstance(thumbnails, list) and thumbnails:
        return thumbnails[-1].get("url")

    return None


def extract_album_name(track: dict[str, Any]) -> str | None:
    album = track.get("album")
    if isinstance(album, dict):
        return album.get("name")
    if isinstance(album, str):
        return album
    return None


def extract_artists(
    track: dict[str, Any],
    song_details: dict[str, Any] | None = None,
) -> list[dict[str, str | None]]:
    artists: list[dict[str, str | None]] = []

    for artist in track.get("artists") or []:
        name = artist.get("name")
        if name:
            artists.append({
                "name": name,
                "channel_id": artist.get("id"),
            })

    if not artists and song_details:
        video_details = song_details.get("videoDetails", {})
        author = video_details.get("author")
        if author:
            artists.append({
                "name": author,
                "channel_id": video_details.get("channelId"),
            })

    return artists


def _extract_chart_items(section: Any) -> list[dict[str, Any]]:
    if isinstance(section, dict):
        items = section.get("items")
        return items if isinstance(items, list) else []

    if isinstance(section, list):
        collected: list[dict[str, Any]] = []
        for entry in section:
            if isinstance(entry, dict) and isinstance(entry.get("items"), list):
                collected.extend(entry["items"])
            elif isinstance(entry, dict) and entry.get("videoId"):
                collected.append(entry)
        return collected

    return []


# --------------------------------------------------
# Return YouTube Dislike ratings
# --------------------------------------------------

def fetch_video_votes(youtube_video_id: str) -> dict[str, int | float | None]:
    query = urlencode({"videoId": youtube_video_id})
    request = Request(
        f"{RYD_API_URL}?{query}",
        headers={"User-Agent": "RandomizeSongs/0.1"},
    )

    try:
        with urlopen(request, timeout=RYD_TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (URLError, TimeoutError, ValueError, OSError):
        return {
            "like_count": None,
            "dislike_count": None,
            "like_ratio": None,
            "view_count": None,
        }

    likes = payload.get("likes")
    dislikes = payload.get("dislikes")
    views = payload.get("viewCount")

    like_count = int(likes) if isinstance(likes, int) and likes >= 0 else None
    dislike_count = (
        int(dislikes) if isinstance(dislikes, int) and dislikes >= 0 else None
    )

    like_ratio: float | None = None
    if like_count is not None and dislike_count is not None:
        total = like_count + dislike_count
        if total > 0:
            like_ratio = round(like_count / total, 4)

    return {
        "like_count": like_count,
        "dislike_count": dislike_count,
        "like_ratio": like_ratio,
        "view_count": int(views) if isinstance(views, int) and views >= 0 else None,
    }


# --------------------------------------------------
# Moods & Genres
# --------------------------------------------------

def get_mood_categories_flat(ytmusic: YTMusic | None = None) -> list[dict[str, str]]:
    global _cached_mood_categories
    if _cached_mood_categories is not None:
        return _cached_mood_categories

    client = ytmusic or get_ytmusic()
    try:
        categories = client.get_mood_categories()
    except Exception:
        return []

    moods: list[dict[str, str]] = []
    for section in categories.values():
        if not isinstance(section, list):
            continue
        for mood in section:
            title = mood.get("title")
            params = mood.get("params")
            if title and params:
                moods.append({"title": title, "params": params})

    _cached_mood_categories = moods
    return moods


def list_available_genres(session: Session) -> list[str]:
    db_genres = {
        name for name in session.exec(select(Genre.name)).all() if name
    }
    mood_genres = {
        normalize_text(m["title"])
        for m in get_mood_categories_flat()
        if m.get("title")
    }

    combined = db_genres | mood_genres | set(DEFAULT_GENRES)
    return sorted(combined)


# --------------------------------------------------
# Discovery via ytmusicapi
# --------------------------------------------------

def _append_candidate(
    candidates: list[dict[str, Any]],
    track: dict[str, Any],
    fallback_type: str,
    genre_tag: str | None = None,
) -> None:
    if not track.get("videoId"):
        return

    entry = dict(track)
    entry["_fallback_type"] = fallback_type
    genres = list(entry.get("_genres") or [])
    if genre_tag:
        normalized = normalize_text(genre_tag)
        if normalized and normalized not in genres:
            genres.append(normalized)
    entry["_genres"] = genres
    candidates.append(entry)


def _fetch_mood_playlist_tracks(
    client: YTMusic,
    mood: dict[str, str],
    limit: int = 30,
) -> list[dict[str, Any]]:
    playlists = client.get_mood_playlists(mood["params"])
    valid_playlists = [p for p in playlists if p.get("playlistId")]
    if not valid_playlists:
        return []

    chosen_playlist = random.choice(valid_playlists)
    playlist = client.get_playlist(chosen_playlist["playlistId"], limit=limit)
    return playlist.get("tracks", [])


def _match_moods_for_genre(
    all_moods: list[dict[str, str]],
    genre_name: str,
) -> list[dict[str, str]]:
    target_key = genre_key(genre_name)
    if not target_key:
        return []

    # 1. Prefer exact canonical match (e.g. "k-pop" / "kpop" -> "K-Pop", NEVER "Pop")
    exact = [
        m for m in all_moods if genre_key(m["title"]) == target_key
    ]
    if exact:
        return exact

    # 2. Match multi-genre titles containing the full requested genre (e.g. "k-pop" in "k-pop & j-pop")
    # Never match a shorter broad title like "pop" inside "k-pop".
    normalized = normalize_text(genre_name)
    contained = [
        m
        for m in all_moods
        if normalized in normalize_text(m["title"])
        and len(target_key) >= 3
    ]
    return contained


DEEP_DISCOVERY_MODIFIERS = [
    "underrated",
    "hidden gems",
    "b-sides",
    "deep cuts",
    "indie",
    "underground",
    "rookie",
    "small artists",
    "lesser known",
    "album tracks",
]


def _fetch_community_playlist_tracks(
    client: YTMusic,
    query: str,
    limit: int = 30,
    prefer_deeper_results: bool = True,
) -> list[dict[str, Any]]:
    playlists = client.search(query, filter="community_playlists", limit=20)
    valid = [p for p in playlists if p.get("browseId") or p.get("playlistId")]
    if not valid:
        return []

    # Skip the top flagship playlists when looking for less-mainstream tracks
    pool = valid[5:] if (prefer_deeper_results and len(valid) > 8) else valid
    chosen = random.choice(pool[:12])
    playlist_id = chosen.get("playlistId") or chosen["browseId"]
    if playlist_id.startswith("VL"):
        playlist_id = playlist_id[2:]

    playlist = client.get_playlist(playlist_id, limit=max(limit, 60))
    tracks = [t for t in (playlist.get("tracks") or []) if t.get("videoId")]
    # Skip the very first few tracks of large playlists (often the biggest singles)
    if prefer_deeper_results and len(tracks) > 15:
        tracks = tracks[5:]
    random.shuffle(tracks)
    return tracks[:limit]


def _fetch_deep_album_search_tracks(
    client: YTMusic,
    query: str,
    limit: int = 20,
) -> list[dict[str, Any]]:
    try:
        albums = client.search(query, filter="albums", limit=20)
    except Exception:
        return []

    valid = [a for a in albums if a.get("browseId")]
    if not valid:
        return []

    pool = valid[4:] if len(valid) > 7 else valid
    chosen_albums = random.sample(pool, k=min(2, len(pool)))
    collected: list[dict[str, Any]] = []

    for album_summary in chosen_albums:
        try:
            album = client.get_album(album_summary["browseId"])
        except Exception:
            continue

        album_tracks = [
            t for t in (album.get("tracks") or []) if t.get("videoId")
        ]
        # Skip track #1 on multi-track albums to favor B-sides
        if len(album_tracks) > 3:
            album_tracks = album_tracks[1:]

        album_title = album.get("title")
        album_thumbnails = album.get("thumbnails") or []
        for track in album_tracks:
            enriched = dict(track)
            if not enriched.get("album") and album_title:
                enriched["album"] = {"name": album_title}
            if not enriched.get("thumbnails") and album_thumbnails:
                enriched["thumbnails"] = album_thumbnails
            collected.append(enriched)

    random.shuffle(collected)
    return collected[:limit]


def _fetch_album_deep_cuts(
    client: YTMusic,
    artist_channel_ids: list[str],
    limit: int = 15,
    explore_related: bool = True,
) -> list[dict[str, Any]]:
    if not artist_channel_ids:
        return []

    tracks: list[dict[str, Any]] = []
    seed_ids = random.sample(
        artist_channel_ids,
        k=min(2, len(artist_channel_ids)),
    )

    for channel_id in seed_ids:
        try:
            artist = client.get_artist(channel_id)
        except Exception:
            continue

        # Hop to a related (often smaller) artist for deeper discovery
        if explore_related:
            related_list = artist.get("related", {}).get("results") or []
            valid_related = [r for r in related_list if r.get("browseId")]
            if valid_related:
                try:
                    related_artist = random.choice(valid_related)
                    artist = client.get_artist(related_artist["browseId"])
                except Exception:
                    pass

        releases = (
            list(artist.get("albums", {}).get("results") or [])
            + list(artist.get("singles", {}).get("results") or [])
        )
        valid_releases = [r for r in releases if r.get("browseId")]
        if not valid_releases:
            continue

        chosen_release = random.choice(valid_releases)
        try:
            album = client.get_album(chosen_release["browseId"])
        except Exception:
            continue

        album_tracks = [
            t for t in (album.get("tracks") or []) if t.get("videoId")
        ]
        # Skip track #1 when an album has multiple tracks to favor B-sides/deep cuts
        if len(album_tracks) > 3:
            album_tracks = album_tracks[1:]

        album_title = album.get("title")
        album_thumbnails = album.get("thumbnails") or []
        for track in album_tracks:
            enriched = dict(track)
            if not enriched.get("album") and album_title:
                enriched["album"] = {"name": album_title}
            if not enriched.get("thumbnails") and album_thumbnails:
                enriched["thumbnails"] = album_thumbnails
            tracks.append(enriched)

        if len(tracks) >= limit:
            break

    random.shuffle(tracks)
    return tracks[:limit]


def _fetch_radio_tracks(
    client: YTMusic,
    seed_video_id: str,
    limit: int = 25,
) -> list[dict[str, Any]]:
    try:
        watch = client.get_watch_playlist(
            videoId=seed_video_id,
            radio=True,
            limit=limit,
        )
    except Exception:
        return []

    tracks = [t for t in (watch.get("tracks") or []) if t.get("videoId")]
    # Favor deeper radio tracks rather than the first couple of popular matches
    return tracks[3:] if len(tracks) > 5 else tracks


def _fetch_genre_playlist_tracks_via_search(
    client: YTMusic,
    genre_name: str,
    limit: int = 30,
    discovery_mode: str = "balanced",
) -> list[dict[str, Any]]:
    target_key = genre_key(genre_name)

    if discovery_mode in ("hidden_gems", "underground"):
        modifier = random.choice(DEEP_DISCOVERY_MODIFIERS)
        community_tracks = _fetch_community_playlist_tracks(
            client,
            f"{genre_name} {modifier}",
            limit=limit,
            prefer_deeper_results=True,
        )
        if community_tracks:
            return community_tracks

    playlists = client.search(genre_name, filter="playlists", limit=15)

    matching_playlists = [
        p
        for p in playlists
        if (p.get("browseId") or p.get("playlistId"))
        and target_key in genre_key(p.get("title", ""))
    ]

    if not matching_playlists:
        matching_playlists = [
            p for p in playlists if (p.get("browseId") or p.get("playlistId"))
        ]

    if not matching_playlists:
        return []

    pool = (
        matching_playlists[2:]
        if (discovery_mode != "popular" and len(matching_playlists) > 4)
        else matching_playlists[:5]
    )
    chosen = random.choice(pool)
    playlist_id = chosen.get("playlistId") or chosen["browseId"]
    if playlist_id.startswith("VL"):
        playlist_id = playlist_id[2:]

    playlist = client.get_playlist(playlist_id, limit=limit)
    return playlist.get("tracks", [])


def discover_tracks(
    ytmusic: YTMusic | None = None,
    query: str | None = None,
    genres: list[str] | None = None,
    country: str = "ZZ",
    limit: int = 20,
    include_moods: bool = True,
    discovery_mode: str = "balanced",
) -> list[dict[str, Any]]:
    client = ytmusic or get_ytmusic()
    candidates: list[dict[str, Any]] = []
    deep_mode = discovery_mode in ("hidden_gems", "underground")

    if query:
        results = client.search(query, filter="songs", limit=limit)
        for item in results:
            _append_candidate(candidates, item, "official_audio", genre_tag=query)
    elif genres:
        requested = [normalize_text(g) for g in genres if g and g.strip()]
        all_moods = get_mood_categories_flat(client)

        for genre_name in requested:
            genre_candidates_before = len(candidates)

            # 1. Community playlists (underrated/b-sides/deep cuts) for non-popular modes
            if discovery_mode != "popular":
                for modifier in random.sample(DEEP_DISCOVERY_MODIFIERS, k=2 if deep_mode else 1):
                    try:
                        community_tracks = _fetch_community_playlist_tracks(
                            client,
                            f"{genre_name} {modifier}",
                            limit=max(limit, 30),
                            prefer_deeper_results=True,
                        )
                        for item in community_tracks:
                            _append_candidate(
                                candidates,
                                item,
                                "official_audio",
                                genre_tag=genre_name,
                            )
                    except Exception:
                        pass

                # Also search deeper albums for non-single album tracks
                try:
                    album_modifier = random.choice(DEEP_DISCOVERY_MODIFIERS)
                    album_tracks = _fetch_deep_album_search_tracks(
                        client,
                        f"{genre_name} {album_modifier}",
                        limit=max(12, limit // 2),
                    )
                    for item in album_tracks:
                        _append_candidate(
                            candidates,
                            item,
                            "official_audio",
                            genre_tag=genre_name,
                        )
                except Exception:
                    pass

            # 2. Official mood/genre playlists (skip in hidden_gems & underground modes)
            if not deep_mode:
                matched_moods = _match_moods_for_genre(all_moods, genre_name)
                if matched_moods:
                    try:
                        tracks = _fetch_mood_playlist_tracks(
                            client,
                            random.choice(matched_moods),
                            limit=max(10, limit // 2) if discovery_mode == "balanced" else max(limit, 30),
                        )
                        for item in tracks:
                            _append_candidate(
                                candidates,
                                item,
                                "official_audio",
                                genre_tag=genre_name,
                            )
                    except Exception:
                        pass

            # 3. Genre playlist search if still short
            if len(candidates) - genre_candidates_before < max(12, limit // max(1, len(requested))):
                try:
                    playlist_tracks = _fetch_genre_playlist_tracks_via_search(
                        client,
                        genre_name,
                        limit=max(limit, 30),
                        discovery_mode=discovery_mode,
                    )
                    for item in playlist_tracks:
                        _append_candidate(
                            candidates,
                            item,
                            "official_audio",
                            genre_tag=genre_name,
                        )
                except Exception:
                    pass

            # 4. Walk into related artists & album deep cuts from discovered tracks
            if discovery_mode != "popular":
                artist_ids = list({
                    artist["id"]
                    for track in candidates[genre_candidates_before:]
                    for artist in (track.get("artists") or [])
                    if artist.get("id")
                })
                deep_cuts = _fetch_album_deep_cuts(
                    client,
                    artist_ids,
                    limit=max(12, limit // 2),
                    explore_related=True,
                )
                for item in deep_cuts:
                    _append_candidate(
                        candidates,
                        item,
                        "official_audio",
                        genre_tag=genre_name,
                    )

            # 5. Last resort: direct song search
            if len(candidates) == genre_candidates_before:
                try:
                    results = client.search(
                        genre_name,
                        filter="songs",
                        limit=max(10, limit // max(1, len(requested))),
                    )
                    for item in results:
                        _append_candidate(
                            candidates,
                            item,
                            "official_audio",
                            genre_tag=genre_name,
                        )
                except Exception:
                    pass
    else:
        # Global discovery: avoid flooding with only Top Charts in balanced/deep modes
        if not deep_mode:
            if discovery_mode == "popular" or random.random() < 0.35:
                try:
                    charts = client.get_charts(country=country)
                    for item in _extract_chart_items(charts.get("songs")):
                        _append_candidate(candidates, item, "official_audio")
                    for item in _extract_chart_items(charts.get("videos")):
                        _append_candidate(candidates, item, "music_video")
                    for item in _extract_chart_items(charts.get("trending")):
                        _append_candidate(candidates, item, "music_video")
                except Exception:
                    pass

        # Pull a random mood/genre playlist
        if include_moods and discovery_mode != "underground":
            try:
                all_moods = get_mood_categories_flat(client)
                if all_moods:
                    chosen_mood = random.choice(all_moods)
                    tracks = _fetch_mood_playlist_tracks(
                        client,
                        chosen_mood,
                        limit=30,
                    )
                    for item in tracks:
                        _append_candidate(
                            candidates,
                            item,
                            "official_audio",
                            genre_tag=chosen_mood["title"],
                        )
            except Exception:
                pass

        # Pull from random community playlists & album deep cuts for genuine variety
        if discovery_mode != "popular":
            try:
                seed_genre = random.choice(DEFAULT_GENRES)
                modifier = random.choice(DEEP_DISCOVERY_MODIFIERS)
                community_tracks = _fetch_community_playlist_tracks(
                    client,
                    f"{seed_genre} {modifier}",
                    limit=30,
                    prefer_deeper_results=True,
                )
                for item in community_tracks:
                    _append_candidate(
                        candidates,
                        item,
                        "official_audio",
                        genre_tag=seed_genre,
                    )
            except Exception:
                pass

            artist_ids = list({
                artist["id"]
                for track in candidates
                for artist in (track.get("artists") or [])
                if artist.get("id")
            })
            deep_cuts = _fetch_album_deep_cuts(
                client,
                artist_ids,
                limit=max(12, limit // 2),
                explore_related=True,
            )
            for item in deep_cuts:
                _append_candidate(candidates, item, "official_audio")

    # Expand with a radio seed in deep modes if we still have few candidates
    if deep_mode and candidates and len(candidates) < limit:
        seed_track = random.choice(candidates)
        seed_genres = list(seed_track.get("_genres") or [])
        for item in _fetch_radio_tracks(client, seed_track["videoId"], limit=20):
            _append_candidate(
                candidates,
                item,
                "official_audio",
                genre_tag=seed_genres[0] if seed_genres else None,
            )

    # Merge duplicate videoIds (preserving all collected genre tags)
    by_video_id: dict[str, dict[str, Any]] = {}
    for track in candidates:
        video_id = track.get("videoId")
        if not video_id:
            continue
        if video_id in by_video_id:
            existing_genres = by_video_id[video_id].setdefault("_genres", [])
            for g in track.get("_genres") or []:
                if g not in existing_genres:
                    existing_genres.append(g)
        else:
            by_video_id[video_id] = track

    unique_tracks = list(by_video_id.values())
    random.shuffle(unique_tracks)
    return unique_tracks[:limit]


# --------------------------------------------------
# Database helpers
# --------------------------------------------------

def get_or_create_artist(
    session: Session,
    name: str,
    channel_id: str | None = None,
) -> Artist:
    artist: Artist | None = None

    if channel_id:
        artist = session.exec(
            select(Artist).where(Artist.channel_id == channel_id)
        ).first()

    if artist is None:
        artist = session.exec(
            select(Artist).where(Artist.name == name)
        ).first()

    if artist is not None:
        if channel_id and artist.channel_id is None:
            artist.channel_id = channel_id
        return artist

    artist = Artist(
        name=name,
        channel_id=channel_id,
    )
    session.add(artist)
    session.flush()
    return artist


def get_or_create_genre(
    session: Session,
    name: str,
) -> Genre:
    normalized = normalize_text(name)
    target_key = genre_key(normalized)

    genre = session.exec(
        select(Genre).where(Genre.name == normalized)
    ).first()
    if genre is not None:
        return genre

    # Reuse canonical match (e.g. "kpop" reuses existing "k-pop")
    for existing in session.exec(select(Genre)).all():
        if genre_key(existing.name) == target_key:
            return existing

    genre = Genre(name=normalized)
    session.add(genre)
    session.flush()
    return genre


def _link_song_genres(
    session: Session,
    song_id: int,
    genre_names: list[str],
) -> None:
    if not genre_names:
        return

    existing_genre_ids = set(
        session.exec(
            select(SongGenre.genre_id).where(SongGenre.song_id == song_id)
        ).all()
    )

    for raw_name in genre_names:
        if not raw_name or not raw_name.strip():
            continue
        genre = get_or_create_genre(session, raw_name)
        if genre.id is None or genre.id in existing_genre_ids:
            continue
        existing_genre_ids.add(genre.id)
        session.add(SongGenre(song_id=song_id, genre_id=genre.id))


def _find_existing_song(
    session: Session,
    title: str,
    primary_artist_name: str | None,
) -> Song | None:
    norm_title = normalize_text(title)
    if not primary_artist_name:
        return None

    statement = (
        select(Song)
        .join(SongArtist, SongArtist.song_id == Song.id)
        .join(Artist, Artist.id == SongArtist.artist_id)
        .where(
            Song.normalized_title == norm_title,
            Artist.name == primary_artist_name,
        )
    )
    return session.exec(statement).first()


# --------------------------------------------------
# Concurrent enrichment & database ingestion
# --------------------------------------------------

def _enrich_single_track(
    track: dict[str, Any],
    client: YTMusic,
    fetch_ratings: bool,
) -> dict[str, Any]:
    youtube_video_id = track.get("videoId")
    song_details: dict[str, Any] | None = None
    votes: dict[str, int | float | None] = {
        "like_count": None,
        "dislike_count": None,
        "like_ratio": None,
        "view_count": None,
    }

    if youtube_video_id:
        try:
            song_details = client.get_song(youtube_video_id)
        except Exception:
            song_details = None

        if fetch_ratings:
            votes = fetch_video_votes(youtube_video_id)

    return {
        "track": track,
        "song_details": song_details,
        "votes": votes,
    }


def ingest_tracks(
    session: Session,
    tracks: list[dict[str, Any]],
    ytmusic: YTMusic | None = None,
    fetch_ratings: bool = True,
    max_workers: int = 5,
) -> dict[str, int]:
    client = ytmusic or get_ytmusic()
    valid_tracks = [t for t in tracks if t.get("videoId")]
    skipped = len(tracks) - len(valid_tracks)

    if not valid_tracks:
        return {"added": 0, "updated": 0, "skipped": skipped}

    # Enrich tracks concurrently over the network, then write to SQLite sequentially
    if max_workers > 1 and len(valid_tracks) > 1:
        with ThreadPoolExecutor(max_workers=min(max_workers, len(valid_tracks))) as pool:
            enriched_list = list(
                pool.map(
                    lambda t: _enrich_single_track(t, client, fetch_ratings),
                    valid_tracks,
                )
            )
    else:
        enriched_list = [
            _enrich_single_track(t, client, fetch_ratings)
            for t in valid_tracks
        ]

    added = 0
    updated = 0

    for item in enriched_list:
        track = item["track"]
        song_details = item["song_details"]
        votes = item["votes"]
        youtube_video_id = track["videoId"]

        video_details = (
            song_details.get("videoDetails", {})
            if isinstance(song_details, dict)
            else {}
        )
        playability_status = (
            song_details.get("playabilityStatus", {}).get("status")
            if isinstance(song_details, dict)
            else None
        )

        is_live = bool(video_details.get("isLiveContent", False))
        is_playable = bool(video_details) and not is_live and (
            playability_status is None or playability_status == "OK"
        )

        verification_status = "verified" if is_playable else "rejected"
        view_count = parse_view_count(
            video_details.get("viewCount")
            or votes.get("view_count")
            or track.get("views")
        )
        like_count = votes.get("like_count")
        dislike_count = votes.get("dislike_count")
        like_ratio = votes.get("like_ratio")
        duration_seconds = parse_duration_seconds(track, song_details)
        genre_tags = list(track.get("_genres") or [])
        now = utcnow()

        try:
            existing_video = session.exec(
                select(Video).where(Video.youtube_video_id == youtube_video_id)
            ).first()

            if existing_video is not None:
                existing_video.verification_status = verification_status
                existing_video.last_checked_at = now
                if view_count is not None:
                    existing_video.view_count = view_count
                if like_count is not None:
                    existing_video.like_count = like_count
                if dislike_count is not None:
                    existing_video.dislike_count = dislike_count
                if like_ratio is not None:
                    existing_video.like_ratio = like_ratio
                if duration_seconds is not None:
                    existing_video.duration_seconds = duration_seconds

                if view_count is not None:
                    session.add(
                        VideoStats(
                            video_id=existing_video.id,
                            view_count=view_count,
                            like_count=like_count,
                            dislike_count=dislike_count,
                            recorded_at=now,
                        )
                    )

                _link_song_genres(session, existing_video.song_id, genre_tags)
                session.commit()
                updated += 1
                continue

            title = track.get("title") or video_details.get("title")
            if not title:
                skipped += 1
                continue

            artists_data = extract_artists(track, song_details)
            primary_artist_name = (
                artists_data[0]["name"] if artists_data else None
            )

            video_type = map_video_type(
                raw_type=track.get("videoType"),
                title=title,
                fallback=track.get("_fallback_type", "official_audio"),
            )

            # Reuse an existing Song row when another video version of the same track is found
            song = _find_existing_song(session, title, primary_artist_name)
            if song is None:
                is_explicit = track.get("isExplicit")
                song = Song(
                    title=title,
                    normalized_title=normalize_text(title),
                    duration_seconds=duration_seconds,
                    release_date=parse_release_date(song_details),
                    album_name=extract_album_name(track),
                    thumbnail_url=extract_thumbnail_url(track, song_details),
                    is_explicit=bool(is_explicit)
                    if is_explicit is not None
                    else None,
                )
                session.add(song)
                session.flush()

                linked_artist_ids: set[int] = set()
                for index, artist_data in enumerate(artists_data):
                    artist = get_or_create_artist(
                        session,
                        name=artist_data["name"],
                        channel_id=artist_data.get("channel_id"),
                    )
                    if artist.id is None or artist.id in linked_artist_ids:
                        continue
                    linked_artist_ids.add(artist.id)

                    session.add(
                        SongArtist(
                            song_id=song.id,
                            artist_id=artist.id,
                            role="primary" if index == 0 else "featured",
                        )
                    )

            _link_song_genres(session, song.id, genre_tags)

            video = Video(
                song_id=song.id,
                youtube_video_id=youtube_video_id,
                video_type=video_type,
                verification_status=verification_status,
                view_count=view_count,
                like_count=like_count,
                dislike_count=dislike_count,
                like_ratio=like_ratio,
                duration_seconds=duration_seconds,
                last_checked_at=now,
            )
            session.add(video)
            session.flush()

            if view_count is not None:
                session.add(
                    VideoStats(
                        video_id=video.id,
                        view_count=view_count,
                        like_count=like_count,
                        dislike_count=dislike_count,
                        recorded_at=now,
                    )
                )

            session.commit()
            added += 1
        except Exception:
            session.rollback()
            skipped += 1

    return {
        "added": added,
        "updated": updated,
        "skipped": skipped,
    }


def ensure_video_in_db(
    session: Session,
    youtube_video_id: str,
    ytmusic: YTMusic | None = None,
) -> Video | None:
    existing = session.exec(
        select(Video).where(Video.youtube_video_id == youtube_video_id)
    ).first()
    if existing is not None:
        return existing

    ingest_tracks(
        session,
        [{"videoId": youtube_video_id, "_fallback_type": "official_audio"}],
        ytmusic=ytmusic,
        fetch_ratings=False,
        max_workers=1,
    )

    return session.exec(
        select(Video).where(Video.youtube_video_id == youtube_video_id)
    ).first()


def sync_catalog(
    session: Session,
    query: str | None = None,
    genres: list[str] | None = None,
    country: str = "ZZ",
    limit: int = 20,
    include_moods: bool = True,
    fetch_ratings: bool = True,
    discovery_mode: str = "balanced",
) -> dict[str, int]:
    client = get_ytmusic()
    tracks = discover_tracks(
        ytmusic=client,
        query=query,
        genres=genres,
        country=country,
        limit=limit,
        include_moods=include_moods,
        discovery_mode=discovery_mode,
    )
    return ingest_tracks(
        session,
        tracks,
        ytmusic=client,
        fetch_ratings=fetch_ratings,
    )
