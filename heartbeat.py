# -*- coding: utf-8 -*-
"""
iBox 监控心跳自检
- 读共享 state 的 last_ok，超过阈值没更新就推告警
- 同时检查最近 workflow 运行情况
不依赖主监控 workflow（独立触发），主监控挂了它还能叫
"""
import json, os, sys, ssl, base64, urllib.request
from datetime import datetime, timezone, timedelta

CST = timezone(timedelta(hours=8))
CTX = ssl.create_default_context(); CTX.check_hostname = False; CTX.verify_mode = ssl.CERT_NONE
REPO = os.environ.get('GITHUB_REPOSITORY', '2047804885-ship-it/ibox-watch')
TOK = os.environ.get('GH_TOKEN', '').strip()
WX_TOKEN = os.environ.get('IBOX_WX_TOKEN', '').strip()
WX_UID = os.environ.get('IBOX_WX_UID', '').strip()
THRESHOLD_MIN = 200          # 超过 200 分钟没成功 → 告警


def gh(path):
    req = urllib.request.Request('https://api.github.com' + path, headers={
        'Authorization': 'Bearer ' + TOK, 'Accept': 'application/vnd.github+json',
        'User-Agent': 'hb'})
    with urllib.request.urlopen(req, timeout=25, context=CTX) as r:
        return json.loads(r.read().decode())


def push(content, summary):
    payload = {'appToken': WX_TOKEN, 'content': content, 'summary': summary,
               'contentType': 3, 'uids': [WX_UID]}
    req = urllib.request.Request('https://wxpusher.zjiecode.com/api/send/message',
                                 data=json.dumps(payload).encode(),
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=20, context=CTX) as r:
        d = json.loads(r.read().decode())
    return d.get('code') == 1000


def main():
    now = datetime.now(CST)
    try:
        d = gh(f'/repos/{REPO}/contents/state.json?ref=ibox-state')
        st = json.loads(base64.b64decode(d['content']).decode())
    except Exception as e:
        print('read state failed:', e)
        if WX_TOKEN and WX_UID:
            push('<div style="font-family:sans-serif"><h3 style="color:#c0392b">⚠️ iBox 监控心跳异常</h3>'
                 f'<p>读不到共享状态文件：{e}</p>'
                 f'<p style="color:#999;font-size:12px">{now.strftime("%m-%d %H:%M")}</p></div>',
                 'iBox 监控状态读取失败')
        return 1

    last_ok = st.get('last_ok')
    gap = None
    if last_ok:
        try:
            t = datetime.strptime(last_ok, '%Y-%m-%d %H:%M:%S').replace(tzinfo=CST)
            gap = int((now - t).total_seconds() / 60)
        except Exception:
            pass

    # 最近主监控运行
    run_info = ''
    try:
        runs = gh(f'/repos/{REPO}/actions/workflows/ibox.yml/runs?per_page=3')
        r0 = (runs.get('workflow_runs') or [None])[0]
        if r0:
            run_info = f"最近一次：{r0['created_at'][11:16]}Z {r0['status']}/{r0['conclusion']}"
    except Exception:
        pass

    print(f'last_ok={last_ok} gap={gap}min | {run_info}')

    if gap is None:
        print('no last_ok, skip')
        return 0

    if gap > THRESHOLD_MIN:
        msg = (f'<div style="font-family:sans-serif"><h3 style="color:#c0392b">🚨 iBox 公告监控已停摆</h3>'
               f'<p>距上次成功抓取已 <b>{gap} 分钟</b>（阈值 {THRESHOLD_MIN} 分钟）。</p>'
               f'<p style="color:#666;font-size:13px">不是没有公告，是监控没跑起来。</p>'
               f'<p style="color:#999;font-size:12px">{run_info}<br>{now.strftime("%m-%d %H:%M")}</p></div>')
        ok = push(msg, f'iBox 监控停摆 {gap} 分钟')
        print('alert pushed:', ok)
        return 0
    print('healthy')
    return 0


if __name__ == '__main__':
    sys.exit(main())
