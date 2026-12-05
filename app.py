"""
Prospect Research Agent -- web UI (Streamlit)
---------------------------------------------
A simple page for the Advancement team to try the research agent:
type a company or person, click Generate, download the Word report.

Run locally:
    pip install -r requirements.txt
    streamlit run app.py

Deploy free on Streamlit Community Cloud: see DEPLOY - web UI.txt
API keys are read from Streamlit "secrets" (or environment variables),
never shown to the user.
"""

import os
import datetime
from pathlib import Path

import streamlit as st

# reuse the exact same engine as the command-line tool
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
GROQ_KEY = _get_key("GROQ_API_KEY")  # optional fallback


# ---------------------------------------------------------------- page setup
st.set_page_config(page_title="SUTD Prospect Research Agent", page_icon="🔎", layout="centered")

SUTD_RED = "#9E1B32"
st.markdown(
    f"""
    <div style="border-bottom:3px solid {SUTD_RED}; padding-bottom:8px; margin-bottom:18px;">
      <span style="color:{SUTD_RED}; font-size:26px; font-weight:700;">SUTD</span>
      <span style="color:#6E6E6E; font-size:16px;">&nbsp;&nbsp;|&nbsp;&nbsp;Office of Advancement</span>
    </div>
    """,
    unsafe_allow_html=True,
)

st.title("Prospect Research Agent")
st.caption("Open-source prospect research -- produces a cited Word report. Factual research only; not a due-diligence or compliance assessment.")

st.info(
    "**For exploration and testing only.** This searches the live web and drafts a report "
    "you can download as Word. Every claim carries a source -- please verify before use.",
    icon="ℹ️",
)
st.warning(
    "Note on cost: per current guidance there is **no budget for an external AI service**, "
    "so this trial runs on a **free AI tier** (Google Gemini). That means a shared limit of "
    "about **20 reports per day** across everyone. If it says the AI is busy or out of quota, "
    "please try again later. This is a proof-of-concept to evaluate feasibility, not a "
    "production tool.",
    icon="⚠️",
)

# ---------------------------------------------------------------- inputs
with st.form("research"):
    name = st.text_input("Prospect / entity name")
    entity_label = st.selectbox(
        "Entity type",
        ["Company", "Individual", "Foundation", "Organisation"],
        help="Tells the agent whether to research a person or an organisation -- "
             "this shapes the report (e.g. personal net worth vs company financials).",
    )
    entity_type = entity_label.lower()  # engine expects lowercase
    submitted = st.form_submit_button("Generate report")

# ---------------------------------------------------------------- run
if submitted:
    if not name.strip():
        st.warning("Please enter a name.")
        st.stop()
    if not GEMINI_KEY or not TAVILY_KEY:
        st.error("API keys are not configured on this app. The administrator must set "
                 "GEMINI_API_KEY and TAVILY_API_KEY in the app secrets.")
        st.stop()

    try:
        with st.status("Working...", expanded=True) as status:
            st.write("Step 1 / 3 — searching the web ...")
            import importlib
            # configure tavily client via the engine
            from tavily import TavilyClient
            tavily = TavilyClient(api_key=TAVILY_KEY)
            research_text = ra.web_research(name.strip(), entity_type, tavily)
            if not research_text.strip():
                status.update(label="No web results found", state="error")
                st.error("No web results returned. Check the name or try again.")
                st.stop()

            st.write("Step 2 / 3 — extracting the report fields ...")
            prompt = ra.build_prompt(name.strip(), entity_type, research_text)
            try:
                data = ra.extract_fields(prompt, GEMINI_KEY, GROQ_KEY or None)
            except ra.ModelBusyError as ex:
                status.update(label="AI is busy / out of quota", state="error")
                st.error("The AI is currently busy or the free daily quota is used up. "
                         "Please try again later.\n\nDetails: " + str(ex)[:200])
                st.stop()

            st.write("Step 3 / 3 — building the Word report ...")
            out_path = ra.fill_template(name.strip(), entity_type, data)
            status.update(label="Done", state="complete")

        st.success(f"Report ready for {name.strip()}.")
        with open(out_path, "rb") as fh:
            st.download_button(
                "⬇  Download Word report",
                data=fh.read(),
                file_name=Path(out_path).name,
                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
    except Exception as ex:
        st.error(f"Something went wrong: {ex}")

st.markdown("---")
st.caption("Research compiled from public sources for internal decision-making. "
           "Not a due-diligence or compliance determination.")
