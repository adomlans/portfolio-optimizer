# -*- coding: utf-8 -*-
"""quantproof 的异常层级。

设计原则：**每一种"结果不可信"的情形都有自己名字的异常**，
不允许用一个宽泛的 Exception 兜住，更不允许静默降级成等权之类的"能跑就行"。

调用方可以只捕获 QuantProofError 拿到"这份证据不可用"的统一语义；
需要区分处置方式时再按子类分派。
"""

from __future__ import annotations


class QuantProofError(Exception):
    """所有 quantproof 异常的基类。表示"这份证据不可信/不可用"。"""


class SpecError(QuantProofError, ValueError):
    """回测规格本身不合法：参数越界、字段缺失、组合不允许。"""


class DataError(QuantProofError, ValueError):
    """输入数据不满足契约：空表、缺失、重复索引、非数值、长度不足。"""


class InfeasibleError(QuantProofError, ValueError):
    """约束集与参考点冲突，或求出的解违反约束。

    这是**必须炸**的情形：约束无解意味着"这一期没有合法权重"，
    任何"退回等权继续跑"的做法都会把无解伪装成有解。
    """


class SolverFailure(QuantProofError, RuntimeError):
    """求解器没有给出可用解：状态为 None、solver_error、unbounded 等。"""


class FallbackUsed(QuantProofError):
    """显式允许降级（allow_fallback=True）且真的用到了降级时抛出的提示性异常。

    仅在"调用方要求把降级当错误上报"的路径上使用；
    正常情况下由回测把降级计入 failures，由证据报告披露。
    """
