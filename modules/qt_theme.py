"""Shared Light and Dark Qt palettes and persistent desktop theme menus."""

import re

from PySide6.QtGui import QActionGroup, QColor, QPalette
from PySide6.QtWidgets import QApplication, QMenu, QWidget


def theme_palette(theme):
    """Build a complete Qt palette for the requested light or dark appearance."""
    dark = theme == "dark"
    colors = {
        QPalette.Window: "#202124" if dark else "#f0f0f0",
        QPalette.WindowText: "#f1f3f4" if dark else "#202124",
        QPalette.Base: "#292b2f" if dark else "#ffffff",
        QPalette.AlternateBase: "#303238" if dark else "#f5f6f7",
        QPalette.Text: "#f1f3f4" if dark else "#202124",
        QPalette.Button: "#34373c" if dark else "#e8e8e8",
        QPalette.ButtonText: "#f1f3f4" if dark else "#202124",
        QPalette.Light: "#52565d" if dark else "#ffffff",
        QPalette.Midlight: "#464a51" if dark else "#e0e0e0",
        QPalette.Mid: "#42464d" if dark else "#b9b9b9",
        QPalette.Dark: "#15171a" if dark else "#9b9b9b",
        QPalette.Shadow: "#101114" if dark else "#707070",
        QPalette.Highlight: "#386fa8" if dark else "#2879bd",
        QPalette.HighlightedText: "#ffffff",
        QPalette.ToolTipBase: "#303238" if dark else "#fffde7",
        QPalette.ToolTipText: "#f1f3f4" if dark else "#202124",
        QPalette.PlaceholderText: "#a6abb3" if dark else "#6a6a6a",
        QPalette.Link: "#8ab4f8" if dark else "#1959ab",
        QPalette.LinkVisited: "#c9a4ea" if dark else "#7040a0",
    }
    palette = QPalette()
    for role, color in colors.items():
        palette.setColor(role, QColor(color))
    disabled = QColor("#858b94" if dark else "#929292")
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText, QPalette.PlaceholderText):
        palette.setColor(QPalette.Disabled, role, disabled)
    palette.setColor(QPalette.Disabled, QPalette.Highlight, QColor("#42464d" if dark else "#d4d4d4"))
    palette.setColor(QPalette.Disabled, QPalette.HighlightedText, disabled)
    return palette


# The original custom desktop styles use these dark colors. Keep their sizing,
# contrast roles and existing dark appearance while supplying light alternatives.
LIGHT_STYLE_COLORS = {
    "#202124": "#f0f0f0", "#292b2f": "#f5f6f7", "#2a2c30": "#e5e7e9",
    "#2f3136": "#ffffff", "#2f80ed": "#2879bd", "#3c4043": "#e8e8e8",
    "#4b4f58": "#b9bec6", "#5f6368": "#a5acb5", "#8b9098": "#737983",
    "#aeb4bd": "#626a76", "#c9d1d9": "#41464d", "#d6d9df": "#3d4652",
    "#f1f3f4": "#202124", "#6ea8fe": "#2879bd", "#ffffff": "#202124",
    "#f8d866": "#805600",
}


def theme_stylesheet(stylesheet, theme):
    """Adapt the suite's legacy dark CSS colors for a light UI, keeping layout rules intact."""
    if theme == "light":
        return re.sub(r"#[0-9a-fA-F]{6}\b", lambda match: LIGHT_STYLE_COLORS.get(
            match.group().lower(), match.group()), stylesheet)
    return stylesheet


def add_theme_menu(window, settings, *, default="dark", on_change=None):
    """Install File → Theme, restore its preference and return a callable theme setter.

    ``on_change`` receives the selected theme after Qt's palette is applied, for
    custom styles or render surfaces that need an explicit refresh.
    """
    file_menu = window.file_menu
    quit_action = window.quit_action
    preceding = file_menu.actions()[-2:-1]
    before = preceding[0] if preceding and preceding[0].isSeparator() else quit_action
    menu = QMenu("&Theme", file_menu)
    file_menu.insertMenu(before, menu)
    if before is quit_action:
        file_menu.insertSeparator(quit_action)
    group = QActionGroup(window)
    group.setExclusive(True)
    actions = window.theme_actions = {}

    def set_theme(theme, *, remember=True):
        if theme not in actions:
            theme = default
        app = QApplication.instance()
        if app.style().objectName().lower() != "fusion":
            app.setStyle("Fusion")
        app.setPalette(theme_palette(theme))
        actions[theme].setChecked(True)
        if remember:
            settings.setValue("appearance/theme", theme)
            settings.sync()
        if on_change is not None:
            on_change(theme)
        # Qt stylesheets cache palette-derived colors when first applied. Reapply
        # local styles against the new palette, including styles that only set fonts.
        for widget in (window, *window.findChildren(QWidget)):
            stylesheet = widget.styleSheet()
            if stylesheet:
                widget.setStyleSheet("")
                widget.setPalette(app.palette())
                widget.setStyleSheet(stylesheet)

    for theme in ("light", "dark"):
        action = menu.addAction(theme.title())
        action.setCheckable(True)
        group.addAction(action)
        action.triggered.connect(lambda _checked, choice=theme: set_theme(choice))
        actions[theme] = action
    set_theme(settings.value("appearance/theme", default, type=str), remember=False)
    return set_theme
