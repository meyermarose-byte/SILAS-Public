"""Qt interface and the existing queue-based voice turn worker."""
import argparse
import random
from pathlib import Path
import queue
import sqlite3
import sys
import threading
import time
from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextDocument, QTextDocumentFragment
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPushButton, QTextBrowser, QVBoxLayout, QWidget)
from .backend import Assistant, DELETION
from .config import Settings
from .command import command_text
from .research import ResearchedReply
from .diagnostics import TurnTiming
from .providers import ProviderError
from .eye import IrisWidget, STATES

def Recorder(device=None):
    # Preview stays independent of PortAudio and microphone availability.
    from .audio import Recorder as AudioRecorder
    return AudioRecorder(device)


def play(audio, cancelled, device=None):
    from .audio import play as play_audio
    return play_audio(audio, cancelled, device=device)


class InputFilter(QObject):
    def __init__(self, owner):
        super().__init__(owner.root)
        self.owner = owner

    def eventFilter(self, obj, event):
        app = self.owner
        kind = event.type()
        if kind == QEvent.Type.ApplicationDeactivate:
            app.finish_recording()
        if kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            app.finish_recording()
        if kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease) and event.key() == Qt.Key.Key_Space:
            if obj is app.talk or app.recording:
                if not event.isAutoRepeat():
                    (app.start_recording if kind == QEvent.Type.KeyPress else app.finish_recording)()
                return True
        if kind == QEvent.Type.Close and obj is app.root:
            app.close()
        return False

class SilasApp:
    def __init__(self, root, settings=None, preview=False):
        self.root, self.preview = root, preview
        self.diagnostics = bool(settings and settings.diagnostics)
        self.streaming = bool(settings and settings.fish_streaming)
        self.groq = self.fish = self.recorder = None
        self.settings = settings
        self.output_device = settings.output_device if settings else None
        self.wake = None
        self.wake_available = False
        self.wake_active = False
        self.cue_cancelled = threading.Event()
        self.backend = None
        self.mobile = None
        self.ack_cache = {}
        self.followup = False
        if not preview:
            self.backend = Assistant(settings)
            self.groq, self.fish = self.backend.groq, self.backend.fish
            self.recorder = Recorder(settings.input_device)
        self.history = []
        self.events = queue.Queue()
        self.cancelled = threading.Event()
        self.recording = self.busy = self.closed = False
        self.started = 0
        root.setWindowTitle('SILAS — visual preview' if preview else 'SILAS')
        root.resize(960, 900)
        root.setMinimumSize(520, 640)
        root.setStyleSheet('''
            QWidget { background: #070809; color: #b9b5ab; font: 13px "Segoe UI"; }
            QLabel#title { color: #d8b47a; font-size: 22px; letter-spacing: 6px; }
            QPushButton { background: #151617; border: 1px solid #343028;
                          border-radius: 5px; padding: 10px 16px; }
            QPushButton:hover { border-color: #98703b; color: #edc68b; }
            QPushButton:pressed { background: #392b19; }
            QPushButton:disabled { color: #595959; }
            QTextEdit { border: 0; background: #0c0d0e; padding: 10px; }
        ''')
        container = QWidget()
        root.setCentralWidget(container)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(28,20,28,20)
        header = QHBoxLayout()
        title = QLabel('SILAS')
        title.setObjectName('title')
        header.addWidget(title)
        header.addStretch()
        full = QPushButton('Full screen · F11')
        full.clicked.connect(self.toggle_fullscreen)
        if self.backend and settings.data_dir:
            from .mobile_setup import MobileSetup
            mobile_button = QPushButton("Mobile setup")
            self.mobile = MobileSetup(self, mobile_button)
            mobile_button.clicked.connect(self.mobile.show)
            header.addWidget(mobile_button)
        if self.backend:
            roku_button = QPushButton("Roku settings")
            roku_button.clicked.connect(self.show_roku_settings)
            header.addWidget(roku_button)
            if self.backend.media.library:
                favorites = QPushButton("Media favorites")
                favorites.clicked.connect(self.show_media_favorites)
                header.addWidget(favorites)
        header.addWidget(full)
        layout.addLayout(header)
        self.eye = IrisWidget()
        layout.addWidget(self.eye, 5)
        self.status = QLabel('Visual preview — no microphone or API connections.' if preview else 'Ready. Hold the button to speak.')
        self.status.setWordWrap(True)
        self.status.setAccessibleName('Current status')
        layout.addWidget(self.status)
        self.transcript = QTextBrowser()
        self.transcript.setOpenLinks(False)
        self.transcript.anchorClicked.connect(
            lambda url: self.groq.actions.execute("open_website", {"url": url.toString()}) if self.groq else None)
        self.transcript.setReadOnly(True)
        self.transcript.setAcceptRichText(False)
        self.transcript.setAccessibleName('Conversation transcript')
        layout.addWidget(self.transcript, 2)
        if not preview:
            self.message = QLineEdit()
            self.message.setPlaceholderText("Type a message or command and press Enter")
            self.message.returnPressed.connect(self.send_text)
            layout.addWidget(self.message)
        self.talk = QPushButton('Hold to talk')
        self.talk.setMinimumHeight(46)
        self.talk.pressed.connect(self.start_recording)
        self.talk.released.connect(self.finish_recording)
        layout.addWidget(self.talk)
        controls = QHBoxLayout()
        self.stop_button = QPushButton('Stop / cancel')
        self.stop_button.clicked.connect(self.stop_speech)
        self.stop_button.setEnabled(False)
        self.clear_button = QPushButton('New conversation')
        self.clear_button.clicked.connect(self.clear)
        controls.addWidget(self.stop_button)
        controls.addStretch()
        controls.addWidget(self.clear_button)
        layout.addLayout(controls)
        if preview:
            self.talk.setEnabled(False)
            self.clear_button.setEnabled(False)
            choices = QHBoxLayout()
            for state in STATES:
                button = QPushButton(state.title())
                button.clicked.connect(lambda checked=False, s=state: self.preview_state(s))
                choices.addWidget(button)
            layout.addLayout(choices)
            self.preview_timer = QTimer(root)
            self.preview_timer.timeout.connect(self.cycle_preview)
            self.preview_timer.start(4000)
        else:
            layout.addWidget(QLabel('Audio → Groq · Reply text → Fish Audio'))
        self.append('SILAS', 'I am listening. Let us see what the day thinks it can get away with.' if not preview else 'Select an iris state to inspect it.')
        if self.backend:
            for text, response in self.backend.recent_dialogue():
                self.append("You", text)
                self.append("SILAS", response)
                self.history.extend([{"role": "user", "content": text}, {"role": "assistant", "content": response}])
        self.input_filter = InputFilter(self)
        QApplication.instance().installEventFilter(self.input_filter)
        self.shortcuts = [QShortcut(QKeySequence('F11'),root), QShortcut(QKeySequence('Escape'),root)]
        self.shortcuts[0].activated.connect(self.toggle_fullscreen)
        self.shortcuts[1].activated.connect(root.showNormal)
        self.timer = QTimer(root)
        self.timer.timeout.connect(self.poll)
        self.timer.start(50)
        if not preview:
            from .wake import WakeListener
            self.wake = WakeListener(settings, lambda kind, data: self.events.put((kind, data)))
            if settings.wake_model:
                self.set_status('Loading local wake detection…', 'idle')

    def show_media_favorites(self):
        from .media_setup import MediaSetup
        dialog = MediaSetup(self.root, self.backend.media.library)
        dialog.exec()
        dialog.deleteLater()

    def show_roku_settings(self):
        from .roku_setup import RokuSetup
        dialog = RokuSetup(self.root, self.groq.roku)
        dialog.exec()
        dialog.deleteLater()

    def toggle_fullscreen(self):
        self.root.showNormal() if self.root.isFullScreen() else self.root.showFullScreen()

    def preview_state(self, state):
        self.preview_timer.stop()
        self.eye.set_state(state)
        self.status.setText(f'Preview · {state} — select another state to inspect it.')

    def cycle_preview(self):
        state = STATES[(STATES.index(self.eye.state)+1)%len(STATES)]
        self.eye.set_state(state)
        self.status.setText(f'Preview · {state} — automatic cycle every four seconds.')

    def append(self, speaker, text):
        cursor = self.transcript.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        plain = QTextCharFormat()
        cursor.setCharFormat(plain)
        research = speaker == "SILAS" and isinstance(text, ResearchedReply)
        if research:
            cursor.insertText(f"{speaker}:", plain)
            cursor.insertBlock(QTextBlockFormat(), plain)
            document = QTextDocument()
            document.setMarkdown(str(text), QTextDocument.MarkdownFeature.MarkdownDialectGitHub |
                                 QTextDocument.MarkdownFeature.MarkdownNoHTML)
            cursor.insertFragment(QTextDocumentFragment(document))
            cursor.insertBlock(QTextBlockFormat(), plain)
        else:
            cursor.insertText(f"{speaker}: {text}\n\n", plain)
        if speaker == "SILAS":
            for source in getattr(text, "sources", ()):
                link = QTextCharFormat()
                link.setAnchor(True)
                link.setAnchorHref(source.url)
                link.setFontUnderline(True)
                link.setForeground(self.transcript.palette().link())
                cursor.insertText(source.title[:150], link)
                cursor.insertBlock(QTextBlockFormat(), plain)
        cursor.setCharFormat(plain)
        self.transcript.setTextCursor(cursor)
        self.transcript.ensureCursorVisible()

    def set_status(self, text, state):
        self.status.setText(text)
        self.eye.set_state(state)

    def start_recording(self):
        if self.preview or self.closed or self.busy or self.recording:
            return
        try:
            if self.wake is not None:
                self.wake.pause()
            self.recorder.start()
        except Exception:
            self.set_status('Could not open microphone. Check Windows permissions and INPUT_DEVICE.', 'error')
            self.resume_wake()
            return
        self.recording = True
        self.started = time.monotonic()
        self.clear_button.setEnabled(False)
        self.talk.setText('Release to send')
        self.set_status('Listening… release to send (30 seconds maximum).', 'listening')

    def finish_recording(self):
        if not self.recording or self.closed:
            return
        self.recording = False
        self.turn_timing = TurnTiming(self.diagnostics)
        self.turn_timing.mark('recording_release')
        try:
            with self.turn_timing.stage('recording_finalization'):
                wav = self.recorder.stop()
            self.turn_timing.mark('recording_finalized')
        except Exception as exc:
            self.set_status(str(exc) if isinstance(exc, ValueError) else 'Could not finish recording. Check your microphone.', 'error')
            self.turn_timing.report()
            self.ready()
            self.resume_wake()
            return
        self.start_turn(wav)

    def send_text(self):
        if self.closed or self.busy or self.recording:
            return
        text = self.message.text().strip()
        if not text:
            return
        self.message.clear()
        if self.wake:
            self.wake.pause()
        self.turn_timing = TurnTiming(self.diagnostics)
        self.start_turn(text)

    def stop_speech(self):
        self.cancelled.set()
        if self.followup and self.wake and self.wake.session is not None:
            self.wake.pause()
            self.events.put(("done", None))

    def confirm_delete(self, command):
        if self.closed or self.cancelled.is_set():
            return False
        result = threading.Event()
        answer = []
        self.events.put(("confirm_delete", (command, result, answer)))
        while not result.wait(.1):
            if self.closed or self.cancelled.is_set():
                return False
        return bool(answer and answer[0])

    def start_turn(self, wav):
        self.busy = True
        self.cancelled.clear()
        self.talk.setEnabled(False)
        self.talk.setText('Working…')
        self.clear_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.set_status('Thinking…' if isinstance(wav, str) else 'Transcribing…', 'thinking')
        history = [dict(message) for message in self.history]
        threading.Thread(target=self.run_turn, args=(wav,history), daemon=True).start()

    def run_turn(self, wav, history):
        trace = getattr(self, 'turn_timing', None) or TurnTiming()
        with trace.activate():
            self._run_turn(wav, history, trace)

    def _run_turn(self, wav, history, trace):
        try:
            if isinstance(wav, str):
                text = wav
            else:
                with trace.stage('whisper_transcription'):
                    text = self.groq.transcribe(wav)
                trace.mark('transcription_complete')
            if self.cancelled.is_set():
                return
            if getattr(self, 'wake_active', False):
                stripped = command_text(text)
                if text and not stripped and not getattr(self, "followup", False):
                    acknowledgement = self.acknowledge(trace)
                    if acknowledgement and not self.cancelled.is_set():
                        self.events.put(("listen_followup", None))
                    return
                text = stripped
                if not text:
                    return
            if not text:
                raise ProviderError("No words recognised. Please try again.")
            self.events.put(("user", text))
            with trace.stage('groq_reply_including_tools'):
                backend = getattr(self, "backend", None)
                answer = backend.reply(history, text, confirm_delete=self.confirm_delete, cancelled=self.cancelled) if backend else self.groq.reply(history, text)
            trace.mark('response_ready')
            if self.cancelled.is_set():
                return
            self.events.put(("answer", (text, answer)))
            output_device = getattr(self, 'output_device', None)
            output = {} if output_device is None else {'device': output_device}
            manual_followup = backend is not None and backend.pending and backend.pending[0] == "youtube_keyboard"
            expects_reply = not isinstance(wav, str) and backend is not None and backend.pending and not manual_followup
            if getattr(self, 'streaming', False):
                from .audio import play_pcm
                # Enable Stop during network preparation, too. No implicit billed retry.
                self.events.put(("voice_pending", None))
                play_pcm(self.fish.chunks(answer, cancelled=self.cancelled), self.cancelled,
                         on_started=lambda: self.events.put(("speaking", None)), **output)
            else:
                with trace.stage("tts_generation"):
                    audio = self.fish.synthesize(answer)
                if not self.cancelled.is_set():
                    self.events.put(("speaking", None))
                    play(audio, self.cancelled, **output)
            if manual_followup and not self.cancelled.is_set():
                backend.activate_followup()
            if expects_reply and not self.cancelled.is_set():
                self.events.put(("listen_followup", None))
        except ProviderError as exc:
            self.events.put(("error", str(exc)))
        except Exception:
            self.events.put(("error", "Audio or response processing failed. Check your audio devices and provider settings. Any completed reply remains above."))
        finally:
            trace.mark('turn_complete')
            trace.report()
            self.events.put(("done", None))

    def acknowledge(self, trace):
        options = ("Yes?", "I'm listening.", "At your service.")
        recent = getattr(self, "last_ack", None)
        text = random.choice([option for option in options if option != recent])
        self.last_ack = text
        cache = getattr(self, "ack_cache", {})
        self.events.put(("voice_pending", None))
        with trace.stage("acknowledgement_tts"):
            if text not in cache:
                cache[text] = self.fish.synthesize(text)
        if self.cancelled.is_set():
            return False
        self.events.put(("speaking", None))
        device = getattr(self, "output_device", None)
        play(cache[text], self.cancelled, **({} if device is None else {"device": device}))
        return True

    def resume_wake(self):
        if not self.wake_available or self.recording or self.busy or self.closed:
            return
        try:
            self.wake.start()
        except Exception:
            self.wake_available = False
            self.set_status('Could not open the wake microphone. Hold to talk is available.', 'error')

    def standby(self):
        message = (f'Standby. Say {self.settings.wake_phrase} or hold to talk.' if self.wake_available
                   else 'Ready. Hold the button to speak.')
        self.set_status(message, 'idle')

    def play_cue(self, cancelled):
        try:
            play(Path(self.settings.wake_sound).read_bytes(), cancelled, self.output_device)
        except Exception:
            self.events.put(('cue_error', 'Activation sound unavailable. Check SILAS_WAKE_SOUND and OUTPUT_DEVICE.'))

    def handle_wake(self, kind, data):
        if kind == 'wake_detected' and isinstance(data, tuple):
            data, captured, began, detected = data
            self.turn_timing = TurnTiming(self.diagnostics, origin=captured)
            if self.diagnostics:
                self.turn_timing.durations["wake_inference"] = round((detected - began) * 1000, 3)
            self.turn_timing.mark("wake_detected", detected)
        if kind == 'wake_ready':
            self.wake_available = True
            self.resume_wake()
            if not self.recording and not self.busy and self.wake_available:
                self.standby()
        elif kind == 'wake_error':
            token, message = data
            if token is None or token is self.wake.session:
                self.wake.pause()
                self.wake_available = False
                if self.wake_active:
                    self.cue_cancelled.set()
                    self.wake_active = False
                    self.followup = False
                    if getattr(self, "backend", None):
                        self.backend.end_followup()
                    self.ready()
                self.append('Notice', message)
                if not self.recording and not self.busy:
                    self.set_status(message, 'error')
        elif kind == 'wake_detected' and data is self.wake.session:
            self.wake_active = self.busy = True
            self.talk.setEnabled(False)
            self.clear_button.setEnabled(False)
            self.set_status('Wake detected.', 'wake')
            QTimer.singleShot(180, self.show_wake_listening)
            if self.settings.wake_sound:
                self.cue_cancelled = threading.Event()
                threading.Thread(target=self.play_cue, args=(self.cue_cancelled,), daemon=True).start()
        elif kind == 'wake_audio':
            token, wav, *capture_metrics = data
            if token is self.wake.session and self.wake_active:
                self.wake.pause()
                self.cue_cancelled.set()
                if wav is None:
                    self.events.put(("done", None))
                    return
                ended, silence = capture_metrics or (time.monotonic(), 0)
                if not getattr(self, "turn_timing", None) or getattr(self, "followup", False):
                    self.turn_timing = TurnTiming(self.diagnostics, origin=ended)
                self.turn_timing.mark("end_of_speech_capture", ended)
                if self.diagnostics and capture_metrics:
                    self.turn_timing.durations["capture_trailing_silence"] = round(silence * 1000, 3)
                if getattr(self, "followup", False) and getattr(self, "backend", None):
                    self.backend.activate_followup()
                self.start_turn(wav)

    def show_wake_listening(self):
        if not self.closed and self.wake_active and self.eye.state == 'wake':
            self.set_status('Listening…', 'listening')

    def ready(self):
        self.busy = False
        self.talk.setEnabled(not self.preview)
        self.talk.setText('Hold to talk')
        self.clear_button.setEnabled(not self.preview)
        self.stop_button.setEnabled(False)

    def poll(self):
        if self.closed:
            return
        if self.recording and time.monotonic()-self.started >= 30:
            self.finish_recording()
        while True:
            try:
                kind, data = self.events.get_nowait()
            except queue.Empty:
                break
            if kind.startswith('wake_'):
                self.handle_wake(kind, data)
            elif kind == 'cue_error':
                self.append('Notice', data)
            elif kind == 'user':
                self.append('You', data)
                self.set_status('Thinking…', 'thinking')
            elif kind == "confirm_delete":
                command, complete, answer = data
                answer.append(QMessageBox.question(
                    self.root, "Confirm memory deletion", f"Permanently {command.lower()}?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                ) == QMessageBox.StandardButton.Yes)
                complete.set()
            elif kind == "listen_followup":
                self.followup = True
                self.listen_after_ack = True
            elif kind == 'answer':
                text, answer = data
                self.append('SILAS', answer)
                command = command_text(text).strip().rstrip(".!?").casefold()
                if answer == "Deleted." and command in ("delete history", "delete all memory"):
                    self.history.clear()
                    self.transcript.clear()
                    self.append("SILAS", answer)
                elif not DELETION.fullmatch(command) and not command.startswith(("remember ", "recall", "review memory", "review history")) \
                        and not (getattr(self, "backend", None) and self.backend.memory and (
                            self.backend.memory.private(text) or self.backend.memory.private(answer))):
                    self.history.extend([{'role':'user','content':text}, {'role':'assistant','content':answer}])
                self.history = self.history[-20:]
                self.set_status('Preparing voice…', 'thinking')
            elif kind == 'voice_pending':
                self.stop_button.setEnabled(True)
            elif kind == 'speaking':
                self.set_status('Speaking…', 'speaking')
                self.stop_button.setEnabled(True)
            elif kind == 'error':
                self.append('Notice', data)
                self.set_status(data, 'error')
            elif kind == 'done':
                if getattr(self, "listen_after_ack", False):
                    self.listen_after_ack = False
                    if not self.cancelled.is_set() and self.wake:
                        try:
                            self.wake_active = True
                            self.wake.start(followup=True)
                            if getattr(self, "backend", None):
                                self.backend.activate_followup()
                                self.backend.groq.diagnostic("microphone", "follow-up capture opened")
                            self.set_status("Listening for your command…", "listening")
                            continue
                        except Exception:
                            self.append("Notice", "I couldn’t reopen the microphone for your follow-up.")
                if getattr(self, "followup", False) and getattr(self, "backend", None):
                    pending = self.backend.pending
                    if not pending or pending[0] != "youtube_keyboard":
                        self.backend.end_followup()
                self.followup = False
                self.wake_active = False
                self.ready()
                self.resume_wake()
                if self.eye.state != 'error':
                    self.standby()

    def clear(self):
        if self.busy or self.recording:
            return
        if getattr(self, "backend", None):
            self.backend.new_conversation()
        self.history.clear()
        self.transcript.clear()
        self.standby()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.cancelled.set()
        self.cue_cancelled.set()
        if self.wake is not None:
            self.wake.close()
        self.timer.stop()
        self.eye.timer.stop()
        if self.preview:
            self.preview_timer.stop()
        QApplication.instance().removeEventFilter(self.input_filter)
        if getattr(self, "mobile", None):
            self.mobile.timer.stop()
            self.mobile.stop()
        if getattr(self, "backend", None) is not None:
            self.backend.close()
        if self.recorder is not None:
            self.recorder.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description='SILAS amber iris interface')
    parser.add_argument('--preview', action='store_true', help='Preview all eye states without keys or audio devices')
    parser.add_argument('--fullscreen', action='store_true', help='Start in full-screen mode (Escape exits)')
    parser.add_argument('--list-audio-devices', action='store_true', help='List PortAudio devices and exit')
    args = parser.parse_args(argv)
    if args.list_audio_devices:
        import sounddevice as sd
        print(sd.query_devices())
        return 0
    application = QApplication.instance() or QApplication(sys.argv[:1])
    root = QMainWindow()
    settings = None
    if not args.preview:
        try:
            settings = Settings.load()
        except OSError:
            QMessageBox.critical(root, "SILAS setup", "SILAS could not read its settings.")
            return 1
        except ValueError as exc:
            QMessageBox.critical(root, 'SILAS setup', str(exc))
            return 1
    try:
        interface = SilasApp(root, settings, preview=args.preview)
    except (OSError, sqlite3.Error):
        QMessageBox.critical(root, "SILAS setup", "SILAS could not read its data directory. Check folder access and restart.")
        return 1
    application.aboutToQuit.connect(interface.close)
    root.showFullScreen() if args.fullscreen else root.show()
    return application.exec()
