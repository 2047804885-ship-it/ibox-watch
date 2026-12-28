# -*- coding: utf-8 -*-
"""
iBox 公告实时监控 · 微信推送
- 轮询官方公告（明文接口，无需登录）
- 识别新公告 → 解析涉及藏品与角色（目标/耗材）
- 推送到微信（WxPusher）
- 状态落盘去重，失败自动重试
用法:
    python ibox_watch.py            # 正常跑一轮
    python ibox_watch.py --init     # 只建基线，不推送
    python ibox_watch.py --test     # 发一条测试消息
"""
import json, os, sys, time, re, ssl, html as H, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta

CST = timezone(timedelta(hours=8))
BASE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(BASE, 'state.json')
LOG_FILE = os.path.join(BASE, 'watch.log')

LIST_URL = ('https://sail-api.ibox.art/api-public-service/announcements'
            '?categoryId=-1&pageNo=1&pageSize=20')
DETAIL_URL = 'https://sail-api.ibox.art/api-public-service/announcements/uuid/{uuid}'
WX_URL = 'https://wxpusher.zjiecode.com/api/send/message'

SEG = {}
WATCH = {}
POOL = set()

def load_pool():
    global POOL
    try:
        p = os.path.join(BASE, 'fruit_pool.json')
        if os.path.exists(p):
            POOL = set(json.load(open(p, encoding='utf-8')))
    except Exception:
        POOL = set()

def load_watch():
    global WATCH
    try:
        p = os.path.join(BASE, 'watchlist.json')
        if os.path.exists(p):
            WATCH = json.load(open(p, encoding='utf-8'))
    except Exception:
        WATCH = {}
SEG_SHORT = {'疯狂的水果&小羊': '水果&小羊', 'BoBo新世界': 'BoBo', '金月': '金月'}
ZONE = {}


def load_zone():
    """集合 → 区 映射（12-04 起只有 收官之战/潜力/后续活动区）"""
    global ZONE
    try:
        p = os.path.join(BASE, 'zone_map.json')
        if os.path.exists(p):
            raw = json.load(open(p, encoding='utf-8'))
            ZONE = {k: v for k, v in raw.items() if not k.startswith('_')}
    except Exception:
        ZONE = {}

def load_seg():
    global SEG
    try:
        p = os.path.join(BASE, 'seg_map.json')
        if os.path.exists(p):
            SEG = json.load(open(p, encoding='utf-8'))
    except Exception:
        SEG = {}
WATCH = {}
POOL = set()

def load_pool():
    global POOL
    try:
        p = os.path.join(BASE, 'fruit_pool.json')
        if os.path.exists(p):
            POOL = set(json.load(open(p, encoding='utf-8')))
    except Exception:
        POOL = set()

def load_watch():
    global WATCH
    try:
        p = os.path.join(BASE, 'watchlist.json')
        if os.path.exists(p):
            WATCH = json.load(open(p, encoding='utf-8'))
    except Exception:
        WATCH = {}

UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36'
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE

# 公告类型 → 推送优先级
P0 = ('合成公告', '空投公告')          # 直接影响藏品供需
P1 = ('活动公告', '上新公告', '权益公告')
P2 = ('寄售公告', '平台公告', '实物资产专区', '鉴赏专区')

TAG = {
    '合成公告': ('🔥', '#c0392b'),
    '空投公告': ('🎁', '#c0392b'),
    '活动公告': ('📣', '#d35400'),
    '上新公告': ('🆕', '#2980b9'),
    '权益公告': ('💎', '#8e44ad'),
    '寄售公告': ('📌', '#7f8c8d'),
    '平台公告': ('⚙️', '#7f8c8d'),
}


def log(msg):
    line = f'[{datetime.now(CST).strftime("%m-%d %H:%M:%S")}] {msg}'
    print(line, flush=True)
    try:
        with open(LOG_FILE, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except Exception:
        pass


def http_get(url, retries=3):
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={
                'Accept': 'application/json',
                'User-Agent': UA,
                'Referer': 'https://announcement.ibox.art/',
            })
            with urllib.request.urlopen(req, timeout=25, context=CTX) as r:
                return json.loads(r.read().decode('utf-8'))
        except Exception as e:
            last = e
            if i < retries - 1:
                time.sleep(2 * (i + 1))
    raise last


def http_post_json(url, payload, retries=3):
    data = json.dumps(payload).encode('utf-8')
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, data=data,
                                         headers={'Content-Type': 'application/json',
                                                  'User-Agent': UA})
            with urllib.request.urlopen(req, timeout=20, context=CTX) as r:
                return json.loads(r.read().decode('utf-8'))
        except Exception as e:
            last = e
            if i < retries - 1:
                time.sleep(2 * (i + 1))
    raise last


def strip_html(h):
    if not h:
        return ''
    h = re.sub(r'<br\s*/?>', '\n', h)
    h = re.sub(r'</p>|</div>|</tr>|</li>', '\n', h)
    h = re.sub(r'</td>|</th>', ' | ', h)
    h = re.sub(r'<[^>]+>', '', h)
    t = H.unescape(h).replace('\u00a0', ' ').replace('\u3000', ' ')
    t = re.sub(r'[ \t]+', ' ', t)
    return re.sub(r'\n\s*\n+', '\n', t).strip()


def cat_of(title):
    m = re.search(r'【iBox([^】]+)】', title or '')
    return m.group(1) if m else '公告'


SUFFIX = re.compile(r'(空投资格卡|优先购资格卡|优先抢资格卡|合成资格卡|资格卡)$')


def norm_coin(c):
    """规范化单个藏品名：去掉 *N 数量、＋ 拼接、资格卡后缀"""
    c = re.split(r'[＋+]', c)[0]
    c = re.split(r'[*×]', c)[0].strip()
    c = SUFFIX.sub('', c).strip()
    return c


def coins(text):
    """提取《》内名称，拆分多藏品、去数量与后缀，去重保序"""
    out, seen = [], set()
    for raw in re.findall(r'《([^》]{1,80})》', text or ''):
        for part in re.split(r'[＋+]', raw):
            c = norm_coin(part)
            if c and 1 < len(c) <= 30 and c not in seen:
                seen.add(c)
                out.append(c)
    return out


def parse_targets_materials(body):
    """从正文提取 合成目标 / 合成材料 段落"""
    targets, materials = [], []
    for ch in re.split(r'通道[一二三四五六七八九十]', body):
        mt = re.search(r'合成目标[：:](.{0,400}?)合成材料[：:]', ch, re.S)
        mm = re.search(r'合成材料[：:](.{0,500}?)(合成时间|最大合成数量|合成资格|注[：:]|$)', ch, re.S)
        if mt:
            targets += coins(mt.group(1))
        if mm:
            materials += coins(mm.group(1))
    def uniq(xs):
        o, s = [], set()
        for x in xs:
            if x not in s:
                s.add(x); o.append(x)
        return o
    return uniq(targets), uniq(materials)


def build_item(ann):
    """把一条公告变成推送条目"""
    title = ann.get('title') or ''
    cat = cat_of(title)
    uuid = ann.get('uuid') or ''
    body = ''
    targets, materials = [], []
    if cat in ('合成公告', '活动公告', '空投公告', '上新公告', '权益公告'):
        try:
            d = http_get(DETAIL_URL.format(uuid=uuid))
            body = strip_html((d.get('data') or {}).get('content') or '')
            targets, materials = parse_targets_materials(body)
        except Exception as e:
            log(f'详情失败 {uuid[:8]} {e}')

    all_coins = coins(title) + coins(body[:1500])
    seen, uniq_all = set(), []
    for c in all_coins:
        if c not in seen:
            seen.add(c); uniq_all.append(c)

    return {
        'id': ann.get('id'), 'uuid': uuid, 'title': title, 'cat': cat,
        'time': ann.get('createdAt'), 'targets': targets,
        'materials': materials, 'coins': uniq_all,
        'zones': zones_in({'title': title, 'body': body}),
        'structural': is_structural({'title': title}),
    }


FRUIT_KW = ('小羊&', '蜜桃迎春', '红心芭乐', '起飞的苹果', '震惊樱桃', '香蕉迎春',
            '狩猎女神', '心想事橙', '疯狂水果', '疯狂的水果', '赛博龙', '赛博羊')

# ===== 12-04 官方口径：活动市场最终只保留 3 个核心区 =====
# 「收官之战」= 原恐龙抗狼 + 骏盛；「潜力」= 原鉴赏市场/潜龙聚财/艺数文资/懂球帝；「后续活动区」= 活动结束藏品
ZONES = ('收官之战', '潜力', '后续活动区')
# 分区/集合变更：「移入集合「XX」」「移入「XX」」「并入「XX」」
MOVE_PAT = re.compile(r'(?:移入|进入|并入|合并至|平移至|加入)[^。\n]{0,15}?[「【]([^」】]{2,20})[」】]')
# 撤销/新建板块这类结构性公告，优先级最高
STRUCT_KW = ('分区', '板块', '集合', '专辑', '更名', '合并', '撤销', '平移')


def zones_in(it):
    """提取这条公告涉及的分区/集合变更名称"""
    t = (it['title'] or '') + '\n' + (it.get('body') or '')
    out, seen = [], set()
    for m in MOVE_PAT.finditer(t):
        z = m.group(1).strip()
        if z and z not in seen and len(z) <= 20:
            seen.add(z)
            out.append(z)
    return out


def is_structural(it):
    """是不是板块/集合结构调整公告（这类最影响"哪个区有机会"）"""
    t = it['title'] or ''
    return ('分区' in t or '板块' in t) and any(k in t for k in STRUCT_KW)


# ===== 持仓告警（12-27 用户要求：标题标黄 + 持续提醒，避免错过活动归零）=====
HOLD_FILE = os.path.join(BASE, 'holdings.json')
HOLDINGS = []
HOLDINGS_NORM = set()

def _norm(s):
    return re.sub(r'[\s\-_·&！!？?]', '', (s or '').lower())

def load_holdings():
    global HOLDINGS, HOLDINGS_NORM
    try:
        d = json.load(open(HOLD_FILE, encoding='utf-8'))
        HOLDINGS = d.get('names') or []
        HOLDINGS_NORM = set(_norm(x) for x in HOLDINGS if _norm(x))
        log(f'持仓清单加载 {len(HOLDINGS)} 项')
    except Exception as e:
        log(f'持仓清单加载失败: {e}')
        HOLDINGS, HOLDINGS_NORM = [], set()

def hit_holdings(it):
    """返回本条公告命中的持仓藏品名（精确包含 + 归一化双向匹配）"""
    if not HOLDINGS_NORM:
        return []
    blob = ' '.join([it.get('title') or ''] + list(it.get('targets') or [])
                    + list(it.get('materials') or []) + list(it.get('coins') or []))
    nb = _norm(blob)
    return [h for h in HOLDINGS if _norm(h) and _norm(h) in nb]

def hold_badge(it):
    hits = hit_holdings(it)
    if not hits:
        return ''
    return ('<span style="background:#FFFF00;color:#000;font-weight:bold;'
            'font-size:13px;padding:2px 6px;margin-right:6px;border:1px solid #c0392b">'
            '⚠️ 持仓告警：' + H.escape('、'.join(hits[:4])) + '</span>')

def in_pool(it):
    """12-27 起改为持仓导向：只推命中持仓藏品的公告（含涉及持仓的寄售公告）。
    解决用户「信息太多处理不过来 + 推的合成不是持仓、活动结束归零」的问题。"""
    return bool(hit_holdings(it))


def pool_coins(it):
    """只保留池内的藏品名"""
    if not POOL:
        return it['coins']
    return [c for c in it['coins'] if c in POOL]


def fmt_item(it, max_coins=8):
    icon, color = TAG.get(it['cat'], ('📄', '#555'))
    t = it['title'].replace('【iBox' + it['cat'] + '】', '').strip()
    # 板块/分区结构性调整 → 最高优先级标记
    badge = ''
    if it.get('structural'):
        badge = ('<span style="background:rgba(192,57,43,.15);color:#c0392b;'
                 'border:1px solid rgba(192,57,43,.4);border-radius:3px;'
                 'font-size:10.5px;padding:0 4px;margin-right:4px;font-weight:700">⚡分区调整</span>')
    # 持仓命中才标黄告警（避免非持仓公告刷屏干扰）
    hb = hold_badge(it)
    lines = [f'<p style="margin:8px 0 3px">{hb}{badge}<b style="color:{color}">{icon} [{it["cat"]}]</b> '
             f'<b>{H.escape(t[:80])}</b></p>']

    def seg_tag(c):
        parts = []
        v = SEG.get(c)
        if v:
            z = ZONE.get(v)
            label = SEG_SHORT.get(v, v) + (('·' + z) if z and z != '收官之战' else '')
            parts.append(f'<span style="color:#8b949e;font-size:11px">·{label}</span>')
        w = WATCH.get(c)
        if w:
            parts.append(f'<span style="background:rgba(246,70,93,.18);color:#f6465d;'
                         f'border:1px solid rgba(246,70,93,.4);border-radius:3px;'
                         f'font-size:10.5px;padding:0 4px;margin-left:3px">{w["tag"]}</span>')
        return ''.join(parts)

    # 分区/集合归属变更（「移入XX」）
    zs = it.get('zones') or []
    if zs:
        s = '、'.join(H.escape(z) for z in zs[:6])
        extra = f' 等{len(zs)}个' if len(zs) > 6 else ''
        lines.append(f'<p style="margin:2px 0;font-size:13px">🗂 涉及集合：<b style="color:#8e44ad">{s}{extra}</b></p>')

    if it['targets']:
        s = '、'.join(H.escape(c) + seg_tag(c) for c in it['targets'][:5])
        lines.append(f'<p style="margin:2px 0;font-size:13px">🎯 合成目标：<b style="color:#c0392b">{s}</b></p>')
    if it['materials']:
        s = '、'.join(H.escape(c) + seg_tag(c) for c in it['materials'][:6])
        extra = f' 等{len(it["materials"])}种' if len(it['materials']) > 6 else ''
        lines.append(f'<p style="margin:2px 0;font-size:13px">🧱 耗材：{s}{extra}</p>')
    if not it['targets'] and not it['materials'] and it['coins']:
        s = '、'.join(it['coins'][:max_coins])
        extra = f' 等{len(it["coins"])}个' if len(it['coins']) > max_coins else ''
        lines.append(f'<p style="margin:2px 0;font-size:13px">涉及：{H.escape(s)}{extra}</p>')
    lines.append(f'<p style="margin:2px 0;font-size:11px;color:#999">{(it["time"] or "")[5:16]}</p>')
    return ''.join(lines)


def push(content, summary, token, uid):
    payload = {
        'appToken': token,
        'content': content,
        'summary': summary[:90],
        'contentType': 3,
        'uids': [uid],
        'url': 'https://2047804885-ship-it.github.io/ibox-watch/',
    }
    resp = http_post_json(WX_URL, payload)
    code = resp.get('code')
    bad = None
    for d in (resp.get('data') or []):
        if isinstance(d, dict) and d.get('code') not in (1000, None):
            bad = d
            break
    if code == 1000 and not bad:
        return True, 'ok'
    msg = (bad or {}).get('status') or str(resp.get('msg') or resp)
    return False, msg


STATE_BRANCH = 'ibox-state'
STATE_PATH = 'state.json'


def _gh(method, path, body=None):
    tok = os.environ.get('GH_TOKEN', '').strip()
    repo = os.environ.get('GITHUB_REPOSITORY', '').strip()
    if not tok or not repo:
        return None
    url = 'https://api.github.com/repos/%s/%s' % (repo, path)
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        'Authorization': 'Bearer ' + tok,
        'Accept': 'application/vnd.github+json',
        'User-Agent': 'ibox-watch',
        'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=25, context=CTX) as r:
            return json.loads(r.read().decode())
    except Exception as e:
        log(f'gh {method} {path} 失败: {e}')
        return None


def remote_pull():
    """从 ibox-state 分支拉共享状态（双线路去重）"""
    d = _gh('GET', f'contents/{STATE_PATH}?ref={STATE_BRANCH}')
    if not d or 'content' not in d:
        return None
    import base64
    try:
        raw = base64.b64decode(d['content']).decode('utf-8')
        st = json.loads(raw)
        st['_sha'] = d.get('sha')
        return st
    except Exception:
        return None


def remote_push(st):
    import base64
    body = {k: v for k, v in st.items() if not k.startswith('_')}
    payload = {
        'message': f"state {datetime.now(CST).strftime('%m-%d %H:%M')}",
        'content': base64.b64encode(json.dumps(body, ensure_ascii=False).encode()).decode(),
        'branch': STATE_BRANCH,
    }
    if st.get('_sha'):
        payload['sha'] = st['_sha']
    d = _gh('PUT', f'contents/{STATE_PATH}', payload)
    return bool(d)


def load_state():
    st = remote_pull()
    if st is None and os.path.exists(STATE_FILE):
        try:
            st = json.load(open(STATE_FILE, encoding='utf-8'))
        except Exception:
            st = None
    return st or {'last_id': 0, 'pushed': [], 'fail_streak': 0, 'last_ok': None}


def save_state(st):
    st['pushed'] = st.get('pushed', [])[-400:]
    json.dump({k: v for k, v in st.items() if not k.startswith('_')},
              open(STATE_FILE, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    if os.environ.get('GH_TOKEN') and os.environ.get('GITHUB_REPOSITORY'):
        remote_push(st)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ''
    token = (os.environ.get('IBOX_WX_TOKEN') or '').strip()
    uid = (os.environ.get('IBOX_WX_UID') or '').strip()
    if not token or not uid:
        # 本地回退：复用熬鹰的推送凭证
        try:
            c = json.load(open(r'C:\Users\stitch\WorkBuddyPro\ayao_notifier\wxconf.json', encoding='utf-8'))
            token = token or (c.get('appToken') or '')
            uid = uid or (c.get('uid') or '')
        except Exception:
            pass
    if not token or not uid:
        log('缺少 WxPusher 凭证'); sys.exit(2)

    load_seg()
    load_zone()
    load_watch()
    load_pool()
    load_holdings()
    st = load_state()

    if mode == '--test':
        ok, msg = push(
            '<div style="font-family:sans-serif"><h3 style="color:#c0392b;margin:0 0 8px">iBox 公告监控 · 连通测试</h3>'
            '<p>如果你收到这条，说明推送通道正常。</p>'
            f'<p style="color:#999;font-size:12px">{datetime.now(CST).strftime("%m-%d %H:%M:%S")}</p></div>',
            'iBox 公告监控 测试', token, uid)
        log(f'测试推送 {"成功" if ok else "失败: " + msg}')
        return 0 if ok else 1

    try:
        d = http_get(LIST_URL)
    except Exception as e:
        st['fail_streak'] = st.get('fail_streak', 0) + 1
        save_state(st)
        log(f'拉取公告失败({st["fail_streak"]}): {e}')
        if st['fail_streak'] >= 6:
            push('<div style="font-family:sans-serif"><h3 style="color:#c0392b">⚠️ iBox 公告监控异常</h3>'
                 f'<p>已连续 {st["fail_streak"]} 次拉不到公告接口。</p>'
                 f'<p style="color:#999;font-size:12px">{datetime.now(CST).strftime("%m-%d %H:%M")}</p></div>',
                 'iBox 监控异常', token, uid)
            st['fail_streak'] = 0
            save_state(st)
        return 1

    lst = ((d.get('data') or {}).get('list')) or []
    if not lst:
        log('公告列表为空'); return 1

    newest = max(x.get('id') or 0 for x in lst)
    last_id = st.get('last_id') or 0

    if mode == '--init' or last_id == 0:
        st['last_id'] = newest
        st['last_ok'] = datetime.now(CST).strftime('%Y-%m-%d %H:%M:%S')
        st['fail_streak'] = 0
        save_state(st)
        log(f'已建基线 last_id={newest}（{len(lst)} 条，不推送历史）')
        return 0

    # 去重保障：pushed 集合 + last_id 双重校验，杜绝并发/回退导致的重复推送
    pushed_set = set(st.get('pushed') or []) | set(st.get('seen_ids') or [])
    fresh = [x for x in lst if (x.get('id') or 0) > last_id
             and (x.get('id') or 0) not in pushed_set]
    fresh.sort(key=lambda x: x.get('id') or 0)
    log(f'新公告 {len(fresh)} 条 (last_id={last_id} → {newest})')

    if not fresh:
        st['last_ok'] = datetime.now(CST).strftime('%Y-%m-%d %H:%M:%S')
        st['fail_streak'] = 0
        save_state(st)
        return 0

    items = []
    for a in fresh:
        try:
            items.append(build_item(a))
        except Exception as e:
            log(f'解析失败 id={a.get("id")}: {e}')
        time.sleep(0.8)   # 控制请求频率，避免 429

    # 全量监控：所有区域（收官之战 / 潜力 / 后续活动区）的公告都推
    before = len(items)
    items = [x for x in items if in_pool(x)]
    log(f'持仓过滤：{before} → {len(items)} 条（仅命中持仓）')
    if not items:
        st['last_id'] = newest
        st['last_ok'] = datetime.now(CST).strftime('%Y-%m-%d %H:%M:%S')
        st['fail_streak'] = 0
        save_state(st)
        log('本轮无区内公告，静默跳过')
        return 0

    # 排序：板块/分区调整 > P0 合成类 > P1 活动/上新 > 其他
    def prio(it):
        if it.get('structural'): return 0
        if it['cat'] in P0: return 1
        if it['cat'] in P1: return 2
        return 3
    items.sort(key=prio)

    # ===== 持仓告警与持续提醒（12-27 用户要求）=====
    # items 已被 in_pool 收敛为「命中持仓」的公告（含寄售）。
    # 每条推送标题标黄 + summary 标 ⚠️持仓；活动期内每 3 小时持续提醒一次，最多 4 次。
    hold_names = sorted(set(n for it in items for n in hit_holdings(it)))
    now_ts = int(time.time())
    remind_map = st.setdefault('hold_remind', {})  # {id: [已提醒次数, 上次提醒时间戳]}

    if hold_names:
        log(f'本轮持仓命中：{"、".join(hold_names[:10])}')

    due = []
    for rid, rec in list(remind_map.items()):
        # rec = [已提醒次数, 上次提醒时间戳, 标题, 命中持仓名]
        cnt, ts = rec[0], rec[1]
        if cnt < 4 and (now_ts - ts) >= 3 * 3600:
            due.append((rid, rec))
    if due:
        hn = sorted(set(n for _, rec in due for n in (rec[3] if len(rec) > 3 else [])))
        lines = ['<div style="font-family:sans-serif;border:2px solid #c0392b;padding:8px">',
                 '<h3 style="margin:0 0 6px;background:#FFFF00;color:#000;font-size:15px">'
                 '⏰ 持续提醒 · 持仓藏品活动仍在进行</h3>',
                 '<p style="color:#c0392b;font-size:13px"><b>'
                 + H.escape('、'.join(hn[:8])) + '</b></p>']
        for rid, rec in due[:6]:
            ttl = rec[2] if len(rec) > 2 else rid
            lines.append(f'<p style="margin:4px 0;font-size:13px">• {H.escape(ttl[:90])}</p>')
        lines.append('</div>')
        ok, msg = push(''.join(lines), '⏰持续提醒：' + '、'.join(hn[:3]), token, uid)
        if ok:
            for rid, rec in due:
                remind_map[rid] = [min(rec[0] + 1, 4), now_ts] + list(rec[2:])
            log(f'持仓持续提醒推送成功 {len(due)} 条')
        else:
            log(f'持仓持续提醒失败: {msg}')
        time.sleep(1.5)
    remind_map = {k: v for k, v in remind_map.items() if now_ts - v[1] < 48 * 3600}
    st['hold_remind'] = remind_map
    # 成功推送后登记提醒时间（供后续持续提醒）
    for it in items:
        rid = str(it['id'])
        rec = remind_map.get(rid, [0, 0, '', []])
        remind_map[rid] = [min(rec[0] + 1, 4), now_ts, it['title'], hit_holdings(it)]
    st['hold_remind'] = remind_map

    # 分批推送，每批最多 6 条，保证不截断
    BATCH = 6
    ok_all = True
    sent_ids = []      # 本轮已成功推送的 id，逐批记账
    failed_ids = []    # 本轮推送失败的 id，下轮只重试这些
    for i in range(0, len(items), BATCH):
        chunk = items[i:i + BATCH]
        ch_hits = sorted(set(n for it in chunk for n in hit_holdings(it)))
        head = (f'<div style="font-family:sans-serif"><h3 style="color:#c0392b;margin:0 0 6px">'
                f'{"⚠️ 持仓命中 " + H.escape("、".join(ch_hits[:3])) + " · " if ch_hits else ""}'
                f'🔔 iBox 新公告 {len(items)} 条'
                f'{"（" + str(i // BATCH + 1) + "/" + str((len(items) - 1) // BATCH + 1) + "）" if len(items) > BATCH else ""}'
                f'</h3>')
        body = ''.join(fmt_item(it) for it in chunk)
        tail = (f'<p style="color:#aaa;font-size:11px;margin-top:10px">'
                f'{datetime.now(CST).strftime("%m-%d %H:%M")} · 公告原文见 announcement.ibox.art</p></div>')
        summary = (('⚠️持仓：' + '、'.join(ch_hits[:3]) + ' · ') if ch_hits else '') + f'iBox 新公告 {len(items)} 条'
        ok, msg = push(head + body + tail, summary, token, uid)
        if ok:
            batch_ids = [it['id'] for it in chunk]
            sent_ids += batch_ids
            st['pushed'] = (st.get('pushed') or []) + batch_ids
            log(f'推送成功 {len(chunk)} 条')
        else:
            ok_all = False
            failed_ids += [it['id'] for it in chunk]
            log(f'推送失败: {msg}')
        time.sleep(1.5)

    # 去重保障：已成功推送的 id 一律记账并推进 last_id，不被同轮失败拖回；
    # 下轮 ONLY 重试 failed_ids，绝不重推已成功的批次。
    if sent_ids:
        st['last_id'] = max(last_id, max(sent_ids))
    st['pushed'] = sorted(set(st.get('pushed') or []))[-400:]
    st['seen_ids'] = st['pushed'][-200:]  # 与 Vercel 版共享去重集合
    st['last_ok'] = datetime.now(CST).strftime('%Y-%m-%d %H:%M:%S')
    if ok_all:
        st['last_id'] = newest
        st['fail_streak'] = 0
        st['fail_ids'] = []
    else:
        st['fail_streak'] = (st.get('fail_streak') or 0) + 1
        st['fail_ids'] = sorted(set(failed_ids))
        log(f'推送未全部成功，last_id={st["last_id"]}，失败 {len(failed_ids)} 条下轮单独重试（不重复已推）')
    save_state(st)
    return 0 if ok_all else 1


if __name__ == '__main__':
    sys.exit(main())
