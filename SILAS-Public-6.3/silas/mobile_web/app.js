'use strict';

const byId = id => document.getElementById(id);
const status = byId('status');
const talk = byId('talk');
const transcript = byId('transcript');
const mute = byId('mute');
const api = '/api/v1/';
let connected = false;
let paired = false;
let mode = 'disconnected';
let pending = false;
let seenReply = false;
let turnId = null;
let submitting = false;
let followupTimer;
let followup = false;
let recorder, stream, captureTimer, audioContext, speaker, worker;
let generation = 0;
let checking = false;
let cancelling = false;
let connecting = false;

mute.checked = localStorage.getItem('silas-mute') === 'true';
const invitation = new URLSearchParams(location.hash.slice(1)).get('pair');
if (invitation) {
  byId('code').value = invitation;
  const copy = byId('copy-code');
  copy.hidden = false;
  copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText(invitation);
      copy.textContent = 'Pairing code copied';
    } catch {
      byId('code').select();
    }
  };
  history.replaceState(null, '', location.pathname);
}

function show(state, message) {
  mode = state;
  document.body.dataset.state = state;
  status.textContent = message;
  talk.textContent = state === 'listening' ? 'Send recording' : followup ? 'Talk to answer' : 'Talk';
  talk.disabled = !connected || pending || state === 'processing';
  byId('send').disabled = !connected || pending || state === 'listening';
  byId('new').disabled = !connected || pending || state === 'listening';
  byId('stop').disabled = submitting || !pending && state !== 'listening' && state !== 'speaking' && !followup;
  byId('reconnect').hidden = connected;
}

function idle() {
  show('standby', followup ? 'Waiting for your answer' : 'Connected · Ready');
}
function append(speakerName, value, sources = []) {
  const row = document.createElement('p');
  const who = document.createElement('strong');
  who.textContent = speakerName;
  row.append(who, document.createTextNode(value));
  for (const source of sources) {
    try {
      const url = new URL(source.url);
      if (url.protocol !== 'https:' && url.protocol !== 'http:') continue;
      const link = document.createElement('a');
      link.href = url.href;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      link.textContent = source.title;
      row.append(link);
    } catch { /* Omit malformed links. */ }
  }
  transcript.append(row);
  transcript.scrollTop = transcript.scrollHeight;
}

async function request(path, options = {}, speech = false) {
  const response = await fetch(api + path, {
    ...options, cache: 'no-store', signal: AbortSignal.timeout(12000),
  });
  if (response.ok) return speech ? response.arrayBuffer() : response.json();
  const detail = await response.json().catch(() => ({}));
  const error = new Error(detail.error || 'SILAS returned an error.');
  error.status = response.status;
  throw error;
}

function post(path, data = {}) {
  return request(path, {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(data)});
}

function failure(error) {
  if (error.status === 401) {
    stopPlayback();
    pending = false;
    paired = false;
    connected = true;
    transcript.replaceChildren();
    byId('pairing').hidden = false;
    byId('conversation').hidden = true;
    show('standby', 'Connected · Pair this device');
  } else if (!error.status) {
    connected = false;
    show('disconnected', 'Disconnected · Reconnecting');
  } else {
    show('error', error.message);
  }
}

async function connect() {
  if (connecting) return;
  connecting = true;
  try {
    const info = await request('status');
    if (info.api !== 1) {
      connected = false;
      show('error', 'An app update is required.');
      worker?.update().catch(() => {});
      return;
    }
    if (!paired || !connected) {
      if (!pending) {
        transcript.replaceChildren();
        const archive = await request('history');
        for (const message of archive.history) {
          append(message.role === 'user' ? 'You' : 'SILAS', message.content, message.sources);
        }
        const turn = await request('turn');
        if (turn.busy) {
          pending = true;
          turnId = turn.id;
          seenReply = Boolean(turn.answer);
        }
      }
      connected = paired = true;
      byId('pairing').hidden = true;
      byId('conversation').hidden = false;
      if (pending) show('processing', 'Processing…');
      else if (mode !== 'speaking' && mode !== 'listening') idle();
    }
    byId('version').textContent = 'Host ' + info.build + ' · API ' + info.api;
  } catch (error) {
    failure(error);
  } finally {
    connecting = false;
  }
}

async function unlock() {
  if (mute.checked) return;
  try {
    audioContext ||= new (window.AudioContext || window.webkitAudioContext)();
    await audioContext.resume();
  } catch { /* Text replies remain available. */ }
}

function stopPlayback() {
  generation++;
  if (speaker) {
    speaker.onended = null;
    speaker.stop();
    speaker = null;
  }
}

function followupWindow() {
  clearTimeout(followupTimer);
  if (followup) {
    followupTimer = setTimeout(() => {
      followup = false;
      if (mode === 'standby') idle();
    }, followup * 1000);
  }
}

async function playReply() {
  const ticket = generation;
  if (!audioContext || audioContext.state !== 'running') {
    show('error', 'Tap Talk or Send to enable voice playback.');
    return;
  }
  show('speaking', 'Speaking');
  const bytes = await request('speech', {}, true);
  const buffer = await audioContext.decodeAudioData(bytes);
  if (ticket !== generation || mute.checked) return;
  speaker = audioContext.createBufferSource();
  speaker.buffer = buffer;
  speaker.connect(audioContext.destination);
  speaker.onended = () => {
    speaker = null;
    if (followup) void post('played', {id: turnId}).catch(() => {});
    followupWindow();
    idle();
  };
  speaker.start();
}

async function checkTurn() {
  if (checking || submitting || !pending || !connected || cancelling) return;
  const ticket = generation;
  checking = true;
  try {
    const turn = await request('turn');
    if (ticket !== generation) return;
    if (turn.id !== turnId) {
      pending = false;
      show('error', 'The host restarted or did not receive this request. Send it again if needed.');
      return;
    }
    if (turn.answer && !seenReply) {
      append('You', turn.text);
      append('SILAS', turn.answer, turn.sources);
      seenReply = true;
    }
    if (turn.busy) return;
    pending = false;
    followup = turn.followup || 0;
    if (turn.error) show('error', turn.error);
    else if (turn.audio && !mute.checked) await playReply();
    else { followupWindow(); idle(); }
  } catch (error) {
    if (ticket === generation) failure(error);
  } finally {
    checking = false;
  }
}

async function submit(path, body, type) {
  pending = true;
  submitting = true;
  turnId = crypto.randomUUID();
  seenReply = false;
  followup = false;
  show('processing', 'Processing…');
  try {
    if (type) await request(path, {method: 'POST', headers: {'Content-Type': type, 'X-Silas-Turn': turnId}, body});
    else await post(path, {...body, id: turnId});
  } catch (error) {
    // A lost response may hide a successful submission. Reconnect and check its turn.
    if (error.status) pending = false;
    failure(error);
  } finally {
    submitting = false;
    if (pending) byId('stop').disabled = false;
  }
}

function stopCapture(discard) {
  clearTimeout(captureTimer);
  if (recorder?.state === 'recording') {
    if (discard) recorder.onstop = null;
    recorder.stop();
  }
  stream?.getTracks().forEach(track => track.stop());
  stream = recorder = undefined;
}

async function startCapture() {
  if (!connected || pending || cancelling) return;
  if (mode === 'speaking') stopPlayback();
  void unlock();
  const ticket = ++generation;
  show('listening', 'Opening microphone…');
  talk.disabled = true;
  try {
    const input = await navigator.mediaDevices.getUserMedia({
      audio: {echoCancellation: true, noiseSuppression: true, channelCount: 1},
    });
    if (ticket !== generation || document.hidden) {
      input.getTracks().forEach(track => track.stop());
      return;
    }
    stream = input;
    const supported = ['audio/mp4', 'audio/webm;codecs=opus', 'audio/webm']
      .find(type => MediaRecorder.isTypeSupported(type));
    recorder = supported ? new MediaRecorder(stream, {mimeType: supported}) : new MediaRecorder(stream);
    const chunks = [];
    recorder.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
    recorder.onerror = () => {
      stopCapture(true);
      show('error', 'Recording failed. Try the microphone again.');
    };
    recorder.onstop = () => {
      const type = (chunks[0]?.type || '').split(';')[0];
      if (!chunks.length || !['audio/mp4', 'audio/webm'].includes(type)) {
        show('error', 'No usable recording. Try again.');
        return;
      }
      const recording = new Blob(chunks, {type});
      void submit(mute.checked ? 'muted-audio-turn' : 'audio-turn', recording, type);
    };
    recorder.start();
    captureTimer = setTimeout(() => stopCapture(false), 30000);
    show('listening', 'Listening · Tap to send');
  } catch {
    stopCapture(true);
    if (ticket === generation) show('error', 'Microphone unavailable. Check SILAS microphone permissions.');
  }
}

talk.addEventListener('click', () => {
  if (recorder) { void unlock(); stopCapture(false); }
  else void startCapture();
});
byId('text-form').addEventListener('submit', event => {
  event.preventDefault();
  const input = byId('message');
  const text = input.value.trim();
  if (!text || !connected || pending || cancelling) return;
  void unlock();
  stopPlayback();
  input.value = '';
  void submit('text-turn', {text, mute: mute.checked});
});
byId('stop').addEventListener('click', async () => {
  stopCapture(true);
  stopPlayback();
  followup = false;
  cancelling = true;
  try {
    if (connected) await post('cancel');
    if (pending) show('processing', 'Cancelling…');
    else idle();
  } catch (error) {
    failure(error);
  } finally {
    cancelling = false;
  }
});
byId('new').addEventListener('click', async () => {
  stopPlayback();
  try {
    await post('new');
    followup = false;
    transcript.replaceChildren();
    idle();
  } catch (error) {
    failure(error);
  }
});
byId('pair-form').addEventListener('submit', async event => {
  event.preventDefault();
  const input = byId('code');
  try {
    const value = input.value.trim();
    const code = value.includes('#pair=') ? value.split('#pair=')[1] : value;
    await post('pair', {code});
    input.value = '';
    byId('copy-code').hidden = true;
    await connect();
  } catch (error) {
    failure(error);
  }
});
byId('settings').onclick = () => byId('preferences').showModal();
mute.onchange = () => {
  localStorage.setItem('silas-mute', String(mute.checked));
  if (mute.checked && mode === 'speaking') {
    stopPlayback();
    idle();
  }
};
byId('reconnect').onclick = () => { void connect(); worker?.update().catch(() => {}); };
addEventListener('online', connect);
document.addEventListener('visibilitychange', () => {
  if (document.hidden && mode === 'listening') {
    stopPlayback();
    stopCapture(true);
    idle();
  }
  if (!document.hidden) {
    void connect();
    worker?.update().catch(() => {});
  }
});
setInterval(() => { if (connected) void checkTurn(); }, 450);
setInterval(() => { if (!document.hidden) void connect(); }, 5000);
void connect();

if ('serviceWorker' in navigator) {
  const update = byId('update');
  let applying = false;
  navigator.serviceWorker.register('/sw.js', {updateViaCache: 'none'}).then(registration => {
    worker = registration;
    update.hidden = !worker.waiting;
    worker.addEventListener('updatefound', () => {
      const candidate = worker.installing;
      candidate?.addEventListener('statechange', () => { update.hidden = !worker.waiting; });
    });
    setInterval(() => { if (!document.hidden) worker.update().catch(() => {}); }, 60000);
  }).catch(() => {});
  update.onclick = () => {
    if (pending || mode === 'listening' || mode === 'speaking') {
      status.textContent = 'Finish this turn before applying the update.';
      return;
    }
    applying = true;
    worker?.waiting?.postMessage('apply-update');
  };
  navigator.serviceWorker.addEventListener('controllerchange', () => {
    if (applying) location.reload();
  });
}
