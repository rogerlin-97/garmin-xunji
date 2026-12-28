"""用 28 天虚构训练生成 demo.html，不连接账号，也不读取个人缓存。

运行 python demo.py 可以重建演示。样本特意保留一次只有训记的力量课，
方便观察看板如何区分双端配对与单端记录。
"""
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent/'tools'))
import health
import sports


def sample():
    span = health.days(date(2025, 5, 18), 28)
    stamp = span[-1]+'T20:00:00+08:00'
    trains, sleep, hrv, weights, acts = {}, {}, {}, {}, []
    for i, day in enumerate(span):
        trains[day] = []
        sleep[day] = dict(seconds=24500+(i*1523)%6200,deep=4510+(i*517)%2400,
                          score=74+(i*13)%22,rhr=51+i*7%10)
        hrv[day] = dict(hrv=52+(i*9)%21,status='BALANCED')
        weights[day] = dict(kg=72+(i*3%7)/10,Garmin=72+(i*3%7)/10)
        if i%7 in [1,5]:
            acts.append(dict(start=day+' 07:00:00',kind='running',meters=3700+i*137))
        if i%7 in [0,2,4,6]:
            names = [('哑铃卧推','杠铃卧推','哑铃弯举'),('深蹲','腿举','坐姿髋外展'),
                     ('高位下拉','侧平举','器械推胸'),('哑铃箭步蹲','哑铃推肩','罗马尼亚硬拉')][i%7//2]
            ms=int(datetime.fromisoformat(day+'T18:30:00+08:00').timestamp()*1000)
            trains[day].append(dict(start=ms,end=ms+2700000,movements=[
                dict(name=name,sets=[dict(done=True,reps=10,weight=12+j*4,unit='kg') for _ in range(3+i%3)])
                for j,name in enumerate(names)]))
            if i != 25:
                acts.append(dict(start=day+' 18:32:00',kind='strength_training',seconds=2640,hr=107,load=23))
    return dict(span=span,acts=acts,activity_span=(span[0],span[-1]),trains=trains,
                sessions=health.sessions(acts,trains),sleep=sleep,hrv=hrv,weights_by_day=weights,
                load=dict(day=span[-1],ratio=1.05),activity_cache=stamp,garmin=stamp,today_cache=stamp,warning=[])


if __name__=='__main__':
    sports.write(sample(), demo=True)
