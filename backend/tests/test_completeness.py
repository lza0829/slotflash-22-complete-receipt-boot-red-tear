"""完好定义（臂一：绑绿才能完好）夹具。

覆盖题目点名的六个场景：
  1. 启动色全红拒完好
  2. 状态机先绿挂红账（收口拦截落待完好 + 红灯账可核）
  3. 写闪与启动色两边并发翻（线程交错，不变量恒成立、结局可重放）
  4. 半截还没挂上启动色行（写闪中即收口 → 未试启动缺口；写闪中槽禁切）
  5. 启动色稍后翻绿时完好灯不自动回填，须显式再收口
  6. 红灯完好单（实为待完好挂红账）再切槽被拦
另加：绑绿幸福路径、事件流重放一致、在途单互斥。
"""
from __future__ import annotations
import threading

import pytest


# ---------------------------------------------------------------- 辅助
def _order_id(resp) -> int:
    body = resp.json()
    return body["id"] if "id" in body else body["order"]["id"]


def _get_slot(client, board_id, slot_key):
    rows = client.get("/api/闪槽").json()
    return next(r for r in rows if r["board_id"] == board_id and r["slot_key"] == slot_key)


def _get_order(client, oid):
    return next(o for o in client.get("/api/写闪单").json() if o["id"] == oid)


def _chain(client, board_id):
    return next(c for c in client.get("/api/启动链").json() if c["board_id"] == board_id)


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
    """在 board 上对空闲 B 槽开一笔写闪，返回单号。"""
    r = client.post("/api/写闪单", json={"board_id": board_id, "target_slot": "B", "firmware_id": fw})
    assert r.status_code == 200, r.text
    return _order_id(r)


# ---------------------------------------------------------------- 1. 启动色全红拒完好
def test_全红拒完好(client):
    oid = _flash_b(client)
    # 板 1 探针打红（红账同时把旧 A 完好槽降级，本笔 B 仍是写闪中）
    r = client.post("/api/启动链/1/探针色", json={"color": "红", "fail_streak": 1})
    assert r.status_code == 200

    res = client.post(f"/api/写闪单/{oid}/收口").json()
    # 联合不成立：拒标完好
    assert res["ok"] is False and res["blocked"] is True
    assert res["gap_reason"] == "启动色红"

    order = _get_order(client, oid)
    slot_b = _get_slot(client, 1, "B")
    assert order["status"] == "待完好" and order["gap_reason"] == "启动色红"
    assert slot_b["write_state"] == "待完好"            # 状态机没越过到完好
    assert slot_b["boot_color"] == "红"                  # 红灯写闪不投影绿

    # 任何槽都不许出现「完好 + 红」
    for s in client.get("/api/闪槽").json():
        if s["write_state"] == "完好":
            assert s["boot_color"] == "绿"

    snap = _assert_no_violations(client)
    # 红灯写闪计入缺口，绝不计入成功
    assert snap["完好缺口计数"]["待完好缺口总数"] >= 1
    assert snap["完好缺口计数"]["按原因"].get("启动色红", 0) >= 1
    _assert_replay_consistent(client)


# ---------------------------------------------------------------- 2. 状态机先绿挂红账
def test_状态机先绿挂红账(client):
    oid = _flash_b(client)
    # 板 1 当前虽绿，但 B 从未被切去试启动 → 先挂「未试启动」账
    first = client.post(f"/api/写闪单/{oid}/收口").json()
    assert first["blocked"] is True and first["gap_reason"] == "未试启动"
    assert _get_order(client, oid)["status"] == "待完好"

    # 随后探针转红：红账落到这张待完好单上，写闪单与校验屏都可核
    client.post("/api/启动链/1/探针色", json={"color": "红", "fail_streak": 2})
    order = _get_order(client, oid)
    assert order["status"] == "待完好" and order["gap_reason"] == "启动色红"

    snap = _align(client)
    reasons = snap["完好缺口计数"]["按原因"]
    # B 单是启动色红；旧 A 完好槽被红灯降级，挂运行中转红账
    assert reasons.get("启动色红", 0) >= 1
    assert reasons.get("运行中转红", 0) >= 1
    # 红灯账在写闪单列表逐条可核
    gapped = [o for o in client.get("/api/写闪单").json() if o["gap_reason"]]
    assert any(o["id"] == oid and o["gap_reason"] == "启动色红" for o in gapped)
    _assert_no_violations(client)
    _assert_replay_consistent(client)


# ---------------------------------------------------------------- 3. 两边并发翻
def test_并发翻_不变量恒成立且可重放(client):
    import time

    errors: list[Exception] = []

    def post_retry(path, payload, tries=6):
        # WAL 仅单写者，撞锁是瞬时资源争用，退避重试而非裁决失败
        for k in range(tries):
            r = client.post(path, json=payload)
            if r.status_code != 500 or "locked" not in r.text:
                return r
            time.sleep(0.05 * (k + 1))
        raise AssertionError(f"持续锁冲突: {path} {r.text}")

    def worker(seq: int):
        try:
            for i in range(5):
                board = 1 + (i % 2)  # 在两块板之间轮换，制造真实交错
                color = "红" if (seq + i) % 2 == 0 else "绿"
                post_retry(f"/api/启动链/{board}/探针色", {"color": color, "fail_streak": i})
                # 穿插对板 2 的 B 槽开写/收口，红绿交替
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
    # 交错结束后：无任何「完好 + 红」，所有不变量成立，事件流可重放
    for s in client.get("/api/闪槽").json():
        if s["write_state"] == "完好":
            assert s["boot_color"] == "绿"
    _assert_no_violations(client)
    _assert_replay_consistent(client)


# ---------------------------------------------------------------- 4. 半截没挂上启动色行
def test_半截未挂启动色行(client):
    oid = _flash_b(client)
    slot_b = _get_slot(client, 1, "B")
    # 写闪中属已写，boot_color 跟板链色（板 1 当前绿）；空槽才恒灰
    assert slot_b["write_state"] == "写闪中" and slot_b["boot_color"] == "绿"
    empty_a_board2 = _get_slot(client, 2, "A")
    assert empty_a_board2["write_state"] == "空" and empty_a_board2["boot_color"] == "灰"

    # 写闪中就来收口：还没试启动，联合不成立 → 未试启动缺口，不标完好
    res = client.post(f"/api/写闪单/{oid}/收口").json()
    assert res["blocked"] is True and res["gap_reason"] == "未试启动"
    assert _get_slot(client, 1, "B")["write_state"] == "待完好"

    # 写闪中槽禁止切槽（另开一笔落在板 2 验证）
    client.post("/api/写闪单", json={"board_id": 2, "target_slot": "A", "firmware_id": 1})
    blocked = client.post("/api/启动链/切槽", json={"board_id": 2, "target_slot": "A"})
    assert blocked.status_code == 409
    _assert_no_violations(client)
    _assert_replay_consistent(client)


# ---------------------------------------------------------------- 5. 翻绿不回填，须显式再收口
def test_翻绿不自动回填(client):
    oid = _flash_b(client)
    client.post("/api/启动链/1/探针色", json={"color": "红", "fail_streak": 1})
    client.post(f"/api/写闪单/{oid}/收口")
    assert _get_order(client, oid)["status"] == "待完好"

    # 稍后翻绿：完好灯不得自动回填
    client.post("/api/启动链/1/探针色", json={"color": "绿", "fail_streak": 0})
    assert _get_order(client, oid)["status"] == "待完好"
    assert _get_slot(client, 1, "B")["write_state"] == "待完好"

    # 但 B 还没被切去试启动，直接再收口仍被「未试启动」挡
    again = client.post(f"/api/写闪单/{oid}/收口").json()
    assert again["blocked"] is True and again["gap_reason"] == "未试启动"

    # 切到 B 试启动成功（此时链绿、槽为待完好，放行）→ 再显式收口才完好
    sw = client.post("/api/启动链/切槽", json={"board_id": 1, "target_slot": "B"})
    assert sw.status_code == 200 and sw.json()["color"] == "绿"
    final = client.post(f"/api/写闪单/{oid}/收口").json()
    assert final["ok"] is True and final["order"]["status"] == "已完成"
    assert _get_slot(client, 1, "B")["write_state"] == "完好"
    assert _get_order(client, oid)["gap_reason"] is None
    _assert_no_violations(client)
    _assert_replay_consistent(client)


# ---------------------------------------------------------------- 6. 红灯待完好单再切槽被拦
def test_红灯待完好单切槽被拦(client):
    oid = _flash_b(client)
    client.post("/api/启动链/1/探针色", json={"color": "红", "fail_streak": 1})
    client.post(f"/api/写闪单/{oid}/收口")
    assert _get_order(client, oid)["gap_reason"] == "启动色红"

    # 挂红账的待完好槽，再切槽必须被拦
    blocked = client.post("/api/启动链/切槽", json={"board_id": 1, "target_slot": "B"})
    assert blocked.status_code == 409
    assert _chain(client, 1)["active_slot"] == "A"  # 现运行没被撬动

    # 红账清掉（探针翻绿）后放行，且切槽本身不替写闪单标完好
    client.post("/api/启动链/1/探针色", json={"color": "绿", "fail_streak": 0})
    ok = client.post("/api/启动链/切槽", json={"board_id": 1, "target_slot": "B"})
    assert ok.status_code == 200
    assert _get_order(client, oid)["status"] == "待完好"   # 切槽不自动完好
    _assert_no_violations(client)
    _assert_replay_consistent(client)


# ---------------------------------------------------------------- 绑绿幸福路径
def test_绑绿幸福路径(client):
    oid = _flash_b(client)
    # 第一步：板绿但 B 尚未试启动，收口先落待完好（未试启动缺口）
    first = client.post(f"/api/写闪单/{oid}/收口").json()
    assert first["blocked"] is True and first["gap_reason"] == "未试启动"
    # 第二步：切到 B 试启动成功（待完好+链绿放行），切槽归绿但不替写闪单标完好
    assert client.post("/api/启动链/切槽", json={"board_id": 1, "target_slot": "B"}).status_code == 200
    assert _get_order(client, oid)["status"] == "待完好"
    # 第三步：再次显式收口，联合成立 → 一笔完好
    done = client.post(f"/api/写闪单/{oid}/收口").json()
    assert done["ok"] is True
    order = _get_order(client, oid)
    slot_b = _get_slot(client, 1, "B")
    assert order["status"] == "已完成" and order["gap_reason"] is None
    assert slot_b["write_state"] == "完好" and slot_b["boot_color"] == "绿"
    # 已完成单重复收口幂等
    again = client.post(f"/api/写闪单/{oid}/收口").json()
    assert again["ok"] is True
    _assert_no_violations(client)
    _assert_replay_consistent(client)


# ---------------------------------------------------------------- 在途单互斥
def test_同板在途单互斥(client):
    _flash_b(client)
    second = client.post("/api/写闪单", json={"board_id": 1, "target_slot": "B", "firmware_id": 1})
    assert second.status_code == 409
    # 另一块板不受影响
    other = client.post("/api/写闪单", json={"board_id": 2, "target_slot": "A", "firmware_id": 1})
    assert other.status_code == 200


# ---------------------------------------------------------------- 同槽重写归档，I1 不悬空
def test_同槽重写归档旧成单(client):
    oid = _flash_b(client)
    client.post("/api/写闪单/{}/收口".format(oid))  # 落待完好
    client.post("/api/启动链/切槽", json={"board_id": 1, "target_slot": "B"})
    done = client.post(f"/api/写闪单/{oid}/收口").json()
    assert done["ok"] is True
    assert _get_order(client, oid)["status"] == "已完成"

    # 同槽再开一笔写闪：旧成单归档，槽回写闪中，I1 仍成立
    nid = _flash_b(client)
    old = _get_order(client, oid)
    new = _get_order(client, nid)
    assert old["status"] == "已归档"
    assert new["status"] == "写闪中"
    assert _get_slot(client, 1, "B")["write_state"] == "写闪中"
    _assert_no_violations(client)
    _assert_replay_consistent(client)
