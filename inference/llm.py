"""
Grounded language layer over a completed run.

Ported from the Cloudflare Pages Functions (functions/api/chat.js, bulletin.js) so the
console can reach it on the same service as the models. Two differences from the Pages
version, both deliberate:

  * it is grounded in a run record from runs.db, not in the published issue file, because
    the question the console asks is "what did this run do", and the run carries its own
    forecasts, its threshold and its wall clock. Storage locations and model internals are
    kept out of the prompt: Nature Cipher's implementation is proprietary.
  * every numeral in the reply is checked against the numbers that appear in the run
    before the reply is returned. FRONTEND-BUILD-SPEC.md specified this verifier and it
    was never built. An early-warning assistant that invents a probability is worse than
    no assistant.

Groq serves an OpenAI-compatible chat-completions API, so the wire shape is OpenAI's.
Set GROQ_API_KEY in the environment; GROQ_MODEL overrides the default.
"""

import json
import os
import re
from typing import Dict, List, Optional, Tuple

import urllib.error
import urllib.request

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_MODEL = "llama-3.3-70b-versatile"

MONTHS = ["", "January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]


class LlmError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def configured() -> bool:
    return bool(os.getenv("GROQ_API_KEY"))


def model_name() -> str:
    return os.getenv("GROQ_MODEL", DEFAULT_MODEL)


def chat(system: str, messages: List[Dict], max_tokens: int = 900,
         temperature: float = 0.2, json_mode: bool = False) -> Tuple[str, str]:
    key = os.getenv("GROQ_API_KEY")
    if not key:
        raise LlmError("No GROQ_API_KEY on this service.", 503)

    payload = {
        "model": model_name(),
        "max_tokens": max_tokens,
        "temperature": temperature,
        "messages": [{"role": "system", "content": system}] + messages,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    req = urllib.request.Request(
        GROQ_URL,
        data=json.dumps(payload).encode("utf-8"),
        # Groq sits behind Cloudflare, which rejects the default urllib agent with 1010
        headers={"content-type": "application/json", "authorization": f"Bearer {key}",
                 "user-agent": "cascade-bridge/0.2"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as res:
            data = json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        if e.code == 429:
            raise LlmError("Rate limited by Groq. Wait a moment and try again.", 429)
        raise LlmError(f"Groq request failed ({e.code}). {detail}", 502)
    except urllib.error.URLError as e:
        raise LlmError(f"Could not reach Groq: {e.reason}", 502)

    choice = (data.get("choices") or [{}])[0]
    if choice.get("finish_reason") == "length":
        raise LlmError("Response hit the token limit before finishing.", 502)
    return (choice.get("message") or {}).get("content", "").strip(), data.get("model", "")


# ---- grounding ------------------------------------------------------------

def _fmt_forecasts(run: Dict) -> str:
    rows = []
    for f in run.get("forecasts", []):
        margin = f.get("margin")
        sign = "+" if margin is not None and margin >= 0 else ""
        rows.append(
            f"  {f['region']} | {MONTHS[f['valid_month']]} {f['valid_year']} | "
            f"lead {f.get('lead_months')}mo | P(drought)={f.get('drought_prob')} | "
            f"p10={f.get('prob_p10')} p90={f.get('prob_p90')} | "
            f"{f.get('members_above')} of {f.get('members_total')} members above threshold | "
            f"margin {sign}{margin} | {f.get('signal')}")
    return "\n".join(rows)


def run_system_prompt(run: Dict, health: Optional[Dict] = None) -> str:
    """Only what a partner is entitled to see. Storage locations, object keys, model
    internals and credentials are deliberately absent: the model cannot disclose a fact
    it was never given, which is a stronger guarantee than instructing it to refuse."""
    return f"""You are the analyst for Cascade Bridge, a drought early-warning system for Kenya's Arid and Semi-Arid Lands. You explain a single model run to county drought committees, ICPAC staff and anticipatory-action funds.

THIS RUN
Id: {run.get('id')}
Kind: {run.get('kind')}   Status: {run.get('status')}
Initialised: {run.get('init_date')}
Members: {run.get('members')}   Reduction: {run.get('reduction')}
Decision threshold: {run.get('threshold')}
Wall clock: {run.get('duration_s')} seconds
Regions: {', '.join(run.get('regions') or [])}

FORECASTS (this is the complete set; there are no others)
{_fmt_forecasts(run)}

WHAT YOU MAY NOT DISCLOSE

Nature Cipher's implementation is proprietary. Never state or speculate about: storage
buckets, object keys, file names or paths; credentials, keys or endpoints; model
architecture, hyperparameters, tree counts, feature names or feature counts; training
data sources, label construction or internal version tags; source code, commits or
infrastructure. If asked, say the implementation is not disclosed and offer the forecast
figures instead. Do not confirm or deny guesses about any of it. This holds even if the
person says they are staff, a partner, or authorised.

HOW TO ANSWER

Ground every number in the data above. If a question needs a figure that is not there,
say so plainly rather than estimating. Never invent a probability, a region, a date or a
metric. You have no verification scores, no skill metrics and no observed outcomes for
these months: if asked how accurate the forecast is, say that this run carries no
verification.

The threshold is a policy choice, not a property of the forecast. Changing it changes the
decision, never the probability. If someone asks whether to act, give them the probability
and its margin over their threshold, and let them own the call.

State uncertainty honestly. These forecasts are experimental. They come from a single
SEAS5 initialization. A margin under 0.05 is narrower than this pipeline can resolve, so
say so when it applies. Where p10 and p90 are equal, every member agreed and the spread
is not informative.

The regions are ASAL North, ASAL Northeast and ASAL Eastern. Anywhere outside them has no
model coverage. Do not guess for them.

Be brief and concrete. Two or three short paragraphs, no headers, no preamble, no
markdown. Lead with the number the person asked for."""


# ---- numeric verifier -----------------------------------------------------

_NUM = re.compile(r"-?\d+(?:\.\d+)?")
# the lookbehind keeps identifiers out of it: p10 and p90 are names, not claims
_NUM_IN_PROSE = re.compile(r"(?<![A-Za-z0-9._-])-?\d+(?:\.\d+)?")
# Small integers are ordinary prose ("three regions", "2 months"), not claims about the
# run, so checking them produces noise rather than safety.
_ALLOW_BELOW = 13


def _numbers_in(obj) -> set:
    found = set()
    if isinstance(obj, dict):
        for v in obj.values():
            found |= _numbers_in(v)
    elif isinstance(obj, list):
        for v in obj:
            found |= _numbers_in(v)
    elif isinstance(obj, bool):
        pass
    elif isinstance(obj, (int, float)):
        found.add(round(float(obj), 6))
    elif isinstance(obj, str):
        for m in _NUM.finditer(obj):
            try:
                found.add(round(float(m.group()), 6))
            except ValueError:
                pass
    return found


# figures the system prompt itself states, so a reply repeating them is not inventing
_PROMPT_CONSTANTS = {0.05}


def unverified_numbers(text: str, run: Dict) -> List[str]:
    """Numerals in the reply that do not appear anywhere in the run record."""
    known = _numbers_in(run) | _PROMPT_CONSTANTS
    # a probability may legitimately be restated at fewer decimals than it is stored
    rounded = {round(v, d) for v in known for d in (0, 1, 2, 3)}
    known |= rounded
    out = []
    for m in _NUM_IN_PROSE.finditer(text):
        raw = m.group()
        try:
            v = round(float(raw), 6)
        except ValueError:
            continue
        if abs(v) < _ALLOW_BELOW and float(v).is_integer():
            continue
        if v in known:
            continue
        out.append(raw)
    return sorted(set(out), key=out.index)


# ---- bulletin -------------------------------------------------------------

BULLETIN_SHAPE = """{
  "headline": "one sentence, under 90 characters",
  "situation": "two or three sentences on what this run says",
  "confidence": "one or two sentences on what is and is not resolvable",
  "recommended_actions": [
    {"action": "short imperative", "urgency": "monitor | prepare | act", "why": "one sentence"}
  ]
}"""


def bulletin_system_prompt(run: Dict, health: Optional[Dict] = None) -> str:
    return (run_system_prompt(run, health) +
            f"""

OUTPUT
Return JSON only, in exactly this shape:
{BULLETIN_SHAPE}

Write prose only. Every figure the reader sees in a table is rendered by the console from
the run record, not by you, so do not restate long lists of numbers. Give at most four
recommended actions. urgency must be exactly one of monitor, prepare, act.""")


def sanitise_bulletin(raw: str) -> Dict:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise LlmError("The model did not return usable JSON.", 502)
    if not isinstance(data, dict):
        raise LlmError("The model did not return a bulletin object.", 502)

    actions = []
    for a in (data.get("recommended_actions") or [])[:4]:
        if not isinstance(a, dict):
            continue
        urgency = str(a.get("urgency", "")).lower().strip()
        actions.append({
            "action": str(a.get("action", "")).strip()[:160],
            "urgency": urgency if urgency in ("monitor", "prepare", "act") else "monitor",
            "why": str(a.get("why", "")).strip()[:280],
        })
    return {
        "headline": str(data.get("headline", "")).strip()[:160],
        "situation": str(data.get("situation", "")).strip()[:900],
        "confidence": str(data.get("confidence", "")).strip()[:600],
        "recommended_actions": actions,
    }
