import json, sys
from pathlib import Path
from datetime import datetime, timezone
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'python'))

REPORTS_DIR = ROOT / 'reports' / 'phase14_3'
REPORTS_DIR.mkdir(parents=True, exist_ok=True)

STRATEGY_IDS = ('of_momentum_continuation', 'of_cvd_price_divergence', 'of_absorption_reversal',
    'of_liquidity_sweep_reclaim', 'of_vwap_mean_reversion', 'of_volume_profile_auction',
    'of_obi_continuation', 'of_oi_price_interaction', 'of_funding_basis_dislocation',
    'of_mtf_trend_continuation', 'of_volatility_breakout', 'of_cross_venue_divergence')

def _load_klines(symbol, interval='1h'):
    from pathlib import Path
    d = Path(__file__).resolve().parents[1] / 'data' / 'historical' / 'klines' / symbol / interval
    if not d.exists(): return []
    import pyarrow.parquet as pq
    bars = []
    for p in sorted(d.glob('*.parquet')):
        t = pq.read_table(str(p))
        dd = t.to_pydict()
        for i in range(len(dd['open_time'])):
            bars.append({'open_time':int(dd['open_time'][i]), 'open':float(dd['open'][i]), 'high':float(dd['high'][i]), 'low':float(dd['low'][i]), 'close':float(dd['close'][i]), 'close_time':int(dd['close_time'][i])})
    bars.sort(key=lambda b: b['open_time'])
    return bars


def _load_funding(symbol):
    from pathlib import Path
    p = Path(__file__).resolve().parents[1] / 'data' / 'historical' / 'funding' / (symbol + '_funding.parquet')
    if not p.exists(): return []
    import pyarrow.parquet as pq
    dd = pq.read_table(str(p)).to_pydict()
    return [{'funding_ts':int(dd['funding_ts'][i]), 'funding_rate':float(dd['funding_rate'][i])} for i in range(len(dd['funding_ts']))]

def _load_mcp_events(path):
    if path is None: return []
    from pathlib import Path
    fp = Path(path)
    if not fp.exists(): return []
    try:
        with open(fp) as f: data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception: return []

def _build_pit_dataset(symbol, candles, mcp_events, funding):
    from yq.research.dataset_engine import normalize_mcp_event, fuse_pit_snapshot, build_orderflow_pit_dataset, check_dataset_integrity
    norm_events = []
    for ev in mcp_events:
        try: norm_events.append(normalize_mcp_event(ev))
        except Exception: pass
    if not norm_events:
        return {'symbol':symbol, 'pit':{'symbol':symbol, 'as_of_ts_ms':0, 'candles_asof':[], 'candidates':[], 'data_mode':'HISTORICAL', 'regime':'UNKNOWN', 'quality':{'latest_event_age_ms':None, 'coverage_pct':0.0}}, 'of_pit':{'dataset_id':'orderflow_pit:'+symbol, 'kind':'orderflow_pit', 'symbol':symbol, 'venue':'ORDERFLOW_MCP', 'market_type':'PERP_USDT', 'source':'phase14_2_mcp_events', 'snapshots':[], 'candidate_signals':[], 'event_count':0}, 'integrity':{'status':'UNAVAILABLE', 'issues':['no_mcp_events'], 'coverage_pct':0.0}, 'candle_count':len(candles), 'mcp_event_count':0, 'funding_row_count':len(funding)}
    cutoff_ms = int(candles[-1]['close_time']) * 1000 if candles else 0
    pit = fuse_pit_snapshot(symbol, norm_events, cutoff_ms, candles=candles, strategy_config=None, quality_config=None)
    of_pit = build_orderflow_pit_dataset(symbol, norm_events, candles=candles, strategy_config=None, quality_config=None)
    integrity = check_dataset_integrity(of_pit, expected_interval_ms=60000, reference_now_ms=pit.get('as_of_ts_ms',0), max_age_ms=24*3600000)
    return {'symbol':symbol, 'pit':pit, 'of_pit':of_pit, 'integrity':integrity, 'candle_count':len(candles), 'mcp_event_count':len(norm_events), 'funding_row_count':len(funding)}
