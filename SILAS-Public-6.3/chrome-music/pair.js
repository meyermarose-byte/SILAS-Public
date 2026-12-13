const key = document.getElementById("key");
const status = document.getElementById("status");

document.getElementById("save").onclick = async () => {
    const value = key.value.trim();
    if (!/^[a-f0-9]{64}$/.test(value)) {
        status.textContent = "Paste the key from music-extension-key.txt.";
        return;
    }
    await chrome.storage.local.set({key: value});
    key.value = "";
    status.textContent = "Paired. Open a YouTube Music tab in this Chrome profile.";
};
document.getElementById("remove").onclick = async () => {
    await chrome.storage.local.remove("key");
    key.value = "";
    status.textContent = "Unpaired.";
};
