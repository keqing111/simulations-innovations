"""A deliberately coarse rate-memory diagnostic, NOT a DCQCN implementation.

Ideal fair-share targets fall immediately; upward recovery halves the gap
every recovery_us. A new flow begins at its fair target, omitting initial
overshoot, queues, ECN thresholds and packet loss. Never use this as measured
network performance. It is a falsifiable attempt to rank existing plans.
"""
import math
from resource_order.concurrent_predict import evaluate as fluid_evaluate


class RecoveryRates:
    description='lagged fair-share rate-memory diagnostic; NOT DCQCN or ns-3 performance'

    def __init__(self,recovery_us):
        if not math.isfinite(recovery_us) or recovery_us<=0:
            raise ValueError('recovery time must be positive and finite')
        self.period=recovery_us;self.state={};self.previous=-1.

    def update(self,now,targets):
        if now<self.previous:raise ValueError('time decreased')
        self.previous=now
        self.state={i:s for i,s in self.state.items() if i in targets}
        result={};wake=float('inf')
        for i,target in targets.items():
            if not math.isfinite(target) or target<=0:raise ValueError('invalid fair target')
            if i not in self.state:
                self.state[i]=(target,now+self.period)
            cap,due=self.state[i]
            if target<cap:
                cap=target;due=now+self.period
            elif now>=due-1e-9:
                # Recover once using the current target. Do not pretend that
                # newly available headroom existed during earlier skipped ticks.
                cap=(cap+target)/2;due=now+self.period
            result[i]=min(cap,target)
            self.state[i]=(cap,due)
            if cap<target:wake=min(wake,due)
        return result,wake


def evaluate(plan,network,*,slots=1,recovery_us=900.,keep_events=False):
    if not math.isfinite(recovery_us) or recovery_us<0:
        raise ValueError('recovery time must be nonnegative and finite')
    policy=RecoveryRates(recovery_us) if recovery_us else None
    result=fluid_evaluate(plan,network,slots=slots,shared=True,
                         keep_events=keep_events,rate_policy=policy)
    result['recovery_us']=recovery_us
    return result
