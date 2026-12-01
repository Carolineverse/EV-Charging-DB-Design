from dataclasses import replace
from datetime import datetime,time,timedelta,timezone
from decimal import Decimal as D
import pytest
from evplatform.pricing_v4_preview import Rate,Version,SegmentError,preview
@pytest.fixture(autouse=True)
def guard_test_db():pass
START=datetime(2026,12,1,22,50)
def version(id=1,enterprise=None,start=datetime(2026,1,1),end=None,e='1',s='0.3',free=0,minimum='0'):
 return Version(id,'S',enterprise,start,end,(Rate(id*10,time(),time(12),D(e),D(s)),Rate(id*10+1,time(12),time(),D(e),D(s))),free,D(minimum))
def run(versions,**kwargs):
 args=dict(start=START,end=START+timedelta(minutes=20),energy=D('10.000'),station_id='S',versions=tuple(versions),startup_version_id=1);args.update(kwargs);return preview(**args)
def test_version_change_with_startup_free_and_minimum_only():
 cut=START+timedelta(minutes=10)
 p=run([version(end=cut,free=15,minimum='10'),version(2,start=cut,e='2',s='0.4',free=0,minimum='99')])
 assert [s.version_id for s in p.segments]==[1,2,2]
 assert [s.energy for s in p.segments]==[D('5'),D('2.5'),D('2.5')]
 assert p.electricity==15 and p.service==1 and p.payable==16 and p.free_minutes==15
 assert p.minimum_adjustment==0 and sum(s.energy for s in p.segments)==D('10.000')
def test_midnight_splits_natural_days():
 start=datetime(2026,12,1,23,50);p=run([version()],start=start,end=start+timedelta(minutes=20))
 assert len(p.segments)==2 and p.segments[0].end==datetime(2026,12,2)
 assert p.segments[0].energy==p.segments[1].energy==5
@pytest.mark.parametrize('energy',['0.001','0.002','0.007','1.001','9.999'])
def test_three_decimal_residual_is_conserved_and_deterministic(energy):
 v=version(free=1);begin=datetime(2026,12,1,11,59)
 args=dict(start=begin,end=begin+timedelta(minutes=3),energy=D(energy))
 a=run([v],**args);b=run([v],**args)
 assert sum(s.energy for s in a.segments)==D(energy) and a==b
 assert all(s.energy>=0 and s.energy==s.energy.quantize(D('0.001')) for s in a.segments)
def test_enterprise_priority_then_public_fallback():
 cut=START+timedelta(minutes=10)
 p=run([version(),version(2,enterprise='E',end=cut,e='0.5')],enterprise_id='E',startup_version_id=2)
 assert [s.version_id for s in p.segments]==[2,1] and p.electricity==D('7.50')
 personal=run([version(),version(2,enterprise='E',e='0.5')]);assert personal.electricity==10
@pytest.mark.parametrize('versions',[[version(),version(2)],[version(end=START+timedelta(minutes=5))]])
def test_overlap_or_missing_version_blocks(versions):
 with pytest.raises(SegmentError):run(versions)
def test_missing_and_overlapping_periods_block():
 v=version();late=v.rates[1]
 with pytest.raises(SegmentError):run([replace(v,rates=(late,late))])
 with pytest.raises(SegmentError):run([replace(v,rates=(v.rates[0],))])
def test_exact_boundary_uses_new_version():
 old=version(end=START);new=version(2,start=START,e='2')
 assert run([old,new],startup_version_id=2).electricity==20
 with pytest.raises(SegmentError):run([old,new],startup_version_id=1)
def test_zero_energy_does_not_charge_minimum():
 p=run([version(free=15,minimum='100')],energy=D('0.000'));assert p.payable==0 and p.minimum_adjustment==0
 p=run([version(minimum='100')],end=START,energy=D('0.000'));assert p.payable==0 and p.segments==()
def test_service_only_coupon_and_minimum_adjustment():
 p=run([version(minimum='20')],discount=D('10.00'));assert p.minimum_adjustment==7 and p.payable==10
 with pytest.raises(SegmentError):run([version()],discount=D('3.01'))
def test_inactive_and_wrong_station_not_selected():
 with pytest.raises(SegmentError):run([replace(version(),status='INACTIVE')])
 with pytest.raises(SegmentError):run([replace(version(),station_id='OTHER')])
def test_invalid_inputs_block():
 with pytest.raises(SegmentError):run([version()],energy=D('1.0001'))
 with pytest.raises(SegmentError):run([version()],energy=D('-1'))
 with pytest.raises(SegmentError):run([version()],start=START.replace(tzinfo=timezone.utc))
 with pytest.raises(SegmentError):run([replace(version(),rates=(Rate(1,time(),time(),D(1),D(1)),))])
