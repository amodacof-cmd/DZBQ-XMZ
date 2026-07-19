# -*- coding: utf-8 -*-
"""
╔══════════════════════════════════════════════════════════════════════╗
║               核心类型定义 (Core Types Module)                       ║
║                                                                      ║
║  本模块包含兵棋引擎最基础的数据结构与工具函数：                        ║
║    ● Team / Phase 枚举 —— 阵营与回合阶段常量                         ║
║    ● TerrainType / TerrainRegistry —— 地形资产系统                   ║
║    ● 六角格坐标工具 —— 方向偏移、邻居查询、距离计算                    ║
║    ● HexMap —— 轴向坐标系稀疏六角格地图                              ║
║    ● Unit —— 兵棋算子数据结构                                        ║
╚══════════════════════════════════════════════════════════════════════╝
"""

from __future__ import annotations

from enum import Enum
from dataclasses import dataclass, field
from typing import Dict, List, Tuple, Optional, Any, Callable, Union


# ============================================================================
# 第一章：枚举常量 —— 阵营 & 游戏阶段
# ============================================================================

class Team(Enum):
    """
    阵营枚举。

    兵棋中标准的红蓝对抗双方。字符串值用于 .wqs 序列化，
    确保文件可读性。
    """
    RED = "RED"
    BLUE = "BLUE"

    def opponent(self) -> "Team":
        """返回对立阵营。"""
        return Team.BLUE if self is Team.RED else Team.RED


class Phase(Enum):
    """
    回合阶段枚举。

    严格对齐手稿流程：
      移动阶段 → 进攻阶段 → 战斗结算 → 条件检查 → 切换阵营
    """
    MOVE = "MOVE"                     # 当前阵营移动阶段
    ATTACK = "ATTACK"                 # 当前阵营宣告进攻阶段
    COMBAT_RESOLUTION = "COMBAT_RES"  # 战斗裁决（CRT 查表）
    CHECK_CONDITIONS = "CHECK_COND"   # 检查胜利 / 特殊规则
    TURN_END = "TURN_END"             # 回合结束，准备切换阵营


class Orientation(Enum):
    """
    地图朝向枚举。

    控制前端渲染像素映射，引擎层拓扑不变。
    """
    HORIZONTAL = "HORIZONTAL"  # 扁顶 (Flat-Top)
    VERTICAL = "VERTICAL"      # 尖顶 (Pointy-Top)


# ============================================================================
# 第二章：地形资产系统 (Terrain System)
# ============================================================================

@dataclass
class TerrainType:
    """
    单一地形类型的数据容器。

    Attributes:
        terrain_id : 地形数字 ID（作为地图矩阵中的值）
        name       : 地形名称（如 "平原", "山地"）
        move_cost  : 单位进入该格所消耗的移动力
        def_bonus  : 该格提供的防御修正加值
    """
    terrain_id: int
    name: str
    move_cost: float
    def_bonus: float


class TerrainRegistry:
    """
    地形注册表 —— 通过数字 ID 动态映射地形属性。

    支持运行时增删改地形，完全数据驱动，无硬编码。
    """

    def __init__(self) -> None:
        # 内部存储: {terrain_id: TerrainType}
        self._registry: Dict[int, TerrainType] = {}

    # ---- 注册 / 查询 -------------------------------------------------------

    def register(self, terrain_id: int, name: str,
                 move_cost: float, def_bonus: float) -> None:
        """
        注册（或覆盖）一个地形类型。

        Args:
            terrain_id : 唯一的数字 ID
            name       : 可读名称
            move_cost  : 移动消耗
            def_bonus  : 防御修正
        """
        self._registry[terrain_id] = TerrainType(
            terrain_id=terrain_id,
            name=name,
            move_cost=move_cost,
            def_bonus=def_bonus,
        )

    def get(self, terrain_id: int) -> TerrainType:
        """
        按 ID 查询地形类型。

        Raises:
            KeyError: 未注册的地形 ID
        """
        if terrain_id not in self._registry:
            raise KeyError(f"[TerrainRegistry] 未注册的地形 ID: {terrain_id}")
        return self._registry[terrain_id]

    def all_ids(self) -> List[int]:
        """返回所有已注册地形 ID 的有序列表。"""
        return sorted(self._registry.keys())

    # ---- 序列化 / 反序列化 -------------------------------------------------

    def to_dict(self) -> Dict[str, Any]:
        """导出为可 JSON 序列化的字典。键为字符串形式的 terrain_id。"""
        return {
            str(tid): {
                "name": t.name,
                "move_cost": t.move_cost,
                "def_bonus": t.def_bonus,
            }
            for tid, t in self._registry.items()
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TerrainRegistry":
        """从字典重建注册表。"""
        registry = cls()
        for tid_str, props in data.items():
            registry.register(
                terrain_id=int(tid_str),
                name=props["name"],
                move_cost=props["move_cost"],
                def_bonus=props["def_bonus"],
            )
        return registry

    def __repr__(self) -> str:
        entries = ", ".join(
            f"{tid}:{t.name}" for tid, t in sorted(self._registry.items())
        )
        return f"TerrainRegistry({entries})"


def create_default_terrain_registry() -> TerrainRegistry:
    """
    创建手稿规定的四种默认地形。

    ┌──────┬──────────┬───────────┬────────────┐
    │  ID  │   名称   │ 移动消耗  │  防御修正  │
    ├──────┼──────────┼───────────┼────────────┤
    │  0   │  平原    │    1      │     0      │
    │  1   │  山地    │    2      │     2      │
    │  2   │  城市    │    1      │     3      │
    │  3   │  补给线  │    0.5    │     0      │
    └──────┴──────────┴───────────┴────────────┘
    """
    reg = TerrainRegistry()
    reg.register(0, "平原",  move_cost=1.0, def_bonus=0.0)
    reg.register(1, "山地",  move_cost=2.0, def_bonus=2.0)
    reg.register(2, "城市",  move_cost=1.0, def_bonus=3.0)
    reg.register(3, "补给线", move_cost=0.5, def_bonus=0.0)
    return reg


# ============================================================================
# 第三章：六角格坐标系工具 (Offset Column Hex Utilities)
#
# 采用水平交错列坐标系 (Flat-top Offset Columns)：
#   ● 偶数列 (col%2==0) 位于上方，短列
#   ● 奇数列 (col%2==1) 位于下方（下移半格），长列
#   ● 像素映射: x = col * 1.5 * size, y = row * √3 * size + (col%2) * √3/2 * size
# ============================================================================

# 偶数列 (even col) 的六方向邻居偏移 —— 蓝图交错列标准
EVEN_COL_DIRS: List[Tuple[int, int]] = [
    (+1,  0),   # 东 E
    (+1, -1),   # 东北 NE
    ( 0, -1),   # 西北 NW
    (-1, -1),   # 西 W
    (-1,  0),   # 西南 SW
    ( 0, +1),   # 东南 SE
]

# 奇数列 (odd col) 的六方向邻居偏移 —— 蓝图交错列标准
ODD_COL_DIRS: List[Tuple[int, int]] = [
    (+1, +1),   # 东 E
    (+1,  0),   # 东北 NE
    ( 0, -1),   # 西北 NW
    (-1,  0),   # 西 W
    (-1, +1),   # 西南 SW
    ( 0, +1),   # 东南 SE
]


def hex_neighbors(col: int, row: int) -> List[Tuple[int, int]]:
    """返回 (col, row) 在交错列坐标系下的六个相邻格坐标列表。"""
    dirs = ODD_COL_DIRS if col % 2 else EVEN_COL_DIRS
    return [(col + dc, row + dr) for dc, dr in dirs]


def hex_distance(c1: int, r1: int, c2: int, r2: int) -> int:
    """
    计算两个交错列坐标之间的六角格距离。

    内部将 offset 坐标转换为立方坐标 (cube)，再取三轴差的最大值。
    转换公式 (flat-top, even-offset):
      q = col
      r = row - (col - (col & 1)) // 2
      s = -q - r
    """
    def _to_cube(col: int, row: int) -> Tuple[int, int, int]:
        q = col
        r = row - (col - (col & 1)) // 2
        return (q, r, -q - r)

    q1, r1_, s1 = _to_cube(c1, r1)
    q2, r2_, s2 = _to_cube(c2, r2)
    return max(abs(q1 - q2), abs(r1_ - r2_), abs(s1 - s2))


# ============================================================================
# 第3.5章：JSON键安全解析工具 (Safe Hex Key Parsing)
# ============================================================================

def _parse_hex_key(key_str: str) -> Tuple[int, int]:
    """
    安全地将 JSON 字符串键 "q,r" 解析为整数元组 (q, r)。

    此函数是 HexMap 序列化的关键「保险丝」——
    确保从 .wqs 文件加载的字符串坐标键一定能转回整数元组，
    避免地图索引因类型不匹配而静默失败。

    Args:
        key_str: 格式为 "q,r" 的字符串键（如 "0,0", "12,-5"）

    Returns:
        (q, r) 整数坐标元组

    Raises:
        ValueError: 当格式错误或值无法转换为整数时抛出，
                    附带详细的中文错误信息。
    """
    try:
        parts = key_str.split(",")
        if len(parts) != 2:
            raise ValueError(
                f"坐标键格式错误——期望 'q,r' 格式，实际收到: '{key_str}'，"
                f"分隔出的片段数={len(parts)}"
            )
        q_val = int(parts[0].strip())
        r_val = int(parts[1].strip())
        return (q_val, r_val)
    except ValueError as e:
        raise ValueError(
            f"无法将 JSON 字符串键 '{key_str}' 解析为六角格坐标整数元组 (q,r)，"
            f"请检查 .wqs 文件中 map_data 的键格式。原始错误: {e}"
        ) from e


# ============================================================================
# 第四章：六角格地图矩阵 (Hex Map System)
# ============================================================================

class HexMap:
    """
    六角格地图 —— 管理 {(q, r): terrain_id} 网格数据。

    地图边界由实际填充的格子决定（稀疏存储），
    不强制矩形或菱形形状，完全自由布局。
    """

    def __init__(self, terrain_registry: TerrainRegistry) -> None:
        self.terrain_registry = terrain_registry
        # 核心数据: {(q, r) -> terrain_id}
        self._grid: Dict[Tuple[int, int], int] = {}

    # ---- 格子操作 -----------------------------------------------------------

    def set_terrain(self, q: int, r: int, terrain_id: int) -> None:
        """设置指定坐标的地形 ID。若该 ID 未注册则抛出 KeyError。"""
        # 验证地形 ID 是否有效
        self.terrain_registry.get(terrain_id)
        self._grid[(q, r)] = terrain_id

    def get_terrain_id(self, q: int, r: int) -> Optional[int]:
        """获取指定坐标的地形 ID，若该坐标无格子则返回 None。"""
        return self._grid.get((q, r))

    def get_terrain(self, q: int, r: int) -> Optional[TerrainType]:
        """获取指定坐标的完整地形对象，不存在则返回 None。"""
        tid = self.get_terrain_id(q, r)
        if tid is None:
            return None
        return self.terrain_registry.get(tid)

    def has_hex(self, q: int, r: int) -> bool:
        """判断坐标 (q, r) 是否在地图范围内。"""
        return (q, r) in self._grid

    def all_hexes(self) -> List[Tuple[int, int]]:
        """返回地图上所有格子坐标的列表。"""
        return list(self._grid.keys())

    def passable_neighbors(self, q: int, r: int) -> List[Tuple[int, int]]:
        """
        返回 (q, r) 的所有【地图内可通行】邻居格坐标。

        仅过滤「是否在地图内」，不检查敌军占领等逻辑。
        """
        return [
            (nq, nr) for nq, nr in hex_neighbors(q, r)
            if self.has_hex(nq, nr)
        ]

    # ---- 序列化 / 反序列化 -------------------------------------------------

    def to_dict(self) -> Dict[str, int]:
        """
        导出地图网格为 JSON 兼容字典。

        键格式: "q,r"（逗号分隔的字符串）
        """
        return {f"{q},{r}": tid for (q, r), tid in self._grid.items()}

    @classmethod
    def from_dict(cls, data: Dict[str, int],
                  terrain_registry: TerrainRegistry) -> "HexMap":
        """
        从字典 + 地形注册表重建地图。

        键会自动从 JSON 字符串 "q,r" 安全解析为整数元组 (q, r)，
        确保 .wqs 读档后下标类型正确，不会静默丢失格子。
        """
        hmap = cls(terrain_registry)
        for key_str, tid in data.items():
            q_val, r_val = _parse_hex_key(key_str)
            hmap.set_terrain(q_val, r_val, tid)
        return hmap

    def __repr__(self) -> str:
        return f"HexMap({len(self._grid)} hexes)"


# ============================================================================
# 第五章：兵棋算子数据结构 (Unit System)
# ============================================================================

@dataclass
class Unit:
    """
    兵棋算子（单位）—— 完美对齐手稿算子面板设计。

    算子面板布局：
        ┌─────────────────┐
        │       ②         │  ← steps（兵力值，顶部圈圈数字）
        │                 │
        │   [单位名称]    │
        │   [阵营图标]    │
        │                 │
        │  1  │  3  │  2  │  ← attack │ defense │ movement
        └─────────────────┘

    核心属性 (Attributes):
        unit_id            : 单位唯一标识符（如 "red_inf_01"）
        name               : 单位名称（如 "红方步兵第1团"）
        team               : 所属阵营 (RED / BLUE)
        q, r               : 当前轴向坐标
        steps              : 当前兵力值（≤0 时该单位被消灭）
        attack             : 基础攻击力
        defense            : 基础防御力
        movement           : 基础移动力（每回合上限）
        movement_remaining : 当前剩余移动力（每回合重置为 movement）

    动态扩展属性 (Dynamic Extension):
        tags               : 动态属性标签字典 —— 存储任意键值对，
                             用于运行时注入额外能力（如 {"armor": True, "has_aa": True}）
        modifiers          : 修正器列表 —— 每个元素是一个 (label, callback) 元组，
                             在计算攻/防/机动时可迭代叠加修正
    """
    unit_id: str
    name: str
    team: Team
    q: int
    r: int
    steps: int
    attack: int
    defense: int
    movement: int
    movement_remaining: float = field(init=False)

    # 动态扩展属性 —— 初始为空，运行时自由增删
    # 预留:动态标签(目前未接 UI,仅 tests/test_integration.py 钩子演示中使用)
    tags: Dict[str, Any] = field(default_factory=dict)
    # 修正器列表: 每项为 (描述标签, 修正回调函数) 或简单的数值修正
    # 预留:能力修正系统(目前只被测试钩子演示调用,server/app.py 暂未使用)
    modifiers: List[Tuple[str, Union[Callable[..., float], float]]] = field(
        default_factory=list
    )

    def __post_init__(self) -> None:
        # 初始时剩余移动力等于基础移动力
        self.movement_remaining = float(self.movement)
        # 确保 tags 和 modifiers 是独立副本（防御性编程）
        if not isinstance(self.tags, dict):
            self.tags = {}
        if not isinstance(self.modifiers, list):
            self.modifiers = []

    # ---- 状态查询 -----------------------------------------------------------

    @property
    def is_alive(self) -> bool:
        """单位是否存活（兵力 > 0）。"""
        return self.steps > 0

    @property
    def position(self) -> Tuple[int, int]:
        """当前坐标元组。"""
        return (self.q, self.r)

    # ---- 动态修正器 ---------------------------------------------------------

    def add_tag(self, key: str, value: Any) -> None:
        """为算子添加一个运行态标签，用于特性注入（如 {"supply_linked": True}）。"""
        self.tags[key] = value

    def get_tag(self, key: str, default: Any = None) -> Any:
        """按键读取标签值；若不存在则返回 default。"""
        return self.tags.get(key, default)

    def remove_tag(self, key: str) -> None:
        """移除指定标签键。"""
        self.tags.pop(key, None)

    def add_modifier(self, label: str,
                     modifier: Union[Callable[..., float], float]) -> None:
        """
        添加一个修正器（持久或临时效果）。

        Args:
            label    : 修正器描述标签（如 "天气:暴雪", "高地优势"）
            modifier : 若为数值，直接加减；若为可调用对象，每次计算时动态求值
        """
        self.modifiers.append((label, modifier))

    def remove_modifier_by_label(self, label: str) -> None:
        """按标签清除修正器（支持前缀模糊匹配）。"""
        self.modifiers = [
            (lbl, mod) for lbl, mod in self.modifiers
            if not lbl.startswith(label)
        ]

    def apply_modifiers(self, base_value: float,
                        *args: Any, **kwargs: Any) -> float:
        """
        将已注册的修正器按序叠加到基础值上。

        对数值型修正器直接加总；对可调用型修正器传入当前值及外部参数。
        """
        result = base_value
        for label, modifier in self.modifiers:
            if callable(modifier):
                result = modifier(result, *args, **kwargs)
            else:
                result += modifier
        return result

    # ---- 兵力变动 -----------------------------------------------------------

    def take_damage(self, loss: int) -> int:
        """
        扣除兵力值。

        Args:
            loss: 要扣除的兵力数
        Returns:
            实际扣除的兵力数（不会低于 0）
        """
        actual = min(loss, self.steps)
        self.steps -= actual
        return actual

    def reset_movement(self) -> None:
        """重置剩余移动力为基础值（回合开始时调用）。"""
        self.movement_remaining = float(self.movement)

    # ---- 序列化 / 反序列化 -------------------------------------------------

    def to_dict(self) -> Dict[str, Any]:
        """导出为可 JSON 序列化的字典（tags 和 modifiers 标签会被保存）。"""
        import json as _json
        return {
            "unit_id": self.unit_id,
            "name": self.name,
            "team": self.team.value,
            "q": self.q,
            "r": self.r,
            "steps": self.steps,
            "attack": self.attack,
            "defense": self.defense,
            "movement": self.movement,
            "movement_remaining": self.movement_remaining,
            # 保存动态扩展属性
            "tags": _json.dumps(self.tags, ensure_ascii=False)
                    if self.tags else "{}",
            "modifiers": [
                {"label": lbl, "value": val if isinstance(val, (int, float))
                 else f"<callable:{val.__name__}>"}
                for lbl, val in self.modifiers
            ],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Unit":
        """从字典重建单位对象，包含 tags 和 modifiers 的还原。"""
        import json as _json
        unit = cls(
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
        # 恢复序列化时的剩余移动力（可能不等于基础值）
        unit.movement_remaining = data.get(
            "movement_remaining", float(data["movement"])
        )
        # 恢复动态标签（JSON 字符串 → dict）
        tags_raw = data.get("tags", "{}")
        try:
            unit.tags = _json.loads(tags_raw) if isinstance(tags_raw, str) else tags_raw
        except (_json.JSONDecodeError, TypeError):
            unit.tags = {}
        # 恢复修正器标签（注意：callable 型修正器无法通过 JSON 复原，仅恢复信息标签）
        for mod_entry in data.get("modifiers", []):
            if isinstance(mod_entry, dict):
                label = mod_entry.get("label", "unknown")
                # 标记为「需脚本重新注册」
                unit.modifiers.append((label, 0.0))
        return unit

    def __repr__(self) -> str:
        status = "存活" if self.is_alive else "阵亡"
        tags_info = f", tags={self.tags}" if self.tags else ""
        mods_info = f", mods={len(self.modifiers)}个" if self.modifiers else ""
        return (
            f"Unit({self.unit_id} '{self.name}' "
            f"[{self.team.value}] @ ({self.q},{self.r}) "
            f"兵力={self.steps} 攻={self.attack} "
            f"防={self.defense} 机动={self.movement} "
            f"[{status}]{tags_info}{mods_info})"
        )
