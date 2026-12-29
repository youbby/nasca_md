"""Read-only Office COM and local image OCR proof of concept."""

import site
import sys
import sysconfig
from pathlib import Path

# The offline bundle contains native extensions for one Python ABI only.
# addsitedir also processes pywin32.pth so its COM DLLs can be found.
# Windows CPython before 3.13 may not report SOABI.
ABI = sysconfig.get_config_var("SOABI") or (
    f"cp{sys.version_info.major}{sys.version_info.minor}-{sysconfig.get_platform().replace('-', '_')}"
)
VENDOR = Path(__file__).resolve().parents[1] / "vendor" / ABI
if VENDOR.is_dir():
    site.addsitedir(str(VENDOR))
