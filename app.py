"""
Prospect Research Agent: chat-style web UI (Streamlit)

TOKEN-MINIMAL BY DESIGN:
  The chat (greeting, questions, confirmation) is scripted app logic and uses
  ZERO AI tokens. Only the research step calls the model: exactly ONE paid AI
  call per report. The conversation just collects the name, entity type and
  optional context before that single call.

Run locally:
    pip install -r requirements.txt
    streamlit run app.py

Deploy free on Streamlit Community Cloud: see the deploy guide.
API keys are read from Streamlit "secrets" (or environment variables).
"""

import os
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components
import research_agent as ra


def _get_key(name: str) -> str:
    try:
        if name in st.secrets:
            return st.secrets[name]
    except Exception:
        pass
    return os.environ.get(name, "")


OPENROUTER_KEY = _get_key("OPENROUTER_API_KEY")
GEMINI_KEY = _get_key("GEMINI_API_KEY")
TAVILY_KEY = _get_key("TAVILY_API_KEY")
GROQ_KEY = _get_key("GROQ_API_KEY")

SUTD_RED = "#9E1B32"

st.set_page_config(page_title="SUTD Prospect Research Agent", layout="centered")

# taller/highlighted chat input; hide Streamlit's default dev toolbar (menu,
# GitHub/Fork badge, "Deploy", footer) so the team sees a clean page
st.markdown(
    """
    <style>
      [data-testid="stChatInput"] textarea { min-height: 54px; font-size: 1.05rem; }
      [data-testid="stChatInput"] { border: 2px solid #9E1B32; border-radius: 10px; }
      #MainMenu { visibility: hidden; }
      header [data-testid="stToolbar"] { visibility: hidden; }
      [data-testid="stToolbar"] { display: none !important; }
      [data-testid="stDecoration"] { display: none !important; }
      footer { visibility: hidden; }
      .viewerBadge_container__1QSob, [data-testid="stStatusWidget"] { display: none !important; }
      a[href*="github.com"][target="_blank"] { display: none !important; }
    </style>
    """,
    unsafe_allow_html=True,
)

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
st.caption("Conversational prospect research that produces a cited Word report. "
           "Factual research only; not a due-diligence or compliance assessment.")

with st.expander("About this tool (please read)", expanded=False):
    st.markdown(
        "- **For exploration and testing only.** A proof-of-concept to evaluate feasibility.\n"
        "- It searches the live web and drafts a report you can **download as Word**.\n"
        "- **Every claim carries a source. Please verify before use.**\n"
        "- **Cost note:** per current guidance there is **no budget for an external AI service**, "
        "so this runs entirely on **free AI tiers** (an OpenRouter free model as the primary "
        "engine, with Google Gemini and Groq as free fallbacks). Free tiers are rate-limited and "
        "shared across everyone, so capacity is experimental. If it says the AI is busy, try again "
        "later -- your inputs are kept. **Always verify the sources before use.**"
    )

# ---------------------------------------------------------------- state
ss = st.session_state
if "step" not in ss:
    ss.step = "ask_name"
    ss.messages = [
        ("assistant", "Hi, I can research a prospect and draft a cited report for you. "
                      "**Who would you like me to look into?** Enter a company or a person's "
                      "name in the box below.")
    ]
    ss.name = ""
    ss.entity_type = ""
    ss.context = ""
    ss.report_path = None
    ss.identity = ""
    ss.confidence = ""
    ss.generated_by = ""


def say(role, text):
    ss.messages.append((role, text))


def reset_chat():
    for k in ("step", "messages", "name", "entity_type", "context",
              "report_path", "identity", "confidence", "generated_by"):
        ss.pop(k, None)


# ---------------------------------------------------------------- render chat
# Newest content flows DOWNWARD: the chat history renders first, then the action
# bar sits directly beneath the latest message, so the control you need is always
# the last thing on the page. A small script keeps the view scrolled to the bottom.
for role, text in ss.messages:
    with st.chat_message(role):
        st.markdown(text)

# ---------------------------------------------------------------- action bar (bottom)
# Buttons for the current step render HERE, just below the most recent message, so
# the conversation and its controls read top-to-bottom like a normal chat.
action_bar = st.container()


# ---------------------------------------------------------------- research (the one AI call)
def run_research():
    if not TAVILY_KEY or not (OPENROUTER_KEY or GEMINI_KEY):
        say("assistant", ":red[API keys are not configured on this app. The administrator "
                         "must add TAVILY_API_KEY and at least one AI key "
                         "(OPENROUTER_API_KEY or GEMINI_API_KEY) in the app secrets.]")
        ss.step = "ask_name"
        return
    name = ss.name.strip()
    etype = ss.entity_type
    extra = ss.context.strip()
    with st.chat_message("assistant"):
        with st.status("Researching...", expanded=True) as status:
            # HONEST progress bar: it advances only on real completed work, never
            # on a timer. There are TOTAL_SEARCHES web searches (one notch each),
            # then the model-extraction stage, then the template-build stage.
            # The bar may legitimately sit still during the long model call; the
            # label makes that wait explicit.
            total_steps = ra.TOTAL_SEARCHES + 2   # searches + model stage + build stage
            label_box = st.empty()
            bar = st.progress(0.0)

            def _set(done_steps, text):
                label_box.write(text)
                bar.progress(min(done_steps / total_steps, 1.0))

            def on_search(done, total, _stage):
                # fires after each completed search (done = 1..total)
                _set(done, f"Searching the web ({done} of {total})...")

            try:
                _set(0, "Searching the web (0 of %d)..." % ra.TOTAL_SEARCHES)
                from tavily import TavilyClient
                tavily = TavilyClient(api_key=TAVILY_KEY)
                research_text = ra.web_research(name, etype, tavily, progress=on_search)
                if not research_text.strip():
                    status.update(label="No web results", state="error")
                    say("assistant", "I could not find web results for that. Try a different name, "
                                     "or add some context.")
                    ss.step = "ask_name"
                    return
                # Model-extraction stage. The bar holds here (the single model call
                # has no sub-progress); the label tells the user to expect a wait.
                _set(ra.TOTAL_SEARCHES,
                     "Waiting for the AI model - this can take up to ~2 minutes...")
                prompt = ra.build_prompt(name, etype, research_text)
                if extra:
                    prompt += f"\n\nEXTRA CONTEXT FROM THE REQUESTER (use to disambiguate): {extra}\n"
                data, provenance = ra.extract_fields(
                    prompt, GEMINI_KEY or None, GROQ_KEY or None, OPENROUTER_KEY or None)
                # Template-build stage (fast).
                _set(ra.TOTAL_SEARCHES + 1, "Building the Word document...")
                ss.report_path = ra.fill_template(name, etype, data, provenance)
                _set(total_steps, "Finishing up...")
                status.update(label="Done", state="complete")
            except ra.ModelBusyError:
                status.update(label="AI busy / out of quota", state="error")
                say("assistant", "The free AI quota looks used up, or the service is busy right now. "
                                 "Nothing was lost; your inputs are kept. You can retry in a moment "
                                 "(if it is the daily quota, it resets after a while).")
                ss.step = "busy_retry"
                return
            except Exception as ex:
                status.update(label="Something went wrong", state="error")
                say("assistant", "Sorry, something went wrong while building the report. "
                                 "Your inputs are kept; please try again. "
                                 f"(Technical detail: {str(ex)[:160]})")
                ss.step = "busy_retry"
                return
    ss.identity = str(data.get("identity_check", "")).strip()
    ss.confidence = str(data.get("evidence_confidence", "")).strip()
    ss.generated_by = ra.format_generated_by(provenance)
    if ss.identity:
        say("assistant", f"**Who I researched:** {ss.identity}")
    say("assistant", f"Here is the research report for **{name}**. "
                     "Download it below, and please verify the sources before use.")
    ss.step = "done"


# ---------------------------------------------------------------- steps
# Button controls go in the bottom action_bar (just below the latest message).
# Text entry uses the docked chat_input at the bottom, which Streamlit requires there.

if ss.step == "ask_name":
    val = st.chat_input("Type a company or person's name here, then press Enter")
    if val:
        say("user", val)
        ss.name = val
        say("assistant", f"Got it: **{val}**. Is this a company or a person? Choose below.")
        ss.step = "ask_type"
        st.rerun()

elif ss.step == "ask_type":
    with action_bar:
        st.write("**Is this a company or a person?**")
        cols = st.columns(4)
        choices = ["Company", "Individual", "Foundation", "Organisation"]
        for c, label in zip(cols, choices):
            if c.button(label, use_container_width=True):
                say("user", label)
                ss.entity_type = label.lower()
                say("assistant", "Thanks. **Anything to narrow it down?** For example "
                                 "'the Sea Limited founder', or 'the Singapore company, not the US one'. "
                                 "Type it in the box at the bottom, or click Skip below.")
                ss.step = "ask_context"
                st.rerun()

elif ss.step == "ask_context":
    with action_bar:
        if st.button("Skip (no extra context)", type="primary"):
            say("user", "(no extra context)")
            ss.context = ""
            say("assistant", f"Ready to research **{ss.name}** ({ss.entity_type}). "
                             "Click Start research below. This uses one AI request.")
            ss.step = "confirm"
            st.rerun()
    val = st.chat_input("Add context here, or click Skip below")
    if val:
        if val.strip().lower() in ("skip", "no", "none"):
            ss.context = ""
            say("user", "(no extra context)")
        else:
            ss.context = val
            say("user", val)
        say("assistant", f"Ready to research **{ss.name}** ({ss.entity_type}). "
                         "Click Start research below. This uses one AI request.")
        ss.step = "confirm"
        st.rerun()

elif ss.step == "confirm":
    with action_bar:
        if st.button("Start research", type="primary", use_container_width=True):
            say("user", "Start research")
            run_research()
            st.rerun()

elif ss.step == "busy_retry":
    with action_bar:
        col1, col2 = st.columns(2)
        if col1.button("Try again", type="primary", use_container_width=True):
            say("user", "Try again")
            run_research()
            st.rerun()
        if col2.button("Start over with a new name", use_container_width=True):
            reset_chat()
            st.rerun()

elif ss.step == "done":
    with action_bar:
        conf = (ss.get("confidence") or "").lower()
        identity = (ss.get("identity") or "")
        ambiguous = any(w in identity.lower() for w in
                        ("ambiguous", "could not confidently identify", "most likely", "most prominent match"))
        if conf.startswith("low") or ambiguous:
            st.warning(
                "Low confidence or possible wrong match. The agent found limited or ambiguous "
                "information. Check the 'Who was researched' line and the Research Gaps section in "
                "the report, and consider re-running with more context (a role, company, or location).",
                icon=":material/warning:",
            )
        generated_by = (ss.get("generated_by") or "")
        if generated_by:
            if "free fallback" in generated_by:
                st.info(f"**Generated by:** {generated_by}", icon=":material/info:")
            else:
                st.caption(f"Generated by: {generated_by}")
        if ss.report_path and Path(ss.report_path).exists():
            with open(ss.report_path, "rb") as fh:
                st.download_button(
                    "Download Word report",
                    data=fh.read(),
                    file_name=Path(ss.report_path).name,
                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    type="primary",
                    use_container_width=True,
                )
        if st.button("Research another prospect", use_container_width=True):
            reset_chat()
            st.rerun()


# ---------------------------------------------------------------- auto-scroll
# Keep the newest content in view. Each rerun (e.g. after clicking Skip) resets
# the page to the top, so we repeatedly nudge it back to the bottom for a short
# window while Streamlit's layout settles, then stop once we are actually there.
# The nonce makes this a fresh component on every rerun so the script re-fires.
_scroll_nonce = len(ss.messages) + hash(ss.step) % 100000
components.html(
    f"""
    <script>
      // nonce {_scroll_nonce} forces this component to re-run each rerun
      const jump = () => {{
        // Walk up through parent frames (the component lives in a nested iframe);
        // scroll every candidate container in each reachable document.
        let w = window;
        for (let depth = 0; depth < 5 && w; depth++) {{
          let d;
          try {{ d = w.document; }} catch (e) {{ break; }}  // cross-origin: stop
          if (d) {{
            const cands = [
              d.scrollingElement,
              d.documentElement,
              d.body,
              d.querySelector('section.main'),
              d.querySelector('[data-testid="stAppViewContainer"]'),
              d.querySelector('[data-testid="stMain"]'),
            ];
            for (const el of cands) {{
              if (el && el.scrollHeight > el.clientHeight) {{
                el.scrollTop = el.scrollHeight;
              }}
            }}
          }}
          if (w.parent === w) break;
          w = w.parent;
        }}
      }};
      let ticks = 0;
      const timer = setInterval(() => {{
        jump();
        if (++ticks > 25) clearInterval(timer);  // ~2.5s window
      }}, 100);
      jump();
    </script>
    """,
    height=0,
)
