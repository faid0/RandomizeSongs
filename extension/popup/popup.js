const api = typeof browser !== 'undefined' ? browser : chrome;

const DEFAULT_SETTINGS = {
    backendUrl: 'http://localhost:8000',
    autoContinue: true,
    popularityMode: 'balanced',
    genres: [],
    minViews: 10000,
    maxViews: null,
    minLikeRatio: null,
    minDuration: null,
    maxDuration: null,
    minYear: null,
    maxYear: null,
    videoTypes: ['official_audio', 'music_video'],
    excludeExplicit: false,
    historyDays: 1,
};

const FALLBACK_GENRES = [
    'pop',
    'rock',
    'hip-hop',
    'chill',
    'indie',
    'electronic',
    'jazz',
    'metal',
    'r&b',
    'lo-fi',
];

// elements
const tabButtons = document.querySelectorAll('.tab-btn');
const tabPanels = document.querySelectorAll('.tab-panel');
const sessionBadge = document.getElementById('session-badge');
const excludedCountEl = document.getElementById('excluded-count');

const randomizeBtn = document.getElementById('randomize-btn');
const excludeCurrentBtn = document.getElementById('exclude-current-btn');
const stopSessionBtn = document.getElementById('stop-session-btn');
const syncBtn = document.getElementById('sync-btn');
const resetCatalogBtn = document.getElementById('reset-catalog-btn');
const autoContinueToggle = document.getElementById('auto-continue-toggle');

const lastSongBox = document.getElementById('last-song');
const songTitleEl = document.getElementById('song-title');
const songArtistsEl = document.getElementById('song-artists');
const songMetaEl = document.getElementById('song-meta');
const statsTextEl = document.getElementById('stats-text');
const statusTextEl = document.getElementById('status-text');

const popularityModeSelect = document.getElementById('popularity-mode-select');
const genresInput = document.getElementById('genres-input');
const genreChipsEl = document.getElementById('genre-chips');
const minViewsInput = document.getElementById('min-views-input');
const maxViewsInput = document.getElementById('max-views-input');
const minLikeRatioInput = document.getElementById('min-like-ratio-input');
const historyDaysInput = document.getElementById('history-days-input');
const minDurationInput = document.getElementById('min-duration-input');
const maxDurationInput = document.getElementById('max-duration-input');
const minYearInput = document.getElementById('min-year-input');
const maxYearInput = document.getElementById('max-year-input');
const typeOfficialAudio = document.getElementById('type-official-audio');
const typeMusicVideo = document.getElementById('type-music-video');
const typeLyricVideo = document.getElementById('type-lyric-video');
const excludeExplicitToggle = document.getElementById('exclude-explicit-toggle');
const backendUrlInput = document.getElementById('backend-url-input');
const saveFiltersBtn = document.getElementById('save-filters-btn');
const resetFiltersBtn = document.getElementById('reset-filters-btn');

const excludedListEl = document.getElementById('excluded-list');

let availableGenres = [...FALLBACK_GENRES];

function setStatus(message, isError = false) {
    statusTextEl.textContent = message;
    statusTextEl.classList.toggle('error', isError);
}

function setLoading(isLoading) {
    randomizeBtn.disabled = isLoading;
    excludeCurrentBtn.disabled = isLoading;
    syncBtn.disabled = isLoading;
    resetCatalogBtn.disabled = isLoading;
}

function parseOptionalInt(inputEl) {
    const raw = inputEl.value.trim();
    if (!raw) {
        return null;
    }
    const parsed = Number.parseInt(raw, 10);
    return Number.isNaN(parsed) ? null : parsed;
}

function parseGenresInput() {
    return genresInput.value
        .split(',')
        .map((g) => g.trim().toLowerCase())
        .filter(Boolean);
}

function formatNumber(num) {
    if (num === null || num === undefined) {
        return null;
    }
    if (num >= 1_000_000) {
        return `${(num / 1_000_000).toFixed(1)}M`;
    }
    if (num >= 1_000) {
        return `${(num / 1_000).toFixed(1)}K`;
    }
    return String(num);
}

function renderLastSong(song) {
    if (!song) {
        return;
    }

    songTitleEl.textContent = song.title;
    songArtistsEl.textContent = song.artists?.length ? song.artists.join(', ') : 'Unknown artist';

    const metaParts = [];
    if (song.view_count !== null && song.view_count !== undefined) {
        metaParts.push(`${formatNumber(song.view_count)} views`);
    }
    if (song.like_ratio !== null && song.like_ratio !== undefined) {
        metaParts.push(`${Math.round(song.like_ratio * 100)}% likes`);
    }
    if (song.genres?.length) {
        metaParts.push(song.genres.join(', '));
    }
    songMetaEl.textContent = metaParts.join(' • ');

    lastSongBox.classList.remove('hidden');
}

function updateSessionIndicators(isActive, autoContinue) {
    const running = Boolean(isActive && autoContinue);
    sessionBadge.classList.toggle('hidden', !running);
    stopSessionBtn.classList.toggle('hidden', !running);
}

function renderGenreChips() {
    const selected = new Set(parseGenresInput());
    genreChipsEl.textContent = '';

    for (const genre of availableGenres.slice(0, 24)) {
        const chip = document.createElement('button');
        chip.type = 'button';
        chip.className = `chip${selected.has(genre) ? ' selected' : ''}`;
        chip.textContent = genre;

        chip.addEventListener('click', () => {
            const current = new Set(parseGenresInput());
            if (current.has(genre)) {
                current.delete(genre);
            } else {
                current.add(genre);
            }
            genresInput.value = Array.from(current).join(', ');
            renderGenreChips();
        });

        genreChipsEl.appendChild(chip);
    }
}

function populateFilterForm(settings) {
    autoContinueToggle.checked = settings.autoContinue !== false;
    popularityModeSelect.value = settings.popularityMode || DEFAULT_SETTINGS.popularityMode;
    genresInput.value = (settings.genres || []).join(', ');
    minViewsInput.value = settings.minViews ?? '';
    maxViewsInput.value = settings.maxViews ?? '';
    minLikeRatioInput.value =
        settings.minLikeRatio !== null && settings.minLikeRatio !== undefined
            ? Math.round(settings.minLikeRatio * 100)
            : '';
    historyDaysInput.value = settings.historyDays ?? '';
    minDurationInput.value = settings.minDuration ?? '';
    maxDurationInput.value = settings.maxDuration ?? '';
    minYearInput.value = settings.minYear ?? '';
    maxYearInput.value = settings.maxYear ?? '';

    const videoTypes = new Set(settings.videoTypes || DEFAULT_SETTINGS.videoTypes);
    typeOfficialAudio.checked = videoTypes.has('official_audio');
    typeMusicVideo.checked = videoTypes.has('music_video');
    typeLyricVideo.checked = videoTypes.has('lyric_video');

    excludeExplicitToggle.checked = Boolean(settings.excludeExplicit);
    backendUrlInput.value = settings.backendUrl || DEFAULT_SETTINGS.backendUrl;

    renderGenreChips();
}

function collectFilterForm() {
    const videoTypes = [];
    if (typeOfficialAudio.checked) {
        videoTypes.push('official_audio');
    }
    if (typeMusicVideo.checked) {
        videoTypes.push('music_video');
    }
    if (typeLyricVideo.checked) {
        videoTypes.push('lyric_video');
    }

    const likePercent = parseOptionalInt(minLikeRatioInput);
    const minLikeRatio =
        likePercent !== null ? Math.min(100, Math.max(0, likePercent)) / 100 : null;

    return {
        backendUrl: backendUrlInput.value.trim() || DEFAULT_SETTINGS.backendUrl,
        autoContinue: autoContinueToggle.checked,
        popularityMode: popularityModeSelect.value || DEFAULT_SETTINGS.popularityMode,
        genres: parseGenresInput(),
        minViews: parseOptionalInt(minViewsInput) ?? 0,
        maxViews: parseOptionalInt(maxViewsInput),
        minLikeRatio,
        minDuration: parseOptionalInt(minDurationInput),
        maxDuration: parseOptionalInt(maxDurationInput),
        minYear: parseOptionalInt(minYearInput),
        maxYear: parseOptionalInt(maxYearInput),
        videoTypes: videoTypes.length > 0 ? videoTypes : ['official_audio', 'music_video'],
        excludeExplicit: excludeExplicitToggle.checked,
        historyDays: parseOptionalInt(historyDaysInput) ?? 0,
    };
}

async function saveSettings(newSettings) {
    await api.storage.local.set({ settings: newSettings });
}

async function refreshStats() {
    const response = await api.runtime.sendMessage({ action: 'stats' });
    if (response?.ok) {
        const { verified_videos: verified, total_songs: songs, excluded_songs: excluded } = response.stats;
        statsTextEl.textContent = `Catalog: ${verified} verified / ${songs} songs`;
        excludedCountEl.textContent = `(${excluded})`;
    } else {
        statsTextEl.textContent = 'Backend offline (will auto-start if installed)';
    }
}

async function loadExcludedList() {
    excludedListEl.textContent = '';

    const response = await api.runtime.sendMessage({ action: 'getExcluded' });
    if (!response?.ok) {
        const msg = document.createElement('p');
        msg.className = 'subtitle';
        msg.textContent = response?.error || 'Could not load excluded songs.';
        excludedListEl.appendChild(msg);
        return;
    }

    const items = response.items || [];
    excludedCountEl.textContent = `(${items.length})`;

    if (items.length === 0) {
        const empty = document.createElement('p');
        empty.className = 'subtitle';
        empty.textContent = 'No excluded songs yet.';
        excludedListEl.appendChild(empty);
        return;
    }

    for (const item of items) {
        const row = document.createElement('div');
        row.className = 'excluded-item';

        const info = document.createElement('div');
        info.className = 'excluded-info';

        const title = document.createElement('span');
        title.className = 'excluded-title';
        title.textContent = item.title;

        const artists = document.createElement('span');
        artists.className = 'excluded-artists';
        artists.textContent = item.artists?.length ? item.artists.join(', ') : 'Unknown artist';

        info.appendChild(title);
        info.appendChild(artists);

        const restoreBtn = document.createElement('button');
        restoreBtn.type = 'button';
        restoreBtn.className = 'restore-btn';
        restoreBtn.textContent = 'Restore';

        restoreBtn.addEventListener('click', async () => {
            restoreBtn.disabled = true;
            const res = await api.runtime.sendMessage({
                action: 'unexclude',
                songId: item.song_id,
            });
            if (res?.ok) {
                setStatus(`Restored "${item.title}"`);
                await loadExcludedList();
                await refreshStats();
            } else {
                setStatus(res?.error || 'Failed to restore song', true);
                restoreBtn.disabled = false;
            }
        });

        row.appendChild(info);
        row.appendChild(restoreBtn);
        excludedListEl.appendChild(row);
    }
}

async function loadInitialState() {
    const data = await api.storage.local.get([
        'settings',
        'lastSong',
        'randomSessionActive',
    ]);

    const settings = {
        ...DEFAULT_SETTINGS,
        ...(data.settings || {}),
    };

    populateFilterForm(settings);
    updateSessionIndicators(data.randomSessionActive, settings.autoContinue);

    if (data.lastSong) {
        renderLastSong(data.lastSong);
    }

    await refreshStats();

    const genreRes = await api.runtime.sendMessage({ action: 'genres' });
    if (genreRes?.ok && Array.isArray(genreRes.genres) && genreRes.genres.length > 0) {
        availableGenres = genreRes.genres;
        renderGenreChips();
    }
}

// tab switching
for (const btn of tabButtons) {
    btn.addEventListener('click', () => {
        const target = btn.dataset.tab;
        for (const b of tabButtons) {
            b.classList.toggle('active', b === btn);
        }
        for (const panel of tabPanels) {
            panel.classList.toggle('active', panel.id === `tab-${target}`);
        }
        if (target === 'excluded') {
            loadExcludedList();
        }
    });
}

// main actions
randomizeBtn.addEventListener('click', async () => {
    setLoading(true);
    setStatus('Picking a random song...');

    try {
        const response = await api.runtime.sendMessage({ action: 'randomize' });
        if (!response?.ok) {
            setStatus(response?.error || 'Failed to pick a song', true);
            return;
        }

        renderLastSong(response.song);
        updateSessionIndicators(true, autoContinueToggle.checked);
        setStatus('Playing now!');
        await refreshStats();
    } catch (error) {
        setStatus(error.message || 'Failed to pick a song', true);
    } finally {
        setLoading(false);
    }
});

excludeCurrentBtn.addEventListener('click', async () => {
    setLoading(true);
    setStatus('Excluding song & picking next...');

    try {
        const response = await api.runtime.sendMessage({
            action: 'exclude',
            playNext: true,
        });
        if (!response?.ok) {
            setStatus(response?.error || 'Failed to exclude song', true);
            return;
        }

        if (response.nextSong) {
            renderLastSong(response.nextSong);
        }
        setStatus(`Excluded "${response.excluded.title}"`);
        await refreshStats();
    } catch (error) {
        setStatus(error.message || 'Failed to exclude song', true);
    } finally {
        setLoading(false);
    }
});

autoContinueToggle.addEventListener('change', async () => {
    const settings = collectFilterForm();
    await saveSettings(settings);
    const data = await api.storage.local.get('randomSessionActive');
    updateSessionIndicators(data.randomSessionActive, settings.autoContinue);
    setStatus(
        settings.autoContinue
            ? 'Auto-continue enabled'
            : 'Auto-continue disabled'
    );
});

stopSessionBtn.addEventListener('click', async () => {
    await api.runtime.sendMessage({ action: 'stopSession' });
    updateSessionIndicators(false, autoContinueToggle.checked);
    setStatus('Auto-randomize session stopped');
});

syncBtn.addEventListener('click', async () => {
    setLoading(true);
    setStatus('Syncing songs from YouTube Music...');

    try {
        const response = await api.runtime.sendMessage({ action: 'sync', limit: 20 });
        if (!response?.ok) {
            setStatus(response?.error || 'Failed to sync catalog', true);
            return;
        }

        const { added, updated, total_verified: verified } = response.result;
        statsTextEl.textContent = `Catalog: ${verified} verified songs`;
        setStatus(`Synced (+${added} added, ${updated} updated)`);
    } catch (error) {
        setStatus(error.message || 'Failed to sync catalog', true);
    } finally {
        setLoading(false);
    }
});

resetCatalogBtn.addEventListener('click', async () => {
    setLoading(true);
    setStatus('Resetting catalog (keeping excluded songs)...');

    try {
        const response = await api.runtime.sendMessage({
            action: 'resetCatalog',
            keepExclusions: true,
        });
        if (!response?.ok) {
            setStatus(response?.error || 'Failed to reset catalog', true);
            return;
        }

        const { deleted_songs: deleted, kept_excluded: kept } = response.result;
        setStatus(`Cleared ${deleted} songs (kept ${kept} excluded)`);
        await refreshStats();
    } catch (error) {
        setStatus(error.message || 'Failed to reset catalog', true);
    } finally {
        setLoading(false);
    }
});

// filter form actions
genresInput.addEventListener('input', () => {
    renderGenreChips();
});

saveFiltersBtn.addEventListener('click', async () => {
    const settings = collectFilterForm();
    await saveSettings(settings);
    setStatus('Filters saved!');
});

resetFiltersBtn.addEventListener('click', async () => {
    populateFilterForm(DEFAULT_SETTINGS);
    await saveSettings(DEFAULT_SETTINGS);
    setStatus('Filters reset to defaults');
});

loadInitialState();
