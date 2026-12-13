"""Desktop settings and asynchronous Roku controls."""
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QComboBox, QDialog, QFormLayout, QGridLayout, QLineEdit, QPushButton,
                               QPlainTextEdit, QSpinBox, QVBoxLayout)

from .roku import INPUT_NAMES, local_address


class RokuSetup(QDialog):
    def __init__(self, parent, roku):
        super().__init__(parent)
        self.roku = roku
        self.setWindowTitle("Roku settings and diagnostics")
        self.resize(620, 520)
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="silas-roku-settings")
        self.task = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        layout = QVBoxLayout(self)
        fields = QFormLayout()
        self.address = QLineEdit(roku.ip)
        self.name = QLineEdit(roku.device_name or roku.info.get("friendly-device-name", ""))
        fields.addRow("Television IPv4", self.address)
        fields.addRow("Television name", self.name)
        layout.addLayout(fields)
        grid = QGridLayout()
        self.buttons = []
        operations = (("Save and test", self.configure), ("Test connection", lambda: roku.execute("query", "device-info")),
                      ("Rediscover television", self.rediscover),
                      ("Refresh installed apps", lambda: roku.execute("query", "apps")),
                      ("Volume up", lambda: roku.execute("VolumeUp", 1)),
                      ("Volume down", lambda: roku.execute("VolumeDown", 1)),
                      ("Toggle mute", lambda: roku.execute("VolumeMute")),
                      ("Home", lambda: roku.execute("Home")),
                      ("HDMI 2", lambda: roku.execute("InputHDMI2")))
        for index, (label, operation) in enumerate(operations):
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, fn=operation: self.run(fn))
            grid.addWidget(button, index // 3, index % 3)
            self.buttons.append(button)
        layout.addLayout(grid)
        probe = QFormLayout()
        self.key = QComboBox()
        for label, code in (("Up", "Up"), ("Down", "Down"), ("Left", "Left"), ("Right", "Right"),
                            ("Select / OK", "Select"), ("Back", "Back"), ("Play / pause", "Play"),
                            ("Volume up", "VolumeUp"), ("Volume down", "VolumeDown"),
                            ("Rewind", "Rev"), ("Fast-forward", "Fwd"), ("Literal character", "Literal")):
            self.key.addItem(label, code)
        self.count = QSpinBox()
        self.count.setRange(1, 20)
        self.character = QLineEdit()
        self.character.setMaxLength(1)
        self.character.setPlaceholderText("For a keyboard test only")
        probe.addRow("Direct Roku key", self.key)
        probe.addRow("Number of presses", self.count)
        probe.addRow("Test character", self.character)
        send = QPushButton("Send direct key and compare state")
        send.clicked.connect(self.probe)
        self.buttons.append(send)
        probe.addRow(send)
        layout.addLayout(probe)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        layout.addWidget(self.output)
        self.render()
        self.finished.connect(lambda: self.pool.shutdown(wait=False, cancel_futures=True))

    def probe(self):
        key = self.key.currentData()
        count = self.count.value()
        character = self.character.text()
        self.run(lambda: self.roku.probe_key(key, count, character=character))

    def configure(self):
        address, name = self.config_values
        if address and not local_address(address):
            return "Enter a private IPv4 address from Settings → Network → About on the TV."
        with self.roku.lock:
            if address != self.roku.ip:
                self.roku.ip = address
                self.roku.identity = ""
                self.roku.catalog_at = 0.0
                self.roku.identity_checked_at = 0.0
                self.roku.info.clear()
                self.roku.capabilities.clear()
            self.roku.device_name = name
            self.roku.save_device()
        return self.roku.execute("query", "device-info")

    def rediscover(self):
        if self.roku.rediscover():
            return "Found the configured Roku at " + self.roku.ip + "."
        return ("The configured Roku did not respond to discovery. Power it on and verify the address. "
                "Test the connection once to identify the TV before it changes address.")

    def run(self, operation):
        if self.task:
            return
        self.config_values = (self.address.text().strip(), self.name.text().strip())
        for button in self.buttons:
            button.setEnabled(False)
        self.output.setPlainText("Waiting for the Roku…")
        self.task = self.pool.submit(operation)
        self.timer.start(150)

    def poll(self):
        if not self.task.done():
            return
        self.timer.stop()
        try:
            result = self.task.result()
        except Exception:
            result = "Roku diagnostics could not complete the request."
        self.task = None
        self.address.setText(self.roku.ip)
        for button in self.buttons:
            button.setEnabled(True)
        self.render(result)

    def render(self, result=""):
        roku = self.roku
        info = roku.info.copy()
        aliases = {"PlayStation / PS5 default": "HDMI 2",
                   **{name: INPUT_NAMES[key] for name, key in roku.aliases.items()}}
        installed = ", ".join(label for _, label in roku.catalog) or "Refresh installed apps"
        fields = {
            "Television": roku.device_name or info.get("friendly-device-name") or "Roku",
            "Address": roku.ip or "Unconfigured",
            "Connection / HTTP": roku.last_http or "Run Test connection",
            "Model": info.get("model-name") or info.get("model-number") or "Unknown",
            "Roku OS": " ".join(filter(None, (info.get("software-version"), info.get("software-build")))) or "Unknown",
            "Last reported power mode": info.get("power-mode") or "Unknown",
            "Last successful communication": roku.last_success or "None",
            "Last command": roku.last_command or "None",
            "Capabilities": ", ".join(f"{key}: {value}" for key, value in
                                      {**roku.capabilities, **{k: v for k, v in info.items()
                                       if k.startswith("supports-") and v}}.items()) or "Test the connection",
            "Installed apps": installed,
            "Input aliases": ", ".join(f"{key} → {value}" for key, value in aliases.items()),
        }
        if exchange := roku.exchange_report():
            fields["Last HTTP exchange"] = exchange
        self.output.setPlainText((str(result) + "\n\n" if result else "") +
                                 "\n\n".join(f"{key}\n{value}" for key, value in fields.items()))
