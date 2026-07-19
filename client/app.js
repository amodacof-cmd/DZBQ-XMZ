// ============================================================================
// 电子兵棋推演 · 战场指挥台 — 前端引擎 v3
// 双静态几何路径 · 纯本地交互 · 无状态 API · 零旋转
// ============================================================================

// ── 常量 ──────────────────────────────────────────────────────────────────
const API      = '';
const SIZE     = 34;
const SQRT3    = Math.sqrt(3);
const SQRT3_2  = SQRT3 / 2;

// getElementById 简写
function $(id) { return document.getElementById(id); }

// 交错列邻接方向（奇偶列分别定义，offset坐标下不变）
const DIRS_EVEN = [[+1,0],[+1,-1],[0,-1],[-1,-1],[-1,0],[0,+1]];
const DIRS_ODD  = [[+1,+1],[+1,0],[0,-1],[-1,0],[-1,+1],[0,+1]];

// 地形配色
const TERRAIN_FILL = {
    '平原':   '#2a3a28', '山地':   '#3a3330',
    '城市':   '#2e3040', '补给线': '#2a3028',
};
const TERRAIN_STROKE = {
    '平原':   '#4a5a48', '山地':   '#5a4a40',
    '城市':   '#4a4a60', '补给线': '#3a5038',
};
const FALLBACK_FILL   = '#2a3228';
const FALLBACK_STROKE = '#4a5248';

// ── 全局状态 ──────────────────────────────────────────────────────────────
let state     = null;
let scale     = 1.0;
let offsetX   = 0, offsetY = 0;
let hoveredHex = null;
let lastHoveredKey = null;
let dirty     = true;


// ── 纯本地交互状态（零网络延迟）────────────────────────────────────────────
let localSelectedUnitId  = null;   // MOVE 阶段选中的己方单位
let attackGroups = [];             // ATTACK 阶段的多组进攻: [{defenderId, attackerIds:[]}]
let currentGroupIdx = -1;          // 当前正在编辑的进攻组序号
let cachedReachable      = null;

// ── 芯片渲染位置缓存（用于取消按钮点击检测）─────────────────────────────────
let chipClickTargets = [];         // [{unitId, x, y, w, h, isAttacker, isDefender, groupIdx}]

// ── 动画 ──────────────────────────────────────────────────────────────────
let animUnitId  = null;
let animFrom    = null, animTo = null, animT = 0;
let animPathLine = null;

// ── 堆叠切牌动画（选中即置顶）──────────────────────────────────────────────
// 选中堆叠下层单位时，该单位从原位平滑滑到顶层，高亮完全可见
let stackAnimUnitId = null;   // 正在做切牌动画的单位 ID
let stackAnimT = 0;           // 0→1 动画进度
let stackAnimFromOffset = 0;  // 原 stackIdx 对应的偏移
let stackAnimToOffset = 0;    // 目标偏移（= 同格最大 stackIdx 偏移，置顶）

// ── 连接状态机 ────────────────────────────────────────────────────────────
const CS = { CONNECTING:'CONNECTING', ACTIVE:'ACTIVE', OFFLINE:'OFFLINE', FAILED:'FAILED' };
const RETRY_DELAYS = [500, 1000, 2000, 4000, 8000];
let connectionState  = CS.CONNECTING;
let offlineCount     = 0;
let connectingRetries = 0;
let lastStateJson    = '';
let pollTimer        = null;

const canvas = document.getElementById('hex-canvas');
const ctx    = canvas.getContext('2d');

// ── 图像加载与缓存池 ───────────────────────────────────────────────────────
const iconCache = {};
function getOrLoadIcon(url) {
    if (!url) return null;
    if (iconCache[url]) {
        return iconCache[url] === 'LOADING' ? null : iconCache[url];
    }
    iconCache[url] = 'LOADING';
    const img = new Image();
    img.src = url;
    img.onload = () => {
        iconCache[url] = img;
        dirty = true; // 触发 Canvas 重绘
    };
    img.onerror = () => {
        iconCache[url] = 'ERROR';
    };
    return null;
}

// ============================================================================
// 第一章：双路径六角格数学（零旋转，静态几何）
// ============================================================================

/**
 * 偏移坐标 → 像素坐标（扁顶，奇数列下移半格）
 */
function hexToPixel(c, r) {
    const px = c * SIZE * 1.5;
    const py = r * SIZE * SQRT3 + (c & 1) * SIZE * SQRT3_2;
    return { x: px * scale + offsetX, y: py * scale + offsetY };
}

/**
 * 像素 → 偏移坐标（Cube Rounding，零误判）
 * 扁顶六边形 · offset 奇数列下移半格
 * 数学保证：返回最近格心，且 q+r+s=0 恒成立
 *
 * 替代旧的矩形近似法（先估列再精算行），消除对角边缘误判。
 * 参考：Red Blob Games "Pixel to Hex" 标准 Cube Rounding 算法。
 */
function pixelToHex(px, py) {
    // 1. 去缩放去偏移 → 原始像素空间（cube rounding 必须在未变换空间做）
    const x = (px - offsetX) / scale;
    const y = (py - offsetY) / scale;

    // 2. 原始像素 → fractional axial（扁顶标准公式，Red Blob Games）
    //    注意：r_f 系数是 SQRT3/3，不是 SQRT3/2（这是常见的抄写错误）
    const q_f =  x * (2/3) / SIZE;
    const r_f = (-x/3 + (SQRT3 / 3) * y) / SIZE;
    const s_f = -q_f - r_f;

    // 3. Cube Rounding：三分量分别四舍五入，
    //    舍入差最大的那个用约束 q+r+s=0 反推（保证整数解唯一且最近）
    let q = Math.round(q_f);
    let r = Math.round(r_f);
    let s = Math.round(s_f);
    const q_d = Math.abs(q - q_f);
    const r_d = Math.abs(r - r_f);
    const s_d = Math.abs(s - s_f);
    if (q_d > r_d && q_d > s_d) {
        q = -r - s;
    } else if (r_d > s_d) {
        r = -q - s;
    } else {
        s = -q - r;
    }

    // 4. axial (q,r) → flat-top odd-q offset (col,row)
    //    与 hexToPixel 的 (c & 1) * SIZE * SQRT3_2 偏移方向一致（奇数列下移半格）
    //    公式：row = r_axial + (q - (q & 1)) / 2
    //    验证：q=偶 → row=r；q=奇 → row=r（奇数列偏移由 hexToPixel 补偿）
    const col = q;
    const row = r + (q - (q & 1)) / 2;
    return { c: col, r: row };
}

/** 六角格六顶点（扁顶，0° 起始） */
function hexCorners(cx, cy) {
    const pts = [];
    for (let i = 0; i < 6; i++) {
        const a = Math.PI / 180 * (60 * i);
        pts.push({
            x: cx + SIZE * scale * Math.cos(a),
            y: cy + SIZE * scale * Math.sin(a)
        });
    }
    return pts;
}

/** 交错列六邻域（offset 坐标不变，与朝向无关） */
function neighbors(c, r) {
    return (c & 1) ? DIRS_ODD : DIRS_EVEN;
}

// ============================================================================
// 第二章：BFS 可达范围计算
// ============================================================================

function computeReachable(unit) {
    if (!state || !unit || unit.movement_remaining <= 0) return new Set();

    const cost = {};
    for (const cell of state.map) cost[cell.q + ',' + cell.r] = cell.move_cost || 1;

    // 仅敌方单位阻塞寻路 —— 允许穿过友军
    const blocked = new Set();
    for (const u of state.units) {
        if (u.is_alive && u.team !== unit.team) blocked.add(u.q + ',' + u.r);
    }

    // 统计每格上友军数量（不含自身），用于终点堆叠校验
    const friendlyCount = {};
    for (const u of state.units) {
        if (u.is_alive && u.team === unit.team && u.unit_id !== unit.unit_id) {
            const k = u.q + ',' + u.r;
            friendlyCount[k] = (friendlyCount[k] || 0) + 1;
        }
    }
    const stackLimit = (state.game_state && state.game_state.stacking_limit) || 1;

    const start = unit.q + ',' + unit.r;
    const dist  = { [start]: 0 };
    const q     = [[0, unit.q, unit.r]];
    const reach = new Set();

    while (q.length) {
        q.sort((a, b) => a[0] - b[0]);
        const [d, cq, cr] = q.shift();
        for (const [dc, dr] of neighbors(cq, cr)) {
            const nc = cq + dc, nr = cr + dr, nk = nc + ',' + nr;
            if (cost[nk] === undefined || blocked.has(nk)) continue;
            const nd = d + cost[nk];
            if (nd <= unit.movement_remaining && (dist[nk] === undefined || nd < dist[nk])) {
                dist[nk] = nd;
                // BFS 继续扩展（穿过友军），但仅堆叠合法的格子加入可达集
                if ((friendlyCount[nk] || 0) < stackLimit) {
                    reach.add(nk);
                }
                q.push([nd, nc, nr]);
            }
        }
    }
    reach.delete(start);
    return reach;
}

function refreshReachable() {
    cachedReachable = null;
    if (!state || state.game_state.phase !== 'MOVE') return;
    if (!localSelectedUnitId) return;
    const u = state.units.find(x => x.unit_id === localSelectedUnitId);
    if (u && u.is_alive) cachedReachable = computeReachable(u);
}

// ============================================================================
// 第三章：Canvas 渲染管线（零旋转，静态绘制）
// ============================================================================

function drawEverything() {
    if (!ctx) return;

    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }

    // 1. 清屏
    ctx.fillStyle = '#0f1114';
    ctx.fillRect(0, 0, w, h);

    if (!state) return;

    const gs    = state.game_state;
    const phase = gs.phase;
    const team  = gs.team;

    // 推导真空格（占领阶段已删除，无 vacated_hex 逻辑）
    // 选中的己方单位位置
    let selQ = null, selR = null;
    if (localSelectedUnitId) {
        const su = state.units.find(u => u.unit_id === localSelectedUnitId);
        if (su) { selQ = su.q; selR = su.r; }
    }

    // 重置芯片点击目标缓存
    chipClickTargets = [];

    // 2. 地形层
    for (const cell of state.map) {
        const p = hexToPixel(cell.q, cell.r);
        const corners = hexCorners(p.x, p.y);

        ctx.beginPath();
        ctx.moveTo(corners[0].x, corners[0].y);
        for (let i = 1; i < 6; i++) ctx.lineTo(corners[i].x, corners[i].y);
        ctx.closePath();

        // 填充
        ctx.fillStyle = TERRAIN_FILL[cell.terrain_name] || FALLBACK_FILL;
        ctx.fill();

        // 真空格边框（占领阶段已删除）
        // 选中格边框（琥珀色）
        const isSel = selQ === cell.q && selR === cell.r;
        // 悬浮格
        const isHov = hoveredHex && hoveredHex.c === cell.q && hoveredHex.r === cell.r;

        if (isSel) {
            ctx.strokeStyle = '#d4a843'; ctx.lineWidth = 2.5;
        } else {
            ctx.strokeStyle = TERRAIN_STROKE[cell.terrain_name] || FALLBACK_STROKE;
            ctx.lineWidth = 1;
        }
        ctx.stroke();

        // 可达范围半透明覆层
        if (cachedReachable && cachedReachable.has(cell.q + ',' + cell.r)) {
            ctx.fillStyle = 'rgba(80, 168, 104, 0.25)';
            ctx.fill();
        }

        // 悬浮虚线框
        if (isHov && !isSel) {
            ctx.save();
            ctx.setLineDash([4, 4]);
            ctx.strokeStyle = 'rgba(255,255,255,0.3)';
            ctx.lineWidth = 1;
            ctx.stroke();
            ctx.setLineDash([]);
            ctx.restore();
        }
    }

    // 3. 动画矢量箭头
    if (animPathLine && animT < 1) {
        ctx.save();
        ctx.setLineDash([6, 4]);
        ctx.strokeStyle = 'rgba(255,200,60,0.75)';
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(animPathLine.from.x, animPathLine.from.y);
        ctx.lineTo(animPathLine.to.x, animPathLine.to.y);
        ctx.stroke();
        ctx.setLineDash([]);
        const dx = animPathLine.to.x - animPathLine.from.x;
        const dy = animPathLine.to.y - animPathLine.from.y;
        const d  = Math.hypot(dx, dy) || 1;
        const nx = dx / d, ny = dy / d;
        const ax = animPathLine.to.x - nx * 15;
        const ay = animPathLine.to.y - ny * 15;
        ctx.fillStyle = 'rgba(255,200,60,0.85)';
        ctx.beginPath();
        ctx.moveTo(animPathLine.to.x, animPathLine.to.y);
        ctx.lineTo(ax - ny * 7, ay + nx * 7);
        ctx.lineTo(ax + ny * 7, ay - nx * 7);
        ctx.closePath();
        ctx.fill();
        ctx.restore();
    }

    // 4. 选中十字准星
    if (selQ != null && selR != null) {
        const sp = hexToPixel(selQ, selR);
        ctx.strokeStyle = 'rgba(255,255,100,0.4)';
        ctx.lineWidth = 1;
        const cr = SIZE * scale * 0.6;
        ctx.beginPath(); ctx.moveTo(sp.x - cr, sp.y); ctx.lineTo(sp.x + cr, sp.y); ctx.stroke();
        ctx.beginPath(); ctx.moveTo(sp.x, sp.y - cr); ctx.lineTo(sp.x, sp.y + cr); ctx.stroke();
    }

    // 5. 算子层（堆叠偏移 + 选中置顶）
    const visited = {};
    let selectedUnitObj = null;
    let selectedKey = '';

    for (const u of state.units) {
        const key = u.q + ',' + u.r;

        // 选中单位：跳过渲染，留到循环末尾置顶绘制
        if (u.is_alive && localSelectedUnitId === u.unit_id) {
            selectedUnitObj = u;
            selectedKey = key;
            continue;
        }

        let pos;
        if (animUnitId === u.unit_id && animT < 1) {
            const t = Math.min(1, animT);
            const ease = t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
            pos = { x: animFrom.x + (animTo.x - animFrom.x) * ease,
                    y: animFrom.y + (animTo.y - animFrom.y) * ease };
        } else if (animUnitId === u.unit_id && animT >= 1) {
            pos = animTo; animUnitId = null; animPathLine = null;
        } else {
            pos = hexToPixel(u.q, u.r);
        }

        if (!u.is_alive) {
            renderChip(u, pos.x, pos.y, 0.4);
            continue;
        }

        // 存活单位：按 visited 计数偏移，同格后画的向后偏移 10px
        const stackIdx = visited[key] || 0;
        visited[key] = stackIdx + 1;
        const offsetVal = stackIdx * 10 * scale;
        pos.x += offsetVal;
        pos.y += offsetVal;

        renderChip(u, pos.x, pos.y, 1.0);
    }

    // 选中单位置顶绘制
    // 偏移 = 同格其他已渲染单位数 × 10（保证选中单位画在所有同格单位之上）
    if (selectedUnitObj) {
        const base = hexToPixel(selectedUnitObj.q, selectedUnitObj.r);
        const cellVisited = visited[selectedKey] || 0;  // 同格其他人已画了几个
        const toOff = cellVisited * 10 * scale;

        let offset;
        if (stackAnimUnitId === selectedUnitObj.unit_id && stackAnimT < 1) {
            const fromOff = stackAnimFromOffset;
            const ease = stackAnimT < 0.5
                ? 2 * stackAnimT * stackAnimT
                : 1 - Math.pow(-2 * stackAnimT + 2, 2) / 2;
            offset = fromOff + (toOff - fromOff) * ease;
        } else {
            offset = toOff;
        }
        renderChip(selectedUnitObj, base.x + offset, base.y + offset, 1.0);
    }

    // 动画步进
    if (animUnitId && animT < 1) { animT += 0.04; dirty = true; }
    // 切牌动画步进（比移动快一倍，0.2s 完成）
    if (stackAnimUnitId && stackAnimT < 1) { stackAnimT += 0.08; dirty = true; }

    // 6. SOLO 标识 + 指南针（右上角固定）
    ctx.save();
    ctx.fillStyle = 'rgba(255,255,255,0.22)';
    ctx.font = 'bold 12px sans-serif';
    ctx.textAlign = 'right';
    ctx.textBaseline = 'top';
    const soloLabel = 'W →  SOLO';
    ctx.fillText(soloLabel, w - 16, 12);
    ctx.restore();

    // 7. 连接状态遮罩
    if (connectionState !== CS.ACTIVE) {
        ctx.save();
        ctx.fillStyle = 'rgba(0,0,0,0.72)';
        ctx.fillRect(0, 0, w, h);
        ctx.fillStyle = '#d4a843';
        ctx.font = 'bold 22px sans-serif';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        let txt;
        if      (connectionState === CS.CONNECTING) txt = `正在连接服务器… (${connectingRetries}/${RETRY_DELAYS.length})`;
        else if (connectionState === CS.FAILED)     txt = '服务器无响应，请重启服务';
        else if (connectionState === CS.OFFLINE)    txt = '连接中断，重连中…';
        ctx.fillText(txt, w / 2, h / 2);
        ctx.restore();
    }
}

/** 单帧入口：脏标记驱动 */
function frame() {
    if (dirty) { dirty = false; try { drawEverything(); } catch (e) { console.error('[render]', e); } }
    requestAnimationFrame(frame);
}

/**
 * 算子芯片渲染（零旋转，文字永远正立）
 * 视觉状态来源全部是本地变量
 */
function renderChip(unit, cx, cy, alpha) {
    const chipW = 44 * scale, chipH = 28 * scale, chipR = 6 * scale;
    const hw = chipW / 2, hh = chipH / 2;

    // 判断各项视觉状态（本地状态优先）
    const isSel = localSelectedUnitId === unit.unit_id;

    // ATTACK 阶段：查找该单位在哪个进攻组中
    let isAttacker = false, isDefender = false, groupNum = -1;
    for (let gi = 0; gi < attackGroups.length; gi++) {
        const g = attackGroups[gi];
        if (g.defenderId === unit.unit_id) {
            isDefender = true;
            groupNum = gi + 1;
        }
        if (g.attackerIds.includes(unit.unit_id)) {
            isAttacker = true;
            groupNum = gi + 1;
        }
    }

    // 发光颜色优先级：防御目标 > 围攻 > 选中
    let glow;
    if (isDefender)      glow = '#ff4444';
    else if (isAttacker) glow = '#44cc44';
    else if (isSel)      glow = '#d4a843';
    else                 glow = (unit.team === 'RED' ? '#d05050' : '#5090d0');

    const glowBlur = (isSel || isAttacker || isDefender) ? 8 : 3;
    const lineW    = (isSel || isAttacker || isDefender) ? 2.5 : 1.5;

    ctx.save();
    ctx.globalAlpha = alpha;
    ctx.translate(cx, cy);

    // 圆角芯片本体
    ctx.shadowColor = glow;
    ctx.shadowBlur = glowBlur;
    ctx.beginPath();
    ctx.moveTo(-hw + chipR, -hh);
    ctx.lineTo( hw - chipR, -hh);
    ctx.quadraticCurveTo(hw, -hh, hw, -hh + chipR);
    ctx.lineTo( hw,  hh - chipR);
    ctx.quadraticCurveTo(hw,  hh,  hw - chipR,  hh);
    ctx.lineTo(-hw + chipR,  hh);
    ctx.quadraticCurveTo(-hw,  hh, -hw,  hh - chipR);
    ctx.lineTo(-hw, -hh + chipR);
    ctx.quadraticCurveTo(-hw, -hh, -hw + chipR, -hh);
    ctx.closePath();
    ctx.fillStyle = 'rgba(18,20,28,0.92)';
    ctx.fill();

    // 边框
    ctx.shadowBlur = 0;
    ctx.strokeStyle = glow;
    ctx.lineWidth = lineW;
    ctx.stroke();
    ctx.shadowColor = 'transparent';

    // 兵力徽章（顶部居中）
    const bR = 7 * scale, bY = -hh - bR - 2 * scale;
    ctx.fillStyle = unit.team === 'RED' ? '#6b1a1a' : '#1a3a6b';
    ctx.beginPath(); ctx.arc(0, bY, bR, 0, Math.PI * 2); ctx.fill();
    ctx.strokeStyle = unit.team === 'RED' ? '#d05050' : '#5090d0';
    ctx.lineWidth = 1; ctx.stroke();
    ctx.fillStyle = '#fff';
    ctx.font = `bold ${Math.max(8, 9 * scale)}px monospace`;
    ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
    ctx.fillText(String(unit.steps), 0, bY);

    // 名称（芯片内顶部）
    const sn = unit.name.length > 5 ? unit.name.slice(0, 5) : unit.name;
    ctx.fillStyle = '#e0e0e8';
    ctx.font = `bold ${Math.max(7, 9 * scale)}px sans-serif`;
    ctx.textAlign = 'center'; ctx.textBaseline = 'top';
    ctx.fillText(sn, 0, -hh + 3 * scale);

    // 攻防移（芯片内底部）
    ctx.fillStyle = '#ccc';
    ctx.font = `${Math.max(7, 9 * scale)}px monospace`;
    ctx.textAlign = 'center'; ctx.textBaseline = 'bottom';
    ctx.fillText(`${unit.attack}|${unit.defense}|${unit.movement}`, 0, hh - 3 * scale);

    // 机动余量（芯片下方）
    ctx.fillStyle = 'rgba(255,255,255,0.35)';
    ctx.font = `${Math.max(6, 7 * scale)}px sans-serif`;
    ctx.textBaseline = 'top';
    ctx.fillText(`机动:${unit.movement_remaining.toFixed(0)}`, 0, hh + 3 * scale);

    // ★ 进攻组编号徽章（左侧，圆形数字）
    if (groupNum > 0 && (isAttacker || isDefender)) {
        const nx = -hw - 9 * scale;
        const ny = 0;
        const nr = 8 * scale;
        // 背景：攻击方绿色，防守方红色
        ctx.fillStyle = isDefender ? '#aa3333' : '#338833';
        ctx.beginPath(); ctx.arc(nx, ny, nr, 0, Math.PI * 2); ctx.fill();
        ctx.strokeStyle = isDefender ? '#ff6666' : '#66dd66';
        ctx.lineWidth = 1.5; ctx.stroke();
        ctx.fillStyle = '#fff';
        ctx.font = `bold ${Math.max(8, 10 * scale)}px sans-serif`;
        ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
        ctx.fillText(String(groupNum), nx, ny);
    }

    // ★ 取消按钮（右侧，仅对已选中/已加入进攻的单位显示）
    if ((isAttacker || isDefender || isSel) && state.game_state.phase !== 'COMBAT_RESOLUTION') {
        const xx = hw + 9 * scale;
        const xy = 0;
        const xr = 7 * scale;
        // 红底白X
        ctx.fillStyle = 'rgba(180,40,40,0.85)';
        ctx.beginPath(); ctx.arc(xx, xy, xr, 0, Math.PI * 2); ctx.fill();
        ctx.strokeStyle = '#ff8888';
        ctx.lineWidth = 1; ctx.stroke();
        // X 符号
        ctx.strokeStyle = '#fff';
        ctx.lineWidth = 1.5;
        const xs = 3.5 * scale;
        ctx.beginPath();
        ctx.moveTo(xx - xs, xy - xs); ctx.lineTo(xx + xs, xy + xs);
        ctx.moveTo(xx + xs, xy - xs); ctx.lineTo(xx - xs, xy + xs);
        ctx.stroke();

        // 注册点击目标
        chipClickTargets.push({
            unitId: unit.unit_id,
            isAttacker, isDefender, isSel,
            x: cx + xx, y: cy + xy, r: xr + 3,
        });
    }

    ctx.restore();
}

// ============================================================================
// 第四章：交互（零逆旋转映射）
// ============================================================================

/** 边界校验：hex 是否在 state.map 内 */
function onMap(c, r) {
    if (!state || !state.map) return false;
    return state.map.some(cell => cell.q === c && cell.r === r);
}

/** 清空所有本地选中状态 */
function clearLocalSelection() {
    localSelectedUnitId = null;
    attackGroups = [];
    currentGroupIdx = -1;
    cachedReachable = null;
    stackAnimUnitId = null;  // 清除切牌动画
    dirty = true;
}

// 触发切牌动画：选中单位从原位置平滑滑到同格顶端
function triggerStackAnim(unitId) {
    if (!unitId || !state) { stackAnimUnitId = null; return; }
    const u = state.units.find(x => x.unit_id === unitId);
    if (!u || !u.is_alive) { stackAnimUnitId = null; return; }

    // 计算：如果这个单位"正常参与 visited 渲染"会在什么偏移位置
    // 同格其他单位数 = 从动画偏移量反推 "from"
    let countBefore = 0;
    let totalInCell = 0;
    for (const ou of state.units) {
        if (!ou.is_alive) continue;
        if (ou.q === u.q && ou.r === u.r) {
            totalInCell++;
            if (ou.unit_id !== u.unit_id) countBefore++;
            else break; // 找到自己了
        }
    }

    const fromOff = countBefore * 10 * scale;
    const toOff = (totalInCell - 1) * 10 * scale; // 顶层 = 同格总数-1

    if (fromOff < toOff) {
        stackAnimUnitId = unitId;
        stackAnimFromOffset = fromOff;
        stackAnimToOffset = toOff;
        stackAnimT = 0;
    } else {
        stackAnimUnitId = null; // 已在顶层，无需动画
    }
    dirty = true;
}

async function onClick(hex) {
    if (connectionState !== CS.ACTIVE) {
        if (connectionState === CS.OFFLINE) await initConnection();
        return;
    }
    if (!onMap(hex.c, hex.r)) return;
    if (!state) return;

    const gs    = state.game_state;
    const phase = gs.phase;
    const team  = gs.team;
    const unitsHere = state.units.filter(u => u.q === hex.c && u.r === hex.r && u.is_alive);
    const ownHere   = unitsHere.filter(u => u.team === team);
    const enemyHere = unitsHere.filter(u => u.team !== team);

    // ── MOVE 阶段 ────────────────────────────────────────────
    if (phase === 'MOVE') {
        // 优先检查：如果当前已经选定单位，且点击的格子在可达范围内，则优先移动（即允许堆叠移动到友军上）
        if (localSelectedUnitId && cachedReachable && cachedReachable.has(hex.c + ',' + hex.r)) {
            await apiMove(localSelectedUnitId, hex.c, hex.r);
            return;
        }
        // 否则，点击己方格子时触发选中与多堆叠循环选择
        if (ownHere.length > 0) {
            const selIdx = ownHere.findIndex(u => u.unit_id === localSelectedUnitId);
            if (selIdx >= 0) {
                if (selIdx === ownHere.length - 1) {
                    // 循环到最后一个后取消选中
                    localSelectedUnitId = null;
                    cachedReachable = null;
                    stackAnimUnitId = null;
                } else {
                    localSelectedUnitId = ownHere[selIdx + 1].unit_id;
                    refreshReachable();
                    triggerStackAnim(localSelectedUnitId);
                }
            } else {
                localSelectedUnitId = ownHere[0].unit_id;
                refreshReachable();
                triggerStackAnim(localSelectedUnitId);
            }
            dirty = true;
            return;
        }
        localSelectedUnitId = null;
        cachedReachable = null;
        stackAnimUnitId = null;
        dirty = true;
        return;
    }

    // ── ATTACK 阶段（多目标进攻组编辑） ──────────────────────
    if (phase === 'ATTACK') {
        // 点击敌方单位 → 新建或在叠放的敌军中循环切换目标
        if (enemyHere.length > 0) {
            let defIdx = -1;
            if (currentGroupIdx >= 0 && currentGroupIdx < attackGroups.length) {
                const currentDefenderId = attackGroups[currentGroupIdx].defenderId;
                defIdx = enemyHere.findIndex(e => e.unit_id === currentDefenderId);
            }

            if (defIdx >= 0) {
                // 循环切换到下一个叠放的敌方单位
                const nextDefIdx = (defIdx + 1) % enemyHere.length;
                const nextEnemy = enemyHere[nextDefIdx];
                const existIdx = attackGroups.findIndex(g => g.defenderId === nextEnemy.unit_id);
                if (existIdx >= 0) {
                    currentGroupIdx = existIdx;
                } else {
                    attackGroups.push({ defenderId: nextEnemy.unit_id, attackerIds: [] });
                    currentGroupIdx = attackGroups.length - 1;
                }
            } else {
                const e = enemyHere[0];
                const existIdx = attackGroups.findIndex(g => g.defenderId === e.unit_id);
                if (existIdx >= 0) {
                    currentGroupIdx = existIdx;
                } else {
                    attackGroups.push({ defenderId: e.unit_id, attackerIds: [] });
                    currentGroupIdx = attackGroups.length - 1;
                }
            }
            dirty = true;
            return;
        }
        // 点击己方单位 → 依次加入/退出当前进攻组
        if (currentGroupIdx >= 0 && ownHere.length > 0) {
            const grp = attackGroups[currentGroupIdx];
            const def = state.units.find(x => x.unit_id === grp.defenderId);
            if (def) {
                // 过滤出与目标相邻的己方单位，并按需加入/移出
                let toggledUnit = null;
                for (const u of ownHere) {
                    const dx = Math.abs(u.q - def.q);
                    const dy = Math.abs(u.r - def.r);
                    const adj = (dx === 1 && dy === 0) || (dx === 0 && dy === 1) || (dx === 1 && dy === 1);
                    if (adj && !grp.attackerIds.includes(u.unit_id)) {
                        // 检查该单位是否已在其他组中
                        let inOther = false;
                        for (let gi = 0; gi < attackGroups.length; gi++) {
                            if (gi !== currentGroupIdx && attackGroups[gi].attackerIds.includes(u.unit_id)) {
                                inOther = true;
                                break;
                            }
                        }
                        if (!inOther) {
                            toggledUnit = u;
                            break;
                        }
                    }
                }

                if (toggledUnit) {
                    grp.attackerIds.push(toggledUnit.unit_id);
                } else {
                    // 如果所有相邻的己方都在本组了，则移出最后一个
                    const inThisGroup = ownHere.filter(u => grp.attackerIds.includes(u.unit_id));
                    if (inThisGroup.length > 0) {
                        const toRemove = inThisGroup[inThisGroup.length - 1];
                        const idx = grp.attackerIds.indexOf(toRemove.unit_id);
                        grp.attackerIds.splice(idx, 1);
                    }
                }
            }
            dirty = true;
            return;
        }
        // 点击空格 → 取消所有选中
        if (!ownHere.length && !enemyHere.length) {
            attackGroups = [];
            currentGroupIdx = -1;
            dirty = true;
        }
        return;
    }

    // ── 其他阶段 → 仅清除选中 ─────────────────────────────────
    clearLocalSelection();
}

// ── 画布尺寸自适应 ───────────────────────────────────────────────────────
function resize() {
    canvas.width  = canvas.parentElement.clientWidth;
    canvas.height = canvas.parentElement.clientHeight;
    dirty = true;
}
window.addEventListener('resize', resize);

function centerMap() {
    if (!state || !state.map.length) return;
    let sx = 0, sy = 0;
    for (const c of state.map) {
        const p = hexToPixel(c.q, c.r);
        // 还原未缩放值
        const px = (p.x - offsetX) / scale;
        const py = (p.y - offsetY) / scale;
        sx += px; sy += py;
    }
    offsetX = canvas.width / 2  - sx / state.map.length * scale;
    offsetY = canvas.height / 2 - sy / state.map.length * scale;
}

// ── 滚轮缩放 ─────────────────────────────────────────────────────────────
canvas.addEventListener('wheel', e => {
    e.preventDefault();
    const oldS = scale;
    scale *= e.deltaY < 0 ? 1.1 : 0.9;
    scale = Math.max(0.4, Math.min(3.0, scale));
    const r = canvas.getBoundingClientRect();
    const mx = e.clientX - r.left, my = e.clientY - r.top;
    offsetX = mx - (mx - offsetX) * (scale / oldS);
    offsetY = my - (my - offsetY) * (scale / oldS);
    dirty = true;
}, { passive: false });

// ── 拖拽平移 ─────────────────────────────────────────────────────────────
let panning = false, panSX = 0, panSY = 0;
canvas.addEventListener('mousedown', e => {
    if (e.button === 1 || e.button === 2) { e.preventDefault(); panning = true; panSX = e.clientX; panSY = e.clientY; }
});
canvas.addEventListener('mousemove', e => {
    if (panning) {
        offsetX += e.clientX - panSX; offsetY += e.clientY - panSY;
        panSX = e.clientX; panSY = e.clientY; dirty = true; return;
    }
    const r = canvas.getBoundingClientRect();
    const mx = e.clientX - r.left, my = e.clientY - r.top;
    const h = pixelToHex(mx, my);
    const k = h.c + ',' + h.r;
    if (k !== lastHoveredKey) { lastHoveredKey = k; hoveredHex = h; dirty = true; }
    const el = document.getElementById('sb-coord');
    if (el) el.textContent = `坐标: (${h.c}, ${h.r})`;
});
canvas.addEventListener('mouseup', () => { panning = false; });
canvas.addEventListener('mouseleave', () => { hoveredHex = null; lastHoveredKey = null; panning = false; dirty = true; });
canvas.addEventListener('contextmenu', e => e.preventDefault());

// ── 左键点击 ─────────────────────────────────────────────────────────────
canvas.addEventListener('click', async e => {
    if (e.button !== 0) return;
    const rect = canvas.getBoundingClientRect();
    const mx = e.clientX - rect.left, my = e.clientY - rect.top;

    // ★ 优先检测取消按钮点击（X 圆形按钮）★
    let _hitCancel = false;
    for (const target of chipClickTargets) {
        const dx = mx - target.x, dy = my - target.y;
        if (Math.hypot(dx, dy) <= target.r) {
            _hitCancel = true;
            // 命中取消按钮
            if (target.isDefender) {
                // 点击防守方的X → 删除整个进攻组
                const gi = attackGroups.findIndex(g => g.defenderId === target.unitId);
                if (gi >= 0) {
                    attackGroups.splice(gi, 1);
                    if (currentGroupIdx >= attackGroups.length) {
                        currentGroupIdx = attackGroups.length - 1;
                    }
                    dirty = true;
                }
            } else if (target.isAttacker) {
                // 点击攻击方的X → 从其所在组移除
                for (const g of attackGroups) {
                    const oi = g.attackerIds.indexOf(target.unitId);
                    if (oi >= 0) { g.attackerIds.splice(oi, 1); break; }
                }
                dirty = true;
            } else if (target.isSel) {
                // MOVE 阶段选中的 X → 取消选中
                localSelectedUnitId = null;
                cachedReachable = null;
                stackAnimUnitId = null;
                dirty = true;
            }
            break;  // 命中取消按钮，不再检测后续目标
        }
    }

    if (!_hitCancel) {
        const hex = pixelToHex(mx, my);
        try { await onClick(hex); } catch (ex) { console.error('[click]', ex); }
    }

    // ★ 本地选中/进攻组状态可能已变化，刷新按钮可用性 ★
    //    （updateUI 在 API 调用内部也会调用，这里补充纯本地交互后的刷新）
    updateUI();
});

// ============================================================================
// 第五章：API 通信层
// ============================================================================

async function postAction(path, body = {}) {
    try {
        const res = await Promise.race([
            fetch(API + path, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body)
            }),
            new Promise((_, rj) => setTimeout(() => rj(new Error('timeout')), 4000))
        ]);
        return await res.json();
    } catch (e) {
        console.error('[API]', path, e);
        connectionState = CS.OFFLINE;
        return { success: false, message: String(e) };
    }
}

// ── 连接初始化（指数退避）────────────────────────────────────────────────
async function initConnection() {
    connectionState = CS.CONNECTING; connectingRetries = 0; dirty = true;
    for (let i = 0; i < RETRY_DELAYS.length; i++) {
        try {
            const res = await fetch(API + '/api/state');
            if (res.ok) {
                state = await res.json();
                connectionState = CS.ACTIVE; offlineCount = 0;
                updateUI(); dirty = true; centerMap(); startPolling();
                return;
            }
        } catch (e) { /* retry */ }
        connectingRetries = i + 1; dirty = true;
        await new Promise(r => setTimeout(r, RETRY_DELAYS[i]));
    }
    connectionState = CS.FAILED; dirty = true;
}

function handleFetchFailure() {
    if (connectionState === CS.ACTIVE) { connectionState = CS.OFFLINE; offlineCount = 1; }
    else if (connectionState === CS.OFFLINE) { offlineCount++; if (offlineCount >= 3) connectionState = CS.FAILED; }
    dirty = true;
}

function handleFetchSuccess() {
    if (connectionState !== CS.ACTIVE) { connectionState = CS.ACTIVE; offlineCount = 0; }
}

async function refreshState() {
    try {
        const res = await fetch(API + '/api/state');
        if (!res.ok) { handleFetchFailure(); return; }
        const text = await res.text();
        handleFetchSuccess();
        if (text !== lastStateJson) {
            lastStateJson = text;
            state = JSON.parse(text);
            updateUI();
            dirty = true;
        }
    } catch (e) { handleFetchFailure(); }
}

function startPolling() {
    if (pollTimer) clearInterval(pollTimer);
    pollTimer = setInterval(refreshState, 500);
}

// ── 具体 API 方法 ───────────────────────────────────────────────────────

async function apiMove(unitId, q, r) {
    const unit = state.units.find(u => u.unit_id === unitId);
    if (!unit) return;
    // 动画
    animUnitId = unitId;
    animFrom   = hexToPixel(unit.q, unit.r);
    animTo     = hexToPixel(q, r);
    animPathLine = { from: animFrom, to: animTo };
    animT = 0;

    const res = await postAction('/api/action/move', { unit_id: unitId, q, r });
    if (res.state) { state = res.state; lastStateJson = JSON.stringify(res.state); }
    localSelectedUnitId = null;
    cachedReachable = null;
    stackAnimUnitId = null;
    updateUI();
    dirty = true;

    setTimeout(() => refreshState(), 250);
    return res;
}

async function apiAttack() {
    // 多目标总攻：把所有进攻组发给服务器
    const attacks = attackGroups
        .filter(g => g.attackerIds.length > 0)  // 只发有攻击方的组
        .map(g => ({ attacker_ids: g.attackerIds, defender_id: g.defenderId }));
    if (attacks.length === 0) return;
    const res = await postAction('/api/action/attack', { attacks });
    if (res.state) { state = res.state; lastStateJson = JSON.stringify(res.state); }
    attackGroups = [];
    currentGroupIdx = -1;
    cachedReachable = null;
    updateUI();
    dirty = true;
    return res;
}

async function apiEndPhase() {
    const res = await postAction('/api/action/end-phase', {});
    if (res.state) { state = res.state; lastStateJson = JSON.stringify(res.state); }
    attackGroups = [];
    currentGroupIdx = -1;
    localSelectedUnitId = null;
    cachedReachable = null;
    stackAnimUnitId = null;
    updateUI();
    dirty = true;
    return res;
}

async function apiReset() {
    const logEl = document.getElementById('log-content');
    if (logEl) logEl.innerHTML = '';
    const res = await postAction('/api/action/reset', {});
    if (res.state) { state = res.state; lastStateJson = JSON.stringify(res.state); }
    clearLocalSelection();
    updateUI();
    dirty = true;
    return res;
}

// ── 存读档 API ────────────────────────────────────────────────────────────

async function apiGetSaves() {
    try {
        const res = await fetch(API + '/api/saves');
        if (!res.ok) return { success: false, saves: [], message: `HTTP ${res.status}` };
        return await res.json();
    } catch (e) {
        console.error('[API] /api/saves', e);
        return { success: false, saves: [], message: String(e) };
    }
}

async function apiSave(saveName, description = '') {
    return await postAction('/api/save', { save_name: saveName, description });
}

async function apiLoad(filename) {
    return await postAction('/api/load', { filename });
}

async function apiSwitchScenario(filename) {
    return await postAction('/api/switch-scenario', { filename });
}

// ── 选剧本（游戏端切换 .wqs 初设）─────────────────────────────────────────
// 战前读取剧本：从服务器列出所有可用 .wqs 初设，点击即加载；
// 同时保留"上传本地剧本"入口。
async function openScenarioModal() {
    if (connectionState !== CS.ACTIVE) {
        openModal('📜 选剧本', '<div class="save-empty">⚠ 引擎未连接，无法读取剧本列表</div>');
        return;
    }
    openModal('📜 选剧本', '<div class="save-empty">正在读取剧本列表……</div>');
    let data;
    try {
        const res = await fetch(API + '/api/scenarios');
        data = await res.json();
    } catch (e) {
        openModal('📜 选剧本', `<div class="save-empty">✗ 读取剧本列表失败：${e.message}</div>`);
        return;
    }
    if (!data.success) {
        openModal('📜 选剧本', `<div class="save-empty">✗ 读取失败：${data.message || ''}</div>`);
        return;
    }
    const scenarios = data.scenarios || [];
    if (scenarios.length === 0) {
        const body = `<div class="save-empty">服务器上暂无可用剧本<br>可上传本地 .wqs 文件</div>
            <div class="form-actions" style="margin-top:12px">
                <button id="modal-upload-scenario" class="btn gold">📤 上传本地剧本</button>
                <button id="modal-cancel-scenario" class="btn">取消</button>
            </div>`;
        openModal('📜 选剧本', body);
        document.getElementById('modal-cancel-scenario').addEventListener('click', closeModal);
        document.getElementById('modal-upload-scenario').addEventListener('click', () => $('file-scenario').click());
        return;
    }
    // 按剧本名排序
    scenarios.sort((a, b) => (a.scenario_name || a.filename || '').localeCompare(
        b.scenario_name || b.filename || '', 'zh'));
    const currentId = (state.scenario && state.scenario.scenario_id) || '';
    const itemsHtml = scenarios.map(s => {
        const isCurrent = currentId && s.scenario_id && s.scenario_id === currentId;
        const desc = s.description ? `<span class="save-sub">${s.description}</span>` : '';
        return `
        <div class="save-item ${isCurrent ? 'save-item-current' : ''}" data-filename="${s.filename}">
            <div class="save-meta">
                <span class="save-name">${s.scenario_name || s.filename}${isCurrent ? '  ✓当前' : ''}</span>
                <span class="save-sub">${s.scenario_id || '?'} · ${s.map_cells}格 · ${s.unit_count}单位 · ${formatBytes(s.size_bytes || 0)}</span>
                ${desc}
            </div>
            <button class="save-load-btn" ${isCurrent ? 'disabled' : ''}>${isCurrent ? '当前' : '读取'}</button>
        </div>`;
    }).join('');
    const body = `<div class="save-list">${itemsHtml}</div>
        <div class="form-actions" style="margin-top:12px">
            <button id="modal-upload-scenario" class="btn">📤 上传本地剧本</button>
            <button id="modal-cancel-scenario" class="btn">取消</button>
        </div>
        <div id="modal-status" class="modal-status"></div>`;
    openModal('📜 选剧本', body);
    document.getElementById('modal-cancel-scenario').addEventListener('click', closeModal);
    document.getElementById('modal-upload-scenario').addEventListener('click', () => $('file-scenario').click());
    // 绑定每个剧本项的加载按钮
    document.querySelectorAll('.save-item').forEach(item => {
        const filename = item.dataset.filename;
        const btn = item.querySelector('.save-load-btn');
        if (btn.disabled) return;
        const doLoad = async () => {
            btn.disabled = true;
            btn.textContent = '加载中…';
            setModalStatus(`正在加载剧本：${filename} ……`, true);
            const res = await apiSwitchScenario(filename);
            if (res.success) {
                if (res.state) { state = res.state; lastStateJson = JSON.stringify(res.state); }
                clearLocalSelection();
                updateUI();
                dirty = true;
                centerMap();
                setModalStatus(`✔ 已加载剧本：${filename}`, true);
                setTimeout(closeModal, 800);
            } else {
                btn.disabled = false;
                btn.textContent = '读取';
                setModalStatus(`✗ ${res.message || '加载失败'}`, false);
            }
        };
        btn.addEventListener('click', doLoad);
        item.addEventListener('click', (e) => {
            if (e.target !== btn) doLoad();
        });
    });
}

$('file-scenario').addEventListener('change', async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    try {
        const text = await file.text();
        const scenario = JSON.parse(text);
        const res = await postAction('/api/upload-scenario', {
            filename: file.name,
            scenario: scenario
        });
        if (res.success) {
            if (res.state) { state = res.state; lastStateJson = JSON.stringify(res.state); }
            clearLocalSelection();
            updateUI();
            dirty = true;
            centerMap();
            closeModal();
        } else {
            setModalStatus(`✗ ${res.message || '读取剧本失败'}`, false);
        }
    } catch (err) {
        setModalStatus(`✗ 读取剧本文件失败：${err.message}`, false);
    }
    e.target.value = '';
});

// ── 浮层交互（存档/读档） ─────────────────────────────────────────────────

function openLoadModal() {
    $('file-save').click();
}

$('file-save').addEventListener('change', async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    try {
        const text = await file.text();
        const save = JSON.parse(text);
        const res = await postAction('/api/upload-save', { 
            filename: file.name,
            save: save 
        });
        if (res.success) {
            if (res.state) { state = res.state; lastStateJson = JSON.stringify(res.state); }
            clearLocalSelection();
            updateUI();
            dirty = true;
        } else {
            alert('加载存档失败: ' + (res.message || ''));
        }
    } catch (err) {
        alert('读取存档文件失败: ' + err.message);
    }
    e.target.value = '';
});

function openModal(title, bodyHtml) {
    const overlay = document.getElementById('modal-overlay');
    document.getElementById('modal-title').textContent = title;
    document.getElementById('modal-body').innerHTML = bodyHtml;
    overlay.style.display = 'flex';
}

function closeModal() {
    document.getElementById('modal-overlay').style.display = 'none';
}

function setModalStatus(text, isOk) {
    const el = document.getElementById('modal-status');
    if (!el) return;
    el.textContent = text;
    el.className = 'modal-status ' + (isOk ? 'ok' : 'err');
}

function formatBytes(n) {
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    return (n / 1024 / 1024).toFixed(2) + ' MB';
}

function formatTime(iso) {
    if (!iso) return '—';
    // iso 形如 2026-07-04T22:58:00
    const m = iso.match(/(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/);
    return m ? `${m[3]}-${m[2]}-${m[1].slice(2)} ${m[4]}:${m[5]}` : iso;
}

async function openSaveModal() {
    if (connectionState !== CS.ACTIVE) {
        openModal('💾 存档', '<div class="save-empty">⚠ 引擎未连接，无法存档</div>');
        return;
    }
    const defName = `第${state.game_state.turn}回合_${state.game_state.team}_${state.game_state.phase}`;
    const body = `
        <div class="save-form">
            <label class="field-label">存档名称 <span class="field-hint">（中文/英文/数字/下划线/连字符，≤40字）</span></label>
            <input id="save-name-input" type="text" maxlength="40"
                   placeholder="例如：第3回合_红方移动后"
                   value="${defName}">
            <label class="field-label">备注 <span class="field-hint">（可选）</span></label>
            <input id="save-desc-input" type="text" maxlength="80" placeholder="简短描述当前局势">
            <div class="form-actions">
                <button id="modal-confirm-save" class="btn gold">💾 确认存档</button>
                <button id="modal-cancel-save" class="btn">取消</button>
            </div>
            <div id="modal-status" class="modal-status"></div>
        </div>`;
    openModal('💾 存档', body);
    document.getElementById('modal-cancel-save').addEventListener('click', closeModal);
    document.getElementById('modal-confirm-save').addEventListener('click', async () => {
        const name = document.getElementById('save-name-input').value.trim();
        const desc = document.getElementById('save-desc-input').value.trim();
        if (!name) { setModalStatus('请输入存档名称', false); return; }
        setModalStatus('正在保存……', true);
        const res = await apiSave(name, desc);
        if (res.success) {
            setModalStatus(`✔ 已保存：${res.filename}`, true);
            setTimeout(closeModal, 900);
        } else {
            setModalStatus(`✗ ${res.message || '保存失败'}`, false);
        }
    });
}

async function openLoadModal() {
    if (connectionState !== CS.ACTIVE) {
        openModal('📂 读档', '<div class="save-empty">⚠ 引擎未连接，无法读档</div>');
        return;
    }
    openModal('📂 读档', '<div class="save-empty">正在读取存档列表……</div>');
    const data = await apiGetSaves();
    if (!data.success) {
        openModal('📂 读档', `<div class="save-empty">✗ 读取失败：${data.message || ''}</div>`);
        return;
    }
    const saves = data.saves || [];
    if (saves.length === 0) {
        openModal('📂 读档', '<div class="save-empty">尚无存档记录</div>');
        return;
    }
    // 按修改时间倒序（最新的在前）
    saves.sort((a, b) => (b.mtime || 0) - (a.mtime || 0));
    const currentId = (state.scenario && state.scenario.scenario_id) || '';
    const itemsHtml = saves.map(s => {
        // 身份代码不匹配时标记为禁用 + 视觉提示
        const matches = currentId && s.scenario_id && s.scenario_id === currentId;
        const orphan = !currentId || !s.scenario_id || !matches;
        return `
        <div class="save-item ${orphan ? 'save-item-orphan' : ''}" data-filename="${s.filename}">
            <div class="save-meta">
                <span class="save-name">${s.save_name || s.filename}</span>
                <span class="save-sub">${formatTime(s.saved_at)} · ${formatBytes(s.size_bytes || 0)} · ${s.scenario_id || '?'}${orphan ? ' ⚠' : ''}</span>
            </div>
            <button class="save-load-btn" ${orphan ? 'disabled' : ''}>${orphan ? '不可用' : '读取'}</button>
        </div>`;
    }).join('');
    const body = `<div class="save-list">${itemsHtml}</div>
                  <div id="modal-status" class="modal-status"></div>`;
    openModal('📂 读档', body);
    // 绑定每个存档项的加载按钮
    document.querySelectorAll('.save-item').forEach(item => {
        const filename = item.dataset.filename;
        const btn = item.querySelector('.save-load-btn');
        const doLoad = async () => {
            btn.disabled = true;
            btn.textContent = '加载中…';
            setModalStatus(`正在加载：${filename} ……`, true);
            const res = await apiLoad(filename);
            if (res.success) {
                if (res.state) { state = res.state; lastStateJson = JSON.stringify(res.state); }
                clearLocalSelection();
                updateUI();
                dirty = true;
                setModalStatus(`✔ 已加载：${filename}`, true);
                setTimeout(closeModal, 800);
            } else {
                btn.disabled = false;
                btn.textContent = '读取';
                setModalStatus(`✗ ${res.message || '加载失败'}`, false);
            }
        };
        btn.addEventListener('click', doLoad);
        item.addEventListener('click', (e) => {
            // 点击整行也触发，但避免按钮自身重复
            if (e.target !== btn) doLoad();
        });
    });
}

// ============================================================================
// 第六章：UI 更新
// ============================================================================

function updateUI() {
    if (!state) return;
    try {
        const gs = state.game_state;

        // 顶栏
        const t1 = document.getElementById('tb-turn');
        const t2 = document.getElementById('tb-team');
        const t3 = document.getElementById('tb-phase');
        const t4 = document.getElementById('tb-winner');
        const t5 = document.getElementById('tb-scenario');
        if (t1) t1.textContent = `回合: ${gs.turn}`;
        if (t2) { t2.textContent = `阵营: ${gs.team}`; t2.style.color = gs.team === 'RED' ? '#d05050' : '#5090d0'; }
        if (t3) t3.textContent = `阶段: ${gs.phase}`;
        if (t4) t4.textContent = gs.winner ? `★ ${gs.winner} 胜利！` : '';
        if (t5) {
            const sid = state.scenario && state.scenario.scenario_id;
            t5.textContent = sid ? `剧本: ${sid}` : '';
            t5.title = state.scenario
                ? `scenario_id: ${state.scenario.scenario_id || '(空)'}\nref: ${state.scenario.scenario_ref || '(空)'}`
                : '';
        }

        // 按钮
        const btnAssault = document.getElementById('btn-assault');
        const btnEndPhase = document.getElementById('btn-end-phase');
        const hasAttacks = attackGroups.some(g => g.attackerIds.length > 0);

        // "结束阶段" 一直显示 —— 点了就结束本阶段（进攻阶段点等于放弃进攻直接结束）
        if (btnEndPhase) btnEndPhase.style.display = 'block';

        // "确认总攻" 只在 ATTACK 阶段显示；未选任何进攻单位时灰化不可点
        if (btnAssault) {
            if (gs.phase === 'ATTACK') {
                btnAssault.style.display = 'block';
                if (hasAttacks) {
                    btnAssault.disabled = false;
                    btnAssault.classList.remove('btn-disabled');
                } else {
                    btnAssault.disabled = true;
                    btnAssault.classList.add('btn-disabled');
                }
            } else {
                btnAssault.style.display = 'none';
            }
        }

        // 算子详情
        const detail = document.getElementById('unit-detail');
        if (detail) {
            if (localSelectedUnitId) {
                const u = state.units.find(x => x.unit_id === localSelectedUnitId);
                if (u) {
                    detail.innerHTML = `<h3>算子详情</h3>
                        <b style="color:${u.team==='RED'?'#d05050':'#5090d0'}">${u.name}</b><br>
                        兵力: ${u.steps} | 攻: ${u.attack} | 防: ${u.defense}<br>
                        移动: ${u.movement} (余 ${u.movement_remaining})`;
                }
            } else if (currentGroupIdx >= 0 && attackGroups[currentGroupIdx]) {
                const g = attackGroups[currentGroupIdx];
                const d = state.units.find(x => x.unit_id === g.defenderId);
                if (d) {
                    detail.innerHTML = `<h3>第 ${currentGroupIdx+1} 组进攻</h3>
                        <b style="color:#d05050">⚔ ${d.name}</b><br>
                        兵力: ${d.steps} | 防: ${d.defense}<br>
                        围攻单位: ${g.attackerIds.length}`;
                }
            } else if (attackGroups.length > 0) {
                detail.innerHTML = `<h3>进攻计划</h3>
                    已布置 ${attackGroups.length} 组进攻<br>
                    <span style="color:#6a7080">点击敌方单位锁定新目标</span>`;
            } else {
                detail.innerHTML = '<h3>算子详情</h3><span style="color:#6a7080">点击单位查看</span>';
            }
        }

        // 提示
        const hints = document.getElementById('hints');
        if (hints) {
            if (gs.phase === 'MOVE') {
                hints.innerHTML = '<h3>提示</h3>点击己方单位选中，再点击高亮格移动';
            } else if (gs.phase === 'ATTACK') {
                if (currentGroupIdx >= 0 && attackGroups[currentGroupIdx]) {
                    hints.innerHTML = '<h3>提示</h3>点击相邻己方单位加入当前进攻组，点其他敌方单位新建进攻组，完成后点"确认总攻"';
                } else {
                    hints.innerHTML = '<h3>提示</h3>点击敌方单位锁定攻击目标';
                }
            } else {
                hints.innerHTML = '';
            }
        }

        // 战报日志
        if (state.logs && state.logs.length > 0) {
            const logEl = document.getElementById('log-content');
            if (logEl) {
                for (const line of state.logs) {
                    const div = document.createElement('div');
                    if (line.includes('[错误]') || line.includes('失败')) div.className = 'log-error';
                    else if (line.includes('[裁决]') || line.includes('[围歼]') || line.includes('[撤退]')) div.className = 'log-combat';
                    else if (line.includes('[行军]')) div.className = 'log-move';
                    div.textContent = line;
                    logEl.appendChild(div);
                }
                logEl.scrollTop = logEl.scrollHeight;
            }
            state.logs = [];
        }
    } catch (e) { console.error('[updateUI]', e); }
}

// ============================================================================
// 第七章：按钮绑定
// ============================================================================

function bind(id, fn) {
    const el = document.getElementById(id);
    if (el) el.addEventListener('click', fn);
}

bind('btn-end-phase', apiEndPhase);
bind('btn-assault',   apiAttack);
// 防止禁用态按钮被键盘/辅助技术触发
const _btnAssaultEl = document.getElementById('btn-assault');
if (_btnAssaultEl) {
    _btnAssaultEl.addEventListener('click', (e) => {
        if (_btnAssaultEl.disabled || _btnAssaultEl.classList.contains('btn-disabled')) {
            e.preventDefault();
            e.stopPropagation();
        }
    }, true);
}
bind('btn-reset', apiReset);
bind('btn-save', openSaveModal);
bind('btn-load', openLoadModal);
bind('btn-scenario', openScenarioModal);
document.getElementById('modal-close').addEventListener('click', closeModal);
document.getElementById('modal-overlay').addEventListener('click', (e) => {
    // 点击遮罩空白处关闭
    if (e.target.id === 'modal-overlay') closeModal();
});
document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeModal();
});

// ============================================================================
// 第八章：初始化
// ============================================================================

window.addEventListener('load', async () => {
    resize();
    requestAnimationFrame(frame);
    await initConnection();
});
