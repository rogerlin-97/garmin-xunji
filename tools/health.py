"""按训练时间配对 Garmin 和训记记录，汇总力量、跑步、睡眠及 HRV。

report 离线查看缓存。refresh 只读更新数据并重新生成看板。
只有一端记录的训练仍会保留，配对不明确时标记待核对。
"""
import argparse
from datetime import date, datetime, timedelta
import json
from math import isfinite
from pathlib import Path
from statistics import mean
import sys
import time
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import gq
import os
import xunji

TZ = ZoneInfo('Asia/Shanghai')
CACHE = ROOT/'.local/health'
RUN = {'running','trail_running','treadmill_running','track_running','indoor_running','virtual_run'}
WINDOW = 28


def read(path):
    try:
        obj = json.loads(path.read_text())
        return obj if isinstance(obj,dict) else {}
    except (OSError, ValueError):
        return {}


def days(end, n):
    return [(end-timedelta(days=i)).isoformat() for i in reversed(range(n))]


def sleep_rows(data):
    rows = {}
    for row in data:
        v = row.get('values') or row.get('dailySleepDTO') or row
        day = row.get('calendarDate') or v.get('calendarDate')
        total = v.get('totalSleepTimeInSeconds') or v.get('sleepTimeSeconds')
        if day and total:
            score = v.get('sleepScore')
            if score is None:
                score = ((v.get('sleepScores') or {}).get('overall') or {}).get('value')
            rows[day] = dict(seconds=total,score=score,rhr=v.get('restingHeartRate'),
                             deep=v.get('deepTime',v.get('deepSleepSeconds')))
    return rows


def hrv_rows(data):
    rows = {}
    for v in data['hrvSummaries'] if isinstance(data,dict) else data:
        b = v.get('baseline') or {}
        rows[v['calendarDate']] = dict(hrv=v.get('lastNightAvg'),weekly=v.get('weeklyAvg'),
                                      status=v.get('status'),low=b.get('balancedLow'),high=b.get('balancedUpper'))
    return rows


def activities(data):
    rows = []
    seen = set()
    for a in data:
        key = a.get('activityId')
        if key is not None and key in seen:
            continue
        seen.add(key)
        rows.append(dict(start=a['startTimeLocal'][:19],kind=a['activityType']['typeKey'],
                         seconds=a.get('duration'),meters=a.get('distance'),
                         hr=a.get('averageHR'),load=a.get('activityTrainingLoad')))
    return rows


def loads(data):
    latest = data['mostRecentTrainingStatus']['latestTrainingStatusData']
    dev = max((v for v in latest.values() if v.get('acuteTrainingLoadDTO')),
              key=lambda v:v.get('calendarDate') or '')
    a = dev['acuteTrainingLoadDTO']
    acute, chronic = a.get('dailyTrainingLoadAcute'),a.get('dailyTrainingLoadChronic')
    return dict(day=dev.get('calendarDate'),acute=acute,chronic=chronic,status=a.get('acwrStatus'),
                ratio=round(acute/chronic,2) if acute is not None and chronic else None)


def weights(data):
    results = {}
    for row in data['dailyWeightSummaries']:
        for m in row.get('allWeightMetrics') or []:
            day = row.get('summaryDate') or m.get('calendarDate')
            if day and m.get('weight'):
                results[day] = m['weight']/1000
    return results


def age(obj, now):
    try:
        stamp = datetime.fromisoformat(obj['saved_at'])
        if not stamp.tzinfo:
            stamp = stamp.replace(tzinfo=TZ)
        seconds = (now-stamp).total_seconds()
        return seconds if seconds >= 0 else float('inf')
    except (ValueError, KeyError, TypeError):
        return float('inf')


def needs_day(obj,day,now):
    if obj.get('date') != day or not isinstance(obj.get('trains'),list):
        return True
    if day == now.date().isoformat():
        return age(obj,now) >= 300
    # 当天读到的空记录不封账，次日再次取数。
    return (obj.get('saved_at') or '')[:10] <= day


def refresh(now, force=False):
    span = days(now.date(),WINDOW)
    start,end = span[0],span[-1]
    errors = {}
    stamp = now.isoformat(timespec='seconds')
    def fail(name, exc):
        errors[name] = type(exc).__name__
        print(name, '未更新，保留原缓存', type(exc).__name__)
    client = None
    for name,method,params,convert in [
        ('sleep','get_sleep_daily',(start,end),sleep_rows),
        ('hrv','get_hrv_data_range',(start,end),hrv_rows),
        ('activity','get_activities_by_date',(start,end),activities),
        ('load','get_training_status',(end,),loads),
        ('weight','get_weigh_ins',(start,end),weights)]:
        path = CACHE/(name+'.json')
        cache = read(path)
        if not force and cache.get('end') == end and 'data' in cache and age(cache,now) < 300:
            continue
        try:
            if client is None:
                client = gq.connect()
            result = convert(getattr(client,method)(*params))
            if name in ('sleep','hrv') and not result:
                raise ValueError('no observations')
            if name == 'activity' and not result and any(a['start'][:10] in span for a in cache.get('data',[])):
                raise ValueError('empty activity range')
            xunji.save_cache(str(path),dict(start=start,end=end,saved_at=stamp,data=result))
            print('Garmin',name,'已更新')
        except (Exception,SystemExit) as exc:
            fail('Garmin/'+name,exc)
            if client is None:
                break
    if os.getenv('XUNJI_BODY_KEY') and (force or age(read(Path(xunji.BODY_CACHE)),now) >= 3600):
        try:
            xunji.read_body(120)
            if age(read(Path(xunji.BODY_CACHE)),datetime.now(TZ)) > 300:
                raise OSError('cache failed')
            print('训记体重已更新')
        except (Exception,SystemExit) as exc:
            fail('训记体重',exc)
    last = None
    for day in reversed(span):
        path = Path(xunji.CACHE_DIR)/(day+'.json')
        obj = read(path)
        if not needs_day(obj,day,now) and not (force and day in span[-2:]):
            continue
        if last is not None:
            time.sleep(max(0,16-(time.monotonic()-last)))
        if age(obj,now) < 31:
            time.sleep(31-age(obj,now))
        try:
            trains = xunji.read_xunji(day)
            if read(path).get('trains') != trains or age(read(path),datetime.now(TZ)) > 300:
                raise OSError('cache failed')
            print('训记',day,len(trains),'节',flush=True)
        except (Exception,SystemExit) as exc:
            fail('训记训练/'+day,exc)
            break
        last = time.monotonic()
    if not any(k.startswith('Garmin/') for k in errors):
        try:
            refresh_windows(client, now, force)
        except (Exception, SystemExit) as exc:
            fail('日常心率参考',exc)
    xunji.save_cache(str(CACHE/'status.json'),dict(saved_at=stamp,errors=errors))
    return errors


def strength(t):
    """只统计勾选的非有氧组。重量按 kg，单边记录乘二。"""
    count = 0
    volume = 0
    partial = bool(t.get('truncated'))
    for m in xunji.training_movements(t):
        if m.get('cardio') or m.get('type') == '有氧' or m.get('exetype') == 'cardio':
            continue
        partial |= bool(m.get('truncated'))
        for s in m.get('sets') or []:
            if s.get('done') is not True:
                continue
            if s.get('items') or s.get('dropSets'):
                partial = True
            count += 1
            try:
                w = float(s.get('weight') or 0)
                if not w:
                    continue
                if str(s.get('unit')).lower() != 'kg':
                    partial = True
                    continue
                volume += w * float(s['reps']) * (2 if m.get('singleSide') is True else 1)
            except (TypeError,KeyError,ValueError):
                partial = True
    return count,volume,partial


def sessions(acts, trains):
    """按上海时间匹配同日力量课。仅互相唯一且开练相差不超过 30 分钟才配对。"""
    g = [a for a in acts if a['kind']=='strength_training']
    x = []
    for day,day_trains in trains.items():
        for t in day_trains:
            count,volume,partial = strength(t)
            if count:
                start = datetime.fromtimestamp(t['start']/1000,TZ).replace(tzinfo=None) if t.get('start') else None
                x.append(dict(day=day,start=start,sets=count,kg=volume,partial=partial,
                              begin_ms=t.get('start'),end_ms=t.get('end')))
    candidates = []
    for row in x:
        candidates.append([i for i,a in enumerate(g) if row['day']==a['start'][:10] and row['start']
                           and abs((datetime.fromisoformat(a['start'])-row['start']).total_seconds()) <= 1800])
    matched = set()
    result = []
    for row,ids in zip(x,candidates):
        if len(ids)==1 and sum(ids[0] in other for other in candidates)==1:
            matched.add(ids[0])
            src = '双端'
        else:
            src = '训记'
        session = dict(row,src=src)
        if src=='双端':
            act = g[ids[0]]
            session.update(activity_hr=act.get('hr'), activity_load=act.get('load'),
                           activity_seconds=act.get('seconds'))
        result.append(session)
    for i,a in enumerate(g):
        if i not in matched:
            result.append(dict(day=a['start'][:10],src='Garmin',sets=None,kg=None,partial=False))
    for r in result:
        r['check'] = r['src']!='双端' and any(o['day']==r['day'] and o['src'] not in (r['src'],'双端') for o in result)
    return sorted(result,key=lambda r:r['day'])


def window_key(row):
    start,end = row.get('begin_ms'),row.get('end_ms')
    if row['src']!='训记' or row['check'] or not start or not end or end<=start:
        return None
    if datetime.fromtimestamp((end-1)/1000,TZ).date().isoformat()!=row['day']:
        return None
    return f"{row['day']}/{start}/{end}"


def sample_window(row, samples):
    """日常采样只作背景。按本机观察到的约 2 分钟间隔检查覆盖。"""
    lo,hi = row['begin_ms'],row['end_ms']
    points = {ts:v for ts,v in samples if lo<=ts<hi and isinstance(v,(int,float)) and v>0}
    stamps = [lo,*sorted(points),hi]
    enough = (len(points)>=3 and len(points)*120000 >= (hi-lo)*0.75
              and max(b-a for a,b in zip(stamps,stamps[1:]))<=360000)
    return dict(n=len(points),avg=round(mean(points.values()),1) if enough else None)


def refresh_windows(client, now, force=False):
    data = collect(now.date())
    path = CACHE/'windows.json'
    old = read(path)
    saved = {k:v for k,v in old.items() if k[:10] in data['span']}
    pending = {}
    for row in data['sessions']:
        key = window_key(row)
        if not key or row['day'] not in data['span'][-7:] or row['end_ms']>now.timestamp()*1000:
            continue
        entry = saved.get(key,{})
        today = row['day']==data['span'][-1]
        if entry and not force and (age(entry,now)<300 or
                (not today and entry['saved_at'][:10]>row['day'])):
            continue
        pending.setdefault(row['day'],[]).append((key,row))
    for day,items in sorted(pending.items(), reverse=True):
        if client is None:
            client = gq.connect()
        samples = client.get_heart_rates(day)['heartRateValues']
        for key,row in items:
            saved[key] = dict(sample_window(row,samples),saved_at=now.isoformat(timespec='seconds'))
        xunji.save_cache(str(path),saved)


def heart_note(row):
    if row['src']=='双端':
        seconds = row.get('activity_seconds')
        return (f" · 手表 {duration(seconds) if seconds is not None else '—'}"
                f" · 活动均心 {num(row.get('activity_hr'))} · 单次负荷 {num(row.get('activity_load'),1)}")
    if row['src']!='训记' or row['check']:
        return ''
    entry = row.get('samples')
    if not entry:
        return ' · 日常心率未核对'
    if entry['avg'] is None:
        return ' · 日常心率缺测' if not entry['n'] else ' · 日常心率样本不足'
    return f" · 日常采样均值 {entry['avg']:.1f} bpm（{entry['n']} 点）"


def daily_weights(records, garmin, end):
    """One daily reading. Keep both source values for provenance and disagreement checks."""
    daily = {}

    def put(day, raw, source):
        try:
            kg = float(raw)
            if date.fromisoformat(day).isoformat() > end or not isfinite(kg) or kg <= 0:
                return
        except (ValueError, TypeError, OverflowError):
            return
        daily.setdefault(day, {})[source] = kg

    for r in records:
        if r.get('type', 'weight') == 'weight' and (r.get('unit') or 'kg').lower() == 'kg':
            put(r.get('date'), r.get('value'), '训记')
    for day, kg in garmin.items():
        put(day, kg, 'Garmin')
    for item in daily.values():
        item['kg'] = item.get('Garmin', item.get('训记'))
    return daily


def collect(today):
    span = days(today,WINDOW)
    sources = {key:read(CACHE/(key+'.json')) for key in ('sleep','hrv','activity','load','weight')}
    data = {k:v.get('data') for k,v in sources.items()}
    body = read(Path(xunji.BODY_CACHE))
    weights_by_day = daily_weights(body.get('records', []), data['weight'] or {}, span[-1])
    weight_day = max(weights_by_day, default=None)
    last = weights_by_day.get(weight_day)
    trains = {}
    provisional = []
    for day in span:
        obj = read(Path(xunji.CACHE_DIR)/(day+'.json'))
        if obj.get('date')==day and isinstance(obj.get('trains'),list):
            trains[day] = obj['trains']
            if day<span[-1] and (obj.get('saved_at') or '')[:10]<=day:
                provisional.append(day)
    acts = [a for a in data['activity'] or [] if a['start'][:10] in span]
    sleep,hrv = data['sleep'] or {},data['hrv'] or {}
    status = read(CACHE/'status.json')
    warnings = list(status.get('errors',{}))
    for key,entry in sources.items():
        if entry.get('end') != span[-1] or entry.get('start','') > span[0] or 'data' not in entry:
            warnings.append('Garmin/'+key+' 缓存未覆盖窗口')
    if provisional:
        warnings.append('训记待复核 '+','.join(provisional))
    if len(trains)<len(span):
        warnings.append('训记缺失 '+str(len(span)-len(trains))+' 天')
    if os.getenv('XUNJI_BODY_KEY') and not body.get('saved_at'):
        warnings.append('体重缓存缺失')
    if (data['load'] or {}).get('day') != span[-1]:
        warnings.append('负荷日期非当天')
    merged = sessions(acts,trains)
    windows = read(CACHE/'windows.json')
    for row in merged:
        row['samples'] = windows.get(window_key(row))
    return dict(span=span, sleep=sleep,hrv=hrv,acts=acts,load=data['load'] or {},trains=trains,
                sessions=merged,warning=warnings,
                weights_by_day=weights_by_day,
                weight=(weight_day,last['kg'],'Garmin' if 'Garmin' in last else '训记') if last else None,
                garmin=sources['sleep'].get('saved_at',''),body=body.get('saved_at',''),
                activity_cache=sources['activity'].get('saved_at',''),
                activity_span=(sources['activity'].get('start',''),sources['activity'].get('end','')),
                stamp=status.get('saved_at',''), today_cache=read(Path(xunji.CACHE_DIR)/(span[-1]+'.json')).get('saved_at',''))


def stats(d,span):
    def series(source,field):
        return [d[source][day][field] for day in span if d[source].get(day,{}).get(field) is not None]
    result = {}
    for name,source,field in [('sleep','sleep','seconds'),('deep','sleep','deep'),('score','sleep','score'),
                              ('rhr','sleep','rhr'),('hrv','hrv','hrv')]:
        vals = series(source,field)
        result[name] = mean(vals) if vals else None
        result[name+'_n'] = len(vals)
    ss = [r for r in d['sessions'] if r['day'] in span]
    runs = [a for a in d['acts'] if a['start'][:10] in span and a['kind'] in RUN]
    result.update(both=sum(r['src']=='双端' for r in ss), x=sum(r['src']=='训记' for r in ss),
                  g=sum(r['src']=='Garmin' for r in ss),check=any(r['check'] for r in ss),
                  count=len(ss), sets=sum(r['sets'] or 0 for r in ss), kg=sum(r['kg'] or 0 for r in ss),
                  partial=any(r['partial'] for r in ss), km=sum(a.get('meters') or 0 for a in runs)/1000,
                  runs=len(runs),x_days=sum(day in d['trains'] for day in span))
    return result


def extra_runs(span, acts):
    """仅采用已核实的补录，同日已有 Garmin 跑步时暂停合并，避免重复。"""
    import csv
    result,check = {},[]
    path = ROOT/'data/训练补录.csv'
    if not path.exists():
        return result,check
    with path.open(encoding='utf-8-sig') as f:
        for row in csv.DictReader(f):
            day = row['日期']
            if day not in span or row['项目'] not in ('跑步机','跑步') or not row['来源']:
                continue
            if any(a['kind'] in RUN and a['start'][:10]==day for a in acts) or day in result:
                check.append(day)
                continue
            result[day] = float(row['公里'])
    return result,check


def num(value, digits=0):
    return '—' if value is None else f'{value:,.{digits}f}'


def duration(seconds):
    if seconds is None:
        return '—'
    h,m = divmod(round(seconds/60),60)
    return f'{h}时{m:02d}分'


def coverage(d,span):
    rows = [r for r in d['sessions'] if r['day'] in span and r['src']=='训记']
    if not rows:
        return ''
    if any(r['check'] for r in rows) or d['warning']:
        return '记录不全或匹配待核对，暂不判断力量课覆盖。'
    n = sum((r.get('samples') or {}).get('avg') is not None for r in rows)
    return (f"{len(rows)} 次训记力量课未匹配到手表力量活动，其中 {n} 次有可用的日常心率采样。"
            "手表负荷仅作部分参考，不能据此建议加量。")


def summary_lines(d,span):
    s = stats(d,span)
    n = len(span)
    last = d['hrv'].get(span[-1],{})
    load = d['load']
    extra,check = extra_runs(span,d['acts'])
    yield f"{span[0]} 至 {span[-1]} · 训记日缓存 {s['x_days']}/{n}"
    yield (f"睡眠 {duration(s['sleep'])}（{s['sleep_n']}晚）　评分 {num(s['score'],1)}（{s['score_n']}晚）　"
           f"深睡 {duration(s['deep'])}（{s['deep_n']}晚）")
    yield (f"夜间 HRV 均值 {num(s['hrv'],1)} ms（{s['hrv_n']}晚）　"
           f"静息心率 {num(s['rhr'],1)} bpm（{s['rhr_n']}晚）")
    if last:
        yield f"窗口末日 Garmin HRV 七日均值 {num(last.get('weekly'))} ms　状态 {last.get('status')}"
    yield (f"已录力量 {'待核对' if s['check'] else str(s['count'])+'次'}　双端 {s['both']}　"
           f"仅训记 {s['x']}　仅 Garmin {s['g']}　训记 {s['sets']} 组（含热身），外重容量 {num(s['kg'],1)} kg"
           + ('，复杂组或截断数据待复核' if s['partial'] else ''))
    yield (f"Garmin 跑步 {s['runs']} 次 {s['km']:.2f} km　台账另补 {sum(extra.values()):.2f} km　"
           f"已录合计 {s['km']+sum(extra.values()):.2f} km" + ('　补录同日重合待核对' if check else ''))
    if load.get('day') in span:
        yield (f"Garmin {load['day']} 急性/慢性 {load['acute']}/{load['chronic']}　"
               f"ACWR {num(load['ratio'],2)}（仅手表口径）")
    if coverage(d,span):
        yield coverage(d,span)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('mode',choices=['refresh','report'],nargs='?',default='report')
    p.add_argument('--days',type=int,choices=range(1,WINDOW+1),default=7)
    p.add_argument('--force',action='store_true',help='重查 Garmin、训记最近两天与体重')
    p.add_argument('--daily',action='store_true')
    args = p.parse_args()
    now = datetime.now(TZ)
    if args.mode=='refresh' and not os.getenv("XUNJI_KEY"):
        p.error("请先设置 XUNJI_KEY，参考 README 的账号接入步骤。")
    failures = refresh(now,args.force) if args.mode=='refresh' else {}
    d = collect(now.date())
    span = d['span'][-args.days:]
    print('本地快照 · Garmin 睡眠',d['garmin'],'· 训记当天',d['today_cache'])
    if d['warning']:
        print('以下为已取得记录，缺失不等于零。请检查',*d['warning'])
    print(*summary_lines(d,span),sep='\n')
    if d['weight']:
        print('最近体重',*d['weight'])
    if args.daily:
        for day in span:
            s = d['sleep'].get(day,{})
            h = d['hrv'].get(day,{})
            strength_info = [r['src']+' '+num(r['sets'])+'组'+heart_note(r) for r in d['sessions'] if r['day']==day]
            print(day,duration(s.get('seconds')),'睡眠分',num(s.get('score')),'HRV',num(h.get('hrv')),
                  '静息',num(s.get('rhr')),*strength_info)
    if args.mode=='refresh':
        import sports
        sports.write(d)
        if failures:
            raise SystemExit(1)


if __name__=='__main__':
    main()
