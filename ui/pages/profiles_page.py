"""Página "Perfis": um clique para otimizar o PC para um jogo (ou para tudo)."""

from __future__ import annotations

import logging
import os
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core import admin, fps, gaming, profiles
from core.i18n import tr
from core.profiles import GameInstall, Profile, ProfileReport
from ui import game_logos, icons, theme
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

log = logging.getLogger("safeoti.ui.profiles")


def _repolish(*widgets: QWidget) -> None:
    for widget in widgets:
        widget.style().unpolish(widget)
        widget.style().polish(widget)


class ProfileCard(QFrame):
    """Cartão clicável de um perfil (também com Espaço/Enter)."""

    clicked = Signal(str)

    def __init__(self, profile: Profile, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.profile_id = profile.id
        self.setObjectName("ProfileCard")
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(profile.name)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(14)

        self.icon_tile = QLabel()
        self.icon_tile.setObjectName("ProfileIcon")
        self.icon_tile.setFixedSize(46, 46)
        self.icon_tile.setAlignment(Qt.AlignCenter)
        self._icon = profile.icon
        self._logo = None  # logótipo do jogo (ícone do executável), se houver
        self._selected = False
        layout.addWidget(self.icon_tile, 0, Qt.AlignTop)

        text = QVBoxLayout()
        text.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(8)
        name = QLabel(profile.name)
        name.setObjectName("ProfileName")
        top.addWidget(name, 1)
        self.badge = QLabel(tr("ATIVO"))
        self.badge.setObjectName("ProfileBadge")
        self.badge.setVisible(False)
        top.addWidget(self.badge, 0, Qt.AlignVCenter)
        text.addLayout(top)
        tagline = QLabel(profile.tagline)
        tagline.setObjectName("MutedLabel")
        tagline.setWordWrap(True)
        text.addWidget(tagline)
        self.chip = QLabel("")
        self.chip.setObjectName("ProfileChip")
        chip_row = QHBoxLayout()
        chip_row.setContentsMargins(0, 4, 0, 0)
        chip_row.addWidget(self.chip, 0)
        chip_row.addStretch(1)
        text.addLayout(chip_row)
        layout.addLayout(text, 1)

        from ui.anim import HoverLift

        self._lift = HoverLift(self)
        self.set_selected(False)

    def _paint_icon(self, selected: bool) -> None:
        if self._logo is not None:
            self.icon_tile.setPixmap(self._logo)
            return
        color = theme.ON_LIME if selected else "#111111"
        self.icon_tile.setPixmap(icons.pixmap(self._icon, color, 24))

    def set_logo(self, logo) -> None:
        if logo is not self._logo:
            self._logo = logo
            self._paint_icon(self._selected)

    def set_selected(self, selected: bool) -> None:
        self._selected = selected
        self.setProperty("selected", selected)
        self.icon_tile.setProperty("selected", selected)
        self._paint_icon(selected)
        _repolish(self, self.icon_tile)

    def set_active(self, active: bool) -> None:
        self.badge.setVisible(active)

    def set_chip(self, text: str, ok: bool = False) -> None:
        self.chip.setText(text)
        self.chip.setVisible(bool(text))
        self.chip.setProperty("ok", ok)
        _repolish(self.chip)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - API Qt
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.profile_id)
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - API Qt
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self.clicked.emit(self.profile_id)
            return
        super().keyPressEvent(event)


class ProfilesPage(PageBase):
    # Emitido depois de ativar/desativar, para as outras páginas atualizarem o estado.
    profiles_changed = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._worker: Optional[TaskWorker] = None
        self._detect_worker: Optional[TaskWorker] = None
        self._is_admin = admin.is_admin()
        self._profiles: List[Profile] = profiles.all_profiles()
        self._by_id: Dict[str, Profile] = {p.id: p for p in self._profiles}
        self._installs: Dict[str, GameInstall] = {}
        self._custom_exe: Dict[str, str] = {}
        self._detected = False
        self._active = profiles.active_profile_id()
        self._selected = self._active or "geral"
        self._cards: Dict[str, ProfileCard] = {}
        self._build()
        self._restore_state()
        self._detect_games()

    # ------------------------------------------------------------------ UI --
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
            tr("Perfis"),
            tr("Escolha o perfil do seu jogo e ative-o com um clique. O SafeOti aplica todas as otimizações "
               "seguras para esse jogo; ao desativar, o Windows volta exatamente ao que estava."),
        ))
        layout.addWidget(AdminNotice(
            tr("Sem privilégios de administrador só é possível aplicar parte de cada perfil.")
        ))

        # Estado atual
        banner = QFrame()
        banner.setObjectName("GamingCard")
        banner_layout = QHBoxLayout(banner)
        banner_layout.setContentsMargins(20, 18, 20, 18)
        text_col = QVBoxLayout()
        self.state_label = QLabel()
        self.state_label.setObjectName("GamingState")
        self.summary_label = QLabel()
        self.summary_label.setObjectName("MutedLabel")
        self.summary_label.setWordWrap(True)
        text_col.addWidget(self.state_label)
        text_col.addWidget(self.summary_label)
        banner_layout.addLayout(text_col, 1)
        self.deactivate_btn = button(tr("Desativar perfil"), "warning")
        self.deactivate_btn.setObjectName("GamingToggle")
        self.deactivate_btn.setMinimumHeight(44)
        self.deactivate_btn.clicked.connect(self._deactivate)
        banner_layout.addWidget(self.deactivate_btn, 0, Qt.AlignVCenter)
        layout.addWidget(banner)

        # Cartões: o Geral a toda a largura, os jogos em grelha de duas colunas
        # (se sobrar um jogo sozinho na última linha, ocupa também a largura toda).
        layout.addWidget(section_label(tr("Escolha um perfil")))
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)
        game_count = sum(1 for profile in self._profiles if profile.game)
        game_index = 0
        for profile in self._profiles:
            card = ProfileCard(profile)
            card.clicked.connect(self._select)
            self._cards[profile.id] = card
            if not profile.game:
                grid.addWidget(card, 0, 0, 1, 2)
            elif game_count % 2 and game_index == game_count - 1:
                grid.addWidget(card, 1 + game_index // 2, 0, 1, 2)
                game_index += 1
            else:
                grid.addWidget(card, 1 + game_index // 2, game_index % 2)
                game_index += 1
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)

        # Detalhes do perfil escolhido
        details = QFrame()
        details.setObjectName("Card")
        details_layout = QVBoxLayout(details)
        details_layout.setContentsMargins(20, 18, 20, 18)
        details_layout.setSpacing(10)
        head = QHBoxLayout()
        head.setSpacing(12)
        self.detail_icon = QLabel()
        self.detail_icon.setFixedSize(28, 28)
        head.addWidget(self.detail_icon, 0, Qt.AlignVCenter)
        self.detail_title = QLabel()
        self.detail_title.setObjectName("ProfileDetailTitle")
        head.addWidget(self.detail_title, 1)
        details_layout.addLayout(head)
        self.detail_description = QLabel()
        self.detail_description.setWordWrap(True)
        self.detail_description.setObjectName("ProfileDescription")
        details_layout.addWidget(self.detail_description)

        self.game_frame = QFrame()
        self.game_frame.setObjectName("ProfileGameBox")
        game_layout = QHBoxLayout(self.game_frame)
        game_layout.setContentsMargins(14, 10, 10, 10)
        game_layout.setSpacing(10)
        self.game_label = QLabel()
        self.game_label.setWordWrap(True)
        self.game_label.setObjectName("ProfileGameText")
        self.game_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        game_layout.addWidget(self.game_label, 1)
        self.browse_btn = button(tr("Escolher o .exe…"), icon_name="pasta")
        self.browse_btn.setToolTip(tr("Use se o jogo estiver instalado num sítio que o SafeOti não encontra."))
        self.browse_btn.clicked.connect(self._browse_game)
        game_layout.addWidget(self.browse_btn, 0, Qt.AlignVCenter)
        self.auto_btn = button(tr("Deteção automática"))
        self.auto_btn.clicked.connect(self._clear_custom_exe)
        game_layout.addWidget(self.auto_btn, 0, Qt.AlignVCenter)
        details_layout.addWidget(self.game_frame)

        self.plan_title = QLabel()
        self.plan_title.setObjectName("SectionTitle")
        details_layout.addWidget(self.plan_title)
        self.plan_label = QLabel()
        self.plan_label.setObjectName("ProfilePlan")
        self.plan_label.setWordWrap(True)
        details_layout.addWidget(self.plan_label)

        self.tip_label = QLabel()
        self.tip_label.setObjectName("ProfileTip")
        self.tip_label.setWordWrap(True)
        details_layout.addWidget(self.tip_label)

        action_row = QHBoxLayout()
        self.conflict_label = QLabel()
        self.conflict_label.setObjectName("MutedLabel")
        self.conflict_label.setWordWrap(True)
        action_row.addWidget(self.conflict_label, 1)
        self.action_btn = button("", "primary")
        self.action_btn.setObjectName("GamingToggle")
        self.action_btn.setMinimumHeight(46)
        self.action_btn.setMinimumWidth(240)
        self.action_btn.clicked.connect(self._action)
        action_row.addWidget(self.action_btn, 0, Qt.AlignVCenter)
        details_layout.addLayout(action_row)
        layout.addWidget(details)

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
        state = profiles.load_state()
        if state.get("active"):
            name = self._name(str(state.get("profile") or ""))
            self._show_changes(state.get("changes", []), state.get("warnings", []),
                               header=tr("Perfil {name} ativo desde {date}", name=name,
                                         date=state.get("activated_at", "?")))
        self._refresh_ui()

    def _name(self, profile_id: str) -> str:
        profile = self._by_id.get(profile_id)
        return profile.name if profile else profile_id

    def _busy(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    def _conflict(self) -> str:
        """Motivo para não poder ativar um perfil agora ("" se não houver)."""
        if self._active:
            return ""
        if fps.is_active():
            return tr("O FPS Máximo está ativo. Desative-o na página FPS Máximo para usar um perfil "
                      "(os perfis já incluem essas otimizações).")
        if gaming.is_active():
            return tr("O Modo Gaming está ativo. Desative-o primeiro: os dois alteram o plano de energia.")
        return ""

    def _refresh_ui(self) -> None:
        self._active = profiles.active_profile_id()
        busy = self._busy()
        if self._active:
            state = profiles.load_state()
            self.state_label.setText(tr("Perfil ativo: {name}", name=self._name(self._active)))
            self.state_label.setProperty("active", True)
            self.summary_label.setText(
                tr("Ativo desde {date}. Ao desativar, o Windows volta ao que estava antes.",
                   date=state.get("activated_at", "?"))
            )
        else:
            self.state_label.setText(tr("Nenhum perfil ativo"))
            self.state_label.setProperty("active", False)
            self.summary_label.setText(tr("Escolha um perfil abaixo e ative-o. Pode desativá-lo a qualquer momento."))
        self.deactivate_btn.setVisible(bool(self._active))
        self.deactivate_btn.setEnabled(not busy)
        _repolish(self.state_label)

        for profile_id, card in self._cards.items():
            card.set_logo(self._logo_for(self._by_id[profile_id], 34))
            card.set_selected(profile_id == self._selected)
            card.set_active(profile_id == self._active)
            card.set_chip(*self._chip_for(self._by_id[profile_id]))
        self._refresh_details()

    def _logo_for(self, profile: Profile, size: int):
        """Logótipo do jogo: imagem em ui/game_logos ou ícone do executável do jogo."""
        if not profile.game:
            return None
        install = self._installs.get(profile.id)
        paths = [self._custom_exe.get(profile.id, "")] + (list(install.paths) if install else [])
        return game_logos.logo(profile.id, paths, size)

    def _chip_for(self, profile: Profile):
        if not profile.game:
            return tr("Todo o PC"), False
        if self._custom_exe.get(profile.id):
            return tr("Executável escolhido"), True
        if not self._detected:
            return tr("A procurar o jogo…"), False
        install = self._installs.get(profile.id)
        if install and install.paths:
            return tr("Jogo encontrado"), True
        return tr("Jogo não encontrado"), False

    def _refresh_details(self) -> None:
        profile = self._by_id[self._selected]
        busy = self._busy()
        self.detail_icon.setPixmap(self._logo_for(profile, 28) or icons.pixmap(profile.icon, "#111111", 26))
        self.detail_title.setText(profile.name)
        self.detail_description.setText(profile.description)

        # Jogo
        self.game_frame.setVisible(bool(profile.game))
        custom = self._custom_exe.get(profile.id, "")
        install = self._installs.get(profile.id)
        if profile.game:
            if custom:
                text = tr("Executável escolhido: {path}", path=custom)
            elif not self._detected:
                text = tr("A procurar o {game} neste PC…", game=profile.game)
            elif install and install.paths:
                text = tr("{game} encontrado em: {path}", game=profile.game, path=install.paths[0])
                if len(install.paths) > 1:
                    text += tr(" (e mais {count})", count=len(install.paths) - 1)
            elif profile.processes:
                text = tr("O {game} não foi encontrado neste PC. A prioridade alta aplica-se na mesma quando o jogo "
                          "abrir; para a placa gráfica, escolha o executável do jogo.", game=profile.game)
            else:
                text = tr("O {game} não foi encontrado neste PC. Escolha o executável do jogo para lhe dar a placa "
                          "gráfica de alto desempenho e prioridade alta; o resto do perfil aplica-se na mesma.",
                          game=profile.game)
            self.game_label.setText(text)
            self.auto_btn.setVisible(bool(custom))
            self.browse_btn.setEnabled(not busy and profile.id != self._active)

        # O que o perfil aplica
        items = profiles.plan(profile.id, install, custom)
        self.plan_title.setText(tr("O que este perfil aplica ({count})", count=len(items)))
        lines = []
        for title, needs_admin in items:
            if needs_admin and not self._is_admin:
                lines.append("🔒  " + title + tr("  — exige administrador"))
            else:
                lines.append("✔  " + title)
        self.plan_label.setText("\n".join(lines))
        self.tip_label.setVisible(bool(profile.tip))
        self.tip_label.setText(tr("Dica: {tip}", tip=profile.tip) if profile.tip else "")

        # Botão principal
        conflict = self._conflict()
        self.conflict_label.setText(conflict)
        self.conflict_label.setVisible(bool(conflict))
        if self._active == profile.id:
            self.action_btn.setText(tr("Desativar perfil {name}", name=profile.name))
            self.action_btn.setProperty("variant", "warning")
        elif self._active:
            self.action_btn.setText(tr("Mudar para {name}", name=profile.name))
            self.action_btn.setProperty("variant", "primary")
        else:
            self.action_btn.setText(tr("Ativar perfil {name}", name=profile.name))
            self.action_btn.setProperty("variant", "primary")
        self.action_btn.setEnabled(not busy and not conflict)
        _repolish(self.action_btn)

    def sync_state(self) -> None:
        """Atualiza a página depois de alterações feitas noutras páginas."""
        if not self._busy():
            self._refresh_ui()

    def showEvent(self, event) -> None:  # noqa: N802 - API Qt
        super().showEvent(event)
        self.sync_state()

    # ---------------------------------------------------------- deteção --
    def _detect_games(self) -> None:
        if self._detect_worker is not None and self._detect_worker.isRunning():
            return
        self._detect_worker = start_task(profiles.find_all_games, on_success=self._on_detected,
                                         on_error=self._on_detect_error)

    def _on_detected(self, result: Dict[str, GameInstall]) -> None:
        self._installs = result
        self._detected = True
        self._refresh_ui()

    def _on_detect_error(self, message: str) -> None:
        log.warning("Perfis: deteção dos jogos falhou: %s", message)
        self._detected = True
        self._refresh_ui()

    def _browse_game(self) -> None:
        profile = self._by_id[self._selected]
        start = os.path.dirname(self._custom_exe.get(profile.id, "")) or os.environ.get("ProgramFiles", "")
        path, _filter = QFileDialog.getOpenFileName(
            self, tr("Escolher o executável do {game}", game=profile.game), start, tr("Programas (*.exe)")
        )
        if path:
            self._custom_exe[profile.id] = os.path.normpath(path)
            self._refresh_ui()

    def _clear_custom_exe(self) -> None:
        self._custom_exe.pop(self._selected, None)
        self._refresh_ui()

    # ------------------------------------------------------------- ações --
    def _select(self, profile_id: str) -> None:
        if profile_id == self._selected:
            return
        self._selected = profile_id
        self._refresh_ui()

    def _set_busy(self, message: str) -> None:
        self.action_btn.setEnabled(False)
        self.deactivate_btn.setEnabled(False)
        self.browse_btn.setEnabled(False)
        self.status.set_message(message)

    def _action(self) -> None:
        if self._busy():
            return
        if self._active == self._selected:
            self._deactivate()
        else:
            self._activate()

    def _activate(self) -> None:
        profile = self._by_id[self._selected]
        custom = self._custom_exe.get(profile.id, "")
        items = profiles.plan(profile.id, self._installs.get(profile.id), custom)
        locked = sum(1 for _title, needs_admin in items if needs_admin) if not self._is_admin else 0
        notes = [tr("Vão ser aplicadas {count} otimizações (lista completa na página).", count=len(items))]
        if self._active:
            notes.append(tr("Primeiro, o perfil {name} é desativado e as definições dele são repostas.",
                            name=self._name(self._active)))
        if locked:
            notes.append(tr("{count} delas exigem administrador e vão ficar por aplicar.", count=locked))
        notes.append(tr("Tudo pode ser reposto em 'Desativar perfil'. Se quiser uma segurança extra, crie antes um "
                        "ponto de restauro (botão na barra lateral)."))
        if not confirm(self, tr("Perfis"), tr("Ativar o perfil {name}?", name=profile.name), "\n\n".join(notes),
                       yes_text=tr("Ativar"), no_text=tr("Cancelar"), danger=False):
            self.status.set_message(tr("Ativação cancelada."))
            return
        self._set_busy(tr("A aplicar o perfil {name}…", name=profile.name))
        task = profiles.switch if self._active else profiles.activate
        self._worker = start_task(task, profile.id, custom, on_success=self._on_activated, on_error=self._on_error)

    def _deactivate(self) -> None:
        if self._busy() or not self._active:
            return
        self._set_busy(tr("A repor as definições anteriores…"))
        self._worker = start_task(profiles.deactivate, on_success=self._on_deactivated, on_error=self._on_error)

    def _on_activated(self, report: ProfileReport) -> None:
        self._worker = None  # o sinal chega antes de a thread terminar
        name = self._name(report.profile)
        self._selected = report.profile or self._selected
        self._show_changes(report.changes, report.warnings, header=tr("Perfil {name} ativado", name=name))
        self._refresh_ui()
        self.profiles_changed.emit()
        if report.warnings:
            self.status.set_message(tr("Perfil ativado. Alguns passos tiveram avisos."), "warning")
        else:
            self.status.set_message(tr("Perfil {name} ativado.", name=name), "success")
        self.status_message.emit(tr("Perfil {name} ativado.", name=name))
        self._notify_effect(report, tr("Perfil aplicado."))

    def _on_deactivated(self, report: ProfileReport) -> None:
        self._worker = None  # o sinal chega antes de a thread terminar
        name = self._name(report.profile)
        self._show_changes(report.changes, report.warnings, header=tr("Perfil {name} desativado", name=name))
        self._refresh_ui()
        self.profiles_changed.emit()
        if report.active:
            self.status.set_message(tr("Nem tudo foi reposto. Veja os avisos e tente de novo."), "warning")
            return
        self.status.set_message(tr("Perfil desativado. Definições anteriores repostas."), "success")
        self.status_message.emit(tr("Perfil {name} desativado.", name=name))
        self._notify_effect(report, tr("Definições repostas."))

    def _notify_effect(self, report: ProfileReport, text: str) -> None:
        if report.restart_needed:
            show_info(self, tr("Perfis"), text, tr("Algumas alterações só ficam em vigor depois de reiniciar o PC."))
        elif report.signout_needed:
            show_info(self, tr("Perfis"), text,
                      tr("Algumas alterações só ficam em vigor depois de terminar sessão no Windows."))

    def _on_error(self, message: str) -> None:
        self._worker = None  # o sinal chega antes de a thread terminar
        self._refresh_ui()
        self.profiles_changed.emit()  # pode ter ficado algo a meio
        self.status.set_message(message, "error")
        show_error(self, tr("Perfis"), message)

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
