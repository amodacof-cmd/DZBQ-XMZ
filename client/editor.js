// ============================================================================
// WQS 初设编辑器 · 前端引擎
// 对接后端：GET /api/scenarios, GET /api/scenario/{name}, PUT /api/scenario/{name}
// 6 模块：剧本信息 / 地形注册表 / 地图编辑(无界Canvas) / 初始单位 / CRT / 胜利条件
// ============================================================================

const API = '';

// ── 六角格数学（复用 app.js 的 Cube Rounding）─────────────────────────────
const SIZE = 34;
const SQRT3 = Math.sqrt(3);

function hexToPixel(c, r) {
    const px = c * SIZE * 1.5;
    const py = r * SIZE * SQRT3 + (c & 1) * SIZE * SQRT3 / 2;
    return { x: px * scale + offsetX, y: py * scale + offsetY };
}

function pixelToHex(px, py) {
    const x = (px - offsetX) / scale;
    const y = (py - offsetY) / scale;
    const q_f =  x * (2/3) / SIZE;
    const r_f = (-x/3 + (SQRT3 / 3) * y) / SIZE;
    const s_f = -q_f - r_f;
    let q = Math.round(q_f), r = Math.round(r_f), s = Math.round(s_f);
    const q_d = Math.abs(q - q_f), r_d = Math.abs(r - r_f), s_d = Math.abs(s - s_f);
    if (q_d > r_d && q_d > s_d) q = -r - s;
    else if (r_d > s_d) r = -q - s;
    else s = -q - r;
    const col = q;
    const row = r + (q - (q & 1)) / 2;
    return { c: col, r: row };
}

function hexCorners(cx, cy) {
    const pts = [];
    for (let i = 0; i < 6; i++) {
        const a = Math.PI / 180 * (60 * i);
        pts.push({ x: cx + SIZE * scale * Math.cos(a), y: cy + SIZE * scale * Math.sin(a) });
    }
    return pts;
}

// ── 地形配色（按 terrain_id 取色，循环色板）──────────────────────────────
const TERRAIN_PALETTE = [
    '#2a3a28', '#3a3330', '#2e3040', '#2a3028',
    '#3a2a3a', '#2a3a3a', '#3a3a2a', '#2a2a3a',
];
const TERRAIN_STROKE_PALETTE = [
    '#4a5a48', '#5a4a40', '#4a4a60', '#3a5038',
    '#5a3a5a', '#3a5a5a', '#5a5a3a', '#3a3a5a',
];
function terrainFill(id) { return TERRAIN_PALETTE[id % TERRAIN_PALETTE.length]; }
function terrainStroke(id) { return TERRAIN_STROKE_PALETTE[id % TERRAIN_STROKE_PALETTE.length]; }

// ── 全局状态 ──────────────────────────────────────────────────────────────
let scenario = null;      // 当前编辑的完整 .wqs JSON
let filename = '';        // 当前文件名
let dirty = false;        // 是否有未保存改动
let activeModule = 'map'; // 当前激活模块

// Canvas 状态
let scale = 1.0, offsetX = 0, offsetY = 0;
let canvas, ctx;
let hoveredHex = null;
let selectedHex = null;     // {q, r}
let brushTerrainId = '0';   // 当前画笔地形 ID（字符串，因为 terrain_registry 键是字符串）
let isPanning = false, panSX = 0, panSY = 0;

// ── 工具函数 ──────────────────────────────────────────────────────────────
function $(id) { return document.getElementById(id); }
function el(tag, cls, html) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (html !== undefined) e.innerHTML = html;
    return e;
}

function setStatus(text, level) {
    const pill = $('status-pill');
    const t = $('status-text');
    t.textContent = text;
    pill.className = 'status-pill' + (level ? ' ' + level : '');
}

function markDirty() {
    dirty = true;
    $('btn-save').disabled = false;
    setStatus('未保存', 'warn');
}

function markClean() {
    dirty = false;
    $('btn-save').disabled = true;
    setStatus('已保存', '');
}

function getTerrainName(id) {
    const t = scenario.terrain_registry[String(id)];
    return t ? t.name : '未知';
}

function getTerrainAttr(id) {
    const t = scenario.terrain_registry[String(id)];
    if (!t) return '';
    return `消耗${t.move_cost} · 防御${t.def_bonus}`;
}

// ============================================================================
// API 层
// ============================================================================

async function apiListScenarios() {
    const res = await fetch(API + '/api/scenarios');
    return await res.json();
}

async function apiGetScenario(name) {
    const res = await fetch(API + '/api/scenario/' + encodeURIComponent(name));
    return await res.json();
}

async function apiSaveScenario(name, data) {
    const res = await fetch(API + '/api/scenario/' + encodeURIComponent(name), {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data)
    });
    return await res.json();
}

// ============================================================================
// 加载初设
// ============================================================================

async function loadScenario(name) {
    setStatus('加载中…', 'warn');
    const data = await apiGetScenario(name);
    if (!data.success) {
        setStatus('加载失败', 'err');
        alert('加载失败: ' + (data.message || ''));
        return;
    }
    scenario = data.scenario;
    filename = data.filename;
    $('bc-filename').textContent = 'scenarios / ' + filename;
    dirty = false;
    $('btn-save').disabled = true;
    setStatus('就绪', '');
    selectedHex = null;
    centerMap();
    renderAll();
    closeModal();
}

// ============================================================================
// 模块切换
// ============================================================================

function showModule(name) {
    activeModule = name;
    document.querySelectorAll('.nav-item').forEach(n => {
        n.classList.toggle('active', n.dataset.module === name);
    });
    document.querySelectorAll('.module-panel').forEach(p => {
        p.classList.toggle('active', p.id === 'panel-' + name);
    });
    renderModule(name);
}

function renderModule(name) {
    if (!scenario) return;
    switch (name) {
        case 'meta':    renderMeta(); break;
        case 'terrain': renderTerrain(); break;
        case 'map':     renderMapModule(); break;
        case 'units':   renderUnits(); break;
        case 'crt':     renderCRT(); break;
        case 'victory': renderVictory(); break;
    }
}

function renderAll() {
    renderModule(activeModule);
}

// ============================================================================
// 模块1：剧本信息
// ============================================================================

function renderMeta() {
    if (!scenario) return;
    const m = scenario.meta;
    const gr = m.game_rules || {};
    const form = $('meta-form');
    form.innerHTML = '';

    // 基础信息
    const sec1 = el('div', 'form-section');
    sec1.appendChild(el('h3', '', '基础信息'));
    sec1.appendChild(formRow('剧本名称', 'text', m.scenario_name || '', v => { m.scenario_name = v; markDirty(); }));
    sec1.appendChild(formRow('身份代码', 'text', m.scenario_id || '', v => { m.scenario_id = v; markDirty(); },
        '唯一标识，存档加载时强校验'));
    sec1.appendChild(formRow('描述', 'textarea', m.description || '', v => { m.description = v; markDirty(); }));
    sec1.appendChild(formRow('引擎版本', 'text', m.engine_version || '1.0.0', v => { m.engine_version = v; markDirty(); }));
    form.appendChild(sec1);

    // 回合设置
    const sec2 = el('div', 'form-section');
    sec2.appendChild(el('h3', '', '回合设置'));
    sec2.appendChild(formRow('起始阵营', 'select', m.starting_team || 'RED', v => { m.starting_team = v; markDirty(); },
        '', [['RED','红方'],['BLUE','蓝方']]));
    sec2.appendChild(formRow('堆叠上限', 'number', m.stacking_limit ?? 1, v => { m.stacking_limit = parseInt(v)||1; markDirty(); }));
    sec2.appendChild(formRow('初始朝向', 'select', m.initial_orientation || 'HORIZONTAL', v => { m.initial_orientation = v; markDirty(); },
        '', [['HORIZONTAL','水平(扁顶)'],['VERTICAL','垂直(尖顶)']]));
    form.appendChild(sec2);

    // 规则开关
    const sec3 = el('div', 'form-section');
    sec3.appendChild(el('h3', '', '游戏规则'));
    sec3.appendChild(formCheck('启用 ZOC（控制区）', gr.enable_zoc ?? true, v => { gr.enable_zoc = v; markDirty(); }));
    sec3.appendChild(formCheck('启用天气', gr.enable_weather ?? false, v => { gr.enable_weather = v; markDirty(); }));
    sec3.appendChild(formCheck('战争迷雾', gr.fog_of_war ?? false, v => { gr.fog_of_war = v; markDirty(); }));
    form.appendChild(sec3);
}

function formRow(label, type, value, onChange, hint, options) {
    const row = el('div', 'form-row');
    row.appendChild(el('label', '', label));
    let input;
    if (type === 'select') {
        input = el('select');
        for (const [v, t] of options) {
            const o = el('option', '', t);
            o.value = v;
            if (String(value) === String(v)) o.selected = true;
            input.appendChild(o);
        }
    } else if (type === 'textarea') {
        input = el('textarea');
        input.value = value;
    } else {
        input = el('input');
        input.type = type;
        input.value = value;
    }
    input.addEventListener('change', () => onChange(input.type === 'checkbox' ? input.checked : input.value));
    input.addEventListener('input', () => onChange(input.type === 'checkbox' ? input.checked : input.value));
    row.appendChild(input);
    if (hint) row.appendChild(el('div', 'form-hint', hint));
    return row;
}

function formCheck(label, checked, onChange) {
    const row = el('div', 'form-row');
    row.appendChild(el('label', '', label));
    const wrap = el('div', 'form-check');
    const input = el('input');
    input.type = 'checkbox';
    input.checked = checked;
    input.addEventListener('change', () => onChange(input.checked));
    wrap.appendChild(input);
    row.appendChild(wrap);
    return row;
}

// ============================================================================
// 模块2：地形注册表
// ============================================================================

function renderTerrain() {
    if (!scenario) return;
    const grid = $('terrain-grid');
    grid.innerHTML = '';
    const entries = Object.entries(scenario.terrain_registry).sort((a,b) => Number(a[0]) - Number(b[0]));
    for (const [id, t] of entries) {
        grid.appendChild(terrainCard(id, t));
    }
}

function terrainCard(id, t) {
    const card = el('div', 'terrain-card');
    const head = el('div', 'terrain-card-head');
    const swatch = el('div', 'terrain-swatch');
    swatch.style.background = terrainFill(Number(id));
    swatch.title = '点击修改颜色';
    swatch.addEventListener('click', () => {
        const idx = Number(id) % TERRAIN_PALETTE.length;
        const next = (idx + 1) % TERRAIN_PALETTE.length;
        // 简单循环色板（真实颜色编辑器可后续加 color input）
        // 这里通过修改 id 映射实现，实际颜色由 id 决定，无法单独改色
        alert('地形颜色由 ID 决定，当前 ID=' + id + '，色板索引=' + idx + '。如需自定义颜色请后续扩展。');
    });
    head.appendChild(swatch);
    head.appendChild(el('span', 'terrain-id', '#' + id));
    const nameInput = el('input', 'terrain-name-input');
    nameInput.value = t.name;
    nameInput.addEventListener('change', () => { t.name = nameInput.value; markDirty(); });
    head.appendChild(nameInput);
    card.appendChild(head);

    const body = el('div', '');
    body.appendChild(formRow('移动消耗', 'number', t.move_cost, v => { t.move_cost = parseFloat(v)||1; markDirty(); }));
    body.appendChild(formRow('防御加成', 'number', t.def_bonus, v => { t.def_bonus = parseFloat(v)||0; markDirty(); }));
    card.appendChild(body);

    const delBtn = el('button', 'btn btn-danger btn-sm', '删除地形');
    delBtn.style.marginTop = '8px';
    delBtn.addEventListener('click', () => {
        if (!confirm(`确认删除地形「${t.name}」(ID=${id})？\n地图中所有该地形格将被移除。`)) return;
        delete scenario.terrain_registry[id];
        // 从 map_data 移除该地形格
        for (const [k, tid] of Object.entries(scenario.map_data)) {
            if (String(tid) === String(id)) delete scenario.map_data[k];
        }
        markDirty();
        renderTerrain();
    });
    card.appendChild(delBtn);
    return card;
}

// ============================================================================
// 模块3：地图编辑（无界 Canvas）—— 核心
// ============================================================================

function renderMapModule() {
    if (!scenario) return;
    renderStackingControl();
    renderBrushGrid();
    renderHexInfo();
    drawMap();
}

// ── 全局堆叠控件（地图检查器顶部快捷入口，与剧本信息同步）─────────────────
function renderStackingControl() {
    if (!scenario) return;
    const limit = scenario.meta.stacking_limit ?? 1;
    const input = $('stack-input');
    const hint = $('stack-hint');
    if (input) input.value = limit;
    if (hint) hint.textContent = `每格最多堆叠 ${limit} 个单位`;
}

function initStackingControl() {
    const input = $('stack-input');
    const dec = $('stack-dec');
    const inc = $('stack-inc');
    const hint = $('stack-hint');

    function setLimit(v) {
        v = Math.max(1, Math.min(9, parseInt(v) || 1));
        if (!scenario) return;
        scenario.meta.stacking_limit = v;
        input.value = v;
        hint.textContent = `每格最多堆叠 ${v} 个单位`;
        markDirty();
        // 如果剧本信息模块已渲染，同步刷新它（避免两边显示不一致）
        if (activeModule === 'meta') renderMeta();
    }

    dec.addEventListener('click', () => setLimit((parseInt(input.value) || 1) - 1));
    inc.addEventListener('click', () => setLimit((parseInt(input.value) || 1) + 1));
    input.addEventListener('change', () => setLimit(input.value));
}

function renderBrushGrid() {
    const grid = $('brush-grid');
    grid.innerHTML = '';
    const entries = Object.entries(scenario.terrain_registry).sort((a,b) => Number(a[0]) - Number(b[0]));
    for (const [id, t] of entries) {
        const item = el('div', 'brush-item' + (id === brushTerrainId ? ' active' : ''));
        const sw = el('div', 'brush-swatch');
        sw.style.background = terrainFill(Number(id));
        const wrap = el('div', '');
        wrap.appendChild(el('div', 'brush-name', t.name));
        wrap.appendChild(el('div', 'brush-attr', getTerrainAttr(id)));
        item.appendChild(sw);
        item.appendChild(wrap);
        item.addEventListener('click', () => {
            brushTerrainId = id;
            renderBrushGrid();
        });
        grid.appendChild(item);
    }
}

function renderHexInfo() {
    const card = $('hex-info');
    card.innerHTML = '';
    if (!selectedHex) {
        card.appendChild(el('div', 'info-empty', '点击地图选择格子'));
        return;
    }
    const key = selectedHex.q + ',' + selectedHex.r;
    const tid = scenario.map_data[key];
    const hasTerrain = tid !== undefined;
    const unitsHere = scenario.initial_units.filter(u => u.q === selectedHex.q && u.r === selectedHex.r);

    card.appendChild(infoRow('坐标', `q${selectedHex.q}, r${selectedHex.r}`));
    card.appendChild(infoRow('地形', hasTerrain ? getTerrainName(tid) : '虚空（未分配）', hasTerrain ? 'amber' : ''));
    if (hasTerrain) {
        const t = scenario.terrain_registry[String(tid)];
        card.appendChild(infoRow('移动消耗', t ? t.move_cost : '?', 'green'));
        card.appendChild(infoRow('防御加成', t ? '+' + t.def_bonus : '?', 'green'));
    }
    card.appendChild(infoRow('驻守单位', unitsHere.length ? unitsHere.map(u => u.name).join(', ') : '无',
        unitsHere.length ? 'red' : ''));

    // 操作按钮
    const actions = el('div', 'info-actions');
    if (hasTerrain) {
        const changeBtn = el('button', 'btn btn-ghost btn-sm', '改地形');
        changeBtn.addEventListener('click', () => {
            scenario.map_data[key] = Number(brushTerrainId);
            markDirty();
            renderHexInfo();
            drawMap();
        });
        actions.appendChild(changeBtn);
        const delBtn = el('button', 'btn btn-danger btn-sm', '删除格');
        delBtn.addEventListener('click', () => {
            delete scenario.map_data[key];
            // 同时移除该格上的单位
            scenario.initial_units = scenario.initial_units.filter(u =>
                !(u.q === selectedHex.q && u.r === selectedHex.r));
            selectedHex = null;
            markDirty();
            renderHexInfo();
            drawMap();
        });
        actions.appendChild(delBtn);
    } else {
        const addBtn = el('button', 'btn btn-gold btn-sm', '分配地形');
        addBtn.addEventListener('click', () => {
            scenario.map_data[key] = Number(brushTerrainId);
            markDirty();
            renderHexInfo();
            drawMap();
        });
        actions.appendChild(addBtn);
    }
    card.appendChild(actions);
}

function infoRow(label, value, cls) {
    const row = el('div', 'info-row');
    row.appendChild(el('span', 'info-label', label));
    row.appendChild(el('span', 'info-value' + (cls ? ' ' + cls : ''), String(value)));
    return row;
}

function drawMap() {
    if (!ctx || !scenario) return;
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (canvas.width !== w || canvas.height !== h) {
        canvas.width = w; canvas.height = h;
    }

    // 清屏
    ctx.fillStyle = '#0a0b0e';
    ctx.fillRect(0, 0, w, h);

    // 绘制虚空格背景网格（淡虚线六边形，提示可点击区域）
    drawVoidGrid(w, h);

    // 绘制已分配地形格
    for (const [key, tid] of Object.entries(scenario.map_data)) {
        const [q, r] = key.split(',').map(Number);
        const p = hexToPixel(q, r);
        const corners = hexCorners(p.x, p.y);
        ctx.beginPath();
        ctx.moveTo(corners[0].x, corners[0].y);
        for (let i = 1; i < 6; i++) ctx.lineTo(corners[i].x, corners[i].y);
        ctx.closePath();
        ctx.fillStyle = terrainFill(tid);
        ctx.fill();
        ctx.strokeStyle = terrainStroke(tid);
        ctx.lineWidth = 1;
        ctx.stroke();

        // 坐标标注（q,r）—— 缩放足够大时显示，避免小尺度下文字糊成一团
        if (scale >= 0.7) {
            ctx.save();
            ctx.fillStyle = 'rgba(255,255,255,0.45)';
            ctx.font = `${Math.max(8, 9 * scale)}px 'Consolas', monospace`;
            ctx.textAlign = 'center';
            ctx.textBaseline = 'middle';
            // 文字放在格子上半部，避免与单位标记重叠
            ctx.fillText(`${q},${r}`, p.x, p.y - SIZE * scale * 0.45);
            ctx.restore();
        }

        // 选中格高亮
        if (selectedHex && selectedHex.q === q && selectedHex.r === r) {
            ctx.strokeStyle = '#d4a843';
            ctx.lineWidth = 3;
            ctx.stroke();
        }
        // 悬浮格虚线
        if (hoveredHex && hoveredHex.c === q && hoveredHex.r === r &&
            (!selectedHex || selectedHex.q !== q || selectedHex.r !== r)) {
            ctx.save();
            ctx.setLineDash([4, 4]);
            ctx.strokeStyle = 'rgba(255,255,255,0.4)';
            ctx.lineWidth = 1.5;
            ctx.stroke();
            ctx.restore();
        }
    }

    // 绘制单位标记（支持多堆叠偏移）
    const stackCounts = {};
    for (const u of scenario.initial_units) {
        const key = u.q + ',' + u.r;
        const stackIdx = stackCounts[key] || 0;
        stackCounts[key] = stackIdx + 1;

        const p = hexToPixel(u.q, u.r);
        const offsetVal = stackIdx * 3 * Math.max(0.6, scale);
        const drawX = p.x + offsetVal;
        const drawY = p.y + offsetVal;

        const team = u.team;
        const color = team === 'RED' ? '#d05050' : '#5090d0';
        ctx.fillStyle = color;
        ctx.strokeStyle = '#fff';
        ctx.lineWidth = 2;
        ctx.beginPath();
        const radius = 11 * Math.max(0.6, scale);
        ctx.arc(drawX, drawY, radius, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();

        // 单位名首字
        ctx.fillStyle = '#fff';
        ctx.font = `bold ${Math.max(8, 10 * scale)}px sans-serif`;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText(u.name.slice(0, 1), drawX, drawY);
    }
}

function drawVoidGrid(w, h) {
    // 在视口范围内绘制淡虚线六边形网格，提示可点击区域
    ctx.save();
    ctx.strokeStyle = '#1a1c20';
    ctx.lineWidth = 0.5;
    ctx.setLineDash([2, 3]);
    // 扫描视口覆盖的格子范围
    const tl = pixelToHex(0, 0);
    const br = pixelToHex(w, h);
    const pad = 2;
    for (let c = Math.min(tl.c, br.c) - pad; c <= Math.max(tl.c, br.c) + pad; c++) {
        for (let r = Math.min(tl.r, br.r) - pad; r <= Math.max(tl.r, br.r) + pad; r++) {
            const key = c + ',' + r;
            if (scenario.map_data[key] !== undefined) continue; // 跳过已分配
            const p = hexToPixel(c, r);
            if (p.x < -SIZE * scale || p.x > w + SIZE * scale ||
                p.y < -SIZE * scale || p.y > h + SIZE * scale) continue;
            const corners = hexCorners(p.x, p.y);
            ctx.beginPath();
            ctx.moveTo(corners[0].x, corners[0].y);
            for (let i = 1; i < 6; i++) ctx.lineTo(corners[i].x, corners[i].y);
            ctx.closePath();
            ctx.stroke();
            // 虚空格也标坐标（更淡），方便放单位时定位
            if (scale >= 0.9) {
                ctx.fillStyle = 'rgba(255,255,255,0.15)';
                ctx.font = `${Math.max(7, 8 * scale)}px 'Consolas', monospace`;
                ctx.textAlign = 'center';
                ctx.textBaseline = 'middle';
                ctx.fillText(`${c},${r}`, p.x, p.y);
            }
        }
    }
    ctx.restore();
}

function centerMap() {
    if (!scenario || !canvas) return;
    const keys = Object.keys(scenario.map_data);
    if (keys.length === 0) {
        offsetX = canvas.clientWidth / 2;
        offsetY = canvas.clientHeight / 2;
        return;
    }
    let sx = 0, sy = 0;
    for (const k of keys) {
        const [q, r] = k.split(',').map(Number);
        const p = hexToPixel(q, r);
        sx += (p.x - offsetX) / scale;
        sy += (p.y - offsetY) / scale;
    }
    offsetX = canvas.clientWidth / 2 - sx / keys.length * scale;
    offsetY = canvas.clientHeight / 2 - sy / keys.length * scale;
}

// Canvas 交互
function initCanvas() {
    canvas = $('map-canvas');
    ctx = canvas.getContext('2d');

    // 滚轮缩放
    canvas.addEventListener('wheel', e => {
        e.preventDefault();
        const oldS = scale;
        scale *= e.deltaY < 0 ? 1.1 : 0.9;
        scale = Math.max(0.3, Math.min(3.0, scale));
        const r = canvas.getBoundingClientRect();
        const mx = e.clientX - r.left, my = e.clientY - r.top;
        offsetX = mx - (mx - offsetX) * (scale / oldS);
        offsetY = my - (my - offsetY) * (scale / oldS);
        drawMap();
    }, { passive: false });

    // 中键拖拽平移
    canvas.addEventListener('mousedown', e => {
        if (e.button === 1 || e.button === 2) {
            e.preventDefault();
            isPanning = true;
            panSX = e.clientX;
            panSY = e.clientY;
            canvas.style.cursor = 'grabbing';
        }
    });
    canvas.addEventListener('mousemove', e => {
        if (isPanning) {
            offsetX += e.clientX - panSX;
            offsetY += e.clientY - panSY;
            panSX = e.clientX;
            panSY = e.clientY;
            drawMap();
            return;
        }
        const r = canvas.getBoundingClientRect();
        const mx = e.clientX - r.left, my = e.clientY - r.top;
        const h = pixelToHex(mx, my);
        const k = h.c + ',' + h.r;
        const prev = hoveredHex ? (hoveredHex.c + ',' + hoveredHex.r) : null;
        if (k !== prev) {
            hoveredHex = h;
            $('map-coord').textContent = `光标: q${h.c}, r${h.r}`;
            drawMap();
        }
    });
    canvas.addEventListener('mouseup', () => { isPanning = false; canvas.style.cursor = 'crosshair'; });
    canvas.addEventListener('mouseleave', () => { isPanning = false; hoveredHex = null; drawMap(); });
    canvas.addEventListener('contextmenu', e => e.preventDefault());

    // 左键点击：分配地形 / 选中
    canvas.addEventListener('click', e => {
        if (e.button !== 0) return;
        if (!scenario) return;
        const r = canvas.getBoundingClientRect();
        const h = pixelToHex(e.clientX - r.left, e.clientY - r.top);
        const key = h.c + ',' + h.r;
        const hasTerrain = scenario.map_data[key] !== undefined;

        if (hasTerrain) {
            // 选中已分配格
            selectedHex = { q: h.c, r: h.r };
        } else {
            // 虚空格 → 分配当前画笔地形
            scenario.map_data[key] = Number(brushTerrainId);
            selectedHex = { q: h.c, r: h.r };
            markDirty();
        }
        renderHexInfo();
        drawMap();
    });

    // 右键删除地形
    canvas.addEventListener('contextmenu', e => {
        e.preventDefault();
        if (!scenario) return;
        const r = canvas.getBoundingClientRect();
        const h = pixelToHex(e.clientX - r.left, e.clientY - r.top);
        const key = h.c + ',' + h.r;
        if (scenario.map_data[key] !== undefined) {
            if (!confirm(`删除格 (${h.c}, ${h.r}) 的地形？\n该格上的单位也会被移除。`)) return;
            delete scenario.map_data[key];
            scenario.initial_units = scenario.initial_units.filter(u =>
                !(u.q === h.c && u.r === h.r));
            if (selectedHex && selectedHex.q === h.c && selectedHex.r === h.r) selectedHex = null;
            markDirty();
            renderHexInfo();
            drawMap();
        }
    });

    window.addEventListener('resize', () => { if (canvas) drawMap(); });
}

// ============================================================================
// 模块4：初始单位
// ============================================================================

function renderUnits() {
    if (!scenario) return;
    const tbl = $('units-table');
    tbl.innerHTML = '';
    // 表头
    const thead = el('thead');
    const tr = el('tr');
    for (const h of ['', 'unit_id', '名称', '阵营', 'q', 'r', '兵力', '攻', '防', '移动', '操作']) {
        tr.appendChild(el('th', '', h));
    }
    thead.appendChild(tr);
    tbl.appendChild(thead);

    const tbody = el('tbody');
    for (let i = 0; i < scenario.initial_units.length; i++) {
        tbody.appendChild(unitRow(i, scenario.initial_units[i]));
    }
    tbl.appendChild(tbody);
}

function unitRow(idx, u) {
    const tr = el('tr');
    tr.appendChild(el('td', '', String(idx + 1)));
    tr.appendChild(tdInput(u, 'unit_id', 'text'));
    tr.appendChild(tdInput(u, 'name', 'text'));
    // 阵营下拉
    const tdTeam = el('td');
    const sel = el('select');
    for (const [v, t] of [['RED','红方'],['BLUE','蓝方']]) {
        const o = el('option', '', t);
        o.value = v;
        if (u.team === v) o.selected = true;
        sel.appendChild(o);
    }
    sel.className = u.team === 'RED' ? 'team-red' : 'team-blue';
    sel.addEventListener('change', () => { u.team = sel.value; sel.className = u.team === 'RED' ? 'team-red' : 'team-blue'; markDirty(); });
    tdTeam.appendChild(sel);
    tr.appendChild(tdTeam);
    tr.appendChild(tdInput(u, 'q', 'number', 'num'));
    tr.appendChild(tdInput(u, 'r', 'number', 'num'));
    tr.appendChild(tdInput(u, 'steps', 'number', 'num'));
    tr.appendChild(tdInput(u, 'attack', 'number', 'num'));
    tr.appendChild(tdInput(u, 'defense', 'number', 'num'));
    tr.appendChild(tdInput(u, 'movement', 'number', 'num'));
    // 删除
    const tdAct = el('td', 'td-actions');
    const del = el('button', 'row-del', '✕');
    del.addEventListener('click', () => {
        if (!confirm(`删除单位「${u.name}」？`)) return;
        scenario.initial_units.splice(idx, 1);
        markDirty();
        renderUnits();
    });
    tdAct.appendChild(del);
    tr.appendChild(tdAct);
    return tr;
}

// 各字段的合理上限（防止误输入 1200000 这种离谱值）
const FIELD_LIMITS = {
    steps:    { min: 1,  max: 99  },   // 兵力步长
    attack:   { min: 0,  max: 20  },   // 攻击力
    defense:  { min: 0,  max: 20  },   // 防御力
    movement: { min: 1,  max: 50  },   // 移动力
    q:        { min: -100, max: 100 },
    r:        { min: -100, max: 100 },
};

function tdInput(obj, key, type, cls) {
    const td = el('td');
    const input = el('input');
    input.type = type;
    input.value = obj[key];
    if (cls) input.className = cls;
    if (type === 'number' && FIELD_LIMITS[key]) {
        const { min, max } = FIELD_LIMITS[key];
        input.min = min; input.max = max;
    }
    input.addEventListener('change', () => {
        if (type === 'number') {
            let v = parseInt(input.value);
            if (isNaN(v)) v = FIELD_LIMITS[key] ? FIELD_LIMITS[key].min : 0;
            // 钳位到合理范围，防止误输入 1200000 这种离谱值
            if (FIELD_LIMITS[key]) {
                v = Math.max(FIELD_LIMITS[key].min, Math.min(FIELD_LIMITS[key].max, v));
            }
            input.value = v;  // 修正显示
            obj[key] = v;
        } else {
            obj[key] = input.value;
        }
        markDirty();
    });
    td.appendChild(input);
    return td;
}

// ============================================================================
// 模块5：CRT
// ============================================================================

function renderCRT() {
    if (!scenario) return;
    const wrap = $('crt-wrap');
    wrap.innerHTML = '';
    const tbl = el('table', 'data-table');
    const thead = el('thead');
    const tr = el('tr');
    tr.appendChild(el('th', '', '攻守比'));
    for (let d = 1; d <= 6; d++) tr.appendChild(el('th', '', '骰' + d));
    tr.appendChild(el('th', '', '操作'));
    thead.appendChild(tr);
    tbl.appendChild(thead);

    const tbody = el('tbody');
    const ratios = Object.keys(scenario.crt).sort();
    for (const ratio of ratios) {
        const row = el('tr');
        const tdRatio = el('td');
        const ratioInput = el('input');
        ratioInput.value = ratio;
        ratioInput.style.fontFamily = 'Consolas, monospace';
        ratioInput.style.textAlign = 'center';
        ratioInput.addEventListener('change', () => {
            const newRatio = ratioInput.value.trim();
            if (newRatio === ratio) return;
            if (scenario.crt[newRatio]) {
                alert('档位 ' + newRatio + ' 已存在');
                ratioInput.value = ratio;
                return;
            }
            scenario.crt[newRatio] = scenario.crt[ratio];
            delete scenario.crt[ratio];
            markDirty();
            renderCRT();
        });
        tdRatio.appendChild(ratioInput);
        row.appendChild(tdRatio);

        const diceData = scenario.crt[ratio];
        for (let d = 1; d <= 6; d++) {
            const td = el('td');
            const arr = diceData[String(d)] || [0, 0];
            const input = el('input');
            input.value = arr[0] + ',' + arr[1];
            input.className = 'num';
            input.style.fontFamily = 'Consolas, monospace';
            input.style.textAlign = 'center';
            input.style.width = '60px';
            input.addEventListener('change', () => {
                const m = input.value.split(',').map(s => parseInt(s.trim()) || 0);
                diceData[String(d)] = [m[0] || 0, m[1] || 0];
                markDirty();
            });
            td.appendChild(input);
            row.appendChild(td);
        }

        const tdAct = el('td', 'td-actions');
        const del = el('button', 'row-del', '✕');
        del.addEventListener('click', () => {
            if (!confirm('删除档位 ' + ratio + '？')) return;
            delete scenario.crt[ratio];
            markDirty();
            renderCRT();
        });
        tdAct.appendChild(del);
        row.appendChild(tdAct);
        tbody.appendChild(row);
    }
    tbl.appendChild(tbody);
    wrap.appendChild(tbl);
}

// ============================================================================
// 模块6：胜利条件
// ============================================================================

function renderVictory() {
    if (!scenario) return;
    const list = $('vc-list');
    list.innerHTML = '';
    for (let i = 0; i < scenario.victory_conditions.length; i++) {
        list.appendChild(vcItem(i, scenario.victory_conditions[i]));
    }
}

function vcItem(idx, vc) {
    const item = el('div', 'vc-item');
    const head = el('div', 'vc-item-head');
    const typeBadge = el('span', 'vc-type-badge', vc.condition_type || 'unknown');
    const benSpan = el('span', 'vc-beneficiary ' + (vc.beneficiary || '').toLowerCase(),
        vc.beneficiary === 'RED' ? '红方' : vc.beneficiary === 'BLUE' ? '蓝方' : (vc.beneficiary || ''));
    head.appendChild(typeBadge);
    head.appendChild(benSpan);
    item.appendChild(head);

    item.appendChild(formRow('条件类型', 'select', vc.condition_type || 'eliminate_all',
        v => { vc.condition_type = v; markDirty(); renderVictory(); },
        '', [['eliminate_all','消灭全部敌方'],['occupy_hex','占领指定格'],['survive_turns','存活N回合']]));
    item.appendChild(formRow('受益方', 'select', vc.beneficiary || 'RED',
        v => { vc.beneficiary = v; markDirty(); renderVictory(); },
        '', [['RED','红方'],['BLUE','蓝方']]));
    item.appendChild(formRow('描述', 'text', vc.description || '',
        v => { vc.description = v; markDirty(); }));
    // target_hexes 编辑（仅 occupy_hex 类型有意义）
    const hexStr = (vc.target_hexes || []).map(h => h.join(',')).join('; ');
    item.appendChild(formRow('目标格', 'text', hexStr,
        v => {
            vc.target_hexes = v.split(';').map(s => s.trim()).filter(Boolean)
                .map(s => s.split(',').map(n => parseInt(n.trim()) || 0));
            markDirty();
        }, '格式: q1,r1; q2,r2（分号分隔多格）'));

    const delBtn = el('button', 'btn btn-danger btn-sm', '删除条件');
    delBtn.addEventListener('click', () => {
        scenario.victory_conditions.splice(idx, 1);
        markDirty();
        renderVictory();
    });
    item.appendChild(delBtn);
    return item;
}

// ============================================================================
// 新增按钮
// ============================================================================

function addTerrain() {
    const ids = Object.keys(scenario.terrain_registry).map(Number);
    const newId = ids.length ? Math.max(...ids) + 1 : 0;
    scenario.terrain_registry[String(newId)] = {
        name: '新地形' + newId, move_cost: 1.0, def_bonus: 0.0
    };
    markDirty();
    renderTerrain();
}

function addUnit() {
    const used = new Set(scenario.initial_units.map(u => u.unit_id));
    let n = 1;
    while (used.has('new_unit_' + n)) n++;
    scenario.initial_units.push({
        unit_id: 'new_unit_' + n,
        name: '新单位' + n,
        team: 'RED',
        q: 0, r: 0, steps: 1, attack: 1, defense: 1, movement: 10,
        initial_tags: '{}'
    });
    markDirty();
    renderUnits();
}

function addRatio() {
    const newRatio = prompt('输入新档位（格式 攻:守，如 3:1）：', '2:1');
    if (!newRatio) return;
    if (scenario.crt[newRatio]) { alert('档位已存在'); return; }
    scenario.crt[newRatio] = {};
    for (let d = 1; d <= 6; d++) scenario.crt[newRatio][String(d)] = [0, 0];
    markDirty();
    renderCRT();
}

function addVC() {
    scenario.victory_conditions.push({
        condition_type: 'eliminate_all',
        beneficiary: 'RED',
        target_hexes: [],
        description: '新胜利条件'
    });
    markDirty();
    renderVictory();
}

// ============================================================================
// 保存
// ============================================================================

async function saveScenario() {
    if (!scenario || !filename) return;
    setStatus('保存中…', 'warn');
    $('btn-save').disabled = true;
    const res = await apiSaveScenario(filename, scenario);
    if (res.success) {
        markClean();
        closeModal();
    } else {
        setStatus('保存失败', 'err');
        $('btn-save').disabled = false;
        alert('保存失败: ' + (res.message || ''));
    }
}

// ============================================================================
// 模态框（导入初设）
// ============================================================================

function openModal(title, bodyHtml) {
    $('modal-title').textContent = title;
    $('modal-body').innerHTML = bodyHtml;
    $('modal-overlay').style.display = 'flex';
}
function closeModal() {
    $('modal-overlay').style.display = 'none';
}

function openImportModal() {
    $('file-import').click();
}

$('file-import').addEventListener('change', async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    
    try {
        const text = await file.text();
        const data = JSON.parse(text);
        if (!data.meta || !data.map_data || !data.initial_units) {
            setStatus('该文件不是有效的 WQS 初设格式', 'error');
            return;
        }
        scenario = data;

        // 重置 UI 状态（注意：使用顶部声明的全局 filename / dirty，
        //   不要误用 currentFileName / isDirty —— 那会是隐式 window 全局，
        //   导致后续 saveScenario 仍按旧 filename 保存）
        filename = file.name;
        $('bc-filename').textContent = 'scenarios / ' + filename;
        dirty = false;
        $('btn-save').disabled = true;
        setStatus('已加载本地初设: ' + file.name, 'success');
        
        // 提取 map_size 防止渲染出错 (遗留问题防护)
        if (scenario.meta && scenario.meta.map_size) {
            const m = scenario.meta.map_size.match(/^(\d+)x(\d+)$/);
            if (m) {
                scenario.meta._w = parseInt(m[1]);
                scenario.meta._h = parseInt(m[2]);
            }
        }
        
        renderAll();
        centerMap();
    } catch (err) {
        setStatus('读取本地初设失败: ' + err.message, 'error');
    }
    // 清除 value，使得同名文件也能再次触发 change
    e.target.value = '';
});

// ============================================================================
// 校验
// ============================================================================

function validateScenario() {
    if (!scenario) { alert('未加载初设'); return false; }
    const errors = [];
    if (!scenario.meta.scenario_name) errors.push('剧本名称为空');
    if (!scenario.meta.scenario_id) errors.push('身份代码为空');
    if (!scenario.meta.starting_team) errors.push('起始阵营为空');
    if (Object.keys(scenario.terrain_registry).length === 0) errors.push('地形注册表为空');
    if (Object.keys(scenario.map_data).length === 0) errors.push('地图数据为空');
    // 检查 map_data 的地形 ID 都在 registry 里
    for (const [k, tid] of Object.entries(scenario.map_data)) {
        if (scenario.terrain_registry[String(tid)] === undefined) {
            errors.push(`格 ${k} 的地形 ID=${tid} 未在注册表中`);
        }
    }
    // 检查单位
    for (const u of scenario.initial_units) {
        if (!u.unit_id) errors.push('存在无 unit_id 的单位');
        if (!u.name) errors.push(`单位 ${u.unit_id} 无名称`);
        const key = u.q + ',' + u.r;
        if (scenario.map_data[key] === undefined) {
            errors.push(`单位 ${u.name}(${u.unit_id}) 站在未分配地形格 (${u.q},${u.r})`);
        }
    }
    // 检查堆叠：同格存活单位数不得超过全局堆叠上限
    const stackLimit = scenario.meta.stacking_limit ?? 1;
    const stackCount = {};
    for (const u of scenario.initial_units) {
        const k = u.q + ',' + u.r;
        stackCount[k] = (stackCount[k] || 0) + 1;
    }
    for (const [k, n] of Object.entries(stackCount)) {
        if (n > stackLimit) {
            errors.push(`格 (${k}) 堆叠 ${n} 个单位，超过全局上限 ${stackLimit}`);
        }
    }
    if (errors.length) {
        alert('校验失败:\n' + errors.join('\n'));
        setStatus('校验失败: ' + errors.length + ' 项', 'err');
        return false;
    }
    alert('✔ 校验通过');
    setStatus('校验通过', '');
    return true;
}

// ============================================================================
// 导出 JSON
// ============================================================================

function exportJSON() {
    if (!scenario) { alert('未加载初设'); return; }
    const blob = new Blob([JSON.stringify(scenario, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = el('a');
    a.href = url;
    a.download = filename || 'scenario.wqs';
    a.click();
    URL.revokeObjectURL(url);
}

// ============================================================================
// 初始化
// ============================================================================

window.addEventListener('load', () => {
    initCanvas();
    initStackingControl();

    // 导航切换
    document.querySelectorAll('.nav-item').forEach(n => {
        n.addEventListener('click', () => showModule(n.dataset.module));
    });

    // 顶栏按钮
    $('btn-import').addEventListener('click', openImportModal);
    $('btn-save').addEventListener('click', saveScenario);

    // 侧边栏底部
    $('btn-validate').addEventListener('click', validateScenario);
    $('btn-export').addEventListener('click', exportJSON);

    // 新增按钮
    $('btn-add-terrain').addEventListener('click', addTerrain);
    $('btn-add-unit').addEventListener('click', addUnit);
    $('btn-add-ratio').addEventListener('click', addRatio);
    $('btn-add-vc').addEventListener('click', addVC);

    // 地图工具
    $('btn-center').addEventListener('click', () => { centerMap(); drawMap(); });
    $('btn-clear-sel').addEventListener('click', () => { selectedHex = null; renderHexInfo(); drawMap(); });

    // 模态框关闭
    $('modal-close').addEventListener('click', closeModal);
    $('modal-overlay').addEventListener('click', e => {
        if (e.target.id === 'modal-overlay') closeModal();
    });
    document.addEventListener('keydown', e => {
        if (e.key === 'Escape') closeModal();
        if (e.key === 's' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); if (!$('btn-save').disabled) saveScenario(); }
    });

    // 自动打开导入对话框
    openImportModal();
});
