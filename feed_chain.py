# -*- coding: utf-8 -*-
"""
feed 链式自续：本轮跑完后，隔 8 分钟把下一轮 dispatch 起来。
理由：2026-12-14 起 GitHub 的 schedule 全账号停摆 15 小时，
      只有 workflow_dispatch 还能被接受 → 用链式 dispatch 替代 cron 作为主节拍。
cron 只当「链断了以后的重启器」。
"""
import json, os, sys, time, urllib.request

REPO = os.environ.get('GITHUB_REPOSITORY', '')
TOK = os.environ.get('GH_TOKEN', '').strip()
MY_RUN_ID = os.environ.get('GITHUB_RUN_ID', '').strip()
H = {'Authorization': 'Bearer ' + TOK, 'Accept': 'application/vnd.github+json',
     'User-Agent': 'feed-chain', 'Content-Type': 'application/json'}
WF = 'feed.yml'


def api(method, path, body=None):
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request('https://api.github.com' + path, data=data,
                                 method=method, headers=H)
    with urllib.request.urlopen(req, timeout=25) as r:
        t = r.read().decode()
        return json.loads(t) if t.strip() else {}


def main():
    if not REPO or not TOK:
        print('missing env'); return 0

    # 等到距下一轮约 8 分钟（本轮已耗时 ~30 秒）
    time.sleep(450)

    # 如果已有「别人」排队/在跑的，就不重复拉
    # ⚠️ 必须排除自己这条 run（此刻它仍是 in_progress，否则永远误判成已有下一轮）
    try:
        runs = api('GET', f'/repos/{REPO}/actions/workflows/{WF}/runs?per_page=5')
        for r in (runs.get('workflow_runs') or []):
            if MY_RUN_ID and str(r.get('id')) == MY_RUN_ID:
                continue
            if r.get('status') in ('queued', 'in_progress'):
                print('next run already exists, skip chain', r.get('id'))
                return 0
    except Exception as e:
        print('check failed:', e)

    try:
        api('POST', f'/repos/{REPO}/actions/workflows/{WF}/dispatches', {'ref': 'main'})
        print('chained next feed run')
    except Exception as e:
        print('dispatch failed:', e)
    return 0


if __name__ == '__main__':
    sys.exit(main())
