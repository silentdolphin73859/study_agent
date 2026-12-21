"""适配器注册表。新增学校/系统在此登记即可被 CLI 自动发现。"""
from __future__ import annotations

from typing import Dict, List

from .base import Adapter, AdapterResult, base_url_of
from .generic import GenericAdapter
from .hust_hub import HustHubAdapter
from .qiangzhi import QiangzhiAdapter
from .smartcourse import SmartcourseAdapter
from .zfsoft_new import ZfsoftNewAdapter
from .zfsoft_old import ZfsoftOldAdapter

ADAPTERS: Dict[str, Adapter] = {}
for _cls in (
    HustHubAdapter,
    ZfsoftNewAdapter,
    ZfsoftOldAdapter,
    QiangzhiAdapter,
    GenericAdapter,
    SmartcourseAdapter,
):
    ADAPTERS[_cls.name] = _cls()


def get_adapter(name: str) -> Adapter:
    if name not in ADAPTERS:
        from ..errors import DetectError

        raise DetectError(
            f"未知适配器: {name!r}",
            detail="可用适配器: " + ", ".join(sorted(ADAPTERS)),
        )
    return ADAPTERS[name]


def adapter_names() -> List[str]:
    return sorted(ADAPTERS)


__all__ = [
    "ADAPTERS",
    "Adapter",
    "AdapterResult",
    "base_url_of",
    "get_adapter",
    "adapter_names",
]
