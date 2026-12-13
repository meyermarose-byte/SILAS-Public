"""Desktop editor for the shared media favorites."""
import sqlite3

from PySide6.QtWidgets import (QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QMessageBox, QPushButton, QVBoxLayout)

from .media import favorite_ref


class MediaSetup(QDialog):
    def __init__(self, parent, library):
        super().__init__(parent)
        self.setWindowTitle("Media favorites")
        self.resize(560, 370)
        self.library = library
        layout = QVBoxLayout(self)
        self.items = QListWidget()
        self.items.currentRowChanged.connect(self.load)
        layout.addWidget(self.items)
        form = QFormLayout()
        self.name = QLineEdit()
        self.link = QLineEdit()
        self.link.setPlaceholderText("YouTube URL, video ID, or app: Netflix")
        self.destination = QComboBox()
        self.destination.addItems(["TV", "Computer"])
        form.addRow("Name", self.name)
        form.addRow("Link or app", self.link)
        form.addRow("Destination", self.destination)
        layout.addLayout(form)
        controls = QHBoxLayout()
        for label, action in (("New", self.clear), ("Save", self.save), ("Remove", self.remove)):
            button = QPushButton(label)
            button.clicked.connect(action)
            controls.addWidget(button)
        self.status = QLabel()
        layout.addLayout(controls)
        layout.addWidget(self.status)
        self.refresh()

    def refresh(self):
        self.rows = self.library.list()
        self.items.clear()
        for name, ref, _ in self.rows:
            self.items.addItem(f"{name} · {ref.kind}")

    def load(self, index):
        if not 0 <= index < len(self.rows):
            return
        name, ref, destination = self.rows[index]
        self.name.setText(name)
        self.link.setText(ref.url or f"app: {ref.value}")
        self.destination.setCurrentIndex(0 if destination == "tv" else 1)

    def clear(self):
        self.items.setCurrentRow(-1)
        self.name.clear()
        self.link.clear()
        self.name.setFocus()

    def save(self):
        name = self.name.text().strip()
        index = self.items.currentRow()
        old = self.rows[index][0] if 0 <= index < len(self.rows) else None
        ref = favorite_ref(self.link.text())
        try:
            self.library.save(name, ref, self.destination.currentText().lower(), old_name=old)
        except (ValueError, sqlite3.Error) as exc:
            self.status.setText(str(exc) if isinstance(exc, ValueError) else "Couldn’t update media favorites.")
            return
        self.refresh()
        self.clear()
        self.status.setText("Favorite saved.")

    def remove(self):
        index = self.items.currentRow()
        if index < 0:
            return
        name = self.rows[index][0]
        if QMessageBox.question(self, "Remove favorite?", f"Remove {name}?",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            try:
                self.library.remove(name)
            except sqlite3.Error:
                self.status.setText("Couldn’t remove the favorite.")
                return
            self.refresh()
            self.clear()
            self.status.setText("Favorite removed.")
