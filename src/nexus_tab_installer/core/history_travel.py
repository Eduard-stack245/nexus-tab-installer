"""Sequential history travel to a chosen operation, with explicit confirmation.

The plan captures the exact stack and event sequence. It never jumps across
actions, retries failed commands, or claims that informational events were undone.
"""
from dataclasses import dataclass

def signature(history):
    with history.lock:
        return (tuple(a.sequence for a in history.past),
                tuple(a.sequence for a in history.future), history._sequence)

@dataclass(frozen=True)
class TravelPlan:
    redo: bool
    actions: tuple
    origin: tuple
    events: int

def plan_travel(history, sequence):
    with history.lock:
        if history.pending_move is not None or history.replaying:
            raise ValueError('History is busy')
        for redo,stack in ((False,history.past),(True,history.future)):
            steps=[]
            for action in reversed(stack):
                steps.append(action)
                if action.sequence==sequence:
                    low,high=sorted((steps[0].sequence,sequence))
                    events=sum(r.state in ('event','failed','committed') and low<=r.sequence<=high for r in history.rows())
                    return TravelPlan(redo,tuple(steps),signature(history),events)
        raise ValueError('Operation is not reversible')

class HistoryTravel:
    def __init__(self,history):
        self.history=history
        self.plan=None
        self.expected=None
        self.completed=0
        self.state='idle'
        self.stop_requested=False
        self._after=None

    @property
    def active(self):
        return self.state in ('ready','waiting')

    def start(self,plan):
        with self.history.lock:
            if self.active or self.history.pending_move is not None or signature(self.history)!=plan.origin:
                raise ValueError('History changed')
            # Recompute to prevent forged, stale or inconsistent plans.
            current=plan_travel(self.history,plan.actions[-1].sequence)
            if current!=plan:
                raise ValueError('History changed')
            self.plan=plan
            self.expected=plan.origin
            self.completed=0
            self.stop_requested=False
            self.state='ready'

    def stop(self):
        if self.state=='waiting':
            self.stop_requested=True
        elif self.state=='ready':
            self.state='stopped'

    def fail(self):
        if self.active:
            self.state='failed'

    def _confirmed(self):
        self.completed+=1
        if signature(self.history)!=self._after:
            self.state='stopped'
        elif self.completed==len(self.plan.actions):
            self.state='done'
        elif self.stop_requested:
            self.state='stopped'
        else:
            self.expected=self._after
            self.state='ready'

    def step(self):
        """One step only, with pending asynchronous requests resolved separately."""
        h=self.history
        with h.lock:
            if self.state!='ready':
                return self.state
            if signature(h)!=self.expected or h.pending_move is not None or h.replaying:
                self.state='stopped'
                return self.state
            past,future,seq=self.expected
            action=self.plan.actions[self.completed]
            redo=self.plan.redo
            source=future if redo else past
            if not source or source[-1]!=action.sequence:
                self.state='stopped'
                return self.state
            self._after=(past+(action.sequence,),future[:-1],seq) if redo else (past[:-1],future+(action.sequence,),seq)
            try:
                moved=h.move(redo)
            except Exception:
                self.state='failed'
                raise
            if moved:
                self._confirmed()
            elif h.pending_move is not None and h.pending_move[0]==redo and h.pending_move[1] is action:
                self.state='waiting'
            else:
                self.state='failed'
            return self.state

    def settle(self,success):
        """Call only after SessionHistory.finish_move for the matching request."""
        with self.history.lock:
            if self.state!='waiting':
                return
            if success and self.history.pending_move is None:
                self._confirmed()
            else:
                self.state='failed'
