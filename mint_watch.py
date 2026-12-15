# -*- coding: utf-8 -*-
"""
iBox 新铸造监控 · 微信推送（独立线路，不干扰 ibox-watch）

思路：
  iBox 铸造出新藏品后，一定会先在公告里出现名字（上新/预告/合成目标）。
  维护一份【已知藏品名字典】，任何公告里出现字典外的名字 = 新铸造 → 立刻推送。

与 ibox-watch 的区别：
  - ibox-watch：只看「水果&小羊」区，按公告条数推
  - 本监控：全网全量，只在【发现新藏品名】时推，噪音极低

用法:
    python mint_watch.py            # 正常跑一轮
    python mint_watch.py --init     # 建基线，把当前所有名字写进字典，不推送
    python mint_watch.py --test     # 发测试消息
    python mint_watch.py --dry      # 只打印不推送
"""
import json, os, sys, time, re, ssl, html as H, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta

CST = timezone(timedelta(hours=8))
BASE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(BASE, 'mint_state.json')
DICT_FILE = os.path.join(BASE, 'known_names.json')
LOG_FILE = os.path.join(BASE, 'mint.log')

# ---- 云端共享状态（GitHub ibox-state 分支，与 ibox_watch 共仓不同文件）----
STATE_BRANCH = 'ibox-state'
R_STATE_PATH = 'mint_state.json'
R_DICT_PATH = 'known_names.json'

LIST_URL = ('https://sail-api.ibox.art/api-public-service/announcements'
            '?categoryId=-1&pageNo=1&pageSize=30')
DETAIL_URL = 'https://sail-api.ibox.art/api-public-service/announcements/uuid/{uuid}'
WX_URL = 'https://wxpusher.zjiecode.com/api/send/message'

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/126.0 Safari/537.36')
HDR = {
    'Referer': 'https://announcement.ibox.art/',
    'User-Agent': UA,
    'Accept': 'application/json, text/plain, */*',
}
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE

# 这些名字是「券 / 卡 / 材料包」，不是真正的藏品，不进字典也不算新铸造
NOISE = re.compile(r'(资格卡|兑换卡|万能卡|活动卡|幸运卡|碎片|点数|凤羽|积分|'
                   r'空投$|材料$|凭证$|权益卡|权益|券$|卡$|小助手|公告|说明|'
                   r'^\d+点|^\d+天|^第.章|谢谢惠顾)')
# 名称里出现这些词，大概率是临时道具而非正式藏品
JUNK_WORDS = ('空投', '资格', '兑换', '补偿', '奖励', '碎片', '谢谢惠顾',
              '优先购', '卡包', '券', '幸运卡')
# 出现这些词的一定不是藏品名，是活动名/期数/经文/组合
NOT_COIN = re.compile(
    r'(活动|第[一二三四五六七八九十\d]+期|^第.章|^第.节|'
    r'经$|神异经|玄黄经|金刚经|山海经$|^2026|^2025|^20\d\d|'
    r'^\d+月|^\d+日|缤纷卡|合成卡|指定卡|专属卡|'
    r'套装$|组合$|合集$|礼包$|系列$|周边$|实物|'
    r'^\d+$|^[A-Za-z]+$)')
# 允许的括号类后缀（这些是真实的藏品变体，如「（绑）」「（梦境）」）
OK_SUFFIX = re.compile(r'[（(](绑|影|梦境|鉴赏版|新春限定|限定|有喜版|锦鲤版)[）)]')


def log(msg):
    line = f'[{datetime.now(CST).strftime("%m-%d %H:%M:%S")}] {msg}'
    print(line, flush=True)
    try:
        with open(LOG_FILE, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except Exception:
        pass


def http_get(url, retries=4):
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=HDR)
            with urllib.request.urlopen(req, timeout=25, context=CTX) as r:
                return json.loads(r.read().decode('utf-8'))
        except Exception as e:
            last = e
            code = getattr(e, 'code', None)
            wait = (10 if code == 429 else 3) * (i + 1)
            time.sleep(wait)
    raise last


def push(content, summary, token, uid):
    payload = {'appToken': token, 'content': content, 'summary': summary[:100],
               'contentType': 2, 'uids': [uid]}
    data = json.dumps(payload).encode('utf-8')
    for i in range(3):
        try:
            req = urllib.request.Request(WX_URL, data=data, headers={
                'Content-Type': 'application/json', 'User-Agent': UA})
            with urllib.request.urlopen(req, timeout=20, context=CTX) as r:
                d = json.loads(r.read().decode('utf-8'))
            if d.get('code') == 1000:
                return True, ''
            return False, str(d)
        except Exception as e:
            if i == 2:
                return False, str(e)
            time.sleep(2 * (i + 1))
    return False, 'retry exhausted'


def strip_html(h):
    t = re.sub(r'</(p|li|div|ul|ol|tr|h\d)>', '\n', h or '')
    t = re.sub(r'<br\s*/?>', '\n', t)
    t = re.sub(r'<[^>]+>', '', t)
    return H.unescape(t).replace('\u00a0', ' ')


SUFFIX = re.compile(r'(空投资格卡|优先购资格卡|优先抢资格卡|合成资格卡|资格卡|'
                    r'万能卡|兑换卡|活动卡|幸运卡)$')


def norm_coin(c):
    c = re.split(r'[＋+]', c)[0]
    c = re.split(r'[*×]', c)[0].strip()
    c = SUFFIX.sub('', c).strip()
    return c


def coins(text):
    out, seen = [], set()
    for raw in re.findall(r'《([^》]{1,80})》', text or ''):
        for part in re.split(r'[＋+]', raw):
            c = norm_coin(part)
            if not c or not (1 < len(c) <= 30):
                continue
            if c in seen:
                continue
            seen.add(c)
            out.append(c)
    return out


def is_real_collection(name):
    """判断这个名字是不是「真藏品」，过滤掉券/卡/道具/活动名"""
    if not name or len(name) < 2 or len(name) > 30:
        return False
    if NOISE.search(name):
        return False
    for w in JUNK_WORDS:
        if w in name:
            return False
    if NOT_COIN.search(name):
        return False
    # 「《A》和《B》」这类长句、带明显标点的，不是单品名
    if re.search(r'[，。；！？、]', name):
        return False
    # 「XX（梦境）的礼物」这类是描述，不是藏品名
    if re.search(r'的(礼物|祝福|馈赠|召唤|化身)$', name):
        return False
    return True


def cat_of(title):
    m = re.search(r'【iBox([^】]+)】', title or '')
    return m.group(1) if m else '公告'


def parse_roles(body):
    """解析出 合成目标 / 合成材料 / 优先购持有 三类角色"""
    targets, materials, holder = [], [], []
    for ch in re.split(r'通道[一二三四五六七八九十]', body or ''):
        mt = re.search(r'合成目标[：:](.{0,400}?)(?:合成材料|合成时间)', ch, re.S)
        mm = re.search(r'合成材料[：:](.{0,500}?)(?:合成时间|最大|\n\s*注[：:]|$)', ch, re.S)
        if mt:
            targets += coins(mt.group(1))
        if mm:
            materials += coins(mm.group(1))
    # 优先购：持有《X》参与
    for m in re.finditer(r'持有藏品?【?(.{0,200}?)】?\*?\d*\s*[，,]?\s*即可', body or ''):
        holder += coins(m.group(1))
    for m in re.finditer(r'持有《([^》]+)》', body or ''):
        holder += coins('《' + m.group(1) + '》')

    def uniq(xs):
        o, s = [], set()
        for x in xs:
            if x not in s:
                s.add(x)
                o.append(x)
        return o
    return uniq(targets), uniq(materials), uniq(holder)


TAG = {
    '合成公告': ('🧪', '#e67e22'),
    '上新公告': ('🆕', '#2980b9'),
    '活动公告': ('🎯', '#8e44ad'),
    '空投公告': ('🎁', '#16a085'),
    '权益公告': ('👑', '#d35400'),
    '寄售公告': ('💰', '#27ae60'),
    '平台公告': ('📢', '#7f8c8d'),
    '重磅预告': ('⚡', '#c0392b'),
}

ROLE_LABEL = {
    'target': ('🎯 合成目标', '#c0392b', '这只会被官方拿去当"产出物"，通常伴随增发/拉盘'),
    'material': ('🧱 被消耗材料', '#e67e22', '这只会被吃掉，需求端有支撑'),
    'holder': ('🔑 优先购门票', '#8e44ad', '持有它才能优先买新品，属于持币激励'),
}


def parse_fengyu(body):
    """提取官方凤羽回收价：《XX》*N = M凤羽 / 每份藏品可兑换M凤羽
    返回 {藏品名: 每份凤羽数}"""
    out = {}
    if not body:
        return out
    # 形式1：《小羊&刺客》*1 = 30000凤羽 / 《X》每份可兑换6000凤羽
    for m in re.finditer(r'《([^》]{1,32})》\s*\*?\s*\d*\s*[=＝]\s*([\d,]+)\s*凤羽', body):
        n = norm_coin(m.group(1))
        v = int(m.group(2).replace(',', ''))
        if n and v:
            out[n] = max(out.get(n, 0), v)
    # 形式2：每份藏品可兑换6000凤羽（前面最近提到的藏品名）
    for m in re.finditer(r'每份藏品可兑换\s*([\d,]+)\s*凤羽', body):
        v = int(m.group(1).replace(',', ''))
        # 往前找最近的《》
        seg = body[max(0, m.start() - 200):m.start()]
        names = coins(seg)
        if names and v:
            out[names[-1]] = max(out.get(names[-1], 0), v)
    # 形式3：【《A》/《B》】任意*1=M凤羽
    for m in re.finditer(r'【([^】]{2,120})】[^\n]{0,20}?[=＝]\s*([\d,]+)\s*凤羽', body):
        v = int(m.group(2).replace(',', ''))
        for n in coins('《' + m.group(1).replace('《', '').replace('》', '》\n《')):
            n = n.strip('/ 　')      # 去掉分隔符残留
            if n and v:
                out[n] = max(out.get(n, 0), v)
    return out


def build_ann(ann):
    """把一条公告变成结构化对象"""
    title = ann.get('title') or ''
    cat = cat_of(title)
    uuid = ann.get('uuid') or ''
    body = ''
    if cat in ('合成公告', '活动公告', '空投公告', '上新公告', '权益公告', '重磅预告'):
        try:
            d = http_get(DETAIL_URL.format(uuid=uuid))
            body = strip_html((d.get('data') or {}).get('content') or '')
        except Exception as e:
            log(f'  详情失败 {uuid[:10]} {e}')
        time.sleep(0.7)
    targets, materials, holder = parse_roles(body)
    return {
        'id': ann.get('id'), 'uuid': uuid, 'title': title, 'cat': cat,
        'time': ann.get('createdAt'), 'body': body,
        'targets': targets, 'materials': materials, 'holder': holder,
        'coins': coins(title) + coins(body[:2000]),
        'fengyu': parse_fengyu(body),
    }


def roles_of(name, ann):
    rs = []
    if name in ann['targets']:
        rs.append('target')
    if name in ann['materials']:
        rs.append('material')
    if name in ann['holder']:
        rs.append('holder')
    if not rs and name in ann['coins']:
        rs.append('mention')
    return rs


def render(ann, new_names):
    icon, color = TAG.get(ann['cat'], ('📄', '#555'))
    t = re.sub(r'【iBox[^】]*】', '', ann['title']).strip()
    parts = [f'<div style="font-family:sans-serif">',
             f'<p style="margin:6px 0 4px"><span style="color:{color};font-weight:700">'
             f'{icon} [{ann["cat"]}]</span> '
             f'<b style="color:#222">{H.escape(t[:70])}</b></p>']
    for n in new_names:
        rs = roles_of(n, ann)
        fy = (ann.get('fengyu') or {}).get(n)
        fy_tag = (f' <span style="background:#e7f5ff;border:1px solid #74c0fc;border-radius:3px;'
                  f'padding:0 5px;font-size:11px;color:#1864ab;font-weight:600">'
                  f'官方地板 {fy:,} 凤羽/份</span>') if fy else ''
        for r in (rs or ['mention']):
            if r in ROLE_LABEL:
                lab, rc, desc = ROLE_LABEL[r]
                parts.append(
                    f'<p style="margin:2px 0 2px 4px;font-size:13.5px">'
                    f'<span style="background:#fff3cd;border:1px solid #ffc107;border-radius:4px;'
                    f'padding:1px 6px;font-weight:700;color:#856404">🆕 {H.escape(n)}</span>'
                    f' <span style="color:{rc};font-size:12px">{lab}</span>{fy_tag}</p>'
                    f'<p style="margin:0 0 4px 8px;color:#888;font-size:11.5px">{desc}</p>')
            else:
                parts.append(
                    f'<p style="margin:2px 0 2px 4px;font-size:13.5px">'
                    f'<span style="background:#fff3cd;border:1px solid #ffc107;border-radius:4px;'
                    f'padding:1px 6px;font-weight:700;color:#856404">🆕 {H.escape(n)}</span>'
                    f' <span style="color:#888;font-size:11.5px">公告中提及</span>{fy_tag}</p>')
    parts.append(f'<p style="color:#aaa;font-size:11px;margin:2px 0 0">'
                 f'{ann["time"]}</p></div>')
    return ''.join(parts)


def _gh(method, path, body=None):
    """GitHub API 调用（云端状态同步用）"""
    tok = os.environ.get('GH_TOKEN', '').strip()
    repo = os.environ.get('GITHUB_REPOSITORY', '').strip()
    if not tok or not repo:
        return None
    url = 'https://api.github.com/repos/%s/%s' % (repo, path)
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        'Authorization': 'Bearer ' + tok,
        'Accept': 'application/vnd.github+json',
        'User-Agent': 'ibox-mint',
        'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=25, context=CTX) as r:
            return json.loads(r.read().decode())
    except Exception as e:
        log(f'gh {method} {path} 失败: {e}')
        return None


def remote_pull(path):
    """从 ibox-state 分支拉文件"""
    import base64
    d = _gh('GET', f'contents/{path}?ref={STATE_BRANCH}')
    if not d or 'content' not in d:
        return None
    try:
        return json.loads(base64.b64decode(d['content']).decode('utf-8'))
    except Exception:
        return None


def remote_push(path, obj):
    """把文件写回 ibox-state 分支（带 sha 覆盖）"""
    import base64
    d = _gh('GET', f'contents/{path}?ref={STATE_BRANCH}')
    payload = {
        'message': f'mint {datetime.now(CST).strftime("%m-%d %H:%M")}',
        'content': base64.b64encode(json.dumps(obj, ensure_ascii=False).encode()).decode(),
        'branch': STATE_BRANCH,
    }
    if d and d.get('sha'):
        payload['sha'] = d['sha']
    return bool(_gh('PUT', f'contents/{path}', payload))


def load_json(p, default):
    """云端优先（仅 state / dict 走远程），失败回退本地"""
    name = os.path.basename(p)
    if name in (R_STATE_PATH, R_DICT_PATH) and os.environ.get('GH_TOKEN') and os.environ.get('GITHUB_REPOSITORY'):
        r = remote_pull(name)
        if r is not None:
            return r
    try:
        return json.load(open(p, encoding='utf-8'))
    except Exception:
        return default


def save_json(p, obj):
    tmp = p + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, p)
    name = os.path.basename(p)
    if name in (R_STATE_PATH, R_DICT_PATH) and os.environ.get('GH_TOKEN') and os.environ.get('GITHUB_REPOSITORY'):
        remote_push(name, obj)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ''
    DRY = (mode == '--dry')          # 只打印，不推送、不落盘
    token = (os.environ.get('MINT_WX_TOKEN') or os.environ.get('IBOX_WX_TOKEN') or '').strip()
    uid = (os.environ.get('MINT_WX_UID') or os.environ.get('IBOX_WX_UID') or '').strip()
    if not DRY and (not token or not uid):
        try:
            c = json.load(open(r'C:\Users\stitch\WorkBuddyPro\ayao_notifier\wxconf.json',
                               encoding='utf-8'))
            token = token or (c.get('appToken') or '')
            uid = uid or (c.get('uid') or '')
        except Exception:
            pass
    if not DRY and (not token or not uid):
        log('缺少 WxPusher 凭证'); sys.exit(2)

    known = set(load_json(DICT_FILE, []))
    st = load_json(STATE_FILE, {})
    log(f'字典 {len(known)} 条 | last_id={st.get("last_id")}')

    if mode == '--test':
        ok, msg = push(
            '<div style="font-family:sans-serif"><h3 style="color:#c0392b;margin:0 0 8px">'
            'iBox 新铸造监控 · 连通测试</h3>'
            '<p>收到说明推送通道正常。以后一有新藏品被铸造出来，1 条消息告诉你。</p>'
            f'<p style="color:#999;font-size:12px">{datetime.now(CST).strftime("%m-%d %H:%M:%S")}</p></div>',
            'iBox 新铸造监控 测试', token, uid)
        log(f'测试推送 {"成功" if ok else "失败: " + msg}')
        return 0 if ok else 1

    try:
        d = http_get(LIST_URL)
    except Exception as e:
        st['fail_streak'] = st.get('fail_streak', 0) + 1
        save_json(STATE_FILE, st)
        log(f'拉取公告失败({st["fail_streak"]}): {e}')
        if st['fail_streak'] >= 6:
            push('<div style="font-family:sans-serif"><h3 style="color:#c0392b">'
                 '⚠️ iBox 新铸造监控异常</h3>'
                 f'<p>已连续 {st["fail_streak"]} 次拉不到公告接口。</p>'
                 f'<p style="color:#999;font-size:12px">'
                 f'{datetime.now(CST).strftime("%m-%d %H:%M")}</p></div>',
                 'iBox 新铸造监控 异常', token, uid)
            st['fail_streak'] = 0
            save_json(STATE_FILE, st)
        return 1

    lst = ((d.get('data') or {}).get('list')) or []
    if not lst:
        log('公告列表为空'); return 1

    newest = max(x.get('id') or 0 for x in lst)
    last_id = st.get('last_id') or 0

    if mode == '--init' or last_id == 0:
        added = 0
        for a in lst[:30]:
            for c in coins(a.get('title') or ''):
                if is_real_collection(c) and c not in known:
                    known.add(c); added += 1
        st['last_id'] = newest
        st['last_ok'] = datetime.now(CST).strftime('%Y-%m-%d %H:%M:%S')
        st['fail_streak'] = 0
        save_json(DICT_FILE, sorted(known))
        save_json(STATE_FILE, st)
        log(f'已建基线 last_id={newest}，字典新增 {added} → {len(known)}（不推送历史）')
        return 0

    # 只推「新铸造」：不再把今天之前隔了很久的旧公告当成新发现
    # （用户明确：不推已经发出的公告，比人平台还慢）。只看「最近 3 小时内发布」的公告里的新名字。
    import datetime as _dt
    _now = _dt.datetime.now(CST)
    fresh = [x for x in lst if (x.get('id') or 0) > last_id]
    fresh.sort(key=lambda x: x.get('id') or 0)
    # 过滤：只看发布时间在最近 3 小时内的公告
    def _pub(a):
        # 公告列表里实际字段是 createdAt（'2026-12-15 15:16:02'，北京时间字符串）
        t = a.get('createdAt') or a.get('publishTime') or a.get('publish_time') or a.get('createTime') or 0
        try:
            if isinstance(t, str) and len(t) >= 19:
                return _dt.datetime.strptime(t[:19], '%Y-%m-%d %H:%M:%S').replace(tzinfo=CST)
            if isinstance(t, (int, float)) and t > 0:
                if t > 10**12: t = t / 1000
                return _dt.datetime.fromtimestamp(t, CST)
        except Exception:
            pass
        return None
    fresh_in = []
    for a in fresh:
        pt = _pub(a)
        if pt is None or (_now - pt) <= _dt.timedelta(hours=3):
            fresh_in.append(a)
    log(f'新公告 {len(fresh)} 条 (last_id={last_id} → {newest})，其中 3 小时内发布的 {len(fresh_in)} 条')
    fresh = fresh_in
    if not fresh:
        # 3 小时内没有新公告（或全是旧公告的补扫）：跳过本轮，不推送、不重扫
        st['last_ok'] = datetime.now(CST).strftime('%Y-%m-%d %H:%M:%S')
        st['fail_streak'] = 0
        save_json(STATE_FILE, st)
        log('本轮 3 小时内无新公告，静默')
        return 0

    # 逐条解析，找新名字
    hits = []          # [(ann, [new_names])]
    newly = set()
    for a in fresh:
        try:
            ann = build_ann(a)
        except Exception as e:
            log(f'解析失败 id={a.get("id")}: {e}')
            continue
        cand = []
        for c in ann['coins']:
            if not is_real_collection(c):
                continue
            if c in known or c in newly:
                continue
            cand.append(c)
        # 去重（同一只票在同一条公告只报一次）
        seen = set()
        cand = [c for c in cand if not (c in seen or seen.add(c))]
        if cand:
            hits.append((ann, cand))
            newly.update(cand)
            log(f'  🆕 {ann["time"]} {ann["cat"]}: {cand}')

    if not hits:
        st['last_id'] = newest
        st['last_ok'] = datetime.now(CST).strftime('%Y-%m-%d %H:%M:%S')
        st['fail_streak'] = 0
        save_json(STATE_FILE, st)
        log('本轮无新藏品，静默')
        return 0

    # 推送（每批 4 条公告，保证不截断）
    BATCH = 4
    all_ok = True
    total_new = len(newly)
    if DRY:
        log(f'[DRY] 命中 {len(hits)} 条公告 / {total_new} 个新名字，不推送')
        for ann, names in hits:
            log(f'   {ann["time"]} {ann["cat"]}: {names}')
        return 0
    for i in range(0, len(hits), BATCH):
        chunk = hits[i:i + BATCH]
        page = f'（{i // BATCH + 1}/{(len(hits) - 1) // BATCH + 1}）' if len(hits) > BATCH else ''
        head = (f'<div style="font-family:sans-serif">'
                f'<h3 style="color:#c0392b;margin:0 0 6px">'
                f'🆕 iBox 新铸造 {total_new} 只{page}</h3>')
        body = ''.join(render(ann, names) for ann, names in chunk)
        tail = (f'<p style="color:#aaa;font-size:11px;margin-top:8px">'
                f'{datetime.now(CST).strftime("%m-%d %H:%M")} · '
                f'新名字意味着新玩法，先看它被分配了什么角色</p></div>')
        ok, msg = push(head + body + tail, f'iBox 新铸造 {total_new} 只', token, uid)
        if ok:
            log(f'推送成功 {len(chunk)} 条公告')
        else:
            all_ok = False
            log(f'推送失败: {msg}')
        time.sleep(1.2)

    if all_ok:
        # 只有推送成功才把新名字写进字典、推进游标
        known |= newly
        save_json(DICT_FILE, sorted(known))
        st['last_id'] = newest
        st['last_ok'] = datetime.now(CST).strftime('%Y-%m-%d %H:%M:%S')
        st['fail_streak'] = 0
        save_json(STATE_FILE, st)
        log(f'完成：新增 {total_new} 个名字，字典共 {len(known)}，last_id={newest}')
    else:
        # 失败不推进游标，下一轮重试
        log('有推送失败，游标不推进，下轮重试')
        save_json(STATE_FILE, st)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())