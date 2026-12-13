"""Componentes visuais partilhados: controlo segmentado, barras em tabelas e cartão de destaque."""

from __future__ import annotations

from typing import List, Optional, Sequence

from PySide6.QtCore import QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from ui import theme

# Papéis de dados usados pelos delegados (para não colidirem com os das páginas).
ROLE_FRACTION = Qt.UserRole + 40   # 0..1 (comprimento da barra)
ROLE_SUBTEXT = Qt.UserRole + 41    # segunda linha (descrição)
ROLE_GROUP = Qt.UserRole + 42      # True nas linhas de título de grupo
ROLE_TONE = Qt.UserRole + 43       # "success" | "muted" | "warning" | "error" (cor do texto do estado)


# --------------------------------------------------------------------------- #
# Controlo segmentado
# --------------------------------------------------------------------------- #
class SegmentedControl(QFrame):
    """Separadores em forma de cápsula (substitui pares de botões "ligado/desligado")."""

    changed = Signal(int)

    def __init__(self, labels: Sequence[str], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("Segmented")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(2)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self.buttons: List[QPushButton] = []
        for index, text in enumerate(labels):
            btn = QPushButton(text)
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            self._group.addButton(btn, index)
            layout.addWidget(btn)
            self.buttons.append(btn)
        if self.buttons:
            self.buttons[0].setChecked(True)
        # Os segmentos nunca encolhem (o texto ficaria cortado).
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._group.idClicked.connect(self.changed.emit)

    def current(self) -> int:
        return self._group.checkedId()

    def set_current(self, index: int, emit: bool = True) -> None:
        if 0 <= index < len(self.buttons) and index != self.current():
            self.buttons[index].setChecked(True)
            if emit:
                self.changed.emit(index)


# --------------------------------------------------------------------------- #
# Cartão de destaque
# --------------------------------------------------------------------------- #
class HeroStat(QWidget):
    """Par valor/legenda para o lado direito de um cartão de destaque."""

    def __init__(self, caption: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(1)
        self.value = QLabel("—")
        self.value.setObjectName("HeroStatValue")
        self.caption = QLabel(caption)
        self.caption.setObjectName("HeroStatCaption")
        layout.addWidget(self.value)
        layout.addWidget(self.caption)

    def set_value(self, text: str) -> None:
        self.value.setText(text)


def hero_divider() -> QFrame:
    line = QFrame()
    line.setObjectName("HeroDivider")
    line.setFrameShape(QFrame.NoFrame)
    return line


# --------------------------------------------------------------------------- #
# Delegados
# --------------------------------------------------------------------------- #
def _ink(option: QStyleOptionViewItem) -> QColor:
    selected = bool(option.state & QStyle.State_Selected)
    return QColor(option.palette.color(QPalette.HighlightedText if selected else QPalette.Text))


class BarDelegate(QStyledItemDelegate):
    """Texto alinhado à direita com uma barra de proporção (ROLE_FRACTION) à esquerda."""

    def __init__(self, parent=None, text_sample: str = "999,9 MB") -> None:
        super().__init__(parent)
        self._sample = text_sample

    def paint(self, painter: QPainter, option, index) -> None:  # noqa: D401
        fraction = index.data(ROLE_FRACTION)
        if fraction is None:
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        opt.text = ""
        widget = opt.widget
        style = widget.style() if widget else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, widget)

        ink = _ink(opt)
        rect = opt.rect.adjusted(10, 0, -10, 0)
        text_w = opt.fontMetrics.horizontalAdvance(self._sample) + 12
        bar_w = max(16, rect.width() - text_w)
        bar = QRectF(rect.left(), rect.center().y() - 2.5, bar_w, 5)

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        track = QColor(ink)
        track.setAlpha(28)
        painter.setBrush(track)
        painter.drawRoundedRect(bar, 2.5, 2.5)
        filled = bar.width() * max(0.0, min(1.0, float(fraction)))
        if filled > 0:
            fill = QColor(ink)
            fill.setAlpha(200)
            painter.setBrush(fill)
            painter.drawRoundedRect(QRectF(bar.left(), bar.top(), max(filled, 5.0), bar.height()), 2.5, 2.5)
        painter.setPen(ink)
        painter.drawText(QRect(int(bar.right()) + 8, rect.top(), rect.right() - int(bar.right()) - 8, rect.height()),
                         int(Qt.AlignRight | Qt.AlignVCenter), text)
        painter.restore()


class TwoLineDelegate(QStyledItemDelegate):
    """Nome a cheio com uma descrição discreta por baixo (ROLE_SUBTEXT).

    As linhas marcadas com ROLE_GROUP são títulos de secção: texto pequeno em
    maiúsculas, sem descrição.
    """

    ROW = 54
    GROUP_ROW = 38

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        base = super().sizeHint(option, index)
        height = self.GROUP_ROW if index.data(ROLE_GROUP) else self.ROW
        return QSize(base.width(), height)

    def paint(self, painter: QPainter, option, index) -> None:  # noqa: D401
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        title = opt.text
        subtitle = index.data(ROLE_SUBTEXT) or ""
        is_group = bool(index.data(ROLE_GROUP))
        opt.text = ""
        widget = opt.widget
        style = widget.style() if widget else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, widget)
        text_rect = style.subElementRect(QStyle.SE_ItemViewItemText, opt, widget)
        if text_rect.width() <= 0:
            text_rect = opt.rect.adjusted(36, 0, -8, 0)
        text_rect = text_rect.adjusted(4, 0, -6, 0)
        enabled = bool(opt.state & QStyle.State_Enabled)
        ink = _ink(opt)
        muted = QColor(ink)
        muted.setAlpha(130 if enabled else 90)
        if not enabled:
            ink.setAlpha(110)

        painter.save()
        font = QFont(opt.font)
        if is_group:
            font.setPointSizeF(max(7.5, font.pointSizeF() - 1.5))
            font.setWeight(QFont.DemiBold)
            font.setLetterSpacing(QFont.PercentageSpacing, 108)
            painter.setFont(font)
            painter.setPen(muted)
            painter.drawText(text_rect, int(Qt.AlignLeft | Qt.AlignVCenter), title.upper())
            painter.restore()
            return
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        line_h = metrics.height()
        sub_font = QFont(opt.font)
        sub_font.setPointSizeF(max(7.5, sub_font.pointSizeF() - 1))
        from PySide6.QtGui import QFontMetrics

        sub_metrics = QFontMetrics(sub_font)
        total = line_h + (sub_metrics.height() + 1 if subtitle else 0)
        top = text_rect.top() + (text_rect.height() - total) // 2
        painter.setPen(ink)
        painter.drawText(QRect(text_rect.left(), top, text_rect.width(), line_h),
                         int(Qt.AlignLeft | Qt.AlignVCenter),
                         metrics.elidedText(title, Qt.ElideRight, text_rect.width()))
        if subtitle:
            painter.setFont(sub_font)
            painter.setPen(muted)
            painter.drawText(QRect(text_rect.left(), top + line_h + 1, text_rect.width(), sub_metrics.height()),
                             int(Qt.AlignLeft | Qt.AlignVCenter),
                             sub_metrics.elidedText(subtitle, Qt.ElideRight, text_rect.width()))
        painter.restore()


_TONES = {"success": "#4d7c0f", "warning": "#b26a00", "error": "#c62828"}


class ToneDelegate(QStyledItemDelegate):
    """Texto colorido conforme ROLE_TONE (estado: sucesso, aviso, erro, discreto)."""

    def initStyleOption(self, option, index) -> None:  # noqa: N802
        super().initStyleOption(option, index)
        tone = index.data(ROLE_TONE)
        if not tone or option.state & QStyle.State_Selected:
            return
        if tone == "muted":
            color = QColor(option.palette.color(QPalette.Text))
            color.setAlpha(120)
        else:
            color = theme.qcolor(_TONES.get(tone, "#111111"))
        option.palette.setColor(QPalette.Text, color)
        if tone in ("success", "error"):
            option.font.setWeight(QFont.DemiBold)
