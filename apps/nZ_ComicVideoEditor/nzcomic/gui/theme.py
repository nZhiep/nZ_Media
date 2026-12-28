"""Giao diện tối đồng bộ hệ sinh thái nZ System."""
from __future__ import annotations

from PySide6.QtGui import QColor, QPalette

QSS = """
QWidget { font-family: 'Segoe UI', sans-serif; font-size: 10pt; color: #e2e8f0; }
QMainWindow, QDialog { background: #0f1219; }
QToolBar { spacing: 8px; padding: 6px 10px; border: none; border-bottom: 1px solid #222938; background: #141822; }
QToolBar QToolButton, QPushButton {
    background: #1e2433; border: 1px solid #2d364b; border-radius: 7px;
    padding: 6px 13px; color: #e2e8f0; font-weight: 500;
}
QToolBar QToolButton:hover, QPushButton:hover { background: #283044; border-color: #3e4c69; }
QPushButton#primary, QToolButton#primary {
    background: #6366f1; border: 1px solid #818cf8; color: #ffffff; font-weight: 600;
}
QPushButton#primary:hover, QToolButton#primary:hover { background: #4f46e5; }
QPushButton#accent, QToolButton#accent {
    background: #0ea5e9; border: 1px solid #38bdf8; color: #ffffff; font-weight: 600;
}
QPushButton#accent:hover, QToolButton#accent:hover { background: #0284c7; }
QPushButton#danger { background: #991b1b; border: 1px solid #dc2626; color: #ffffff; font-weight: 600; }
QPushButton:disabled, QToolButton:disabled { background: #181c26; border-color: #232836; color: #5b6478; }
QGroupBox {
    background: #141923; border: 1px solid #242c3d; border-radius: 9px;
    margin-top: 12px; padding: 12px 10px 10px 10px;
}
QGroupBox::title {
    subcontrol-origin: margin; left: 12px; padding: 0 6px;
    color: #93c5fd; font-weight: 600;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit {
    background: #0d1017; border: 1px solid #283142; border-radius: 6px;
    padding: 5px 8px; selection-background-color: #4f46e5;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus {
    border-color: #6366f1;
}
QTabWidget::pane { border: 1px solid #242c3d; border-radius: 8px; background: #141923; }
QTabBar::tab {
    background: #11151e; border: 1px solid #222938; border-bottom: none;
    padding: 7px 15px; margin-right: 4px; border-top-left-radius: 7px; border-top-right-radius: 7px;
    color: #94a3b8;
}
QTabBar::tab:selected { background: #1e2536; color: #f8fafc; font-weight: 600; border-color: #3b4761; }
QTableWidget {
    background: #11151e; alternate-background-color: #151a25;
    gridline-color: #202736; border: 1px solid #242c3d; border-radius: 8px;
}
QHeaderView::section {
    background: #191f2c; color: #cbd5e1; font-weight: 600;
    padding: 6px 8px; border: none; border-right: 1px solid #252e40; border-bottom: 1px solid #252e40;
}
QProgressBar {
    background: #11151e; border: 1px solid #283142; border-radius: 6px;
    text-align: center; height: 20px; font-weight: 600;
}
QProgressBar::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4f46e5, stop:1 #0ea5e9); border-radius: 5px; }
QCheckBox { spacing: 7px; }
QSplitter::handle { background: #1e2534; }
"""


def apply_theme(app) -> None:
    app.setStyle("Fusion")
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor("#0f1219"))
    pal.setColor(QPalette.ColorRole.WindowText, QColor("#e2e8f0"))
    pal.setColor(QPalette.ColorRole.Base, QColor("#11151e"))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#161b26"))
    pal.setColor(QPalette.ColorRole.Text, QColor("#e2e8f0"))
    pal.setColor(QPalette.ColorRole.Button, QColor("#1e2433"))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor("#e2e8f0"))
    pal.setColor(QPalette.ColorRole.Highlight, QColor("#4f46e5"))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor("#64748b"))
    app.setPalette(pal)
    app.setStyleSheet(QSS)
