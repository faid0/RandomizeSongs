const api = typeof browser !== 'undefined' ? browser : chrome;

const SVG_NS = 'http://www.w3.org/2000/svg';

let autoContinueEnabled = true;
let randomSessionActive = false;
let lastRandomVideoId = null;
let isRequestingNext = false;
let lastAutoTriggeredVideoId = null;
let attachedVideo = null;
let lastObservedVideoId = null;
let lastUserInteractionAt = 0;

function injectPageBridge() {
    if (document.getElementById('randomize-songs-page-bridge')) {
        return;
    }
    const script = document.createElement('script');
    script.id = 'randomize-songs-page-bridge';
    script.src = api.runtime.getURL('scripts/page_bridge.js');
    (document.head || document.documentElement).appendChild(script);
}

function postToBridge(type, payload = {}) {
    window.postMessage(
        {
            source: 'randomize-songs-content',
            type,
            ...payload,
        },
        '*'
    );
}

function getCurrentVideoId() {
    try {
        return new URL(window.location.href).searchParams.get('v');
    } catch (_error) {
        return null;
    }
}

function isAutoRandomizeActive() {
    return Boolean(randomSessionActive && autoContinueEnabled);
}

function isNextButtonEvent(event) {
    const path = typeof event.composedPath === 'function' ? event.composedPath() : [event.target];
    for (const node of path) {
        if (!(node instanceof Element)) {
            continue;
        }
        if (
            node.classList?.contains('next-button') ||
            node.matches?.('ytmusic-player-bar .next-button, tp-yt-paper-icon-button.next-button')
        ) {
            return true;
        }
    }
    return false;
}

function isTypingInField(event) {
    const path = typeof event.composedPath === 'function' ? event.composedPath() : [event.target];
    for (const node of path) {
        if (!(node instanceof Element)) {
            continue;
        }
        const tag = node.tagName;
        if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || node.isContentEditable) {
            return true;
        }
    }
    return false;
}

function isNextShortcutEvent(event) {
    if (event.key === 'MediaTrackNext') {
        return true;
    }
    if (isTypingInField(event)) {
        return false;
    }
    if (event.ctrlKey || event.altKey || event.metaKey) {
        return false;
    }
    const key = event.key?.toLowerCase();
    // YouTube Music next-track shortcuts: Shift+N and J
    return (event.shiftKey && key === 'n') || (!event.shiftKey && key === 'j');
}

// track genuine user clicks/keys outside our own buttons & remapped Next controls
// so we can tell manual track selection apart from YouTube Music's "Up Next" queue
function recordUserInteraction(event) {
    const controls = document.getElementById('randomize-controls');
    if (controls && event.target && controls.contains(event.target)) {
        return;
    }
    if (isAutoRandomizeActive()) {
        if (event.type === 'pointerdown' && isNextButtonEvent(event)) {
            return;
        }
        if (event.type === 'keydown' && isNextShortcutEvent(event)) {
            return;
        }
    }
    lastUserInteractionAt = Date.now();
}

window.addEventListener('pointerdown', recordUserInteraction, true);
window.addEventListener('keydown', recordUserInteraction, true);

// remap YouTube Music's Next button click when auto-randomize is active
window.addEventListener(
    'click',
    (event) => {
        if (!isAutoRandomizeActive() || !isNextButtonEvent(event)) {
            return;
        }
        event.preventDefault();
        event.stopImmediatePropagation();
        postToBridge('PAUSE_FOR_NEXT');
        requestRandomSong(false);
    },
    true
);

// remap Next-song keyboard shortcuts (Shift+N, J, MediaTrackNext) when auto-randomize is active
window.addEventListener(
    'keydown',
    (event) => {
        if (!isAutoRandomizeActive() || !isNextShortcutEvent(event)) {
            return;
        }
        event.preventDefault();
        event.stopImmediatePropagation();
        postToBridge('PAUSE_FOR_NEXT');
        requestRandomSong(false);
    },
    true
);

// create inline dice SVG so it inherits YouTube Music's icon color
function createDiceSvg() {
    const svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('width', '22');
    svg.setAttribute('height', '22');
    svg.style.display = 'block';

    const rect = document.createElementNS(SVG_NS, 'rect');
    rect.setAttribute('x', '2');
    rect.setAttribute('y', '2');
    rect.setAttribute('width', '20');
    rect.setAttribute('height', '20');
    rect.setAttribute('rx', '4');
    rect.setAttribute('ry', '4');
    rect.setAttribute('fill', 'none');
    rect.setAttribute('stroke', 'currentColor');
    rect.setAttribute('stroke-width', '1.8');
    svg.appendChild(rect);

    const pips = [
        [7.5, 7.5],
        [16.5, 7.5],
        [12, 12],
        [7.5, 16.5],
        [16.5, 16.5],
    ];
    for (const [cx, cy] of pips) {
        const dot = document.createElementNS(SVG_NS, 'circle');
        dot.setAttribute('cx', String(cx));
        dot.setAttribute('cy', String(cy));
        dot.setAttribute('r', '1.5');
        dot.setAttribute('fill', 'currentColor');
        svg.appendChild(dot);
    }

    return svg;
}

// create inline ban/exclude SVG
function createExcludeSvg() {
    const svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('width', '20');
    svg.setAttribute('height', '20');
    svg.style.display = 'block';

    const circle = document.createElementNS(SVG_NS, 'circle');
    circle.setAttribute('cx', '12');
    circle.setAttribute('cy', '12');
    circle.setAttribute('r', '9');
    circle.setAttribute('fill', 'none');
    circle.setAttribute('stroke', 'currentColor');
    circle.setAttribute('stroke-width', '1.8');
    svg.appendChild(circle);

    const slash = document.createElementNS(SVG_NS, 'line');
    slash.setAttribute('x1', '6');
    slash.setAttribute('y1', '6');
    slash.setAttribute('x2', '18');
    slash.setAttribute('y2', '18');
    slash.setAttribute('stroke', 'currentColor');
    slash.setAttribute('stroke-width', '1.8');
    slash.setAttribute('stroke-linecap', 'round');
    svg.appendChild(slash);

    return svg;
}

function updateButtonState() {
    const active = isAutoRandomizeActive();
    postToBridge('SET_AUTO_MODE', { active });

    const randomizeButton = document.getElementById('randomize-button');
    if (!randomizeButton) {
        return;
    }

    randomizeButton.style.color = active ? '#ff0033' : 'rgba(255, 255, 255, 0.85)';
    randomizeButton.title = active
        ? 'Auto-randomize active — Next button & Shift+N / J pick random songs'
        : 'Play random song (Alt+Shift+R)';
}

async function syncStateFromStorage() {
    const data = await api.storage.local.get([
        'settings',
        'randomSessionActive',
        'lastRandomVideoId',
    ]);
    autoContinueEnabled = data.settings?.autoContinue !== false;
    randomSessionActive = Boolean(data.randomSessionActive);
    lastRandomVideoId = data.lastRandomVideoId || null;
    updateButtonState();

    // If this tab just opened directly on our randomized track, ensure playback starts
    const currentVideoId = getCurrentVideoId();
    if (currentVideoId && currentVideoId === lastRandomVideoId) {
        postToBridge('ENSURE_PLAYING', { videoId: currentVideoId });
    }
}

async function requestRandomSong(fromAutoContinue = false) {
    if (isRequestingNext) {
        return;
    }

    isRequestingNext = true;
    const randomizeButton = document.getElementById('randomize-button');
    if (randomizeButton) {
        randomizeButton.disabled = true;
        randomizeButton.style.opacity = '0.5';
    }

    try {
        const response = await api.runtime.sendMessage({
            action: 'randomize',
            fromAutoContinue,
        });
        if (!response?.ok) {
            console.error('Failed to randomize song:', response?.error || 'Unknown error');
        }
    } catch (error) {
        console.error('Failed to randomize song:', error);
    } finally {
        isRequestingNext = false;
        if (randomizeButton) {
            randomizeButton.disabled = false;
            randomizeButton.style.opacity = '1';
        }
    }
}

async function requestExcludeCurrentSong() {
    const videoId = getCurrentVideoId();
    if (!videoId || isRequestingNext) {
        return;
    }

    const excludeButton = document.getElementById('randomize-exclude-button');
    if (excludeButton) {
        excludeButton.disabled = true;
        excludeButton.style.opacity = '0.5';
    }

    try {
        const response = await api.runtime.sendMessage({
            action: 'exclude',
            youtubeVideoId: videoId,
            playNext: true,
        });
        if (!response?.ok) {
            console.error('Failed to exclude song:', response?.error || 'Unknown error');
        }
    } catch (error) {
        console.error('Failed to exclude song:', error);
    } finally {
        if (excludeButton) {
            excludeButton.disabled = false;
            excludeButton.style.opacity = '1';
        }
    }
}

function renderRandomizeControls() {
    // ytmusic-search-box
    document.getElementById('randomize-controls')?.remove();
    document.getElementById('randomize-button')?.remove();

    const searchBox = document.getElementsByClassName('search-box');
    if (!searchBox || searchBox.length === 0) {
        return false;
    }

    const container = document.createElement('div');
    container.id = 'randomize-controls';
    container.style.display = 'inline-flex';
    container.style.alignItems = 'center';
    container.style.gap = '6px';
    container.style.marginRight = '6px';

    // randomize button
    const randomizeButton = document.createElement('button');
    randomizeButton.id = 'randomize-button';
    randomizeButton.type = 'button';
    randomizeButton.style.backgroundColor = 'transparent';
    randomizeButton.style.border = 'none';
    randomizeButton.style.cursor = 'pointer';
    randomizeButton.style.padding = '4px';
    randomizeButton.style.display = 'inline-flex';
    randomizeButton.style.alignItems = 'center';
    randomizeButton.style.color = 'rgba(255, 255, 255, 0.85)';
    randomizeButton.appendChild(createDiceSvg());

    randomizeButton.addEventListener('click', () => {
        console.log('Randomize button clicked');
        requestRandomSong(false);
    });

    // exclude current song button
    const excludeButton = document.createElement('button');
    excludeButton.id = 'randomize-exclude-button';
    excludeButton.type = 'button';
    excludeButton.title = 'Never play this song again (exclude & skip)';
    excludeButton.style.backgroundColor = 'transparent';
    excludeButton.style.border = 'none';
    excludeButton.style.cursor = 'pointer';
    excludeButton.style.padding = '4px';
    excludeButton.style.display = 'inline-flex';
    excludeButton.style.alignItems = 'center';
    excludeButton.style.color = 'rgba(255, 255, 255, 0.6)';
    excludeButton.appendChild(createExcludeSvg());

    excludeButton.addEventListener('click', () => {
        requestExcludeCurrentSong();
    });

    container.appendChild(randomizeButton);
    container.appendChild(excludeButton);

    // append controls to search box
    searchBox.item(0).appendChild(container);
    updateButtonState();
    return true;
}

function triggerAutoNext(finishedVideoId) {
    if (!autoContinueEnabled || !randomSessionActive || isRequestingNext) {
        return;
    }

    const videoId = finishedVideoId || getCurrentVideoId();
    if (!videoId || videoId === lastAutoTriggeredVideoId) {
        return;
    }

    lastAutoTriggeredVideoId = videoId;
    // Pause immediately so YouTube Music's Up Next queue cannot hijack playback
    postToBridge('PAUSE_FOR_NEXT');
    requestRandomSong(true);
}

// trigger next random song when the current track finishes
function maybeTriggerAutoNext(video) {
    if (!autoContinueEnabled || !randomSessionActive || isRequestingNext) {
        return;
    }

    const nearEnd =
        Number.isFinite(video.duration) &&
        video.duration > 5 &&
        video.currentTime >= video.duration - 1.5;

    if (video.ended || nearEnd) {
        triggerAutoNext(getCurrentVideoId());
    }
}

function attachVideoListener() {
    const video =
        document.querySelector('video.html5-main-video') ||
        document.querySelector('video');

    if (!video || video === attachedVideo) {
        return;
    }

    attachedVideo = video;
    video.addEventListener('ended', () => maybeTriggerAutoNext(video));
    video.addEventListener('timeupdate', () => maybeTriggerAutoNext(video));
}

async function handleTrackChange(activeVideoId) {
    const videoId = activeVideoId || getCurrentVideoId();
    if (!videoId || videoId === lastObservedVideoId) {
        return;
    }
    lastObservedVideoId = videoId;

    if (videoId === lastRandomVideoId) {
        lastAutoTriggeredVideoId = null;
        return;
    }

    if (!randomSessionActive || !lastRandomVideoId || isRequestingNext) {
        return;
    }

    const userClickedRecently = Date.now() - lastUserInteractionAt < 3000;
    if (userClickedRecently) {
        // User manually chose another song — pause auto-randomize session
        randomSessionActive = false;
        await api.storage.local.set({ randomSessionActive: false });
        updateButtonState();
    } else if (autoContinueEnabled) {
        // YouTube Music's "Up Next" auto-advanced in the background — override with a random song
        triggerAutoNext(videoId);
    }
}

// listen for player state updates from page_bridge.js
window.addEventListener('message', (event) => {
    if (event.source !== window || !event.data || event.data.source !== 'randomize-songs-bridge') {
        return;
    }

    if (event.data.type === 'BRIDGE_READY') {
        postToBridge('SET_AUTO_MODE', { active: isAutoRandomizeActive() });
    } else if (event.data.type === 'PLAYER_STATE') {
        // 0 = ENDED, 1 = PLAYING
        if (event.data.state === 0) {
            triggerAutoNext(event.data.videoId);
        } else if (event.data.state === 1 && event.data.videoId) {
            handleTrackChange(event.data.videoId);
        }
    } else if (event.data.type === 'NEXT_REQUESTED') {
        if (isAutoRandomizeActive()) {
            requestRandomSong(false);
        }
    }
});

// listen for playSong commands from background.js
api.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (message?.action === 'playSong' && message.videoId) {
        randomSessionActive = true;
        lastRandomVideoId = message.videoId;
        lastObservedVideoId = message.videoId;
        lastAutoTriggeredVideoId = null;
        updateButtonState();

        injectPageBridge();
        postToBridge('PLAY_VIDEO', {
            videoId: message.videoId,
            url: message.url,
        });
        sendResponse({ ok: true });
        return false;
    }
    return false;
});

api.storage.onChanged.addListener((changes, areaName) => {
    if (areaName !== 'local') {
        return;
    }
    if (changes.settings) {
        autoContinueEnabled = changes.settings.newValue?.autoContinue !== false;
    }
    if (changes.randomSessionActive) {
        randomSessionActive = Boolean(changes.randomSessionActive.newValue);
    }
    if (changes.lastRandomVideoId) {
        lastRandomVideoId = changes.lastRandomVideoId.newValue || null;
        lastAutoTriggeredVideoId = null;
    }
    updateButtonState();
});

// initialize bridge, controls, and playback watcher
injectPageBridge();
syncStateFromStorage().then(() => {
    lastObservedVideoId = getCurrentVideoId();
    renderRandomizeControls();
    attachVideoListener();
});

const observer = new MutationObserver(() => {
    if (!document.getElementById('randomize-controls')) {
        renderRandomizeControls();
    }
    attachVideoListener();
});
observer.observe(document.documentElement, { childList: true, subtree: true });

window.addEventListener('yt-navigate-finish', () => {
    handleTrackChange(getCurrentVideoId());
    attachVideoListener();
});
setInterval(() => handleTrackChange(getCurrentVideoId()), 1000);
