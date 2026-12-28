"""把本地训练和恢复数据生成一份可独立打开的 HTML 看板。

直接运行时只读已有快照。加 --preview 可以用本机临时地址预览，
服务只返回生成的页面，不提供目录访问。
"""
import argparse
from datetime import datetime
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import tempfile

import health

ROOT = Path(__file__).resolve().parents[1]
PAGE = '运动看板.html'
WEEKLY = dict(runs=2, lifts=4)
# One primary region per checked set. Only these known exercise labels may reach the page.
MOVES = {
    '胸部': ['器械推胸', '杠铃卧推', '哑铃卧推', '上斜哑铃卧推', '杠铃片夹胸', '器械推胸（版本2）', '俯卧撑', '蝴蝶机夹胸'],
    '背部': ['杠铃划船', '俯卧T-bar划船', '俯卧哑铃划船（锤式）', '单手坐姿悍马机划船', 'V-bar下拉', '宽距下拉', '窄握把手下拉', '引体向上', '高位下拉', '坐姿划船'],
    '肩部': ['史密斯机推举', '哑铃推肩', '阿诺德推肩', '侧平举', '蝴蝶机反向飞鸟', '哑铃侧平举'],
    '肱二头': ['上斜哑铃弯举', '坐姿哑铃弯举', '直杆绳索弯举', '哑铃弯举', '坐姿单手牧师凳弯举', '锤式弯举', '杠铃弯举'],
    '肱三头': ['双杠臂屈伸', '绳索臂屈伸', '窄距哑铃卧推', '绳索下压'],
    '核心': ['平板蝴蝶收腹', '平板支撑', '侧桥', '死虫', '鸟狗', '卷腹'],
    '臀部': ['坐姿髋外展', '臀桥', '杠铃臀推'],
    '股四头': ['哑铃深蹲', '哑铃酒杯深蹲', '深蹲', '哑铃前蹲', '哑铃箭步蹲', '腿举', '杠铃深蹲', '腿屈伸'],
    '腘绳肌': ['罗马尼亚硬拉', '俯卧腿弯举', '坐姿腿弯举'],
    '内收肌': ['坐姿髋内收'],
    '小腿': ['站姿提踵', '坐姿提踵'],
    '复合': ['哑铃火箭推', '山羊挺身', '哑铃弯举上推'],
}
PRIMARY = {name: part for part, names in MOVES.items() for name in names}


def muscles(trains):
    parts = {}
    for train in trains:
        for movement in health.xunji.training_movements(train):
            count = health.strength({'movements': [movement]})[0]
            if not count:
                continue
            name = movement.get('name')
            part = PRIMARY.get(name, '待分类')
            parts.setdefault(part, Counter())[name if name in PRIMARY else '待分类'] += count
    return parts


def stamp(value):
    try:
        return datetime.fromisoformat(value).strftime('%m/%d %H:%M')
    except (TypeError, ValueError):
        return '未获取'


def snapshot(d, root=ROOT, demo=False):
    span = d['span']
    extra, conflict = ({}, []) if demo else health.extra_runs(span, d['acts'])
    begin, end = d['activity_span']
    rows = []
    for day in span:
        s = d['sleep'].get(day, {})
        h = d['hrv'].get(day, {})
        weight = d.get('weights_by_day', {}).get(day, {})
        runs = [a for a in d['acts'] if a['kind'] in health.RUN and a['start'][:10] == day]
        lifts = [r for r in d['sessions'] if r['day'] == day]
        groups = [r for r in lifts if r['sets'] is not None]
        meters = [a.get('meters') for a in runs]
        rows.append(dict(
            day=day, watch=bool(begin and end and begin <= day <= end), app=day in d['trains'],
            km=sum(m or 0 for m in meters)/1000 + extra.get(day, 0),
            runs=len(runs) + int(day in extra), manual=day in extra,
            runCheck=day in conflict or None in meters,
            lifts=len(lifts), missing=sum(r['src']=='训记' for r in lifts),
            watchOnly=len(lifts)-len(groups), check=any(r['check'] for r in lifts),
            sets=sum(r['sets'] for r in groups), kg=sum(r['kg'] for r in groups),
            muscles=muscles(d['trains'].get(day, [])),
            partial=any(r['partial'] for r in lifts),
            sleep=s.get('seconds'), score=s.get('score'), deep=s.get('deep'),
            rhr=s.get('rhr'), hrv=h.get('hrv'), weight=weight.get('kg'),
            watchKg=weight.get('Garmin'), appKg=weight.get('训记')))
    load = d['load']
    return dict(rows=rows, goals=WEEKLY, regions=list(MOVES),
                warning=bool(d['warning']),
                ratio=load.get('ratio') if load.get('day') == span[-1] else None,
                balanced=d['hrv'].get(span[-1], {}).get('status') == 'BALANCED',
                watchTime=stamp(d['activity_cache']), sleepTime=stamp(d['garmin']),
                appTime=stamp(d['today_cache']))


def write(d, root=ROOT, demo=False):
    data = json.dumps(snapshot(d, root, demo=demo), ensure_ascii=False, allow_nan=False).replace('<', r'\u003c')
    html = Path(__file__).with_suffix('.html').read_text(encoding='utf-8').replace('@@DATA@@', data)
    html = html.replace('@@BODY@@', Path(__file__).with_name('muscles.svg').read_text(encoding='utf-8'))
    if demo:
        html = html.replace('运动看板', '运动看板 · 模拟数据')
    target = root / ('demo.html' if demo else PAGE)
    with tempfile.NamedTemporaryFile(mode='w', dir=root, encoding='utf-8', delete=False) as f:
        f.write(html)
    os.replace(f.name, target)
    print(target)
    return target


def preview(path):
    # Do not serve a directory. Restrict the URL and host to this local preview.
    route = '/' + secrets.token_urlsafe(20)

    class Page(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path != route or self.headers.get('Host') != host:
                self.send_error(404)
                return
            content = path.read_bytes()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Length', str(len(content)))
            self.end_headers()
            self.wfile.write(content)

    with ThreadingHTTPServer(('127.0.0.1', 0), Page) as server:
        host = '127.0.0.1:%d' % server.server_port
        print('http://' + host + route, flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--preview', action='store_true')
    args = parser.parse_args()
    path = write(health.collect(datetime.now(health.TZ).date()))
    if args.preview:
        preview(path)
