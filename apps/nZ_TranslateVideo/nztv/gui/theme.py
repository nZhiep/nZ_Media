"""Giao diện tối thống nhất với các app nZ khác (nZ CaptionVideo), nâng cấp kiểu biên tập CapCut."""
from PySide6.QtGui import QColor, QPalette

QSS = """
QToolBar { spacing: 6px; padding: 4px 6px; border: none; background: #141821; border-bottom: 1px solid #222836; }
QToolBar QToolButton { padding: 5px 10px; border-radius: 6px; font-weight: 500; }
QToolBar QToolButton:hover { background: #242b3a; }
QPushButton { padding: 5px 11px; border-radius: 6px; background: #222837; border: 1px solid #2f3749; color: #e2e8f0; }
QPushButton:hover { background: #2b3347; border-color: #3d4860; }
QPushButton:pressed { background: #1c2230; }
QPushButton:disabled { color: #5a6274; background: #181c26; border-color: #222735; }
QPushButton[compact="true"] { padding: 3px 8px; font-size: 11px; border-radius: 5px; }
QPushButton[compact="true"]:checked { background: #263a59; border-color: #60a5fa; color: #f8fafc; }
QPushButton[sectionToggle="true"] { text-align: left; padding: 4px 8px; font-size: 11px; font-weight: 600; color: #f0a8a8; background: #161b26; border: 1px solid #262e3f; border-radius: 5px; }
QPushButton[sectionToggle="true"]:hover { background: #1e2535; border-color: #3a465f; }
QWidget#sideRail { background: #131720; border-left: 1px solid #242c3c; }
QPushButton[railTab="true"] { padding: 6px 2px; font-size: 11px; font-weight: 600; background: #181d28; border: 1px solid #273044; border-radius: 5px; color: #cbd5e1; }
QPushButton[railTab="true"]:hover { background: #232b3c; color: white; }
QPushButton[railTab="true"][active="true"] { background: #2a2028; border-color: #ef4444; color: #ffffff; }
QWidget#coverBar { background: #131822; border-bottom: 1px solid #242c3c; }
QWidget#miniLogBox { background: #121620; border-top: 1px solid #242c3c; }
QPushButton#primary { background: #ef4444; color: white; font-weight: 600; border: none; }
QPushButton#primary:hover { background: #f26262; }
QPushButton#primary:disabled { background: #3a2a2e; color: #7b6b6f; }
QPushButton#accent { background: #0e7490; color: #f0f9ff; font-weight: 600; border: 1px solid #155e75; }
QPushButton#accent:hover { background: #0891b2; }
QPushButton#accent:disabled { background: #1a2d36; color: #5b727d; border-color: #20313a; }
QWidget#timelineBar { background: #151a24; border-top: 1px solid #262e3e; border-bottom: 1px solid #262e3e; }
QWidget#playerBar { background: #151a24; border-top: 1px solid #222836; border-radius: 6px; }
QGroupBox { border: 1px solid #272e3d; border-radius: 8px; margin-top: 12px; padding: 8px 6px 6px 6px; background: #141822; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; color: #f0a8a8; font-weight: 600; }
QTabWidget::pane { border: 1px solid #272e3d; border-radius: 6px; background: #131720; }
QTabBar::tab { padding: 5px 10px; background: #161a22; border: 1px solid #272e3d; border-bottom: none; border-top-left-radius: 5px; border-top-right-radius: 5px; margin-right: 2px; }
QTabBar::tab:selected { background: #232a3a; color: white; font-weight: 600; }
QTabBar::tab:hover:!selected { background: #1c2230; }
QTableWidget { gridline-color: #242a37; background: #10141d; alternate-background-color: #141925; selection-background-color: #2a3a58; border: 1px solid #252c3b; border-radius: 5px; }
QHeaderView::section { background: #191f2b; padding: 4px 6px; border: none; border-right: 1px solid #262c3b; border-bottom: 1px solid #262c3b; font-weight: 600; color: #cbd5e1; }
QComboBox, QSpinBox, QDoubleSpinBox { background: #181d28; border: 1px solid #2c3446; border-radius: 5px; padding: 3px 6px; }
QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover { border-color: #42506b; }
QProgressBar { border: 1px solid #2a303c; border-radius: 5px; text-align: center; height: 15px; background: #10141c; font-size: 11px; }
QProgressBar::chunk { background: #ef4444; border-radius: 4px; }
QSlider::groove:horizontal { height: 5px; background: #2a3140; border-radius: 2px; }
QSlider::handle:horizontal { background: #f87171; width: 12px; margin: -4px 0; border-radius: 6px; }
QSlider::sub-page:horizontal { background: #ef4444; border-radius: 2px; }
QScrollBar:horizontal { height: 10px; background: #10141c; border: none; }
QScrollBar::handle:horizontal { background: #2e374b; border-radius: 4px; min-width: 28px; }
QScrollBar::handle:horizontal:hover { background: #43506c; }
QScrollBar:vertical { width: 10px; background: #10141c; border: none; }
QScrollBar::handle:vertical { background: #2e374b; border-radius: 4px; min-height: 28px; }
QScrollBar::handle:vertical:hover { background: #43506c; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QSplitter::handle { background: #1e2432; }
QSplitter::handle:hover { background: #ef4444; }
QPlainTextEdit#log { background: #0d1017; font-family: Consolas, monospace; font-size: 11px; border: 1px solid #222836; border-radius: 5px; }
"""


def apply(app) -> None:
    app.setStyle("Fusion")
    p = QPalette()
    bg, base, text = QColor("#12151c"), QColor("#181c25"), QColor("#dfe5ef")
    for role, col in ((QPalette.ColorRole.Window, bg), (QPalette.ColorRole.WindowText, text),
                      (QPalette.ColorRole.Base, base), (QPalette.ColorRole.AlternateBase, QColor("#1d222c")),
                      (QPalette.ColorRole.Text, text), (QPalette.ColorRole.Button, QColor("#1f2430")),
                      (QPalette.ColorRole.ButtonText, text), (QPalette.ColorRole.Highlight, QColor("#ef4444")),
                      (QPalette.ColorRole.HighlightedText, QColor("white")), (QPalette.ColorRole.ToolTipBase, base),
                      (QPalette.ColorRole.ToolTipText, text), (QPalette.ColorRole.PlaceholderText, QColor("#6b7385"))):
        p.setColor(role, col)
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText, QPalette.ColorRole.WindowText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor("#5a6274"))
    app.setPalette(p)
    app.setStyleSheet(QSS)
