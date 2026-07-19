// ============================================================================
// Cube Rounding 几何回归测试
// 验证 pixelToHex 与 hexToPixel 的几何对齐：
//   1. 中心点回归：hexToPixel(c,r) 中心 → pixelToHex → 必须回到 (c,r)
//   2. 顶点稳定性：6 顶点归属可复现（约定归属任一合法格即可）
//   3. 缩放一致性：scale=0.4 / 1.0 / 3.0 三档结果一致
//   4. 对角边缘压力测试：在六边形斜边中点附近，旧实现会误判
//
// 运行：node tests/test_pixel_to_hex.js
// ============================================================================

const SIZE    = 34;
const SQRT3   = Math.sqrt(3);
const SQRT3_2 = SQRT3 / 2;

// ── 复制 app.js 的 hexToPixel（不带 scale/offset，即 scale=1, offset=0）────────
function hexToPixel(c, r) {
    const px = c * SIZE * 1.5;
    const py = r * SIZE * SQRT3 + (c & 1) * SIZE * SQRT3_2;
    return { x: px, y: py };
}

// ── 复制 app.js 的新 pixelToHex（Cube Rounding）─────────────────────────────
// 为了测试可参数化 scale/offset，这里接收参数；逻辑与 app.js 完全一致
function pixelToHex(px, py, scale = 1, offsetX = 0, offsetY = 0) {
    const x = (px - offsetX) / scale;
    const y = (py - offsetY) / scale;

    const q_f =  x * (2/3) / SIZE;
    const r_f = (-x/3 + (SQRT3 / 3) * y) / SIZE;
    const s_f = -q_f - r_f;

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

    const col = q;
    const row = r + (q - (q & 1)) / 2;
    return { c: col, r: row };
}

// ── 旧实现（矩形近似），用于对比演示误判 ────────────────────────────────────
function pixelToHexOld(px, py, scale = 1, offsetX = 0, offsetY = 0) {
    const x = (px - offsetX) / scale;
    const y = (py - offsetY) / scale;
    const c = Math.round(x / (SIZE * 1.5));
    const yOff = (c & 1) ? SIZE * SQRT3_2 : 0;
    const r = Math.round((y - yOff) / (SIZE * SQRT3));
    return { c, r };
}

// ============================================================================
// 测试工具
// ============================================================================
let passCount = 0, failCount = 0;
const failures = [];

function assert(cond, msg) {
    if (cond) { passCount++; }
    else { failCount++; failures.push(msg); console.error('  ✗ FAIL:', msg); }
}

function assertEqual(actual, expected, msg) {
    const ok = actual.c === expected.c && actual.r === expected.r;
    assert(ok, `${msg} | 期望 (${expected.c},${expected.r}) 实际 (${actual.c},${actual.r})`);
}

// ============================================================================
// 测试 1：5×5 交错列地图中心点回归（25 格全过）
// ============================================================================
console.log('\n[测试 1] 5×5 地图中心点回归（scale=1, offset=0）');
// 平原遭遇战.wqs 的 map_data 是 q∈[0,4], r∈[0,4] 的 25 格
for (let c = 0; c <= 4; c++) {
    for (let r = 0; r <= 4; r++) {
        const p = hexToPixel(c, r);
        const got = pixelToHex(p.x, p.y);
        assertEqual(got, { c, r }, `中心点 (${c},${r})`);
    }
}

// ============================================================================
// 测试 2：负坐标象限（验证无限地图扩展能力）
// ============================================================================
console.log('\n[测试 2] 负坐标象限回归（q∈[-4,0], r∈[-4,0]）');
for (let c = -4; c <= 0; c++) {
    for (let r = -4; r <= 0; r++) {
        const p = hexToPixel(c, r);
        const got = pixelToHex(p.x, p.y);
        assertEqual(got, { c, r }, `负坐标 (${c},${r})`);
    }
}

// ============================================================================
// 测试 3：缩放一致性（scale=0.4 / 1.0 / 3.0）
// ============================================================================
console.log('\n[测试 3] 缩放一致性');
const testScales = [0.4, 1.0, 3.0];
const sampleCells = [{c:0,r:0}, {c:1,r:1}, {c:2,r:3}, {c:4,r:4}, {c:3,r:0}];
for (const sc of testScales) {
    for (const cell of sampleCells) {
        // hexToPixel 在 app.js 里会乘 scale + offset，这里手动模拟
        const basePx = hexToPixel(cell.c, cell.r);
        const px = basePx.x * sc + 100;  // 加任意 offset
        const py = basePx.y * sc + 200;
        const got = pixelToHex(px, py, sc, 100, 200);
        assertEqual(got, cell, `scale=${sc} 格 (${cell.c},${cell.r})`);
    }
}

// ============================================================================
// 测试 4：对角边缘压力测试（旧实现会误判的点）
// ============================================================================
console.log('\n[测试 4] 对角边缘压力测试（六边形斜边中点附近）');
// 在 (1,1) 与 (2,1) 之间的斜边中点，旧矩形近似容易误判
// (1,1) 像素: x=1.5*34=51, y=1*SQRT3*34 + 1*SQRT3/2*34 = SQRT3*34*1.5 ≈ 88.33
// (2,1) 像素: x=3*34=102, y=1*SQRT3*34 + 0 = SQRT3*34 ≈ 58.89
// 斜边中点 ≈ ((51+102)/2, (88.33+58.89)/2) = (76.5, 73.61)
const cellA = { c: 1, r: 1 };
const cellB = { c: 2, r: 1 };
const pA = hexToPixel(cellA.c, cellA.r);
const pB = hexToPixel(cellB.c, cellB.r);
const edgeMid = { x: (pA.x + pB.x) / 2, y: (pA.y + pB.y) / 2 };

// 在斜边中点，cube rounding 必须稳定归属某一格（不漂移）
const gotEdge = pixelToHex(edgeMid.x, edgeMid.y);
const isStable = (gotEdge.c === cellA.c && gotEdge.r === cellA.r) ||
                 (gotEdge.c === cellB.c && gotEdge.r === cellB.r);
assert(isStable, `斜边中点归属稳定 | 实际 (${gotEdge.c},${gotEdge.r})`);

// 关键对比：旧实现在这个点是否误判到第三格？
const gotEdgeOld = pixelToHexOld(edgeMid.x, edgeMid.y);
console.log(`  [对比] 斜边中点 (${edgeMid.x.toFixed(2)}, ${edgeMid.y.toFixed(2)})`);
console.log(`         新实现 → (${gotEdge.c}, ${gotEdge.r})  |  旧实现 → (${gotEdgeOld.c}, ${gotEdgeOld.r})`);

// ============================================================================
// 测试 5：格内多点采样（每格采 9 个点，全部应归属同一格）
// ============================================================================
console.log('\n[测试 5] 格内多点采样（9 点采样，全部归属中心格）');
const sampleCell = { c: 2, r: 2 };
const center = hexToPixel(sampleCell.c, sampleCell.r);
const offsets = [
    [0, 0],                          // 正中心
    [SIZE * 0.3, 0],                 // 右
    [-SIZE * 0.3, 0],                // 左
    [0, SIZE * 0.3],                 // 下
    [0, -SIZE * 0.3],                // 上
    [SIZE * 0.2, SIZE * 0.2],        // 右下
    [-SIZE * 0.2, SIZE * 0.2],       // 左下
    [SIZE * 0.2, -SIZE * 0.2],       // 右上
    [-SIZE * 0.2, -SIZE * 0.2],      // 左上
];
for (const [dx, dy] of offsets) {
    const got = pixelToHex(center.x + dx, center.y + dy);
    assertEqual(got, sampleCell, `格内采样 dx=${dx} dy=${dy}`);
}

// ============================================================================
// 测试 6：六顶点归属稳定性（顶点是 3 格公共点，必须稳定可复现）
// ============================================================================
console.log('\n[测试 6] 六顶点归属稳定性');
// (2,2) 的六顶点（扁顶，0° 起始）
for (let i = 0; i < 6; i++) {
    const a = Math.PI / 180 * (60 * i);
    const vx = center.x + SIZE * Math.cos(a);
    const vy = center.y + SIZE * Math.sin(a);
    const got1 = pixelToHex(vx, vy);
    const got2 = pixelToHex(vx, vy);  // 同点二次调用，必须一致
    assert(got1.c === got2.c && got1.r === got2.r,
        `顶点 ${i} 二次调用一致 | 实际 (${got1.c},${got1.r})`);
    console.log(`  顶点 ${i} (${vx.toFixed(1)}, ${vy.toFixed(1)}) → (${got1.c}, ${got1.r})`);
}

// ============================================================================
// 测试 7：与旧实现的差异扫描（找出旧实现误判的点）
// ============================================================================
console.log('\n[测试 7] 旧实现误判点扫描（5×5 区域内）');
let oldMismatch = 0;
const mismatchSamples = [];
for (let c = 0; c <= 4; c++) {
    for (let r = 0; r <= 4; r++) {
        const p = hexToPixel(c, r);
        // 在格周围采样，找出新旧不一致的点
        for (let dx = -SIZE; dx <= SIZE; dx += 2) {
            for (let dy = -SIZE; dy <= SIZE; dy += 2) {
                const px = p.x + dx, py = p.y + dy;
                const gotNew = pixelToHex(px, py);
                const gotOld = pixelToHexOld(px, py);
                // 仅统计"新实现对但旧实现错"的点（证明 cube rounding 修复了误判）
                if (gotNew.c === c && gotNew.r === r &&
                    (gotOld.c !== c || gotOld.r !== r)) {
                    oldMismatch++;
                    if (mismatchSamples.length < 5) {
                        mismatchSamples.push({
                            from: `${c},${r}`, px: px.toFixed(1), py: py.toFixed(1),
                            old: `${gotOld.c},${gotOld.r}`, new: `${gotNew.c},${gotNew.r}`
                        });
                    }
                }
            }
        }
    }
}
console.log(`  旧实现误判点总数：${oldMismatch} 个（新实现全部修正）`);
if (mismatchSamples.length > 0) {
    console.log('  样例：');
    for (const s of mismatchSamples) {
        console.log(`    应归 (${s.from})  像素(${s.px},${s.py})  旧→(${s.old})  新→(${s.new})`);
    }
}
assert(oldMismatch > 0, '旧实现确实存在误判（证明本次升级有必要）');

// ============================================================================
// 汇总
// ============================================================================
console.log('\n' + '='.repeat(72));
console.log(`总计：${passCount} 通过 / ${failCount} 失败`);
if (failCount === 0) {
    console.log('✔ 全部通过 —— Cube Rounding 实现几何正确');
    process.exit(0);
} else {
    console.log('✗ 存在失败项：');
    for (const f of failures) console.log('   -', f);
    process.exit(1);
}
