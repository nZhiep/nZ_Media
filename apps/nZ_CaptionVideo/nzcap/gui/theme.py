"""Giao diện tối."""
from PySide6.QtGui import QColor, QPalette

QSS = """
QWidget { font-size: 10pt; }
QToolBar { spacing: 6px; padding: 4px; border: none; background: #161a22; }
QToolBar QToolButton { padding: 6px 12px; border-radius: 6px; }
QToolBar QToolButton:hover { background: #262c38; }
QToolButton#primary, QPushButton#primary { background: #2f6fed; color: white; font-weight: 600; }
QToolButton#primary:hover, QPushButton#primary:hover { background: #4a82f0; }
QToolButton#primary:disabled, QPushButton#primary:disabled { background: #2a3142; color: #6b7385; }
QGroupBox { border: 1px solid #2a303c; border-radius: 8px; margin-top: 14px; padding: 8px 6px 6px 6px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #9fb3d9; }
QTabWidget::pane { border: 1px solid #2a303c; border-radius: 6px; }
QTabBar::tab { padding: 7px 14px; }
QTableWidget { gridline-color: #262b35; }
QHeaderView::section { background: #1b2029; padding: 4px; border: none; border-right: 1px solid #262b35; }
QProgressBar { border: 1px solid #2a303c; border-radius: 5px; text-align: center; height: 16px; }
QProgressBar::chunk { background: #2f6fed; border-radius: 4px; }
QSlider::groove:horizontal { height: 5px; background: #2a303c; border-radius: 2px; }
QSlider::handle:horizontal { background: #9fb3d9; width: 12px; margin: -5px 0; border-radius: 6px; }
QSlider::sub-page:horizontal { background: #2f6fed; border-radius: 2px; }
"""


def apply(app) -> None:
    app.setStyle("Fusion")
    p = QPalette()
    bg, base, text = QColor("#12151c"), QColor("#181c25"), QColor("#dfe5ef")
    p.setColor(QPalette.ColorRole.Window, bg)
    p.setColor(QPalette.ColorRole.WindowText, text)
    p.setColor(QPalette.ColorRole.Base, base)
    p.setColor(QPalette.ColorRole.AlternateBase, QColor("#1d222c"))
    p.setColor(QPalette.ColorRole.Text, text)
    p.setColor(QPalette.ColorRole.Button, QColor("#1f2430"))
    p.setColor(QPalette.ColorRole.ButtonText, text)
    p.setColor(QPalette.ColorRole.Highlight, QColor("#2f6fed"))
    p.setColor(QPalette.ColorRole.HighlightedText, QColor("white"))
    p.setColor(QPalette.ColorRole.ToolTipBase, base)
    p.setColor(QPalette.ColorRole.ToolTipText, text)
    p.setColor(QPalette.ColorRole.PlaceholderText, QColor("#6b7385"))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText, QPalette.ColorRole.WindowText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor("#5a6274"))
    app.setPalette(p)
    app.setStyleSheet(QSS)
