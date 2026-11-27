"""Página "FPS Máximo": perfil de otimizações do Windows para jogos."""

from __future__ import annotations

import logging
import os
from typing import Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core import admin, fps, profiles
from core.fps import FpsOptions, FpsReport
from core.i18n import tr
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

log = logging.getLogger("safeoti.ui.fps")


class FpsPage(PageBase):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._worker: Optional[TaskWorker] = None
        self._status_worker: Optional[TaskWorker] = None
        self._active = fps.is_active()
        self._is_admin = admin.is_admin()
        self._tweaks = fps.all_tweaks()
        self._checks: Dict[str, QCheckBox] = {}
        self._state_tags: Dict[str, QLabel] = {}
        self._build()
        self._restore_state()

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
            tr("FPS Máximo"),
            tr("Configura o Windows para dar o máximo de desempenho aos jogos. Cada otimização é uma definição real "
               "do Windows; o valor anterior é guardado e reposto ao desativar. O perfil mantém-se depois de "
               "reiniciar o PC."),
        ))
        layout.addWidget(AdminNotice(
            tr("Sem privilégios de administrador só é possível aplicar parte das otimizações.")
        ))

        # Estado + botão principal
        status_card = QFrame()
        status_card.setObjectName("GamingCard")
        card_layout = QHBoxLayout(status_card)
        card_layout.setContentsMargins(20, 18, 20, 18)
        text_col = QVBoxLayout()
        self.state_label = QLabel()
        self.state_label.setObjectName("GamingState")
        self.summary_label = QLabel(tr("A verificar o estado atual do Windows…"))
        self.summary_label.setObjectName("MutedLabel")
        text_col.addWidget(self.state_label)
        text_col.addWidget(self.summary_label)
        card_layout.addLayout(text_col, 1)
        self.toggle_btn = button(tr("Ativar FPS Máximo"), "primary")
        self.toggle_btn.setObjectName("GamingToggle")
        self.toggle_btn.setMinimumHeight(48)
        self.toggle_btn.setMinimumWidth(220)
        self.toggle_btn.clicked.connect(self._toggle)
        card_layout.addWidget(self.toggle_btn, 0, Qt.AlignVCenter)
        layout.addWidget(status_card)

        # Otimizações
        head_row = QHBoxLayout()
        head_row.addWidget(section_label(tr("Otimizações")), 1)
        self.recheck_btn = button(tr("Verificar de novo"), icon_name="atualizar")
        self.recheck_btn.clicked.connect(self._refresh_status)
        head_row.addWidget(self.recheck_btn)
        layout.addLayout(head_row)

        options = QFrame()
        options.setObjectName("Card")
        opt_layout = QVBoxLayout(options)
        opt_layout.setContentsMargins(16, 14, 16, 14)
        opt_layout.setSpacing(4)
        for tweak in self._tweaks:
            row = QHBoxLayout()
            title = tweak.title
            if tweak.needs_restart:
                title += tr(" (requer reiniciar o PC)")
            check = QCheckBox(title)
            locked = tweak.needs_admin and not self._is_admin
            check.setChecked(tweak.default and not locked)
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
        layout.addWidget(options)
        self._options_frame = options

        # Jogo
        layout.addWidget(section_label(tr("Jogo (opcional)")))
        game = QFrame()
        game.setObjectName("Card")
        game_layout = QVBoxLayout(game)
        game_layout.setContentsMargins(16, 14, 16, 14)
        game_layout.setSpacing(8)
        game_row = QHBoxLayout()
        self.game_edit = QLineEdit()
        self.game_edit.setReadOnly(True)
        self.game_edit.setPlaceholderText(tr("Nenhum jogo escolhido"))
        game_row.addWidget(self.game_edit, 1)
        browse = button(tr("Escolher jogo…"))
        browse.clicked.connect(self._browse_game)
        game_row.addWidget(browse)
        clear = button(tr("Remover jogo"))
        clear.clicked.connect(self.game_edit.clear)
        game_row.addWidget(clear)
        game_layout.addLayout(game_row)
        game_hint = QLabel(tr("O Windows passa a correr este jogo na placa gráfica de alto desempenho (útil em "
                              "portáteis com duas placas gráficas). Escolha o .exe do jogo, não o do launcher."))
        game_hint.setObjectName("MutedLabel")
        game_hint.setWordWrap(True)
        game_layout.addWidget(game_hint)
        layout.addWidget(game)
        self._game_frame = game

        # Alterações
        layout.addWidget(section_label(tr("Alterações aplicadas")))
        self.changes = QListWidget()
        self.changes.setObjectName("ChangesList")
        self.changes.setMinimumHeight(150)
        layout.addWidget(self.changes)

        self.status = StatusLine()
        layout.addWidget(self.status)
        layout.addStretch(1)

    # ------------------------------------------------------------ estado --
    def _restore_state(self) -> None:
        state = fps.load_state()
        if state.get("active"):
            self._show_changes(state.get("changes", []), state.get("warnings", []),
                               header=tr("Ativo desde {date}", date=state.get("activated_at", "?")))
        self._refresh_ui()
        self._refresh_status()

    def _owner_name(self) -> str:
        """Nome do perfil que ativou o FPS Máximo ("" se foi esta página)."""
        owner = fps.owner() if self._active else ""
        return profiles.profile_name(owner) if owner else ""

    def _refresh_ui(self) -> None:
        owner = self._owner_name()
        if self._active and owner:
            self.state_label.setText(tr("FPS Máximo: ATIVO (perfil {name})", name=owner))
            self.state_label.setProperty("active", True)
            self.toggle_btn.setText(tr("Gerido na página Perfis"))
            self.toggle_btn.setProperty("variant", "warning")
        elif self._active:
            self.state_label.setText(tr("FPS Máximo: ATIVO"))
            self.state_label.setProperty("active", True)
            self.toggle_btn.setText(tr("Desativar FPS Máximo"))
            self.toggle_btn.setProperty("variant", "warning")
        else:
            self.state_label.setText(tr("FPS Máximo: desativado"))
            self.state_label.setProperty("active", False)
            self.toggle_btn.setText(tr("Ativar FPS Máximo"))
            self.toggle_btn.setProperty("variant", "primary")
        for widget in (self.state_label, self.toggle_btn):
            widget.style().unpolish(widget)
            widget.style().polish(widget)
        self._options_frame.setEnabled(not self._active)
        self._game_frame.setEnabled(not self._active)

    def _refresh_status(self) -> None:
        if self._status_worker is not None and self._status_worker.isRunning():
            return
        self.recheck_btn.setEnabled(False)
        self._status_worker = start_task(fps.status, on_success=self._on_status, on_error=self._on_status_error)

    def _on_status(self, result: Dict[str, bool]) -> None:
        self.recheck_btn.setEnabled(True)
        done = 0
        for tweak in self._tweaks:
            ok = bool(result.get(tweak.id))
            done += ok
            self._state_tags[tweak.id].setText(tr("✔ Já aplicado") if ok else tr("Por aplicar"))
        self.summary_label.setText(
            tr("{done} de {total} otimizações já estão aplicadas neste PC.", done=done, total=len(self._tweaks))
        )

    def _on_status_error(self, message: str) -> None:
        self.recheck_btn.setEnabled(True)
        self.summary_label.setText(tr("Não foi possível verificar o estado atual: {message}", message=message))

    def is_active(self) -> bool:
        return self._active

    # ------------------------------------------------------------- ações --
    def _browse_game(self) -> None:
        start = os.path.dirname(self.game_edit.text()) or os.environ.get("ProgramFiles", "")
        path, _filter = QFileDialog.getOpenFileName(
            self, tr("Escolher o executável do jogo"), start, tr("Programas (*.exe)")
        )
        if path:
            self.game_edit.setText(os.path.normpath(path))

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self.toggle_btn.setEnabled(not busy)
        if message:
            self.status.set_message(message)

    def sync_state(self) -> None:
        """Relê o estado depois de alterações feitas noutras páginas (por exemplo, nos Perfis)."""
        if self._worker is not None and self._worker.isRunning():
            return
        active = fps.is_active()
        if active != self._active:
            self._active = active
            self.changes.clear()
            if active:
                state = fps.load_state()
                self._show_changes(state.get("changes", []), state.get("warnings", []),
                                   header=tr("Ativo desde {date}", date=state.get("activated_at", "?")))
        self._refresh_ui()
        self._refresh_status()

    def _toggle(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        owner = self._owner_name()
        if owner:
            # Desligar só esta parte deixaria o perfil a meio; o perfil repõe tudo de uma vez.
            self.status.set_message(
                tr("Foi o perfil {name} que ativou o FPS Máximo. Desative-o na página Perfis.", name=owner),
                "warning",
            )
            return
        if self._active:
            self._set_busy(True, tr("A repor as definições anteriores…"))
            self._worker = start_task(fps.deactivate, on_success=self._on_deactivated, on_error=self._on_error)
        else:
            self._activate()

    def _activate(self) -> None:
        chosen = [t for t in self._tweaks if self._checks[t.id].isChecked()]
        game_exe = self.game_edit.text().strip()
        if not chosen and not game_exe:
            self.status.set_message(tr("Escolha pelo menos uma otimização."), "warning")
            return
        lines = ["• " + t.title for t in chosen]
        if game_exe:
            lines.append("• " + tr("Placa gráfica de alto desempenho para {game}", game=os.path.basename(game_exe)))
        detail = "\n".join(lines) + "\n\n" + tr(
            "Tudo o que for alterado pode ser reposto em 'Desativar FPS Máximo'. Se quiser uma segurança extra, "
            "crie antes um ponto de restauro (botão na barra lateral)."
        )
        if not confirm(self, tr("Ativar FPS Máximo"), tr("O perfil FPS Máximo vai aplicar o seguinte:"), detail,
                       yes_text=tr("Ativar"), no_text=tr("Cancelar"), danger=False):
            self.status.set_message(tr("Ativação cancelada."))
            return
        options = FpsOptions(tweaks=[t.id for t in chosen], game_exe=game_exe)
        self._set_busy(True, tr("A aplicar o perfil FPS Máximo…"))
        self._worker = start_task(fps.activate, options, on_success=self._on_activated, on_error=self._on_error)

    def _on_activated(self, report: FpsReport) -> None:
        self._set_busy(False)
        self._active = True
        self._show_changes(report.changes, report.warnings, header=tr("Perfil FPS Máximo ativado"))
        self._refresh_ui()
        self._refresh_status()
        if report.warnings:
            self.status.set_message(tr("Perfil ativado. Alguns passos tiveram avisos."), "warning")
        else:
            self.status.set_message(tr("Perfil FPS Máximo ativado."), "success")
        self.status_message.emit(tr("Perfil FPS Máximo ativado."))
        if report.restart_needed:
            show_info(self, tr("FPS Máximo"), tr("Perfil aplicado."),
                      tr("Algumas otimizações só ficam em vigor depois de reiniciar o PC."))

    def _on_deactivated(self, report: FpsReport) -> None:
        self._set_busy(False)
        self._active = report.active
        self._show_changes(report.changes, report.warnings, header=tr("Perfil FPS Máximo desativado"))
        self._refresh_ui()
        self._refresh_status()
        if report.active:
            self.status.set_message(tr("Nem tudo foi reposto. Veja os avisos e tente de novo."), "warning")
            return
        self.status.set_message(tr("Perfil desativado. Definições anteriores repostas."), "success")
        self.status_message.emit(tr("Perfil FPS Máximo desativado."))
        if report.restart_needed:
            show_info(self, tr("FPS Máximo"), tr("Definições repostas."),
                      tr("Algumas só voltam ao estado anterior depois de reiniciar o PC."))

    def _on_error(self, message: str) -> None:
        self._set_busy(False)
        self._active = fps.is_active()
        self._refresh_ui()
        self.status.set_message(message, "error")
        show_error(self, tr("FPS Máximo"), message)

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
