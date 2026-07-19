# -*- coding: utf-8 -*-
"""
╔══════════════════════════════════════════════════════════════════════╗
║               战斗与流控核心 (Combat Core Module)                    ║
║                                                                      ║
║  本模块包含战斗判定、寻路算法、胜利条件和回合流转状态机等逻辑：        ║
║    ● CRT (Combat Results Table) 战斗裁决数据与匹配                   ║
║    ● VictoryCondition —— 胜负判定条件                              ║
║    ● GameState —— 回合与阶段状态机                                   ║
║    ● Pathfinder —— 基于 Dijkstra 算法的六角格寻路器                   ║
║    ● CombatResult —— 战斗结算结果容器                                ║
║    ● Adjudicator —— 移动与战斗逻辑裁决器                             ║
║                                                                      ║
║  跨文件导入关系（单向 DAG，无循环依赖）：                             ║
║    core_types.py  ← 零项目内依赖                                    ║
║    combat_core.py ← 仅供入 core_types                               ║
║    scenario_io.py ← 导入 core_types + combat_core                  ║
║    main_flow.py   ← 导入以上全部（顶层门面）                          ║
╚══════════════════════════════════════════════════════════════════════╝
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field
from typing import Dict, List, Tuple, Optional, Any, Set
# 单向依赖：combat_core 仅导入核心类型层（无反向引用）
from engine.core_types import (
    Team, Phase, Orientation, TerrainType, TerrainRegistry, HexMap, Unit,
    hex_neighbors, hex_distance
)

# ============================================================================
# 第一章：战斗裁决表 CRT (Combat Results Table)
# ============================================================================

# CRT 数据格式: {ratio_label: {die_roll: (attacker_loss, defender_loss)}}
# ratio_label 为标准档位字符串，如 "1:4", "3:1" 等
CRTData = Dict[str, Dict[int, Tuple[int, int]]]

# 标准 CRT 档位（从极劣到极优排列）
CRT_COLUMNS: List[str] = [
    "1:4", "1:3", "1:2", "1:1", "2:1", "3:1", "4:1", "5:1"
]

# 每个档位对应的数值比率（攻击力 / 防御力），用于比率匹配
CRT_COLUMN_RATIOS: List[float] = [
    1/4, 1/3, 1/2, 1/1, 2/1, 3/1, 4/1, 5/1
]


def create_default_crt() -> CRTData:
    """
    创建默认的 CRT 战损裁决表。
    """
    return {
        "1:4": {1:(3,0), 2:(3,0), 3:(2,0), 4:(2,0), 5:(1,1), 6:(1,1)},
        "1:3": {1:(3,0), 2:(2,0), 3:(2,0), 4:(1,1), 5:(1,1), 6:(0,1)},
        "1:2": {1:(2,0), 2:(2,0), 3:(1,1), 4:(1,1), 5:(0,1), 6:(0,1)},
        "1:1": {1:(2,0), 2:(1,1), 3:(1,1), 4:(0,1), 5:(0,1), 6:(0,2)},
        "2:1": {1:(1,1), 2:(1,1), 3:(0,1), 4:(0,1), 5:(0,2), 6:(0,2)},
        "3:1": {1:(1,1), 2:(0,1), 3:(0,2), 4:(0,2), 5:(0,2), 6:(0,3)},
        "4:1": {1:(0,2), 2:(0,2), 3:(0,2), 4:(0,3), 5:(0,3), 6:(0,3)},
        "5:1": {1:(0,2), 2:(0,3), 3:(0,3), 4:(0,3), 5:(0,4), 6:(0,4)},
    }


def snap_ratio_to_crt_column(attack_total: float,
                              defense_total: float) -> str:
    """
    将实际攻防比"向下取整"收拢到标准 CRT 档位。
    """
    if defense_total <= 0:
        # 防御力为零，视为最高档
        return CRT_COLUMNS[-1]

    ratio = attack_total / defense_total

    # 从高到低扫描，找到第一个 ≤ ratio 的档位
    best_idx = 0  # 默认最低档
    for i, col_ratio in enumerate(CRT_COLUMN_RATIOS):
        if col_ratio <= ratio:
            best_idx = i
    return CRT_COLUMNS[best_idx]


# ============================================================================
# 第二章：胜利条件系统 (Victory Conditions)
# ============================================================================

@dataclass
class VictoryCondition:
    """
    胜利条件数据容器。
    """
    condition_type: str
    beneficiary: Team
    target_hexes: List[Tuple[int, int]] = field(default_factory=list)
    description: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "condition_type": self.condition_type,
            "beneficiary": self.beneficiary.value,
            "target_hexes": [list(h) for h in self.target_hexes],
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "VictoryCondition":
        return cls(
            condition_type=data["condition_type"],
            beneficiary=Team(data["beneficiary"]),
            target_hexes=[tuple(h) for h in data.get("target_hexes", [])],
            description=data.get("description", ""),
        )


# ============================================================================
# 第三章：游戏流程控制器 (Game Flow Controller)
# ============================================================================

class GameState:
    """
    游戏全局状态 —— 跟踪回合数、当前阵营、当前阶段。

      ● stacking_limit: 每格最大堆叠单位数量（默认 1，每格仅允许一个单位）

    所有配置随 .wqs 文件完整持久化。
    """

    # 阶段流转的有序序列
    PHASE_ORDER: List[Phase] = [
        Phase.MOVE,
        Phase.ATTACK,
        Phase.COMBAT_RESOLUTION,
        Phase.CHECK_CONDITIONS,
        Phase.TURN_END,
    ]

    def __init__(self, starting_team: Team = Team.RED) -> None:
        self.turn_number: int = 1
        self.current_team: Team = starting_team
        self.current_phase: Phase = Phase.MOVE
        self._winner: Optional[Team] = None
        # 全局堆叠上限 —— 每格最多允许同时驻留的单位数量（默认 1）
        self.stacking_limit: int = 1
        # 地图朝向 —— 控制前端渲染像素映射，引擎拓扑不变
        # 预留:地图朝向(目前前端忽略,字段保留以备后续支持旋转地图)
        self.orientation: Orientation = Orientation.HORIZONTAL
        # 规则开关(目前仅存档兼容,3 个开关对应的功能模块尚未在引擎内启用)
        # 预留:规则开关(目前仅存档兼容,功能未接)——
        #   enable_zoc     → 区域控制(未来接)
        #   enable_weather → 天气系统(未来接)
        #   fog_of_war     → 战争迷雾(未来接)
        self.game_rules: Dict[str, bool] = {
            "enable_zoc": True,
            "enable_weather": False,
            "fog_of_war": False,
        }

    @property
    def winner(self) -> Optional[Team]:
        """如果游戏已分出胜负，返回获胜阵营；否则 None。"""
        return self._winner

    @winner.setter
    def winner(self, team: Optional[Team]) -> None:
        self._winner = team

    @property
    def is_game_over(self) -> bool:
        return self._winner is not None

    def advance_phase(self) -> Phase:
        """
        推进到下一个阶段。
        """
        idx = self.PHASE_ORDER.index(self.current_phase)

        if idx < len(self.PHASE_ORDER) - 1:
            # 还有下一个阶段
            self.current_phase = self.PHASE_ORDER[idx + 1]
        else:
            # TURN_END → 切换阵营，新回合
            self.current_team = self.current_team.opponent()
            self.turn_number += 1
            self.current_phase = Phase.MOVE

        return self.current_phase

    # ---- 序列化 / 反序列化 -------------------------------------------------

    def to_dict(self) -> Dict[str, Any]:
        return {
            "turn_number": self.turn_number,
            "current_team": self.current_team.value,
            "current_phase": self.current_phase.value,
            "winner": self._winner.value if self._winner else None,
            "stacking_limit": self.stacking_limit,
            "orientation": self.orientation.value,
            "game_rules": dict(self.game_rules),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "GameState":
        state = cls(starting_team=Team(data["current_team"]))
        state.turn_number = data["turn_number"]
        state.current_phase = Phase(data["current_phase"])
        winner_val = data.get("winner")
        state._winner = Team(winner_val) if winner_val else None
        state.stacking_limit = data.get("stacking_limit", 1)
        orientation_val = data.get("orientation", Orientation.VERTICAL.value)
        state.orientation = Orientation(orientation_val)
        # 读回规则开关(无则套用默认,保证旧存档也能加载)
        state.game_rules = data.get("game_rules", {
            "enable_zoc": True,
            "enable_weather": False,
            "fog_of_war": False,
        })
        return state

    def __repr__(self) -> str:
        return (
            f"GameState(回合={self.turn_number}, "
            f"阵营={self.current_team.value}, "
            f"阶段={self.current_phase.value}, "
            f"胜者={self._winner}, "
            f"堆叠={self.stacking_limit}, "
            f"朝向={self.orientation.value})"
        )


# ============================================================================
# 第四章：路径寻路器 (Pathfinder — Dijkstra on Hex Grid)
# ============================================================================

class Pathfinder:
    """
    基于 Dijkstra 算法的六角格最短路径寻路器。
    """

    @staticmethod
    def find_path(
        hex_map: HexMap,
        start: Tuple[int, int],
        goal: Tuple[int, int],
        blocked_hexes: Set[Tuple[int, int]],
    ) -> Optional[Tuple[List[Tuple[int, int]], float]]:
        """
        寻找从 start 到 goal 的最低移动消耗路径。
        """
        if not hex_map.has_hex(goal[0], goal[1]):
            return None
        if goal in blocked_hexes:
            return None

        # Dijkstra 优先队列: (累计代价, 坐标)
        open_set: List[Tuple[float, Tuple[int, int]]] = [(0.0, start)]
        came_from: Dict[Tuple[int, int], Optional[Tuple[int, int]]] = {
            start: None
        }
        cost_so_far: Dict[Tuple[int, int], float] = {start: 0.0}

        while open_set:
            current_cost, current = heapq.heappop(open_set)

            if current == goal:
                # 回溯路径
                path = []
                node: Optional[Tuple[int, int]] = current
                while node is not None:
                    path.append(node)
                    node = came_from[node]
                path.reverse()
                return (path, current_cost)

            for nq, nr in hex_map.passable_neighbors(current[0], current[1]):
                neighbor = (nq, nr)
                if neighbor in blocked_hexes and neighbor != goal:
                    continue

                terrain = hex_map.get_terrain(nq, nr)
                if terrain is None:
                    continue

                new_cost = current_cost + terrain.move_cost

                if neighbor not in cost_so_far or new_cost < cost_so_far[neighbor]:
                    cost_so_far[neighbor] = new_cost
                    came_from[neighbor] = current
                    heapq.heappush(open_set, (new_cost, neighbor))

        return None  # 无路径


# ============================================================================
# 第五章：动作与战斗裁决器 (Action & CRT Adjudicator)
# ============================================================================

@dataclass
class CombatResult:
    """
    战斗结算结果数据容器。

    【ZOC 撤退系统】:
      ● defender_destroyed : True 表示守方被彻底围歼（无路可退）
      ● retreat_hex        : 守方撤退到的目标格坐标（穿透叠加后）
      ● eligible_occupiers : 可参与战后占领的攻方单位 ID 列表（有付出输出 + 剩余移动力>0）
    """
    ratio_label: str          # 匹配 of CRT 档位 (e.g. "3:1")
    die_roll: int             # 骰子点数 (1-6)
    attacker_loss: int        # 攻方应扣除的兵力
    defender_loss: int        # 守方应扣除的兵力
    total_attack: float       # 本次总攻击力
    total_defense: float      # 本次总防御力（含地形修正）
    attacker_ids: List[str]   # 攻击方单位 ID 列表
    defender_id: str          # 防御方单位 ID
    # ★ ZOC 撤退系统字段
    defender_destroyed: bool = False
    retreat_hex: Optional[Tuple[int, int]] = None
    eligible_occupiers: List[str] = field(default_factory=list)
    vacated_hex: Optional[Tuple[int, int]] = None  # 守方离去的空格


class Adjudicator:
    """
    动作裁决器 —— 处理移动判定与战斗结算的核心逻辑。
    """

    def __init__(self, hex_map: HexMap, crt: CRTData) -> None:
        self.hex_map = hex_map
        self.crt = crt

    # ---- 移动判定 -----------------------------------------------------------

    def get_enemy_positions(self, units: List[Unit],
                            moving_team: Team) -> Set[Tuple[int, int]]:
        """获取所有敌方存活单位的坐标集合。"""
        return {
            u.position for u in units
            if u.team != moving_team and u.is_alive
        }

    def can_move_to(
        self,
        unit: Unit,
        target_q: int,
        target_r: int,
        all_units: List[Unit],
        stacking_limit: int = 1,
    ) -> Tuple[bool, str, Optional[List[Tuple[int, int]]], float]:
        """
        判定单位是否可以移动到目标格。
        """
        # 检查 1: 目标格存在性
        if not self.hex_map.has_hex(target_q, target_r):
            return (False, "目标格不在地图范围内", None, 0.0)

        target = (target_q, target_r)

        # 检查 2: 目标格敌军占据
        enemy_positions = self.get_enemy_positions(all_units, unit.team)
        if target in enemy_positions:
            return (False, "目标格被敌方单位占据", None, 0.0)

        # 检查 2.5: 堆叠上限 —— 目标格己方存活单位数不得 >= stacking_limit
        friendly_at_target = sum(
            1 for u in all_units
            if u.is_alive and u.team == unit.team
            and u.q == target_q and u.r == target_r
        )
        if friendly_at_target >= stacking_limit:
            return (False,
                    f"目标格 ({target_q},{target_r}) 己方堆叠已满 "
                    f"({friendly_at_target}/{stacking_limit})",
                    None, 0.0)

        # 检查 3: 路径寻路
        # 仅敌军格视为阻塞 —— 允许穿过友军（堆叠仅在终点校验）
        blocked = enemy_positions

        result = Pathfinder.find_path(
            self.hex_map, unit.position, target, blocked
        )
        if result is None:
            return (False, "无法找到通往目标格的可行路径", None, 0.0)

        path, cost = result

        # 检查 4: 移动力
        if cost > unit.movement_remaining:
            return (
                False,
                f"移动力不足（需要 {cost}, 剩余 {unit.movement_remaining}）",
                path,
                cost,
            )

        return (True, "可以移动", path, cost)

    def execute_move(
        self,
        unit: Unit,
        target_q: int,
        target_r: int,
        all_units: List[Unit],
        stacking_limit: int = 1,
    ) -> Tuple[bool, str]:
        """
        执行单位移动。
        """
        ok, reason, path, cost = self.can_move_to(
            unit, target_q, target_r, all_units, stacking_limit
        )
        if not ok:
            return (False, reason)

        # 执行移动
        unit.q = target_q
        unit.r = target_r
        unit.movement_remaining -= cost

        return (
            True,
            f"'{unit.name}' 移动至 ({target_q},{target_r})，"
            f"消耗移动力 {cost}，剩余 {unit.movement_remaining}"
        )

    # ---- 战斗结算 -----------------------------------------------------------

    def resolve_combat(
        self,
        attackers: List[Unit],
        defender: Unit,
        die_roll: int,
        all_units: Optional[List[Unit]] = None,
        stacking_limit: int = 1,
    ) -> CombatResult:
        """
        执行 CRT 战斗裁决（含 ZOC 撤退 + 战后占领判定）。

        完整流程：
          1. 计算攻防合力 → CRT 查表 → 扣除兵力
          2. 若守方存活 → 触发穿透式撤退算法
          3. 确定可参与战后占领的攻方单位
        """
        if not (1 <= die_roll <= 6):
            raise ValueError(f"骰子点数必须在 1-6 之间，收到: {die_roll}")

        # Step 1: 总攻击力 —— 每个攻击单位应用自身的 modifiers
        total_attack = 0.0
        for u in attackers:
            base_atk = float(u.attack)
            effective_atk = u.apply_modifiers(base_atk, context="attack")
            total_attack += effective_atk

        # Step 2: 总防御力 = 防守方 defense（含 modifiers）+ 地形防御修正
        base_def = float(defender.defense)
        effective_def = defender.apply_modifiers(base_def, context="defense")
        terrain = self.hex_map.get_terrain(defender.q, defender.r)
        def_bonus = terrain.def_bonus if terrain else 0.0
        total_defense = effective_def + def_bonus

        # Step 3: 比率 → CRT 档位
        ratio_label = snap_ratio_to_crt_column(total_attack, total_defense)

        # Step 4: 查 CRT 表
        column = self.crt.get(ratio_label, {})
        losses = column.get(die_roll, (0, 0))
        attacker_loss, defender_loss = losses

        # Step 5a: 攻方损失分摊 —— 从第一个攻击单位开始依次扣除
        remaining_atk_loss = attacker_loss
        for unit in attackers:
            if remaining_atk_loss <= 0:
                break
            consumed = unit.take_damage(remaining_atk_loss)
            remaining_atk_loss -= consumed

        # Step 5b: 守方损失
        defender.take_damage(defender_loss)

        # Step 6: 撤退判定
        # _find_retreat_hex: 移格 → 歼灭判定
        # 返回值: (q,r)=撤退成功, None=围歼
        retreat_hex: Optional[Tuple[int, int]] = None
        vacated_hex = (defender.q, defender.r)

        if defender.is_alive:
            retreat_hex = self._find_retreat_hex(
                defender, attackers, all_units or [], stacking_limit
            )
            if retreat_hex is None:
                # 无路可退，被围歼
                defender.steps = 0
                print(f"  [围歼] {defender.name} 被彻底包围，无路可退，全军覆没！")

        defender_destroyed = not defender.is_alive

        # ★ Step 7: 战后占领资格判定 ★
        # 仅「付出攻击输出 + 当前剩余移动力 > 0」的攻方单位有资格占领
        eligible_occupiers: List[str] = []
        for u in attackers:
            if u.is_alive and u.movement_remaining > 0:
                eligible_occupiers.append(u.unit_id)
                print(f"  [占领资格] {u.name} (移余={u.movement_remaining}) 可上前占领")

        return CombatResult(
            ratio_label=ratio_label,
            die_roll=die_roll,
            attacker_loss=attacker_loss,
            defender_loss=defender_loss,
            total_attack=total_attack,
            total_defense=total_defense,
            attacker_ids=[u.unit_id for u in attackers],
            defender_id=defender.unit_id,
            defender_destroyed=defender_destroyed,
            retreat_hex=retreat_hex,
            eligible_occupiers=eligible_occupiers,
            vacated_hex=vacated_hex,
        )

    # ---- 撤退算法 -------------------------------------------------------

    def _find_retreat_hex(
        self,
        defender: Unit,
        attackers: List[Unit],
        all_units: List[Unit],
        stacking_limit: int = 1,
    ) -> Optional[Tuple[int, int]]:
        """
        撤退算法 (支持多堆叠) —— 为守方寻找最佳撤退格。

        流程:
          FOR hex IN neighbors(defender) SORTED BY 远离攻方重心:
            IF hex ∉ map           → SKIP
            IF count_units_at(hex) >= stacking_limit → SKIP
            defender.pos = hex
            RETURN hex
          RETURN None → 围歼

        此方法直接修改 defender 的位置。
        调用方仅需根据返回值是否为 None 判断是否被围歼。

        Args:
            defender   : 正在撤退的防御方单位（原地修改）
            attackers  : 参与本轮围攻的攻击方单位列表
            all_units  : 战场上所有单位（用于堆叠检测）
            stacking_limit: 每格最大堆叠限制

        Returns:
            撤退到的格子坐标 (q, r)；若被包围则返回 None。
        """
        if not attackers:
            return None

        # 计算攻方重心
        avg_q = sum(u.q for u in attackers) / len(attackers)
        avg_r = sum(u.r for u in attackers) / len(attackers)

        def_q, def_r = defender.q, defender.r

        # 收集所有地图内邻近格，按「远离攻方重心」排序
        candidates: List[Tuple[int, int, float]] = []
        for nq, nr in hex_neighbors(def_q, def_r):
            if not self.hex_map.has_hex(nq, nr):
                continue
            n_vec_q = nq - avg_q
            n_vec_r = nr - avg_r
            score = -(n_vec_q * (def_q - avg_q) + n_vec_r * (def_r - avg_r))
            candidates.append((nq, nr, score))
        candidates.sort(key=lambda x: x[2], reverse=True)

        # 逐个检查邻格合法性
        for nq, nr, _ in candidates:
            # 检查候选格内当前的存活单位堆叠数
            stacked_count = sum(
                1 for u in all_units
                if u.is_alive and u.q == nq and u.r == nr
                and u.unit_id != defender.unit_id
            )
            if stacked_count >= stacking_limit:
                continue

            # 合法撤退格 → 执行移动
            defender.q, defender.r = nq, nr
            print(f"  [撤退] {defender.name} 撤退至 ({nq},{nr})")
            return (nq, nr)

        return None

    # ---- 堆叠计数工具 -------------------------------------------------------

    @staticmethod
    def count_units_at(units: List[Unit], q: int, r: int,
                       exclude_id: Optional[str] = None) -> int:
        """统计指定格上存活单位的数量（可选排除某个 unit_id）。"""
        return sum(
            1 for u in units
            if u.is_alive and u.q == q and u.r == r
            and (exclude_id is None or u.unit_id != exclude_id)
        )