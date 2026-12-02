"""Allocate public version IDs under a table lock; never overwrite reserved IDs."""
from sqlalchemy import text
from fastapi import HTTPException


def allocate_public_pair(session):
    greatest=session.execute(text('SELECT COALESCE(MAX(rule_version_id),0) FROM dbo.BillingRuleVersion WITH(TABLOCKX,HOLDLOCK)')).scalar_one()
    if greatest>2**63-4:
        raise HTTPException(409,'价格版本编号空间不足，请先核实')
    def reserve(count):
        return session.execute(text('''DECLARE @first sql_variant;
            EXEC sys.sp_sequence_get_range @sequence_name=N'dbo.PublicTariffVersionSequence',
              @range_size=:count,@range_first_value=@first OUTPUT;
            SELECT CONVERT(bigint,@first);'''),{'count':count}).scalar_one()
    first=reserve(2)
    if first<=greatest:
        skip=greatest-(first+1)
        if skip>0:reserve(skip)
        first=reserve(2)
    return first,first+1
