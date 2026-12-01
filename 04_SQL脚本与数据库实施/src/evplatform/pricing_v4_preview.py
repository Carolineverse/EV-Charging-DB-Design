"""V4 pricing preview kernel. Not connected to live charging or the SQL procedure."""
from dataclasses import dataclass
from datetime import datetime,time,timedelta
from decimal import Decimal,ROUND_HALF_UP

D=Decimal
class SegmentError(ValueError):pass
@dataclass(frozen=True)
class Rate:
    rule_id:int
    start:time
    end:time
    electricity:D
    service:D
@dataclass(frozen=True)
class Version:
    version_id:int
    station_id:str
    enterprise_id:str|None
    effective_from:datetime
    effective_to:datetime|None
    rates:tuple[Rate,...]
    free_minutes:int=0
    minimum:D=D('0.00')
    status:str='ACTIVE'
@dataclass(frozen=True)
class Segment:
    version_id:int
    rule_id:int
    start:datetime
    end:datetime
    energy:D
    electricity:D
    service_before_free:D
    free_service:D
@dataclass(frozen=True)
class Preview:
    segments:tuple[Segment,...]
    electricity:D
    service_before_free:D
    free_service:D
    service:D
    minimum_adjustment:D
    discount:D
    payable:D
    startup_version_id:int
    free_minutes:int

def micros(delta):return (delta.days*86400+delta.seconds)*1000000+delta.microseconds
def money(value):return value.quantize(D('0.01'),rounding=ROUND_HALF_UP)
def decimal(value):
    if not isinstance(value,D) or not value.is_finite() or value<0:raise SegmentError('金额和电量须为非负有限Decimal')
def naive(value):
    if value.tzinfo is not None:raise SegmentError('时间必须使用一致的本地时间口径')

def preview(*,start:datetime,end:datetime,energy:D,station_id:str,versions:tuple[Version,...],startup_version_id:int,enterprise_id:str|None=None,discount:D=D('0.00')):
    naive(start);naive(end);decimal(energy);decimal(discount)
    if end<start or (end==start and energy>0):raise SegmentError('充电时间或瞬时电量不合法')
    lookup_end=end if end>start else start+timedelta(microseconds=1)
    if energy!=energy.quantize(D('0.001')):raise SegmentError('确认电量最多三位小数')
    if discount!=money(discount):raise SegmentError('优惠金额最多两位小数')
    relevant=[]
    for v in versions:
        if v.station_id!=station_id or v.status!='ACTIVE' or v.enterprise_id not in (None,enterprise_id):continue
        naive(v.effective_from)
        if v.effective_to is not None:
            naive(v.effective_to)
            if v.effective_to<=v.effective_from:raise SegmentError('版本有效区间非法')
        if v.effective_from<lookup_end and (v.effective_to is None or v.effective_to>start):relevant.append(v)
    def choose(a,b):
        candidates=[v for v in relevant if v.effective_from<=a and (v.effective_to is None or b<=v.effective_to)]
        specific=[v for v in candidates if enterprise_id is not None and v.enterprise_id==enterprise_id]
        matches=specific or [v for v in candidates if v.enterprise_id is None]
        if len(matches)!=1:raise SegmentError('适用版本缺失或同优先级版本重叠')
        return matches[0]
    startup=choose(start,start+timedelta(microseconds=1))
    if startup.version_id!=startup_version_id:raise SegmentError('启动版本与启动时适用版本不符')
    decimal(startup.minimum)
    if startup.minimum!=money(startup.minimum):raise SegmentError('起步金额最多两位小数')
    if not isinstance(startup.free_minutes,int) or startup.free_minutes<0:raise SegmentError('免费分钟数非法')
    if end==start:
        if discount:raise SegmentError('零电量订单不能抵券')
        return Preview((),D('0.00'),D('0.00'),D('0.00'),D('0.00'),D('0.00'),D('0.00'),D('0.00'),startup.version_id,startup.free_minutes)
    duration=micros(end-start)
    free_until=start+timedelta(microseconds=min(duration,startup.free_minutes*60*1000000))
    cuts={start,end,free_until}
    for v in relevant:
        for point in (v.effective_from,v.effective_to):
            if point is not None and start<point<end:cuts.add(point)
    day=start.date()+timedelta(days=1)
    while datetime.combine(day,time())<end:
        cuts.add(datetime.combine(day,time()));day+=timedelta(days=1)
    coarse=sorted(cuts);pieces=[]
    for a,b in zip(coarse,coarse[1:]):
        if a==b:continue
        version=choose(a,b);points={a,b}
        for rate in version.rates:
            decimal(rate.electricity);decimal(rate.service)
            if any(v!=v.quantize(D('0.0001')) for v in (rate.electricity,rate.service)):raise SegmentError('费率最多四位小数')
            if rate.start.tzinfo is not None or rate.end.tzinfo is not None or rate.start.microsecond or rate.end.microsecond or rate.start==rate.end:raise SegmentError('分时时段须为不同的整秒本地时刻')
            for clock in (rate.start,rate.end):
                point=datetime.combine(a.date(),clock)
                if a<point<b:points.add(point)
        points=sorted(points)
        for left,right in zip(points,points[1:]):
            matches=[]
            for rate in version.rates:
                for date in (left.date()-timedelta(days=1),left.date()):
                    window_start=datetime.combine(date,rate.start);window_end=datetime.combine(date,rate.end)
                    if window_end<=window_start:window_end+=timedelta(days=1)
                    if window_start<=left<right<=window_end:matches.append(rate)
            if len(matches)!=1:raise SegmentError('分时时段缺失或重叠')
            pieces.append((version,matches[0],left,right))
    # Integer milli-kWh, largest remainder; ties go to the earlier segment.
    units=int(energy*1000);weights=[micros(b-a) for _,_,a,b in pieces]
    allocated=[units*w//duration for w in weights]
    remaining=units-sum(allocated)
    order=sorted(range(len(pieces)),key=lambda i:(-(units*weights[i]%duration),i))
    for i in order[:remaining]:allocated[i]+=1
    result=[]
    for (v,r,a,b),units in zip(pieces,allocated):
        kwh=D(units)/1000;e=money(kwh*r.electricity);s=money(kwh*r.service)
        result.append(Segment(v.version_id,r.rule_id,a,b,kwh,e,s,s if b<=free_until else D('0.00')))
    electricity=sum((r.electricity for r in result),D('0.00'));before=sum((r.service_before_free for r in result),D('0.00'));free=sum((r.free_service for r in result),D('0.00'));service=before-free
    minimum=max(D('0.00'),startup.minimum-electricity-service) if energy>0 else D('0.00')
    if discount>service+minimum:raise SegmentError('平台券不能抵扣电费或超过服务费及起步补差')
    return Preview(tuple(result),electricity,before,free,service,minimum,discount,electricity+service+minimum-discount,startup.version_id,startup.free_minutes)
