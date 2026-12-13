"""Logótipos dos jogos dos Perfis.

O SafeOti não distribui logótipos de marcas: usa o ícone do próprio executável
do jogo instalado no PC (o mesmo que o Windows mostra no ambiente de trabalho).

Ordem de procura para cada perfil:

1. ``ui/game_logos/<id>.png`` (ou ``.svg``), se existir: permite pôr uma imagem
   oficial, com autorização, sem mexer no código;
2. o ícone do executável escolhido pelo utilizador ou encontrado pelo SafeOti;
3. nada: a página mantém o ícone de linha do perfil.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
from typing import Dict, Iterable, Optional, Tuple

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter, QPainterPath, QPixmap

log = logging.getLogger("safeoti.ui.game_logos")

_cache: Dict[Tuple[str, int], Optional[QPixmap]] = {}


def _logo_dir() -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "ui", "game_logos")


def _bundled(profile_id: str) -> Optional[QImage]:
    for ext in (".png", ".svg", ".ico", ".jpg"):
        path = os.path.join(_logo_dir(), profile_id + ext)
        if os.path.isfile(path):
            image = QImage(path)
            if not image.isNull():
                return image
    return None


def exe_icon(path: str, size: int = 256) -> Optional[QImage]:
    """Ícone embutido num .exe, no maior tamanho disponível até ``size`` (só Windows)."""
    if sys.platform != "win32" or not path or not os.path.isfile(path):
        return None
    try:
        user32 = ctypes.windll.user32
        for want in (size, 128, 64, 48, 32):
            hicon = ctypes.c_void_p()
            icon_id = ctypes.c_uint()
            count = user32.PrivateExtractIconsW(ctypes.c_wchar_p(path), 0, want, want,
                                                ctypes.byref(hicon), ctypes.byref(icon_id), 1, 0)
            if count < 1 or not hicon.value:
                continue
            try:
                image = QImage.fromHICON(hicon.value)
            finally:
                user32.DestroyIcon(hicon)
            if not image.isNull():
                return image
    except (OSError, AttributeError, ValueError) as exc:
        log.debug("Ícone de %s indisponível: %s", path, exc)
    return None


def _rounded(image: QImage, size: int, radius_ratio: float) -> QPixmap:
    scale = 2
    full = size * scale
    pm = QPixmap(full, full)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    if radius_ratio > 0:
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, full, full), full * radius_ratio, full * radius_ratio)
        painter.setClipPath(clip)
    scaled = image.scaled(full, full, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    x = (full - scaled.width()) / 2
    y = (full - scaled.height()) / 2
    painter.drawImage(QRectF(x, y, scaled.width(), scaled.height()), scaled)
    painter.end()
    pm.setDevicePixelRatio(scale)
    return pm


def logo(profile_id: str, exe_paths: Iterable[str], size: int = 34) -> Optional[QPixmap]:
    """Logótipo do jogo de ``profile_id`` com ``size`` px, ou None se não houver."""
    paths = [p for p in exe_paths if p]
    key = (profile_id + "|" + "|".join(paths).lower(), size)
    if key in _cache:
        return _cache[key]
    result: Optional[QPixmap] = None
    image = _bundled(profile_id)
    if image is not None:
        result = _rounded(image, size, 0.22)
    else:
        for path in paths:
            icon = exe_icon(path)
            if icon is not None:
                result = _rounded(icon, size, 0.0)  # o ícone já tem a forma desenhada pelo jogo
                break
    _cache[key] = result
    return result
