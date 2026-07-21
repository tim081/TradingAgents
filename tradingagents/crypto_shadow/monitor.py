from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse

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
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="Crypto Shadow Control Plane", version="1.0.0", lifespan=lifespan)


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


@app.get("/", response_class=HTMLResponse)
def dashboard():
    return HTMLResponse(_DASHBOARD)


_DASHBOARD = r"""<!doctype html>
<html lang="zh-Hant">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>Crypto Shadow Control Plane</title>
  <style>
    :root { color-scheme: dark; --bg:#07111d; --panel:#0d1b2a; --line:#24364a; --text:#edf5ff; --muted:#91a5bc; --good:#31d0aa; --warn:#f0b35a; --bad:#ff6b7a; --blue:#6aa9ff; }
    * { box-sizing:border-box; } body { margin:0; font:14px/1.45 Inter,Segoe UI,sans-serif; background:radial-gradient(circle at 10% 0,#112a43 0,var(--bg) 42%); color:var(--text); }
    main { max-width:1300px; margin:auto; padding:28px; } h1 { margin:0; font-size:28px; letter-spacing:-.02em; } h2 { font-size:16px; margin:0 0 14px; } .subtitle { color:var(--muted); margin:4px 0 24px; }
    .banner { border:1px solid var(--warn); color:#ffe2b8; background:#30200f; border-radius:10px; padding:10px 14px; margin-bottom:18px; }
    .grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(210px,1fr)); gap:12px; margin-bottom:16px; }
    .card,.panel { background:rgba(13,27,42,.94); border:1px solid var(--line); border-radius:12px; padding:16px; box-shadow:0 10px 30px #0004; }
    .label { color:var(--muted); font-size:12px; text-transform:uppercase; letter-spacing:.08em; } .value { font-size:23px; font-weight:700; margin-top:5px; } .detail { color:var(--muted); margin-top:4px; min-height:20px; }
    .ok { color:var(--good); } .warn { color:var(--warn); } .bad { color:var(--bad); } .blue { color:var(--blue); }
    .twocol { display:grid; grid-template-columns:1.2fr .8fr; gap:12px; margin-bottom:16px; } @media(max-width:850px){.twocol{grid-template-columns:1fr}}
    svg { width:100%; height:180px; border-radius:8px; background:#081521; } table { width:100%; border-collapse:collapse; font-size:13px; } th,td { text-align:left; padding:9px 8px; border-bottom:1px solid var(--line); vertical-align:top; } th { color:var(--muted); }
    code { color:#bcd8ff; } a { color:#8fc1ff; } .pill { display:inline-block; border:1px solid currentColor; border-radius:99px; padding:2px 8px; font-size:12px; }
  </style>
</head>
<body><main>
  <h1>Crypto Shadow Control Plane</h1>
  <div class="subtitle">FreqAI × Gemini × Glassnode × Codex research governance</div>
  <div class="banner">SHADOW ONLY · execution_authorized=false · V8_DYNAMIC_EXECUTION_POLICY 不會由此服務改動</div>
  <section class="grid">
    <div class="card"><div class="label">Policy</div><div id="policy" class="value">載入中</div><div id="policyDetail" class="detail"></div></div>
    <div class="card"><div class="label">FreqAI</div><div id="freqai" class="value">載入中</div><div id="freqaiDetail" class="detail"></div></div>
    <div class="card"><div class="label">Gemini</div><div id="gemini" class="value">載入中</div><div id="geminiDetail" class="detail"></div></div>
    <div class="card"><div class="label">Glassnode</div><div id="glassnode" class="value">載入中</div><div id="glassnodeDetail" class="detail"></div></div>
    <div class="card"><div class="label">Promotion Gate</div><div id="gate" class="value">載入中</div><div id="gateDetail" class="detail"></div></div>
    <div class="card"><div class="label">Data freshness</div><div id="freshness" class="value">載入中</div><div id="freshnessDetail" class="detail"></div></div>
  </section>
  <section class="twocol">
    <div class="panel"><h2>Threshold multiplier history</h2><svg id="chart" viewBox="0 0 800 180" preserveAspectRatio="none"></svg></div>
    <div class="panel"><h2>Current policy envelope</h2><table><tbody id="envelope"></tbody></table></div>
  </section>
  <section class="panel"><h2>Agent / Gate events</h2><table><thead><tr><th>As of</th><th>Symbol</th><th>Decision</th><th>Reasons</th><th>Win-rate prior</th></tr></thead><tbody id="events"></tbody></table></section>
  <p class="subtitle">來源：本機 Binance collector、FreqAI shadow signal、Glassnode 固定研究與可選 API。<br><a href="https://research.glassnode.com/btc-market-pulse-week-30-2026/" target="_blank">Glassnode BTC Market Pulse Week 30</a></p>
</main>
<script>
const cls=(el,c)=>{el.className='value '+c}; const val=(x,d='—')=>x===undefined||x===null?d:x;
async function load(){
  const [s,p,h,g]=await Promise.all(['/api/status','/api/policy','/api/history','/api/gate'].map(u=>fetch(u).then(r=>r.json())));
  const snap=(s.snapshots||[])[0]||{}, fq=snap.freqai||{}, m=snap.market||{}, gm=p.gemini||{}, svc=s.services||{};
  policy.textContent=p.allow_entry?'SHADOW ALLOW':'BLOCKED'; cls(policy,p.allow_entry?'ok':'bad'); policyDetail.textContent=(p.deny_reasons||[]).join(', ')||'no deny reason';
  freqai.textContent=fq.do_predict===1?'READY':'UNAVAILABLE'; cls(freqai,fq.do_predict===1?'ok':'bad'); freqaiDetail.textContent=`direction ${val(fq.direction)} · z ${val(fq.prediction_z)}`;
  gemini.textContent=svc.gemini_key_present?(gm.veto?'VETO':'READY'):'KEY MISSING'; cls(gemini,svc.gemini_key_present&&!gm.veto?'ok':'bad'); geminiDetail.textContent=val(gm.provider_status);
  glassnode.textContent=svc.glassnode_key_present?'API READY':'FIXED RESEARCH'; cls(glassnode,svc.fixed_glassnode_research_enabled?'blue':'bad'); glassnodeDetail.textContent=`${(snap.research||[]).length} research · ${(snap.glassnode_metrics||[]).length} API metrics`;
  gate.textContent=g.passed?'PASSED':'NOT READY'; cls(gate,g.passed?'ok':'warn'); gateDetail.textContent=(g.failures||[]).slice(0,3).join(', ');
  const age=val(m.age_seconds,null); freshness.textContent=age===null?'NO L2':`${Math.round(age)}s`; cls(freshness,age!==null&&age<=120?'ok':'bad'); freshnessDetail.textContent=`funding stale ${val(m.funding_stale,true)} · L2 stale ${val(m.orderbook_stale,true)}`;
  envelope.innerHTML=''; const rows=[['Shadow only',p.shadow_only],['Execution authorized',p.execution_authorized],['Threshold ×',p.threshold_multiplier],['Stake ×',p.stake_multiplier],['Leverage cap',p.leverage_cap],['Expires',p.expires_at_utc]]; rows.forEach(([a,b])=>{const tr=document.createElement('tr');tr.innerHTML=`<th>${a}</th><td><code>${val(b)}</code></td>`;envelope.appendChild(tr)});
  events.innerHTML=''; [...h].reverse().slice(0,20).forEach(x=>{const tr=document.createElement('tr'); const decision=x.allow_entry?'ALLOW':'BLOCK'; tr.innerHTML=`<td>${val(x.asof_utc)}</td><td>${val(x.symbol)}</td><td><span class="pill ${x.allow_entry?'ok':'bad'}">${decision}</span></td><td>${(x.deny_reasons||[]).join(', ')}</td><td>${val(x.estimated_win_rate_pct)}% (${val(x.win_rate_status)})</td>`;events.appendChild(tr)});
  const values=h.slice(-60).map(x=>Number(x.threshold_multiplier||1)); const svg=document.getElementById('chart'); svg.innerHTML=''; if(values.length){const pts=values.map((v,i)=>`${i*(800/Math.max(1,values.length-1))},${170-(v-1)*320}`).join(' '); svg.innerHTML=`<line x1="0" y1="170" x2="800" y2="170" stroke="#24364a"/><line x1="0" y1="10" x2="800" y2="10" stroke="#24364a"/><polyline points="${pts}" fill="none" stroke="#6aa9ff" stroke-width="3" vector-effect="non-scaling-stroke"/>`;}
}
load(); setInterval(load,5000);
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
