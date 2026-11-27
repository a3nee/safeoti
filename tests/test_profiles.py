"""Testes dos perfis de jogo (registo, serviços e powercfg simulados)."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import fps, gaming, profiles, tweaks  # noqa: E402
from core.settings import write_json_state  # noqa: E402
from core.utils import CommandResult  # noqa: E402

NEW_GUID = "11111111-2222-3333-4444-555555555555"
DVR_KEY = ("HKCU", r"System\GameConfigStore", "GameDVR_Enabled")
SERVICES_BEFORE = {"SysMain": True, "WSearch": False, "DiagTrack": True}


def _ifeo_key(exe: str) -> tuple:
    return ("HKLM", profiles.IFEO_KEY + "\\" + exe + r"\PerfOptions", "CpuPriorityClass")


class ProfileFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="safeoti_profiles_")
        self.registry = {DVR_KEY: (1, fps.REG_DWORD)}
        self.denied_roots = set()
        self.schemes = {gaming.GUID_BALANCED: "Equilibrado"}
        self.active = gaming.GUID_BALANCED
        self.services = dict(SERVICES_BEFORE)
        self.deleted_keys = []
        self.install = profiles.GameInstall()

        def fake_run(args, timeout=60, encoding=None):
            if args[0] == "sc.exe":
                self.services[args[2]] = args[1] == "start"
                return CommandResult(0, "", "")
            if args[1] == "/getactivescheme":
                return CommandResult(0, f"Power Scheme GUID: {self.active}  ({self.schemes[self.active]})", "")
            if args[1] == "/list":
                lines = [f"Power Scheme GUID: {g}  ({n})" for g, n in self.schemes.items()]
                return CommandResult(0, "\n".join(lines), "")
            if args[1] == "/duplicatescheme":
                self.schemes[NEW_GUID] = "Ultimate Performance"
                return CommandResult(0, f"Power Scheme GUID: {NEW_GUID}  (Ultimate Performance)", "")
            if args[1] == "/setactive":
                self.active = args[2]
                return CommandResult(0, "", "")
            if args[1] == "/delete":
                self.schemes.pop(args[2], None)
                return CommandResult(0, "", "")
            return CommandResult(1, "", "?")

        def reg_read(root, path, name):
            return self.registry.get((root, path, name))

        def reg_write(root, path, name, value, kind):
            if root in self.denied_roots:
                raise PermissionError(5, "Acesso negado")
            self.registry[(root, path, name)] = (value, kind)

        def reg_delete(root, path, name):
            if root in self.denied_roots:
                raise PermissionError(5, "Acesso negado")
            self.registry.pop((root, path, name), None)

        def reg_delete_empty_key(root, path):
            # Nunca toca no registo verdadeiro; só "apaga" se não houver valores nessa chave nem abaixo dela.
            prefix = path.lower() + "\\"
            for key_root, key_path, _name in self.registry:
                if key_root == root and (key_path.lower() == path.lower() or key_path.lower().startswith(prefix)):
                    return False
            self.deleted_keys.append((root, path))
            return True

        for patcher in (
            mock.patch.dict(os.environ, {"APPDATA": self.tmp}),
            mock.patch.object(fps, "IS_WINDOWS", True),
            mock.patch.object(gaming, "IS_WINDOWS", True),
            mock.patch.object(tweaks, "IS_WINDOWS", True),
            mock.patch.object(profiles, "IS_WINDOWS", True),
            mock.patch.object(fps, "run_hidden", fake_run),
            mock.patch.object(gaming, "run_hidden", fake_run),
            mock.patch.object(fps, "reg_read", reg_read),
            mock.patch.object(fps, "reg_write", reg_write),
            mock.patch.object(fps, "reg_delete", reg_delete),
            mock.patch.object(fps, "reg_delete_empty_key", reg_delete_empty_key),
            mock.patch.object(fps, "service_running", lambda name: self.services.get(name)),
            mock.patch.object(fps, "_broadcast_setting_change", lambda area: None),
            # A deteção dos jogos procura no disco verdadeiro; aqui o jogo "não está instalado".
            mock.patch.object(profiles, "find_game", lambda profile_id: self.install),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _fake_exe(self, name: str) -> str:
        folder = os.path.join(self.tmp, "Jogo")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name)
        with open(path, "wb"):
            pass
        return path

    def _assert_back_to_start(self, before: dict) -> None:
        self.assertEqual(self.registry, before)
        self.assertEqual(self.active, gaming.GUID_BALANCED)
        self.assertNotIn(NEW_GUID, self.schemes)
        self.assertEqual(self.services, SERVICES_BEFORE)
        self.assertFalse(fps.is_active())
        self.assertEqual(tweaks.applied_ids(), set())
        self.assertEqual(profiles.active_profile_id(), "")

    # ------------------------------------------------------------- catálogo --
    def test_catalog_has_every_profile(self) -> None:
        ids = [p.id for p in profiles.all_profiles()]
        self.assertEqual(ids, ["geral", "cs2", "fortnite", "roblox", "fivem", "robrun"])
        fps_ids = {t.id for t in fps.all_tweaks()}
        pc_ids = {t.id for t in tweaks.all_tweaks()}
        for profile in profiles.all_profiles():
            self.assertTrue(set(profile.fps_tweaks) <= fps_ids, profile.id)
            self.assertTrue(set(profile.pc_tweaks) <= pc_ids, profile.id)
            if profile.game:
                self.assertIn(profile.id, profiles._FINDERS)  # todos os jogos têm forma de ser encontrados
            else:
                self.assertEqual(profile.processes, (), profile.id)

    def test_general_profile_uses_every_safe_optimization(self) -> None:
        general = profiles.get_profile("geral")
        self.assertEqual(set(general.fps_tweaks), {t.id for t in fps.all_tweaks()})
        self.assertGreaterEqual(len(general.pc_tweaks), len(tweaks.all_tweaks()) - 2)
        for profile in profiles.all_profiles():
            self.assertTrue(set(profile.pc_tweaks) <= set(general.pc_tweaks), profile.id)

    def test_unknown_profile(self) -> None:
        with self.assertRaises(profiles.ProfileError):
            profiles.get_profile("nao-existe")
        self.assertEqual(profiles.profile_name("cs2"), "Counter-Strike 2")

    def test_plan_lists_game_priority_even_without_install(self) -> None:
        items = profiles.plan("roblox")
        titles = [title for title, _needs_admin in items]
        self.assertIn("Prioridade alta do processador para RobloxPlayerBeta.exe", titles)
        self.assertTrue(dict(items)["Prioridade alta do processador para RobloxPlayerBeta.exe"])

    # ----------------------------------------------------------- ativação --
    def test_general_full_cycle_restores_everything(self) -> None:
        before = dict(self.registry)
        report = profiles.activate("geral", admin_check=lambda: True)

        self.assertTrue(report.active)
        self.assertEqual(report.warnings, [])
        self.assertEqual(profiles.active_profile_id(), "geral")
        self.assertTrue(fps.is_active())
        self.assertEqual(fps.owner(), "geral")
        self.assertEqual(self.active, NEW_GUID)
        self.assertEqual(self.registry[DVR_KEY][0], 0)
        self.assertEqual(self.services, {"SysMain": False, "WSearch": False, "DiagTrack": False})
        applied = tweaks.applied_ids()
        self.assertTrue(applied)
        self.assertTrue(applied <= set(profiles.get_profile("geral").pc_tweaks))
        self.assertEqual(sorted(profiles.load_state()["pc_tweaks"]), sorted(applied))

        report = profiles.deactivate()
        self.assertFalse(report.active)
        self.assertEqual(report.warnings, [])
        self._assert_back_to_start(before)

    def test_game_profile_sets_gpu_and_priority_and_cleans_up(self) -> None:
        exe = self._fake_exe("cs2.exe")
        before = dict(self.registry)
        profiles.activate("cs2", game_exe=exe, admin_check=lambda: True)

        gpu_key = ("HKCU", fps.GAME_GPU_KEY, os.path.normpath(exe))
        self.assertEqual(self.registry[gpu_key][0], fps.GAME_GPU_VALUE)
        self.assertEqual(self.registry[_ifeo_key("cs2.exe")][0], profiles.CPU_PRIORITY_HIGH)

        profiles.deactivate()
        self._assert_back_to_start(before)
        ifeo_exe = profiles.IFEO_KEY + r"\cs2.exe"
        self.assertIn(("HKLM", ifeo_exe + r"\PerfOptions"), self.deleted_keys)
        self.assertIn(("HKLM", ifeo_exe), self.deleted_keys)
        self.assertNotIn(("HKLM", profiles.IFEO_KEY), self.deleted_keys)

    def test_custom_exe_name_also_gets_priority(self) -> None:
        exe = self._fake_exe("FiveM_b3095_GTAProcess.exe")
        profiles.activate("fivem", game_exe=exe, admin_check=lambda: True)
        self.assertIn(_ifeo_key("FiveM_GTAProcess.exe"), self.registry)
        self.assertIn(_ifeo_key("FiveM_b3095_GTAProcess.exe"), self.registry)
        profiles.deactivate()
        self.assertNotIn(_ifeo_key("FiveM_b3095_GTAProcess.exe"), self.registry)

    def test_rob_run_without_exe_touches_no_game_keys(self) -> None:
        titles = [title for title, _needs_admin in profiles.plan("robrun")]
        self.assertFalse([t for t in titles if "Rob Run" in t or ".exe" in t], titles)
        before = dict(self.registry)
        report = profiles.activate("robrun", admin_check=lambda: True)
        self.assertTrue(report.active)
        self.assertEqual(report.warnings, [])
        self.assertFalse([key for key in self.registry if key[1].startswith(profiles.IFEO_KEY)])
        self.assertFalse([key for key in self.registry if key[1] == fps.GAME_GPU_KEY])
        self.assertEqual(self.active, NEW_GUID)
        profiles.deactivate()
        self._assert_back_to_start(before)

    def test_rob_run_with_chosen_exe_sets_gpu_and_priority(self) -> None:
        exe = self._fake_exe("RobRun.exe")
        before = dict(self.registry)
        profiles.activate("robrun", game_exe=exe, admin_check=lambda: True)
        self.assertEqual(self.registry[("HKCU", fps.GAME_GPU_KEY, os.path.normpath(exe))][0], fps.GAME_GPU_VALUE)
        self.assertEqual(self.registry[_ifeo_key("RobRun.exe")][0], profiles.CPU_PRIORITY_HIGH)
        profiles.deactivate()
        self._assert_back_to_start(before)

    def test_detected_install_is_used(self) -> None:
        exe = self._fake_exe("RobloxPlayerBeta.exe")
        self.install = profiles.GameInstall(paths=[exe], processes=["RobloxPlayerBeta.exe"])
        profiles.activate("roblox", admin_check=lambda: True)
        self.assertEqual(self.registry[("HKCU", fps.GAME_GPU_KEY, os.path.normpath(exe))][0], fps.GAME_GPU_VALUE)

    def test_invalid_exe_is_refused_before_changing_anything(self) -> None:
        before = dict(self.registry)
        with self.assertRaises(gaming.GamingError):
            profiles.activate("cs2", game_exe=os.path.join(self.tmp, "nao-existe.exe"), admin_check=lambda: True)
        self.assertEqual(self.registry, before)
        self.assertEqual(profiles.active_profile_id(), "")

    def test_tweaks_applied_before_the_profile_are_kept(self) -> None:
        tweaks.apply(["widgets"], admin_check=lambda: True)
        widgets_state = dict(self.registry)

        profiles.activate("cs2", admin_check=lambda: True)
        self.assertNotIn("widgets", profiles.load_state()["pc_tweaks"])
        profiles.deactivate()

        self.assertEqual(tweaks.applied_ids(), {"widgets"})
        self.assertEqual(self.registry, widgets_state)

    # ------------------------------------------------------- conflitos --
    def test_refuses_while_fps_page_is_active(self) -> None:
        fps.activate(fps.FpsOptions(tweaks=["game_mode"]), admin_check=lambda: True)
        with self.assertRaises(profiles.ProfileError):
            profiles.activate("geral", admin_check=lambda: True)
        self.assertEqual(profiles.active_profile_id(), "")
        self.assertEqual(fps.owner(), "")

    def test_refuses_while_gaming_mode_is_active(self) -> None:
        write_json_state(gaming.STATE_FILE, {"active": True})
        with self.assertRaises(profiles.ProfileError):
            profiles.activate("cs2", admin_check=lambda: True)
        self.assertEqual(profiles.active_profile_id(), "")

    def test_switch_between_profiles(self) -> None:
        before = dict(self.registry)
        profiles.activate("cs2", admin_check=lambda: True)
        with self.assertRaises(profiles.ProfileError):
            profiles.activate("fortnite", admin_check=lambda: True)

        profiles.switch("fortnite", admin_check=lambda: True)
        self.assertEqual(profiles.active_profile_id(), "fortnite")
        self.assertEqual(fps.owner(), "fortnite")
        self.assertNotIn(_ifeo_key("cs2.exe"), self.registry)
        self.assertIn(_ifeo_key("FortniteClient-Win64-Shipping.exe"), self.registry)

        profiles.deactivate()
        self._assert_back_to_start(before)

    def test_deactivate_without_profile(self) -> None:
        report = profiles.deactivate()
        self.assertFalse(report.active)
        self.assertEqual(report.changes, ["Nenhum perfil estava ativo."])

    # ------------------------------------------------- sem administrador --
    def test_without_admin_skips_protected_parts_and_restores(self) -> None:
        self.denied_roots = {"HKLM"}
        before = dict(self.registry)
        report = profiles.activate("geral", admin_check=lambda: False)

        self.assertTrue(report.warnings)
        self.assertEqual(self.services, SERVICES_BEFORE)
        self.assertFalse(any(root == "HKLM" for root, _path, _name in self.registry))

        profiles.deactivate()
        self._assert_back_to_start(before)

    def test_failed_revert_keeps_profile_for_retry(self) -> None:
        before = dict(self.registry)
        profiles.activate("geral", admin_check=lambda: True)

        self.denied_roots = {"HKLM"}  # por exemplo, o SafeOti foi reaberto sem administrador
        report = profiles.deactivate()
        self.assertTrue(report.active)
        self.assertTrue(report.warnings)
        self.assertEqual(profiles.active_profile_id(), "geral")

        self.denied_roots = set()
        report = profiles.deactivate()
        self.assertFalse(report.active)
        self._assert_back_to_start(before)


class RobRunFinderTests(unittest.TestCase):
    """Deteção do Rob Run numa árvore de pastas falsa (nunca olha para o disco verdadeiro)."""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="safeoti_robrun_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = {
            "ProgramFiles": os.path.join(self.tmp, "pf"),
            "ProgramFiles(x86)": os.path.join(self.tmp, "pf86"),
            "ProgramData": os.path.join(self.tmp, "pd"),
            "LOCALAPPDATA": os.path.join(self.tmp, "local"),
            "APPDATA": os.path.join(self.tmp, "roaming"),
            "SystemDrive": os.path.join(self.tmp, "drive"),
        }
        for patcher in (mock.patch.dict(os.environ, env), mock.patch.object(fps, "reg_read", lambda *a: None)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _file(self, *parts: str) -> str:
        path = os.path.join(self.tmp, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb"):
            pass
        return path

    def test_not_installed(self) -> None:
        self._file("pf86", "Steam", "steamapps", "common", "Robots", "Robots.exe")
        install = profiles._find_rob_run()
        self.assertEqual(install.paths, [])
        self.assertEqual(install.processes, [])

    def test_steam_library_skips_helpers_and_redist(self) -> None:
        game = self._file("pf86", "Steam", "steamapps", "common", "Rob Run", "RobRun.exe")
        self._file("pf86", "Steam", "steamapps", "common", "Rob Run", "UnityCrashHandler64.exe")
        self._file("pf86", "Steam", "steamapps", "common", "Rob Run", "_CommonRedist", "vcredist_x64.exe")
        install = profiles._find_rob_run()
        self.assertEqual(install.paths, [os.path.normpath(game)])
        self.assertEqual(install.processes, ["RobRun.exe"])

    def test_epic_unreal_layout_finds_stub_and_shipping_exe(self) -> None:
        folder = os.path.join(self.tmp, "biblioteca", "RobRun")
        stub = self._file("biblioteca", "RobRun", "RobRun.exe")
        shipping = self._file("biblioteca", "RobRun", "RobRun", "Binaries", "Win64", "RobRun-Win64-Shipping.exe")
        self._file("biblioteca", "RobRun", "Engine", "Binaries", "Win64", "CrashReportClient.exe")
        manifest = self._file("pd", "Epic", "UnrealEngineLauncher", "LauncherInstalled.dat")
        with open(manifest, "w", encoding="utf-8") as fh:
            json.dump({"InstallationList": [{"AppName": "a1b2c3", "InstallLocation": folder}]}, fh)
        install = profiles._find_rob_run()
        self.assertEqual(sorted(install.paths), sorted([os.path.normpath(stub), os.path.normpath(shipping)]))
        self.assertEqual(sorted(install.processes), ["RobRun-Win64-Shipping.exe", "RobRun.exe"])

    def test_exe_with_other_name_uses_shallowest(self) -> None:
        game = self._file("local", "Programs", "rob-run", "Game.exe")
        self._file("local", "Programs", "rob-run", "unins000.exe")
        self._file("local", "Programs", "rob-run", "tools", "editor.exe")
        install = profiles._find_rob_run()
        self.assertEqual(install.paths, [os.path.normpath(game)])
        self.assertEqual(install.processes, ["Game.exe"])


if __name__ == "__main__":
    unittest.main()
