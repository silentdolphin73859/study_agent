"""统一错误类型与退出码。

约定（供 CLI 与 agent 复用）:
    0  成功
    2  参数/用法错误
    3  登录态无效或需要重新登录
    4  无法识别系统/适配器
    5  解析失败（返回结构不符合预期）
    6  已识别但暂未实现
    1  其他运行时错误

所有异常都带 code 与 exit_code，CLI 会输出单行 JSON 错误对象（--json-errors 时）。
"""
from __future__ import annotations


class TimetableError(Exception):
    code = "E_OTHER"
    exit_code = 1

    def __init__(self, message: str, *, detail: str | None = None):
        super().__init__(message)
        self.message = message
        self.detail = detail

    def to_dict(self) -> dict:
        d = {"ok": False, "code": self.code, "message": self.message}
        if self.detail:
            d["detail"] = self.detail
        return d


class UsageError(TimetableError):
    code = "E_USAGE"
    exit_code = 2


class AuthError(TimetableError):
    code = "E_AUTH"
    exit_code = 3


class DetectError(TimetableError):
    code = "E_DETECT"
    exit_code = 4


class ParseError(TimetableError):
    code = "E_PARSE"
    exit_code = 5


class NotImplementedVendor(TimetableError):
    code = "E_NOT_IMPLEMENTED"
    exit_code = 6


class HttpStatusError(TimetableError):
    code = "E_HTTP_STATUS"
    exit_code = 1
