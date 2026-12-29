"""可运行演示：契约 → provider → use 挂载 → 运行时校验/脱敏。

运行：python demo.py
"""

from __future__ import annotations

import providers.fake_search as fake_search
from loader import ToolConfig
from runtime import format_result, run_search


def main() -> None:
    configs = [ToolConfig(name="web_search", use="providers.fake_search:provider")]

    # 1) 正常路径：provider 返回合法载荷 → 校验 → 规范化 → 格式化输出
    fake_search._request = lambda **kwargs: {
        "query": kwargs["query"],
        "results": [
            {"title": "DeerFlow", "url": "https://deer-flow.example.com/docs"},
            {"title": "内网地址会被筛掉", "url": "http://192.168.1.10/admin"},
            {"title": "带凭证 URL 会被筛掉", "url": "https://user:pass@example.com/x"},
        ],
    }
    result = run_search("deer-flow", configs)
    print("== 正常结果（已校验 + 已筛 URL）==")
    print(format_result(result))

    # 2) 格式错误：容器类型不对 → 拒绝，不把原始 payload 交给模型
    fake_search._request = lambda **kwargs: {"query": "secret-query", "results": "not-a-list"}
    try:
        run_search("secret-query", configs)
    except RuntimeError as exc:
        print("\n== 格式错误被拒绝 ==")
        print(exc)

    # 3) 错误脱敏：provider 抛出的异常只报类型，不回显查询/密钥
    print("\n== 诊断日志只报异常类型，不含查询/凭证（见上方 WARNING 日志）==")


if __name__ == "__main__":
    main()
