# -*- coding: utf-8 -*-
"""
╔══════════════════════════════════════════════════════════════════════╗
║        双文件分层架构 —— 一致性验证脚本 (Dual-Format Verify)         ║
║                                                                      ║
║  验证 .wqs 初设 / .wqss 存档 双文件架构的正确性:                     ║
║    1. 初设模板加载 → 开局态校验                                      ║
║    2. 存档往返一致性（推进→存→清空→重载→逐项比对）                   ║
║    3. 旧版混合格式兼容（battle_snapshot.wqs）                        ║
║    4. 格式分离校验（wqs 无运行态 / wqss 无静态属性）                 ║
║    5. load_auto 自动分派三种格式                                     ║
║                                                                      ║
║  用法:  cd 项目根目录 && python tests/test_dual_format.py            ║
╚══════════════════════════════════════════════════════════════════════╝
"""

from __future__ import annotations

import json
import os
import sys
import shutil

# ---- Windows 控制台 UTF-8 编码适配 ----
if sys.platform == "win32" and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from engine.core_types import Team, Phase
from engine.game import WargameEngine
from engine.scenario_io import ScenarioIO, FileType

SCENARIOS_DIR = os.path.join(_PROJECT_ROOT, "scenarios")
SAVES_DIR = os.path.join(_PROJECT_ROOT, "saves")
TEMPLATE_PATH = os.path.join(SCENARIOS_DIR, "平原遭遇战.wqs")
SAVEGAME_PATH = os.path.join(SAVES_DIR, "_verify_turn2.wqss")
LEGACY_PATH = os.path.join(SCENARIOS_DIR, "battle_snapshot.wqs")


# ============================================================================
# 测试结果收集
# ============================================================================

class _Reporter:
    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0
        self.failures: list = []

    def check(self, name: str, condition: bool, detail: str = "") -> None:
        if condition:
            print(f"  ✓ {name}")
            self.passed += 1
        else:
            print(f"  ✗ {name}  {detail}")
            self.failed += 1
            self.failures.append(f"{name}: {detail}")

    def summary(self) -> bool:
        total = self.passed + self.failed
        print("\n" + "=" * 60)
        print(f"  验证汇总: {self.passed}/{total} 通过, {self.failed} 失败")
        if self.failures:
            print("  失败项:")
            for f in self.failures:
                print(f"    - {f}")
        print("=" * 60)
        return self.failed == 0


R = _Reporter()


# ============================================================================
# 测试 1: 初设模板加载 → 开局态校验
# ============================================================================

def test_load_template() -> WargameEngine:
    print("\n【测试 1】初设模板加载 → 开局态校验")
    print("-" * 60)
    engine = WargameEngine()
    engine.load_scenario_template(TEMPLATE_PATH)

    # 地形 5 种
    R.check("地形种类=5", len(engine.terrain_registry.all_ids()) == 5,
            f"实际={len(engine.terrain_registry.all_ids())}")
    # 地图 46 格
    R.check("地图格数=46", len(engine.hex_map.all_hexes()) == 46,
            f"实际={len(engine.hex_map.all_hexes())}")
    # 单位 5 个
    R.check("单位数=5", len(engine.units) == 5,
            f"实际={len(engine.units)}")
    # 胜利条件 2 条
    R.check("胜利条件=2", len(engine.victory_conditions) == 2,
            f"实际={len(engine.victory_conditions)}")
    # 开局态: 回合1 / RED / MOVE
    R.check("开局回合=1", engine.game_state.turn_number == 1,
            f"实际={engine.game_state.turn_number}")
    R.check("开局阵营=RED", engine.game_state.current_team == Team.RED)
    R.check("开局阶段=MOVE", engine.game_state.current_phase == Phase.MOVE)
    # 开局态: 每个单位 movement_remaining 应等于 movement（满移动）
    for u in engine.units:
        R.check(
            f"{u.unit_id} 开局满移动 (余={u.movement_remaining} 应={float(u.movement)})",
            abs(u.movement_remaining - float(u.movement)) < 1e-9,
        )
    # 单位静态属性校验
    red_a = engine.get_unit("red_a")
    R.check("red_a 静态属性", (
        red_a.name == "突击队A" and red_a.team == Team.RED
        and red_a.steps == 1 and red_a.attack == 1
        and red_a.defense == 3 and red_a.movement == 3
        and red_a.q == 0 and red_a.r == 2
    ), f"实际={red_a}")
    return engine


# ============================================================================
# 测试 2: 存档往返一致性（推进 → 存 → 清空 → 重载 → 逐项比对）
# ============================================================================

def test_roundtrip_savegame(engine: WargameEngine) -> None:
    print("\n【测试 2】存档往返一致性 (推进→存→清空→重载)")
    print("-" * 60)

    # 推进一个动作：红方 red_a 从 (0,4) 移动到 (1,3)
    # （全平原，cost=1，剩余移动力充足）
    ok, msg = engine.move_unit("red_a", 1, 3)
    R.check("red_a 移动 (0,4)→(1,3) 成功", ok, msg)
    if not ok:
        return

    # 记录存档前的关键状态
    snap_turn = engine.game_state.turn_number
    snap_team = engine.game_state.current_team
    snap_phase = engine.game_state.current_phase
    snap_units = {
        u.unit_id: (u.q, u.r, u.steps, round(u.movement_remaining, 4),
                    dict(u.tags))
        for u in engine.units
    }

    # 存为 .wqss（分层引用初设）—— 显式传入 scenario_id 强校验
    engine.save_savegame(
        file_path=SAVEGAME_PATH,
        scenario_id="PLAINS-AMBUSH-001",
        scenario_ref="平原遭遇战.wqs",
        save_name="验证用_第1回合红方移动后",
    )
    R.check("存档写入成功", os.path.isfile(SAVEGAME_PATH))

    # 清空引擎
    engine.clear()
    R.check("清空后单位=0", len(engine.units) == 0)
    R.check("清空后地图=None", engine.hex_map is None)

    # 从存档重载（load_game_from_save 自动合并初设）
    engine.load_game_from_save(SAVEGAME_PATH, scenario_dir=SCENARIOS_DIR)

    # 逐项比对动态状态
    R.check("重载后回合数一致",
            engine.game_state.turn_number == snap_turn,
            f"期望={snap_turn} 实际={engine.game_state.turn_number}")
    R.check("重载后阵营一致",
            engine.game_state.current_team == snap_team)
    R.check("重载后阶段一致",
            engine.game_state.current_phase == snap_phase)

    # 静态数据应从初设恢复
    R.check("重载后地形=5 (来自初设)",
            len(engine.terrain_registry.all_ids()) == 5)
    R.check("重载后地图=46格 (来自初设)",
            len(engine.hex_map.all_hexes()) == 46)
    R.check("重载后胜利条件=2 (来自初设)",
            len(engine.victory_conditions) == 2)

    # 单位动态态比对
    for uid, (q, r, steps, mrem, tags) in snap_units.items():
        u = engine.get_unit(uid)
        if u is None:
            R.check(f"重载含单位 {uid}", False, "单位缺失")
            continue
        R.check(f"{uid} 坐标一致", (u.q, u.r) == (q, r),
                f"期望=({q},{r}) 实际=({u.q},{u.r})")
        R.check(f"{uid} 兵力一致", u.steps == steps,
                f"期望={steps} 实际={u.steps}")
        R.check(f"{uid} 剩余移动力一致",
                round(u.movement_remaining, 4) == mrem,
                f"期望={mrem} 实际={round(u.movement_remaining,4)}")

    # 关键: red_a 应在 (1,3) 而非初设的 (0,4) —— 证明存档覆盖了初设
    red_a = engine.get_unit("red_a")
    R.check("red_a 位置=存档态(1,3) 而非初设态(0,4)",
            (red_a.q, red_a.r) == (1, 3),
            f"实际=({red_a.q},{red_a.r})")


# ============================================================================
# 测试 3: 旧版混合格式兼容 (battle_snapshot.wqs)
# ============================================================================

def test_legacy_compat() -> None:
    print("\n【测试 3】旧版混合格式兼容 (battle_snapshot.wqs)")
    print("-" * 60)
    if not os.path.isfile(LEGACY_PATH):
        R.check("旧格式文件存在", False, f"找不到 {LEGACY_PATH}")
        return

    engine = WargameEngine()
    try:
        # load_auto 应识别为 legacy 并加载
        engine.load_scenario(LEGACY_PATH)
        R.check("旧格式加载成功", True)
        R.check("旧格式地形=4", len(engine.terrain_registry.all_ids()) == 4)
        R.check("旧格式含运行态 movement_remaining",
                any(u.movement_remaining != float(u.movement) for u in engine.units),
                "旧格式应含运行态移动力（与初设不同）")
    except Exception as e:
        R.check("旧格式加载成功", False, str(e))


# ============================================================================
# 测试 3.5: 身份代码强校验 (scenario_id mismatch rejection)
# ============================================================================

def test_identity_mismatch() -> None:
    print("\n【测试 3.5】身份代码强校验 (scenario_id mismatch)")
    print("-" * 60)
    # 构造一个伪造的"目标初设"，scenario_id 与现有 wqs 不同
    import shutil
    fake_path = os.path.join(SCENARIOS_DIR, "_fake_other_scenario.wqs")
    shutil.copy2(TEMPLATE_PATH, fake_path)
    try:
        with open(fake_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        raw["meta"]["scenario_id"] = "CITY-ASSAULT-999"  # 改一个不同的 ID
        raw["meta"]["scenario_name"] = "伪造的城市攻坚战"
        with open(fake_path, "w", encoding="utf-8") as f:
            json.dump(raw, f, ensure_ascii=False, indent=2)

        # 强行把存档的 scenario_ref 指向伪造初设
        import shutil as _sh
        test_save = os.path.join(SAVES_DIR, "_verify_id_mismatch.wqss")
        _sh.copy2(SAVEGAME_PATH, test_save)
        with open(test_save, "r", encoding="utf-8") as f:
            raw_s = json.load(f)
        raw_s["meta"]["scenario_id"] = "PLAINS-AMBUSH-001"  # 存档 ID = 原初设 ID
        raw_s["meta"]["scenario_ref"] = "_fake_other_scenario.wqs"  # 但指向伪造初设
        with open(test_save, "w", encoding="utf-8") as f:
            json.dump(raw_s, f, ensure_ascii=False, indent=2)

        # 加载时必须抛 ValueError
        engine = WargameEngine()
        try:
            engine.load_game_from_save(test_save, scenario_dir=SCENARIOS_DIR)
            R.check("身份不一致应被拒", False, "未抛异常（错误！应该拒绝）")
        except ValueError as ve:
            msg = str(ve)
            R.check("身份不一致应被拒", True)
            R.check("错误信息含 scenario_id", "scenario_id" in msg, msg)
            R.check("错误信息含两个 ID", "PLAINS-AMBUSH-001" in msg and "CITY-ASSAULT-999" in msg, msg)
    finally:
        for p in (fake_path, test_save):
            if os.path.isfile(p):
                os.remove(p)

    # 正例：相同 ID 应正常加载
    print("  [正例] 同 ID 加载……")
    eng2 = WargameEngine()
    eng2.load_scenario_template(TEMPLATE_PATH)
    try:
        eng2.load_game_from_save(SAVEGAME_PATH, scenario_dir=SCENARIOS_DIR)
        R.check("同 ID 加载成功", True)
    except Exception as e:
        R.check("同 ID 加载成功", False, str(e))


# ============================================================================
# 测试 4: 格式分离校验 (wqs 无运行态 / wqss 无静态属性)
# ============================================================================

def test_format_separation() -> None:
    print("\n【测试 4】格式分离校验 (wqs/wqss 字段隔离)")
    print("-" * 60)

    with open(TEMPLATE_PATH, "r", encoding="utf-8") as f:
        wqs = json.load(f)
    with open(SAVEGAME_PATH, "r", encoding="utf-8") as f:
        wqss = json.load(f)

    # wqs 初设: file_type 标识
    R.check("wqs file_type=wqs_scenario",
            wqs["meta"].get("file_type") == FileType.SCENARIO)
    # wqs 初设: 单位模板不含 movement_remaining
    for u in wqs["initial_units"]:
        has_mrem = "movement_remaining" in u
        R.check(f"wqs 单位 {u['unit_id']} 不含 movement_remaining",
                not has_mrem, "初设模板不应含运行态字段")
        break  # 只校验第一个代表即可

    # wqss 存档: file_type 标识
    R.check("wqss file_type=wqss_savegame",
            wqss["meta"].get("file_type") == FileType.SAVEGAME)
    # wqss 存档: 含 scenario_ref 引用
    R.check("wqss 含 scenario_ref",
            bool(wqss["meta"].get("scenario_ref")),
            f"实际={wqss['meta'].get('scenario_ref')}")
    # wqss 存档: 单位不含静态属性 name/attack/defense/movement
    static_fields = {"name", "attack", "defense", "movement"}
    for u in wqss["units"]:
        leaked = static_fields & set(u.keys())
        R.check(f"wqss 单位 {u['unit_id']} 不含静态属性",
                not leaked, f"泄漏字段={leaked}")
        break
    # wqss 存档: 单位含运行态字段
    for u in wqss["units"]:
        R.check(f"wqss 单位 {u['unit_id']} 含 movement_remaining",
                "movement_remaining" in u)
        break


# ============================================================================
# 测试 5: load_auto 自动分派三种格式
# ============================================================================

def test_auto_dispatch() -> None:
    print("\n【测试 5】load_auto 自动分派 (wqs/wqss/legacy)")
    print("-" * 60)
    engine = WargameEngine()

    # wqs → 开局态
    try:
        engine.load_scenario(TEMPLATE_PATH)
        R.check("load_auto 识别 .wqs 为初设",
                engine.game_state.turn_number == 1
                and engine.game_state.current_phase == Phase.MOVE)
    except Exception as e:
        R.check("load_auto 识别 .wqs 为初设", False, str(e))

    # wqss → 合并初设后恢复
    try:
        engine.clear()
        engine.load_scenario(SAVEGAME_PATH, scenario_dir=SCENARIOS_DIR)
        R.check("load_auto 识别 .wqss 为存档",
                engine.get_unit("red_a") is not None)
    except Exception as e:
        R.check("load_auto 识别 .wqss 为存档", False, str(e))

    # legacy → 旧格式
    if os.path.isfile(LEGACY_PATH):
        try:
            engine.clear()
            engine.load_scenario(LEGACY_PATH)
            R.check("load_auto 识别 legacy 为旧格式",
                    len(engine.units) > 0)
        except Exception as e:
            R.check("load_auto 识别 legacy 为旧格式", False, str(e))


# ============================================================================
# 主入口
# ============================================================================

def main() -> None:
    print("=" * 60)
    print("  双文件分层架构一致性验证")
    print("  .wqs 初设模板 / .wqss 存档文件")
    print("=" * 60)

    if not os.path.isfile(TEMPLATE_PATH):
        print(f"\n  ✗ 初设模板不存在: {TEMPLATE_PATH}")
        print("  请先运行: python scripts/build_demo_scenarios.py")
        sys.exit(1)

    eng = test_load_template()
    test_roundtrip_savegame(eng)
    test_legacy_compat()
    test_identity_mismatch()
    test_format_separation()
    test_auto_dispatch()

    # 清理临时验证存档
    if os.path.isfile(SAVEGAME_PATH):
        os.remove(SAVEGAME_PATH)
        print(f"\n  [清理] 已删除临时验证存档: {os.path.basename(SAVEGAME_PATH)}")

    ok = R.summary()
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
