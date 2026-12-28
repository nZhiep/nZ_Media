"""Dark Theme hiện đại đồng bộ phong cách nZ System (accent Cyan #06b6d4)."""

from __future__ import annotations

from PySide6.QtWidgets import QApplication

STYLESHEET = """
QMainWindow, QDialog {
    background-color: #0b1120;
    color: #f1f5f9;
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 13px;
}

QWidget {
    color: #f1f5f9;
}

QFrame#Card {
    background-color: #111827;
    border: 1px solid #1e293b;
    border-radius: 12px;
}

QFrame#TaskCard {
    background-color: #131c31;
    border: 1px solid #24324d;
    border-radius: 10px;
}

QFrame#TaskCard:hover {
    border-color: #06b6d4;
}

QLabel#TitleLabel {
    font-size: 18px;
    font-weight: 700;
    color: #f8fafc;
}

QLabel#SubtitleLabel {
    font-size: 12px;
    color: #94a3b8;
}

QLabel#SectionTitle {
    font-size: 13px;
    font-weight: 600;
    color: #cbd5e1;
}

QLabel#BadgePlatform {
    background-color: #164e63;
    color: #67e8f9;
    border-radius: 6px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 700;
}

QLabel#BadgeFormat {
    background-color: #1e293b;
    color: #cbd5e1;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 2px 7px;
    font-size: 11px;
    font-weight: 600;
}

QPlainTextEdit, QLineEdit {
    background-color: #0f172a;
    color: #f8fafc;
    border: 1px solid #334155;
    border-radius: 8px;
    padding: 8px 10px;
    selection-background-color: #0891b2;
}

QPlainTextEdit:focus, QLineEdit:focus {
    border-color: #06b6d4;
}

QComboBox, QSpinBox {
    background-color: #0f172a;
    color: #f8fafc;
    border: 1px solid #334155;
    border-radius: 8px;
    padding: 6px 10px;
    min-height: 20px;
}

QComboBox:hover, QSpinBox:hover {
    border-color: #06b6d4;
}

QComboBox::drop-down {
    border: none;
    width: 24px;
}

QComboBox QAbstractItemView {
    background-color: #0f172a;
    color: #f8fafc;
    border: 1px solid #334155;
    selection-background-color: #0891b2;
}

QPushButton {
    background-color: #1e293b;
    color: #f1f5f9;
    border: 1px solid #334155;
    border-radius: 8px;
    padding: 7px 14px;
    font-weight: 600;
}

QPushButton:hover {
    background-color: #273549;
    border-color: #475569;
}

QPushButton:pressed {
    background-color: #0f172a;
}

QPushButton#PrimaryBtn {
    background-color: #06b6d4;
    color: #042f2e;
    border: none;
    font-weight: 700;
    padding: 9px 20px;
}

QPushButton#PrimaryBtn:hover {
    background-color: #22d3ee;
}

QPushButton#PrimaryBtn:pressed {
    background-color: #0891b2;
}

QPushButton#WarnBtn {
    background-color: #7c2d12;
    color: #fed7aa;
    border: 1px solid #c2410c;
}

QPushButton#WarnBtn:hover {
    background-color: #9a3412;
}

QPushButton#CookiePill {
    background-color: #0f293a;
    color: #67e8f9;
    border: 1px solid #155e75;
    border-radius: 14px;
    padding: 5px 12px;
    font-size: 12px;
}

QPushButton#CookiePill:hover {
    background-color: #164e63;
}

QProgressBar {
    background-color: #0f172a;
    border: 1px solid #1e293b;
    border-radius: 5px;
    height: 8px;
    text-align: center;
}

QProgressBar::chunk {
    background-color: #06b6d4;
    border-radius: 4px;
}

QScrollArea {
    border: 1px solid #1e293b;
    border-radius: 12px;
    background-color: #0e1628;
}

QWidget#QueueContainer {
    background-color: #0e1628;
}

QScrollBar:vertical {
    background: #0b1120;
    width: 8px;
    margin: 0;
}

QScrollBar::handle:vertical {
    background: #334155;
    border-radius: 4px;
    min-height: 24px;
}

QScrollBar::handle:vertical:hover {
    background: #475569;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
"""


def apply(app: QApplication) -> None:
    app.setStyle("Fusion")
    app.setStyleSheet(STYLESHEET)
