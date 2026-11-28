"""双臂核验夹具：同一笔写闪，在「完好已绿、启动色全红」下两臂结论相反。

覆盖题目点名的核验步骤：
  1. 完好绿、启动色红（夹具主场景）——证据臂退回 vs 缺口臂冻结+点亮缺口
  2. 红灯后完好回灰（生产臂一：完好槽被降级为待完好，投影不再绿）
  3. 审计有完好启动色行空（事件旁读：拦截笔无完好戳；无门面篡改时重放一致）
  4. 旁读偷改完好戳（带外篡改 → 重放立刻不一致，假宣称无法冒充可重放）
  5. 标完好与打红交错（线程交错，不变量恒成立、结局可重放）

生产系统只贯彻臂一；臂二由 tests/dual_arm.py 的纯预言机给出，绝不接生产路由。
"""
from __future__ import annotations
import json
import threading

from dual_arm import Evidence, evidence_arm_verdict, gap_arm_verdict, dual_arm_run


# ---------------------------------------------------------------- 辅助
def _order_id(resp) -> int:
    body = resp.json()
    return body["id"] if "id" in body else body["order"]["id"]


def _get_slot(client, board_id, slot_key):
    return next(
        s for s in client.get("/api/闪槽").json()
        if s["board_id"] == board_id and s["slot_key"] == slot_key
    )


def _get_order(client, oid):
    return next(o for o in client.get("/api/写闪单").json() if o["id"] == oid)


def _align(client):
    return client.get("/api/校验").json()


def _assert_no_violations(client):
    snap = _align(client)
    assert snap["不变量自检"]["通过"] is True, snap["不变量自检"]["违背项"]
    return snap


def _assert_replay_consistent(client):
    rep = client.post("/api/校验/重放").json()
    assert rep["一致"] is True, rep["差异"]
    assert rep["套用变更事件"] >= 1
    return rep


def _flash_b(client, board_id=1, fw=1):
    r = client.post("/api/写闪单", json={"board_id": board_id, "target_slot": "B", "firmware_id": fw})
    assert r.status_code == 200, r.text
    return _order_id(r)


def _make_intact_b(client):
    """走完整臂一幸福路径，把板 1 的 B 槽做成真实完好（灯绿、链绿、现运行）。"""
    oid = _flash_b(client)
    first = client.post(f"/api/写闪单/{oid}/收口").json()
    assert first["blocked"] is True and first["gap_reason"] == "未试启动"
    assert client.post("/api/启动链/切槽", json={"board_id": 1, "target_slot": "B"}).status_code == 200
    done = client.post(f"/api/写闪单/{oid}/收口").json()
    assert done["ok"] is True and done["order"]["status"] == "已完成"
    slot = _get_slot(client, 1, "B")
    assert slot["write_state"] == "完好" and slot["boot_color"] == "绿"
    return oid


# ================================================================ 夹具主场景
def test_夹具_完好已绿启动色全红_两臂结论相反(client):
    oid = _make_intact_b(client)

    # 探针把启动色整条打红（臂一红灯不可压完好：B 完好槽被降级、成单重开挂账）
    client.post("/api/启动链/1/探针色", json={"color": "红", "fail_streak": 1})
    slot = _get_slot(client, 1, "B")
    order = _get_order(client, oid)

    # 同屏可核证据：完好灯已被打回（不再绿）、启动色失败行一路红、现运行仍指 B
    ev = Evidence(
        slot_lamp_green=(slot["write_state"] == "完好" and slot["boot_color"] == "绿"),
        boot_color="红",
        is_current_running=(slot["role"] == "现运行"),
        audit_replayable=True,
    )
    assert ev.slot_lamp_green is False and ev.boot_color == "红"

    run = dual_arm_run(ev)
    v1, v2 = run["证据臂"], run["缺口臂"]

    # 证据臂（=生产臂一）：红灯证据把完好绿退回，宣称不成立、回执不许暂留绿
    assert v1.intact_claim_holds is False
    assert v1.receipt_may_stay_green is False
    assert v1.gap_open is not None

    # 缺口臂（对照臂二）：同一夹具下允许回执暂留，但必须冻结宣称并点亮缺口
    assert v2.receipt_may_stay_green is False  # 灯已被臂一打回，无绿可暂留
    # 用「灯先绿过」的原始证据再跑一次臂二，体现两臂对同笔的分歧
    ev_green_lamp = Evidence(slot_lamp_green=True, boot_color="红",
                             is_current_running=True, audit_replayable=True)
    v2b = gap_arm_verdict(ev_green_lamp)
    assert v2b.receipt_may_stay_green is True     # 臂二允许回执先绿
    assert v2b.claim_frozen is True               # 但宣称冻结
    assert v2b.gap_open == "完好启动色缺口"        # 缺口点亮
    assert v2b.intact_claim_holds is False

    # 两臂对「灯绿+链红」这同一证据，结论相反
    v1b = evidence_arm_verdict(ev_green_lamp)
    assert v1b.intact_claim_holds is False and v1b.receipt_may_stay_green is False
    assert v1b.receipt_may_stay_green != v2b.receipt_may_stay_green

    # 生产库态本身贯彻臂一：B 已不是完好，成单挂运行中转红账
    assert slot["write_state"] == "待完好"
    assert order["status"] == "待完好" and order["gap_reason"] == "运行中转红"
    _assert_no_violations(client)
    _assert_replay_consistent(client)


# ================================================================ 红灯后完好回灰
def test_红灯后完好回灰_证据臂无完好红灯并存(client):
    _make_intact_b(client)
    client.post("/api/启动链/1/探针色", json={"color": "红", "fail_streak": 1})

    # 全库不存在任何「完好 + 红」：完好槽投影必为绿
    for s in client.get("/api/闪槽").json():
        if s["write_state"] == "完好":
            assert s["boot_color"] == "绿"
    # 板 1 已无完好槽（A、B 都被红灯降级为待完好），即完好灯已被打回
    board1 = [s for s in client.get("/api/闪槽").json() if s["board_id"] == 1]
    assert all(s["write_state"] != "完好" for s in board1)
    _assert_no_violations(client)
    _assert_replay_consistent(client)


# ================================================================ 审计旁读：无完好戳、行空可核
def test_审计旁读_拦截笔无完好戳且重放一致(client):
    oid = _flash_b(client)
    client.post("/api/启动链/1/探针色", json={"color": "红", "fail_streak": 1})
    res = client.post(f"/api/写闪单/{oid}/收口").json()
    assert res["blocked"] is True and res["gap_reason"] == "启动色红"

    events = client.get("/api/事件").json()
    # 该笔的可旁读事件里不得有成功收口（绑绿收口）戳——拦截笔没有完好戳
    related = [e for e in events if e["ref"] == f"order-{oid}"]
    assert related, "该笔写闪必须留有可旁读事件"
    for e in related:
        op = json.loads(e["detail"]).get("op", {})
        assert op.get("action") != "绑绿收口"
    # 最近一条事件镜像里该单终态是待完好，绝不是已完成（行空/缺口可核）
    latest = json.loads(related[0]["detail"])
    order_rows = latest["snapshot"]["flash_orders"]["rows"]
    cols = latest["snapshot"]["flash_orders"]["cols"]
    idx = {c: i for i, c in enumerate(cols)}
    mine = [r for r in order_rows if r[idx["id"]] == oid][0]
    assert mine[idx["status"]] == "待完好" and mine[idx["gap_reason"]] == "启动色红"

    # 无门面带外写入：事件流重建与现库逐表一致
    _assert_replay_consistent(client)
    _assert_no_violations(client)


# ================================================================ 旁读偷改完好戳 → 重放报警
def test_旁读偷改完好戳_重放必不一致(client):
    oid = _make_intact_b(client)
    # 模拟「事件旁读捞不到同笔完好戳」的带外篡改：绕过裁决服务直接改库，且不写事件
    from app.db import connect
    conn = connect()
    try:
        conn.execute("UPDATE slots SET boot_color='红' WHERE board_id=1 AND slot_key='B'")
        conn.execute("UPDATE flash_orders SET note='门面伪完好' WHERE id=?", (oid,))
        conn.commit()
    finally:
        conn.close()

    # 现库已被拧花，但事件流里没有这笔变更 → 重放立刻暴露分叉
    rep = client.post("/api/校验/重放").json()
    assert rep["一致"] is False
    drifted = {d["table"] for d in rep["差异"]}
    assert {"slots", "flash_orders"} & drifted

    # 不变量自检同样抓到「投影/状态对不齐」，假宣称无法蒙混
    snap = _align(client)
    codes = {v["code"] for v in snap["不变量自检"]["违背项"]}
    assert snap["不变量自检"]["通过"] is False
    assert "I3-投影不一致" in codes


# ================================================================ 标完好与打红交错
def test_标完好与打红交错_不变量恒成立且可重放(client):
    errors: list[Exception] = []

    def post_retry(path, payload, tries=6):
        import time
        for k in range(tries):
            r = client.post(path, json=payload)
            if r.status_code != 500 or "locked" not in r.text:
                return r
            time.sleep(0.05 * (k + 1))
        raise AssertionError(f"持续锁冲突: {path} {r.text}")

    def worker(seq: int):
        try:
            for i in range(5):
                board = 1 + (i % 2)
                color = "红" if (seq + i) % 2 == 0 else "绿"
                post_retry(f"/api/启动链/{board}/探针色", {"color": color, "fail_streak": i})
                if board == 2:
                    r = post_retry("/api/写闪单",
                                   {"board_id": 2, "target_slot": "B", "firmware_id": 1})
                    if r.status_code == 200:
                        post_retry(f"/api/写闪单/{r.json()['id']}/收口", {})
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(s,)) for s in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors

    for s in client.get("/api/闪槽").json():
        if s["write_state"] == "完好":
            assert s["boot_color"] == "绿"
    _assert_no_violations(client)
    _assert_replay_consistent(client)


# ================================================================ 两臂各自自洽
def test_两臂预言机各自自洽(client):
    # 全绿对齐：两臂都认完好
    good = Evidence(slot_lamp_green=True, boot_color="绿",
                    is_current_running=True, audit_replayable=True)
    assert evidence_arm_verdict(good).intact_claim_holds is True
    assert gap_arm_verdict(good).intact_claim_holds is True
    assert gap_arm_verdict(good).claim_frozen is False

    # 红灯：证据臂退回、缺口臂冻结挂缺口（处置不同但都不放行假完好）
    red = Evidence(slot_lamp_green=True, boot_color="红",
                   is_current_running=True, audit_replayable=True)
    e1, e2 = evidence_arm_verdict(red), gap_arm_verdict(red)
    assert e1.intact_claim_holds is False and e1.receipt_may_stay_green is False
    assert e2.intact_claim_holds is False and e2.claim_frozen is True
    assert e2.gap_open == "完好启动色缺口"

    # 审计缺戳：两臂都否决（旁读捞不到同笔完好戳 → 宣称不成立）
    noaudit = Evidence(True, "绿", True, audit_replayable=False)
    assert evidence_arm_verdict(noaudit).intact_claim_holds is False
    assert gap_arm_verdict(noaudit).intact_claim_holds is False
