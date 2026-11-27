"""Página "Otimizações": definições do Windows que tornam o PC mais rápido, uma a uma."""

from __future__ import annotations

import logging
from typing import Dict, List, Optional, Set

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core import admin, tweaks
from core.i18n import tr
from core.tweaks import EFFECT_RESTART, EFFECT_SIGNOUT, TweakReport
from ui import theme
from ui.common import (
    PAGE_MARGINS,
    PAGE_SPACING,
    AdminNotice,
    PageBase,
    StatusLine,
    button,
    confirm,
    page_header,
    section_label,
    show_error,
    show_info,
)
from ui.workers import TaskWorker, start_task

log = logging.getLogger("safeoti.ui.tweaks")


class TweaksPage(PageBase):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._worker: Optional[TaskWorker] = None
        self._status_worker: Optional[TaskWorker] = None
        self._is_admin = admin.is_admin()
        self._tweaks = tweaks.all_tweaks()
        self._applied: Set[str] = tweaks.applied_ids()
        self._in_effect: Set[str] = set()  # já em vigor no Windows (última verificação)
        self._checks: Dict[str, QCheckBox] = {}
        self._state_tags: Dict[str, QLabel] = {}
        self._build()
        self._refresh_status()

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        outer.addWidget(scroll)
        content = QWidget()
        content.setObjectName("PageContent")
        scroll.setWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(*PAGE_MARGINS)
        layout.setSpacing(PAGE_SPACING)

        layout.addWidget(page_header(
            tr("Otimizações"),
            tr("Definições do Windows que tornam o PC mais rápido e mais leve. Cada uma é aplicada e reposta "
               "individualmente; o valor anterior fica guardado. Algumas são políticas do Windows: enquanto "
               "estiverem aplicadas, as Definições podem mostrar 'gerido pela sua organização'."),
        ))
        layout.addWidget(AdminNotice(
            tr("Sem privilégios de administrador só é possível aplicar parte das otimizações.")
        ))

        # Resumo + botões principais
        card = QFrame()
        card.setObjectName("GamingCard")
        card_layout = QHBoxLayout(card)
        card_layout.setContentsMargins(20, 18, 20, 18)
        self.summary_label = QLabel(tr("A verificar o estado atual do Windows…"))
        self.summary_label.setObjectName("MutedLabel")
        self.summary_label.setWordWrap(True)
        card_layout.addWidget(self.summary_label, 1)
        self.revert_btn = button(tr("Repor selecionadas"))
        self.revert_btn.setMinimumHeight(40)
        self.revert_btn.clicked.connect(self._revert)
        card_layout.addWidget(self.revert_btn, 0, Qt.AlignVCenter)
        self.apply_btn = button(tr("Aplicar selecionadas"))
        self.apply_btn.setMinimumHeight(40)
        self.apply_btn.clicked.connect(self._apply)
        card_layout.addWidget(self.apply_btn, 0, Qt.AlignVCenter)
        self.full_btn = button(tr("Otimização completa"), "primary")
        self.full_btn.setMinimumHeight(40)
        self.full_btn.setToolTip(tr("Aplica de uma vez todas as otimizações recomendadas que ainda faltam neste PC."))
        self.full_btn.clicked.connect(self._optimize_all)
        card_layout.addWidget(self.full_btn, 0, Qt.AlignVCenter)
        layout.addWidget(card)

        # Atalhos de seleção
        tools_row = QHBoxLayout()
        recommended = button(tr("Selecionar recomendadas"))
        recommended.clicked.connect(self._select_recommended)
        tools_row.addWidget(recommended)
        applied_btn = button(tr("Selecionar as aplicadas pelo SafeOti"))
        applied_btn.clicked.connect(self._select_applied)
        tools_row.addWidget(applied_btn)
        tools_row.addStretch(1)
        self.recheck_btn = button(tr("Verificar de novo"), icon_name="atualizar")
        self.recheck_btn.clicked.connect(self._refresh_status)
        tools_row.addWidget(self.recheck_btn)
        layout.addLayout(tools_row)

        # Uma secção por categoria
        self._frames: List[QFrame] = []
        category = None
        opt_layout: Optional[QVBoxLayout] = None
        for tweak in self._tweaks:
            if tweak.category != category:
                category = tweak.category
                layout.addWidget(section_label(category))
                frame = QFrame()
                frame.setObjectName("Card")
                opt_layout = QVBoxLayout(frame)
                opt_layout.setContentsMargins(16, 14, 16, 14)
                opt_layout.setSpacing(4)
                layout.addWidget(frame)
                self._frames.append(frame)
            assert opt_layout is not None
            row = QHBoxLayout()
            title = tweak.title
            if tweak.effect == EFFECT_RESTART:
                title += tr(" (requer reiniciar o PC)")
            elif tweak.effect == EFFECT_SIGNOUT:
                title += tr(" (requer terminar sessão)")
            check = QCheckBox(title)
            locked = tweak.needs_admin and not self._is_admin
            check.setEnabled(not locked)
            if locked:
                check.setToolTip(tr("Exige privilégios de administrador."))
            tag = QLabel("")
            tag.setObjectName("MutedLabel")
            row.addWidget(check, 1)
            row.addWidget(tag, 0, Qt.AlignRight | Qt.AlignVCenter)
            opt_layout.addLayout(row)
            description = QLabel(tweak.description)
            description.setObjectName("MutedLabel")
            description.setWordWrap(True)
            description.setContentsMargins(26, 0, 0, 8)
            opt_layout.addWidget(description)
            self._checks[tweak.id] = check
            self._state_tags[tweak.id] = tag
        self._select_recommended()

        # Alterações
        layout.addWidget(section_label(tr("Alterações aplicadas")))
        self.changes = QListWidget()
        self.changes.setObjectName("ChangesList")
        self.changes.setMinimumHeight(150)
        layout.addWidget(self.changes)

        self.status = StatusLine()
        layout.addWidget(self.status)
        layout.addStretch(1)

    # ------------------------------------------------------------ seleção --
    def _select_recommended(self) -> None:
        for tweak in self._tweaks:
            check = self._checks[tweak.id]
            check.setChecked(tweak.default and check.isEnabled())

    def _select_applied(self) -> None:
        for tweak in self._tweaks:
            self._checks[tweak.id].setChecked(tweak.id in self._applied)

    def _selected(self) -> list:
        return [t for t in self._tweaks if self._checks[t.id].isChecked()]

    # ------------------------------------------------------------- estado --
    def _refresh_status(self) -> None:
        if self._status_worker is not None and self._status_worker.isRunning():
            return
        self.recheck_btn.setEnabled(False)
        self._status_worker = start_task(tweaks.status, on_success=self._on_status, on_error=self._on_status_error)

    def _on_status(self, result: Dict[str, bool]) -> None:
        self.recheck_btn.setEnabled(True)
        self._applied = tweaks.applied_ids()
        self._in_effect = {tweak_id for tweak_id, ok in result.items() if ok}
        done = 0
        for tweak in self._tweaks:
            ok = bool(result.get(tweak.id))
            done += ok
            if tweak.id in self._applied:
                text = tr("✔ Aplicada pelo SafeOti")
            elif ok:
                text = tr("✔ Já estava assim")
            else:
                text = tr("Por aplicar")
            self._state_tags[tweak.id].setText(text)
        self.summary_label.setText(
            tr("{done} de {total} otimizações em vigor neste PC; {mine} aplicadas pelo SafeOti.",
               done=done, total=len(self._tweaks), mine=len(self._applied))
        )

    def _on_status_error(self, message: str) -> None:
        self.recheck_btn.setEnabled(True)
        self.summary_label.setText(tr("Não foi possível verificar o estado atual: {message}", message=message))

    def sync_state(self) -> None:
        """Relê o estado depois de alterações feitas noutras páginas (por exemplo, nos Perfis)."""
        if not self._busy():
            self._refresh_status()

    # -------------------------------------------------------------- ações --
    def _busy(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self.apply_btn.setEnabled(not busy)
        self.full_btn.setEnabled(not busy)
        self.revert_btn.setEnabled(not busy)
        for frame in self._frames:
            frame.setEnabled(not busy)
        if message:
            self.status.set_message(message)

    def _apply(self) -> None:
        if self._busy():
            return
        chosen = [t for t in self._selected() if t.id not in self._applied]
        if not chosen:
            self.status.set_message(tr("Escolha pelo menos uma otimização que ainda não esteja aplicada."), "warning")
            return
        self._confirm_and_apply(chosen)

    def _optimize_all(self) -> None:
        """Aplica todas as recomendadas que ainda não estão em vigor (e que esta sessão pode aplicar)."""
        if self._busy():
            return
        pending = [t for t in self._tweaks
                   if t.default and t.id not in self._applied and t.id not in self._in_effect]
        chosen = [t for t in pending if self._checks[t.id].isEnabled()]
        locked = [t for t in pending if not self._checks[t.id].isEnabled()]
        if not chosen:
            if locked:
                self.status.set_message(
                    tr("Faltam {count} otimizações recomendadas, mas todas exigem privilégios de administrador.",
                       count=len(locked)), "warning")
            else:
                self.status.set_message(tr("Todas as otimizações recomendadas já estão em vigor neste PC."), "success")
            return
        for tweak in self._tweaks:
            self._checks[tweak.id].setChecked(tweak in chosen)
        note = ""
        if locked:
            note = tr("Ficam de fora {count} que exigem privilégios de administrador.", count=len(locked))
        self._confirm_and_apply(chosen, note)

    def _confirm_and_apply(self, chosen: list, note: str = "") -> None:
        detail = "\n".join("• " + t.title for t in chosen) + "\n\n" + (note + "\n\n" if note else "") + tr(
            "Cada alteração pode ser reposta nesta página em 'Repor selecionadas'. Se quiser uma segurança extra, "
            "crie antes um ponto de restauro (botão na barra lateral)."
        )
        if not confirm(self, tr("Otimizações"), tr("Vão ser aplicadas estas otimizações:"), detail,
                       yes_text=tr("Aplicar"), no_text=tr("Cancelar"), danger=False):
            self.status.set_message(tr("Operação cancelada."))
            return
        self._set_busy(True, tr("A aplicar as otimizações…"))
        self._worker = start_task(
            tweaks.apply, [t.id for t in chosen],
            on_success=lambda report: self._on_done(report, applying=True), on_error=self._on_error,
        )

    def _revert(self) -> None:
        if self._busy():
            return
        chosen = [t for t in self._selected() if t.id in self._applied]
        if not chosen:
            self.status.set_message(
                tr("Nenhuma das otimizações selecionadas foi aplicada pelo SafeOti; não há nada a repor."), "warning"
            )
            return
        detail = "\n".join("• " + t.title for t in chosen)
        if not confirm(self, tr("Otimizações"), tr("Vão ser repostos os valores anteriores de:"), detail,
                       yes_text=tr("Repor"), no_text=tr("Cancelar"), danger=False):
            self.status.set_message(tr("Operação cancelada."))
            return
        self._set_busy(True, tr("A repor as definições anteriores…"))
        self._worker = start_task(
            tweaks.revert, [t.id for t in chosen],
            on_success=lambda report: self._on_done(report, applying=False), on_error=self._on_error,
        )

    def _on_done(self, report: TweakReport, applying: bool) -> None:
        self._set_busy(False)
        header = tr("Otimizações aplicadas") if applying else tr("Otimizações repostas")
        self._show_changes(report.changes, report.warnings, header=header)
        self._applied = tweaks.applied_ids()
        self._refresh_status()
        if report.warnings:
            self.status.set_message(tr("Concluído, mas alguns passos tiveram avisos. Veja a lista acima."), "warning")
        else:
            self.status.set_message(header + ".", "success")
        self.status_message.emit(header + ".")
        if report.effect == EFFECT_RESTART:
            show_info(self, tr("Otimizações"), header + ".",
                      tr("Algumas alterações só ficam em vigor depois de reiniciar o PC."))
        elif report.effect == EFFECT_SIGNOUT:
            show_info(self, tr("Otimizações"), header + ".",
                      tr("Algumas alterações só ficam em vigor depois de terminar sessão e voltar a entrar."))

    def _on_error(self, message: str) -> None:
        self._set_busy(False)
        self._applied = tweaks.applied_ids()
        self._refresh_status()
        self.status.set_message(message, "error")
        show_error(self, tr("Otimizações"), message)

    def _show_changes(self, changes: List[str], warnings: List[str], header: str = "") -> None:
        self.changes.clear()
        if header:
            item = QListWidgetItem(header)
            font = item.font()
            font.setBold(True)
            item.setFont(font)
            self.changes.addItem(item)
        for change in changes:
            self.changes.addItem(QListWidgetItem("✔  " + change))
        for warning in warnings:
            item = QListWidgetItem("⚠  " + warning)
            item.setForeground(QColor(theme.c("#c62828")))
            self.changes.addItem(item)

    def shutdown(self) -> None:
        pass
