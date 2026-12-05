"""
Prospect Research Agent -- chat-style web UI (Streamlit)
--------------------------------------------------------
A friendly, conversational page for the Advancement team.

TOKEN-MINIMAL BY DESIGN:
  The "chat" (greeting, questions, confirmation) is scripted app logic and
  uses ZERO AI tokens. Only the actual research step calls the model -- exactly
  ONE paid AI call per report, same as the plain form. The conversation just
  collects the name, entity type and optional context before that single call.

Run locally:
    pip install -r requirements.txt
    streamlit run app.py

Deploy free on Streamlit Community Cloud: see DEPLOY - web UI.txt
API keys are read from Streamlit "secrets" (or environment variables).
"""

import os
import datetime
from pathlib import Path

import streamlit as st
import research_agent as ra


# ---- keys: prefer Streamlit secrets, fall back to environment variables ----
def _get_key(name: str) -> str:
    try:
        if name in st.secrets:
            return st.secrets[name]
    except Exception:
        pass
    return os.environ.get(name, "")


GEMINI_KEY = _get_key("GEMINI_API_KEY")
TAVILY_KEY = _get_key("TAVILY_API_KEY")
GROQ_KEY = _get_key("GROQ_API_KEY")

SUTD_RED = "#9E1B32"

# ---------------------------------------------------------------- page setup
st.set_page_config(page_title="SUTD Prospect Research Agent", page_icon="🔎", layout="centered")

st.markdown(
    f"""
    <div style="border-bottom:3px solid {SUTD_RED}; padding-bottom:8px; margin-bottom:14px;">
      <span style="color:{SUTD_RED}; font-size:26px; font-weight:700;">SUTD</span>
      <span style="color:#6E6E6E; font-size:16px;">&nbsp;&nbsp;|&nbsp;&nbsp;Office of Advancement</span>
    </div>
    """,
    unsafe_allow_html=True,
)
st.title("Prospect Research Agent")
st.caption("Conversational prospect research -- produces a cited Word report. "
           "Factual research only; not a due-diligence or compliance assessment.")

with st.expander("About this tool  (please read)", expanded=False):
    st.markdown(
        "- **For exploration and testing only** -- a proof-of-concept to evaluate feasibility.\n"
        "- It searches the live web and drafts a report you can **download as Word**.\n"
        "- **Every claim carries a source -- verify before use.**\n"
        "- **Cost note:** per current guidance there is **no budget for an external AI service**, "
        "so this runs on a **free AI tier** (Google Gemini). There is a shared limit of about "
        "**20 reports per day** across everyone. If it says the AI is busy, try again later."
    )

# ---------------------------------------------------------------- conversation state
# steps: ask_name -> ask_type -> ask_context -> confirm -> done
ss = st.session_state
if "step" not in ss:
    ss.step = "ask_name"
    ss.messages = [
        ("assistant", "Hi! I can research a prospect and draft a cited report for you. "
                      "**Who would you like me to look into?** (a company or a person's name)")
    ]
    ss.name = ""
    ss.entity_type = ""
    ss.context = ""
    ss.report_path = None
    ss.identity = ""
    ss.confidence = ""


def say(role, text):
    ss.messages.append((role, text))


def reset_chat():
    for k in ("step", "messages", "name", "entity_type", "context",
              "report_path", "identity", "confidence"):
        ss.pop(k, None)


# ---------------------------------------------------------------- render chat so far
for role, text in ss.messages:
    with st.chat_message(role, avatar=("🔎" if role == "assistant" else "🙂")):
        st.markdown(text)


# ---------------------------------------------------------------- step widgets
def run_research():
    """The ONLY place that spends AI tokens: one research call + one extract call."""
    if not GEMINI_KEY or not TAVILY_KEY:
        say("assistant", ":red[API keys are not configured on this app. The administrator "
                         "must add GEMINI_API_KEY and TAVILY_API_KEY in the app secrets.]")
        ss.step = "ask_name"
        return
    name = ss.name.strip()
    etype = ss.entity_type
    extra = ss.context.strip()
    with st.chat_message("assistant", avatar="🔎"):
        with st.status("Researching ...", expanded=True) as status:
            st.write("Searching the live web ...")
            from tavily import TavilyClient
            tavily = TavilyClient(api_key=TAVILY_KEY)
            research_text = ra.web_research(name, etype, tavily)
            if not research_text.strip():
                status.update(label="No web results", state="error")
                say("assistant", "I couldn't find web results for that. Want to try a different "
                                 "name or add some context?")
                ss.step = "ask_name"
                return
            st.write("Drafting the report fields ...")
            prompt = ra.build_prompt(name, etype, research_text)
            if extra:
                prompt += f"\n\nEXTRA CONTEXT FROM THE REQUESTER (use to disambiguate): {extra}\n"
            try:
                data = ra.extract_fields(prompt, GEMINI_KEY, GROQ_KEY or None)
            except ra.ModelBusyError as ex:
                status.update(label="AI busy / out of quota", state="error")
                say("assistant", "The free AI quota looks used up or the service is busy right now. "
                                 "Nothing was lost -- your inputs are kept. You can retry in a moment "
                                 "(if it is the daily quota, it resets after a while).")
                ss.step = "busy_retry"   # keep name/type/context; offer a Try again button
                return
            st.write("Building the Word document ...")
            ss.report_path = ra.fill_template(name, etype, data)
            status.update(label="Done", state="complete")
    # keep the identity line + confidence so we can surface them in the chat
    ss.identity = str(data.get("identity_check", "")).strip()
    ss.confidence = str(data.get("evidence_confidence", "")).strip()
    # Always echo WHO was researched so a wrong-entity match is caught immediately
    if ss.identity:
        say("assistant", f"**Who I researched:** {ss.identity}")
    msg = (f"Here's the research report for **{name}**. "
           "Download it below, and please verify the sources before use.")
    say("assistant", msg)
    ss.step = "done"


# STEP: ask name
if ss.step == "ask_name":
    val = st.chat_input("Type a company or person's name ...")
    if val:
        say("user", val)
        ss.name = val
        say("assistant", f"Got it -- **{val}**. Is this a company or a person?")
        ss.step = "ask_type"
        st.rerun()

# STEP: ask entity type (buttons = zero tokens)
elif ss.step == "ask_type":
    cols = st.columns(4)
    choices = ["Company", "Individual", "Foundation", "Organisation"]
    for c, label in zip(cols, choices):
        if c.button(label, use_container_width=True):
            say("user", label)
            ss.entity_type = label.lower()
            say("assistant", "Thanks. **Anything to narrow it down?** For example "
                             "*'the Sea Limited founder'* or *'the Singapore company, not the US one'*. "
                             "If not, just click **Skip**.")
            ss.step = "ask_context"
            st.rerun()

# STEP: ask optional context
elif ss.step == "ask_context":
    val = st.chat_input("Add context, or type 'skip' ...")
    skip = st.button("Skip")
    if skip:
        say("user", "(no extra context)")
        ss.context = ""
        say("assistant", f"Ready to research **{ss.name}** ({ss.entity_type}). Click **Start research** "
                         "-- this uses one AI request.")
        ss.step = "confirm"
        st.rerun()
    elif val:
        if val.strip().lower() in ("skip", "no", "none"):
            ss.context = ""
            say("user", "(no extra context)")
        else:
            ss.context = val
            say("user", val)
        say("assistant", f"Ready to research **{ss.name}** ({ss.entity_type}). Click **Start research** "
                         "-- this uses one AI request.")
        ss.step = "confirm"
        st.rerun()

# STEP: confirm -> run (the single AI call)
elif ss.step == "confirm":
    if st.button("Start research", type="primary"):
        say("user", "Start research")
        run_research()
        st.rerun()

# STEP: busy/quota -> let the user retry the SAME request (inputs kept)
elif ss.step == "busy_retry":
    col1, col2 = st.columns(2)
    if col1.button("Try again", type="primary"):
        say("user", "Try again")
        run_research()
        st.rerun()
    if col2.button("Start over with a new name"):
        reset_chat()
        st.rerun()

# STEP: done -> offer download + new search
elif ss.step == "done":
    conf = (ss.get("confidence") or "").lower()
    identity = (ss.get("identity") or "")
    # warn when the agent itself was unsure, or the identity line signals ambiguity
    ambiguous = any(w in identity.lower() for w in
                    ("ambiguous", "could not confidently identify", "most likely", "most prominent match"))
    if conf.startswith("low") or ambiguous:
        st.warning(
            "**Low confidence / possible wrong match.** The agent found limited or ambiguous "
            "information. Check the **'Who was researched'** line and the **Research Gaps** section "
            "in the report, and consider re-running with more context (e.g. a role, company, or location).",
            icon="⚠️",
        )
    if ss.report_path and Path(ss.report_path).exists():
        with open(ss.report_path, "rb") as fh:
            st.download_button(
                "⬇  Download Word report",
                data=fh.read(),
                file_name=Path(ss.report_path).name,
                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                type="primary",
            )
    if st.button("Research another prospect"):
        reset_chat()
        st.rerun()

st.markdown("---")
st.caption("Research compiled from public sources for internal decision-making. "
           "Not a due-diligence or compliance determination.")
