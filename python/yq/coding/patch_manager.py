"""Patch Manager — applies approved patches to codebase."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from .contracts import CodingTaskStatus, CodingAgentRole


class PatchManager:
    """Manages patch application with safety guards."""

    def __init__(self, backup_dir: Optional[str] = None):
        self._backup_dir = Path(backup_dir) if backup_dir else Path("patches/backup")
        self._backup_dir.mkdir(parents=True, exist_ok=True)
        self._applied_patches: List[Dict[str, Any]] = []
        self._failed_patches: List[Dict[str, Any]] = []

    def create_backup(self, target_file: str) -> Optional[Path]:
        """Create backup before patch application."""
        target_path = Path(target_file)
        if not target_path.exists():
            return None
        backup_path = self._backup_dir / f"{target_file}.bak.{int(time.time())}"
        try:
            shutil.copy2(target_path, backup_path)
            return backup_path
        except Exception:
            return None

    def apply_patch(self, patch: Dict[str, Any], target_file: str) -> Dict[str, Any]:
        """Apply an approved patch to target file.

        Returns result with success/failure and audit info.
        """
        target_path = Path(target_file)
        if not target_path.exists():
            return {
                "success": False,
                "error": f"Target file not found: {target_file}",
                "patch_id": patch.get("patch_id", "unknown"),
            }

        # Create backup
        backup = self.create_backup(target_file)
        if backup is None:
            return {
                "success": False,
                "error": "Failed to create backup",
                "patch_id": patch.get("patch_id", "unknown"),
            }

        patch_content = patch.get("patch", "")
        try:
            original = target_path.read_text(encoding="utf-8")
            # Simple patch application (replace first occurrence)
            new_content = original.replace(patch.get("old_text", ""), patch.get("new_text", ""), 1)
            if new_content == original:
                # Old text not found, try applying as-is
                new_content = original + "\n" + patch_content
            target_path.write_text(new_content, encoding="utf-8")
            self._applied_patches.append({
                "patch_id": patch.get("patch_id", "unknown"),
                "target_file": target_file,
                "applied_at_ms": int(time.time() * 1000),
                "backup": str(backup),
            })
            return {
                "success": True,
                "patch_id": patch.get("patch_id", "unknown"),
                "target_file": target_file,
                "backup": str(backup),
            }
        except Exception as e:
            # Restore from backup on failure
            if backup and backup.exists():
                try:
                    target_path.write_text(backup.read_text(encoding="utf-8"), encoding="utf-8")
                except Exception:
                    pass
            return {
                "success": False,
                "error": str(e),
                "patch_id": patch.get("patch_id", "unknown"),
            }

    def rollback(self, target_file: str) -> bool:
        """Rollback last patch."""
        target_path = Path(target_file)
        # Find last backup
        backups = sorted(self._backup_dir.glob(f"{target_file}.bak*.*"))
        if not backups:
            return False
        latest_backup = backups[-1]
        try:
            target_path.write_text(latest_backup.read_text(encoding="utf-8"), encoding="utf-8")
            return True
        except Exception:
            return False

    def stats(self) -> Dict[str, Any]:
        """Get patch manager statistics."""
        return {
            "patches_applied": len(self._applied_patches),
            "patches_failed": len(self._failed_patches),
            "backup_count": len(list(self._backup_dir.glob("*.bak*.*"))),
            "status": "OPERATIONAL",
        }
