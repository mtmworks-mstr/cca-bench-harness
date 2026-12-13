from __future__ import annotations

import os
import stat
from pathlib import Path


def is_link(path: Path) -> bool:
    """symlink・junction・その他の再解析ポイントなら True。"""
    try:
        if path.is_symlink():
            return True
        junction = getattr(path, "is_junction", None)
        if junction is not None and junction():
            return True
        attributes = getattr(os.lstat(path), "st_file_attributes", 0)
    except OSError:
        return False
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
