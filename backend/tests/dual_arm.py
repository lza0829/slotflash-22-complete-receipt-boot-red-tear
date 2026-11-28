"""双臂核验夹具 —— 同一笔「完好」在两套口径下必须给出相反结论。

题目钉死的夹具场景：「完好已绿、启动色全红」。

* 证据臂（臂一 · 绑绿才能完好）＝ 生产唯一口径，直接打真实 ASGI 路由，
  由 app.services.completeness 在单事务内裁决。红灯证据臂必须把完好绿退回。
* 缺口臂（臂二 · 完好启动色缺口账）＝ 仅用于对照的纯函数预言机，**不接入
  生产路由、不写库**：它允许完好回执先绿，但启动色/现运行对不齐时必须冻结
  完好宣称、点亮「完好启动色缺口」。

两臂在同一夹具上结论相反，且各自自洽——这正是题目要求的「核验时两臂结论
相反」。生产系统只贯彻臂一；臂二只活在本夹具里，证明「假完好宣称已与启动色
证据拧开」这一缺陷长什么样、以及为什么单一事实源必须由证据裁决。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.services import completeness

# ---- 词汇与生产口径对齐（completeness 常量的本地镜像，便于纯函数读） ----
GREEN = completeness.GREEN
RED = completeness.RED
GRAY = completeness.GRAY
INTACT = completeness.INTACT
ORDER_DONE = completeness.ORDER_DONE


@dataclass
class Evidence:
    """同屏可核的三面证据（完好灯 / 启动色失败行 / 现运行指示）。"""

    slot_lamp_green: bool          # 完好灯：槽 write_state==完好 且投影绿
    boot_color: str                # 启动色失败行：板 boot_chain.color
    is_current_running: bool       # 现运行指示：槽 role==现运行
    audit_replayable: bool = True  # 审计重放：该笔完好能否由事件流重建


@dataclass
class Verdict:
    arm: str
    intact_claim_holds: bool       # 「完好」宣称是否成立
    receipt_may_stay_green: bool   # 完好回执是否允许暂留绿
    claim_frozen: bool             # 完好宣称是否被冻结
    gap_open: str | None           # 点亮的完好启动色缺口（None=无缺口）
    reasons: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- 臂一：证据裁决
def evidence_arm_verdict(ev: Evidence) -> Verdict:
    """臂一口径（与 docs/完好判定口径.md 的 I0 绑绿完全一致）。

    完好宣称须能由 完好灯 ∪ 启动色行 ∪ 现运行指示 ∪ 审计重放 同时支撑；
    缺任一侧就把标完好那笔退回（不允许冻结挂账式的暂留绿）。
    """
    reasons: list[str] = []
    if not ev.slot_lamp_green:
        reasons.append("完好灯未亮绿")
    if ev.boot_color != GREEN:
        reasons.append(f"启动色失败行={ev.boot_color}（非绿）")
    if not ev.is_current_running:
        reasons.append("现运行指示不指向该槽")
    if not ev.audit_replayable:
        reasons.append("审计重放捞不到同笔完好戳")

    holds = not reasons
    return Verdict(
        arm="臂一·证据绑绿",
        intact_claim_holds=holds,
        # 证据臂没有「暂留」：不成立即退回，回执不得继续挂绿
        receipt_may_stay_green=holds,
        claim_frozen=False,
        gap_open=None if holds else "证据不齐-退回完好",
        reasons=reasons,
    )


# ---------------------------------------------------------------- 臂二：缺口账裁决
def gap_arm_verdict(ev: Evidence) -> Verdict:
    """臂二口径（被生产否决，仅作对照预言机）。

    完好回执可先绿；但启动色或现运行指示对不齐时，须钉「完好启动色缺口」并
    冻结完好宣称。缺口仍挂着时，写切成投影不得记成写切成（宣称对外只读冻结）。
    """
    aligned = ev.boot_color == GREEN and ev.is_current_running
    if aligned and ev.audit_replayable:
        return Verdict(
            arm="臂二·缺口账",
            intact_claim_holds=True,
            receipt_may_stay_green=True,
            claim_frozen=False,
            gap_open=None,
            reasons=["启动色绿且现运行对齐，缺口清零"],
        )

    gap = "完好启动色缺口"
    reasons = []
    if ev.boot_color != GREEN:
        reasons.append(f"启动色={ev.boot_color}对不齐")
    if not ev.is_current_running:
        reasons.append("现运行指示对不齐")
    if not ev.audit_replayable:
        reasons.append("审计重放缺戳")
    # 回执允许暂留绿（灯先绿过），但宣称冻结、缺口点亮
    return Verdict(
        arm="臂二·缺口账",
        intact_claim_holds=False,
        receipt_may_stay_green=ev.slot_lamp_green,  # 灯绿过就允许回执暂留
        claim_frozen=True,
        gap_open=gap,
        reasons=reasons,
    )


def dual_arm_run(ev: Evidence) -> dict:
    """同一证据跑两臂，返回两笔裁决，供夹具断言结论相反/各自自洽。"""
    v1 = evidence_arm_verdict(ev)
    v2 = gap_arm_verdict(ev)
    return {
        "证据": ev,
        "证据臂": v1,
        "缺口臂": v2,
        "两臂结论相反": v1.intact_claim_holds != v2.intact_claim_holds
        or v1.receipt_may_stay_green != v2.receipt_may_stay_green,
    }
