"""Read-only Office COM and local image OCR proof of concept."""

import site
import sysconfig
from pathlib import Path

# The offline bundle contains native extensions for one Python ABI only.
# addsitedir also processes pywin32.pth so its COM DLLs can be found.
_abi = sysconfig.get_config_var("SOABI")
if _abi:
    _vendor = Path(__file__).resolve().parents[1] / "vendor" / _abi
    if _vendor.is_dir():
        site.addsitedir(str(_vendor))
