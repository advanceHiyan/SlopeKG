"""Remove an owned file without changing attributes of shared originals."""
import os
from pathlib import Path
import stat


def unlink_owned_file(path):
    path = Path(path)
    try:
        path.unlink()
    except PermissionError:
        info = path.lstat()
        readonly = getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_READONLY', 0)
        reparse = getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)
        if os.name != 'nt' or not readonly or reparse or not stat.S_ISREG(info.st_mode):
            raise
        # chmod affects every hard link to a file, including a protected original.
        if info.st_nlink != 1:
            raise PermissionError(f'只读文件仍有其他硬链接，未更改共用文件属性：{path}')
        path.chmod(info.st_mode | stat.S_IWRITE)
        try:
            path.unlink()
        except OSError:
            # A real sharing/ACL failure remains retryable; restore the attribute.
            if path.exists() and path.lstat().st_ino == info.st_ino:
                path.chmod(info.st_mode)
            raise
