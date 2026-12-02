"""Read-only unit-price comparison; never estimates a final order bill."""
from dataclasses import dataclass
from datetime import time
from decimal import Decimal


@dataclass(frozen=True)
class UnitRate:
    start: time
    end: time
    electricity: Decimal
    service: Decimal
    end_of_day: bool = False
    period_type: str | None = None


def compare_rates(old, new):
    def second(t): return t.hour*3600+t.minute*60+t.second
    def intervals(r):
        a,b=second(r.start),86400 if r.end_of_day else second(r.end)
        if a==b:return []
        return [(a,b)] if a<b else [(a,86400),(0,b)]
    points={0,86400}
    for rate in (*old,*new):
        for a,b in intervals(rate):points.update((a,b))
    points=sorted(points)
    def clock(v): return '24:00:00' if v==86400 else f'{v//3600:02}:{v%3600//60:02}:{v%60:02}'
    def price(rate):
        return {'period_type':rate.period_type,'electricity':str(rate.electricity),'service':str(rate.service),'total':str(rate.electricity+rate.service)}
    result=[]
    for a,b in zip(points,points[1:]):
        if a==b:continue
        before=[r for r in old if any(x<=a<b<=y for x,y in intervals(r))]
        after=[r for r in new if any(x<=a<b<=y for x,y in intervals(r))]
        if len(after)!=1:raise ValueError('草稿时段存在断档或重叠，请先继续编辑')
        issue=None if len(before)==1 else '原价格时段缺失' if not before else '原价格时段重叠'
        result.append({'start':clock(a),'end':clock(b),'old':price(before[0]) if not issue else None,
                       'new':price(after[0]),'delta':str(after[0].electricity+after[0].service-before[0].electricity-before[0].service) if not issue else None,
                       'issue':issue})
    return result
