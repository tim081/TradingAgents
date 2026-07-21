from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from .data_sources import StaticResearchCatalog
from .service import ShadowService

service = ShadowService()
started_at = datetime.now(timezone.utc)


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def tail_jsonl(path: Path, limit: int = 120) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for raw in path.read_text(encoding="utf-8").splitlines()[-limit:]:
        try:
            rows.append(json.loads(raw))
        except json.JSONDecodeError:
            continue
    return rows


@asynccontextmanager
async def lifespan(app: FastAPI):
    await asyncio.to_thread(service.run_cycle)
    task = asyncio.create_task(service.run_forever())
    try:
        yield
    finally:
        service.stop()
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="Crypto Shadow Control Plane", version="1.1.0", lifespan=lifespan)


@app.get("/health")
def health():
    return {
        "status": "ok" if service.running else "starting",
        "shadow_only": True,
        "execution_authorized": False,
        "started_at_utc": started_at.isoformat().replace("+00:00", "Z"),
        "last_error": service.last_error,
    }


@app.get("/api/status")
def status():
    return read_json(service.output_dir / "status.json", {"status": "initializing"})


@app.get("/api/policy")
def policy():
    return read_json(
        service.output_dir / "policy_candidate.json",
        {"allow_entry": False, "deny_reasons": ["policy_not_generated"]},
    )


@app.get("/api/history")
def history():
    return tail_jsonl(service.output_dir / "policy_history.jsonl")


@app.get("/api/research")
def research():
    items = StaticResearchCatalog().available(datetime.now(timezone.utc), "BTC")
    return [item.model_dump(mode="json") for item in items]


@app.get("/api/gate")
def gate():
    return read_json(
        service.output_dir / "gate_report.json",
        {"passed": False, "promotion_allowed": False, "failures": ["not_evaluated"]},
    )


@app.get("/api/evidence")
def evidence():
    return read_json(service.output_dir / "gate_evidence_detail.json", {})


@app.get("/api/faults")
def faults():
    return read_json(service.output_dir / "fault_report.json", {})


@app.get("/api/shadow")
def shadow():
    return read_json(service.output_dir / "shadow_coverage.json", {})


@app.get("/", response_class=HTMLResponse)
def dashboard():
    return HTMLResponse(_DASHBOARD)


_DASHBOARD = r"""<!doctype html>
<html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>量化 Shadow 控制台</title>
<style>
:root{color-scheme:dark;--bg:#07111d;--panel:#0d1b2a;--line:#24364a;--text:#edf5ff;--muted:#91a5bc;--ok:#31d0aa;--warn:#f0b35a;--bad:#ff6b7a;--blue:#6aa9ff}*{box-sizing:border-box}body{margin:0;font:14px/1.45 Inter,Segoe UI,sans-serif;background:radial-gradient(circle at 10% 0,#112a43 0,var(--bg) 42%);color:var(--text)}main{max-width:1400px;margin:auto;padding:28px}h1{margin:0;font-size:28px}h2{font-size:16px;margin:0 0 14px}.sub{color:var(--muted);margin:5px 0 22px}.banner{border:1px solid var(--warn);background:#30200f;color:#ffe2b8;border-radius:10px;padding:11px 14px;margin-bottom:16px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin-bottom:16px}.card,.panel{background:#0d1b2af2;border:1px solid var(--line);border-radius:12px;padding:16px}.label{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.07em}.value{font-size:22px;font-weight:700;margin-top:5px}.detail{color:var(--muted);margin-top:5px}.ok{color:var(--ok)}.warn{color:var(--warn)}.bad{color:var(--bad)}.blue{color:var(--blue)}.cols{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-bottom:16px}@media(max-width:900px){.cols{grid-template-columns:1fr}}table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:8px;border-bottom:1px solid var(--line);vertical-align:top}th{color:var(--muted)}code{color:#bcd8ff}.bar{height:9px;background:#17283a;border-radius:9px;overflow:hidden;margin-top:9px}.bar>i{display:block;height:100%;background:var(--blue)}a{color:#8fc1ff}
</style></head><body><main>
<h1>量化 Shadow 控制台</h1><div class="sub">FreqAI rolling-OOS · 組合 replay · 確定性 arbiter · 零 API 費用模式</div>
<div class="banner">SHADOW ONLY · execution_authorized=false · V8_DYNAMIC_EXECUTION_POLICY=false · 永遠不自動切換 live</div>
<section class="grid">
<div class="card"><div class="label">目前政策</div><div id="policy" class="value">載入中</div><div id="policyD" class="detail"></div></div>
<div class="card"><div class="label">Frozen OOS</div><div id="oos" class="value">載入中</div><div id="oosD" class="detail"></div></div>
<div class="card"><div class="label">PF / MDD</div><div id="quality" class="value">載入中</div><div id="qualityD" class="detail"></div></div>
<div class="card"><div class="label">三時段</div><div id="sessions" class="value">載入中</div><div id="sessionsD" class="detail"></div></div>
<div class="card"><div class="label">故障注入</div><div id="faults" class="value">載入中</div><div id="faultsD" class="detail"></div></div>
<div class="card"><div class="label">30 日 Shadow</div><div id="shadow" class="value">載入中</div><div id="shadowD" class="detail"></div><div class="bar"><i id="shadowBar"></i></div></div>
</section>
<section class="cols"><div class="panel"><h2>Promotion Gate</h2><table><tbody id="checks"></tbody></table></div><div class="panel"><h2>即時資料與代理</h2><table><tbody id="runtime"></tbody></table></div></section>
<section class="panel"><h2>最近政策</h2><table><thead><tr><th>時間</th><th>標的</th><th>決策</th><th>拒絕原因</th><th>勝率狀態</th></tr></thead><tbody id="events"></tbody></table></section>
<p class="sub">固定研究資料：<a href="https://research.glassnode.com/btc-market-pulse-week-30-2026/" target="_blank">Glassnode BTC Market Pulse Week 30, 2026</a></p>
</main><script>
const get=u=>fetch(u).then(r=>r.json()),set=(id,text,c='')=>{const e=document.getElementById(id);e.textContent=text;e.className='value '+c},fmt=n=>Number(n||0).toFixed(3),row=(a,b)=>`<tr><th>${a}</th><td><code>${b}</code></td></tr>`;
async function load(){const [s,p,h,g,e,f,sh]=await Promise.all(['/api/status','/api/policy','/api/history','/api/gate','/api/evidence','/api/faults','/api/shadow'].map(get));const ev=e.evidence||{},port=e.portfolio||{},m=port.metrics||{},ss=port.sessions||{},snap=(s.snapshots||[])[0]||{},fq=snap.freqai||{},mk=snap.market||{},svc=s.services||{};
set('policy',p.allow_entry?'SHADOW ALLOW':'BLOCKED',p.allow_entry?'ok':'bad');policyD.textContent=(p.deny_reasons||[]).join(', ')||'無拒絕原因';
set('oos',ev.frozen_rolling_oos?`${ev.trades} 筆`:'未驗證',ev.frozen_rolling_oos&&ev.trades>=200?'ok':'warn');oosD.textContent=`max_open=${ev.max_open_trades||0} · observed=${ev.observed_max_concurrent_trades||0}`;
set('quality',`PF ${fmt(ev.profit_factor)}`,ev.profit_factor>=1.5&&ev.max_drawdown_pct<=1&&ev.expectancy>0?'ok':'bad');qualityD.textContent=`MDD ${fmt(ev.max_drawdown_pct)}% · E ${fmt(ev.expectancy)} USDT/筆`;
const keys=['asia','europe','us'],sessionOK=keys.every(k=>(ev.session_profit_factors||{})[k]>=1&&(ev.session_trade_counts||{})[k]>=20);set('sessions',sessionOK?'全部通過':'未通過',sessionOK?'ok':'bad');sessionsD.textContent=keys.map(k=>`${k} ${(ev.session_trade_counts||{})[k]||0}筆 / PF ${fmt((ev.session_profit_factors||{})[k])}`).join(' · ');
set('faults',f.all_passed?'5 / 5 PASS':'未完成',f.all_passed?'ok':'bad');faultsD.textContent=Object.entries(f.tests||{}).map(([k,v])=>`${k}:${v.passed?'PASS':'FAIL'}`).join(' · ');
const pct=Math.min(100,100*(sh.qualified_minutes||0)/(sh.required_minutes||43200));set('shadow',`${sh.shadow_days||0} / 30 日`,sh.passed?'ok':'warn');shadowD.textContent=`合格 ${sh.qualified_minutes||0} / ${sh.required_minutes||43200} 分鐘 · hash chain ${sh.chain_valid?'OK':'FAIL'}`;shadowBar.style.width=pct+'%';
checks.innerHTML=Object.entries(g.checks||{}).map(([k,v])=>row(k,`<span class="${v?'ok':'bad'}">${v?'PASS':'FAIL'}</span>`)).join('');
runtime.innerHTML=row('Advisor',svc.advisor_mode||'unknown')+row('FreqAI',`${fq.source||'unavailable'} · do_predict=${fq.do_predict||0} · z=${fmt(fq.prediction_z)}`)+row('L2 age',mk.age_seconds===undefined?'missing':Math.round(mk.age_seconds)+'s')+row('Risk fresh',String((snap.risk||{}).source_fresh===true))+row('Glassnode','固定研究啟用；付費 API 關閉')+row('Execution authorized','false');
events.innerHTML=[...h].reverse().slice(0,20).map(x=>`<tr><td>${x.asof_utc||''}</td><td>${x.symbol||''}</td><td class="${x.allow_entry?'ok':'bad'}">${x.allow_entry?'ALLOW':'BLOCK'}</td><td>${(x.deny_reasons||[]).join(', ')}</td><td>${x.estimated_win_rate_pct||0}% / ${x.win_rate_status||''}</td></tr>`).join('');}
load();setInterval(load,5000);
</script></body></html>"""


def main() -> None:
    import uvicorn

    uvicorn.run(
        "tradingagents.crypto_shadow.monitor:app",
        host=os.getenv("SHADOW_MONITOR_HOST", "0.0.0.0"),
        port=int(os.getenv("SHADOW_MONITOR_PORT", "8091")),
        reload=False,
    )


if __name__ == "__main__":
    main()
