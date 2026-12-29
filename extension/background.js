// can check for active song or not later
const api = typeof browser !== 'undefined' ? browser : chrome;

const NATIVE_HOST_NAME = 'randomizesongs_host';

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

// get or create a persistent installation id for history & exclusion tracking
async function getInstallationId() {
    const data = await api.storage.local.get('installationId');
    if (data.installationId) {
        return data.installationId;
    }

    const installationId = crypto.randomUUID();
    await api.storage.local.set({ installationId });
    return installationId;
}

async function getSettings() {
    const data = await api.storage.local.get('settings');
    return {
        ...DEFAULT_SETTINGS,
        ...(data.settings || {}),
    };
}

function normalizeBackendUrl(rawUrl) {
    return (rawUrl || DEFAULT_SETTINGS.backendUrl).trim().replace(/\/+$/, '');
}

function isLocalBackend(url) {
    try {
        const parsed = new URL(url);
        return parsed.hostname === 'localhost' || parsed.hostname === '127.0.0.1';
    } catch (_error) {
        return false;
    }
}

// ask the registered native messaging host to launch the local backend
async function tryAutoStartBackend(backendUrl) {
    if (!isLocalBackend(backendUrl)) {
        return { ok: false, reason: 'native_unavailable' };
    }
    if (!api.runtime.sendNativeMessage) {
        return { ok: false, reason: 'Native messaging API unavailable (missing nativeMessaging permission).' };
    }

    try {
        const response = await api.runtime.sendNativeMessage(NATIVE_HOST_NAME, {
            action: 'ensure_running',
        });
        if (response?.ok) {
            return { ok: true };
        }
        return { ok: false, reason: response?.error || 'Native host failed to start backend.' };
    } catch (error) {
        console.error('Native messaging error:', error);
        return {
            ok: false,
            reason: `Native host error: ${error?.message || String(error)}`,
        };
    }
}

async function fetchJson(path, options = {}, backendUrl = null) {
    const settings = backendUrl ? null : await getSettings();
    const baseUrl = normalizeBackendUrl(backendUrl || settings.backendUrl);
    const url = `${baseUrl}${path}`;

    let response;
    try {
        response = await fetch(url, options);
    } catch (_firstError) {
        // try auto-starting the local backend via native messaging once
        const launch = await tryAutoStartBackend(baseUrl);
        if (launch.ok) {
            try {
                response = await fetch(url, options);
            } catch (_retryError) {
                throw new Error(`Backend started but could not be reached at ${baseUrl}.`);
            }
        } else {
            throw new Error(
                `${launch.reason} (Backend offline at ${baseUrl})`
            );
        }
    }

    const payload = await response.json().catch(() => null);
    if (!response.ok) {
        const message = payload?.detail || `Backend returned status ${response.status}`;
        throw new Error(message);
    }

    return payload;
}

function buildRandomParams(installationId, settings) {
    const params = new URLSearchParams();
    params.set('installation_id', installationId);

    if (settings.minViews !== null && settings.minViews !== undefined && settings.minViews !== '') {
        params.set('min_views', String(settings.minViews));
    }
    if (settings.maxViews !== null && settings.maxViews !== undefined && settings.maxViews !== '') {
        params.set('max_views', String(settings.maxViews));
    }
    if (settings.minLikeRatio !== null && settings.minLikeRatio !== undefined && settings.minLikeRatio !== '') {
        params.set('min_like_ratio', String(settings.minLikeRatio));
    }
    if (settings.minDuration !== null && settings.minDuration !== undefined && settings.minDuration !== '') {
        params.set('min_duration', String(settings.minDuration));
    }
    if (settings.maxDuration !== null && settings.maxDuration !== undefined && settings.maxDuration !== '') {
        params.set('max_duration', String(settings.maxDuration));
    }
    if (settings.minYear !== null && settings.minYear !== undefined && settings.minYear !== '') {
        params.set('min_year', String(settings.minYear));
    }
    if (settings.maxYear !== null && settings.maxYear !== undefined && settings.maxYear !== '') {
        params.set('max_year', String(settings.maxYear));
    }
    if (Array.isArray(settings.genres) && settings.genres.length > 0) {
        params.set('genres', settings.genres.join(','));
    }
    if (Array.isArray(settings.videoTypes) && settings.videoTypes.length > 0) {
        params.set('video_types', settings.videoTypes.join(','));
    }
    if (settings.excludeExplicit) {
        params.set('exclude_explicit', 'true');
    }
    if (settings.historyDays !== null && settings.historyDays !== undefined && settings.historyDays !== '') {
        params.set('history_days', String(settings.historyDays));
    }
    if (settings.popularityMode) {
        params.set('popularity_mode', settings.popularityMode);
    }

    return params;
}

async function openSongInTab(song, senderTab) {
    let targetTabId = senderTab?.id || null;

    if (!targetTabId) {
        const tabs = await api.tabs.query({ active: true, currentWindow: true });
        const activeTab = tabs[0];
        if (activeTab?.id && activeTab.url?.startsWith('https://music.youtube.com')) {
            targetTabId = activeTab.id;
        }
    }

    if (targetTabId) {
        // Play in-page via content script + page bridge (avoids "Leave page?" prompt & enables autoplay)
        try {
            const ack = await api.tabs.sendMessage(targetTabId, {
                action: 'playSong',
                videoId: song.youtube_video_id,
                url: song.url,
            });
            if (ack?.ok) {
                return;
            }
        } catch (_error) {
            // Content script not ready yet; fall back to tab URL navigation
        }

        await api.tabs.update(targetTabId, { url: song.url });
        return;
    }

    await api.tabs.create({ url: song.url });
}

function extractVideoIdFromUrl(rawUrl) {
    if (!rawUrl) {
        return null;
    }
    try {
        const parsed = new URL(rawUrl);
        if (parsed.hostname !== 'music.youtube.com') {
            return null;
        }
        return parsed.searchParams.get('v');
    } catch (_error) {
        return null;
    }
}

async function handleRandomize(senderTab) {
    const [settings, installationId] = await Promise.all([
        getSettings(),
        getInstallationId(),
    ]);

    const params = buildRandomParams(installationId, settings);
    const song = await fetchJson(`/api/random?${params.toString()}`, {}, settings.backendUrl);

    await api.storage.local.set({
        lastSong: song,
        randomSessionActive: true,
        lastRandomVideoId: song.youtube_video_id,
    });

    await openSongInTab(song, senderTab);
    return { ok: true, song };
}

async function handleStopSession() {
    await api.storage.local.set({ randomSessionActive: false });
    return { ok: true };
}

async function handleExclude(message, senderTab) {
    const [settings, installationId, stored] = await Promise.all([
        getSettings(),
        getInstallationId(),
        api.storage.local.get('lastSong'),
    ]);

    let songId = message.songId || null;
    let youtubeVideoId = message.youtubeVideoId || null;

    if (!songId && !youtubeVideoId) {
        youtubeVideoId = extractVideoIdFromUrl(senderTab?.url);
    }

    if (!songId && !youtubeVideoId) {
        const tabs = await api.tabs.query({ active: true, currentWindow: true });
        youtubeVideoId = extractVideoIdFromUrl(tabs[0]?.url);
    }

    if (!songId && !youtubeVideoId && stored.lastSong) {
        songId = stored.lastSong.song_id;
        youtubeVideoId = stored.lastSong.youtube_video_id;
    }

    if (!songId && !youtubeVideoId) {
        throw new Error('No active or recently played song to exclude.');
    }

    const excluded = await fetchJson(
        '/api/exclude',
        {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                installation_id: installationId,
                song_id: songId,
                youtube_video_id: youtubeVideoId,
                reason: message.reason || null,
            }),
        },
        settings.backendUrl
    );

    let nextSong = null;
    if (message.playNext) {
        const nextResult = await handleRandomize(senderTab);
        nextSong = nextResult.song;
    }

    return { ok: true, excluded, nextSong };
}

async function handleUnexclude(songId) {
    const [settings, installationId] = await Promise.all([
        getSettings(),
        getInstallationId(),
    ]);

    const params = new URLSearchParams({ installation_id: installationId });
    const result = await fetchJson(
        `/api/excluded/${encodeURIComponent(songId)}?${params.toString()}`,
        { method: 'DELETE' },
        settings.backendUrl
    );
    return { ok: true, removed: result.removed };
}

async function handleGetExcluded() {
    const [settings, installationId] = await Promise.all([
        getSettings(),
        getInstallationId(),
    ]);

    const params = new URLSearchParams({ installation_id: installationId });
    const result = await fetchJson(
        `/api/excluded?${params.toString()}`,
        {},
        settings.backendUrl
    );
    return { ok: true, items: result.items || [] };
}

async function handleSync(message) {
    const settings = await getSettings();
    const params = new URLSearchParams();

    if (message.query) {
        params.set('query', message.query);
    } else if (Array.isArray(settings.genres) && settings.genres.length > 0) {
        params.set('genres', settings.genres.join(','));
    }

    if (message.limit) {
        params.set('limit', String(message.limit));
    }
    if (settings.popularityMode) {
        const discoveryMode =
            settings.popularityMode === 'uniform' ? 'balanced' : settings.popularityMode;
        params.set('discovery_mode', discoveryMode);
    }

    const queryString = params.toString();
    const path = queryString ? `/api/sync?${queryString}` : '/api/sync';

    const result = await fetchJson(path, { method: 'POST' }, settings.backendUrl);
    return { ok: true, result };
}

async function handleStats() {
    const [settings, installationId] = await Promise.all([
        getSettings(),
        getInstallationId(),
    ]);

    const params = new URLSearchParams({ installation_id: installationId });
    const stats = await fetchJson(
        `/api/stats?${params.toString()}`,
        {},
        settings.backendUrl
    );
    return { ok: true, stats };
}

async function handleGenres() {
    const settings = await getSettings();
    const result = await fetchJson('/api/genres', {}, settings.backendUrl);
    return { ok: true, genres: result.genres || [] };
}

async function handleResetCatalog(message) {
    const settings = await getSettings();
    const keepExclusions = message.keepExclusions !== false;
    const params = new URLSearchParams({
        keep_exclusions: String(keepExclusions),
    });
    const result = await fetchJson(
        `/api/catalog/reset?${params.toString()}`,
        { method: 'POST' },
        settings.backendUrl
    );
    return { ok: true, result };
}

// keyboard shortcut handler (Alt+Shift+R)
if (api.commands?.onCommand) {
    api.commands.onCommand.addListener((command) => {
        if (command === 'randomize-song') {
            handleRandomize(null).catch((error) => {
                console.error('Randomize shortcut failed:', error);
            });
        }
    });
}

// listen for messages from content script and popup
api.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (!message || !message.action) {
        return false;
    }

    const handlers = {
        randomize: () => handleRandomize(sender.tab),
        stopSession: () => handleStopSession(),
        exclude: () => handleExclude(message, sender.tab),
        unexclude: () => handleUnexclude(message.songId),
        getExcluded: () => handleGetExcluded(),
        sync: () => handleSync(message),
        resetCatalog: () => handleResetCatalog(message),
        stats: () => handleStats(),
        genres: () => handleGenres(),
    };

    const handler = handlers[message.action];
    if (!handler) {
        return false;
    }

    handler()
        .then((result) => sendResponse(result))
        .catch((error) => sendResponse({ ok: false, error: error.message }));
    return true;
});
