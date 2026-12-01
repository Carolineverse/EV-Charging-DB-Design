"""Offline V4 example. Does not connect to a database or change any billing."""
import json
from dataclasses import asdict
from datetime import datetime,time
from decimal import Decimal as D
from evplatform.pricing_v4_preview import Rate,Version,preview
start=datetime(2026,12,1,22,50);cut=datetime(2026,12,1,23);end=datetime(2026,12,1,23,10)
def rates(id,e,s):return (Rate(id*10,time(),time(12),D(e),D(s)),Rate(id*10+1,time(12),time(),D(e),D(s)))
old=Version(1,'EXAMPLE',None,datetime(2026,1,1),cut,rates(1,'1','0.3'),15,D('10'))
new=Version(2,'EXAMPLE',None,cut,None,rates(2,'2','0.4'),0,D('99'))
result=preview(start=start,end=end,energy=D('10.000'),station_id='EXAMPLE',versions=(old,new),startup_version_id=1)
print(json.dumps(asdict(result),ensure_ascii=False,indent=2,default=str))
