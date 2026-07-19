# Bug 修复记录 — 20260720_0206_attack_adjacency_simplified

## 现象
ATTACK 阶段在战场画布上点击己方单位加入攻击组时，前端 `onClick` 中的相邻判断使用简化的矩形 `|dq|,|dr|` 规则，与引擎 `hex_distance` 不一致，导致某些**实际不相邻**的单位会被前端误判为相邻并加入攻击组。点击"确认总攻"提交后，后端 `server/app.py` 的 `hex_distance > 1` 二次校验会拒绝，玩家会看到"X 不与目标相邻"错误，体验割裂。

## 根因
`client/app.js:725-727`（修复前）：

```javascript
const dx = Math.abs(u.q - def.q);
const dy = Math.abs(u.r - def.r);
const adj = (dx === 1 && dy === 0) || (dx === 0 && dy === 1) || (dx === 1 && dy === 1);
```

六边形 offset 坐标系下，相邻关系依赖列的奇偶性（偶数列/奇数列有不同的 6 邻居偏移）。简化矩形判断在偶数列会把 (1,4)、(3,4) 等格子误判为 (2,3) 的邻居；在奇数列会把 (2,2)、(4,2) 误判为 (3,3) 的邻居。

## 定位过程
1. 通读 `client/app.js` 的 `onClick` ATTACK 分支，注意到该简化公式。
2. 写 Node.js 验证脚本，枚举 (2,3) 偶数列与 (3,3) 奇数列的所有候选格，对照 `DIRS_EVEN`/`DIRS_ODD` 邻居表与简化公式，确认存在 4 个误判点（偶数列 2 个 + 奇数列 2 个）。
3. 检查后端 `server/app.py` 的 `action_attack`：发现已有 `hex_distance > 1` 兜底校验，故 UI 误判不会引发数据错乱，但会产生 UX 摩擦。

## 修复方案
复用文件顶部已定义的六边形邻居表 `DIRS_EVEN`/`DIRS_ODD`，按守方列奇偶选择邻居偏移表，逐一比对攻方坐标是否命中。

```javascript
const defDirs = (def.q & 1) ? DIRS_ODD : DIRS_EVEN;
for (const u of ownHere) {
    const adj = defDirs.some(
        ([dc, dr]) => (def.q + dc) === u.q && (def.r + dr) === u.r
    );
    if (adj && !grp.attackerIds.includes(u.unit_id)) { ... }
}
```

`DIRS_EVEN`/`DIRS_ODD` 与 `engine/core_types.py` 的 `EVEN_COL_DIRS`/`ODD_COL_DIRS` 完全一致，前后端语义对齐。

## 影响文件
- `client/app.js`（仅 ATTACK 分支相邻判断一处，~6 行）

## 验证方式
1. Node.js 单元验证：修复后 (2,3) 的 6 个真邻居全部 `true`，曾误判的 (1,4)/(3,4)/(2,2)/(4,2) 全部 `false` ✓
2. `python tests/test_integration.py` —— 完整闭环测试通过 ✓
3. `python tests/test_dual_format.py` —— 55/55 通过，无回归 ✓

## 验证结果
全部通过。前端 ATTACK 阶段相邻判断与引擎 `hex_distance` 行为一致，UI 误判消除。
