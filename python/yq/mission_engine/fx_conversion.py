from __future__ import annotations
import time
from dataclasses import dataclass, field
from typing import Any, Optional

FX_UNAVAILABLE = 'FX_RATE_UNAVAILABLE'
STALE_THRESHOLD_SEC = 3600

@dataclass
class FXRate:
    rate: float
    source: str
    retrieval_ts_ms: int
    effective_ts_ms: int | None
    provenance: str = 'user_provided'
    is_stale: bool = False
    def to_dict(self) -> dict[str, Any]:
        return {'rate':self.rate,'source':self.source,'retrieval_ts_ms':self.retrieval_ts_ms,'effective_ts_ms':self.effective_ts_ms,'provenance':self.provenance,'is_stale':self.is_stale}

class FXConverter:
    def __init__(self, rate: FXRate | None = None) -> None:
        self._rate: FXRate | None = rate
    def set_rate(self, rate, source='manual', effective_ts_ms=None, provenance='user_provided') -> FXRate:
        now = int(time.time() * 1000)
        self._rate = FXRate(rate=rate, source=source, retrieval_ts_ms=now, effective_ts_ms=effective_ts_ms, provenance=provenance, is_stale=False)
        return self._rate
    def get_rate(self) -> FXRate | None:
        if self._rate is None: return None
        now = int(time.time() * 1000)
        age_sec = (now - self._rate.retrieval_ts_ms) / 1000.0
        self._rate.is_stale = age_sec > STALE_THRESHOLD_SEC
        return self._rate
    def convert_inr_to_usd(self, amount_inr: float) -> dict[str, Any]:
        rate = self.get_rate()
        if rate is None:
            return {'status':FX_UNAVAILABLE,'amount_inr':amount_inr,'amount_usd':None,'rate':None,'source':None,'retrieval_ts_ms':None,'effective_ts_ms':None,'is_stale':True,'message':'FX rate unavailable. Cannot convert INR to USD.'}
        if rate.is_stale:
            return {'status':FX_UNAVAILABLE,'amount_inr':amount_inr,'amount_usd':None,'rate':rate.rate,'source':rate.source,'retrieval_ts_ms':rate.retrieval_ts_ms,'effective_ts_ms':rate.effective_ts_ms,'is_stale':True,'message':'FX rate is stale. Refresh required.'}
        if rate.rate <= 0:
            return {'status':FX_UNAVAILABLE,'amount_inr':amount_inr,'amount_usd':None,'rate':rate.rate,'source':rate.source,'retrieval_ts_ms':rate.retrieval_ts_ms,'effective_ts_ms':rate.effective_ts_ms,'is_stale':rate.is_stale,'message':'Invalid FX rate. Cannot convert.'}
        amount_usd = amount_inr / rate.rate
        return {'status':'OK','amount_inr':amount_inr,'amount_usd':amount_usd,'rate':rate.rate,'source':rate.source,'retrieval_ts_ms':rate.retrieval_ts_ms,'effective_ts_ms':rate.effective_ts_ms,'is_stale':rate.is_stale,'message':'Conversion successful.'}
    def to_dict(self) -> dict[str, Any]:
        rate = self.get_rate()
        return {'rate':rate.to_dict() if rate else None,'stale_threshold_sec':STALE_THRESHOLD_SEC}
    @staticmethod
    def now_ms() -> int:
        return int(time.time() * 1000)
