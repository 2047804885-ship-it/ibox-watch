# -*- coding: utf-8 -*-
"""守护层：检查主监控是否还在跑，超过 25 分钟没跑就补一次 dispatch"""
import json, os, sys, urllib.request
import datetime as dt

repo = os.environ.get('GITHUB_REPOSITORY', '')
tok = os.environ.get('GH_TOKEN', '').strip()
H = {'Authorization': 'Bearer ' + tok, 'Accept': 'application/vnd.github+json',
     'User-Agent': 'guard', 'Content-Type': 'application/json'}


def api(method, path, body=None):
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request('https://api.github.com' + path, data=data,
                                 method=method, headers=H)
    with urllib.request.urlopen(req, timeout=25) as r:
        t = r.read().decode()
        return json.loads(t) if t.strip() else {}


def main():
    if not repo or not tok:
        print('missing env'); return 1
    runs = api('GET', f'/repos/{repo}/actions/workflows/ibox.yml/runs?per_page=5')
    items = runs.get('workflow_runs') or []
    now = dt.datetime.now(dt.timezone.utc)

    if not items:
        print('no runs yet -> dispatch')
        api('POST', f'/repos/{repo}/actions/workflows/ibox.yml/dispatches', {'ref': 'main'})
        return 0

    last = items[0]
    created = dt.datetime.strptime(last['created_at'], '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=dt.timezone.utc)
    age = (now - created).total_seconds() / 60
    print(f"latest: {last['created_at']} status={last['status']} concl={last['conclusion']} age={age:.0f}min")

    if last['status'] in ('in_progress', 'queued'):
        print('active run, skip')
        return 0

    if age > 25:
        print('STALE -> dispatch')
        api('POST', f'/repos/{repo}/actions/workflows/ibox.yml/dispatches', {'ref': 'main'})
    else:
        print('healthy')
    return 0


if __name__ == '__main__':
    sys.exit(main())
