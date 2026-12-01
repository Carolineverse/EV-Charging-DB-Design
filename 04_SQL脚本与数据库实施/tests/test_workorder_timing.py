from datetime import datetime,timedelta
import pytest
from evplatform.workorder_timing import response_state
@pytest.fixture(autouse=True)
def guard_test_db():pass

def test_deadline_boundary_and_missing_time_are_distinct():
    now=datetime(2026,12,1,12)
    assert response_state({'status':'PENDING_ACCEPT','accept_deadline':now+timedelta(seconds=1)},now)['state']=='ON_TIME'
    assert response_state({'status':'PENDING_ACCEPT','accept_deadline':now},now)['state']=='OVERDUE'
    source={'status':'PENDING_ARRIVAL','arrival_deadline':None}
    assert response_state(source,now)['state']=='UNKNOWN'
    assert source=={'status':'PENDING_ARRIVAL','arrival_deadline':None}

def test_response_stage_ignores_completed_stage_deadlines():
    now=datetime(2026,12,1,12)
    data={'status':'PROCESSING','accept_deadline':now-timedelta(days=1),'arrival_deadline':now-timedelta(days=1)}
    assert response_state(data,now)['state']=='INACTIVE'
    data['status']='PENDING_ARRIVAL';data['arrival_deadline']=now+timedelta(hours=1)
    assert response_state(data,now)['state']=='ON_TIME'
    assert response_state(data,now)['phase']=='ARRIVAL'
