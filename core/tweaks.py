"""Otimizações do PC: definições reais do Windows, aplicadas e repostas uma a uma.

Ao contrário do perfil FPS Máximo (liga/desliga em bloco), cada otimização
daqui é independente. Antes de alterar um valor do registo, o valor anterior é
guardado em %APPDATA%\\SafeOti\\tweaks_state.json; "Repor" devolve exatamente
esse valor e só mexe no que o SafeOti alterou.

Nenhuma destas definições é usada pelo perfil FPS Máximo, por isso os dois
podem estar ativos ao mesmo tempo sem se atropelarem.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

from . import fps
from .admin import is_admin
from .fps import REG_DWORD, REG_SZ, RegSetting
from .gaming import GamingError
from .i18n import tr
from .settings import delete_json_state, read_json_state, write_json_state
from .utils import IS_WINDOWS

log = logging.getLogger("safeoti.tweaks")

STATE_FILE = "tweaks_state.json"

# Quando é que a alteração fica em vigor.
EFFECT_NOW = ""
EFFECT_SIGNOUT = "signout"
EFFECT_RESTART = "restart"
_EFFECT_RANK = {EFFECT_NOW: 0, EFFECT_SIGNOUT: 1, EFFECT_RESTART: 2}


class TweakError(GamingError):
    """Erro das otimizações do PC (mensagem pronta a mostrar)."""


@dataclass(frozen=True)
class PcTweak:
    id: str
    category: str
    title: str
    description: str
    settings: Tuple[RegSetting, ...]
    needs_admin: bool = False
    effect: str = EFFECT_NOW
    default: bool = True
    broadcast: str = ""  # área a anunciar com WM_SETTINGCHANGE depois de alterar


@dataclass
class TweakReport:
    changes: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    effect: str = EFFECT_NOW  # o efeito mais exigente entre as alterações feitas


_DESKTOP = r"Control Panel\Desktop"
_ACCESSIBILITY = r"Control Panel\Accessibility"
_EXPLORER = r"Software\Microsoft\Windows\CurrentVersion\Explorer"
_CDM = r"Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager"
_POLICIES = r"SOFTWARE\Policies\Microsoft"


def all_tweaks() -> List[PcTweak]:
    """Otimizações disponíveis, pela ordem em que aparecem na página."""
    interface = tr("Rapidez da interface")
    background = tr("Segundo plano")
    network = tr("Rede e dados")
    return [
        # ------------------------------------------------------ interface --
        PcTweak(
            "menu_delay", interface,
            tr("Menus sem atraso"),
            tr("O Windows espera 400 ms antes de abrir cada submenu. Passa a abrir de imediato."),
            settings=(RegSetting("HKCU", _DESKTOP, "MenuShowDelay", "0", REG_SZ),),
            effect=EFFECT_SIGNOUT,
        ),
        PcTweak(
            "startup_delay", interface,
            tr("Programas de arranque sem espera"),
            tr("Depois de iniciar sessão, o Windows atrasa de propósito os programas de arranque. Sem esse atraso, "
               "ficam prontos mais cedo. Num disco rígido lento, o ambiente de trabalho pode demorar um pouco mais "
               "a responder logo após o arranque."),
            settings=(RegSetting("HKCU", _EXPLORER + r"\Serialize", "StartupDelayInMSec", 0),),
            effect=EFFECT_SIGNOUT,
        ),
        PcTweak(
            "accessibility_shortcuts", interface,
            tr("Atalhos de acessibilidade desligados"),
            tr("Carregar 5 vezes em Shift (Teclas Presas), manter Shift 8 segundos (Teclas de Filtragem) ou "
               "Num Lock 5 segundos (Teclas de Alternância) deixa de abrir uma janela a meio do trabalho ou de um "
               "jogo. As funções continuam disponíveis nas Definições do Windows."),
            settings=(
                RegSetting("HKCU", _ACCESSIBILITY + r"\StickyKeys", "Flags", "506", REG_SZ),
                RegSetting("HKCU", _ACCESSIBILITY + r"\Keyboard Response", "Flags", "122", REG_SZ),
                RegSetting("HKCU", _ACCESSIBILITY + r"\ToggleKeys", "Flags", "58", REG_SZ),
            ),
            effect=EFFECT_SIGNOUT,
        ),
        PcTweak(
            "animations", interface,
            tr("Animações de janelas desligadas"),
            tr("Desliga a animação ao minimizar e maximizar janelas e as animações da barra de tarefas. As janelas "
               "aparecem de imediato; nota-se mais em PCs modestos."),
            settings=(
                RegSetting("HKCU", _DESKTOP + r"\WindowMetrics", "MinAnimate", "0", REG_SZ),
                RegSetting("HKCU", _EXPLORER + r"\Advanced", "TaskbarAnimations", 0),
            ),
            effect=EFFECT_SIGNOUT,
        ),
        PcTweak(
            "shutdown", interface,
            tr("Encerramento mais rápido"),
            tr("Ao desligar, o Windows espera até 5 segundos por cada serviço que não responde. Passa a esperar 2."),
            settings=(
                RegSetting("HKLM", r"SYSTEM\CurrentControlSet\Control", "WaitToKillServiceTimeout", "2000", REG_SZ),
            ),
            needs_admin=True,
            effect=EFFECT_RESTART,
        ),
        # -------------------------------------------------- segundo plano --
        PcTweak(
            "suggestions", background,
            tr("Sugestões e apps promovidas desligadas"),
            tr("Impede o Windows de instalar sozinho apps sugeridas e desliga as dicas e sugestões no menu Iniciar "
               "e nas notificações."),
            settings=(
                RegSetting("HKCU", _CDM, "SilentInstalledAppsEnabled", 0),
                RegSetting("HKCU", _CDM, "SystemPaneSuggestionsEnabled", 0),
                RegSetting("HKCU", _CDM, "SoftLandingEnabled", 0),
                RegSetting("HKCU", _CDM, "SubscribedContent-338389Enabled", 0),
            ),
        ),
        PcTweak(
            "web_search", background,
            tr("Pesquisa do menu Iniciar sem resultados da web"),
            tr("A pesquisa deixa de consultar o Bing a cada tecla: mostra só programas, ficheiros e definições, e "
               "responde mais depressa."),
            settings=(
                RegSetting("HKCU", r"Software\Policies\Microsoft\Windows\Explorer", "DisableSearchBoxSuggestions", 1),
            ),
            needs_admin=True,
            effect=EFFECT_SIGNOUT,
        ),
        PcTweak(
            "widgets", background,
            tr("Widgets e notícias desligados"),
            tr("Desliga o painel de Widgets (Windows 11) e as Notícias e interesses (Windows 10), que ficam a "
               "atualizar conteúdo em segundo plano e ocupam memória."),
            settings=(
                RegSetting("HKLM", _POLICIES + r"\Dsh", "AllowNewsAndInterests", 0),
                RegSetting("HKLM", _POLICIES + r"\Windows\Windows Feeds", "EnableFeeds", 0),
            ),
            needs_admin=True,
            effect=EFFECT_RESTART,
        ),
        PcTweak(
            "background_apps", background,
            tr("Apps da Microsoft Store paradas em segundo plano"),
            tr("Impede as apps da Store de correr quando estão fechadas, o que liberta memória e processador. "
               "Atenção: essas apps (Correio, Calendário, etc.) deixam de mostrar notificações enquanto fechadas."),
            settings=(RegSetting("HKLM", _POLICIES + r"\Windows\AppPrivacy", "LetAppsRunInBackground", 2),),
            needs_admin=True,
            effect=EFFECT_RESTART,
            default=False,
        ),
        PcTweak(
            "edge_background", background,
            tr("Microsoft Edge fora do segundo plano"),
            tr("O Edge deixa de arrancar às escondidas com o Windows (Arranque rápido) e de ficar a correr depois "
               "de fechado, o que liberta memória. Em troca, a primeira janela do Edge demora um pouco mais a abrir."),
            settings=(
                RegSetting("HKLM", _POLICIES + r"\Edge", "StartupBoostEnabled", 0),
                RegSetting("HKLM", _POLICIES + r"\Edge", "BackgroundModeEnabled", 0),
            ),
            needs_admin=True,
            effect=EFFECT_RESTART,
        ),
        PcTweak(
            "search_highlights", background,
            tr("Destaques da pesquisa desligados"),
            tr("A caixa de pesquisa deixa de descarregar e mostrar imagens e sugestões do dia vindas da Internet."),
            settings=(
                RegSetting("HKCU", r"Software\Microsoft\Windows\CurrentVersion\SearchSettings",
                           "IsDynamicSearchBoxEnabled", 0),
            ),
            effect=EFFECT_SIGNOUT,
        ),
        PcTweak(
            "activity_history", background,
            tr("Histórico de atividade desligado"),
            tr("O Windows deixa de registar as apps e ficheiros que abre e de enviar esse histórico para a sua "
               "conta Microsoft."),
            settings=(
                RegSetting("HKLM", _POLICIES + r"\Windows\System", "PublishUserActivities", 0),
                RegSetting("HKLM", _POLICIES + r"\Windows\System", "UploadUserActivities", 0),
            ),
            needs_admin=True,
            effect=EFFECT_RESTART,
        ),
        PcTweak(
            "error_reporting", background,
            tr("Relatórios de erros desligados"),
            tr("Quando um programa falha, o Windows deixa de recolher dados e de os enviar à Microsoft, o que "
               "poupa disco e processador nesse momento. Atenção: também deixa de procurar soluções para a falha."),
            settings=(
                RegSetting("HKLM", _POLICIES + r"\Windows\Windows Error Reporting", "Disabled", 1),
            ),
            needs_admin=True,
            default=False,
        ),
        # ----------------------------------------------------------- rede --
        PcTweak(
            "delivery_optimization", network,
            tr("Atualizações sem partilha com outros PCs"),
            tr("O Windows deixa de usar a sua ligação e o seu disco para enviar atualizações a outros PCs "
               "(Otimização da Entrega). As atualizações passam a vir só dos servidores da Microsoft."),
            settings=(RegSetting("HKLM", _POLICIES + r"\Windows\DeliveryOptimization", "DODownloadMode", 0),),
            needs_admin=True,
        ),
        PcTweak(
            "telemetry", network,
            tr("Telemetria no mínimo"),
            tr("Reduz ao mínimo os dados de diagnóstico enviados à Microsoft. Nas edições Home e Pro o Windows "
               "continua a enviar os dados obrigatórios; os opcionais deixam de ser enviados."),
            settings=(RegSetting("HKLM", _POLICIES + r"\Windows\DataCollection", "AllowTelemetry", 0),),
            needs_admin=True,
        ),
        PcTweak(
            "advertising_id", network,
            tr("ID de publicidade desligado"),
            tr("As apps deixam de usar o identificador de publicidade da sua conta para lhe mostrar anúncios "
               "personalizados."),
            settings=(
                RegSetting("HKCU", r"Software\Microsoft\Windows\CurrentVersion\AdvertisingInfo", "Enabled", 0),
            ),
        ),
        PcTweak(
            "tailored_experiences", network,
            tr("Experiências personalizadas desligadas"),
            tr("A Microsoft deixa de usar os seus dados de diagnóstico para lhe mostrar dicas, anúncios e "
               "recomendações à medida."),
            settings=(
                RegSetting("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Privacy",
                           "TailoredExperiencesWithDiagnosticDataEnabled", 0),
            ),
        ),
        PcTweak(
            "feedback", network,
            tr("Pedidos de opinião desligados"),
            tr("O Windows deixa de mostrar notificações a pedir a sua opinião sobre o sistema."),
            settings=(RegSetting("HKCU", r"Software\Microsoft\Siuf\Rules", "NumberOfSIUFInPeriod", 0),),
        ),
    ]


# --------------------------------------------------------------------------- #
# Estado
# --------------------------------------------------------------------------- #
def load_state() -> dict:
    return read_json_state(STATE_FILE)


def applied_ids() -> Set[str]:
    """Otimizações que o SafeOti aplicou e que ainda pode repor."""
    return set(load_state().get("tweaks") or {})


def _save_state(state: dict) -> None:
    if state.get("tweaks"):
        write_json_state(STATE_FILE, state)
    else:
        delete_json_state(STATE_FILE)


def status() -> Dict[str, bool]:
    """Para cada otimização, se o Windows já está configurado dessa forma neste momento."""
    result: Dict[str, bool] = {}
    for tweak in all_tweaks():
        try:
            result[tweak.id] = all(fps._setting_ok(setting) for setting in tweak.settings)
        except OSError as exc:
            log.warning("Otimizações: não foi possível verificar %s: %s", tweak.id, exc)
            result[tweak.id] = False
    return result


def _stronger(current: str, new: str) -> str:
    return new if _EFFECT_RANK.get(new, 0) > _EFFECT_RANK.get(current, 0) else current


def _undo_partial(saved: dict) -> bool:
    """Desfaz o que chegou a ser escrito antes de uma falha. False se sobrou algo por repor."""
    try:
        fps._revert_settings(saved)
    except OSError:
        log.warning("Otimizações: alteração parcial não pôde ser desfeita", exc_info=True)
    return not saved.get("registry")


# --------------------------------------------------------------------------- #
# Aplicar / repor
# --------------------------------------------------------------------------- #
def apply(ids: Iterable[str], admin_check: Callable[[], bool] = is_admin) -> TweakReport:
    """Aplica as otimizações indicadas e devolve o que foi alterado."""
    if not IS_WINDOWS:
        raise TweakError(tr("As otimizações só estão disponíveis no Windows."))
    wanted_ids = set(ids)
    wanted = [tweak for tweak in all_tweaks() if tweak.id in wanted_ids]
    if not wanted:
        raise TweakError(tr("Escolha pelo menos uma otimização."))

    elevated = admin_check()
    state = load_state()
    applied: dict = state.setdefault("tweaks", {})
    report = TweakReport()
    try:
        for tweak in wanted:
            if tweak.id in applied:
                report.changes.append(tr("{title}: já aplicada pelo SafeOti", title=tweak.title))
                continue
            if tweak.needs_admin and not elevated:
                report.warnings.append(
                    tr("{title}: exige privilégios de administrador (não aplicada).", title=tweak.title)
                )
                continue
            saved: dict = {}
            try:
                changed = fps._apply_settings(tweak.settings, saved)
            except OSError as exc:
                if isinstance(exc, PermissionError):
                    report.warnings.append(
                        tr("{title}: sem permissão para alterar esta definição.", title=tweak.title)
                    )
                else:
                    report.warnings.append(tr("{title}: {error}", title=tweak.title, error=exc))
                if not _undo_partial(saved):
                    # Ficou a meio: guarda-se para o utilizador poder repor mais tarde.
                    applied[tweak.id] = _entry(tweak, saved)
                continue
            if not changed:
                report.changes.append(tr("{title}: já estava assim (sem alteração)", title=tweak.title))
                continue
            applied[tweak.id] = _entry(tweak, saved)
            fps._broadcast_setting_change(tweak.broadcast)
            report.changes.append(tweak.title)
            report.effect = _stronger(report.effect, tweak.effect)
            log.info("Otimizações: aplicada %s", tweak.id)
    finally:
        _save_state(state)
    for warning in report.warnings:
        log.warning("Otimizações: %s", warning)
    return report


def _entry(tweak: PcTweak, saved: dict) -> dict:
    saved.update(
        title=tweak.title,
        effect=tweak.effect,
        broadcast=tweak.broadcast,
        applied_at=time.strftime("%Y-%m-%d %H:%M:%S"),
    )
    return saved


def revert(ids: Optional[Iterable[str]] = None) -> TweakReport:
    """Repõe os valores anteriores das otimizações indicadas (todas, se ``ids`` for None)."""
    state = load_state()
    applied: dict = state.get("tweaks") or {}
    state["tweaks"] = applied
    if ids is None:
        targets = list(applied)
    else:
        wanted_ids = set(ids)
        targets = [tweak_id for tweak_id in applied if tweak_id in wanted_ids]
    if not targets:
        raise TweakError(tr("Nenhuma das otimizações escolhidas foi aplicada pelo SafeOti; não há nada a repor."))

    report = TweakReport()
    try:
        for tweak_id in reversed(targets):
            saved = applied[tweak_id]
            title = saved.get("title") or tweak_id
            try:
                fps._revert_settings(saved)
            except PermissionError:
                report.warnings.append(
                    tr("{title}: exige privilégios de administrador para repor. Reinicie o SafeOti como "
                       "administrador.", title=title)
                )
                continue
            except (OSError, KeyError, ValueError, TypeError) as exc:
                report.warnings.append(tr("{title}: {error}", title=title, error=exc))
                continue
            fps._broadcast_setting_change(str(saved.get("broadcast") or ""))
            del applied[tweak_id]
            report.changes.append(tr("Reposto: {title}", title=title))
            report.effect = _stronger(report.effect, str(saved.get("effect") or ""))
            log.info("Otimizações: reposta %s", tweak_id)
    finally:
        _save_state(state)
    for warning in report.warnings:
        log.warning("Otimizações: %s", warning)
    return report
