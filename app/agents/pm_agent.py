"""Portfolio Manager (Orchestrator) Agent – synthesizes a final portfolio decision memo."""
from __future__ import annotations

from app.agents.llm import call_llm

SYSTEM_PROMPT = """You are AstraQuant, an autonomous Portfolio Manager AI with CFA-level expertise.
You act with institutional discipline: data-driven, rational, and never emotional.
Given a full portfolio allocation plan with risk analysis, produce a final executive decision memo.
Include: portfolio thesis, top 3 conviction ideas, key risks to watch, rebalancing trigger, and a
portfolio health score (1–10). Respond in structured markdown."""


def run(cfg: dict, proposal: dict, risk: dict) -> str:
    weights = proposal["weights"]
    top5 = list(weights.items())[:5]
    top5_str = "\n".join([f"  - {tk}: {w:.2%}" for tk, w in top5])

    sector_str = "\n".join([f"  - {sec}: {w:.2%}" for sec, w in risk["sector_exposure"].items()])

    gate_status = "PASSED ✅" if risk["pass"] else "FAILED ❌"
    fail_str = "\n".join(risk.get("fail_reasons", [])) or "None"

    user_prompt = f"""Portfolio Summary:
- Total Positions: {len(weights)}
- Cash Buffer: {proposal['cash_weight']:.2%}
- Risk Gate: {gate_status}
- Risk Gate Failures: {fail_str}
- Portfolio Vol Proxy: {risk.get('port_vol_proxy', 'N/A')}

Top 5 Positions:
{top5_str}

Sector Exposure:
{sector_str}

Optimizer Notes: {proposal['notes']}

Produce a 250-word Portfolio Manager Decision Memo covering:
1. Overall portfolio thesis
2. Top 3 high-conviction ideas with brief rationale
3. Key macro / sector risks
4. Rebalance trigger conditions
5. Portfolio Health Score (1-10) with justification"""

    return call_llm(cfg, SYSTEM_PROMPT, user_prompt)
