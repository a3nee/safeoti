"""Tema claro/escuro e identidade visual "Monitor Vital".

Identidade do SafeOti: o monitor de sinais vitais do PC.

* grafite quase preto + verde-lima de sinal (``LIME``), iguais nos dois temas;
* barra lateral, ecrãs de monitor e moldura da janela sempre escuros;
* fundo das páginas em papel de eletrocardiograma (grelha milimétrica);
* Bahnschrift (DIN, incluída no Windows) para títulos e números.

As cores fixas da identidade (constantes abaixo) não estão em ``DARK``, por
isso não mudam com o tema.

O tema claro é a referência: ``styles.qss`` e o código usam as cores claras.
O tema escuro é obtido trocando cada cor clara pela equivalente escura
(``DARK``), por isso basta escrever ``theme.c("#111111")`` no código e as
folhas de estilo continuam escritas só uma vez.
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
from typing import Dict

log = logging.getLogger("safeoti.theme")

# Cor clara -> cor escura. Cinzentos invertidos (o preto passa a quase branco,
# o branco a cinzento muito escuro) e o vermelho de perigo um pouco mais claro.
DARK: Dict[str, str] = {
    "#ffffff": "#151815",
    "#fafafa": "#121412",
    "#f5f5f5": "#262626",
    "#f3f3f3": "#282828",
    "#f0f0f0": "#2a2a2a",
    "#efefef": "#2b2b2b",
    "#eeeeee": "#2e2e2e",
    "#ececec": "#323232",
    "#e3e3e3": "#3a3a3a",
    "#dedede": "#404040",
    "#dddddd": "#404040",
    "#dbdbdb": "#424242",
    "#c9c9c9": "#555555",
    "#bdbdbd": "#5e5e5e",
    "#b5b5b5": "#686868",
    "#b0b0b0": "#6e6e6e",
    "#a3a3a3": "#7a7a7a",
    "#9a9a9a": "#858585",
    "#8a8a8a": "#9a9a9a",
    "#6b6b6b": "#a8a8a8",
    "#5c5c5c": "#b4b4b4",
    "#3d3d3d": "#cfcfcf",
    "#333333": "#d6d6d6",
    "#111111": "#ececec",
    "#000000": "#ffffff",
    "#c62828": "#ef5350",
    "#fdf3f3": "#3a2222",
    "#f0caca": "#6b3434",
    "#2e7d32": "#66bb6a",
    "#e8f5e9": "#1f3321",
    "#b26a00": "#ffb74d",
    "#fff8e1": "#3a3120",
    "#f3e3b5": "#5a4a26",
    "#f4f4f5": "#121212",
    "#e9e9ea": "#303030",
    "#f7f7f8": "#242424",
    "#b71c1c": "#e57373",
    # Papel e linhas do tema claro "Monitor Vital"
    "#eef0ea": "#0a0c0a",
    "#e3e7dc": "#141814",
    "#d8ddd1": "#1b201b",
    "#dde1d7": "#272c26",
    "#f6f7f3": "#1b1f1b",
    "#eaf8b8": "#26310f",
    "#4d7c0f": "#b5e35a",
    "#edf5dc": "#1d2a12",
}

# --------------------------------------------------------------------------- #
# Identidade (cores fixas: iguais nos dois temas)
# --------------------------------------------------------------------------- #
LIME = "#c8f23c"          # verde-lima de sinal (cor da marca)
LIME_HOVER = "#d8fa6c"
LIME_DEEP = "#9ec51f"     # contorno de botões lima sobre fundo claro
ON_LIME = "#0b0d0a"       # texto/ícones sobre lima
GRAPHITE = "#0d0f0d"      # barra lateral, moldura da janela, ecrãs
GRAPHITE_2 = "#161a16"    # superfícies sobre grafite
GRAPHITE_3 = "#232823"    # linhas sobre grafite
GRAPHITE_4 = "#3a413a"    # contornos sobre grafite
SCREEN_TEXT = "#eef2ea"   # texto sobre grafite
SCREEN_MUTED = "#8b9388"  # texto secundário sobre grafite
SCREEN_SOFT = "#c2c9bd"

DISPLAY_FONT = "Bahnschrift"   # títulos e números (instrumento)
MONO_FONT = "Cascadia Mono"     # leituras pequenas


def display_font(point_size: float, weight: int = 600, condensed: bool = False):
    """Fonte de "instrumento" para números e títulos (Bahnschrift, com alternativas)."""
    from PySide6.QtGui import QFont

    font = QFont()
    font.setFamilies([DISPLAY_FONT + (" SemiCondensed" if condensed else ""), DISPLAY_FONT,
                      "Segoe UI Variable Display", "Segoe UI"])
    font.setPointSizeF(point_size)
    font.setWeight(QFont.Weight(weight))
    return font


# Papel de eletrocardiograma: quadrículas de 8 px, linha mais forte a cada 40 px.
GRID_MINOR = 8
GRID_MAJOR = 40


def grid_brush():
    """Pincel com a grelha do fundo das páginas, nas cores do tema ativo."""
    from PySide6.QtGui import QBrush, QPainter, QPen, QPixmap

    scale = 2
    size = GRID_MAJOR * scale
    pm = QPixmap(size, size)
    pm.fill(qcolor("#eef0ea"))
    painter = QPainter(pm)
    minor = QPen(qcolor("#e3e7dc"))
    minor.setWidth(1)
    painter.setPen(minor)
    for i in range(GRID_MINOR, GRID_MAJOR, GRID_MINOR):
        painter.drawLine(i * scale, 0, i * scale, size)
        painter.drawLine(0, i * scale, size, i * scale)
    major = QPen(qcolor("#d8ddd1"))
    major.setWidth(1)
    painter.setPen(major)
    painter.drawLine(0, 0, size, 0)
    painter.drawLine(0, 0, 0, size)
    painter.end()
    pm.setDevicePixelRatio(scale)
    return QBrush(pm)


def style_window_frame(window) -> None:
    """Barra de título grafite e contorno lima (Windows 11; ignorado noutros sistemas)."""
    import sys

    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        hwnd = wintypes.HWND(int(window.winId()))
        dwm = ctypes.windll.dwmapi

        def colorref(hex_color: str) -> ctypes.c_uint:
            r, g, b = int(hex_color[1:3], 16), int(hex_color[3:5], 16), int(hex_color[5:7], 16)
            return ctypes.c_uint(r | (g << 8) | (b << 16))

        dark = ctypes.c_int(1)
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))  # modo escuro
        for attribute, value in ((35, GRAPHITE), (36, SCREEN_TEXT), (34, LIME)):  # legenda, texto, contorno
            ref = colorref(value)
            dwm.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(ref), ctypes.sizeof(ref))
    except Exception:  # noqa: BLE001 - só aparência
        log.debug("Não foi possível pintar a moldura da janela", exc_info=True)


_HEX = re.compile(r"#[0-9a-fA-F]{6}\b")
_dark = False


def resolve(choice: str) -> bool:
    """Converte a escolha das definições ("sistema", "claro", "escuro") em escuro sim/não."""
    if choice == "escuro":
        return True
    if choice == "claro":
        return False
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication

        return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except Exception:  # noqa: BLE001 — Qt antigo ou sem aplicação
        return False


def set_dark(dark: bool) -> None:
    global _dark
    _dark = bool(dark)


def is_dark() -> bool:
    return _dark


def c(color: str) -> str:
    """Devolve a cor do tema ativo para uma cor escrita no tema claro."""
    if not _dark:
        return color
    return DARK.get(color.lower(), color)


def qcolor(color: str):
    from PySide6.QtGui import QColor

    return QColor(c(color))


def recolor(text: str) -> str:
    """Troca todas as cores #rrggbb de um texto (QSS, SVG) pelas do tema ativo."""
    if not _dark:
        return text
    return _HEX.sub(lambda m: DARK.get(m.group(0).lower(), m.group(0)), text)


def themed_asset_dir(ui_dir: str, names=("check.svg", "dash.svg", "arrow-up.svg", "arrow-down.svg")) -> str:
    """Pasta com os SVG usados pelo QSS já recoloridos para o tema ativo.

    No tema claro é a própria pasta ui/. No escuro, os ficheiros são copiados
    (recoloridos) para uma pasta temporária.
    """
    if not _dark:
        return ui_dir
    out = os.path.join(tempfile.gettempdir(), "SafeOti-tema-escuro")
    try:
        os.makedirs(out, exist_ok=True)
        for name in names:
            src = os.path.join(ui_dir, name)
            with open(src, encoding="utf-8") as fh:
                svg = fh.read()
            svg = _recolor_svg(svg)
            with open(os.path.join(out, name), "w", encoding="utf-8") as fh:
                fh.write(svg)
    except OSError as exc:
        log.warning("Não foi possível preparar os ícones do tema escuro: %s", exc)
        return ui_dir
    return out


def _recolor_svg(svg: str) -> str:
    # Os SVG usam nomes/hex curtos às vezes; normaliza os mais comuns.
    for short, full in (('"black"', '"#000000"'), ('"white"', '"#ffffff"'), ('"#000"', '"#000000"'), ('"#fff"', '"#ffffff"')):
        svg = svg.replace(short, full)
    return recolor(svg)


def apply_palette(app) -> None:
    """Paleta Qt coerente com o tema (menus de contexto, diálogos nativos, etc.)."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QPalette

    hints = app.styleHints()
    if hasattr(hints, "setColorScheme"):
        try:
            hints.setColorScheme(Qt.ColorScheme.Dark if _dark else Qt.ColorScheme.Light)
        except Exception:  # noqa: BLE001
            pass
    text = QColor(c("#111111"))
    base = QColor(c("#ffffff"))
    palette = QPalette()
    for role, color in (
        (QPalette.Window, base),
        (QPalette.WindowText, text),
        (QPalette.Base, base),
        (QPalette.AlternateBase, QColor(c("#fafafa"))),
        (QPalette.Text, text),
        (QPalette.Button, base),
        (QPalette.ButtonText, text),
        (QPalette.ToolTipBase, text),
        (QPalette.ToolTipText, base),
        (QPalette.Highlight, QColor(LIME)),
        (QPalette.HighlightedText, QColor(ON_LIME)),
        (QPalette.PlaceholderText, QColor(c("#9a9a9a"))),
        (QPalette.Link, text),
    ):
        palette.setColor(role, color)
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        palette.setColor(QPalette.Disabled, role, QColor(c("#b5b5b5")))
    app.setPalette(palette)


def load_stylesheet(ui_dir: str) -> str:
    """Lê ui/styles.qss, substitui {UI_DIR} e aplica as cores do tema ativo."""
    path = os.path.join(ui_dir, "styles.qss")
    try:
        with open(path, encoding="utf-8") as fh:
            qss = fh.read()
    except OSError as exc:
        log.warning("Folha de estilo não encontrada (%s): %s", path, exc)
        return ""
    asset_dir = themed_asset_dir(ui_dir).replace("\\", "/")
    return recolor(qss.replace("{UI_DIR}", asset_dir))


def apply(app, choice: str) -> None:
    """Aplica o tema escolhido à aplicação inteira (paleta + QSS)."""
    from ui.common import resource_path

    set_dark(resolve(choice))
    apply_palette(app)
    app.setStyleSheet(load_stylesheet(resource_path("ui")))
    log.info("Tema aplicado: %s (%s)", choice, "escuro" if _dark else "claro")
