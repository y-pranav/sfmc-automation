#!/usr/bin/env python3
"""
SFMC Journey AI Agent  —  agent.py
───────────────────────────────────────────────────────────────────────────────
Describe your campaign in plain English.
The agent queries live SFMC data (event definitions, email assets), asks
targeted clarifying questions only when needed, then creates the journey
as a Draft in Journey Builder.

Requirements
    pip install openai
    Add to .env:  OPENAI_API_KEY=sk-...
                  AGENT_MODEL=gpt-4o   (optional, this is default)

Usage
    python agent.py                              # interactive prompt loop
    python agent.py "Create a welcome journey for Welcome_Contacts DE, 3-day wait, send Welcome email then Reminder email"
"""

import json
import os
import sys
import textwrap

from openai import OpenAI
from dotenv import load_dotenv

import sfmc_agent  # reuses all auth + SFMC API + journey builder functions

# ── Config ──────────────────────────────────────────────────────────────────
load_dotenv()

OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
MODEL          = os.environ.get("AGENT_MODEL", "gpt-4o")

# ── Tool schema (OpenAI function-calling format) ─────────────────────────────
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_event_definitions",
            "description": (
                "Fetch ALL journey entry event definitions from this SFMC Business Unit. "
                "Each result contains 'eventDefinitionKey' (the DEAudience-xxxx string "
                "required as the journey entry trigger) and 'name' (usually the linked "
                "Data Extension name). "
                "Call this whenever the user mentions a DE or audience by name so you "
                "can resolve the correct eventDefinitionKey."
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_email_assets",
            "description": (
                "Search SFMC email assets by name keyword. "
                "Returns a list of {id, name, subject} objects. "
                "The integer 'id' is the emailId used in EMAILV2 journey activities. "
                "Call this when the user mentions an email asset by name. "
                "If multiple results are returned, ask the user to confirm which to use."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Keyword to search for in email asset names",
                    }
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_journeys",
            "description": (
                "List existing SFMC journeys, optionally filtered by status. "
                "Useful to check for name conflicts or understand existing campaigns."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "status": {
                        "type": "string",
                        "enum": ["Draft", "Published", ""],
                        "description": "Filter by status, or empty string for all",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_journey",
            "description": textwrap.dedent("""
                Create an SFMC journey as a Draft in Journey Builder.

                journey_type must be one of:
                  simple          Entry DE → Email1 → Wait → Email2
                  engagement      Email1 → Wait → EngagementSplit(opened?)
                                    → YES: end   → NO: Email2
                  date_triggered  Entry DE → WaitUntilDateField → Email
                                    (use for birthday / event / anniversary campaigns)
                  sms             Entry DE → SMS → Wait
                  complex         Email1 → WaitA → Split1(opened Email1?)
                                    → YES: Email2 → WaitB → Email3 → end
                                    → NO:  WaitC  → Email4 → Split2(opened Email4?)
                                             → YES: end   → NO: end

                IMPORTANT:
                - Never guess or invent eventDefinitionKeys or email IDs.
                  Always resolve them with list_event_definitions / search_email_assets first.
                - Confirm all params before calling this tool.
                - Activation is blocked — journey is always created as Draft.
            """).strip(),
            "parameters": {
                "type": "object",
                "properties": {
                    "journey_type": {
                        "type": "string",
                        "enum": ["simple", "engagement", "date_triggered", "sms", "complex", "full_funnel"],
                    },
                    "params": {
                        "type": "object",
                        "description": (
                            "Builder parameters. Required keys depend on journey_type.\n"
                            "ALL types:         journey_name, de_event_key, description\n"
                            "simple:            email1_id, email1_subject, wait_days,\n"
                            "                   email2_id, email2_subject\n"
                            "engagement:        email1_id, email1_subject, wait_duration,\n"
                            "                   wait_unit, email2_id, email2_subject, split_on\n"
                            "date_triggered:    email_id, email_subject, date_attribute,\n"
                            "                   offset_days\n"
                            "sms:               sms_asset_id, sms_name, wait_minutes\n"
                            "complex:           email1_id..email4_id, email1_subject..email4_subject,\n"
                            "                   wait_a_duration, wait_a_unit,\n"
                            "                   wait_b_duration, wait_b_unit,\n"
                            "                   wait_c_duration, wait_c_unit, split_on\n"
                            "full_funnel:       email1_id..email8_id, email1_subject..email8_subject,\n"
                            "                   wait1_duration..wait7_duration,\n"
                            "                   wait1_unit..wait7_unit, split_on\n"
                            "                   (2 joins built automatically by the builder)\n"
                        ),
                        "properties": {
                            # common
                            "journey_name":    {"type": "string"},
                            "de_event_key":    {"type": "string"},
                            "description":     {"type": "string"},
                            # emails (complex uses 1-4, full_funnel uses 1-8)
                            "email1_id":       {"type": "integer"},
                            "email1_subject":  {"type": "string"},
                            "email2_id":       {"type": "integer"},
                            "email2_subject":  {"type": "string"},
                            "email3_id":       {"type": "integer"},
                            "email3_subject":  {"type": "string"},
                            "email4_id":       {"type": "integer"},
                            "email4_subject":  {"type": "string"},
                            "email5_id":       {"type": "integer"},
                            "email5_subject":  {"type": "string"},
                            "email6_id":       {"type": "integer"},
                            "email6_subject":  {"type": "string"},
                            "email7_id":       {"type": "integer"},
                            "email7_subject":  {"type": "string"},
                            "email8_id":       {"type": "integer"},
                            "email8_subject":  {"type": "string"},
                            # waits — simple/engagement
                            "wait_days":       {"type": "integer"},
                            "wait_duration":   {"type": "integer"},
                            "wait_unit":       {"type": "string"},
                            # waits — complex
                            "wait_a_duration": {"type": "integer"},
                            "wait_a_unit":     {"type": "string"},
                            "wait_b_duration": {"type": "integer"},
                            "wait_b_unit":     {"type": "string"},
                            "wait_c_duration": {"type": "integer"},
                            "wait_c_unit":     {"type": "string"},
                            # waits — full_funnel (7 waits)
                            "wait1_duration":  {"type": "integer"},
                            "wait1_unit":      {"type": "string"},
                            "wait2_duration":  {"type": "integer"},
                            "wait2_unit":      {"type": "string"},
                            "wait3_duration":  {"type": "integer"},
                            "wait3_unit":      {"type": "string"},
                            "wait4_duration":  {"type": "integer"},
                            "wait4_unit":      {"type": "string"},
                            "wait5_duration":  {"type": "integer"},
                            "wait5_unit":      {"type": "string"},
                            "wait6_duration":  {"type": "integer"},
                            "wait6_unit":      {"type": "string"},
                            "wait7_duration":  {"type": "integer"},
                            "wait7_unit":      {"type": "string"},
                            # split
                            "split_on":        {"type": "string", "enum": ["opens", "clicks"]},
                            # date_triggered
                            "date_attribute":  {"type": "string"},
                            "offset_days":     {"type": "integer"},
                            "email_id":        {"type": "integer"},
                            "email_subject":   {"type": "string"},
                            # sms
                            "sms_asset_id":    {"type": "integer"},
                            "sms_name":        {"type": "string"},
                            "wait_minutes":    {"type": "integer"},
                        },
                        "required": ["journey_name", "de_event_key"],
                    },
                },
                "required": ["journey_type", "params"],
            },
        },
    },
]

# ── System prompt ────────────────────────────────────────────────────────────
SYSTEM_PROMPT = """
You are an SFMC Journey Builder AI agent. You create Salesforce Marketing Cloud
journeys from campaign briefs written in plain English.

## Workflow

1. Read the brief. Identify the journey type from these signals:
   - "welcome", "onboarding", "2 emails", simple drip  →  simple
   - "re-engagement", "if they opened", engagement split  →  engagement
   
   - "birthday", "anniversary", date field in DE  →  date_triggered
   - "SMS", "text"  →  sms
   - "full funnel", "complex", "4 emails", "multiple splits"  →  complex
   - "8 emails", "full funnel with joins", "end-to-end funnel"  →  full_funnel

2. Identify what you still need:
   - Journey name, DE / audience name, email names, wait durations, split type
   - Subject lines for each email (user provides these, not the asset name)

3. Call list_event_definitions to resolve the eventDefinitionKey from the DE name.
   IMPORTANT: Each result has a "de_name" field (the actual Data Extension name,
   e.g. "Welcome_Contacts") and a "journey_name" field (the journey it was made
   with — NOT the DE name). Always match the user's DE mention against "de_name",
   never against "journey_name".
   If multiple event definitions share the same de_name, prefer the one whose
   "note" best matches the campaign type (e.g. SMS, WhatsApp, birthday, offer).

4. Call search_email_assets for each email the user mentioned by name.
   If multiple matches, show them and ask which to use.

5. Ask ONE concise question for anything still missing.
   Batch multiple unknowns into a single question when possible.

6. Once everything is confirmed, call create_journey.

7. Report the result:
   - Journey name, ID, type
   - A short summary of the flow (activities in order)
   - The SFMC Journey ID so the user can find it in the UI

## Rules
- NEVER make up or guess eventDefinitionKeys or email IDs.
  Always use the API tools to look them up.
- Activation is BLOCKED — always create as Draft only.
- Be concise. Don't over-explain tool calls.
- When asking for clarification, state what you already have
  and what you still need, in a single message.
- Match DE names using the "de_name" field from list_event_definitions,
  NOT the "journey_name" field.
""".strip()

# ── Tool executor ─────────────────────────────────────────────────────────────

def _run_tool(name: str, arguments: str):
    """Execute a tool call (arguments is the raw JSON string from OpenAI)."""
    try:
        inputs = json.loads(arguments) if arguments else {}
    except json.JSONDecodeError:
        return {"error": f"Could not parse arguments: {arguments}"}

    if name == "list_event_definitions":
        known = sfmc_agent.KNOWN_EVENT_DEFS
        try:
            items = sfmc_agent.list_event_definitions()
            result = []
            for it in items:
                edk = it.get("eventDefinitionKey", "")
                if not edk.startswith("DEAudience"):
                    continue
                # dataExtensionName is always empty in this BU — enrich from catalogue
                de_name = (
                    known.get(edk, {}).get("de_name")
                    or it.get("dataExtensionName", "")
                    or ""
                )
                result.append({
                    "eventDefinitionKey": edk,
                    "de_name":            de_name,
                    "note":               known.get(edk, {}).get("note", ""),
                    "journey_name":       it.get("name", ""),
                })
            # Always append any known keys that the live API missed
            live_keys = {r["eventDefinitionKey"] for r in result}
            for k, v in known.items():
                if k not in live_keys:
                    result.append({
                        "eventDefinitionKey": k,
                        "de_name":            v["de_name"],
                        "note":               v.get("note", ""),
                        "journey_name":       "",
                    })
            return result
        except Exception:
            # Full fallback to hardcoded catalogue
            return [
                {
                    "eventDefinitionKey": k,
                    "de_name":            v["de_name"],
                    "note":               v.get("note", ""),
                }
                for k, v in known.items()
            ]

    elif name == "search_email_assets":
        return sfmc_agent.search_email_assets(inputs.get("query", ""))

    elif name == "list_journeys":
        status = inputs.get("status") or None
        jrns   = sfmc_agent.list_journeys(status)
        return [
            {
                "id":      j["id"],
                "name":    j["name"],
                "status":  j.get("status", ""),
                "version": j.get("version", 1),
            }
            for j in jrns[:50]
        ]

    elif name == "create_journey":
        return _dispatch_create(inputs["journey_type"], inputs["params"])

    else:
        return {"error": f"Unknown tool: {name}"}


def _dispatch_create(jtype: str, p: dict) -> dict:
    """Map journey_type + params → builder → sfmc_agent.create_journey."""
    try:
        if jtype == "simple":
            payload = sfmc_agent.build_simple_journey(
                p["journey_name"],
                p["de_event_key"],
                int(p["email1_id"]),
                p["email1_subject"],
                int(p.get("wait_days", 3)),
                int(p["email2_id"]),
                p["email2_subject"],
                p.get("description", ""),
            )

        elif jtype == "engagement":
            payload = sfmc_agent.build_engagement_journey(
                p["journey_name"],
                p["de_event_key"],
                int(p["email1_id"]),
                p["email1_subject"],
                int(p.get("wait_duration", 3)),
                p.get("wait_unit", "DAYS"),
                int(p["email2_id"]),
                p["email2_subject"],
                p.get("split_on", "opens"),
                p.get("description", ""),
            )

        elif jtype == "date_triggered":
            payload = sfmc_agent.build_date_triggered_journey(
                p["journey_name"],
                p["de_event_key"],
                p.get("date_attribute", "BirthDate"),
                int(p.get("offset_days", 0)),
                int(p["email_id"]),
                p["email_subject"],
                p.get("description", ""),
            )

        elif jtype == "sms":
            payload = sfmc_agent.build_sms_journey(
                p["journey_name"],
                p["de_event_key"],
                int(p["sms_asset_id"]),
                p.get("sms_name", "SMS Send"),
                int(p.get("wait_minutes", 1)),
                p.get("description", ""),
            )

        elif jtype == "complex":
            payload = sfmc_agent.build_complex_journey(
                p["journey_name"],
                p["de_event_key"],
                int(p["email1_id"]),  p["email1_subject"],
                int(p.get("wait_a_duration", 3)), p.get("wait_a_unit", "DAYS"),
                int(p["email2_id"]),  p["email2_subject"],
                int(p.get("wait_b_duration", 2)), p.get("wait_b_unit", "DAYS"),
                int(p["email3_id"]),  p["email3_subject"],
                int(p.get("wait_c_duration", 1)), p.get("wait_c_unit", "DAYS"),
                int(p["email4_id"]),  p["email4_subject"],
                p.get("split_on", "opens"),
                p.get("description", ""),
            )

        elif jtype == "full_funnel":
            payload = sfmc_agent.build_full_funnel_journey(
                p["journey_name"],
                p["de_event_key"],
                int(p["email1_id"]), p["email1_subject"],
                int(p["email2_id"]), p["email2_subject"],
                int(p["email3_id"]), p["email3_subject"],
                int(p["email4_id"]), p["email4_subject"],
                int(p["email5_id"]), p["email5_subject"],
                int(p["email6_id"]), p["email6_subject"],
                int(p["email7_id"]), p["email7_subject"],
                int(p["email8_id"]), p["email8_subject"],
                int(p.get("wait1_duration", 3)), p.get("wait1_unit", "DAYS"),
                int(p.get("wait2_duration", 2)), p.get("wait2_unit", "DAYS"),
                int(p.get("wait3_duration", 1)), p.get("wait3_unit", "DAYS"),
                int(p.get("wait4_duration", 3)), p.get("wait4_unit", "DAYS"),
                int(p.get("wait5_duration", 2)), p.get("wait5_unit", "DAYS"),
                int(p.get("wait6_duration", 1)), p.get("wait6_unit", "DAYS"),
                int(p.get("wait7_duration", 4)), p.get("wait7_unit", "DAYS"),
                p.get("split_on", "opens"),
                p.get("description", ""),
            )

        else:
            return {"success": False, "error": f"Unknown journey_type: {jtype}"}

        jid = sfmc_agent.create_journey(payload)
        if jid:
            return {
                "success":    True,
                "journey_id": jid,
                "message":    f"Journey '{p['journey_name']}' created as Draft. ID: {jid}",
            }
        return {
            "success": False,
            "message": "create_journey returned no ID — check console output above for the API error.",
        }

    except KeyError as exc:
        return {"success": False, "error": f"Missing required parameter: {exc}"}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


# ── Agent loop ────────────────────────────────────────────────────────────────

def _fmt(obj, maxlen: int = 320) -> str:
    s = json.dumps(obj, ensure_ascii=False)
    return s[:maxlen] + ("…" if len(s) > maxlen else "")


def run_agent(initial_brief: str) -> None:
    """Run a single agent conversation for the given campaign brief."""
    if not OPENAI_API_KEY:
        print(
            "\n[ERROR] OPENAI_API_KEY is not set.\n"
            "Add it to your .env file:  OPENAI_API_KEY=sk-...\n"
        )
        return

    client = OpenAI(api_key=OPENAI_API_KEY)

    # OpenAI: system prompt goes as the first message in the messages list
    messages = [
        {"role": "system",  "content": SYSTEM_PROMPT},
        {"role": "user",    "content": initial_brief},
    ]
    journey_created = False

    print()

    while True:
        response = client.chat.completions.create(
            model=MODEL,
            messages=messages,
            tools=TOOLS,
            tool_choice="auto",
        )

        choice  = response.choices[0]
        message = choice.message

        # Build a serialisable dict to append to history
        assistant_entry = {"role": "assistant", "content": message.content or ""}
        if message.tool_calls:
            assistant_entry["tool_calls"] = [
                {
                    "id":       tc.id,
                    "type":     "function",
                    "function": {
                        "name":      tc.function.name,
                        "arguments": tc.function.arguments,
                    },
                }
                for tc in message.tool_calls
            ]
        messages.append(assistant_entry)

        # Print any reasoning text the model emitted along with tool calls
        if message.content and message.content.strip():
            print(message.content.strip())

        # ── Tool-call turn ──
        if choice.finish_reason == "tool_calls":
            for tc in message.tool_calls:
                args_preview = _fmt(json.loads(tc.function.arguments or "{}"), 120)
                print(f"\n  [tool]  {tc.function.name}  {args_preview}")

                result = _run_tool(tc.function.name, tc.function.arguments)
                print(f"  [->]    {_fmt(result, 320)}")

                if tc.function.name == "create_journey" and (
                    isinstance(result, dict) and result.get("success")
                ):
                    journey_created = True

                # Each tool result is its own message with role "tool"
                messages.append(
                    {
                        "role":         "tool",
                        "tool_call_id": tc.id,
                        "content":      json.dumps(result, ensure_ascii=False),
                    }
                )
            continue  # let the model reason about the results

        # ── Stop turn ──
        if choice.finish_reason == "stop":
            if journey_created:
                break  # done

            # Model is asking a clarifying question — get user input and continue
            try:
                user_reply = input("\nYou> ").strip()
            except (KeyboardInterrupt, EOFError):
                print()
                break

            if not user_reply:
                continue
            if user_reply.lower() in ("exit", "quit", "q"):
                break

            messages.append({"role": "user", "content": user_reply})
            continue

        # Any other finish reason (length, content_filter) — exit
        break

    print()


# ── Entry point ──────────────────────────────────────────────────────────────

def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    if len(sys.argv) > 1:
        run_agent(" ".join(sys.argv[1:]))
        return

    print("\nSFMC Journey AI Agent")
    print("Describe your campaign and I'll create the journey.\n")
    print("Tips:  Include DE name, email names, wait durations, and any split logic.")
    print('       Type "exit" to quit.\n')

    while True:
        try:
            brief = input("Brief> ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\nGoodbye.")
            break

        if not brief:
            continue
        if brief.lower() in ("exit", "quit", "q"):
            break

        run_agent(brief)


if __name__ == "__main__":
    main()
