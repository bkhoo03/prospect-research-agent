"""
Prospect Research Agent -- proof of concept
--------------------------------------------
Takes a company/person name, researches it on the live web, and fills the
SUTD Prospect Research Report Word template.

Pipeline:
    name --> web search (Tavily) --> extract into fields (OpenRouter, then Gemini,
    then Groq -- all free) --> fill .docx

Free to test:
    - OpenRouter     : free tier API key, strong primary model (https://openrouter.ai/keys)
    - Google Gemini  : free tier API key, fallback  (https://aistudio.google.com/apikey)
    - Tavily search  : 1,000 free searches/month, no card (https://app.tavily.com)
    - Groq (OPTIONAL): free fallback model (https://console.groq.com) -- used only
                       if OpenRouter and Gemini are busy or out of quota.

Anti-waste design:
    - No automatic retries, so a failed model call costs exactly 1 request, not 3-4.
    - The web research is saved to disk BEFORE the model call, so if the model is
      busy you do not lose it -- just re-run later.
    - Providers are tried in order (OpenRouter -> Gemini -> Groq); a busy/quota
      error on one auto-falls through to the next, each tried exactly once.

Usage:
    python research_agent.py "Sea Limited"
    python research_agent.py "Sea Limited" --type company

Output:
    A filled Word file in the ./output folder.
"""

import os
import sys
import json
import argparse
import datetime
from pathlib import Path

# ----- third-party libraries (see requirements.txt) -----
try:
    import requests   # used for the OpenRouter REST call (OpenAI-compatible)
    from tavily import TavilyClient
    import google.generativeai as genai
    from docx import Document
    from docx.shared import RGBColor
except ImportError as e:
    print("Missing a library. Run:  pip install -r requirements.txt")
    print("Details:", e)
    sys.exit(1)

# Groq is an OPTIONAL free fallback provider. If it is not installed, the agent
# simply runs Gemini-only. Install with:  pip install groq
try:
    from groq import Groq
    HAVE_GROQ = True
except ImportError:
    HAVE_GROQ = False

# ----------------------------------------------------------------------
# CONFIG
# ----------------------------------------------------------------------
HERE = Path(__file__).resolve().parent
_TEMPLATE_NAME = "2026-10 Prospect Research Report Template.docx"
# look for the template next to this file first (self-contained deploy), then
# one level up (local layout where the template sits in the parent folder)
if (HERE / _TEMPLATE_NAME).exists():
    TEMPLATE_PATH = HERE / _TEMPLATE_NAME
else:
    TEMPLATE_PATH = HERE.parent / _TEMPLATE_NAME
OUTPUT_DIR = HERE / "output"
PROMPT_PATH = HERE / "research_prompt.txt"

# OpenRouter is the PRIMARY extractor: an OpenAI-compatible API (openrouter.ai)
# that hosts several strong FREE models (ids suffixed ":free"). The free lineup
# rotates over time and each free model is rate-limited, so the default is a
# single constant you can swap without touching any other code. To change the
# model, just edit OPENROUTER_MODEL below to another ":free" id from
# https://openrouter.ai/models?max_price=0 . Keep the ":free" suffix (no paid spend).
OPENROUTER_MODEL = "deepseek/deepseek-chat-v3.1:free"  # strong, instruction-following, JSON-capable FREE model
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

GEMINI_MODEL = "gemini-flash-latest"   # stable alias to the current free-tier flash model; use "gemini-pro-latest" for deeper work
GROQ_MODEL = "openai/gpt-oss-120b"     # free Groq model used only as a fallback
SEARCHES_PER_RUN = 5                # how many web searches to run per prospect
SEARCH_DEPTH = "basic"             # "basic" (fast) or "advanced" (deeper, slower)
MAX_RESULTS_PER_SEARCH = 4
MAX_RESEARCH_CHARS = 45000         # cap the material sent to the model (speed + cost)

# Singapore news outlets to prioritise for the news search. Global sources are
# still allowed (we run a second, unrestricted news pass) so a global prospect
# is not missed -- these are BOOSTED, not the only source.
SG_NEWS_DOMAINS = [
    "straitstimes.com", "businesstimes.com.sg", "channelnewsasia.com",
    "todayonline.com", "mothership.sg", "zaobao.com.sg", "edgesingapore.com",
]
NEWS_TIME_RANGE = "month"          # bias news results to the last ~month
NEWS_RESULTS = 5

# The exact fields the template expects. Keep these names identical everywhere.
FIELDS = [
    "legal_name", "hq_location", "country", "year_founded", "industry",
    "role_title", "size_estimate", "website",
    "business_activities", "revenue_sources", "parent_company", "background_history",
    "revenue", "net_profit", "market_cap", "funding", "listed_status",
    "financial_commentary",
    "net_worth", "ownership_stakes", "real_estate", "securities", "giving_capacity",
    "key_people", "family_foundation", "sutd_connection",
    "philanthropy", "sutd_relevance", "recent_news",
    "sources",
    "identity_check", "evidence_confidence", "research_gaps",
]

# Fields whose value is a list of lines that should render one-per-paragraph in Word.
MULTILINE_FIELDS = {"recent_news", "sources"}


# ----------------------------------------------------------------------
# STEP 1 -- WEB RESEARCH
# ----------------------------------------------------------------------
def _collect(res, chunks, tag=""):
    for r in res.get("results", []):
        content = (r.get("content", "") or "")[:1500]
        published = r.get("published_date", "") or ""
        chunks.append(
            f"SOURCE: {r.get('title','')}{(' ['+tag+']') if tag else ''}\n"
            f"URL: {r.get('url','')}\n"
            f"PUBLISHED: {published}\n"
            f"CONTENT: {content}\n"
        )


# Total number of sequential web searches web_research() runs per prospect.
# (4 general background queries + 1 Singapore news pass + 1 global news pass.)
# The UI uses this to size the progress bar's search phase.
TOTAL_SEARCHES = 6


def web_research(name: str, entity_type: str, tavily: TavilyClient,
                 progress=None) -> str:
    """Gather findings: general profile/financial/people searches, plus a
    dedicated RECENT NEWS pass that prioritises Singapore outlets (while still
    allowing global sources so a global prospect is not missed).

    progress: optional callback invoked AFTER each of the TOTAL_SEARCHES
    searches completes, as progress(done, total, label) where `done` is the
    number of searches finished so far (1..TOTAL_SEARCHES), `total` is
    TOTAL_SEARCHES, and `label` is a short stage description. When None, the
    function behaves exactly as before (CLI path is unchanged)."""
    chunks = []
    done = 0

    def _advance(label):
        nonlocal done
        done += 1
        if progress is not None:
            progress(done, TOTAL_SEARCHES, label)

    # --- general background searches (not news-specific) ---
    general = [
        f"{name} headquarters business activities revenue profile",
        f"{name} revenue net profit annual financial results",
        f"{name} founder CEO owners net worth wealth shareholdings",
        f"{name} philanthropy donations charitable giving causes",
    ]
    for q in general:
        print(f"  searching: {q}", flush=True)
        try:
            res = tavily.search(query=q, search_depth=SEARCH_DEPTH,
                                max_results=MAX_RESULTS_PER_SEARCH)
            _collect(res, chunks)
        except Exception as ex:
            print(f"    (search failed: {ex})", flush=True)
        _advance("background")

    # --- RECENT NEWS, pass 1: Singapore outlets, last ~month ---
    news_q = f"{name} latest news leadership funding expansion CSR philanthropy"
    print(f"  news (SG outlets): {news_q}", flush=True)
    try:
        res = tavily.search(query=news_q, topic="news", time_range=NEWS_TIME_RANGE,
                            include_domains=SG_NEWS_DOMAINS,
                            search_depth=SEARCH_DEPTH, max_results=NEWS_RESULTS)
        _collect(res, chunks, tag="SG NEWS")
    except Exception as ex:
        print(f"    (SG news search failed: {ex})", flush=True)
    _advance("Singapore news")

    # --- RECENT NEWS, pass 2: general/global, last ~month ---
    print(f"  news (global): {news_q}", flush=True)
    try:
        res = tavily.search(query=news_q, topic="news", time_range=NEWS_TIME_RANGE,
                            search_depth=SEARCH_DEPTH, max_results=NEWS_RESULTS)
        _collect(res, chunks, tag="RECENT NEWS")
    except Exception as ex:
        print(f"    (global news search failed: {ex})", flush=True)
    _advance("global news")

    return "\n---\n".join(chunks)


# ----------------------------------------------------------------------
# STEP 2 -- EXTRACT INTO FIELDS  (provider-agnostic, no wasteful retries)
# ----------------------------------------------------------------------
class ModelBusyError(Exception):
    """Raised when a provider is rate-limited / overloaded (503 / 429 / quota)."""


def build_prompt(name: str, entity_type: str, research_text: str) -> str:
    base_prompt = PROMPT_PATH.read_text(encoding="utf-8")
    return (
        base_prompt
        + f"\n\nPROSPECT NAME: {name}\nENTITY TYPE: {entity_type}\n"
        + "\n\nRESEARCH MATERIAL (web search results):\n"
        + research_text[:MAX_RESEARCH_CHARS]
        + "\n\nReturn ONLY a JSON object with exactly these keys: "
        + ", ".join(FIELDS)
        + ". No markdown, no commentary -- JSON only."
    )


def _clean_text(s: str) -> str:
    """Normalise odd unicode spaces/escapes so Word shows clean text."""
    if not isinstance(s, str):
        return s
    # turn literal escape sequences that slipped through into real chars
    s = s.replace("\\u202f", " ").replace("\u202f", " ")   # narrow no-break space
    s = s.replace("\\u00a0", " ").replace("\u00a0", " ")   # no-break space
    s = s.replace("\\u2009", " ").replace("\u2009", " ")   # thin space
    s = s.replace("\\n", "\n").replace("\\t", " ")
    # collapse runs of spaces
    while "  " in s:
        s = s.replace("  ", " ")
    return s.strip()


def _flatten_value(val):
    """
    Turn whatever the model returned for a field into readable prose.
    Handles: plain string, list of strings, list of dicts (e.g. people),
    or a single dict. Produces human-readable text, never raw Python/JSON.
    """
    if val is None:
        return "Unknown / Insufficient Evidence"
    if isinstance(val, str):
        return _clean_text(val)
    if isinstance(val, dict):
        parts = [f"{k.replace('_', ' ')}: {_flatten_value(v)}" for k, v in val.items()]
        return _clean_text("; ".join(parts))
    if isinstance(val, list):
        items = []
        for item in val:
            if isinstance(item, dict):
                # common people shape: name / title / net worth
                name = item.get("name") or item.get("Name") or ""
                title = item.get("title") or item.get("role") or ""
                extra = {k: v for k, v in item.items()
                         if k.lower() not in ("name", "title", "role")}
                extra_txt = "; ".join(
                    f"{k.replace('_', ' ')}: {_flatten_value(v)}" for k, v in extra.items()
                )
                line = name
                if title:
                    line += f" -- {title}"
                if extra_txt:
                    line += f" ({extra_txt})"
                items.append(line.strip(" -"))
            else:
                items.append(_flatten_value(item))
        # for multi-line fields the newline is what we want; others read as sentences
        return _clean_text("\n".join(i for i in items if i))
    return _clean_text(str(val))


def parse_json_fields(raw: str) -> dict:
    """Turn the model's text answer into the field dict, tolerating stray fences."""
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
    if "{" in raw and "}" in raw:
        raw = raw[raw.find("{"): raw.rfind("}") + 1]
    data = json.loads(raw)
    cleaned = {}
    for f in FIELDS:
        cleaned[f] = _flatten_value(data.get(f, "Unknown / Insufficient Evidence"))
        if not cleaned[f]:
            cleaned[f] = "Unknown / Insufficient Evidence"
    return cleaned


def _is_busy(ex: Exception) -> bool:
    msg = str(ex).lower()
    return any(s in msg for s in (
        "503", "429", "504", "overloaded", "unavailable", "quota",
        "resource_exhausted", "rate limit", "too many requests",
        "deadline", "timeout", "timed out",
    ))


def call_openrouter(prompt: str, api_key: str) -> tuple[dict, dict]:
    """One OpenRouter call (the PRIMARY extractor, a strong FREE model). NO
    automatic retries -- a failure costs exactly 1 request. Uses the
    OpenAI-compatible Chat Completions REST endpoint and requests JSON output.
    ANY failure (network, auth, rate limit, bad model, parse error) becomes a
    clean ModelBusyError so extract_fields falls through to the next provider
    instead of crashing. OpenRouter is never trimmed (it gets the full prompt).
    Returns (fields, provenance)."""
    try:
        resp = requests.post(
            f"{OPENROUTER_BASE_URL}/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": OPENROUTER_MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.2,
                "response_format": {"type": "json_object"},
            },
            timeout=120,
        )
        resp.raise_for_status()
        body = resp.json()
        content = body["choices"][0]["message"]["content"]
        provenance = {"provider": "OpenRouter", "model": OPENROUTER_MODEL, "trimmed": False}
        return parse_json_fields(content), provenance
    except ModelBusyError:
        raise
    except Exception as ex:
        # Treat EVERY OpenRouter failure as a clean "busy" condition so the app
        # never crashes and orchestration falls through to Gemini/Groq.
        raise ModelBusyError("OpenRouter call failed: " + str(ex)[:200]) from ex


def call_gemini(prompt: str, api_key: str) -> tuple[dict, dict]:
    """One Gemini call. NO automatic retries -- a failure costs exactly 1 request.
    Returns (fields, provenance). Provenance records the provider + model that
    actually produced the answer (Gemini is never trimmed)."""
    genai.configure(api_key=api_key)
    model = genai.GenerativeModel(GEMINI_MODEL)
    try:
        resp = model.generate_content(
            prompt,
            request_options={"timeout": 120, "retry": None},  # <-- no retry = no wasted quota
        )
        provenance = {"provider": "Gemini", "model": GEMINI_MODEL, "trimmed": False}
        return parse_json_fields(resp.text), provenance
    except ModelBusyError:
        raise
    except Exception as ex:
        # Any Gemini failure -> ModelBusyError, so extract_fields falls through to
        # Groq instead of crashing. (Busy ones are the common case; others rare.)
        raise ModelBusyError("Gemini call failed: " + str(ex)[:200]) from ex


# Groq free tier has a tokens-per-minute cap (~8000 tokens, input + output
# combined). The old 9000-char trim gutted the research and produced near-empty
# fallback reports, so loosen it while staying safely under the free TPM.
#
# Arithmetic (~3.5 chars/token):
#   TPM budget (free)            ~= 8000 tokens (input + output)
#   reserved output              =  3000 tokens  (GROQ_MAX_OUTPUT_TOKENS below)
#   -> input budget              =  8000 - 3000 = 5000 tokens
#   safety margin (~12%)         -> cap input at ~4300 tokens
#   char budget = 4300 * 3.5     ~= 15050 chars  -> round down to 15000
#   check: input 15000/3.5 ~= 4286 tok + 3000 out = ~7286 tok  < 8000  (OK)
# The full FIELDS JSON (32 keys, mostly short-to-medium values) finishes well
# within 3000 output tokens, so lowering the reserve from 5000 is safe and buys
# ~6000 more chars of research for the fallback report.
GROQ_MAX_PROMPT_CHARS = 15000     # ~4300 input tokens; input+output stays under the ~8k free TPM
GROQ_MAX_OUTPUT_TOKENS = 3000     # comfortably finishes the full FIELDS JSON schema


def call_groq(prompt: str, api_key: str) -> tuple[dict, dict]:
    """One Groq call (free fallback). NO automatic retries.
    The prompt is trimmed to fit Groq's free tokens-per-minute limit. Any Groq
    error is turned into a clean ModelBusyError so the app never crashes.
    Returns (fields, provenance). Provenance records the provider + model and
    whether the research material was trimmed to fit the free limit."""
    client = Groq(api_key=api_key, max_retries=0)
    trimmed = prompt
    was_trimmed = len(trimmed) > GROQ_MAX_PROMPT_CHARS
    if was_trimmed:
        # keep the instruction head and trim the bulky research material in the middle
        head = trimmed[:2500]
        tail = trimmed[-(GROQ_MAX_PROMPT_CHARS - 2500):]
        trimmed = head + "\n...[research material trimmed to fit free limits]...\n" + tail
    try:
        resp = client.chat.completions.create(
            model=GROQ_MODEL,
            messages=[{"role": "user", "content": trimmed}],
            temperature=0.2,
            max_tokens=GROQ_MAX_OUTPUT_TOKENS,
            response_format={"type": "json_object"},
        )
        provenance = {"provider": "Groq", "model": GROQ_MODEL, "trimmed": was_trimmed}
        return parse_json_fields(resp.choices[0].message.content), provenance
    except ModelBusyError:
        raise
    except Exception as ex:
        # Treat EVERY Groq failure (413 too large, 400, 429, 5xx, auth, bad model,
        # parse error) as a clean, user-facing "busy" condition.
        raise ModelBusyError("Groq fallback failed: " + str(ex)[:200]) from ex


def extract_fields(prompt: str, gemini_key: str, groq_key: str | None,
                   openrouter_key: str | None = None) -> tuple[dict, dict]:
    """
    Try providers in order of best FREE quality: OpenRouter first, then Gemini,
    then Groq. Each provider is tried ONCE (no retry storms); a busy / quota /
    error response on one falls through to the next. A provider whose key is
    missing (or whose library is unavailable) is simply skipped, never crashed.
    If every available provider is busy/out of quota, a single ModelBusyError is
    raised with a clear message.
    Returns (fields, provenance): provenance names the provider + model that
    answered and whether the research was trimmed to fit a free limit.
    """
    last_error = None

    # 1) OpenRouter -- primary, best free quality (skipped if no key).
    if openrouter_key:
        try:
            print("  trying OpenRouter ...", flush=True)
            return call_openrouter(prompt, openrouter_key)
        except ModelBusyError as ex:
            print(f"  OpenRouter unavailable (busy / quota): {str(ex)[:120]}", flush=True)
            last_error = ex

    # 2) Gemini -- free tier (skipped if no key).
    if gemini_key:
        try:
            print("  trying Gemini ...", flush=True)
            return call_gemini(prompt, gemini_key)
        except ModelBusyError as ex:
            print(f"  Gemini unavailable (busy / quota): {str(ex)[:120]}", flush=True)
            last_error = ex

    # 3) Groq -- free fallback (skipped if no key or library).
    if groq_key and HAVE_GROQ:
        try:
            print("  falling back to Groq ...", flush=True)
            return call_groq(prompt, groq_key)
        except ModelBusyError as ex:
            print(f"  Groq unavailable (busy / quota): {str(ex)[:120]}", flush=True)
            last_error = ex

    raise ModelBusyError(
        "All configured free AI providers are busy or out of quota "
        "(OpenRouter, Gemini, Groq). Try again later, or add another free "
        "API key for more fallback capacity. "
        "Last error: " + (str(last_error)[:150] if last_error else "no provider key configured")
    ) from last_error


# ----------------------------------------------------------------------
# STEP 3 -- FILL THE WORD TEMPLATE
# ----------------------------------------------------------------------
def format_generated_by(provenance: dict | None) -> str:
    """Build the one-line 'Generated by' value for the report (and the UI).
    Names the provider + model; for the trimmed Groq free fallback it adds a
    short note so a reader understands why the report may be thin."""
    if not provenance:
        return "Unknown model"
    provider = provenance.get("provider", "Unknown")
    model = provenance.get("model", "unknown model")
    line = f"{provider} ({model})"
    if provenance.get("trimmed"):
        line += " -- free fallback: research trimmed to fit, report may be thin"
    return line


def fill_template(name: str, entity_type: str, data: dict,
                  provenance: dict | None = None) -> Path:
    """Replace [placeholders] in the template with the researched values.
    provenance (from extract_fields) names the model/provider that generated
    the report and whether the trimmed free fallback was used."""
    if not TEMPLATE_PATH.exists():
        raise FileNotFoundError(f"Template not found: {TEMPLATE_PATH}")
    doc = Document(str(TEMPLATE_PATH))

    today = datetime.date.today().isoformat()
    # tidy the short label value (e.g. "company" -> "Company")
    entity_label = str(entity_type).strip()
    if entity_label and entity_label[0].islower():
        entity_label = entity_label[0].upper() + entity_label[1:]
    replacements = {
        "[prospect_name]": name,
        "[individual / company / foundation / organisation]": entity_label,
        "[requested_by]": "Research agent (test)",
        "[research_date]": today,
        "[generated_by]": format_generated_by(provenance),
        # Snapshot
        "[legal_name]": data["legal_name"],
        "[hq_location]": data["hq_location"],
        "[country]": data["country"],
        "[year_founded]": data["year_founded"],
        "[industry]": data["industry"],
        "[role_title]": data["role_title"],
        "[size_estimate]": data["size_estimate"],
        "[website]": data["website"],
        # Business / professional overview
        "[business_activities]": data["business_activities"],
        "[revenue_sources]": data["revenue_sources"],
        "[parent_company]": data["parent_company"],
        "[background_history]": data["background_history"],
        # Financial profile
        "[revenue]": data["revenue"],
        "[net_profit]": data["net_profit"],
        "[market_cap]": data["market_cap"],
        "[funding]": data["funding"],
        "[listed / private]": data["listed_status"],
        "[financial_commentary]": data["financial_commentary"],
        # Wealth indicators
        "[net_worth]": data["net_worth"],
        "[ownership_stakes]": data["ownership_stakes"],
        "[real_estate]": data["real_estate"],
        "[securities]": data["securities"],
        "[giving_capacity]": data["giving_capacity"],
        # People & relationships
        "[key_people]": data["key_people"],
        "[family_foundation]": data["family_foundation"],
        "[sutd_connection]": data["sutd_connection"],
        # Philanthropy & relevance
        "[philanthropy]": data["philanthropy"],
        "[sutd_relevance]": data["sutd_relevance"],
        # News
        "[recent_news]": data["recent_news"],
        # Sources
        "[sources]": data["sources"],
        # Identity check (who the agent actually researched)
        "[identity_check]": data["identity_check"],
        # Confidence
        "[High / Medium / Low]": data["evidence_confidence"],
        "[research_gaps]": data["research_gaps"],
    }

    # Placeholders rendered as a scannable list (one short clause per line).
    # News/sources stay numbered/dashed as the model returns them; the prose
    # fields get a bullet prefix for readability.
    multiline_placeholders = {
        "[recent_news]": "recent_news",
        "[sources]": "sources",
        "[business_activities]": "business_activities",
        "[revenue_sources]": "revenue_sources",
        "[background_history]": "background_history",
        "[financial_commentary]": "financial_commentary",
        "[net_worth]": "net_worth",
        "[ownership_stakes]": "ownership_stakes",
        "[giving_capacity]": "giving_capacity",
        "[key_people]": "key_people",
        "[philanthropy]": "philanthropy",
        "[sutd_relevance]": "sutd_relevance",
        "[research_gaps]": "research_gaps",
    }
    # fields that already carry their own "-"/number prefix -- don't add a bullet
    _already_prefixed = {"recent_news", "sources"}

    import re as _re

    def _sanitize(s):
        # strip control chars that Word/lxml rejects, keep normal text
        return "".join(ch for ch in str(s) if ch == "\n" or ch == "\t" or ord(ch) >= 32)

    from docx.shared import RGBColor, Pt
    BLUE = RGBColor(0x00, 0x00, 0xFF)   # content
    CITE = RGBColor(0x80, 0x80, 0x80)   # citations / URLs (quiet grey)

    # Match a whole citation tag "(Source: ...)" or "(Sources: ...)" -- may contain
    # semicolons/commas inside. [^)]* keeps it to a single parenthesised group.
    _CITE_RE = _re.compile(r"\(Sources?:[^)]*\)", _re.IGNORECASE)
    # Match a trailing " -- http..." URL tail (used in the sources list).
    _URL_TAIL_RE = _re.compile(r"\s*--\s*(https?://\S.*)$", _re.IGNORECASE)

    def normalize_lines(value, split_blob=True, strip_prefix=True):
        """Turn a value into clean one-clause-per-line text, WITHOUT ever
        breaking inside a (Source: ...) citation."""
        if isinstance(value, list):
            lines = [str(x).strip() for x in value if str(x).strip()]
        else:
            s = str(value).replace("\r", "\n")
            lines = [ln.strip() for ln in s.split("\n") if ln.strip()]

        if split_blob:
            expanded = []
            for ln in lines:
                if len(ln) <= 90:
                    expanded.append(ln)
                    continue
                # Protect every citation so splitting can't cut it in half.
                shields = []
                def _shield(m):
                    shields.append(m.group(0))
                    return f"\uE000{len(shields)-1}\uE001"
                safe = _CITE_RE.sub(_shield, ln)
                # Split ONLY on a full stop that ends a sentence (not ';', not
                # decimals). Period + space + capital/opening-paren.
                parts = _re.split(r"(?<=[.])\s+(?=[A-Z(])", safe)
                for p in parts:
                    # restore the citations
                    p = _re.sub(r"\uE000(\d+)\uE001", lambda mm: shields[int(mm.group(1))], p).strip()
                    if p:
                        expanded.append(p)
            lines = expanded

        if strip_prefix:
            lines = [_re.sub(r"^[-•]\s*", "", ln).strip() for ln in lines]
        return [ln for ln in lines if ln]

    def _space_paragraph(par, after_pt=8, line_rule=1.15):
        pf = par.paragraph_format
        pf.space_after = Pt(after_pt)
        try:
            pf.line_spacing = line_rule
        except Exception:
            pass

    def _emit_styled_segments(par, text, continue_from=None):
        """Add runs for one line: normal text BLUE, any (Source:...) tag and any
        trailing URL tail quiet GREY. Returns the last run created."""
        text = _sanitize(text)
        last = continue_from
        # peel off a trailing " -- URL" tail so it is styled grey as a whole
        url_tail = ""
        m = _URL_TAIL_RE.search(text)
        if m:
            url_tail = m.group(1).strip()
            text = text[:m.start()].rstrip()
        # walk the line, greying every (Source: ...) span, blue for the rest
        pos = 0
        for mm in _CITE_RE.finditer(text):
            if mm.start() > pos:
                r = par.add_run(text[pos:mm.start()])
                r.font.color.rgb = BLUE
                last = r
            rc = par.add_run(text[mm.start():mm.end()])
            rc.font.color.rgb = CITE
            rc.font.size = Pt(9)
            last = rc
            pos = mm.end()
        if pos < len(text):
            r = par.add_run(text[pos:])
            r.font.color.rgb = BLUE
            last = r
        if url_tail:
            r = par.add_run(" -- " + url_tail)
            r.font.color.rgb = CITE
            r.font.size = Pt(9)
            last = r
        return last

    def set_paragraph_multiline(par, lines, bullet=False):
        """Rebuild the paragraph: one item per line; content blue, citations grey.
        If bullet=True, each line gets a bullet marker for a scannable list."""
        for r in list(par.runs):
            r.text = ""
        if not lines:
            lines = ["Unknown / Insufficient Evidence"]
        last_run = None
        first = True
        for line in lines:
            content = _sanitize(line).strip()
            if not content:
                continue
            if bullet and not content.startswith(("-", "•")):
                content = "•  " + content
            if not first and last_run is not None:
                last_run.add_break()  # single line break between items
            first = False
            last_run = _emit_styled_segments(par, content, continue_from=last_run)
        _space_paragraph(par, after_pt=8, line_rule=1.2)

    def replace_in_paragraph(par):
        original = "".join(run.text for run in par.runs)
        if not original:
            return
        # Multi-line placeholder paragraphs: rebuild with real line breaks
        for ph, key in multiline_placeholders.items():
            if ph in original:
                prefixed = key in _already_prefixed   # news/sources keep their own markers
                lines = normalize_lines(
                    data.get(key, ""),
                    split_blob=not prefixed,
                    strip_prefix=not prefixed,
                )
                set_paragraph_multiline(par, lines, bullet=not prefixed)
                return
        # Normal single-value placeholders
        full = original
        for key, val in replacements.items():
            if key in multiline_placeholders:
                continue
            if key in full:
                full = full.replace(key, _sanitize(val))
        if full != original and par.runs:
            # was this a blue field value (so we keep it blue) or a plain label?
            was_blue = bool(par.runs[0].font.color and par.runs[0].font.color.rgb == BLUE)
            # clear existing runs, then re-emit with citations greyed inline
            for run in list(par.runs):
                run.text = ""
            if was_blue:
                _emit_styled_segments(par, full)
            else:
                # a plain (non-field) paragraph that merely contained a token
                par.runs[0].text = full
            _space_paragraph(par, after_pt=6, line_rule=1.15)

    for par in doc.paragraphs:
        replace_in_paragraph(par)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                for par in cell.paragraphs:
                    replace_in_paragraph(par)

    OUTPUT_DIR.mkdir(exist_ok=True)
    safe = "".join(c for c in name if c.isalnum() or c in " -_").strip()
    out = OUTPUT_DIR / f"Prospect Research - {safe} - {today}.docx"
    doc.save(str(out))
    return out


# ----------------------------------------------------------------------
# MAIN
# ----------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="Prospect research agent (PoC)")
    ap.add_argument("name", help="Company or person to research")
    ap.add_argument("--type", default="company", help="individual / company / foundation / organisation")
    args = ap.parse_args()

    gemini_key = os.environ.get("GEMINI_API_KEY")
    tavily_key = os.environ.get("TAVILY_API_KEY")
    groq_key = os.environ.get("GROQ_API_KEY")  # optional fallback
    openrouter_key = os.environ.get("OPENROUTER_API_KEY")  # optional primary extractor
    if not tavily_key or not (openrouter_key or gemini_key):
        print("Set your API keys first (see README.md). Needed:")
        print("  TAVILY_API_KEY   and   at least one AI key:")
        print("  OPENROUTER_API_KEY (recommended primary)  or  GEMINI_API_KEY")
        print("  (optional)  GROQ_API_KEY  for an automatic fallback")
        sys.exit(1)

    tavily = TavilyClient(api_key=tavily_key)
    OUTPUT_DIR.mkdir(exist_ok=True)
    today = datetime.date.today().isoformat()
    safe = "".join(c for c in args.name if c.isalnum() or c in " -_").strip()

    print(f"\nResearching: {args.name}  ({args.type})", flush=True)

    # --- Step 1: web research (save it immediately so it is never wasted) ---
    print("Step 1/3  web research ...", flush=True)
    research_text = web_research(args.name, args.type, tavily)
    if not research_text.strip():
        print("No web results returned -- check your Tavily key / connection.", flush=True)
        sys.exit(1)
    research_file = OUTPUT_DIR / f"_research - {safe} - {today}.txt"
    research_file.write_text(research_text, encoding="utf-8")
    print(f"  (raw research saved to {research_file.name} -- not lost if the next step fails)", flush=True)

    # --- Step 2: extract into fields (Gemini, with optional Groq fallback) ---
    print("Step 2/3  extracting into report fields ...", flush=True)
    prompt = build_prompt(args.name, args.type, research_text)
    try:
        data, provenance = extract_fields(prompt, gemini_key, groq_key, openrouter_key)
    except ModelBusyError as ex:
        print("\n-- COULD NOT GENERATE RIGHT NOW --", flush=True)
        print(str(ex), flush=True)
        print("\nYour web research is already saved in:", flush=True)
        print(f"  {research_file}", flush=True)
        print("Re-run later; only the model step needs to repeat.", flush=True)
        sys.exit(2)
    except Exception as ex:
        print(f"\nUnexpected error during extraction: {ex}", flush=True)
        print(f"Your web research is saved in: {research_file}", flush=True)
        sys.exit(1)

    # --- Step 3: fill the Word template ---
    print("Step 3/3  filling the Word template ...", flush=True)
    out = fill_template(args.name, args.type, data, provenance)

    print(f"\nDone. Report saved to:\n  {out}\n", flush=True)


if __name__ == "__main__":
    main()
