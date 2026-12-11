#!/usr/bin/env python3
"""river-health-cn：河湖健康评价/健康档案批量打分。

依据（都是公开免费文件）：
- 水利部河湖管理司《关于进一步明确河湖健康评价有关事项的通知》（2023-07-05）附件 1～4：
  河湖健康档案指标评价方法与赋分标准、监测和调查方法、B 类推荐权重表、C 类河湖健康评价表
- 《河湖健康评价指南（试行）》（水利部河湖管理司，2020-08）：五类健康分级、多河段按长度加权
- GB 3838-2002《地表水环境质量标准》表 1：单因子水质定类
- SL 395-2007 湖泊（水库）营养状态评价标准：EI 赋分表、线性插值、等权平均

只用 Python 标准库。
"""
import argparse
import csv
import io
import json
import math
import os
import sys

__version__ = '0.1.0'

# ---------------------------------------------------------------- 赋分表
GRADES = [(90, '一类', '非常健康'), (75, '二类', '健康'), (60, '三类', '亚健康'), (40, '四类', '不健康'), (-1, '五类', '劣态')]

STABILITY = {'稳定': 100, '基本稳定': 75, '次不稳定': 25, '不稳定': 0}

# GB 3838-2002 表 1（I～V 类限值）。dir=-1 表示“越小越好（≤）”，+1 表示“越大越好（≥）”
WQ_LIMITS = {
    '溶解氧': (+1, [7.5, 6, 5, 3, 2]),
    '高锰酸盐指数': (-1, [2, 4, 6, 10, 15]),
    '化学需氧量': (-1, [15, 15, 20, 30, 40]),
    '五日生化需氧量': (-1, [3, 3, 4, 6, 10]),
    '氨氮': (-1, [0.15, 0.5, 1.0, 1.5, 2.0]),
    '总磷': (-1, [0.02, 0.1, 0.2, 0.3, 0.4]),          # 河流
    '总磷(湖库)': (-1, [0.01, 0.025, 0.05, 0.1, 0.2]),
    '总氮': (-1, [0.2, 0.5, 1.0, 1.5, 2.0]),           # 湖库
    '氟化物': (-1, [1.0, 1.0, 1.0, 1.5, 1.5]),
    '石油类': (-1, [0.05, 0.05, 0.05, 0.5, 1.0]),
}
WQ_CLASS = ['I', 'II', 'III', 'IV', 'V', '劣V']
WQ_SCORE = {'I': 100, 'II': 90, 'III': 75, 'IV': 60, 'V': 40, '劣V': 0}
WQ_REQUIRED = ['pH', '溶解氧', '高锰酸盐指数', '氨氮', '总磷']

# SL 395-2007 湖泊营养状态评价标准：EI 赋分 -> TP、TN、叶绿素a（mg/L）、高锰酸盐指数、透明度（m）
EI_TABLE = [
    (10, 0.001, 0.02, 0.0005, 0.15, 10),
    (20, 0.004, 0.05, 0.0010, 0.4, 5.0),
    (30, 0.010, 0.10, 0.0020, 1.0, 3.0),
    (40, 0.025, 0.30, 0.0040, 2.0, 1.5),
    (50, 0.050, 0.50, 0.0100, 4.0, 1.0),
    (60, 0.100, 1.00, 0.0260, 8.0, 0.5),
    (70, 0.200, 2.00, 0.0640, 10.0, 0.4),
    (80, 0.600, 6.00, 0.1600, 25.0, 0.3),
    (90, 0.900, 9.00, 0.4000, 40.0, 0.2),
    (100, 1.300, 16.00, 1.0000, 60.0, 0.12),
]
EI_ITEMS = ['总磷', '总氮', '叶绿素a', '高锰酸盐指数', '透明度']

# B 类推荐权重（附件 3）；C 类权重（附件 4）
W_B_RIVER = {'岸线自然状况': 0.2, '生态流量满足程度': 0.15, '水质优劣程度': 0.15,
             '鱼类': 0.2, '防洪达标率': 0.15, '公众满意度': 0.15}
W_B_LAKE = {'岸线自然状况': 0.2, '最低生态水位满足程度': 0.1, '水质优劣程度': 0.1, '湖泊营养状态': 0.1,
            '鱼类': 0.1, '浮游植物密度': 0.1, '公众满意度': 0.3}
W_C = {'岸线自然状况': 0.4, '水质优劣程度': 0.4, '公众满意度': 0.2}
CRITERIA = {'岸线自然状况': '盆', '生态流量满足程度': '水', '最低生态水位满足程度': '水', '水质优劣程度': '水',
            '湖泊营养状态': '水', '鱼类': '生物', '浮游植物密度': '生物', '防洪达标率': '社会服务功能',
            '公众满意度': '社会服务功能'}

HINTS = {
    '岸线自然状况': '查岸坡松动、冲刷段和硬化护岸；能改生态护岸的段落列进“一河一策”',
    '生态流量满足程度': '核对生态流量目标是否已批复、上游电站/闸坝下泄是否落实，枯水期是关键',
    '最低生态水位满足程度': '查枯水期取水和闸坝调度，必要时补水',
    '水质优劣程度': '看最差的那项指标，排查对应的入河排污口、面源和内源',
    '湖泊营养状态': '控磷为主，查入湖河流总磷和底泥',
    '鱼类': '查拦河建筑物阻隔、栖息地破坏和外来种；数据缺就安排一次专业调查（3 年 1 次）',
    '浮游植物密度': '与营养状态一起看，预防水华',
    '防洪达标率': '列出未达标堤段和穿堤建筑物，排进防洪工程计划',
    '公众满意度': '看问卷里“不满意的原因”，多数是垃圾、异味、乱占乱建，属于日常管护能解决的',
}


# ---------------------------------------------------------------- 工具函数
def interp(x, pts):
    """分段线性插值；pts 为 [(x, score)...]，x 单调；两端外取端点分。"""
    pts = sorted(pts)
    if x <= pts[0][0]:
        return float(pts[0][1])
    if x >= pts[-1][0]:
        return float(pts[-1][1])
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x0 <= x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return float(pts[-1][1])


def num(v):
    if v is None:
        return None
    s = str(v).strip().replace('，', '').replace(',', '').rstrip('%')
    if s == '' or s in ('-', '—', '无', '/'):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def r2(x):
    return None if x is None else round(x + 1e-12, 2)


def grade(score):
    for lo, cls, name in GRADES:
        if score >= lo:
            return cls, name
    return GRADES[-1][1], GRADES[-1][2]


def classify(kind, area):
    """附件：A ≥3000 km²（湖 ≥20），B 200～3000（湖 5～20），C <200（湖 <5）。"""
    if area is None:
        return None
    if kind == '湖泊':
        return 'A' if area >= 20 else ('B' if area >= 5 else 'C')
    return 'A' if area >= 3000 else ('B' if area >= 200 else 'C')


# ---------------------------------------------------------------- 单项赋分
def score_stability(v):
    v = (v or '').strip()
    if v in STABILITY:
        return float(STABILITY[v])
    n = num(v)
    return n


def score_veg_reference(cur, ref):
    """参考点比对法（表 2）：变化百分比 = (参考 - 现状)/参考×100。"""
    if cur is None or ref is None or ref <= 0:
        return None
    ch = max(0.0, (ref - cur) / ref * 100)
    return interp(ch, [(5, 100), (10, 75), (25, 50), (50, 25), (75, 0)])


def score_veg_direct(cov):
    """直接评判法（表 3）：0→0、10→25、40→50、75→75、100→100 分段线性。"""
    if cov is None:
        return None
    return interp(cov, [(0, 0), (10, 25), (40, 50), (75, 75), (100, 100)])


def natural_shore_rate(total, hard):
    if total is None or total <= 0 or hard is None:
        return None
    return max(0.0, (total - hard) / total * 100)


def score_natural_shore(rate):
    """自然岸线法（表 4）：分档取值，不插值。"""
    if rate is None:
        return None
    for lo, s in ((95, 100), (90, 80), (80, 60), (70, 40), (60, 20)):
        if rate > lo:
            return float(s)
    return 0.0


def score_eco_flow(dry_pct, wet_pct):
    """表 5：枯水期/丰水期最小日均流量占比，取低分。<5%（丰水 <10%）按 0 分。"""
    res = []
    if dry_pct is not None:
        res.append(0.0 if dry_pct < 5 else interp(dry_pct, [(5, 20), (10, 40), (20, 80), (30, 100)]))
    if wet_pct is not None:
        res.append(0.0 if wet_pct < 10 else interp(wet_pct, [(10, 20), (30, 40), (40, 80), (50, 100)]))
    return min(res) if res else None


def score_runoff_keep(p):
    """表 6：径流长度/水面面积保有率。"""
    return None if p is None else interp(p, [(50, 0), (60, 25), (70, 50), (80, 75), (90, 100)])


def score_min_level_grade(g):
    table = {'均高于': 100, '日均低于': 75, '3d低于': 50, '7d低于': 30, '60d低于': 0}
    g = (g or '').strip().replace(' ', '')
    if g in table:
        return float(table[g])
    return num(g)


def min_level_grade(levels, min_level):
    """表 7：按日均水位序列判等级。返回 (分, 说明)。"""
    def mov(n):
        return [sum(levels[i - n + 1:i + 1]) / n for i in range(n - 1, len(levels))]
    if not levels:
        return None, '没有水位数据'
    if len(levels) >= 60 and any(v < min_level for v in mov(60)):
        return 0.0, '60d 滑动平均水位低于最低生态水位'
    if len(levels) >= 7 and any(v < min_level for v in mov(7)):
        return 30.0, '7d 滑动平均水位低于最低生态水位'
    if len(levels) >= 3 and any(v < min_level for v in mov(3)):
        return 50.0, '3d 滑动平均低于、7d 滑动平均不低于最低生态水位'
    if any(v < min_level for v in levels):
        return 75.0, '有日均水位低于、3d 滑动平均不低于最低生态水位'
    return 100.0, '年内日均水位均高于最低生态水位'


def wq_class_one(name, value, lake=False):
    """单个指标定类：返回 'I'..'劣V'。pH 在 6～9 之外按劣V。"""
    if value is None:
        return None
    if name == 'pH':
        return 'I' if 6 <= value <= 9 else '劣V'
    key = name
    if name == '总磷' and lake:
        key = '总磷(湖库)'
    if key not in WQ_LIMITS:
        return None
    d, lim = WQ_LIMITS[key]
    for i, L in enumerate(lim):
        if (d < 0 and value <= L + 1e-12) or (d > 0 and value >= L - 1e-12):
            return WQ_CLASS[i]
    return '劣V'


def wq_evaluate(means, lake=False):
    """单因子评价：取最差类别。means: {指标: 年均值}。河流不评总氮（GB 3838 总氮限值用于湖库）。"""
    detail = []
    worst = None
    for name, v in means.items():
        if v is None or (name == '总氮' and not lake):
            continue
        c = wq_class_one(name, v, lake)
        if c is None:
            continue
        detail.append((name, v, c))
        if worst is None or WQ_CLASS.index(c) > WQ_CLASS.index(worst[2]):
            worst = (name, v, c)
    missing = [k for k in WQ_REQUIRED if means.get(k) is None]
    return worst, detail, missing


def ei_score(item, value):
    """SL 395：把一个指标浓度插值成 EI 赋分；透明度越大越好。"""
    if value is None:
        return None
    col = EI_ITEMS.index(item) + 1
    pts = [(row[col], row[0]) for row in EI_TABLE]
    if item == '透明度':
        pts = sorted(pts)
        return max(0.0, min(100.0, interp(value, pts)))
    # 浓度越大分越高；低于 10 分档按 0～10 线性外推到 0
    if value <= pts[0][0]:
        return max(0.0, 10 * value / pts[0][0])
    return interp(value, pts)


def lake_ei(vals):
    sc = {k: ei_score(k, vals.get(k)) for k in EI_ITEMS if vals.get(k) is not None}
    if not sc:
        return None, {}
    return sum(sc.values()) / len(sc), sc


def ei_state(ei):
    if ei <= 20:
        return '贫营养'
    if ei <= 50:
        return '中营养'
    if ei <= 60:
        return '轻度富营养'
    if ei <= 80:
        return '中度富营养'
    return '重度富营养'


def score_trophic(ei, table='2023'):
    """表 9（2023 通知）：≤20→100、42→80、50→60、65→10、≥70→0。指南 2020 首档是 ≤10。"""
    if ei is None:
        return None
    first = 20 if table == '2023' else 10
    return interp(ei, [(first, 100), (42, 80), (50, 60), (65, 10), (70, 0)])


def score_fish_keep(cur, hist):
    if cur is None or hist is None or hist <= 0:
        return None, None
    foei = cur / hist * 100
    return interp(foei, [(0, 0), (25, 10), (50, 30), (75, 60), (100, 100)]), foei


def shannon(counts):
    tot = sum(counts)
    if tot <= 0:
        return None
    return -sum(c / tot * math.log2(c / tot) for c in counts if c > 0)


def parse_counts(s):
    out = []
    for part in str(s or '').replace('；', ';').replace('，', ';').replace(',', ';').split(';'):
        if ':' in part or '：' in part:
            n = num(part.replace('：', ':').split(':', 1)[1])
            if n is not None and n > 0:
                out.append(n)
    return out


def score_shannon(h):
    return None if h is None else interp(h, [(0, 0), (1, 20), (2, 60), (3, 100)])


def score_phyto(density, base=None):
    if density is None:
        return None, None
    if base:
        m = density / base
        return interp(m, [(1, 100), (10, 60), (50, 40), (100, 20), (150, 0)]), '参考点倍数法'
    return interp(density, [(40, 100), (200, 60), (500, 40), (1000, 30), (5000, 0)]), '直接评判法'


def flood_rate(rda, rd, sl=None, ssl=None):
    """式 (9)：(RDA/RD + SL/SSL) × 1/2 × 100；没有穿堤建筑物时只算堤防。"""
    if rda is None or not rd:
        return None
    if ssl:
        return (rda / rd + (sl or 0) / ssl) / 2 * 100
    return rda / rd * 100


def score_flood(rate):
    return None if rate is None else interp(rate, [(50, 0), (70, 25), (85, 50), (90, 75), (95, 100)])


# ---------------------------------------------------------------- 读表、按河湖汇总
COLUMNS = [
    '河湖名称', '类型', '所属地区', '面积km2', '分类', '河段', '权重长度km或面积km2',
    '岸稳定性', '植被方法', '植被覆盖率%', '乔木现状%', '乔木参考%', '灌木现状%', '灌木参考%', '草本现状%', '草本参考%',
    '岸线总长km', '硬化岸线km',
    'pH', '溶解氧', '高锰酸盐指数', '化学需氧量', '五日生化需氧量', '氨氮', '总磷', '总氮', '氟化物', '石油类',
    '叶绿素a', '透明度', '营养状态指数EI',
    '枯水期最小日均流量占比%', '丰水期最小日均流量占比%', '径流长度保有率%', '生态水量月达标比例%', '最低生态水位等级',
    '鱼类现状种数', '鱼类历史种数', '鱼类多样性H', '鱼类计数', '底栖动物多样性H',
    '浮游植物密度万个每L', '浮游植物历史基点万个每L',
    '防洪要求', '达标堤防长m', '规划堤防长m', '交叉建筑物达标个数', '交叉建筑物总个数',
    '公众满意度', '问卷数',
]
WQ_COLS = ['pH', '溶解氧', '高锰酸盐指数', '化学需氧量', '五日生化需氧量', '氨氮', '总磷', '总氮', '氟化物', '石油类']
RIVER_LEVEL = ['类型', '所属地区', '面积km2', '分类',
               '枯水期最小日均流量占比%', '丰水期最小日均流量占比%', '径流长度保有率%', '生态水量月达标比例%', '最低生态水位等级',
               '鱼类现状种数', '鱼类历史种数', '鱼类多样性H', '鱼类计数', '底栖动物多样性H',
               '浮游植物密度万个每L', '浮游植物历史基点万个每L',
               '防洪要求', '达标堤防长m', '规划堤防长m', '交叉建筑物达标个数', '交叉建筑物总个数', '公众满意度', '问卷数']


def read_rows(path):
    with open(path, encoding='utf-8-sig', newline='') as f:
        rows = [{(k or '').strip(): (v or '').strip() for k, v in r.items()} for r in csv.DictReader(f)]
    return [r for r in rows if r.get('河湖名称')]


def group_rivers(rows):
    order, g = [], {}
    for r in rows:
        k = r['河湖名称']
        if k not in g:
            g[k] = []
            order.append(k)
        g[k].append(r)
    return [(k, g[k]) for k in order]


def first(rows, col):
    for r in rows:
        if r.get(col, '') != '':
            return r[col]
    return ''


def wavg(pairs):
    """[(值, 权重)] 加权平均，忽略空值；权重全空时算术平均。"""
    pairs = [(v, w) for v, w in pairs if v is not None]
    if not pairs:
        return None
    if all(w for _, w in pairs):
        tw = sum(w for _, w in pairs)
        return sum(v * w for v, w in pairs) / tw
    return sum(v for v, _ in pairs) / len(pairs)


def evaluate_river(name, rows, trophic_table='2023', weights_override=None):
    kind = first(rows, '类型') or '河流'
    lake = kind == '湖泊'
    area = num(first(rows, '面积km2'))
    cls = (first(rows, '分类') or classify(kind, area) or '').upper()
    notes, warn = [], []
    if not cls:
        cls = 'C'
        warn.append('没填面积也没填分类，按 C 类算')
    ind, info = {}, {}

    # 1 岸线自然状况：逐河段算，再按长度加权
    bs_pairs, pc_pairs, seg = [], [], []
    for r in rows:
        w = num(r.get('权重长度km或面积km2'))
        bs = score_stability(r.get('岸稳定性'))
        meth = r.get('植被方法') or ('自然岸线法' if num(r.get('岸线总长km')) else ('直接评判法' if num(r.get('植被覆盖率%')) is not None else ('参考点比对法' if num(r.get('乔木参考%')) else '')))
        pc, extra = None, ''
        if meth == '自然岸线法':
            rate = natural_shore_rate(num(r.get('岸线总长km')), num(r.get('硬化岸线km')))
            pc = score_natural_shore(rate)
            extra = '' if rate is None else f'自然岸线率 {rate:.1f}%'
        elif meth == '直接评判法':
            pc = score_veg_direct(num(r.get('植被覆盖率%')))
            extra = f"植被覆盖率 {r.get('植被覆盖率%')}%"
        elif meth == '参考点比对法':
            parts = [score_veg_reference(num(r.get(a + '现状%')), num(r.get(a + '参考%'))) for a in ('乔木', '灌木', '草本')]
            parts = [p for p in parts if p is not None]
            pc = sum(parts) / len(parts) if parts else None
            if parts and len(parts) < 3:
                warn.append(f"{r.get('河段') or '某河段'} 参考点比对法只给了 {len(parts)} 层，按已给的层平均")
        bs_pairs.append((bs, w))
        pc_pairs.append((pc, w))
        seg.append({'河段': r.get('河段') or '-', '权重': w, '岸稳定性': r.get('岸稳定性') or '-', '岸稳定性赋分': r2(bs),
                    '植被方法': meth or '-', '植被说明': extra, '植被赋分': r2(pc)})
    BS, PC = wavg(bs_pairs), wavg(pc_pairs)
    info['岸线'] = {'河段': seg, '岸稳定性综合': r2(BS), '植被综合': r2(PC)}
    if BS is not None and PC is not None:
        ind['岸线自然状况'] = 0.4 * BS + 0.6 * PC
    elif BS is not None or PC is not None:
        warn.append('岸线自然状况只有一半数据（稳定性或植被缺一），没有算')

    # 3 水质：各断面按代表长度加权求年均值，再单因子定类
    means = {}
    for col in WQ_COLS:
        means[col] = wavg([(num(r.get(col)), num(r.get('权重长度km或面积km2'))) for r in rows])
    worst, detail, missing = wq_evaluate(means, lake)
    info['水质'] = {'年均值': {k: (None if v is None else round(v, 4)) for k, v in means.items() if v is not None},
                  '各项类别': detail, '最差': worst, '缺必选项': missing}
    if worst:
        ind['水质优劣程度'] = float(WQ_SCORE[worst[2]])
        if missing:
            warn.append('水质至少要评 pH、溶解氧、高锰酸盐指数、氨氮、总磷 5 项，缺：' + '、'.join(missing))

    # 公众满意度
    ps = num(first(rows, '公众满意度'))
    nq = num(first(rows, '问卷数'))
    if ps is not None:
        ind['公众满意度'] = ps
        need = 30 if cls == 'C' else 100
        if nq is not None and nq < need:
            warn.append(f'{cls} 类河湖问卷不宜少于 {need} 份，现在只有 {int(nq)} 份')

    if cls in ('A', 'B'):
        if not lake:
            dry, wet = num(first(rows, '枯水期最小日均流量占比%')), num(first(rows, '丰水期最小日均流量占比%'))
            keep, monthly = num(first(rows, '径流长度保有率%')), num(first(rows, '生态水量月达标比例%'))
            if dry is not None or wet is not None:
                ind['生态流量满足程度'] = score_eco_flow(dry, wet)
                info['生态流量'] = f'最小日均流量占比法：枯水期 {dry}%、丰水期 {wet}%，取低分'
                if dry is None or wet is None:
                    warn.append('生态流量只给了一个水期，按这一期赋分；规范要求丰、枯两期取低分')
            elif keep is not None:
                ind['生态流量满足程度'] = score_runoff_keep(keep)
                info['生态流量'] = f'径流长度/水面面积保有率法：{keep}%'
            elif monthly is not None:
                ind['生态流量满足程度'] = monthly
                info['生态流量'] = f'生态水量满足程度：月均流量达标比例 {monthly}% × 100'
        else:
            g = first(rows, '最低生态水位等级')
            if g:
                ind['最低生态水位满足程度'] = score_min_level_grade(g)
            # 湖泊营养状态：各点位 EI 按面积加权
            eis = []
            for r in rows:
                e = num(r.get('营养状态指数EI'))
                if e is None:
                    vals = {'总磷': num(r.get('总磷')), '总氮': num(r.get('总氮')), '叶绿素a': num(r.get('叶绿素a')),
                            '高锰酸盐指数': num(r.get('高锰酸盐指数')), '透明度': num(r.get('透明度'))}
                    e, _ = lake_ei(vals)
                eis.append((e, num(r.get('权重长度km或面积km2'))))
            EI = wavg(eis)
            if EI is not None:
                ind['湖泊营养状态'] = score_trophic(EI, trophic_table)
                info['营养状态'] = f'EI={EI:.1f}（{ei_state(EI)}），赋分表按{"2023 通知（≤20 满分）" if trophic_table == "2023" else "2020 指南（≤10 满分）"}'
            dens = num(first(rows, '浮游植物密度万个每L'))
            s, how = score_phyto(dens, num(first(rows, '浮游植物历史基点万个每L')))
            if s is not None:
                ind['浮游植物密度'] = s
                info['浮游植物'] = f'{how}：{dens} 万个/L'
        # 鱼类
        cur, hist = num(first(rows, '鱼类现状种数')), num(first(rows, '鱼类历史种数'))
        s, foei = score_fish_keep(cur, hist)
        if s is not None:
            ind['鱼类'] = s
            info['鱼类'] = f'鱼类保有指数 {foei:.1f}%（{int(cur)}/{int(hist)} 种，不含外来种）'
        else:
            h = num(first(rows, '鱼类多样性H'))
            if h is None and first(rows, '鱼类计数'):
                h = shannon(parse_counts(first(rows, '鱼类计数')))
            src = '鱼类多样性指数'
            if h is None:
                h = num(first(rows, '底栖动物多样性H'))
                src = '大型底栖无脊椎动物多样性指数（替代）'
            if h is not None:
                ind['鱼类'] = score_shannon(h)
                info['鱼类'] = f"{src} H'={h:.3f}"
        # 防洪
        if not lake:
            need = first(rows, '防洪要求')
            if need in ('无', '否', '没有', 'N', 'n', 'no'):
                info['防洪'] = '无防洪要求，合理缺项，权重转给公众满意度'
            else:
                rate = flood_rate(num(first(rows, '达标堤防长m')), num(first(rows, '规划堤防长m')),
                                  num(first(rows, '交叉建筑物达标个数')), num(first(rows, '交叉建筑物总个数')))
                if rate is not None:
                    ind['防洪达标率'] = score_flood(rate)
                    info['防洪'] = f'防洪达标率 {rate:.1f}%'

    # 权重
    if weights_override and cls in weights_override:
        W = dict(weights_override[cls].get('湖泊' if lake else '河流', weights_override[cls]))
    elif cls == 'C':
        W = dict(W_C)
    else:
        W = dict(W_B_LAKE if lake else W_B_RIVER)
        if cls == 'A':
            notes.append('A 类原则上要按《指南》构建完整指标体系、权重由专家确定；这里只算档案指标，权重借用 B 类推荐权重，仅供填档案和自查')
    if not lake and cls in ('A', 'B') and '防洪' in info and info['防洪'].startswith('无防洪要求'):
        W['公众满意度'] = W.get('公众满意度', 0) + W.pop('防洪达标率', 0)

    missing_ind = [k for k in W if ind.get(k) is None]
    have = {k: W[k] for k in W if ind.get(k) is not None}
    total_w = sum(have.values())
    score = sum(ind[k] * w for k, w in have.items()) / total_w if total_w else None
    complete = not missing_ind and score is not None
    if score is not None:
        g = grade(score)
    else:
        g = ('-', '-')
    low = [(k, ind[k]) for k in W if ind.get(k) is not None and ind[k] < 60]
    return {
        '河湖名称': name, '类型': kind, '所属地区': first(rows, '所属地区'), '面积km2': area, '分类': cls,
        '指标': {k: r2(v) for k, v in ind.items() if k in W}, '权重': W, '缺项': missing_ind,
        '综合赋分': r2(score), '完整': complete, '健康类别': g[0], '健康状态': g[1],
        '说明': info, '提醒': warn, '备注': notes,
        '问题': [(k, r2(v), HINTS.get(k, '')) for k, v in low],
        '河段数': len(rows),
    }


# ---------------------------------------------------------------- 输出
def md_river(res):
    L = []
    L.append(f"## {res['河湖名称']}（{res['类型']}，{res['分类']} 类）")
    L.append('')
    sc = '-' if res['综合赋分'] is None else f"{res['综合赋分']:.2f}"
    state = f"{res['健康类别']}河湖（{res['健康状态']}）" if res['完整'] else f"数据不全，暂算 {res['健康类别']}（{res['健康状态']}），缺：{'、'.join(res['缺项'])}"
    L.append(f"- 所属地区：{res['所属地区'] or '-'}；面积：{res['面积km2'] if res['面积km2'] is not None else '-'} km²；河段/湖区 {res['河段数']} 个")
    L.append(f"- **综合赋分 {sc}，{state}**")
    L.append('')
    L.append('| 准则层 | 指标 | 权重 | 赋分 | 加权分 |')
    L.append('|---|---|---|---|---|')
    for k, w in res['权重'].items():
        v = res['指标'].get(k)
        L.append(f"| {CRITERIA.get(k, '')} | {k} | {w:g} | {'-' if v is None else f'{v:.2f}'} | {'-' if v is None else f'{v * w:.2f}'} |")
    L.append('')
    a = res['说明'].get('岸线')
    if a:
        L.append('岸线自然状况 = 0.4 × 岸稳定性 + 0.6 × 岸带植被覆盖率（逐河段按长度加权）')
        L.append('')
        L.append('| 河段 | 长度/面积 | 岸稳定性 | 赋分 | 植被方法 | 说明 | 植被赋分 |')
        L.append('|---|---|---|---|---|---|---|')
        for s in a['河段']:
            L.append(f"| {s['河段']} | {s['权重'] if s['权重'] is not None else '-'} | {s['岸稳定性']} | {s['岸稳定性赋分'] if s['岸稳定性赋分'] is not None else '-'} | {s['植被方法']} | {s['植被说明'] or '-'} | {s['植被赋分'] if s['植被赋分'] is not None else '-'} |")
        L.append(f"| 综合 | | | {a['岸稳定性综合'] if a['岸稳定性综合'] is not None else '-'} | | | {a['植被综合'] if a['植被综合'] is not None else '-'} |")
        L.append('')
    q = res['说明'].get('水质')
    if q and q['最差']:
        n, v, c = q['最差']
        L.append(f"水质：按 GB 3838-2002 单因子评价，最差指标 **{n} {v:.4g}，{c} 类**，赋 {WQ_SCORE[c]} 分。各项年均值：" +
                 '；'.join(f'{a} {b:.4g}（{cc}）' for a, b, cc in q['各项类别']))
        L.append('')
    for k in ('生态流量', '营养状态', '浮游植物', '鱼类', '防洪'):
        if k in res['说明']:
            L.append(f"- {k}：{res['说明'][k]}")
    if res['问题']:
        L.append('')
        L.append('**存在问题与治理对策（赋分低于 60 的指标）**')
        for k, v, h in res['问题']:
            L.append(f'- {k} {v:.2f} 分：{h}')
    for w in res['提醒']:
        L.append(f'- ⚠ {w}')
    for n in res['备注']:
        L.append(f'- 注：{n}')
    L.append('')
    return '\n'.join(L)


def md_c_table(res):
    """仿附件 4《C 类河湖健康评价表》。"""
    a = res['说明'].get('岸线', {'河段': [], '岸稳定性综合': None, '植被综合': None})
    q = res['说明'].get('水质', {}).get('最差')
    L = [f"### C 类河湖健康评价表：{res['河湖名称']}", '',
         '| 项目 | 内容 |', '|---|---|',
         f"| 河湖名称 | {res['河湖名称']} |", f"| 所属地区 | {res['所属地区'] or ''} |",
         f"| 流域面积/常年水面面积（km²） | {res['面积km2'] if res['面积km2'] is not None else ''} |",
         f"| 综合赋分 | {'' if res['综合赋分'] is None else res['综合赋分']} |",
         f"| 健康状态 | {res['健康类别']}（{res['健康状态']}）{'' if res['完整'] else '（数据不全）'} |"]
    for i, s in enumerate(a['河段'], 1):
        L.append(f"| 岸线自然状况（0.4）：河段{i}（{s['河段']}）岸稳定性特征 | {s['岸稳定性']} |")
    L.append(f"| 河（湖）岸稳定性综合赋分 | {'' if a['岸稳定性综合'] is None else a['岸稳定性综合']} |")
    for i, s in enumerate(a['河段'], 1):
        L.append(f"| 河段{i}（{s['河段']}）岸带植被覆盖率 | {s['植被说明'] or ''} |")
    L.append(f"| 岸带植被覆盖率综合赋分 | {'' if a['植被综合'] is None else a['植被综合']} |")
    L.append(f"| 岸线自然状况指标得分 | {res['指标'].get('岸线自然状况', '')} |")
    L.append(f"| 水质优劣程度（0.4）：最差水质指标 | {q[0] if q else ''} |")
    L.append(f"| 最差水质指标值 | {('%.4g（%s 类）' % (q[1], q[2])) if q else ''} |")
    L.append(f"| 水质指标得分 | {res['指标'].get('水质优劣程度', '')} |")
    L.append(f"| 公众满意度（0.2）：问卷发放数量 | {first_val(res, '问卷数')} |")
    L.append(f"| 公众赋分平均值（指标得分） | {res['指标'].get('公众满意度', '')} |")
    prob = '；'.join(f'{k}偏低（{v}分）：{h}' for k, v, h in res['问题']) or '各项指标均不低于 60 分，保持日常管护'
    L.append(f'| 存在问题与治理对策 | {prob} |')
    L.append('')
    return '\n'.join(L)


def first_val(res, col):
    return res.get('_问卷数', '')


def _round(o):
    if isinstance(o, float):
        return round(o, 4)
    if isinstance(o, dict):
        return {k: _round(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_round(v) for v in o]
    return o


def cmd_score(args):
    rows = read_rows(args.csv)
    if not rows:
        print('表里没有数据行（至少要有“河湖名称”列）', file=sys.stderr)
        return 2
    wo = None
    if args.weights:
        with open(args.weights, encoding='utf-8') as f:
            wo = json.load(f)
    results = []
    for name, rs in group_rivers(rows):
        res = evaluate_river(name, rs, args.trophic_table, wo)
        nq = num(first(rs, '问卷数'))
        res['_问卷数'] = '' if nq is None else int(nq)
        results.append(res)
    os.makedirs(args.out, exist_ok=True)
    # 汇总 CSV
    keys = ['岸线自然状况', '生态流量满足程度', '最低生态水位满足程度', '水质优劣程度', '湖泊营养状态', '鱼类', '浮游植物密度', '防洪达标率', '公众满意度']
    with open(os.path.join(args.out, 'summary.csv'), 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['河湖名称', '类型', '分类', '所属地区', '面积km2'] + keys + ['综合赋分', '健康类别', '健康状态', '数据完整', '缺项', '低于60分的指标'])
        for r in results:
            w.writerow([r['河湖名称'], r['类型'], r['分类'], r['所属地区'], r['面积km2']] +
                       [r['指标'].get(k, '') for k in keys] +
                       [r['综合赋分'], r['健康类别'], r['健康状态'], '是' if r['完整'] else '否', '、'.join(r['缺项']),
                        '、'.join(k for k, _, _ in r['问题'])])
    cnt = {}
    for r in results:
        if r['完整']:
            cnt[r['健康类别']] = cnt.get(r['健康类别'], 0) + 1
    head = [f'# 河湖健康评价汇总（river-health-cn {__version__}）', '',
            f'共 {len(results)} 条河湖，数据完整 {sum(1 for r in results if r["完整"])} 条。' +
            ('分类：' + '，'.join(f'{k} {v} 条' for k, v in sorted(cnt.items(), key=lambda x: ['一类', '二类', '三类', '四类', '五类'].index(x[0]))) if cnt else ''), '',
            '| 河湖 | 分类 | 综合赋分 | 健康状态 | 低于 60 分的指标 |', '|---|---|---|---|---|']
    for r in results:
        head.append(f"| {r['河湖名称']} | {r['分类']} | {'-' if r['综合赋分'] is None else r['综合赋分']} | "
                    f"{(r['健康类别'] + '（' + r['健康状态'] + '）') if r['完整'] else '数据不全'} | {'、'.join(k for k, _, _ in r['问题']) or '-'} |")
    head.append('')
    head.append('> 赋分依据：水利部河湖管理司 2023-07-05 通知附件 1～4（档案指标）、《河湖健康评价指南（试行）》（2020）分级、GB 3838-2002、SL 395-2007。'
                'SL/T 793-2025《河湖健康评价规范》已于 2026-03-23 实施，本工具未收录其条文；正式报告请按当地要求和新规范核对。')
    head.append('')
    body = [md_river(r) for r in results]
    with open(os.path.join(args.out, 'report.md'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(head) + '\n' + '\n'.join(body))
    cs = [r for r in results if r['分类'] == 'C']
    if cs:
        with open(os.path.join(args.out, 'C类评价表.md'), 'w', encoding='utf-8') as f:
            f.write('# C 类河湖健康评价表\n\n' + '\n'.join(md_c_table(r) for r in cs))
    with open(os.path.join(args.out, 'result.json'), 'w', encoding='utf-8') as f:
        json.dump(_round(results), f, ensure_ascii=False, indent=1, default=str)
    print('\n'.join(head[:3]))
    print(f'输出：{args.out}{os.sep}summary.csv、report.md' + ('、C类评价表.md' if cs else '') + '、result.json')
    if args.strict and any((not r['完整']) or r['问题'] for r in results):
        return 1
    return 0


def cmd_template(args):
    with open(args.path, 'w', encoding='utf-8-sig', newline='') as f:
        csv.writer(f).writerow(COLUMNS)
    print(f'已生成空白表：{args.path}（每个河段或湖区一行；河湖层面的数据填在该河湖任一行即可）')
    return 0


def cmd_wq(args):
    means = {}
    for kv in args.items:
        if '=' not in kv:
            print(f'看不懂：{kv}（写成 指标=数值，例如 氨氮=1.2）', file=sys.stderr)
            return 2
        k, v = kv.split('=', 1)
        means[k.strip()] = num(v)
    worst, detail, missing = wq_evaluate(means, args.lake)
    for n, v, c in detail:
        print(f'{n:<8} {v:>8g}  {c} 类')
    if worst:
        print(f'单因子评价：{worst[2]} 类（最差：{worst[0]}），水质优劣程度赋 {WQ_SCORE[worst[2]]} 分')
    if missing:
        print('注意：至少要评 5 项，缺 ' + '、'.join(missing))
    return 0


def cmd_ei(args):
    vals = {'总磷': args.tp, '总氮': args.tn, '叶绿素a': args.chla, '高锰酸盐指数': args.codmn, '透明度': args.sd}
    ei, sc = lake_ei(vals)
    if ei is None:
        print('至少给一项', file=sys.stderr)
        return 2
    for k, v in sc.items():
        print(f'{k:<8} {vals[k]:>8g} -> {v:.2f}')
    print(f'EI = {ei:.2f}（{ei_state(ei)}），湖泊营养状态赋分 {score_trophic(ei, args.trophic_table):.2f}')
    return 0


def cmd_level(args):
    levels = []
    with open(args.csv, encoding='utf-8-sig', newline='') as f:
        for r in csv.reader(f):
            if len(r) >= 2 and num(r[1]) is not None:
                levels.append(num(r[1]))
    s, why = min_level_grade(levels, args.min_level)
    if s is None:
        print(why)
        return 2
    print(f'{len(levels)} 天日均水位，最低生态水位 {args.min_level:g}：{why}，赋 {s:g} 分')
    return 0


def main(argv=None):
    if hasattr(sys.stdout, 'reconfigure'):
        try:
            sys.stdout.reconfigure(encoding='utf-8')
        except Exception:
            pass
    ap = argparse.ArgumentParser(prog='river_health', description='河湖健康评价/健康档案批量打分（水利部河湖司 2023 档案指标）')
    ap.add_argument('--version', action='version', version=__version__)
    sub = ap.add_subparsers(dest='cmd')
    p = sub.add_parser('template', help='生成空白河段表')
    p.add_argument('path')
    p = sub.add_parser('score', help='批量打分')
    p.add_argument('csv')
    p.add_argument('--out', default='out')
    p.add_argument('--trophic-table', choices=['2023', '2020'], default='2023', help='湖泊营养状态赋分表：2023 通知（默认）或 2020 指南')
    p.add_argument('--weights', help='自定义权重 JSON，如 {"A": {"河流": {"岸线自然状况": 0.2, ...}}}')
    p.add_argument('--strict', action='store_true', help='有数据不全或低于 60 分的指标时退出码为 1')
    p = sub.add_parser('wq', help='单因子水质定类：wq 氨氮=1.2 总磷=0.15 ...')
    p.add_argument('items', nargs='+')
    p.add_argument('--lake', action='store_true', help='湖库（总磷用湖库限值、评总氮）')
    p = sub.add_parser('ei', help='SL 395 湖泊营养状态指数')
    p.add_argument('--tp', type=float)
    p.add_argument('--tn', type=float)
    p.add_argument('--chla', type=float, help='叶绿素a，mg/L（μg/L 要除以 1000）')
    p.add_argument('--codmn', type=float)
    p.add_argument('--sd', type=float, help='透明度，m')
    p.add_argument('--trophic-table', choices=['2023', '2020'], default='2023')
    p = sub.add_parser('level', help='最低生态水位满足程度：读“日期,日均水位”CSV')
    p.add_argument('csv')
    p.add_argument('--min-level', type=float, required=True)
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 0
    return {'template': cmd_template, 'score': cmd_score, 'wq': cmd_wq, 'ei': cmd_ei, 'level': cmd_level}[a.cmd](a)


if __name__ == '__main__':
    sys.exit(main())
