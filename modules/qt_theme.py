"""Shared Light and Dark Qt palettes for the desktop project editors."""

from PySide6.QtGui import QColor, QPalette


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
