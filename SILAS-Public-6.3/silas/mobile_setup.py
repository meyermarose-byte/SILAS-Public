"""Windows desktop controls for the optional home-network listener."""

from pathlib import Path
import os
import sqlite3
import subprocess
import sys

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout)
import qrcode

from .mobile import Mobile
from .mobile_tls import atomic, private_ip, suggested_ip


class MobileSetup:
    def __init__(self, app, button):
        self.app = app
        self.button = button
        self.folder = app.settings.data_dir / "mobile"
        self.config = self.folder / "network-address.txt"
        self.service = None
        self.address = ""
        self.error = ""
        self.dialog = None
        try:
            if self.config.exists():
                self.address = self.config.read_text(encoding="utf-8").strip()
        except OSError:
            self.error = "Could not read mobile settings."
        self.timer = QTimer(app.root)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(3000)
        self.refresh()

    def start(self):
        try:
            self.service = Mobile(self.app.backend, self.folder, self.address)
            self.error = ""
        except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
            self.error = f"Could not start mobile HTTPS. Check the address, port and certificate files. ({exc})"

    def refresh(self):
        if self.address and not self.service:
            self.start()
        try:
            if self.service:
                self.service.renew_certificate()
            devices = self.service.devices() if self.service else []
        except (OSError, sqlite3.Error, ValueError):
            devices = []
        online = sum(device[2] for device in devices)
        self.button.setText(f"Mobile · {online} online" if online else "Mobile setup")
        if self.dialog is None:
            return
        self.server_label.setText(self.service.origin if self.service else self.error or "Mobile server off")
        for widget in (self.pair_button, self.cert_button, self.firewall_button):
            widget.setEnabled(self.service is not None)
        if devices != self.displayed:
            selected = self.devices.currentItem()
            current = selected.data(Qt.ItemDataRole.UserRole) if selected else None
            self.devices.clear()
            for identifier, label, active in devices:
                entry = QListWidgetItem(f"{label} · {'Connected' if active else 'Offline'}")
                entry.setData(Qt.ItemDataRole.UserRole, identifier)
                self.devices.addItem(entry)
                if identifier == current:
                    self.devices.setCurrentItem(entry)
            self.displayed = devices

    def show(self):
        dialog = self.dialog = QDialog(self.app.root)
        dialog.setWindowTitle("SILAS mobile setup")
        dialog.setMinimumWidth(465)
        layout = QVBoxLayout(dialog)
        self.server_label = QLabel()
        self.server_label.setWordWrap(True)
        self.server_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.server_label)
        try:
            default_ip = suggested_ip()
        except OSError:
            default_ip = ""
        self.input = QLineEdit(self.address or default_ip)
        self.input.setPlaceholderText("Reserved Windows IPv4 address")
        layout.addWidget(QLabel("Windows home-network IPv4 address"))
        layout.addWidget(self.input)
        self.enable = QPushButton("Save address and start")
        self.enable.clicked.connect(self.save_address)
        layout.addWidget(self.enable)
        disable = QPushButton("Turn off mobile server")
        disable.clicked.connect(self.disable)
        layout.addWidget(disable)
        tip = QLabel("Reserve this address in your router. Install and trust the SILAS certificate "
                     "on your iPhone first. Scan the QR in Safari, add SILAS to Home Screen, "
                     "then open it and paste the pairing code.")
        tip.setWordWrap(True)
        layout.addWidget(tip)
        self.cert_button = QPushButton("Show iPhone certificate file")
        self.cert_button.clicked.connect(self.show_certificate)
        layout.addWidget(self.cert_button)
        self.firewall_button = QPushButton("Allow home Wi-Fi in Windows Firewall")
        self.firewall_button.clicked.connect(self.configure_firewall)
        self.firewall_button.setVisible(sys.platform == "win32")
        layout.addWidget(self.firewall_button)
        self.pair_button = QPushButton("Generate pairing code and QR")
        self.pair_button.clicked.connect(self.invite)
        layout.addWidget(self.pair_button)
        self.qr = QLabel()
        self.qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.qr)
        self.code = QLineEdit()
        self.code.setReadOnly(True)
        self.code.setPlaceholderText("One-time pairing code")
        layout.addWidget(self.code)
        self.devices = QListWidget()
        self.devices.setMaximumHeight(105)
        self.displayed = None
        layout.addWidget(QLabel("Paired devices"))
        layout.addWidget(self.devices)
        revoke = QPushButton("Revoke selected device")
        revoke.clicked.connect(self.revoke)
        layout.addWidget(revoke)
        if sys.platform == "win32" and self.launcher().is_file():
            startup = QCheckBox("Start SILAS when I sign in to Windows")
            startup.setChecked(self.startup_enabled())
            startup.toggled.connect(self.set_startup)
            layout.addWidget(startup)
        self.refresh()
        dialog.exec()
        self.dialog = None

    def save_address(self):
        try:
            address = str(private_ip(self.input.text().strip()))
            if self.address and self.address != address and QMessageBox.question(
                    self.dialog, "Change mobile address?",
                    "Changing the address changes the installed app’s URL. Change it only if the old address cannot be restored.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
            self.folder.mkdir(parents=True, exist_ok=True)
            atomic(self.config, address.encode())
            if self.service and address != self.address:
                self.stop()
            self.address = address
            self.refresh()
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self.dialog, "Mobile setup", str(exc))

    def disable(self):
        try:
            self.config.unlink(missing_ok=True)
        except OSError:
            QMessageBox.warning(self.dialog, "Mobile setup", "Could not save the mobile server setting.")
            return
        self.address = self.error = ""
        self.stop()
        self.refresh()

    def stop(self):
        if self.service:
            self.service.close()
            self.service = None
        if self.dialog:
            self.qr.clear()
            self.code.clear()

    def configure_firewall(self):
        import ctypes

        script = Path(__file__).with_name("mobile_firewall.ps1")
        powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / (
            "System32/WindowsPowerShell/v1.0/powershell.exe")
        # Read the bundled script as a literal command so execution policy and
        # Mark-of-the-Web need not be changed for the profile or machine.
        escaped_script = str(script).replace("'", "''")
        command = f"& ([scriptblock]::Create([IO.File]::ReadAllText('{escaped_script}'))) '{self.address}'"
        import base64
        encoded = base64.b64encode(command.encode("utf-16-le")).decode("ascii")
        arguments = f"-NoLogo -NoProfile -EncodedCommand {encoded}"
        result = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", str(powershell), arguments, str(script.parent), 1)
        if result <= 32:
            QMessageBox.warning(self.dialog, "Mobile setup", "Windows did not open the firewall setup.")

    def show_certificate(self):
        public = self.folder / "SILAS Home Network CA.cer"
        if sys.platform == "win32":
            subprocess.Popen(["explorer.exe", "/select,", str(public)])
        else:
            QMessageBox.information(self.dialog, "iPhone certificate", str(public))

    def invite(self):
        link = self.service.invite()
        qr = qrcode.QRCode(box_size=1)
        qr.add_data(link)
        qr.make()
        matrix = qr.get_matrix()
        dimension = len(matrix)
        image = QImage(dimension, dimension, QImage.Format.Format_RGB32)
        image.fill(QColor("white"))
        black = QColor("black")
        for y, row in enumerate(matrix):
            for x, occupied in enumerate(row):
                if occupied:
                    image.setPixelColor(x, y, black)
        self.qr.setPixmap(QPixmap.fromImage(image).scaled(dimension * 4, dimension * 4))
        self.code.setText(link.split("#pair=", 1)[1])
        self.code.selectAll()
        self.code.setFocus()
        QApplication.clipboard().setText(self.code.text())

    def revoke(self):
        item = self.devices.currentItem()
        if self.service and item and QMessageBox.question(
                self.dialog, "Revoke mobile access?", "This device will need a new pairing code to connect.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            try:
                self.service.revoke(item.data(Qt.ItemDataRole.UserRole))
                self.refresh()
            except sqlite3.Error:
                QMessageBox.warning(self.dialog, "Mobile setup", "Device access could not be updated.")

    def launcher(self):
        return self.app.settings.data_dir / "Launch SILAS.cmd"

    @staticmethod
    def startup_key():
        return r"Software\Microsoft\Windows\CurrentVersion\Run"

    def startup_enabled(self):
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.startup_key()) as key:
                winreg.QueryValueEx(key, "SILAS")
            return True
        except FileNotFoundError:
            return False

    def set_startup(self, enabled):
        import winreg

        try:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, self.startup_key(), 0,
                                   winreg.KEY_SET_VALUE) as key:
                if enabled:
                    cmd = os.environ.get("COMSPEC", "cmd.exe")
                    winreg.SetValueEx(key, "SILAS", 0, winreg.REG_SZ,
                                      f'"{cmd}" /d /c ""{self.launcher()}""')
                else:
                    winreg.DeleteValue(key, "SILAS")
        except OSError:
            QMessageBox.warning(self.dialog, "Mobile setup", "Could not change Windows startup.")
