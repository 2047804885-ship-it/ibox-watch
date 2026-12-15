# -*- coding: utf-8 -*-
"""
链式自续：本轮跑完后，隔 9 分钟把下一轮 dispatch 起来。
这样即使 GitHub 的 schedule 被跳过，链路也能自己维持。
cron 只作为"链断了以后的重启器"。
"""
import json, os, sys, time, urllib.request

REPO = os.environ.get('GITHUB_REPOSITORY', '')
TOK = os.environ.get('GH_TOKEN', '').strip()
MY_RUN_ID = os.environ.get('GITHUB_RUN_ID', '').strip()
H = {'Authorization': 'Bearer ' + TOK, 'Accept': 'application/vnd.github+json',
     'User-Agent': 'chain', 'Content-Type': 'application/json'}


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

    # 等到距下一轮约 9 分钟（本轮已耗时 ~1 分钟）
    time.sleep(480)

    # 如果已经有「别人」排队/在跑的，就不重复拉
    # ⚠️ 必须排除自己这条 run（此刻它仍是 in_progress，否则永远误判成已有下一轮）
    try:
        runs = api('GET', f'/repos/{REPO}/actions/workflows/ibox.yml/runs?per_page=5')
        for r in (runs.get('workflow_runs') or []):
            if MY_RUN_ID and str(r.get('id')) == MY_RUN_ID:
                continue
            if r.get('status') in ('queued', 'in_progress'):
                print('next run already exists, skip chain', r.get('id'))
                return 0
    except Exception as e:
        print('check failed:', e)

    api('POST', f'/repos/{REPO}/actions/workflows/ibox.yml/dispatches', {'ref': 'main'})
    print('chained next run')
    return 0


if __name__ == '__main__':
    sys.exit(main())
