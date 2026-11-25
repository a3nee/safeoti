"""Testes do perfil FPS Máximo (registo, serviços e powercfg simulados)."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import fps, gaming  # noqa: E402
from core.utils import CommandResult  # noqa: E402

NEW_GUID = "11111111-2222-3333-4444-555555555555"
DVR_KEY = ("HKCU", r"System\GameConfigStore", "GameDVR_Enabled")
HAGS_KEY = ("HKLM", r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "HwSchMode")


class FpsFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="safeoti_fps_")
        self.registry = {DVR_KEY: (1, fps.REG_DWORD)}
        self.denied_roots = set()
        self.schemes = {gaming.GUID_BALANCED: "Equilibrado"}
        self.active = gaming.GUID_BALANCED
        self.services = {"SysMain": True, "WSearch": False, "DiagTrack": True}
        self.calls = []

        def fake_run(args, timeout=60, encoding=None):
            self.calls.append(list(args))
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

        for patcher in (
            mock.patch.dict(os.environ, {"APPDATA": self.tmp}),
            mock.patch.object(fps, "IS_WINDOWS", True),
            mock.patch.object(gaming, "IS_WINDOWS", True),
            mock.patch.object(fps, "run_hidden", fake_run),
            mock.patch.object(gaming, "run_hidden", fake_run),
            mock.patch.object(fps, "reg_read", reg_read),
            mock.patch.object(fps, "reg_write", reg_write),
            mock.patch.object(fps, "reg_delete", reg_delete),
            mock.patch.object(fps, "service_running", lambda name: self.services.get(name)),
            mock.patch.object(fps, "_broadcast_setting_change", lambda area: None),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _all_ids(self):
        return [t.id for t in fps.all_tweaks()]

    def test_full_cycle_restores_everything(self) -> None:
        before = dict(self.registry)
        report = fps.activate(fps.FpsOptions(tweaks=self._all_ids()), admin_check=lambda: True)

        self.assertTrue(fps.is_active())
        self.assertEqual(report.warnings, [])
        self.assertTrue(report.restart_needed)
        self.assertEqual(self.active, NEW_GUID)
        self.assertEqual(self.registry[DVR_KEY][0], 0)
        self.assertEqual(self.registry[HAGS_KEY][0], 2)
        self.assertEqual(self.services, {"SysMain": False, "WSearch": False, "DiagTrack": False})
        self.assertTrue(all(fps.status().values()))
        with self.assertRaises(fps.FpsError):
            fps.activate(fps.FpsOptions(tweaks=["game_dvr"]), admin_check=lambda: True)

        report = fps.deactivate()
        self.assertFalse(report.active)
        self.assertFalse(fps.is_active())
        self.assertEqual(self.registry, before)
        self.assertEqual(self.active, gaming.GUID_BALANCED)
        self.assertNotIn(NEW_GUID, self.schemes)
        # Só os serviços que o perfil parou são iniciados de novo.
        self.assertEqual(self.services, {"SysMain": True, "WSearch": False, "DiagTrack": True})

    def test_values_already_right_are_left_alone(self) -> None:
        self.registry[DVR_KEY] = (0, fps.REG_DWORD)
        appcapture = ("HKCU", r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled")
        self.registry[appcapture] = (0, fps.REG_DWORD)
        report = fps.activate(fps.FpsOptions(tweaks=["game_dvr", "game_mode"]), admin_check=lambda: True)
        self.assertEqual(fps.load_state()["tweaks"], {})
        self.assertEqual(len(report.changes), 2)
        fps.deactivate()
        self.assertEqual(self.registry[DVR_KEY], (0, fps.REG_DWORD))

    def test_admin_tweaks_are_skipped_without_admin(self) -> None:
        report = fps.activate(fps.FpsOptions(tweaks=["game_dvr", "gpu_scheduling", "services"]),
                              admin_check=lambda: False)
        self.assertEqual(len(report.warnings), 2)
        self.assertNotIn(HAGS_KEY, self.registry)
        self.assertTrue(self.services["SysMain"])
        self.assertEqual(self.registry[DVR_KEY][0], 0)

    def test_failed_revert_stays_active_for_retry(self) -> None:
        fps.activate(fps.FpsOptions(tweaks=["game_dvr", "gpu_scheduling"]), admin_check=lambda: True)
        self.denied_roots.add("HKLM")
        report = fps.deactivate()
        self.assertTrue(report.active)
        self.assertTrue(fps.is_active())
        self.assertEqual(self.registry[DVR_KEY][0], 1)  # o que podia ser reposto foi
        self.assertEqual(list(fps.load_state()["tweaks"]), ["gpu_scheduling"])

        self.denied_roots.clear()
        report = fps.deactivate()
        self.assertFalse(report.active)
        self.assertNotIn(HAGS_KEY, self.registry)

    def test_game_gpu_preference(self) -> None:
        exe = os.path.join(self.tmp, "jogo.exe")
        open(exe, "wb").close()
        key = ("HKCU", fps.GAME_GPU_KEY, os.path.normpath(exe))
        fps.activate(fps.FpsOptions(tweaks=[], game_exe=exe), admin_check=lambda: False)
        self.assertEqual(self.registry[key], (fps.GAME_GPU_VALUE, fps.REG_SZ))
        fps.deactivate()
        self.assertNotIn(key, self.registry)
        with self.assertRaises(fps.FpsError):
            fps.activate(fps.FpsOptions(game_exe=os.path.join(self.tmp, "nao_existe.exe")))

    def test_blocked_while_gaming_mode_is_active(self) -> None:
        gaming.activate(gaming.GamingOptions(close_apps=False))
        with self.assertRaises(fps.FpsError):
            fps.activate(fps.FpsOptions(tweaks=["power_plan"]), admin_check=lambda: True)


if __name__ == "__main__":
    unittest.main()
