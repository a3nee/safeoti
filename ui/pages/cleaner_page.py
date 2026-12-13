"""Página "Limpeza": análise e remoção de ficheiros temporários e caches."""

from __future__ import annotations

import logging
import time
from typing import Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressBar,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core import admin, cleaner
from core.cleaner import CategoryScan, CleanSummary
from core.i18n import current_language, tr
from core.utils import format_bytes
from ui import theme
from ui.common import PAGE_MARGINS, PAGE_SPACING, AdminNotice, PageBase, StatusLine, button, confirm, page_header
from ui.common import show_error, style_table
from ui.widgets import (
    ROLE_FRACTION,
    ROLE_GROUP,
    ROLE_SUBTEXT,
    ROLE_TONE,
    BarDelegate,
    HeroStat,
    ToneDelegate,
    TwoLineDelegate,
    hero_divider,
)
from ui.workers import TaskWorker, start_task

log = logging.getLogger("safeoti.ui.cleaner")

COL_NAME, COL_SIZE, COL_FILES, COL_STATUS = range(4)
ROLE_ID = Qt.UserRole
MIN_AGE_HOURS = 24


def _count(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def _date(timestamp: float) -> str:
    if not timestamp:
        return tr("nunca")
    fmt = "%Y-%m-%d" if current_language() == "en" else "%d/%m/%Y"
    return time.strftime(fmt, time.localtime(timestamp))


class CleanerPage(PageBase):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._worker: Optional[TaskWorker] = None
        self._scan: Dict[str, CategoryScan] = {}
        self._items: Dict[str, QTreeWidgetItem] = {}
        self._groups: List[QTreeWidgetItem] = []
        self._available: Dict[str, bool] = {}
        self._auto_scanned = False
        self._freed_last: Optional[int] = None
        self._build()
        self._update_history()
        self._update_hero()

    # ------------------------------------------------------------------ UI --
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*PAGE_MARGINS)
        layout.setSpacing(PAGE_SPACING)
        layout.addWidget(page_header(
            tr("Limpeza"),
            tr("Ficheiros temporários e caches que o Windows e as apps voltam a criar quando precisam. "
               "Só se apaga o conteúdo das pastas de cada categoria; ficheiros em uso são ignorados."),
        ))
        layout.addWidget(AdminNotice(
            tr("Sem privilégios de administrador, as categorias 'Temp do Windows' e 'Cache do Windows Update' "
               "só podem ser limpas parcialmente.")
        ))

        # ---- Cartão de destaque
        hero = QFrame()
        hero.setObjectName("Hero")
        hero_layout = QHBoxLayout(hero)
        hero_layout.setContentsMargins(26, 22, 26, 22)
        hero_layout.setSpacing(28)
        left = QVBoxLayout()
        left.setSpacing(4)
        self.hero_caption = QLabel(tr("PODE LIBERTAR"))
        self.hero_caption.setObjectName("HeroCaption")
        self.hero_value = QLabel("—")
        self.hero_value.setObjectName("HeroValue")
        self.hero_text = QLabel("")
        self.hero_text.setObjectName("HeroText")
        self.hero_text.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(False)
        self.progress.setVisible(False)
        left.addWidget(self.hero_caption)
        left.addWidget(self.hero_value)
        left.addWidget(self.hero_text)
        left.addSpacing(6)
        left.addWidget(self.progress)
        left.addStretch(1)
        hero_layout.addLayout(left, 1)

        right = QVBoxLayout()
        right.setSpacing(14)
        stats = QHBoxLayout()
        stats.setSpacing(22)
        self.stat_total = HeroStat(tr("libertados com o SafeOti"))
        self.stat_last = HeroStat(tr("última limpeza"))
        stats.addWidget(self.stat_total)
        stats.addWidget(hero_divider())
        stats.addWidget(self.stat_last)
        right.addLayout(stats)
        right.addStretch(1)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.btn_cancel = button(tr("Cancelar"))
        self.btn_cancel.setVisible(False)
        from ui.icons import icon

        # No cartão escuro as cores invertem-se: botão normal com ícone branco, principal com ícone preto.
        self.btn_scan = button(tr("Analisar"))
        self.btn_scan.setIcon(icon("pesquisa", theme.SCREEN_TEXT, 16))
        self.btn_clean = button(tr("Limpar"), "primary")
        self.btn_clean.setIcon(icon("limpeza", theme.ON_LIME, 16))
        self.btn_cancel.clicked.connect(self._cancel)
        self.btn_scan.clicked.connect(self._start_scan)
        self.btn_clean.clicked.connect(self._start_clean)
        actions.addStretch(1)
        actions.addWidget(self.btn_cancel)
        actions.addWidget(self.btn_scan)
        actions.addWidget(self.btn_clean)
        right.addLayout(actions)
        hero_layout.addLayout(right)
        layout.addWidget(hero)

        # ---- Opções e seleção
        options = QHBoxLayout()
        options.setSpacing(6)
        self.chk_recent = QCheckBox(tr("Manter ficheiros temporários com menos de 24 horas (recomendado)"))
        self.chk_recent.setChecked(True)
        self.chk_recent.setToolTip(tr("Ficheiros temporários recentes podem pertencer a um instalador ou programa "
                                      "que ainda está a trabalhar. Aplica-se às pastas Temp."))
        self.chk_recent.toggled.connect(self._on_age_option)
        options.addWidget(self.chk_recent)
        options.addStretch(1)
        self.btn_all = button(tr("Selecionar tudo"), "link")
        self.btn_rec = button(tr("Recomendadas"), "link")
        self.btn_none = button(tr("Nenhuma"), "link")
        self.btn_all.clicked.connect(lambda: self._select("all"))
        self.btn_rec.clicked.connect(lambda: self._select("default"))
        self.btn_none.clicked.connect(lambda: self._select("none"))
        for btn in (self.btn_all, self.btn_rec, self.btn_none):
            options.addWidget(btn)
        layout.addLayout(options)

        # ---- Lista de categorias
        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels([tr("Categoria"), tr("Tamanho"), tr("Ficheiros"), tr("Estado")])
        self.tree.setRootIsDecorated(False)
        self.tree.setIndentation(0)
        self.tree.setItemsExpandable(False)
        self.tree.setUniformRowHeights(False)
        self.tree.setSelectionMode(QAbstractItemView.NoSelection)
        self.tree.setFocusPolicy(Qt.NoFocus)
        self.tree.setItemDelegateForColumn(COL_NAME, TwoLineDelegate(self.tree))
        self.tree.setItemDelegateForColumn(COL_SIZE, BarDelegate(self.tree))
        self.tree.setItemDelegateForColumn(COL_STATUS, ToneDelegate(self.tree))
        style_table(self.tree)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(COL_NAME, QHeaderView.Stretch)
        header.setSectionResizeMode(COL_SIZE, QHeaderView.Interactive)
        header.setSectionResizeMode(COL_FILES, QHeaderView.Interactive)
        header.setSectionResizeMode(COL_STATUS, QHeaderView.Interactive)
        self.tree.setColumnWidth(COL_SIZE, 210)
        self.tree.setColumnWidth(COL_FILES, 100)
        self.tree.setColumnWidth(COL_STATUS, 200)
        self.tree.headerItem().setTextAlignment(COL_SIZE, Qt.AlignRight | Qt.AlignVCenter)
        self.tree.headerItem().setTextAlignment(COL_FILES, Qt.AlignRight | Qt.AlignVCenter)

        is_admin = admin.is_admin()
        for group_id, _name in cleaner.GROUPS:
            group = QTreeWidgetItem([cleaner.group_name(group_id), "", "", ""])
            group.setData(COL_NAME, ROLE_GROUP, True)
            group.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable | Qt.ItemIsAutoTristate)
            self.tree.addTopLevelItem(group)
            self._groups.append(group)
            for category in [c for c in cleaner.CATEGORIES if c.group == group_id]:
                available = cleaner.is_available(category.id)
                self._available[category.id] = available
                description = category.description
                if category.requires_admin and not is_admin:
                    description += tr(" (requer administrador)")
                item = QTreeWidgetItem([category.name, "—", "—", ""])
                item.setData(COL_NAME, ROLE_ID, category.id)
                item.setData(COL_NAME, ROLE_SUBTEXT, description)
                item.setToolTip(COL_NAME, description)
                item.setTextAlignment(COL_SIZE, Qt.AlignRight | Qt.AlignVCenter)
                item.setTextAlignment(COL_FILES, Qt.AlignRight | Qt.AlignVCenter)
                if available:
                    item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                    item.setCheckState(COL_NAME, Qt.Checked if category.default_selected else Qt.Unchecked)
                    self._set_status(item, tr("Por analisar"), "muted")
                else:
                    item.setFlags(Qt.ItemIsUserCheckable)  # desativada
                    item.setCheckState(COL_NAME, Qt.Unchecked)
                    self._set_status(item, tr("Não instalado"), "muted")
                group.addChild(item)
                self._items[category.id] = item
        self.tree.expandAll()
        self._sync_groups()
        self.tree.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self.tree, 1)

        self.status = StatusLine()
        layout.addWidget(self.status)

    # -------------------------------------------------------------- helpers --
    @staticmethod
    def _set_status(item: QTreeWidgetItem, text: str, tone: str = "") -> None:
        item.setText(COL_STATUS, text)
        item.setData(COL_STATUS, ROLE_TONE, tone or None)

    def _select(self, mode: str) -> None:
        self.tree.blockSignals(True)
        for cid, item in self._items.items():
            if not self._available[cid]:
                continue
            if mode == "all":
                checked = True
            elif mode == "none":
                checked = False
            else:
                checked = cleaner.CATEGORY_BY_ID[cid].default_selected
            item.setCheckState(COL_NAME, Qt.Checked if checked else Qt.Unchecked)
        self.tree.blockSignals(False)
        self._sync_groups()
        self._update_hero()

    def _sync_groups(self) -> None:
        """Acerta a caixa de cada grupo (tudo, nada ou parcial) com as categorias disponíveis."""
        self.tree.blockSignals(True)
        for group in self._groups:
            states = {group.child(i).checkState(COL_NAME) for i in range(group.childCount())
                      if group.child(i).flags() & Qt.ItemIsEnabled}
            state = Qt.PartiallyChecked if len(states) > 1 else (states.pop() if states else Qt.Unchecked)
            group.setCheckState(COL_NAME, state)
            if not any(group.child(i).flags() & Qt.ItemIsEnabled for i in range(group.childCount())):
                group.setFlags(Qt.ItemIsUserCheckable)  # só apps não instaladas: grupo desativado
        self.tree.blockSignals(False)
        self.tree.viewport().update()

    def _selected(self) -> List[str]:
        return [cid for cid, item in self._items.items()
                if self._available[cid] and item.checkState(COL_NAME) == Qt.Checked]

    def _on_item_changed(self, _item: QTreeWidgetItem, column: int) -> None:
        if column == COL_NAME:
            self._update_hero()

    def _min_age(self) -> float:
        return MIN_AGE_HOURS if self.chk_recent.isChecked() else 0

    def _on_age_option(self) -> None:
        # Os resultados das pastas Temp deixam de valer com a outra opção.
        for cid in list(self._scan):
            if cleaner.CATEGORY_BY_ID[cid].age_filter:
                self._scan.pop(cid)
                item = self._items[cid]
                item.setText(COL_SIZE, "—")
                item.setData(COL_SIZE, ROLE_FRACTION, None)
                item.setText(COL_FILES, "—")
                self._set_status(item, tr("Por analisar"), "muted")
        self._update_bars()
        self._update_hero()

    def _set_busy(self, busy: bool) -> None:
        self.btn_scan.setVisible(not busy)
        self.btn_clean.setVisible(not busy)
        self.btn_cancel.setVisible(busy)
        self.btn_cancel.setEnabled(busy)
        for widget in (self.btn_all, self.btn_rec, self.btn_none, self.chk_recent, self.tree):
            widget.setEnabled(not busy)
        self.progress.setVisible(busy)

    def is_busy(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    def _update_history(self) -> None:
        history = cleaner.load_history()
        self.stat_total.set_value(format_bytes(history.total_freed))
        self.stat_last.set_value(_date(history.last_clean))
        if history.cleanups:
            self.stat_total.setToolTip(tr("{count} limpezas feitas com o SafeOti.", count=history.cleanups))

    def _update_bars(self) -> None:
        biggest = max((s.bytes for s in self._scan.values()), default=0)
        for cid, item in self._items.items():
            scan = self._scan.get(cid)
            if scan is None:
                item.setData(COL_SIZE, ROLE_FRACTION, None)
            else:
                item.setData(COL_SIZE, ROLE_FRACTION, (scan.bytes / biggest) if biggest else 0.0)

    def _update_hero(self) -> None:
        if self.is_busy():
            return
        selected = self._selected()
        scanned = [cid for cid in selected if cid in self._scan]
        total = sum(self._scan[cid].bytes for cid in scanned)
        files = sum(self._scan[cid].files for cid in scanned)
        self.btn_clean.setEnabled(bool(selected))
        self.btn_scan.setEnabled(bool(selected))
        if self._freed_last is not None and not scanned:
            self.hero_caption.setText(tr("LIBERTADO AGORA"))
            self.hero_value.setText(format_bytes(self._freed_last))
            self.hero_text.setText(tr("Volte a analisar daqui a uns dias: as caches voltam a crescer com o uso."))
            return
        self.hero_caption.setText(tr("PODE LIBERTAR"))
        if not selected:
            self.hero_value.setText("—")
            self.hero_text.setText(tr("Escolha pelo menos uma categoria na lista."))
        elif not scanned:
            self.hero_value.setText("—")
            self.hero_text.setText(tr("Carregue em 'Analisar' para ver quanto espaço ocupam as categorias escolhidas."))
        else:
            self.hero_value.setText(format_bytes(total))
            if len(scanned) == 1:
                text = tr("{files} ficheiros na categoria escolhida.", files=_count(files))
            else:
                text = tr("{files} ficheiros em {count} categorias escolhidas.", files=_count(files),
                          count=len(scanned))
            recent = sum(self._scan[cid].recent_bytes for cid in scanned)
            if recent:
                text += " " + tr("{size} de ficheiros recentes ficam.", size=format_bytes(recent))
            missing = len(selected) - len(scanned)
            if missing:
                text += " " + tr("{count} por analisar.", count=missing)
            self.hero_text.setText(text)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        # Na primeira visita a página analisa logo (só lê, não apaga nada).
        if not self._auto_scanned:
            self._auto_scanned = True
            self._start_scan()

    def _on_progress(self, percent: int, message: str) -> None:
        self.progress.setValue(max(0, min(100, percent)))
        self.hero_text.setText(message)

    def _cancel(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
            self.btn_cancel.setEnabled(False)
            self.hero_text.setText(tr("A cancelar…"))

    def _on_error(self, message: str) -> None:
        self._worker = None  # a thread ainda está a terminar
        self._set_busy(False)
        self._update_hero()
        self.status.set_message(message, "error")
        show_error(self, tr("Limpeza"), message)

    # ------------------------------------------------------------- análise --
    def _start_scan(self) -> None:
        if self.is_busy():
            return
        selected = self._selected()
        if not selected:
            self.status.set_message(tr("Selecione pelo menos uma categoria."), "warning")
            return
        self._freed_last = None
        for cid in selected:
            item = self._items[cid]
            item.setText(COL_FILES, "…")
            item.setText(COL_SIZE, "…")
            item.setData(COL_SIZE, ROLE_FRACTION, None)
            self._set_status(item, tr("A analisar…"), "muted")
        self.progress.setValue(0)
        self._set_busy(True)
        self.hero_caption.setText(tr("A ANALISAR"))
        self.hero_value.setText("…")
        self.status.set_message("")
        self.status_message.emit(tr("A analisar ficheiros temporários…"))
        self._worker = start_task(
            cleaner.scan, selected, with_progress=True, min_age_hours=self._min_age(),
            on_success=self._on_scan_done, on_error=self._on_error, on_progress=self._on_progress,
            on_cancel=self._on_scan_cancelled,
        )

    def _on_scan_cancelled(self) -> None:
        self._worker = None  # a thread ainda está a terminar
        self._set_busy(False)
        for item in self._items.values():
            if item.text(COL_STATUS) == tr("A analisar…"):
                item.setText(COL_FILES, "—")
                item.setText(COL_SIZE, "—")
                self._set_status(item, tr("Cancelado"), "muted")
        self._update_hero()
        self.status.set_message(tr("Análise cancelada."), "warning")

    def _on_scan_done(self, results: Dict[str, CategoryScan]) -> None:
        self._worker = None  # a thread ainda está a terminar
        self._set_busy(False)
        self._scan.update(results)
        total_bytes = 0
        for cid, scan in results.items():
            item = self._items[cid]
            item.setText(COL_FILES, _count(scan.files))
            item.setText(COL_SIZE, format_bytes(scan.bytes))
            tips = []
            if len(scan.root_sizes) > 1:
                tips += [f"{format_bytes(size)}  —  {root}" for root, size in
                         sorted(scan.root_sizes.items(), key=lambda kv: kv[1], reverse=True) if size]
            if scan.recent_files:
                tips.append(tr("{count} ficheiros recentes ({size}) ficam por terem menos de 24 horas.",
                               count=_count(scan.recent_files), size=format_bytes(scan.recent_bytes)))
            if scan.error:
                self._set_status(item, tr("Aviso"), "warning")
                tips.append(scan.error)
            elif scan.files == 0 and scan.recent_files:
                self._set_status(item, tr("Só ficheiros recentes"), "muted")
            elif scan.files == 0:
                self._set_status(item, tr("Nada a limpar"), "muted")
            elif scan.inaccessible:
                self._set_status(item, tr("Analisado ({count} pastas inacessíveis)", count=scan.inaccessible))
            else:
                self._set_status(item, tr("Pronto a limpar"))
            item.setToolTip(COL_STATUS, "\n".join(tips))
            item.setToolTip(COL_SIZE, "\n".join(tips))
            total_bytes += scan.bytes
        self._update_bars()
        self._update_hero()
        self.status.set_message("")
        self.status_message.emit(tr("Análise concluída: {size} podem ser libertados.", size=format_bytes(total_bytes)))

    # ------------------------------------------------------------- limpeza --
    def _start_clean(self) -> None:
        if self.is_busy():
            return
        selected = self._selected()
        if not selected:
            self.status.set_message(tr("Selecione pelo menos uma categoria."), "warning")
            return
        lines = []
        for cid in selected:
            category = cleaner.CATEGORY_BY_ID[cid]
            scan = self._scan.get(cid)
            size = (tr(" — {size} ({count} ficheiros)", size=format_bytes(scan.bytes), count=_count(scan.files))
                    if scan else tr(" — não analisado"))
            lines.append(f"• {category.name}{size}")
        detail = "\n".join(lines)
        extra = []
        if "recycle_bin" in selected:
            extra.append(tr("A Reciclagem vai ser esvaziada: os ficheiros lá contidos deixam de poder ser recuperados."))
        running = cleaner.running_apps(selected)
        if running:
            extra.append(tr("Estão abertos: {apps}. Feche-os antes de limpar para libertar mais espaço "
                            "(os ficheiros em uso são ignorados).", apps=", ".join(running)))
        if extra:
            detail += "\n\n" + "\n\n".join(extra)
        if not confirm(self, tr("Confirmar limpeza"), tr("Vão ser apagados os ficheiros das seguintes categorias:"),
                       detail, yes_text=tr("Limpar"), no_text=tr("Cancelar")):
            return
        for cid in selected:
            self._set_status(self._items[cid], tr("A limpar…"), "muted")
        self.progress.setValue(0)
        self._set_busy(True)
        self.hero_caption.setText(tr("A LIMPAR"))
        self.status.set_message("")
        self.status_message.emit(tr("A limpar ficheiros temporários…"))
        expected = {cid: s.files for cid, s in self._scan.items()}
        self._worker = start_task(
            cleaner.clean, selected, with_progress=True, expected_files=expected, min_age_hours=self._min_age(),
            on_success=self._on_clean_done, on_error=self._on_error, on_progress=self._on_progress,
        )

    def _on_clean_done(self, summary: CleanSummary) -> None:
        self._worker = None  # a thread ainda está a terminar
        self._set_busy(False)
        for result in summary.results:
            item = self._items[result.category_id]
            text = tr("Libertado {size}", size=format_bytes(result.freed_bytes))
            tip = ""
            if result.skipped_files:
                tip = tr("{count} ficheiros ficaram por estarem em uso ou sem permissão.",
                         count=_count(result.skipped_files))
            if result.error:
                tip = (tip + "\n" + result.error).strip()
            item.setToolTip(COL_STATUS, tip)
            self._set_status(item, text, "success" if result.freed_bytes else "muted")
            self._scan.pop(result.category_id, None)
            item.setText(COL_FILES, "—")
            item.setText(COL_SIZE, "—")
        for item in self._items.values():
            if item.text(COL_STATUS) == tr("A limpar…"):
                self._set_status(item, tr("Cancelado"), "muted")
        self._update_bars()
        cleaner.record_cleanup(summary)
        self._update_history()
        self._freed_last = summary.freed_bytes
        self._update_hero()
        freed = format_bytes(summary.freed_bytes)
        if summary.cancelled:
            message = tr("Limpeza cancelada. Espaço libertado até ao cancelamento: {freed}.", freed=freed)
            kind = "warning"
        else:
            message = tr("Limpeza concluída. Espaço libertado: {freed} ({count} ficheiros apagados).",
                         freed=freed, count=_count(summary.deleted_files))
            if summary.skipped_files:
                message += tr(" {count} ficheiros foram ignorados por estarem em uso ou sem permissão.",
                              count=_count(summary.skipped_files))
            kind = "success"
        self.status.set_message(message, kind)
        self.status_message.emit(message)

    def shutdown(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
