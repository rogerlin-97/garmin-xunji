"""把训记已完成的动作组补到 Garmin 原有的力量训练中。

只处理当天两端各一节、时间匹配且手表仅记录一组未知动作的情况。
默认预览。加 --write 并确认日期后，先备份原组，再写入并回读核对。
"""
import argparse
from datetime import date, datetime
from math import isfinite
from pathlib import Path

import gq
import xunji
from tools import health


def check(ok, message):
    if not ok:
        raise ValueError(message)


def prepare(day, trains, activities):
    matches = [a for a in activities if a['activityType']['typeKey']=='strength_training']
    check(len(matches)==len(trains)==1, '当天两端必须各有且仅有一节力量训练。')
    activity, train = matches[0], trains[0]
    check(activity['startTimeLocal'][:10]==day and train.get('datestr',day)==day, '活动日期不一致。')
    rows = health.sessions(health.activities(matches), {day:trains})
    check(len(rows)==1 and rows[0]['src']=='双端', '请检查日期、时区及两端开练时间差（最多 30 分钟）。')
    row = rows[0]
    check(not row['partial'], '记录截断、单位异常或有未支持的组合。')
    moves = []
    for m in xunji.training_movements(train):
        if m.get('cardio') or m.get('type')=='有氧' or m.get('exetype')=='cardio':
            continue
        check(m.get('singleSide') is None or isinstance(m['singleSide'], bool), '单边标记异常。')
        for s in m.get('sets') or []:
            if s.get('done') is not True:
                continue
            w = float(s.get('weight') or 0)
            n = float(s.get('reps') or 0)
            check(isfinite(w) and w>=0 and n.is_integer() and n>0, '请核对次数和重量。')
        moves.append(m)
    sets, missing = xunji.build_payload([dict(movements=moves)], xunji.load_mapping(), activity['activityId'])
    check(not missing, '有未映射动作，请核对 xunji_mapping.json：' + '、'.join(missing))
    active = [s for s in sets if s['setType']=='ACTIVE']
    kg = sum(max(0,s['weight'])*s['repetitionCount'] for s in active)/1000
    check(len(active)==row['sets']>0 and abs(row['kg']-kg)<0.001, '组数或容量对不上。')
    return activity, sets


def signature(sets):
    return [(s['setType'], [(e['category'],e.get('name')) for e in s.get('exercises') or []],
             s.get('repetitionCount'),s.get('weight')) for s in sets if s['setType']=='ACTIVE']


def sync(day, client, trains, write=False):
    activity, sets = prepare(day, trains, client.get_activities_by_date(day, day))
    aid = activity['activityId']
    def read():
        return client.get_activity_exercise_sets(aid)['exerciseSets']
    old = read()
    if signature(old)==signature(sets):
        print('动作、次数和重量已一致，跳过。')
        return
    check(len(old)==1 and signature(old) and
          signature(old)[0][1]==[('UNKNOWN',None)] and
          old[0].get('weight') in (None,0,-1), '原活动并非单组未知动作，保留原样。')
    print('目标活动', activity['startTimeLocal'], '将替换 1 组未知动作。')
    xunji.preview(sets, [])
    if not write:
        print('仅预览，未写入。')
        return
    if input('确认替换请再输入活动日期 YYYY-MM-DD：').strip()!=day:
        print('已取消。')
        return
    check(read()==old, '活动已变动，请重新预览。')
    backup = Path(__file__).parent/'.local'/'backup'/f'{day}-{datetime.now():%H%M%S%f}.json'
    xunji.save_cache(str(backup),dict(activityId=aid,exerciseSets=old))
    client.set_activity_exercise_sets(aid,dict(activityId=aid,exerciseSets=sets))
    result = read()
    check(signature(result)==signature(sets) and len(result)==len(sets),
          '已发出写入，但回读不符，请检查 Garmin Connect 和本地备份。')
    print('写入并核对成功，训练组数', len(signature(result)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('day',type=date.fromisoformat)
    parser.add_argument('--write',action='store_true')
    args = parser.parse_args()
    day = args.day.isoformat()
    try:
        sync(day, gq.connect(), xunji.read_xunji(day), args.write)
    except ValueError as error:
        raise SystemExit(str(error))
    except Exception as error:
        raise SystemExit('操作未确认，请先核对 Garmin 记录。' + type(error).__name__)
