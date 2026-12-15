"""Tests for the game backup helper."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from vgap_host import backup


class BackupTests(unittest.TestCase):
    def test_numbering_and_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp) / "demo"
            game.mkdir()
            (game / "pdata.hst").write_bytes(b"one")

            first = backup.create_backup(game)
            self.assertEqual(first["name"], "demo.BAK1")
            (game / "pdata.hst").write_bytes(b"two")
            second = backup.create_backup(game)
            self.assertEqual(second["name"], "demo.BAK2")
            self.assertEqual([item["name"] for item in backup.backup_entries(game)], ["demo.BAK1", "demo.BAK2"])

            result = backup.restore_backup(game, "demo.BAK1")
            self.assertEqual(result["safety_backup"], "demo.BAK3")
            self.assertEqual((game / "pdata.hst").read_bytes(), b"one")
            self.assertEqual(len(backup.backup_entries(game)), 3)

    def test_rejects_foreign_backup_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp) / "demo"
            game.mkdir()
            with self.assertRaises(ValueError):
                backup.restore_backup(game, "other.BAK1")


if __name__ == "__main__":
    unittest.main()
