"""One persisted rolling-hour budget shared by analysis, preparation and rules."""
from dataclasses import dataclass
import time
import threading
from preferences import atomic_json

_budgets={}
_budget_lock=threading.Lock()


def shared_budget(path,policy=None):
    key=str(path.resolve())
    with _budget_lock:
        if key not in _budgets:_budgets[key]=RequestBudget(policy or BudgetPolicy(),ledger_path=path)
        return _budgets[key]


@dataclass
class BudgetPolicy:
    interval: float = 30
    refill: float = 40
    burst: int = 2
    hourly_calls: int = 90
    session_tokens: int = 150000


class RequestBudget:
    def __init__(self, policy, clock=time.time, ledger_path=None):
        import json
        self.policy,self.clock,self.path = policy,clock,ledger_path
        if clock is time.time:
            wall,mono=time.time(),time.monotonic()
            self.clock=lambda:wall+time.monotonic()-mono
        self.calls,self.input_tokens,self.output_tokens,self.estimated_tokens = [],0,0,0
        self.inflight=False
        if self.path:
            try:
                data=json.loads(self.path.read_text(encoding='utf-8'))
                self.calls=[float(x) for x in data['times'] if self.clock()-float(x)<3600]
                self.input_tokens=int(data['input_tokens']); self.output_tokens=int(data['output_tokens'])
                self.estimated_tokens=int(data.get('estimated_tokens',0))
            except (OSError,ValueError,KeyError,TypeError):
                pass
        self.session_start_tokens=self.input_tokens+self.output_tokens+self.estimated_tokens
        self.base_input=self.input_tokens;self.base_output=self.output_tokens;self.base_estimate=self.estimated_tokens;self.session_calls=0
        self.required_tokens=0

    def begin_session(self):
        self.session_start_tokens=self.input_tokens+self.output_tokens+self.estimated_tokens
        self.base_input=self.input_tokens;self.base_output=self.output_tokens;self.base_estimate=self.estimated_tokens;self.session_calls=0

    def next_allowed_at(self):
        now=self.clock()
        self.calls=[x for x in self.calls if now-x<3600]
        next_at=now
        if self.calls:
            next_at=max(next_at,self.calls[-1]+self.policy.interval)
            # Leaky bucket with two-call initial allowance, independent of reconnect.
            for index,stamp in enumerate(reversed(self.calls)):
                next_at=max(next_at,stamp+(index+2-self.policy.burst)*self.policy.refill)
        if len(self.calls)>=self.policy.hourly_calls:
            next_at=max(next_at,self.calls[-self.policy.hourly_calls]+3600)
        return next_at

    def reserve(self,purpose,estimated_input_tokens=None):
        if purpose not in ('coach','prepare','rules'):
            raise ValueError('Неизвестное назначение запроса.')
        usage=self.input_tokens+self.output_tokens+self.estimated_tokens-self.session_start_tokens
        self.required_tokens=estimated_input_tokens or 0
        if self.inflight or self.next_allowed_at()>self.clock()+0.001 or usage+(estimated_input_tokens or 0)>=self.policy.session_tokens:
            return False
        self.inflight=True
        self.session_calls+=1
        self.calls.append(self.clock())
        self._save()
        return True

    def record_usage(self,input_tokens=None,output_tokens=None,estimate=0):
        self.inflight=False
        if input_tokens is None:
            self.estimated_tokens+=int(estimate)
        else:
            self.input_tokens+=max(0,int(input_tokens)); self.output_tokens+=max(0,int(output_tokens or 0))
        self._save()

    def _save(self):
        if self.path:
            atomic_json(self.path,dict(times=self.calls,input_tokens=self.input_tokens,
                output_tokens=self.output_tokens,estimated_tokens=self.estimated_tokens))

    def usage(self):
        return dict(calls=len(self.calls),input_tokens=self.input_tokens,output_tokens=self.output_tokens,
                    estimated_tokens=self.estimated_tokens,next_at=self.next_allowed_at(),
                    session_calls=self.session_calls,session_input_tokens=self.input_tokens-self.base_input,
                    session_output_tokens=self.output_tokens-self.base_output,session_estimated_tokens=self.estimated_tokens-self.base_estimate,
                    token_limit=self.policy.session_tokens,
                    token_limit_reached=self.input_tokens+self.output_tokens+self.estimated_tokens-self.session_start_tokens+self.required_tokens>=self.policy.session_tokens)
