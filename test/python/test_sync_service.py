import unittest
from pathlib import Path, PurePosixPath
from unittest.mock import patch

from scripts import sync_service


class SyncServiceWslGuardTests(unittest.TestCase):
    def test_windows_path_to_wsl_conversion(self):
        self.assertEqual(
            sync_service._windows_path_to_wsl(Path(r"C:\Ubuntu\home\asus\code\marzneshin-agent-os")),
            "/mnt/c/Ubuntu/home/asus/code/marzneshin-agent-os",
        )
        self.assertEqual(
            sync_service._windows_path_to_wsl(PurePosixPath("/mnt/c/repo")),
            "/mnt/c/repo",
        )

    def test_parse_wsl_unit_probe_detects_same_repo_conflict(self):
        probe_stdout = (
            "# /home/asus/.config/systemd/user/marzneshin-sync.service\n"
            "[Service]\n"
            "WorkingDirectory=/mnt/c/Ubuntu/home/asus/code/marzneshin-agent-os\n"
            'ExecStart="/usr/bin/python3" "/mnt/c/Ubuntu/home/asus/code/marzneshin-agent-os/scripts/sync_fabric.py" watch\n'
            "__WSL_ACTIVE__\n"
            "active\n"
            "__WSL_ENABLED__\n"
            "enabled\n"
        )
        info = sync_service._parse_wsl_unit_probe(
            probe_stdout, "/mnt/c/Ubuntu/home/asus/code/marzneshin-agent-os"
        )
        self.assertTrue(info["configured"])
        self.assertTrue(info["active"])
        self.assertTrue(info["enabled"])
        self.assertTrue(info["same_repo"])
        self.assertTrue(info["conflict"])

    def test_parse_wsl_unit_probe_ignores_different_repo(self):
        probe_stdout = (
            "[Service]\n"
            "WorkingDirectory=/mnt/c/other-repo\n"
            "__WSL_ACTIVE__\n"
            "active\n"
            "__WSL_ENABLED__\n"
            "enabled\n"
        )
        info = sync_service._parse_wsl_unit_probe(
            probe_stdout, "/mnt/c/Ubuntu/home/asus/code/marzneshin-agent-os"
        )
        self.assertTrue(info["configured"])
        self.assertFalse(info["same_repo"])
        self.assertFalse(info["conflict"])

    def test_windows_start_and_install_blocked_when_wsl_systemd_configured(self):
        wsl_conflict = {
            "available": True,
            "configured": True,
            "active": True,
            "enabled": True,
            "same_repo": True,
            "conflict": True,
            "wsl_repo_path": "/mnt/c/Ubuntu/home/asus/code/marzneshin-agent-os",
            "unit_name": sync_service.SYSTEMD_UNIT_NAME,
            "state": "active",
        }
        with patch.object(sync_service, "_is_windows", return_value=True), patch.object(
            sync_service, "detect_wsl_systemd_service", return_value=wsl_conflict
        ):
            start_res = sync_service.start_background_daemon()
            self.assertTrue(start_res["blocked"])
            self.assertEqual(start_res["action"], "blocked_by_wsl_systemd")

            install_res = sync_service.install_service(dry_run=False, windows=True)
            self.assertTrue(install_res["blocked"])
            self.assertEqual(install_res["action"], "blocked_by_wsl_systemd")

            dry_res = sync_service.install_service(dry_run=True, windows=True)
            self.assertEqual(dry_res["action"], "dry_run_install")
            self.assertTrue(dry_res["wsl_service"]["conflict"])


if __name__ == "__main__":
    unittest.main()
