==============================================================
PROSPECT RESEARCH AGENT  --  setup & how to run
==============================================================
A small test tool. You type a company name, it researches the live web,
and it fills the SUTD Prospect Research Report Word template.

It is for the RESEARCH report only (not due diligence / compliance).

Pipeline:  name -> web search (Tavily) -> extract (Gemini) -> Word file


--------------------------------------------------------------
WHAT YOU NEED (all free to test)
--------------------------------------------------------------
1. Python 3.10 or newer, installed on the PC.
2. A Google Gemini API key   (free tier)
3. A Tavily API key          (free tier, 1,000 searches/month, no card)


--------------------------------------------------------------
STEP 1 -- Install Python (if not already)
--------------------------------------------------------------
- Download from  https://www.python.org/downloads/
- During install, TICK the box "Add Python to PATH".
- Check it works: open PowerShell and run
      python --version


--------------------------------------------------------------
STEP 2 -- Get the two free API keys
--------------------------------------------------------------
GEMINI (the AI model that writes the report):
  1. Go to  https://aistudio.google.com/apikey
  2. Sign in with a Google account.
  3. Click "Create API key". Copy the key.

TAVILY (the web search):
  1. Go to  https://app.tavily.com
  2. Sign up (free, no credit card).
  3. Copy your API key from the dashboard.


--------------------------------------------------------------
STEP 3 -- Install the libraries
--------------------------------------------------------------
Open PowerShell, go to this folder, and run:

   cd "C:\Users\Bryan Khoo\Desktop\AI Project Team\Advancement\Prospect_Intelligence_Agent\research_agent"
   pip install -r requirements.txt


--------------------------------------------------------------
STEP 4 -- Put your API keys into the session
--------------------------------------------------------------
In the SAME PowerShell window, paste these two lines (with your real keys):

   $env:GEMINI_API_KEY = "paste-your-gemini-key-here"
   $env:TAVILY_API_KEY = "paste-your-tavily-key-here"

(These last only for this window. To set them permanently, use
 Windows "Edit environment variables for your account".)


--------------------------------------------------------------
STEP 5 -- Run it
--------------------------------------------------------------
   python research_agent.py "Sea Limited"

or for a person:

   python research_agent.py "Forrest Li" --type individual

The finished Word report appears in the  output  folder in this directory.


--------------------------------------------------------------
TROUBLESHOOTING
--------------------------------------------------------------
- "Missing a library"        -> re-run  pip install -r requirements.txt
- "Set your API keys first"  -> redo STEP 4 in the same window
- "No web results"           -> check internet / Tavily key
- "Template not found"        -> keep this folder inside the
                                 Prospect_Intelligence_Agent folder, next to
                                 "2026-10 Prospect Research Report Template.docx"
- JSON / parsing error        -> just run it again; the model occasionally
                                 returns malformed output. If it persists,
                                 switch GEMINI_MODEL in research_agent.py to
                                 "gemini-1.5-pro".


--------------------------------------------------------------
WHAT TO LOOK FOR WHEN TESTING (feasibility check)
--------------------------------------------------------------
This test answers the question the team cares about: can an agent produce a
RICHER, web-sourced report than the current Copilot setup?
Judge the output on:
  - Did it actually pull live web info (not just generic knowledge)?
  - Are HQ, business, revenue sources, founders, financials filled sensibly?
  - Are claims cited with real sources?
  - Did it honestly say "Unknown / Insufficient Evidence" where it should?
  - Is it more comprehensive than what Copilot gave?

Compare a few known cases (e.g. Sea Limited) against the old Copilot output.


--------------------------------------------------------------
COST NOTE & FREE-TIER LIMITS
--------------------------------------------------------------
Testing is free on the Gemini + Tavily free tiers. If you later move to paid
models for quality/volume, cost is a few cents to a couple of dollars per
report -- pay-per-use, not a monthly licence.

GEMINI FREE TIER = about 20 report generations PER DAY (resets daily).
  - One successful report = 1 request.
  - A FAILED request still counts. We have turned OFF automatic retries so a
    failure costs 1, not 3-4.
  - On a busy day Google's free endpoint can return "503 overloaded" errors --
    these are on Google's side, not the script. Just try again later.

If you hit the daily limit or an outage, you have options:
  - Wait for the daily reset, or
  - Use a different Google account key (fresh 20/day), or
  - Set a GROQ_API_KEY (see below) for an automatic free fallback, or
  - Move to a small paid tier for unlimited volume.


--------------------------------------------------------------
OPTIONAL -- GROQ FALLBACK (free, separate quota)
--------------------------------------------------------------
If Gemini is busy or out of quota, the agent can automatically fall back to
Groq (a different free provider) so your run still completes.

  1. Get a free key at  https://console.groq.com  (no card).
  2. In your PowerShell window, add:
        $env:GROQ_API_KEY = "paste-your-groq-key-here"
  3. Run as normal. If Gemini fails, it switches to Groq by itself.

If you do not set GROQ_API_KEY, the agent just runs Gemini-only (fine).


--------------------------------------------------------------
IF A RUN FAILS AT THE MODEL STEP
--------------------------------------------------------------
Your web research is SAVED FIRST, so it is never wasted. Look in the output
folder for a file named  _research - <name> - <date>.txt . When you re-run
later, only the quick model step repeats; the searches do not have to run again.
==============================================================
