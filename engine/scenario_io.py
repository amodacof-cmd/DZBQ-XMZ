# -*- coding: utf-8 -*-
"""
╔══════════════════════════════════════════════════════════════════════╗
║               剧本文件 IO 模块 (Scenario IO Module)                  ║
║                                                                      ║
║  ★ 双文件分层架构 (Dual-File Layered Architecture)                   ║
║    ● .wqs  —— 初设模板 (Scenario Template)：静态剧本定义             ║
║       包含地形注册表 / 地图 / 初始单位模板 / CRT / 胜利条件          ║
║       编辑器的主要编辑对象，不含任何运行时状态                       ║
║    ● .wqss —— 存档文件 (Savegame)：运行时快照                        ║
║       只存动态状态（单位当前坐标/兵力/剩余移动力、回合阶段）         ║
║       通过 meta.scenario_ref 分层引用来源 .wqs 初设                  ║
║                                                                      ║
║  核心入口：                                                           ║
║    ● save_scenario_template / load_scenario_template  —— .wqs 初设   ║
║    ● save_savegame / load_savegame                    —— .wqss 存档  ║
║    ● load_game_from_save                              —— 组合加载   ║
║    ● load_auto                                        —— 自动分派   ║
║    ● load_legacy_snapshot                             —— 旧格式兼容 ║
║                                                                      ║
║  跨文件导入关系（无循环依赖，单向 DAG）：                             ║
║    core_types.py  ← (叶子节点，不导入任何项目内部模块)               ║
║    combat_core.py ← 导入 core_types                                  ║
║    scenario_io.py ← 导入 core_types + combat_core                   ║
║    main_flow.py   ← 导入以上全部（顶层入口）                          ║
╚══════════════════════════════════════════════════════════════════════╝
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from typing import Dict, List, Tuple, Any, Optional

# ---- Windows 控制台 UTF-8 编码适配（避免 GBK 编码报错） ----
if sys.platform == "win32" and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

# 底层基础类型（无外部依赖）
from engine.core_types import TerrainRegistry, HexMap, Unit, Orientation, _parse_hex_key
# 战斗核心模块（仅依赖 core_types）
from engine.combat import GameState, VictoryCondition, CRTData


# ============================================================================
# 第一章：文件类型常量与版本标识 (File Type Constants)
# ============================================================================

class FileType:
    """文件类型标识符，写入 meta.file_type 字段用于自动分派。"""
    SCENARIO = "wqs_scenario"    # 初设模板 (.wqs)
    SAVEGAME = "wqss_savegame"   # 存档文件 (.wqss)
    # 无 file_type 字段 → 视为旧版混合格式 (legacy)，走 load_legacy_snapshot


# ============================================================================
# 第二章：CRT 序列化工具 (CRT Serialization Helpers)
# ============================================================================

def crt_to_dict(crt: CRTData) -> Dict[str, Dict[str, List[int]]]:
    """将 CRT 数据转为 JSON 兼容格式（将骰子点数键由 int 转为 string，元组转列表）。"""
    return {
        col: {str(die): list(losses) for die, losses in rolls.items()}
        for col, rolls in crt.items()
    }


def crt_from_dict(data: Dict[str, Dict[str, List[int]]]) -> CRTData:
    """从 JSON 字典恢复 CRT 数据，还原 int 类型的骰子点数键和 tuple 类型的损失。"""
    return {
        col: {int(die): tuple(losses) for die, losses in rolls.items()}
        for col, rolls in data.items()
    }


def _validate_and_parse_map_data(
    map_raw: Dict[str, Any]
) -> Dict[Tuple[int, int], int]:
    """
    地图数据安全校验与转换 —— 确保 JSON 字符串键 "q,r" 全部转为整数元组 (q, r)。

    这是防呆设计的「硬保险丝」：
    - JSON 规范要求键必须是字符串，因此 HexMap.to_dict() 输出 "q,r" 格式
    - 本函数对加载后的每个键调用 _parse_hex_key 做严格验证
    - 如果有任何键格式异常，立即抛出带详细信息的 ValueError

    Args:
        map_raw: JSON 反序列化后的原始地图字典，键为 "q,r" 字符串

    Returns:
        {(q, r): terrain_id} 格式的整数元组键字典
    """
    if not isinstance(map_raw, dict):
        raise TypeError(
            f"[ScenarioIO] map_data 必须为 dict 类型，实际收到: {type(map_raw).__name__}"
        )
    parsed: Dict[Tuple[int, int], int] = {}
    for key_str, terrain_id in map_raw.items():
        coord = _parse_hex_key(key_str)
        if not isinstance(terrain_id, (int, float)):
            raise TypeError(
                f"[ScenarioIO] 地图格 ({coord[0]},{coord[1]}) 的地形 ID 必须为数字，"
                f"实际收到: {type(terrain_id).__name__} = {terrain_id}"
            )
        parsed[coord] = int(terrain_id)
    print(f"  [ScenarioIO] 地图数据校验通过: {len(parsed)} 个格子已解析为整数坐标元组")
    return parsed


# ============================================================================
# 第三章：单位序列化辅助 —— 模板态 vs 运行态分离
# (Unit Serialization: Template State vs Runtime State)
# ============================================================================

def unit_to_template_dict(unit: Unit) -> Dict[str, Any]:
    """
    将单位导出为【初设模板】格式 —— 仅含静态定义属性。

    初设模板不含运行时状态（movement_remaining），加载时由 movement 自动派生。
    这是编辑器的主要编辑对象，修改这里会影响所有派生存档的初始态。

    包含字段:
        unit_id, name, team, q(初始坐标), r(初始坐标),
        steps(初始兵力), attack, defense, movement, initial_tags
    """
    import json as _json
    return {
        "unit_id": unit.unit_id,
        "name": unit.name,
        "team": unit.team.value,
        "q": unit.q,
        "r": unit.r,
        "steps": unit.steps,
        "attack": unit.attack,
        "defense": unit.defense,
        "movement": unit.movement,
        # 初设标签 —— 单位的固有属性标签（如兵种类型、装甲标记）
        "initial_tags": _json.dumps(unit.tags, ensure_ascii=False)
                        if unit.tags else "{}",
    }


def unit_from_template_dict(data: Dict[str, Any]) -> Unit:
    """从初设模板重建单位 —— movement_remaining 自动派生为 movement。"""
    import json as _json
    unit = Unit(
        unit_id=data["unit_id"],
        name=data["name"],
        team=Team(data["team"]),
        q=data["q"],
        r=data["r"],
        steps=data["steps"],
        attack=data["attack"],
        defense=data["defense"],
        movement=data["movement"],
    )
    # 初设模板的 movement_remaining = 基础移动力（回合开始态）
    unit.movement_remaining = float(unit.movement)
    # 恢复初始标签
    tags_raw = data.get("initial_tags", "{}")
    try:
        unit.tags = _json.loads(tags_raw) if isinstance(tags_raw, str) else (tags_raw or {})
    except (_json.JSONDecodeError, TypeError):
        unit.tags = {}
    return unit


def unit_to_runtime_dict(unit: Unit) -> Dict[str, Any]:
    """
    将单位导出为【存档运行态】格式 —— 仅含运行时状态，不含静态属性。

    存档通过 unit_id 关联初设模板，运行态只记录"相对于初始态的变化"：
        当前坐标、当前兵力、剩余移动力、运行时标签/修正器。

    静态属性（name/team/attack/defense/movement）从初设模板获取，不在存档重复。
    """
    import json as _json
    return {
        "unit_id": unit.unit_id,
        "q": unit.q,
        "r": unit.r,
        "steps": unit.steps,
        "movement_remaining": unit.movement_remaining,
        # 运行时标签 —— 战斗中可能动态变化（如 supply_linked 被切断）
        "tags": _json.dumps(unit.tags, ensure_ascii=False)
                if unit.tags else "{}",
        # 修正器仅保存描述标签（callable 无法跨进程复原）
        "modifiers": [
            {"label": lbl, "value": val if isinstance(val, (int, float))
             else f"<callable:{val.__name__}>"}
            for lbl, val in unit.modifiers
        ],
    }


def apply_runtime_to_unit(unit: Unit, runtime: Dict[str, Any]) -> Unit:
    """
    将存档运行态覆盖到已从初设模板重建的单位上。

    用法: 先 unit_from_template_dict 拿到初始态单位，再用此函数覆盖动态字段。

    覆盖字段: q, r, steps, movement_remaining, tags, modifiers(仅标签)
    保留字段: unit_id, name, team, attack, defense, movement（来自初设）
    """
    import json as _json
    unit.q = runtime["q"]
    unit.r = runtime["r"]
    unit.steps = runtime["steps"]
    unit.movement_remaining = runtime.get(
        "movement_remaining", float(unit.movement)
    )
    # 覆盖运行时标签
    tags_raw = runtime.get("tags", "{}")
    try:
        unit.tags = _json.loads(tags_raw) if isinstance(tags_raw, str) else (tags_raw or {})
    except (_json.JSONDecodeError, TypeError):
        unit.tags = {}
    # 恢复修正器标签（callable 型需脚本重新注册，此处仅占位）
    unit.modifiers = []
    for mod_entry in runtime.get("modifiers", []):
        if isinstance(mod_entry, dict):
            label = mod_entry.get("label", "unknown")
            unit.modifiers.append((label, 0.0))
    return unit


# 迟到导入 —— 避免 core_types 循环依赖（此处 Team 仅用于类型转换）
from engine.core_types import Team


# ============================================================================
# 第四章：ScenarioIO 主类 —— 双格式序列化管理器
# ============================================================================

class ScenarioIO:
    """
    .wqs / .wqss 文件的序列化与反序列化管理器。

    ★ 双文件分层架构:
        .wqs  (初设模板) ←── 编辑器主战场，静态定义
        .wqss (存档文件) ←── 运行时快照，分层引用 .wqs

    所有方法均为静态方法，无内部状态，可安全并发调用。
    """

    ENGINE_VERSION = "1.0.0"
    FORMAT_VERSION = "1.1"   # 双格式架构版本号

    # ========================================================================
    # 第一节：初设模板 .wqs (Scenario Template)
    # ========================================================================

    @staticmethod
    def save_scenario_template(
        file_path: str,
        terrain_registry: TerrainRegistry,
        hex_map: HexMap,
        units: List[Unit],
        crt: CRTData,
        game_state: GameState,
        victory_conditions: List[VictoryCondition],
        scenario_name: str = "未命名剧本",
        description: str = "",
        starting_team: Optional[str] = None,
        scenario_id: Optional[str] = None,
    ) -> None:
        """
        保存为【初设模板】.wqs 文件 —— 静态剧本定义。

        初设模板是编辑器的主要编辑对象，包含:
          ● meta          —— 剧本元信息 + 初始配置（朝向/起始阵营/堆叠上限/规则开关）
          ● terrain_registry / map_data / crt / victory_conditions —— 静态资产
          ● initial_units —— 单位静态属性模板（不含 movement_remaining）

        Args:
            starting_team: 起始阵营（"RED"/"BLUE"），默认取 game_state.current_team
            scenario_id: 初设稳定身份代码（如 "PLAINS-AMBUSH-001"），存档绑定用。
                         缺省时基于文件名生成，编辑剧本时建议显式指定。
                         命名规范: 大写英文 + 数字 + 短横线，不超过 40 字符。
        """
        if starting_team is None:
            starting_team = game_state.current_team.value
        # 缺省 scenario_id 时基于文件名（去后缀）生成一个稳定的
        if not scenario_id:
            scenario_id = _derive_scenario_id_from_filename(file_path)

        scenario = {
            "meta": {
                "file_type": FileType.SCENARIO,
                "format_version": ScenarioIO.FORMAT_VERSION,
                "engine_version": ScenarioIO.ENGINE_VERSION,
                "scenario_id": scenario_id,
                "scenario_name": scenario_name,
                "description": description,
                "initial_orientation": game_state.orientation.value,
                "starting_team": starting_team,
                "stacking_limit": game_state.stacking_limit,
                "game_rules": dict(game_state.game_rules),
            },
            "terrain_registry": terrain_registry.to_dict(),
            "map_data": hex_map.to_dict(),
            "initial_units": [unit_to_template_dict(u) for u in units],
            "crt": crt_to_dict(crt),
            "victory_conditions": [vc.to_dict() for vc in victory_conditions],
        }

        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(scenario, f, ensure_ascii=False, indent=2)

    @staticmethod
    def load_scenario_template(file_path: str) -> Dict[str, Any]:
        """
        加载【初设模板】.wqs —— 重建引擎至初始状态。

        重建后引擎处于"开局态":
          ● game_state.current_team = meta.starting_team
          ● game_state.current_phase = MOVE
          ● game_state.turn_number = 1
          ● 每个单位的 movement_remaining = 其 movement（满移动）

        Returns:
            包含所有重建子系统的字典:
              terrain_registry, hex_map, units, crt, game_state,
              victory_conditions, meta
        """
        print(f"\n  [ScenarioIO] 正在加载初设模板: {file_path}")
        with open(file_path, "r", encoding="utf-8") as f:
            scenario = json.load(f)

        meta = scenario.get("meta", {})
        _assert_file_type(meta, FileType.SCENARIO, file_path)
        scenario_id = meta.get("scenario_id")
        if scenario_id:
            print(f"  [ScenarioIO] ✓ 初设身份代码: {scenario_id}")

        # 步骤 1: 重建地形注册表
        terrain_registry = TerrainRegistry.from_dict(scenario["terrain_registry"])
        print(f"  [ScenarioIO] ✓ 地形注册表已重建: "
              f"{len(terrain_registry.all_ids())} 种地形")

        # 步骤 2: 重建地图
        hex_map = HexMap.from_dict(scenario["map_data"], terrain_registry)
        print(f"  [ScenarioIO] ✓ 地图已重建: {len(hex_map.all_hexes())} 个格子")

        # 步骤 3: 重建初始单位（模板态 → 初始态单位）
        units = [unit_from_template_dict(ud) for ud in scenario["initial_units"]]
        alive_count = sum(1 for u in units if u.is_alive)
        print(f"  [ScenarioIO] ✓ 初始单位已重建: {len(units)} 个单位 "
              f"({alive_count} 存活)")

        # 步骤 4: 重建 CRT
        crt = crt_from_dict(scenario["crt"])
        print(f"  [ScenarioIO] ✓ CRT 裁决表已重建: {len(crt)} 个档位")

        # 步骤 5: 重建 game_state（初始态）
        starting_team_val = meta.get("starting_team", "RED")
        game_state = GameState(starting_team=Team(starting_team_val))
        game_state.stacking_limit = meta.get("stacking_limit", 1)
        orient_val = meta.get("initial_orientation", Orientation.HORIZONTAL.value)
        game_state.orientation = Orientation(orient_val)
        game_state.game_rules = meta.get("game_rules", {
            "enable_zoc": True, "enable_weather": False, "fog_of_war": False,
        })
        print(f"  [ScenarioIO] ✓ 游戏状态已重建（初始态）: {game_state}")

        # 步骤 6: 重建胜利条件
        victory_conditions = [
            VictoryCondition.from_dict(vc)
            for vc in scenario.get("victory_conditions", [])
        ]
        print(f"  [ScenarioIO] ✓ 胜利条件已重建: {len(victory_conditions)} 条")

        _verify_hex_coord_integrity(hex_map)

        return {
            "terrain_registry": terrain_registry,
            "hex_map": hex_map,
            "units": units,
            "crt": crt,
            "game_state": game_state,
            "victory_conditions": victory_conditions,
            "meta": meta,
        }

    # ========================================================================
    # 第二节：存档文件 .wqss (Savegame — 分层引用)
    # ========================================================================

    @staticmethod
    def save_savegame(
        file_path: str,
        scenario_id: str,
        scenario_ref: str,
        units: List[Unit],
        game_state: GameState,
        save_name: str = "未命名存档",
        description: str = "",
    ) -> None:
        """
        保存为【存档文件】.wqss —— 仅存运行时动态状态，分层引用来源初设。

        存档不重复保存静态数据（地形/地图/CRT/胜利条件/单位静态属性），
        而是通过 meta.scenario_ref 指向来源 .wqs 初设模板，
        并以 meta.scenario_id 强校验初设身份（防止加载出错）。

        加载时需先加载初设，再用本存档的动态状态覆盖。

        Args:
            scenario_id: 来源初设的身份代码（来自初设 meta.scenario_id），
                         加载时与初设的 scenario_id 强校验。
            scenario_ref: 来源初设的文件名或路径（如 "平原遭遇战.wqs"），
                          加载时据此在 scenario_dir 中查找对应 .wqs
            save_name: 存档显示名（如 "第3回合 红方移动后"）
        """
        savegame = {
            "meta": {
                "file_type": FileType.SAVEGAME,
                "format_version": ScenarioIO.FORMAT_VERSION,
                "engine_version": ScenarioIO.ENGINE_VERSION,
                "scenario_id": scenario_id,
                "scenario_ref": scenario_ref,
                "save_name": save_name,
                "description": description,
                "saved_at": datetime.now().isoformat(timespec="seconds"),
            },
            "game_state": game_state.to_dict(),
            "units": [unit_to_runtime_dict(u) for u in units],
        }

        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(savegame, f, ensure_ascii=False, indent=2)

    @staticmethod
    def load_savegame(file_path: str) -> Dict[str, Any]:
        """
        加载【存档文件】.wqss —— 仅返回动态状态 + 来源初设引用。

        本方法不加载静态数据。要获取完整引擎状态，请使用
        load_game_from_save()，它会先加载初设再用本存档覆盖。

        Returns:
            {
              "meta": 存档元信息（含 scenario_ref）,
              "game_state": 运行时回合阶段状态,
              "units_runtime": 各单位的运行态字典列表,
            }
        """
        print(f"\n  [ScenarioIO] 正在加载存档: {file_path}")
        with open(file_path, "r", encoding="utf-8") as f:
            savegame = json.load(f)

        meta = savegame.get("meta", {})
        _assert_file_type(meta, FileType.SAVEGAME, file_path)

        game_state = GameState.from_dict(savegame["game_state"])
        print(f"  [ScenarioIO] ✓ 存档回合状态已读取: {game_state}")
        print(f"  [ScenarioIO] ✓ 来源初设引用: {meta.get('scenario_ref', '<未指定>')}")

        units_runtime = savegame["units"]
        print(f"  [ScenarioIO] ✓ 单位运行态已读取: {len(units_runtime)} 个")

        return {
            "meta": meta,
            "game_state": game_state,
            "units_runtime": units_runtime,
        }

    # ========================================================================
    # 第三节：组合加载 —— 存档 + 初设合并 (Savegame + Template Merge)
    # ========================================================================

    @staticmethod
    def load_game_from_save(
        savegame_path: str,
        scenario_dir: str = "scenarios",
        current_scenario_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        加载存档并合并初设 —— 恢复完整引擎状态。

        流程:
          1. 读取 .wqss 存档，获取 scenario_id 身份代码
          2. 在 scenario_dir 中查找对应 .wqs 初设模板
          3. ★ 校验初设 scenario_id == 存档 scenario_id，否则拒绝加载 ★
          4. 加载初设模板（静态数据 + 单位初始态）
          5. 用存档的动态状态覆盖：
             - game_state（回合/阵营/阶段/胜者）
             - 每个单位的 q/r/steps/movement_remaining/tags（按 unit_id 匹配）

        Args:
            savegame_path: .wqss 存档文件路径
            scenario_dir: 初设模板搜索目录（默认 "scenarios"）
            current_scenario_id: 当前已加载初设的身份代码（可选）。
                          若提供，则与存档 scenario_id 强校验；不一致立即拒绝。
                          若不提供，则仅做"存档指向存在初设"的基本校验。

        Raises:
            FileNotFoundError: scenario_ref 指向的初设文件不存在
            ValueError: scenario_id 不匹配（初设/存档身份不一致）
        """
        # 步骤 1: 读存档
        save_data = ScenarioIO.load_savegame(savegame_path)
        meta = save_data["meta"]
        save_scenario_id = meta.get("scenario_id", "")
        if not save_scenario_id:
            raise ValueError(
                f"[ScenarioIO] 存档 {savegame_path} 缺少 scenario_id 字段，"
                f"无法校验初设身份（旧格式存档不可读，请重新存档）"
            )
        scenario_ref = meta.get("scenario_ref")
        if not scenario_ref:
            raise ValueError(
                f"[ScenarioIO] 存档 {savegame_path} 缺少 scenario_ref 字段，"
                f"无法定位来源初设"
            )
        print(f"  [ScenarioIO] ✓ 存档绑定初设身份: {save_scenario_id} "
              f"(ref={scenario_ref})")

        # 步骤 2: 解析初设路径 —— 支持相对名/相对路径/绝对路径
        template_path = _resolve_scenario_path(scenario_ref, scenario_dir, savegame_path)
        if not os.path.isfile(template_path):
            raise FileNotFoundError(
                f"[ScenarioIO] 存档引用的初设模板不存在: {scenario_ref} "
                f"(在目录 {scenario_dir} 中查找为 {template_path})"
            )

        # 步骤 3: 加载初设模板（先浅读 meta 拿 scenario_id，校验后再正式加载）
        template = ScenarioIO.load_scenario_template(template_path)
        template_scenario_id = template["meta"].get("scenario_id", "")
        if not template_scenario_id:
            raise ValueError(
                f"[ScenarioIO] 初设模板 {template_path} 缺少 scenario_id 字段，"
                f"无法校验初设身份（请使用 v1.1+ 格式的初设）"
            )

        # ★ 身份校验 —— 存档 scenario_id 与初设 scenario_id 必须完全一致 ★
        if template_scenario_id != save_scenario_id:
            raise ValueError(
                f"[ScenarioIO] ✗ 存档身份代码与初设身份代码不一致！\n"
                f"  存档 scenario_id: {save_scenario_id}\n"
                f"  初设 scenario_id: {template_scenario_id}\n"
                f"  初设文件: {template_path}\n"
                f"  拒绝加载 —— 该存档属于其他剧本。"
            )

        # 若调用方提供了"当前已加载的初设 ID"，做第三重校验
        if current_scenario_id is not None \
                and current_scenario_id != save_scenario_id:
            raise ValueError(
                f"[ScenarioIO] ✗ 存档身份代码与当前已加载初设不一致！\n"
                f"  存档 scenario_id: {save_scenario_id}\n"
                f"  当前 scenario_id: {current_scenario_id}\n"
                f"  请先重新加载正确的初设再尝试读档。"
            )
        print(f"  [ScenarioIO] ✓ 身份校验通过 "
              f"(存档 ↔ 初设 scenario_id 一致: {save_scenario_id})")

        # 步骤 4: 用存档动态状态覆盖
        runtime_game_state = save_data["game_state"]
        units_runtime = save_data["units_runtime"]

        # 4a. 覆盖 game_state（存档的运行态优先于初设的初始态）
        template["game_state"] = runtime_game_state

        # 4b. 覆盖每个单位 —— 按 unit_id 匹配初设模板单位
        runtime_by_id = {u["unit_id"]: u for u in units_runtime}
        for unit in template["units"]:
            if unit.unit_id in runtime_by_id:
                apply_runtime_to_unit(unit, runtime_by_id[unit.unit_id])
            else:
                print(f"  [ScenarioIO] ⚠ 单位 {unit.unit_id} 在存档中无运行态记录，"
                      f"保留初设初始态")

        # 校验：存档里是否有初设没有的 unit_id
        template_ids = {u.unit_id for u in template["units"]}
        for uid in runtime_by_id:
            if uid not in template_ids:
                print(f"  [ScenarioIO] ⚠ 存档含未知单位 {uid}，初设模板中无定义，已忽略")

        print(f"  [ScenarioIO] ✓ 存档动态状态已合并至初设，引擎状态恢复完成\n")
        return template

    # ========================================================================
    # 第四节：自动分派 (Auto-Dispatch by file_type)
    # ========================================================================

    @staticmethod
    def load_auto(
        file_path: str,
        scenario_dir: str = "scenarios",
    ) -> Dict[str, Any]:
        """
        按 meta.file_type 自动分派到对应加载器。

        分派规则:
          ● file_type == "wqs_scenario"  → load_scenario_template
          ● file_type == "wqss_savegame" → load_game_from_save
          ● 无 file_type 字段            → load_legacy_snapshot（旧混合格式兼容）

        Returns:
            完整引擎状态字典（统一返回格式，调用方无需关心来源）
        """
        with open(file_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        meta = raw.get("meta", {})
        file_type = meta.get("file_type")

        if file_type == FileType.SAVEGAME:
            print(f"  [ScenarioIO] 检测到存档文件 (.wqss)，启用分层引用加载")
            return ScenarioIO.load_game_from_save(file_path, scenario_dir)
        elif file_type == FileType.SCENARIO:
            print(f"  [ScenarioIO] 检测到初设模板 (.wqs)")
            return ScenarioIO.load_scenario_template(file_path)
        else:
            print(f"  [ScenarioIO] 未识别 file_type，按旧版混合格式加载 (legacy)")
            return ScenarioIO.load_legacy_snapshot(file_path)

    # ========================================================================
    # 第五节：旧版混合格式兼容 (Legacy Mixed-Format Compatibility)
    # ========================================================================

    @staticmethod
    def save_legacy_snapshot(
        file_path: str,
        terrain_registry: TerrainRegistry,
        hex_map: HexMap,
        units: List[Unit],
        crt: CRTData,
        game_state: GameState,
        victory_conditions: List[VictoryCondition],
        scenario_name: str = "未命名剧本",
        description: str = "",
    ) -> None:
        """
        保存为旧版混合格式快照（静态+运行态混存）。

        ⚠ 仅用于向后兼容历史 .wqs 文件，新代码应使用
        save_scenario_template + save_savegame 双文件架构。
        """
        scenario = {
            "meta": {
                "file_type": "wqs_legacy",
                "format_version": ScenarioIO.FORMAT_VERSION,
                "engine_version": ScenarioIO.ENGINE_VERSION,
                "scenario_name": scenario_name,
                "description": description,
                "initial_orientation": game_state.orientation.value,
            },
            "terrain_registry": terrain_registry.to_dict(),
            "map_data": hex_map.to_dict(),
            # 旧格式直接用 Unit.to_dict（含 movement_remaining 运行态）
            "units": [u.to_dict() for u in units],
            "crt": crt_to_dict(crt),
            "game_state": game_state.to_dict(),
            "victory_conditions": [vc.to_dict() for vc in victory_conditions],
        }

        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(scenario, f, ensure_ascii=False, indent=2)

    @staticmethod
    def load_legacy_snapshot(file_path: str) -> Dict[str, Any]:
        """
        加载旧版混合格式 .wqs（静态+运行态混存）。

        兼容历史 battle_snapshot.wqs 等无 file_type 字段的旧文件。
        本方法保留原有 load_scenario 的完整行为，确保旧存档可正常读取。

        Returns:
            包含所有重建子系统的字典:
              terrain_registry, hex_map, units, crt, game_state,
              victory_conditions, meta
        """
        print(f"\n  [ScenarioIO] 正在以旧版格式加载: {file_path}")
        with open(file_path, "r", encoding="utf-8") as f:
            scenario = json.load(f)

        # 步骤 1: 重建地形注册表
        terrain_registry = TerrainRegistry.from_dict(scenario["terrain_registry"])
        print(f"  [ScenarioIO] ✓ 地形注册表已重建: "
              f"{len(terrain_registry.all_ids())} 种地形")

        # 步骤 2: 重建地图
        hex_map = HexMap.from_dict(scenario["map_data"], terrain_registry)
        print(f"  [ScenarioIO] ✓ 地图已重建: {len(hex_map.all_hexes())} 个格子")

        # 步骤 3: 重建单位列表（旧格式用 Unit.from_dict，含 movement_remaining）
        units = [Unit.from_dict(ud) for ud in scenario["units"]]
        alive_count = sum(1 for u in units if u.is_alive)
        print(f"  [ScenarioIO] ✓ 单位列表已重建: {len(units)} 个单位 "
              f"({alive_count} 存活)")

        # 步骤 4: 重建 CRT
        crt = crt_from_dict(scenario["crt"])
        print(f"  [ScenarioIO] ✓ CRT 裁决表已重建: {len(crt)} 个档位")

        # 步骤 5: 重建游戏流程状态
        game_state = GameState.from_dict(scenario["game_state"])
        meta = scenario.get("meta", {})
        orient_val = meta.get("initial_orientation", Orientation.HORIZONTAL.value)
        game_state.orientation = Orientation(orient_val)
        print(f"  [ScenarioIO] ✓ 游戏状态已重建: {game_state}")

        # 步骤 6: 重建胜利条件
        victory_conditions = [
            VictoryCondition.from_dict(vc)
            for vc in scenario.get("victory_conditions", [])
        ]
        print(f"  [ScenarioIO] ✓ 胜利条件已重建: {len(victory_conditions)} 条")

        _verify_hex_coord_integrity(hex_map)

        return {
            "terrain_registry": terrain_registry,
            "hex_map": hex_map,
            "units": units,
            "crt": crt,
            "game_state": game_state,
            "victory_conditions": victory_conditions,
            "meta": meta,
        }

    # ========================================================================
    # 第六节：向后兼容 —— 旧方法名别名 (Backward-Compatible Aliases)
    # ========================================================================
    # 历史代码调用 save_scenario / load_scenario，此处保留别名避免破坏调用方。
    # 默认行为: save 产出 legacy 快照; load 自动按 file_type 分派。
    # 新代码请显式使用 save_scenario_template / save_savegame。

    save_scenario = save_legacy_snapshot
    """[已废弃别名] 保存为旧版混合快照。新代码请用 save_scenario_template。"""

    @staticmethod
    def load_scenario(file_path: str) -> Dict[str, Any]:
        """[兼容别名] 等同于 load_auto，按 file_type 自动分派。"""
        return ScenarioIO.load_auto(file_path)


# ============================================================================
# 第五章：内部辅助函数 (Internal Helpers)
# ============================================================================

def _assert_file_type(
    meta: Dict[str, Any], expected: str, file_path: str
) -> None:
    """校验文件的 file_type 与期望一致，不一致则抛出带路径的 ValueError。"""
    actual = meta.get("file_type")
    if actual != expected:
        raise ValueError(
            f"[ScenarioIO] 文件类型不匹配: {file_path}\n"
            f"  期望 file_type={expected}, 实际={actual}\n"
            f"  请检查是否用错了加载方法（初设 vs 存档）。"
        )


def _verify_hex_coord_integrity(hex_map: HexMap) -> None:
    """地图坐标完整性校验 —— 所有格子键必须为整数元组 (q, r)。"""
    for hex_coord in hex_map.all_hexes():
        if not isinstance(hex_coord, tuple) or len(hex_coord) != 2:
            raise TypeError(
                f"[ScenarioIO] 严重错误 —— 地图中存在非元组坐标: "
                f"{type(hex_coord).__name__} = {hex_coord}"
            )
        q_val, r_val = hex_coord
        if not isinstance(q_val, int) or not isinstance(r_val, int):
            raise TypeError(
                f"[ScenarioIO] 严重错误 —— 坐标 ({q_val},{r_val}) "
                f"中的分量不是整数类型"
            )
    print(f"  [ScenarioIO] ✓ 坐标类型完整性校验通过 —— "
          f"所有格子键均为整数元组 (q,r)\n")


def _resolve_scenario_path(
    scenario_ref: str,
    scenario_dir: str,
    savegame_path: str,
) -> str:
    """
    解析存档 scenario_ref 指向的初设模板路径。

    解析优先级:
      1. 若 scenario_ref 是绝对路径且存在 → 直接用
      2. 否则在 scenario_dir 中按以下顺序查找:
         a. scenario_dir/scenario_ref
         b. scenario_dir/scenario_ref.wqs (仅当 ref 不含扩展名时)
      3. 相对于存档文件所在目录查找 scenario_ref

    Args:
        scenario_ref: 存档里记录的初设引用（文件名或路径）
        scenario_dir: 初设搜索目录
        savegame_path: 存档文件路径（用于相对解析兜底）
    """
    # 1. 绝对路径直接用
    if os.path.isabs(scenario_ref) and os.path.isfile(scenario_ref):
        return scenario_ref

    # 2. 在 scenario_dir 中查找
    candidates = [
        os.path.join(scenario_dir, scenario_ref),
    ]
    # 若 ref 不含 .wqs 扩展名，补一个
    if not scenario_ref.lower().endswith(".wqs"):
        candidates.append(os.path.join(scenario_dir, scenario_ref + ".wqs"))
    # 3. 相对于存档目录兜底
    save_dir = os.path.dirname(os.path.abspath(savegame_path))
    candidates.append(os.path.join(save_dir, scenario_ref))
    if not scenario_ref.lower().endswith(".wqs"):
        candidates.append(os.path.join(save_dir, scenario_ref + ".wqs"))

    for cand in candidates:
        if os.path.isfile(cand):
            return os.path.abspath(cand)

    # 都找不到，返回第一个候选作为错误提示
    return candidates[0]


# 初设 ID 命名规范: 大写英文 / 数字 / 短横线，长度 1-40
_SCENARIO_ID_PATTERN = __import__("re").compile(r"^[A-Z0-9][A-Z0-9\-]{0,39}$")


def _derive_scenario_id_from_filename(file_path: str) -> str:
    """
    基于文件路径推导一个稳定 scenario_id（缺省时使用）。

    规则: 去掉目录、去掉 .wqs 扩展名，只保留 [A-Z0-9\\-]，
    转大写，长度截断到 40 字符。中文文件名降级为 UNNAMED。
    """
    import re
    stem = os.path.splitext(os.path.basename(file_path))[0]
    cleaned = re.sub(r"[^A-Za-z0-9\-]", "-", stem).upper()
    cleaned = re.sub(r"-+", "-", cleaned).strip("-")
    if not cleaned:
        cleaned = "UNNAMED"
    return cleaned[:40]
