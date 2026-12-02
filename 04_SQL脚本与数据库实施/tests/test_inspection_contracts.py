from datetime import datetime,timedelta
import pytest
from pydantic import ValidationError
from evplatform.web.inspection_contracts import InspectionSubmission,ReplacementItem,validate_occurrence


@pytest.fixture(autouse=True)
def guard_test_db():pass  # Pure input contracts; no database connection.


@pytest.mark.parametrize('result',['ABNORMAL','INCOMPLETE'])
def test_non_normal_checks_require_reason(result):
    with pytest.raises(ValidationError):
        InspectionSubmission(pile_id='P1',inspected_at=datetime(2026,12,3),result=result,evidence='现场检查记录',reason=' ')


@pytest.mark.parametrize('quantity',[0,-1,1.5,'2',True])
def test_parts_quantity_is_a_positive_integer(quantity):
    with pytest.raises(ValidationError):
        ReplacementItem(name='接触器',specification='型号A',quantity=quantity,reason='触点烧蚀',replaced_at=datetime(2026,12,3))


def test_actual_time_is_separate_from_recording_time_and_respects_arrival():
    now=datetime(2026,12,3,12);arrival=now-timedelta(hours=2)
    validate_occurrence(now-timedelta(hours=1),now,arrival)
    with pytest.raises(ValueError):validate_occurrence(now+timedelta(seconds=1),now)
    with pytest.raises(ValueError):validate_occurrence(arrival-timedelta(seconds=1),now,arrival)
