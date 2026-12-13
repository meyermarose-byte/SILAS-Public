chrome.storage.local.setAccessLevel({accessLevel: "TRUSTED_CONTEXTS"});

chrome.runtime.onMessage.addListener((message, sender, respond) => {
    if (!sender.url || new URL(sender.url).origin !== "https://music.youtube.com" ||
        sender.frameId !== 0 || !["poll", "result", "checkpoint", "resume"].includes(message.kind)) {
        return false;
    }
    (async () => {
        const slot = "music-" + sender.tab.id;
        if (message.kind === "checkpoint") {
            await chrome.storage.session.set({[slot]: {command: message.command, until: Date.now() + 14000}});
            return true;
        }
        if (message.kind === "resume") {
            const saved = (await chrome.storage.session.get(slot))[slot];
            await chrome.storage.session.remove(slot);
            return saved?.until > Date.now() ? saved.command : null;
        }
        const {key} = await chrome.storage.local.get("key");
        if (!key) return null;
        const response = await fetch("http://127.0.0.1:47753/" + message.kind, {
            method: "POST", redirect: "error", cache: "no-store",
            headers: {"Authorization": "Bearer " + key, "Content-Type": "application/json"},
            body: message.kind === "result" ? JSON.stringify(message.result) : "{}",
            signal: AbortSignal.timeout(2000)
        });
        return response.ok ? response.json() : null;
    })().then(respond, () => respond(null));
    return true;
});
