(() => {
    "use strict";

    const bar = () => document.querySelector("ytmusic-player-bar");
    const media = () => {
        const video = document.querySelector("video");
        return {title: bar()?.querySelector(".title")?.textContent.trim() || "",
                paused: video?.paused, source: video?.currentSrc, time: video?.currentTime,
                ready: video?.readyState, volume: video?.volume};
    };
    const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
    const ask = (kind, fields = {}) => chrome.runtime.sendMessage({kind, ...fields});
    const signedOut = () => [...document.querySelectorAll("a, button")].some(el =>
        el.getClientRects().length && /^sign in$/i.test(el.textContent.trim()));
    const norm = text => text.trim().toLowerCase();
    const searchRows = () => [...document.querySelectorAll("ytmusic-responsive-list-item-renderer")];
    const localLink = element => {
        const href = element?.closest("a[href]")?.href || element?.querySelector("a[href]")?.href;
        if (!href) return null;
        const link = new URL(href, location.origin);
        return link.origin === location.origin && /^\/(?:watch|playlist|channel|browse)(?:\/|$)/.test(link.pathname)
            ? link.href : null;
    };
    let selectedRows = [];
    let selectionUrl = "";

    async function waitFor(check, duration = 3500) {
        const deadline = performance.now() + duration;
        do {
            const value = check();
            if (value) return value;
            await sleep(125);
        } while (performance.now() < deadline);
        return null;
    }

    async function navigate(command, url, phase) {
        if (!await ask("checkpoint", {command: {...command, phase}})) return {state: "failed"};
        location.assign(url);
        return null;
    }

    async function verify(before, restart = false) {
        const after = await waitFor(() => {
            const current = media();
            return current.title && current.paused === false && current.ready >= 2 &&
                !document.querySelector(".ad-showing") &&
                (current.title !== before.title || current.source !== before.source ||
                 (before.paused && current.time > before.time) ||
                 (restart && current.time + 1 < before.time)) && current;
        }, 6000);
        return after ? {state: "playing", title: after.title} : {state: "failed"};
    }

    async function playRow(command, row) {
        if (Date.now() >= command.expires) return {state: "failed"};
        const renderer = row?.querySelector("ytmusic-play-button-renderer");
        const button = renderer?.querySelector("button, [role=button], tp-yt-paper-icon-button") || renderer;
        if (button) {
            const before = media();
            button.click();
            return verify(before);
        }
        const link = localLink(row);
        return link ? navigate(command, link, "detail") : {state: "unavailable"};
    }

    async function detail(command) {
        const button = await waitFor(() => [...document.querySelectorAll(
            "ytmusic-responsive-header-renderer button, ytmusic-detail-header-renderer button, " +
            "ytmusic-editable-playlist-detail-header-renderer button, ytmusic-player-bar #play-pause-button"
        )].find(el => /^play(?: all)?$/i.test(el.getAttribute("aria-label") || el.textContent.trim())));
        if (!button || Date.now() >= command.expires) return {state: signedOut() ? "signin" : "failed"};
        const before = media();
        button.click();
        return verify(before);
    }

    async function execute(command) {
        const {action, value, phase} = command;
        if (Date.now() >= command.expires) return {state: "failed"};
        if (signedOut()) return {state: "signin"};
        if (phase === "detail") return detail(command);
        if (["play", "search"].includes(action)) {
            if (!phase) return navigate(command, "/search?" + new URLSearchParams({q: value}), "search");
            const rows = await waitFor(() => searchRows().length && searchRows());
            if (action === "search") return {state: "search"};
            if (!rows) return {state: "unavailable"};
            const [title, artist] = value.split(/ by /i, 2);
            const matches = rows.filter(row => [...row.querySelectorAll("a, .title")].some(
                element => norm(element.textContent) === norm(title)
            ) && (!artist || norm(row.textContent).includes(norm(artist))));
            if (matches.length === 1) return playRow(command, matches[0]);
            selectedRows = (matches.length ? matches : rows).slice(0, 2);
            selectionUrl = location.href;
            return {state: "results", count: selectedRows.length};
        }
        if (["result", "first"].includes(action)) {
            if (action === "result" && selectionUrl !== location.href) return {state: "unavailable"};
            if (action === "first" && location.pathname !== "/search") return {state: "unavailable"};
            return playRow(command, action === "first" ? searchRows()[0] : selectedRows[value]);
        }
        if (phase === "mix") {
            const tile = await waitFor(() => [...document.querySelectorAll("ytmusic-two-row-item-renderer")]
                .find(row => /\b(?:my|daily|super|discover)\s*mix\b/i.test(row.textContent)));
            return tile ? playRow(command, tile) : {state: "choose"};
        }
        if (["liked", "default", "playlists", "playlist"].includes(action)) {
            if (!phase) return navigate(command, "/library/playlists", "library");
            if (action === "playlists") return {state: "playlists"};
            const name = action === "playlist" ? norm(value) : null;
            const tile = await waitFor(() => [...document.querySelectorAll(
                "ytmusic-two-row-item-renderer, ytmusic-responsive-list-item-renderer"
            )].find(row => [...row.querySelectorAll("a, .title")].some(el =>
                name ? norm(el.textContent) === name : /^liked (?:music|songs)$/i.test(el.textContent.trim())
            )));
            if (tile) return playRow(command, tile);
            return action === "default" ? navigate(command, "/", "mix") : {state: "unavailable"};
        }
        if (action === "explore") return phase ? {state: "explore"} : navigate(command, "/explore", "open");
        const before = media();
        if (!before.title) return {state: "empty"};
        const toggle = bar()?.querySelector("#play-pause-button");
        if (action === "status") {
            return before.paused ? {state: "paused"} : before.ready >= 2 ?
                {state: "playing", title: before.title} : {state: "failed"};
        }
        if (action === "pause" || action === "resume") {
            if (!toggle) return {state: "failed"};
            if (action === "pause") {
                if (!before.paused) toggle.click();
                return {state: await waitFor(() => media().paused === true) ? "paused" : "failed"};
            }
            if (before.paused) {
                toggle.click();
                return verify(before);
            }
            return before.ready >= 2 ? {state: "playing", title: before.title} : {state: "failed"};
        }
        if (action === "next" || action === "previous") {
            const button = bar()?.querySelector("." + action + "-button, #" + action + "-button");
            if (!button) return {state: "failed"};
            button.click();
            return verify(before, action === "previous");
        }
        if (action === "volume" && Number.isInteger(value) && value >= 0 && value <= 100) {
            const slider = bar()?.querySelector("#volume-slider");
            if (!slider) return {state: "failed"};
            slider.value = value;
            slider.dispatchEvent(new Event("change", {bubbles: true}));
            return {state: await waitFor(() => Math.abs(media().volume - value / 100) < .011) ? "volume" : "failed"};
        }
        if (["shuffle", "repeat"].includes(action) && typeof value === "boolean") {
            const button = bar()?.querySelector("." + action);
            if (!button) return {state: "failed"};
            for (let attempt = 0; attempt < 4; attempt++) {
                const pressed = button.getAttribute("aria-pressed");
                if (pressed === String(value)) return {state: action};
                if (pressed === null || attempt === 3) break;
                button.click();
                await sleep(150);
            }
        }
        return {state: "failed"};
    }

    async function handle(command) {
        const result = await execute(command).catch(() => ({state: "failed"}));
        if (result) await ask("result", {result: {id: command.id, ...result}});
    }

    async function loop() {
        try {
            const saved = await ask("resume");
            if (saved) await handle(saved);
            while (true) {
                const command = await ask("poll");
                if (command) await handle(command);
                await sleep(550);
            }
        } catch (_) {
            // Chrome will reinject after a navigation or extension reload.
        }
    }
    loop();
})();
