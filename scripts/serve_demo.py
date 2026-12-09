"""启动后端与 web/ 静态页面服务；具体路由及目录边界见 slopekg.server。

此脚本只设置项目导入路径并进入服务主函数，不在这里执行资料识别或模型调用。
config/ 保存配置，output/ 保存运行产物，二者都不属于前端源码目录。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from slopekg.server import main  # noqa: E402


if __name__ == "__main__":
    main()
