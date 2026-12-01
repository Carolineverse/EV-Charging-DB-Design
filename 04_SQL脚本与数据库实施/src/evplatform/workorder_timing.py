"""Read-only workorder response state; never invent absent historical deadlines."""
def response_state(order,now):
    phase={'PENDING_ACCEPT':'ACCEPT','PENDING_ARRIVAL':'ARRIVAL'}.get(order['status'])
    if phase is None:
        return {'phase':None,'state':'INACTIVE','deadline':None,'urged_at':None,'grace_deadline':None}
    prefix='accept' if phase=='ACCEPT' else 'arrival'
    deadline=order.get(prefix+'_deadline')
    return {'phase':phase,'state':'UNKNOWN' if deadline is None else 'OVERDUE' if now>=deadline else 'ON_TIME',
            'deadline':deadline,'urged_at':order.get(prefix+'_urged_at'),'grace_deadline':order.get(prefix+'_urge_deadline')}
