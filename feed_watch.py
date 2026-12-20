# -*- coding: utf-8 -*-
"""
iBox 公告 · 上线即推（秒级线路）

为什么不是「起草阶段」：
  实测 iBox 全部对外接口都没有草稿态数据——
    - /api-public-service/announcements?display=0 返回与 display=1 完全相同（服务端忽略该参数）
    - 按 id 直查 /announcements/{id} 永远返回空壳（id:0 title:""），连已发布的也是
    - /announcements/draft、/preview、/pre-announcements、/schedule 等全部 404/500
    - news-centers 按 id 递增探测，未发布 id 直接「查无此数据」，不泄露草稿
    - OSS 桶 ibox-public-notice-prod 禁止列举（list 请求被导回官网首页）
  结论：后台公告没有公开的草稿接口可抓。靠猜测去试后台路径属于攻击行为，不做。

所以这一条做的是：把「正式发布」的发现延迟压到 2 分钟以内。
  - 只拉第 1 页第 1 条（pageSize=3），对比 state 里的 last_id
  - 只有 id 真的变大才去拉正文，平时零额外请求
  - 请求间隔 ≥ 2.5s，429 退避 12s，被限流次数记进 state
  - 与 ibox_mint / ibox_watch 共用 ibox-state 分支，但写不同的文件
"""
import json, os, sys, time, re, ssl, html as H, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta

CST = timezone(timedelta(hours=8))
BASE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(BASE, 'feed_state.json')

STATE_BRANCH = 'ibox-state'
R_STATE_PATH = 'feed_state.json'

LIST_URL = ('https://sail-api.ibox.art/api-public-service/announcements'
            '?categoryId=-1&pageNo=1&pageSize=3')
DETAIL_URL = 'https://sail-api.ibox.art/api-public-service/announcements/uuid/{uuid}'
WX_URL = 'https://wxpusher.zjiecode.com/api/send/message'

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/126.0 Safari/537.36')
HDR = {
    'Referer': 'https://announcement.ibox.art/',
    'Origin': 'https://announcement.ibox.art',
    'User-Agent': UA,
    'Accept': 'application/json, text/plain, */*',
    'Accept-Language': 'zh-CN,zh;q=0.9',
    'Sec-Fetch-Dest': 'empty',
    'Sec-Fetch-Mode': 'cors',
    'Sec-Fetch-Site': 'same-site',
}
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE


def now():
    return datetime.now(CST).strftime('%m-%d %H:%M:%S')


def http_get(url, retries=3):
    last = None
    # 403 时用一组备用头（去掉 Origin/Sec-Fetch，模拟普通请求）
    alt = {'Referer': 'https://announcement.ibox.art/', 'User-Agent': UA,
           'Accept': 'application/json, text/plain, */*'}
    for i in range(retries):
        for hdr in (HDR, alt):
            try:
                req = urllib.request.Request(url, headers=hdr)
                with urllib.request.urlopen(req, timeout=20, context=CTX) as r:
                    return json.loads(r.read().decode('utf-8'))
            except Exception as e:
                last = e
                code = getattr(e, 'code', None)
                if code == 403:
                    continue  # 换下一组头
                time.sleep(12 if code == 429 else 3)
        time.sleep(4 * (i + 1))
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



# ===== 材料标黄解析（内联，云端无外部依赖） =====
NAME_RE = r'《([^》]{1,40})》'
BAD_MAT = re.compile(r'(空投资格卡|资格卡|兑换卡|活动卡|权益卡|成交均价|元$|ID[:：])')

def _valid_name(n):
    return bool(n) and len(n) <= 20 and not BAD_MAT.search(n)

def parse_materials(body, title=''):
    """返回 {'target':[...], 'material':[...], 'channels':[{'target':..,'material':[..]}]}"""
    t = re.sub(r'</(p|li|div|ul|ol|tr|h\d)>', '\n', body or '')
    t = re.sub(r'<br\s*/?>', '\n', t)
    t = re.sub(r'<[^>]+>', '', t)
    t = H.unescape(t).replace('\u00a0', ' ').replace('\u3000', ' ')
    lines = [x.strip() for x in t.split('\n') if x.strip()]
    target, material, channels = [], [], []
    cur, state = None, None
    STOP = re.compile(r'^(合成时间|快照时间|最大|注[:：]|藏品介绍|合成资格|官方|iBox链盒|亲爱的|您好|[一二三四五六七八九十]、|▲|⭐)')
    def fresh(): return {'target': [], 'material': []}
    for l in lines:
        if re.match(r'^通道[一二三四五六七八九十\d]', l):
            if cur and (cur['target'] or cur['material']): channels.append(cur)
            cur, state = fresh(), None
            continue
        if re.search(r'(成交均价|成交价格|所涉及各藏品)', l):
            state = None; continue
        if re.search(r'(合成目标|目标藏品)[:：]', l):
            rest = re.split(r'(?:合成目标|目标藏品)[:：]', l, maxsplit=1)[-1]
            names = [n for n in re.findall(NAME_RE, rest) if _valid_name(n)]
            if names:
                target += names
                if cur: cur['target'] += names
                state = None; continue
            state = 'target'; continue
        if re.search(r'(合成材料|所需材料|消耗材料)[:：]', l):
            rest = re.split(r'(?:合成材料|所需材料|消耗材料)[:：]', l, maxsplit=1)[-1]
            names = [n for n in re.findall(NAME_RE, rest) if _valid_name(n)]
            if names:
                material += names
                if cur: cur['material'] += names
            state = 'material'
            if cur is None: cur = fresh()
            continue
        if re.match(r'^合成资格', l):
            state = 'skip'; continue
        if STOP.match(l):
            state = None; continue
        if state == 'material' and '《' in l and not BAD_MAT.search(l):
            names = [n for n in re.findall(NAME_RE, l) if _valid_name(n)]
            material += names
            if cur: cur['material'] += names
            continue
        if state == 'target' and '《' in l and not BAD_MAT.search(l):
            names = [n for n in re.findall(NAME_RE, l) if _valid_name(n)]
            target += names
            if cur: cur['target'] += names
            continue
        for m in re.finditer(r'(每消耗|消耗藏品|消耗)\s*藏品?\s*《([^》]{1,20})》', l):
            n = m.group(2)
            if _valid_name(n) and n not in material:
                material.append(n)
                if cur: cur['material'].append(n)
    if cur and (cur['target'] or cur['material']): channels.append(cur)
    if not target:
        for n in re.findall(NAME_RE, title or ''):
            if _valid_name(n) and '全新藏品' in title:
                target.append(n); break
    def uniq(seq):
        out=[]
        for x in seq:
            if x not in out: out.append(x)
        return out
    return {'target': uniq(target), 'material': uniq(material), 'channels': channels}

def yel(n):
    return '<span style="background-color:#FFFF00;color:#000;font-weight:bold">《%s》</span>' % H.escape(n)

def material_html(parsed):
    """生成材料标黄区块"""
    if not parsed['material'] and not parsed['target']:
        return ''
    out = []
    chans = parsed.get('channels') or []
    if len(chans) > 1:
        for idx, ch in enumerate(chans, 1):
            if not ch['material'] and not ch['target']: continue
            seg = '<p style="margin:4px 0;font-size:13px"><b>【通道%d】</b>' % idx
            if ch['target']: seg += ' 目标：' + '、'.join(yel(n) for n in ch['target'])
            if ch['material']:
                seg += '<br><span style="color:#c0392b">材料：</span>' + '、'.join(yel(n) for n in ch['material'])
            seg += '</p>'
            out.append(seg)
    else:
        if parsed['target']:
            out.append('<p style="margin:4px 0;font-size:13px"><b>合成目标：</b>%s</p>' % '、'.join(yel(n) for n in parsed['target']))
        if parsed['material']:
            out.append('<p style="margin:4px 0;font-size:13px"><b style="color:#c0392b">合成材料（标黄）：</b>%s</p>' % '、'.join(yel(n) for n in parsed['material']))
    return ''.join(out)

def strip_html(h):
    t = re.sub(r'</(p|li|div|ul|ol|tr|h\d)>', '\n', h or '')
    t = re.sub(r'<br\s*/?>', '\n', t)
    t = re.sub(r'<[^>]+>', '', t)
    return H.unescape(t).replace('\u00a0', ' ')


def _gh(method, path, body=None):
    """path 为仓库内相对路径（如 feed_state.json），内部负责拼接 contents 前缀。"""
    repo = os.environ.get('GITHUB_REPOSITORY', '')
    tok = os.environ.get('GH_TOKEN', '')
    if not repo or not tok:
        return None
    url = f'https://api.github.com/repos/{repo}/contents/{path}'
    data = json.dumps(body).encode('utf-8') if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        'Authorization': f'Bearer {tok}',
        'Accept': 'application/vnd.github+json',
        'X-GitHub-Api-Version': '2022-11-28',
        'User-Agent': UA,
        'Content-Type': 'application/json',
    })
    try:
        with urllib.request.urlopen(req, timeout=25, context=CTX) as r:
            return json.loads(r.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        if e.code == 404 and method == 'GET':
            return None
        if e.code == 409 and method == 'PUT':
            return None
        print(f'[gh] {method} {path} -> {e.code}', flush=True)
        return None
    except Exception as e:
        print(f'[gh] {method} {path} err {e}', flush=True)
        return None


def remote_pull(path):
    j = _gh('GET', f'{path}?ref={STATE_BRANCH}')
    if not j or 'content' not in j:
        return None
    try:
        import base64
        raw = base64.b64decode(j['content'])
        return json.loads(raw.decode('utf-8'))
    except Exception:
        return None


def remote_push(path, obj):
    import base64
    old = _gh('GET', f'{path}?ref={STATE_BRANCH}')
    body = {
        'message': f'chore: update {path}',
        'content': base64.b64encode(json.dumps(obj, ensure_ascii=False, indent=1).encode('utf-8')).decode('ascii'),
        'branch': STATE_BRANCH,
    }
    if old and old.get('sha'):
        body['sha'] = old['sha']
    r = _gh('PUT', path, body)
    return bool(r)


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            return json.load(open(STATE_FILE, encoding='utf-8'))
        except Exception:
            pass
    return {}


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ''
    DRY = (mode == '--dry')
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
        print('缺少 WxPusher 凭证'); return 2

    st = load_state()
    if st.get('last_id'):
        # 本地有游标：云端优先（云端才是多实例共享的真相），云端拿不到才用本地
        remote_st = remote_pull(R_STATE_PATH)
        if remote_st and remote_st.get('last_id'):
            st = remote_st
    else:
        st = remote_pull(R_STATE_PATH) or {}
    if not st.get('last_id'):
        print(f'[state] 本地/云端均无游标 GITHUB_REPOSITORY={bool(os.environ.get("GITHUB_REPOSITORY"))} '
              f'GH_TOKEN={bool(os.environ.get("GH_TOKEN"))}', flush=True)

    if mode == '--test':
        # 顺便探测 iBox 接口在本 runner 出口是否可达
        probe = '未知'
        try:
            pd = http_get(LIST_URL)
            top = (pd.get('data') or {}).get('list') or []
            probe = '✅ 通！最新公告id=%s' % (max(x.get('id') or 0 for x in top) if top else '空')
        except Exception as e:
            probe = '❌ 不通：%s' % str(e)[:80]
        ok, msg = push(
            '<div style="font-family:sans-serif"><h3 style="color:#c0392b;margin:0 0 8px">'
            'iBox 公告 · 上线即推（线路诊断）</h3>'
            f'<p><b>接口探测：{H.escape(probe)}</b></p>'
            f'<p>runner={H.escape(os.environ.get("RUNNER_OS","?"))} · {now()}</p></div>',
            'iBox 线路诊断 ' + probe[:30], token, uid)
        print(f'诊断探针={probe} 推送={"成功" if ok else "失败: "+msg}')
        return 0 if ok else 1

    try:
        d = http_get(LIST_URL)
    except Exception as e:
        st['fail_streak'] = st.get('fail_streak', 0) + 1
        st['engine'] = st.get('engine', {})
        st['engine']['429'] = st['engine'].get('429', 0) + (1 if getattr(e, 'code', None) == 429 else 0)
        json.dump(st, open(STATE_FILE, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        print(f'[{now()}] 拉取失败({st["fail_streak"]}): {e}', flush=True)
        if st['fail_streak'] >= 8:
            push('<div style="font-family:sans-serif"><h3 style="color:#c0392b">'
                 '⚠️ iBox 公告线路异常</h3>'
                 f'<p>已连续 {st["fail_streak"]} 次拉不到公告接口。</p>'
                 f'<p style="color:#999;font-size:12px">{now()}</p></div>',
                 'iBox 公告 线路异常', token, uid)
            st['fail_streak'] = 0
        return 1

    lst = ((d.get('data') or {}).get('list')) or []
    if not lst:
        print('列表为空'); return 1

    newest = max(x.get('id') or 0 for x in lst)
    last_id = st.get('last_id') or 0
    st['last_ok'] = now()
    st['fail_streak'] = 0
    st['engine'] = st.get('engine') or {}
    st['engine']['runs'] = st['engine'].get('runs', 0) + 1

    if mode == '--init' or last_id == 0:
        st['last_id'] = newest
        st['since'] = st.get('since') or now()
        json.dump(st, open(STATE_FILE, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        if not DRY and os.environ.get('GITHUB_REPOSITORY'):
            remote_push(R_STATE_PATH, st)
        print(f'[{now()}] 建基线 last_id={newest}（不推送历史）')
        return 0

    if newest <= last_id:
        st['last_id'] = newest
        json.dump(st, open(STATE_FILE, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        if not DRY and os.environ.get('GITHUB_REPOSITORY') and os.environ.get('GH_TOKEN'):
            if remote_push(R_STATE_PATH, st):
                print(f'[{now()}] 心跳已写回 last_ok={st["last_ok"]} last_id={newest}', flush=True)
            else:
                print(f'[{now()}] 心跳写回失败', flush=True)
        return 0

    fresh = [x for x in lst if (x.get('id') or 0) > last_id]
    # 只对新出现的 id 拉正文（拿到更完整的正文要点；失败不影响推送）
    picks = sorted(fresh, key=lambda z: z.get('id') or 0)
    for a in picks:
        uu = a.get('uuid') or ''
        if not uu:
            continue
        try:
            time.sleep(2.5)
            dd = http_get(DETAIL_URL.format(uuid=uu))
            body = (((dd.get('data') or {}).get('content')) or '')
            txt = strip_html(body)
            txt = re.sub(r'\n{2,}', '\n', txt).strip()
            a['_text'] = txt[:220]
            a['_body'] = body  # 保留完整正文供材料解析
        except Exception as e:
            print(f'正文拉取失败 id={a.get("id")}: {e}', flush=True)

    if DRY:
        print(f'[DRY] 新公告 {len(picks)} 条: {[p["id"] for p in picks]}')
        for p in picks:
            print('   ', p['id'], p.get('createdAt'), (p.get('title') or '')[:50])
        return 0

    all_ok = True
    for a in picks:
        title = a.get('title') or ''
        cat = (a.get('category') or {}).get('name') or ''
        created = a.get('createdAt') or ''
        html = (
            '<div style="font-family:-apple-system,sans-serif;line-height:1.65">'
            f'<div style="font-size:12px;color:#c0392b;letter-spacing:1px">🆕 iBOX 公告 · 刚上线</div>'
            f'<h3 style="margin:6px 0 8px;font-size:17px">{H.escape(title)}</h3>'
            f'<p style="margin:0;font-size:13px;color:#555">'
            f'<span style="background:#fdecea;color:#c0392b;padding:1px 6px;border-radius:3px">{H.escape(cat)}</span>'
            f'&nbsp; 发布于 {H.escape(created)}</p>'
            + material_html(parse_materials(a.get('_body') or '', title))
            + (f'<p style="margin:8px 0 0;font-size:13px;color:#333;white-space:pre-wrap">{H.escape(a.get("_text") or "")}</p>'
               if a.get('_text') else '')
            + f'<p style="margin:10px 0 0;font-size:13px;color:#333">'
            f'<a href="https://announcement.ibox.art/" style="color:#c0392b">查看公告 →</a></p>'
            f'<p style="color:#aaa;font-size:11px;margin-top:10px">'
            f'推送于 {now()} · 只推「刚上线」的公告，不推市场机会</p></div>'
        )
        ok, msg = push(html, f'iBox公告 {title[:28]}', token, uid)
        if ok:
            print(f'[{now()}] 推送成功 id={a.get("id")} {title[:40]}')
        else:
            all_ok = False
            print(f'[{now()}] 推送失败 id={a.get("id")}: {msg}')
        time.sleep(1.5)

    if all_ok:
        st['last_id'] = newest
        json.dump(st, open(STATE_FILE, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        if os.environ.get('GITHUB_REPOSITORY'):
            remote_push(R_STATE_PATH, st)
        print(f'[{now()}] 完成 last_id={newest}')
    else:
        print('有失败，游标不推进，下轮重试')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
