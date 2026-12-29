(function () {
    if (window.__randomizeSongsBridgeLoaded) {
        return;
    }
    window.__randomizeSongsBridgeLoaded = true;

    let suppressBeforeUnload = false;
    let hookedPlayer = null;
    let lastRequestedVideoId = null;
    let autoRandomizeActive = false;
    let originalNextTrackHandler = null;
    let mediaSessionWrapped = false;

    function wrapMediaSession() {
        if (mediaSessionWrapped || !navigator.mediaSession || typeof navigator.mediaSession.setActionHandler !== 'function') {
            return;
        }
        mediaSessionWrapped = true;

        const nativeSetActionHandler = navigator.mediaSession.setActionHandler.bind(navigator.mediaSession);

        function dispatchNextTrack(details) {
            if (autoRandomizeActive) {
                pauseForNext();
                window.postMessage(
                    {
                        source: 'randomize-songs-bridge',
                        type: 'NEXT_REQUESTED',
                    },
                    '*'
                );
                return;
            }
            if (typeof originalNextTrackHandler === 'function') {
                originalNextTrackHandler(details);
            }
        }

        navigator.mediaSession.setActionHandler = function (action, handler) {
            if (action === 'nexttrack') {
                originalNextTrackHandler = typeof handler === 'function' ? handler : null;
                if (autoRandomizeActive || originalNextTrackHandler) {
                    return nativeSetActionHandler('nexttrack', dispatchNextTrack);
                }
                return nativeSetActionHandler('nexttrack', null);
            }
            return nativeSetActionHandler(action, handler);
        };

        window.__randomizeSyncMediaSession = function () {
            try {
                if (autoRandomizeActive) {
                    nativeSetActionHandler('nexttrack', dispatchNextTrack);
                } else {
                    nativeSetActionHandler('nexttrack', originalNextTrackHandler);
                }
            } catch (_error) {
                // ignore
            }
        };
    }

    wrapMediaSession();

    // Suppress YouTube Music's "Leave page?" dialog only when we trigger a fallback navigation
    window.addEventListener(
        'beforeunload',
        (event) => {
            if (!suppressBeforeUnload) {
                return;
            }
            event.stopImmediatePropagation();
        },
        true
    );

    function getPlayer() {
        return document.getElementById('movie_player') || document.querySelector('#movie_player');
    }

    function getVideoElement() {
        return (
            document.querySelector('video.html5-main-video') ||
            document.querySelector('video')
        );
    }

    function getActiveVideoId() {
        try {
            const player = getPlayer();
            const fromPlayer = player?.getVideoData?.()?.video_id;
            if (fromPlayer) {
                return fromPlayer;
            }
        } catch (_error) {
            // ignore
        }
        try {
            return new URL(window.location.href).searchParams.get('v');
        } catch (_error) {
            return null;
        }
    }

    function ensurePlaying(targetVideoId, attemptsLeft = 8) {
        if (targetVideoId && lastRequestedVideoId && targetVideoId !== lastRequestedVideoId) {
            return;
        }

        const player = getPlayer();
        const video = getVideoElement();

        try {
            if (player && typeof player.playVideo === 'function') {
                const state = player.getPlayerState?.();
                // 1 = PLAYING, 3 = BUFFERING
                if (state !== 1 && state !== 3) {
                    player.playVideo();
                }
            }
        } catch (_error) {
            // ignore
        }

        if (video && video.paused && !video.ended) {
            video.play().catch(() => {});
        }

        if (attemptsLeft > 1) {
            setTimeout(() => ensurePlaying(targetVideoId, attemptsLeft - 1), 250);
        }
    }

    function navigateInPage(videoId, fallbackUrl) {
        lastRequestedVideoId = videoId;
        const endpoint = {
            watchEndpoint: {
                videoId: videoId,
            },
        };

        // 1. Trigger YouTube Music's own SPA router (no page reload, no beforeunload prompt)
        const app = document.querySelector('ytmusic-app');
        if (app) {
            try {
                if (typeof app.fire === 'function') {
                    app.fire('yt-navigate', { endpoint });
                } else {
                    app.dispatchEvent(
                        new CustomEvent('yt-navigate', {
                            bubbles: true,
                            composed: true,
                            detail: { endpoint },
                        })
                    );
                }
            } catch (_error) {
                // fall through to player API fallback
            }
        }

        // 2. Verify switch; fall back to player.loadVideoById if yt-navigate didn't pick it up
        setTimeout(() => {
            if (lastRequestedVideoId !== videoId) {
                return;
            }
            if (getActiveVideoId() === videoId) {
                ensurePlaying(videoId);
                return;
            }

            const player = getPlayer();
            if (player && typeof player.loadVideoById === 'function') {
                try {
                    player.loadVideoById(videoId);
                    ensurePlaying(videoId);
                } catch (_error) {
                    // fall through to URL navigation
                }
            }

            // 3. Final fallback: navigate URL with beforeunload suppressed
            setTimeout(() => {
                if (lastRequestedVideoId !== videoId) {
                    return;
                }
                if (getActiveVideoId() === videoId) {
                    ensurePlaying(videoId);
                    return;
                }
                if (fallbackUrl) {
                    suppressBeforeUnload = true;
                    window.location.assign(fallbackUrl);
                }
            }, 600);
        }, 350);
    }

    function pauseForNext() {
        try {
            const player = getPlayer();
            if (player && typeof player.pauseVideo === 'function') {
                player.pauseVideo();
            }
        } catch (_error) {
            // ignore
        }

        const video = getVideoElement();
        if (video && !video.paused) {
            video.pause();
        }
    }

    function attachPlayerStateHook() {
        const player = getPlayer();
        if (!player || player === hookedPlayer || typeof player.addEventListener !== 'function') {
            return;
        }

        hookedPlayer = player;
        player.addEventListener('onStateChange', (state) => {
            window.postMessage(
                {
                    source: 'randomize-songs-bridge',
                    type: 'PLAYER_STATE',
                    state: state,
                    videoId: getActiveVideoId(),
                },
                '*'
            );
        });
    }

    window.addEventListener('message', (event) => {
        if (event.source !== window || !event.data || event.data.source !== 'randomize-songs-content') {
            return;
        }

        if (event.data.type === 'PLAY_VIDEO' && event.data.videoId) {
            navigateInPage(event.data.videoId, event.data.url);
        } else if (event.data.type === 'PAUSE_FOR_NEXT') {
            pauseForNext();
        } else if (event.data.type === 'ENSURE_PLAYING') {
            ensurePlaying(event.data.videoId || getActiveVideoId());
        } else if (event.data.type === 'SET_AUTO_MODE') {
            autoRandomizeActive = Boolean(event.data.active);
            wrapMediaSession();
            if (typeof window.__randomizeSyncMediaSession === 'function') {
                window.__randomizeSyncMediaSession();
            }
        }
    });

    attachPlayerStateHook();
    setInterval(attachPlayerStateHook, 1000);
    window.postMessage({ source: 'randomize-songs-bridge', type: 'BRIDGE_READY' }, '*');
})();
