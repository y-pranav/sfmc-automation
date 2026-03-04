"""
sfmc_agent.py
Salesforce Marketing Cloud Journey Automation Agent

Grounded in live API exploration of the training BU (703 journeys analysed).

KEY FACTS DISCOVERED DURING API EXPLORATION
============================================
1.  TRIGGER.outcomes is ALWAYS [].
    The trigger never explicitly points to the first activity.
    SFMC treats the FIRST item in the `activities` array as the implicit entry point.

2.  Activity chain is wired solely via outcomes[].next pointers between activities.

3.  Activity key naming (enforced by SFMC UI):
      EMAILV2-1, EMAILV2-2 ...
      WAITBYDURATION-1, WAITBYDURATION-2 ...
      WAITBYATTRIBUTE-1 ...          (wait until a DE date field)
      SMSSYNC-1 ...
      WHATSAPPACTIVITY-1 ...
      ENGAGEMENTSPLITV2-1 ...        (type=ENGAGEMENTDECISION)
      MULTICRITERIADECISIONV2-1 ...

4.  IDs verified across ALL 14 published journeys:
      sendClassificationId : a1a4a630-728c-eb11-b834-f40343c97c58
      deliveryProfileId    : a0a4a630-728c-eb11-b834-f40343c97c58
      senderProfileId      : 9fa4a630-728c-eb11-b834-f40343c97c58
      publicationListId    : 13

5.  Email asset IDs available in this BU:
      49568  Welcome Contacts (generic)
      49759  Reminder_email
      49760  Event_email
      49774  Birthday_email
      49826  Offer_email
      49828  Reminder-Offer_email

6.  Event definition keys confirmed from published journeys:
      DEAudience-9c1ff1a3-...  DE=Welcome_Contacts
      DEAudience-a69cae8f-...  DE=Welcome_Contacts
      DEAudience-13838756-...  DE=3_day_offer
      DEAudience-f1b9f4fe-...  DE=Birthday_list
      DEAudience-632e7f3a-...  DE=Event_Journey
      DEAudience-33cbc83b-...  DE=SM_Mobile  (SMS)
      DEAudience-968a3254-...  DE=SM_Mobile  (WhatsApp)
      DEAudience-643d1d4c-...  DE=TEST_WA_Rea (WhatsApp)
      DEAudience-3b42f27e-...  DE=Webinar_Registrants

7.  ENGAGEMENTDECISION (ENGAGEMENTSPLITV2-N):
      refActivityCustomerKey -> watched email key
      triggeredSendId        -> use "00000000-..." on create; SFMC fills it on publish
      statsTypeId: 2=opens, 1=clicks
      outcomes[0]=Yes (engaged), outcomes[1]=No (not engaged)

8.  WAITBYATTRIBUTE: waitDuration=-N means N days BEFORE the date field.
      waitDuration=0 means on the exact date.
      uiType="WAITBYATTRIBUTE", waitType="specific" in metaData.

9.  asset/v1 emails endpoint returns 403 with these scopes. Use SOAP or known IDs.

10. categoryId 9813 confirmed reusable.
"""

import os
import sys
import time
import uuid
import json
import requests
import xml.etree.ElementTree as ET
from dotenv import load_dotenv

load_dotenv()

CLIENT_ID = os.getenv("CLIENT_ID")
CLIENT_SECRET = os.getenv("CLIENT_SECRET")
AUTH_BASE_URI = os.getenv(
    "AUTH_BASE_URI",
    "https://mcgsrccjfgfs6-17kjz1k3t6j734.auth.marketingcloudapis.com/",
).rstrip("/")
REST_BASE_URI = os.getenv(
    "REST_BASE_URI",
    "https://mcgsrccjfgfs6-17kjz1k3t6j734.rest.marketingcloudapis.com/",
).rstrip("/")
SOAP_BASE_URI = os.getenv(
    "SOAP_BASE_URI",
    "https://mcgsrccjfgfs6-17kjz1k3t6j734.soap.marketingcloudapis.com/",
).rstrip("/")

# All IDs verified from the 14 published journeys in this training BU
DEFAULTS = {
    "sendClassificationId": "a1a4a630-728c-eb11-b834-f40343c97c58",
    "deliveryProfileId":    "a0a4a630-728c-eb11-b834-f40343c97c58",
    "senderProfileId":      "9fa4a630-728c-eb11-b834-f40343c97c58",
    "publicationListId":    13,
    "categoryId":           9813,
    "timeZone":             "India Standard Time",
}

# Known event definition keys confirmed from published journeys
KNOWN_EVENT_DEFS = {
    "DEAudience-9c1ff1a3-4f92-723b-d54d-d18be2c3b44e": {
        "de_name": "Welcome_Contacts",
        "de_id":   "ab5214f8-b760-f011-a5c3-5cba2c866688",
        "note":    "Reminder email_G + 3-day special offer",
    },
    "DEAudience-a69cae8f-31c9-d00b-78d6-e74ce580a802": {
        "de_name": "Welcome_Contacts",
        "de_id":   "ab5214f8-b760-f011-a5c3-5cba2c866688",
        "note":    "3-day special offer",
    },
    "DEAudience-13838756-7456-01d1-ddab-285627bdcec4": {
        "de_name": "3_day_offer",
        "de_id":   "7a7a650d-e563-f011-a5c3-5cba2c866688",
        "note":    "Offer_Journey",
    },
    "DEAudience-f1b9f4fe-45ca-b5d9-fef7-2423f8c7b94e": {
        "de_name": "Birthday_list",
        "de_id":   "a56a522c-a563-f011-a5c3-5cba2c866688",
        "note":    "Birthday_Journey — has Birthday date attribute",
    },
    "DEAudience-632e7f3a-8816-6318-e428-853781e510f6": {
        "de_name": "Event_Journey",
        "de_id":   "7ea9be06-1063-f011-a5c3-5cba2c866688",
        "note":    "Event_reminder_Journey — has Event_date attribute",
    },
    "DEAudience-33cbc83b-d60f-f398-73b5-b4b4ab2af134": {
        "de_name": "SM_Mobile",
        "de_id":   "4cb664e8-ab42-f011-a5c3-5cba2c866688",
        "note":    "SMS journeys — has Mobile field",
    },
    "DEAudience-968a3254-daae-4ac3-f302-3a8f6d6a610f": {
        "de_name": "SM_Mobile",
        "de_id":   "4cb664e8-ab42-f011-a5c3-5cba2c866688",
        "note":    "WhatsApp journeys (same DE as SMS)",
    },
    "DEAudience-643d1d4c-3b09-638e-0cf0-23f71c8f70d1": {
        "de_name": "TEST_WA_Rea",
        "de_id":   "7c646dc2-9135-f011-a5c3-5cba2c866688",
        "note":    "Test_Wa_Rea WhatsApp — has Mobile field",
    },
    "DEAudience-3b42f27e-4005-4d04-2544-eee259d86c6f": {
        "de_name": "Webinar_Registrants",
        "de_id":   "0e6c9ada-73cf-eb11-b83c-f40343c97a68",
        "note":    "Template_PostWebinar (draft reference template)",
    },
}

KNOWN_EMAILS = {
    49568: "Welcome Contacts (generic, used across many journeys)",
    49759: "Reminder_email — 'Reminder - Event'",
    49760: "Event_email — 'Event happening today'",
    49774: "Birthday_email — 'Happy Birthday %%Name%%'",
    49826: "Offer_email — 'Limited Time Offer: 20% Off!'",
    49828: "Reminder-Offer_email — 'Limited Time Offer: 20% Off!'",
}

SMS_DEFAULTS = {
    "applicationExtensionKey": "jb-mobile-connect-send-sms-sync",
    "codeId":    "Wjg1TzdwYV9SMEs5RXNXWGF6VkFZZzo4MTow",
    "keywordId": "cjdrcXZBeDY3RXl4Q1VYVFJ4TmtmQTo4Njow",
    "fromName":  "447860092910",
}

WHATSAPP_DEFAULTS = {
    "applicationExtensionKey": "942563c0-ad14-49ad-87e2-bd2a61c6d7d0",
    "channelId":               "34692873769",
    "applicationId":           "670895912768381",
    "templateName":            "test_drini_whatsapp",
    "templateLanguage":        "EN",
}

# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

_token_cache = {"access_token": None, "expires_at": 0, "rest_url": None}


def get_access_token():
    now = time.time()
    if _token_cache["access_token"] and now < _token_cache["expires_at"] - 60:
        return _token_cache["access_token"]
    if not CLIENT_ID or not CLIENT_SECRET:
        raise EnvironmentError("Set CLIENT_ID and CLIENT_SECRET in .env")
    resp = requests.post(
        f"{AUTH_BASE_URI}/v2/token",
        json={"grant_type": "client_credentials",
              "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET},
        timeout=30,
    )
    _raise_for_status(resp, "Authentication failed")
    data = resp.json()
    _token_cache["access_token"] = data["access_token"]
    _token_cache["expires_at"]   = now + data.get("expires_in", 1080)
    _token_cache["rest_url"]     = data.get("rest_instance_url", REST_BASE_URI).rstrip("/")
    print(f"[Auth] Token acquired. Expires in {data.get('expires_in', 1080)} s.\n")
    return _token_cache["access_token"]


def _headers():
    return {"Authorization": f"Bearer {get_access_token()}", "Content-Type": "application/json"}


def _url(path):
    base = (_token_cache["rest_url"] or REST_BASE_URI).rstrip("/")
    return f"{base}/{path.lstrip('/')}"


def _raise_for_status(resp, context="API error"):
    if not resp.ok:
        try:
            body = json.dumps(resp.json(), indent=2)
        except Exception:
            body = resp.text
        raise RuntimeError(f"{context} — HTTP {resp.status_code}\n{body}")


# ---------------------------------------------------------------------------
# SOAP helper
# ---------------------------------------------------------------------------

_SOAP_NS = {"ns": "http://exacttarget.com/wsdl/partnerAPI"}


def _soap_retrieve(object_type, props):
    token = get_access_token()
    envelope = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"'
        ' xmlns:a="http://schemas.xmlsoap.org/ws/2004/08/addressing">'
        "<s:Header>"
        '<a:Action s:mustUnderstand="1">Retrieve</a:Action>'
        f'<a:To s:mustUnderstand="1">{SOAP_BASE_URI}/Service.asmx</a:To>'
        f'<fueloauth xmlns="http://exacttarget.com">{token}</fueloauth>'
        "</s:Header><s:Body>"
        '<RetrieveRequestMsg xmlns="http://exacttarget.com/wsdl/partnerAPI">'
        "<RetrieveRequest>"
        f"<ObjectType>{object_type}</ObjectType>"
        + "".join(f"<Properties>{p}</Properties>" for p in props)
        + "</RetrieveRequest></RetrieveRequestMsg></s:Body></s:Envelope>"
    )
    resp = requests.post(
        f"{SOAP_BASE_URI}/Service.asmx",
        data=envelope.encode("utf-8"),
        headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": "Retrieve"},
        timeout=60,
    )
    _raise_for_status(resp, f"SOAP Retrieve({object_type}) failed")
    root = ET.fromstring(resp.text)
    return root.findall(".//ns:Results", _SOAP_NS)


def _gtext(el, tag):
    node = el.find(f"ns:{tag}", _SOAP_NS)
    return node.text if node is not None else ""


# ---------------------------------------------------------------------------
# Journey functions
# ---------------------------------------------------------------------------

def list_journeys(status=None):
    """GET all journeys. Optional status: 'Draft'|'Published'|'Stopped'"""
    journeys, page = [], 1
    while True:
        params = {"$page": page, "$pageSize": 100}
        if status:
            params["status"] = status
        resp = requests.get(_url("interaction/v1/interactions"),
                            headers=_headers(), params=params, timeout=30)
        _raise_for_status(resp, "list_journeys failed")
        data  = resp.json()
        items = data.get("items", [])
        journeys.extend(items)
        if len(journeys) >= data.get("count", 0) or not items:
            break
        page += 1
    return journeys


def get_journey(journey_id):
    """GET full journey definition by ID."""
    resp = requests.get(_url(f"interaction/v1/interactions/{journey_id}"),
                        headers=_headers(), timeout=30)
    _raise_for_status(resp, f"get_journey({journey_id}) failed")
    return resp.json()


def create_journey(payload):
    """
    POST new journey. Prints summary + confirmation prompt before executing.
    Returns new journey ID string, or None if cancelled.
    """
    print("\n=== CREATE JOURNEY ===")
    print(f"  Name       : {payload.get('name')}")
    print(f"  Description: {payload.get('description', '')}")
    print(f"  Entry mode : {payload.get('entryMode')}")
    print(f"  Activities :")
    for a in payload.get("activities", []):
        cfg    = a.get("configurationArguments", {})
        detail = ""
        if a["type"] == "EMAILV2":
            ts = cfg.get("triggeredSend", {})
            detail = f"emailId={ts.get('emailId')}  \"{ts.get('emailSubject','')[:40]}\""
        elif a["type"] == "WAIT":
            detail = f"{cfg.get('waitDuration')} {cfg.get('waitUnit')} ({cfg.get('uiType', cfg.get('waitType',''))})"
        elif a["type"] == "ENGAGEMENTDECISION":
            detail = f"watching={cfg.get('refActivityCustomerKey')}  statsType={cfg.get('statsTypeId')}"
        elif a["type"] == "SMSSYNC":
            detail = f"assetId={cfg.get('assetId')}"
        print(f"    [{a['type']:<22}] {a['key']:<25} {detail}")
    print()
    if input("Confirm create? [y/N]: ").strip().lower() != "y":
        print("Cancelled.\n")
        return None
    resp = requests.post(_url("interaction/v1/interactions"),
                         headers=_headers(), json=payload, timeout=60)
    _raise_for_status(resp, "create_journey failed")
    jid = resp.json().get("id")
    print(f"\n[OK] Journey created. ID: {jid}\n")
    return jid


def activate_journey(journey_id):
    """
    POST to publish a journey.
    DISABLED — activation is blocked until further notice.
    """
    print("[BLOCKED] activate_journey is currently disabled. Journeys can only be created as Drafts.\n")
    return False
    # --- activation code preserved below, uncomment when ready ---
    # print(f"\n=== ACTIVATE JOURNEY: {journey_id} ===")
    # print("  WARNING: Contacts will immediately begin flowing through the journey.")
    # if input("Confirm activate? [y/N]: ").strip().lower() != "y":
    #     print("Cancelled.\n")
    #     return False
    # resp = requests.post(_url(f"interaction/v1/interactions/{journey_id}/publish"),
    #                      headers=_headers(), json={}, timeout=60)
    # _raise_for_status(resp, f"activate_journey({journey_id}) failed")
    # print(f"[OK] Journey {journey_id} activation requested.\n")
    # return True


# ---------------------------------------------------------------------------
# Lookup helpers
# ---------------------------------------------------------------------------

def list_event_definitions():
    """GET /interaction/v1/eventDefinitions — fetches all pages."""
    all_items = []
    page = 1
    while True:
        resp = requests.get(
            _url("interaction/v1/eventDefinitions"),
            headers=_headers(),
            params={"$pageSize": 200, "page": page},
            timeout=30,
        )
        _raise_for_status(resp, "list_event_definitions failed")
        data  = resp.json()
        items = data.get("items", [])
        all_items.extend(items)
        # Stop if this page is smaller than requested (last page)
        if len(items) < 200:
            break
        page += 1
    return all_items


def list_emails_soap():
    """List email assets via SOAP (asset/v1 returns 403 with current scopes)."""
    results = _soap_retrieve(
        "Email", ["ID", "Name", "Subject", "CustomerKey", "CategoryID", "Status"]
    )
    return [{"id": _gtext(r, "ID"), "name": _gtext(r, "Name"),
             "subject": _gtext(r, "Subject"), "customerKey": _gtext(r, "CustomerKey"),
             "categoryId": _gtext(r, "CategoryID"), "status": _gtext(r, "Status")}
            for r in results]


def search_email_assets(query: str):
    """
    Search email assets by name keyword.
    Tries SOAP first; falls back to the KNOWN_EMAILS catalogue if SOAP
    returns no results OR raises an exception.
    Returns list of {id, name, subject}.
    """
    def _known_fallback(q):
        known = [{"id": str(eid), "name": ename, "subject": ""}
                 for eid, ename in KNOWN_EMAILS.items()]
        matches = [e for e in known if q in e["name"].lower()]
        return matches if matches else known

    try:
        emails = list_emails_soap()
        if not emails:
            # SOAP returned nothing — use hardcoded catalogue
            return _known_fallback(query.strip().lower())
        q = query.strip().lower()
        matches = [e for e in emails if q in (e.get("name") or "").lower()]
        if matches:
            return matches
        # Query matched nothing — return full list so agent can reason over it
        return emails[:50]
    except Exception:
        return _known_fallback(query.strip().lower())


# ---------------------------------------------------------------------------
# Activity builders (private)
# ---------------------------------------------------------------------------

def _outcome(next_key):
    if not next_key:
        return []
    return [{"key": str(uuid.uuid4()), "next": next_key,
             "arguments": {}, "metaData": {"invalid": False}}]


def _mk_email(key, name, email_id, subject, next_key=None):
    return {
        "key": key, "name": name, "type": "EMAILV2",
        "outcomes": _outcome(next_key),
        "arguments": {},
        "configurationArguments": {
            "applicationExtensionKey": "jb-email-activity",
            "isModified": True,
            "triggeredSend": {
                "autoAddSubscribers":    True,
                "autoUpdateSubscribers": True,
                "emailId":              email_id,
                "emailSubject":         subject,
                "dynamicEmailSubject":  subject,
                "isSendLogging":        True,
                "isMultipart":          True,
                "priority":             4,
                "sendClassificationId": DEFAULTS["sendClassificationId"],
                "deliveryProfileId":    DEFAULTS["deliveryProfileId"],
                "senderProfileId":      DEFAULTS["senderProfileId"],
                "publicationListId":    DEFAULTS["publicationListId"],
                "isTrackingClicks":     True,
                "throttleOpens":  "1/1/0001 12:00:00 AM",
                "throttleCloses": "1/1/0001 12:00:00 AM",
            },
        },
        "metaData": {"isConfigured": True, "category": "message", "version": "1.0"},
    }


def _mk_wait_duration(key, name, duration, unit, next_key=None):
    """unit: DAYS | MINUTES | HOURS | WEEKS"""
    return {
        "key": key, "name": name, "type": "WAIT",
        "outcomes": _outcome(next_key),
        "arguments": {
            "waitEndDateAttributeDataBound": "",
            "waitDefinitionId":              str(uuid.uuid4()),
            "waitForEventId":                "",
            "executionMode":                 "{{Context.ExecutionMode}}",
            "startActivityKey":              "{{Context.StartActivityKey}}",
            "waitQueueId":                   "{{Context.WaitQueueId}}",
        },
        "configurationArguments": {
            "waitDuration":                   duration,
            "waitUnit":                       unit,
            "specifiedTime":                  "",
            "timeZone":                       "",
            "description":                    "",
            "waitEndDateAttributeExpression": "",
            "specificDate":                   "",
            "waitForEventKey":                "",
        },
        "metaData": {"isConfigured": True, "uiType": "WAITBYDURATION"},
    }


def _mk_wait_attribute(key, offset_days, date_attribute, next_key=None):
    """
    Wait until a date DE field.
    offset_days=0 -> on the exact date
    offset_days=-1 -> 1 day before
    """
    label = "on" if offset_days == 0 else f"{abs(offset_days)} day{'s' if abs(offset_days)>1 else ''} before"
    return {
        "key":  key,
        "name": f"{label} {date_attribute}",
        "type": "WAIT",
        "outcomes": _outcome(next_key),
        "arguments": {
            "waitEndDateAttributeDataBound": "",
            "waitDefinitionId":              str(uuid.uuid4()),
            "waitForEventId":                "",
            "executionMode":                 "{{Context.ExecutionMode}}",
            "startActivityKey":              "{{Context.StartActivityKey}}",
            "waitQueueId":                   "{{Context.WaitQueueId}}",
        },
        "configurationArguments": {
            "waitDuration":                   offset_days,
            "waitUnit":                       "DAYS",
            "timeZone":                       DEFAULTS["timeZone"],
            "waitAttribute":                  date_attribute,
            "specifiedTime":                  "09:00",
            "waitEndDateAttributeExpression": "",
            "specificDate":                   "",
            "waitForEventKey":                "",
        },
        "metaData": {"isConfigured": True, "waitType": "specific", "uiType": "WAITBYATTRIBUTE"},
    }


def _mk_engagement_split(key, name, watched_email_key,
                          stats_type=2, yes_next=None, no_next=None):
    """
    ENGAGEMENTDECISION (key prefix ENGAGEMENTSPLITV2).
    stats_type: 2=opens, 1=clicks
    outcomes[0]=Yes(engaged), outcomes[1]=No(not engaged)

    CRITICAL (verified from published journeys):
      - outcome keys must be the fixed strings "branchResult-1" / "branchResult-2"
      - arguments.when=true/false is what SFMC reads to label Yes vs No in canvas
      - "next" key should be omitted entirely on terminal (end-of-branch) outcomes
    """
    yes_outcome = {
        "key":       "branchResult-1",
        "arguments": {"when": True},
        "metaData":  {"label": "Yes", "invalid": False},
    }
    if yes_next:
        yes_outcome["next"] = yes_next

    no_outcome = {
        "key":       "branchResult-2",
        "arguments": {"when": False},
        "metaData":  {"label": "No", "invalid": False},
    }
    if no_next:
        no_outcome["next"] = no_next

    return {
        "key": key, "name": name, "type": "ENGAGEMENTDECISION",
        "outcomes": [yes_outcome, no_outcome],
        "arguments": {},
        "configurationArguments": {
            "engagementUrls": {"urls": []},
            "statsTypeId":    stats_type,
            "refActivityCustomerKey": watched_email_key,
            "triggeredSendId": "00000000-0000-0000-0000-000000000000",
            "statsUrlId": 0,
        },
        "metaData": {"isConfigured": True, "category": "flow"},
    }


def _mk_trigger(de_event_key):
    """
    Journey entry trigger.
    CRITICAL: outcomes=[] always — verified from all 14 published journeys.
    SFMC treats activities[0] as the implicit entry point.
    """
    return {
        "key":  "TRIGGER",
        "name": "TRIGGER",
        "type": "EmailAudience",
        "outcomes": [],
        "arguments": {},
        "configurationArguments": {
            "schemaVersionId": 0,
            "criteria": "",
            "filterDefinitionId": "00000000-0000-0000-0000-000000000000",
        },
        "metaData": {
            "eventDefinitionKey":    de_event_key,
            "chainType":             "None",
            "configurationRequired": False,
            "iconUrl":               "/images/icon-data-extension.svg",
            "title":                 "Data Extension",
            "entrySourceGroupConfigUrl": "jb:///data/entry/audience/entrysourcegroupconfig.json",
        },
    }


def _shell(name, de_event_key, activities, description="", entry_mode="MultipleEntries"):
    """
    Assemble a full journey POST payload.
    activities[0] is the implicit entry point — order matters.
    entry_mode: MultipleEntries | SingleEntryAcrossAllVersions | OnceAndDone
    """
    email_ref = "{{" + f'Event.{de_event_key}."EMAIL"' + "}}"
    return {
        "key":                str(uuid.uuid4()),   # required by SFMC API (errorcode 121040)
        "name":               name,
        "description":        description,
        "workflowApiVersion": 1.0,
        "definitionType":     "Multistep",
        "executionMode":      "Production",
        "categoryId":         DEFAULTS["categoryId"],
        "entryMode":          entry_mode,
        "defaults": {
            "email": [email_ref],
            "properties": {"analyticsTracking": {"enabled": False}},
        },
        "triggers":   [_mk_trigger(de_event_key)],
        "activities": activities,
        "goals":      [],
        "exits":      [],
        "notifiers":  [],
    }


# ---------------------------------------------------------------------------
# Journey pattern builders (public)
# ---------------------------------------------------------------------------

def build_simple_journey(journey_name, de_event_key,
                          email1_id, email1_subject,
                          wait_days,
                          email2_id, email2_subject,
                          description=""):
    """
    Pattern: Entry → Email 1 → Wait(N days) → Email 2 → End
    activities[0]=Email1 is the implicit entry step.
    """
    e1   = _mk_email("EMAILV2-1", email1_subject, email1_id, email1_subject,
                     next_key="WAITBYDURATION-1")
    w1   = _mk_wait_duration("WAITBYDURATION-1",
                             f"{wait_days} day{'s' if wait_days != 1 else ''}",
                             wait_days, "DAYS", next_key="EMAILV2-2")
    e2   = _mk_email("EMAILV2-2", email2_subject, email2_id, email2_subject)
    return _shell(journey_name, de_event_key, [e1, w1, e2], description)


def build_engagement_journey(journey_name, de_event_key,
                              email1_id, email1_subject,
                              wait_duration, wait_unit,
                              email2_id, email2_subject,
                              split_on="opens", description=""):
    """
    Pattern: Entry → Email 1 → Wait → EngagementSplit
                                         Yes(engaged)  → End
                                         No(not engaged) → Email 2 → End

    Mirrors Offer_Journey, 3-day special offer, Reminder email_G in this BU.
    split_on: 'opens' (statsTypeId=2) or 'clicks' (statsTypeId=1)
    """
    stats_type = 2 if split_on == "opens" else 1
    e1 = _mk_email("EMAILV2-1", email1_subject, email1_id, email1_subject,
                   next_key="WAITBYDURATION-1")
    w1 = _mk_wait_duration("WAITBYDURATION-1",
                           f"{wait_duration} {wait_unit.lower()}",
                           wait_duration, wait_unit,
                           next_key="ENGAGEMENTSPLITV2-1")
    split = _mk_engagement_split(
        "ENGAGEMENTSPLITV2-1",
        f"{'Open' if split_on=='opens' else 'Click'} {email1_subject[:30]}",
        "EMAILV2-1", stats_type,
        yes_next=None, no_next="EMAILV2-2",
    )
    e2 = _mk_email("EMAILV2-2", email2_subject, email2_id, email2_subject)
    return _shell(journey_name, de_event_key, [e1, w1, split, e2], description)


def build_date_triggered_journey(journey_name, de_event_key,
                                  date_attribute, offset_days,
                                  email_id, email_subject,
                                  description=""):
    """
    Pattern: Entry → WaitUntil(date_attribute + offset) → Email → End

    offset_days=0  -> send on the exact date  (Birthday_Journey pattern)
    offset_days=-1 -> send 1 day before       (Event_reminder_Journey pattern)

    Use DEAudience-f1b9f4fe (Birthday_list) or DEAudience-632e7f3a (Event_Journey).
    """
    w = _mk_wait_attribute("WAITBYATTRIBUTE-1", offset_days, date_attribute,
                           next_key="EMAILV2-1")
    e = _mk_email("EMAILV2-1", email_subject, email_id, email_subject)
    return _shell(journey_name, de_event_key, [w, e], description)


def build_sms_journey(journey_name, de_event_key,
                       sms_asset_id, sms_name,
                       wait_minutes=1, description=""):
    """
    Pattern: Entry(mobile DE) → SMS → Wait → End
    Mirrors HUB_SMS SAMPLE. Use SM_Mobile DE (DEAudience-33cbc83b-...).
    """
    sms = {
        "key": "SMSSYNC-1", "name": sms_name, "type": "SMSSYNC",
        "outcomes": _outcome("WAITBYDURATION-1"),
        "arguments": {},
        "configurationArguments": {
            "applicationExtensionKey": SMS_DEFAULTS["applicationExtensionKey"],
            "applicationExtensionId":  "00000000-0000-0000-0000-000000000000",
            "messageId":   "",
            "keywordId":   SMS_DEFAULTS["keywordId"],
            "isOptIn":     True,
            "honorBlackoutWindowEnum": 0,
            "mobileBlackoutWindowStartTime": "",
            "mobileBlackoutWindowEndTime":   "",
            "isUsingDEAttributesForPersonalization": True,
            "assetId":     sms_asset_id,
            "codeId":      SMS_DEFAULTS["codeId"],
            "fromName":    SMS_DEFAULTS["fromName"],
            "isFromNameCertificationAccepted": False,
            "nextKeywordId": "",
            "campaignId":  0,
            "reportingId": "",
            "isConcatenate": False,
            "googleCampaignName": "",
            "shortLinks": {"ShortLinks": []},
        },
        "metaData": {"isConfigured": True, "category": "message"},
    }
    w = _mk_wait_duration(
        "WAITBYDURATION-1",
        f"{wait_minutes} minute{'s' if wait_minutes != 1 else ''}",
        wait_minutes, "MINUTES",
    )
    return _shell(journey_name, de_event_key, [sms, w], description)


def build_complex_journey(journey_name, de_event_key,
                           email1_id, email1_subject,
                           wait_a_duration, wait_a_unit,
                           email2_id, email2_subject,
                           wait_b_duration, wait_b_unit,
                           email3_id, email3_subject,
                           wait_c_duration, wait_c_unit,
                           email4_id, email4_subject,
                           split_on="opens", description=""):
    """
    Complex campaign — 4 emails, 3 waits, 2 engagement splits, 9 activities total.

    NOTE: SFMC Journey Builder has no native join/merge activity.
          Once a branch splits, the paths remain independent.

    Flow:
      Entry
        └─ Email1 (EMAILV2-1)                ← activities[0], implicit entry
              └─ WaitA (WAITBYDURATION-1)
                    └─ Split1 (ENGAGEMENTSPLITV2-1)  opened Email1?
                          ├─ YES ─ Email2 (EMAILV2-2)
                          │           └─ WaitB (WAITBYDURATION-2)
                          │                 └─ Email3 (EMAILV2-3)  → End
                          └─ NO  ─ WaitC (WAITBYDURATION-3)
                                        └─ Email4 (EMAILV2-4)
                                              └─ Split2 (ENGAGEMENTSPLITV2-2)  opened Email4?
                                                    ├─ YES → End
                                                    └─ NO  → End

    split_on: 'opens' (statsTypeId=2) or 'clicks' (statsTypeId=1)
    """
    stats_type  = 2 if split_on == "opens" else 1
    split_label = "Open" if split_on == "opens" else "Click"

    # ---- YES branch: Email2 → WaitB → Email3 ----
    e3     = _mk_email("EMAILV2-3", email3_subject, email3_id, email3_subject)
    w_b    = _mk_wait_duration("WAITBYDURATION-2",
                               f"{wait_b_duration} {wait_b_unit.lower()}",
                               wait_b_duration, wait_b_unit,
                               next_key="EMAILV2-3")
    e2     = _mk_email("EMAILV2-2", email2_subject, email2_id, email2_subject,
                       next_key="WAITBYDURATION-2")

    # ---- NO branch: WaitC → Email4 → Split2 ----
    split2 = _mk_engagement_split(
        "ENGAGEMENTSPLITV2-2",
        f"{split_label} {email4_subject[:30]}",
        "EMAILV2-4", stats_type,
        yes_next=None, no_next=None,
    )
    e4     = _mk_email("EMAILV2-4", email4_subject, email4_id, email4_subject,
                       next_key="ENGAGEMENTSPLITV2-2")
    w_c    = _mk_wait_duration("WAITBYDURATION-3",
                               f"{wait_c_duration} {wait_c_unit.lower()}",
                               wait_c_duration, wait_c_unit,
                               next_key="EMAILV2-4")

    # ---- Top-level split ----
    split1 = _mk_engagement_split(
        "ENGAGEMENTSPLITV2-1",
        f"{split_label} {email1_subject[:30]}",
        "EMAILV2-1", stats_type,
        yes_next="EMAILV2-2", no_next="WAITBYDURATION-3",
    )

    # ---- Entry arm ----
    w_a    = _mk_wait_duration("WAITBYDURATION-1",
                               f"{wait_a_duration} {wait_a_unit.lower()}",
                               wait_a_duration, wait_a_unit,
                               next_key="ENGAGEMENTSPLITV2-1")
    e1     = _mk_email("EMAILV2-1", email1_subject, email1_id, email1_subject,
                       next_key="WAITBYDURATION-1")

    # activities[0] = e1 is the implicit entry point
    activities = [e1, w_a, split1, e2, w_b, e3, w_c, e4, split2]
    return _shell(journey_name, de_event_key, activities, description)


def build_full_funnel_journey(
    journey_name, de_event_key,
    # 8 emails
    email1_id, email1_subject,
    email2_id, email2_subject,
    email3_id, email3_subject,
    email4_id, email4_subject,
    email5_id, email5_subject,
    email6_id, email6_subject,
    email7_id, email7_subject,
    email8_id, email8_subject,
    # 7 waits
    wait1_duration, wait1_unit,
    wait2_duration, wait2_unit,
    wait3_duration, wait3_unit,
    wait4_duration, wait4_unit,
    wait5_duration, wait5_unit,
    wait6_duration, wait6_unit,
    wait7_duration, wait7_unit,
    split_on="opens",
    description="",
):
    """
    Full-funnel journey — 8 emails, 7 waits, 2 engagement splits, 2 joins.
    17 activities total.

    A 'join' in SFMC is a convention: two activities pointing to the same
    next activity key. SFMC Journey Builder renders it as a visual join.
    Email3 and Email6 are the two join points here.

    Flow:
      Entry
        └─ Email1 (initial outreach)              ← activities[0], implicit entry
              └─ Wait1
                    └─ Split1  (opened Email1?)
                          ├─ YES ─ Email2 (engaged follow-up)
                          │           └─ Wait2 ──────────────────────────────┐
                          └─ NO  ─ Email4 (re-engagement nudge)              │ JOIN 1
                                        └─ Wait3 ─────────────────────────── ┘
                                                   ▼
                                              Email3  (join point — nurture / value send)
                                                   └─ Wait4
                                                         └─ Split2  (opened Email3?)
                                                               ├─ YES ─ Email5 (case study / proof)
                                                               │           └─ Wait5 ──────────────┐
                                                               └─ NO  ─ Wait6                     │ JOIN 2
                                                                             └─ Email7 (last       │
                                                                                chance offer) ─────┘
                                                                                           ▼
                                                                                    Email6  (join point — final CTA)
                                                                                           └─ Wait7
                                                                                                 └─ Email8 (close / thank you)
                                                                                                       └─ End
    """
    stats_type  = 2 if split_on == "opens" else 1
    split_label = "Open" if split_on == "opens" else "Click"

    # ── Tail: Email8 (no next) ──────────────────────────────────────────────
    e8 = _mk_email("EMAILV2-8", email8_subject, email8_id, email8_subject)

    w7 = _mk_wait_duration(
        "WAITBYDURATION-7",
        f"{wait7_duration} {wait7_unit.lower()}",
        wait7_duration, wait7_unit,
        next_key="EMAILV2-8",
    )

    # ── JOIN POINT 2: Email6 → Wait7 → Email8 ───────────────────────────────
    # Email6 is pointed to by both Wait5 (YES branch) and Email7 (NO branch)
    e6 = _mk_email("EMAILV2-6", email6_subject, email6_id, email6_subject,
                   next_key="WAITBYDURATION-7")

    # YES branch of Split2: Email5 → Wait5 → Email6 (join 2)
    w5 = _mk_wait_duration(
        "WAITBYDURATION-5",
        f"{wait5_duration} {wait5_unit.lower()}",
        wait5_duration, wait5_unit,
        next_key="EMAILV2-6",
    )
    e5 = _mk_email("EMAILV2-5", email5_subject, email5_id, email5_subject,
                   next_key="WAITBYDURATION-5")

    # NO branch of Split2: Wait6 → Email7 → Email6 (join 2)
    e7 = _mk_email("EMAILV2-7", email7_subject, email7_id, email7_subject,
                   next_key="EMAILV2-6")
    w6 = _mk_wait_duration(
        "WAITBYDURATION-6",
        f"{wait6_duration} {wait6_unit.lower()}",
        wait6_duration, wait6_unit,
        next_key="EMAILV2-7",
    )

    # ── Split2 ──────────────────────────────────────────────────────────────
    split2 = _mk_engagement_split(
        "ENGAGEMENTSPLITV2-2",
        f"{split_label} {email3_subject[:30]}",
        "EMAILV2-3", stats_type,
        yes_next="EMAILV2-5", no_next="WAITBYDURATION-6",
    )

    w4 = _mk_wait_duration(
        "WAITBYDURATION-4",
        f"{wait4_duration} {wait4_unit.lower()}",
        wait4_duration, wait4_unit,
        next_key="ENGAGEMENTSPLITV2-2",
    )

    # ── JOIN POINT 1: Email3 → Wait4 → Split2 ───────────────────────────────
    # Email3 is pointed to by both Wait2 (YES branch) and Wait3 (NO branch)
    e3 = _mk_email("EMAILV2-3", email3_subject, email3_id, email3_subject,
                   next_key="WAITBYDURATION-4")

    # YES branch of Split1: Email2 → Wait2 → Email3 (join 1)
    w2 = _mk_wait_duration(
        "WAITBYDURATION-2",
        f"{wait2_duration} {wait2_unit.lower()}",
        wait2_duration, wait2_unit,
        next_key="EMAILV2-3",
    )
    e2 = _mk_email("EMAILV2-2", email2_subject, email2_id, email2_subject,
                   next_key="WAITBYDURATION-2")

    # NO branch of Split1: Email4 → Wait3 → Email3 (join 1)
    w3 = _mk_wait_duration(
        "WAITBYDURATION-3",
        f"{wait3_duration} {wait3_unit.lower()}",
        wait3_duration, wait3_unit,
        next_key="EMAILV2-3",
    )
    e4 = _mk_email("EMAILV2-4", email4_subject, email4_id, email4_subject,
                   next_key="WAITBYDURATION-3")

    # ── Split1 ──────────────────────────────────────────────────────────────
    split1 = _mk_engagement_split(
        "ENGAGEMENTSPLITV2-1",
        f"{split_label} {email1_subject[:30]}",
        "EMAILV2-1", stats_type,
        yes_next="EMAILV2-2", no_next="EMAILV2-4",
    )

    # ── Entry arm ───────────────────────────────────────────────────────────
    w1 = _mk_wait_duration(
        "WAITBYDURATION-1",
        f"{wait1_duration} {wait1_unit.lower()}",
        wait1_duration, wait1_unit,
        next_key="ENGAGEMENTSPLITV2-1",
    )
    e1 = _mk_email("EMAILV2-1", email1_subject, email1_id, email1_subject,
                   next_key="WAITBYDURATION-1")

    # activities[0] = e1 (implicit entry point)
    # Join points e3 and e6 each appear ONCE in this list despite being the
    # target of two different activities — that is what constitutes an SFMC join.
    activities = [
        e1, w1, split1,
        e2, w2,          # YES branch of split1
        e4, w3,          # NO branch of split1
        e3, w4, split2,  # join 1 + second split
        e5, w5,          # YES branch of split2
        w6, e7,          # NO branch of split2
        e6, w7, e8,      # join 2 + tail
    ]
    return _shell(journey_name, de_event_key, activities, description)


# ---------------------------------------------------------------------------
# Print helpers
# ---------------------------------------------------------------------------

def _print_journey_list(journeys):
    if not journeys:
        print("  (no journeys found)\n")
        return
    print(f"\n{'ID':<38}  {'Status':<12}  Name")
    print("-" * 80)
    for j in journeys:
        print(f"{j.get('id',''):<38}  {j.get('status',''):<12}  {j.get('name','')}")
    print(f"\nTotal: {len(journeys)}\n")


def _print_event_defs():
    print("\n=== Known Event Definitions (confirmed from training BU) ===")
    print(f"\n{'eventDefinitionKey':<55}  {'DE Name':<28}  Note")
    print("-" * 110)
    for key, info in KNOWN_EVENT_DEFS.items():
        print(f"{key:<55}  {info['de_name']:<28}  {info['note']}")
    print()


def _print_known_emails():
    print("\n=== Known Email Asset IDs (from published journeys) ===")
    print(f"\n{'ID':<8}  Description")
    print("-" * 70)
    for eid, desc in KNOWN_EMAILS.items():
        print(f"{eid:<8}  {desc}")
    print()


def _print_journey_chain(journey):
    acts    = {a["key"]: a for a in journey.get("activities", [])}
    trg     = journey.get("triggers", [{}])[0]
    evt_key = trg.get("metaData", {}).get("eventDefinitionKey", "")
    de_info = KNOWN_EVENT_DEFS.get(evt_key, {})

    print(f"\n  Name       : {journey.get('name')}")
    print(f"  Status     : {journey.get('status')}")
    print(f"  Entry mode : {journey.get('entryMode')}")
    print(f"  Event key  : {evt_key}")
    print(f"  DE         : {de_info.get('de_name', '(see event-defs)')}")
    print(f"  Activities : {len(acts)}")

    visited = set()

    def dump(key, depth=0):
        if key in visited or not key:
            return
        visited.add(key)
        a = acts.get(key)
        if not a:
            return
        atype    = a.get("type", "")
        cfg      = a.get("configurationArguments", {})
        outcomes = a.get("outcomes", [])
        detail   = ""
        if atype == "EMAILV2":
            ts = cfg.get("triggeredSend", {})
            detail = f"emailId={ts.get('emailId')}  \"{ts.get('emailSubject','')[:35]}\""
        elif atype == "WAIT":
            detail = f"{cfg.get('waitDuration')} {cfg.get('waitUnit')}  [{cfg.get('uiType', cfg.get('waitType',''))}]"
        elif atype == "ENGAGEMENTDECISION":
            detail = f"watching={cfg.get('refActivityCustomerKey')}  statsType={cfg.get('statsTypeId')}"
        elif atype == "SMSSYNC":
            detail = f"assetId={cfg.get('assetId')}"
        elif atype == "WHATSAPPACTIVITY":
            detail = f"assetId={cfg.get('assetId')}  channel={cfg.get('channelId')}"
        print(f"    {'  ' * depth}[{atype}] {key}  {detail}")
        for o in outcomes:
            label = o.get("metaData", {}).get("label", "")
            nxt   = o.get("next")
            if label:
                print(f"    {'  ' * (depth+1)}--> ({label})")
            if nxt:
                dump(nxt, depth + (2 if label else 1))

    if journey.get("activities"):
        dump(journey["activities"][0]["key"])
    print()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

HELP_TEXT = """
Commands
────────────────────────────────────────────────────────────────────────────
  list [status]       List journeys. status: Draft | Published | Stopped
  get <id>            Full journey JSON
  chain <id>          Readable activity chain
  create-simple       Wizard: DE -> Email 1 -> Wait -> Email 2
  create-engagement   Wizard: Email -> Wait -> Split(opened?) -> (Yes:end | No:reminder)
  create-date         Wizard: WaitByAttribute(date) -> Email  (birthday/event)
  create-sms          Wizard: DE(mobile) -> SMS -> Wait
  create-complex      Wizard: 4 emails, 3 waits, 2 engagement splits (complex campaign)
  create-full-funnel  Wizard: 8 emails, 7 waits, 2 splits, 2 joins (full funnel)
  activate <id>       Publish a draft journey (confirmation required)
  event-defs          Show known eventDefinitionKeys + linked DEs
  emails              Show known email asset IDs
  token               Show cached token info
  help                Show this help
  exit / quit         Exit
────────────────────────────────────────────────────────────────────────────
"""


def _ask(prompt, default=""):
    val = input(f"{prompt}{f' [{default}]' if default else ''}: ").strip()
    return val or default


def _cli_create_simple():
    print("\n--- Simple Journey: DE -> Email 1 -> Wait -> Email 2 ---")
    _print_event_defs()
    _print_known_emails()
    name   = _ask("Journey name")
    de_key = _ask("eventDefinitionKey",
                  "DEAudience-9c1ff1a3-4f92-723b-d54d-d18be2c3b44e")
    e1_id  = _ask("Email 1 asset ID", "49568")
    e1_sub = _ask("Email 1 subject")
    days   = int(_ask("Wait days", "3"))
    e2_id  = _ask("Email 2 asset ID", "49568")
    e2_sub = _ask("Email 2 subject")
    desc   = _ask("Description", "")
    payload = build_simple_journey(name, de_key, int(e1_id), e1_sub,
                                   days, int(e2_id), e2_sub, desc)
    jid = create_journey(payload)
    # Activation disabled — uncomment when ready to enable publishing
    # if jid and input("Activate now? [y/N]: ").strip().lower() == "y":
    #     activate_journey(jid)


def _cli_create_engagement():
    print("\n--- Engagement Journey: Email -> Wait -> Split(opened?) ---")
    _print_event_defs()
    _print_known_emails()
    name   = _ask("Journey name")
    de_key = _ask("eventDefinitionKey",
                  "DEAudience-a69cae8f-31c9-d00b-78d6-e74ce580a802")
    e1_id  = _ask("Email 1 asset ID", "49826")
    e1_sub = _ask("Email 1 subject")
    unit   = _ask("Wait unit (DAYS/MINUTES/HOURS/WEEKS)", "DAYS").upper()
    wait   = int(_ask(f"Wait duration ({unit.lower()})", "2"))
    e2_id  = _ask("Reminder email asset ID", "49828")
    e2_sub = _ask("Reminder email subject")
    split  = _ask("Split on opens or clicks?", "opens").lower()
    desc   = _ask("Description", "")
    payload = build_engagement_journey(name, de_key, int(e1_id), e1_sub,
                                       wait, unit, int(e2_id), e2_sub, split, desc)
    jid = create_journey(payload)
    # Activation disabled — uncomment when ready to enable publishing
    # if jid and input("Activate now? [y/N]: ").strip().lower() == "y":
    #     activate_journey(jid)


def _cli_create_date():
    print("\n--- Date-Triggered Journey: WaitUntil(date field) -> Email ---")
    _print_event_defs()
    _print_known_emails()
    print("  Tip: DEAudience-f1b9f4fe (Birthday_list) or DEAudience-632e7f3a (Event_Journey)\n")
    name   = _ask("Journey name")
    de_key = _ask("eventDefinitionKey",
                  "DEAudience-f1b9f4fe-45ca-b5d9-fef7-2423f8c7b94e")
    attr   = _ask("DE date attribute name (e.g. Birthday, Event_date)", "Birthday")
    offset = int(_ask("Offset days (0=on date, -1=day before)", "0"))
    e_id   = _ask("Email asset ID", "49774")
    e_sub  = _ask("Email subject")
    desc   = _ask("Description", "")
    payload = build_date_triggered_journey(name, de_key, attr, offset,
                                           int(e_id), e_sub, desc)
    jid = create_journey(payload)
    # Activation disabled — uncomment when ready to enable publishing
    # if jid and input("Activate now? [y/N]: ").strip().lower() == "y":
    #     activate_journey(jid)


def _cli_create_sms():
    print("\n--- SMS Journey: DE(mobile) -> SMS -> Wait ---")
    _print_event_defs()
    print("  Tip: Use DEAudience-33cbc83b (SM_Mobile) for SMS\n")
    name   = _ask("Journey name")
    de_key = _ask("eventDefinitionKey",
                  "DEAudience-33cbc83b-d60f-f398-73b5-b4b4ab2af134")
    asset  = int(_ask("SMS asset ID (e.g. 179408)", "179408"))
    smsn   = _ask("SMS activity name", "SMS Send")
    wait   = int(_ask("Wait after SMS (minutes)", "1"))
    desc   = _ask("Description", "")
    payload = build_sms_journey(name, de_key, asset, smsn, wait, desc)
    jid = create_journey(payload)
    # Activation disabled — uncomment when ready to enable publishing
    # if jid and input("Activate now? [y/N]: ").strip().lower() == "y":
    #     activate_journey(jid)


def _cli_create_complex():
    print("\n--- Complex Journey: 4 Emails · 3 Waits · 2 Engagement Splits ---")
    print("""
  Flow (SFMC has no native join — branches stay independent once split):

  Entry
    └─ Email 1  (initial send)
          └─ Wait A
                └─ Split 1  (opened Email 1?)
                      ├─ YES ─ Email 2  (engaged follow-up)
                      │           └─ Wait B
                      │                 └─ Email 3  (final engaged send)  → End
                      └─ NO  ─ Wait C
                                    └─ Email 4  (re-engagement nudge)
                                          └─ Split 2  (opened Email 4?)
                                                ├─ YES → End
                                                └─ NO  → End
""")
    _print_event_defs()
    _print_known_emails()

    name   = _ask("Journey name")
    de_key = _ask("eventDefinitionKey",
                  "DEAudience-9c1ff1a3-4f92-723b-d54d-d18be2c3b44e")
    split  = _ask("Split all branches on opens or clicks?", "opens").lower()

    print("\n-- Email 1 (entry, sent immediately on join) --")
    e1_id  = _ask("Email 1 asset ID", "49568")
    e1_sub = _ask("Email 1 subject")

    print("\n-- Wait A  (after Email 1, before Split 1) --")
    ua     = _ask("Wait A unit (DAYS/MINUTES/HOURS/WEEKS)", "DAYS").upper()
    wa     = int(_ask(f"Wait A duration ({ua.lower()})", "3"))

    print("\n-- YES branch: Email 2 → Wait B → Email 3 --")
    e2_id  = _ask("Email 2 asset ID (engaged follow-up)", "49568")
    e2_sub = _ask("Email 2 subject")
    ub     = _ask("Wait B unit (DAYS/MINUTES/HOURS/WEEKS)", "DAYS").upper()
    wb     = int(_ask(f"Wait B duration ({ub.lower()})", "2"))
    e3_id  = _ask("Email 3 asset ID (final engaged send)", "49568")
    e3_sub = _ask("Email 3 subject")

    print("\n-- NO branch: Wait C → Email 4 → Split 2 --")
    uc     = _ask("Wait C unit (DAYS/MINUTES/HOURS/WEEKS)", "DAYS").upper()
    wc     = int(_ask(f"Wait C duration ({uc.lower()})", "1"))
    e4_id  = _ask("Email 4 asset ID (re-engagement nudge)", "49828")
    e4_sub = _ask("Email 4 subject")

    desc   = _ask("Description", "")

    payload = build_complex_journey(
        name, de_key,
        int(e1_id), e1_sub, wa, ua,
        int(e2_id), e2_sub, wb, ub,
        int(e3_id), e3_sub, wc, uc,
        int(e4_id), e4_sub, split, desc,
    )
    create_journey(payload)
    # Activation disabled — uncomment when ready to enable publishing
    # if jid and input("Activate now? [y/N]: ").strip().lower() == "y":
    #     activate_journey(jid)


def _cli_create_full_funnel():
    print("\n--- Full Funnel Journey: 8 Emails · 7 Waits · 2 Splits · 2 Joins ---")
    print("""
  Flow:
  Entry
    └─ Email 1  (initial outreach)
          └─ Wait 1
                └─ Split 1  (opened Email 1?)
                      ├─ YES ─ Email 2  (engaged follow-up)
                      │           └─ Wait 2 ─────────────────────┐
                      └─ NO  ─ Email 4  (re-engagement nudge)    │ JOIN 1
                                    └─ Wait 3 ────────────────── ┘
                                               ▼
                                          Email 3  (nurture / value send)
                                               └─ Wait 4
                                                     └─ Split 2  (opened Email 3?)
                                                           ├─ YES ─ Email 5  (case study / proof)
                                                           │           └─ Wait 5 ──────────────┐
                                                           └─ NO  ─ Wait 6                     │ JOIN 2
                                                                         └─ Email 7  (last      │
                                                                            chance offer) ──────┘
                                                                                       ▼
                                                                                Email 6  (final CTA)
                                                                                       └─ Wait 7
                                                                                             └─ Email 8  (close / thank you)
                                                                                                   └─ End
""")
    _print_event_defs()
    _print_known_emails()

    name   = _ask("Journey name")
    de_key = _ask("eventDefinitionKey",
                  "DEAudience-9c1ff1a3-4f92-723b-d54d-d18be2c3b44e")
    split  = _ask("Split on opens or clicks?", "opens").lower()

    print("\n-- Email 1: Initial Outreach --")
    e1_id  = _ask("Email 1 asset ID", "49568"); e1_sub = _ask("Email 1 subject")
    print("\n-- Wait 1 (before Split 1) --")
    u1 = _ask("Unit (DAYS/HOURS/MINUTES/WEEKS)", "DAYS").upper()
    w1 = int(_ask(f"Duration ({u1.lower()})", "3"))

    print("\n-- YES branch: Email 2 + Wait 2 → JOIN 1 --")
    e2_id  = _ask("Email 2 asset ID", "49568"); e2_sub = _ask("Email 2 subject")
    u2 = _ask("Wait 2 unit", "DAYS").upper(); w2 = int(_ask(f"Wait 2 duration ({u2.lower()})", "2"))

    print("\n-- NO branch: Email 4 + Wait 3 → JOIN 1 --")
    e4_id  = _ask("Email 4 asset ID", "49828"); e4_sub = _ask("Email 4 subject")
    u3 = _ask("Wait 3 unit", "DAYS").upper(); w3 = int(_ask(f"Wait 3 duration ({u3.lower()})", "1"))

    print("\n-- JOIN 1: Email 3 (both branches merge here) + Wait 4 --")
    e3_id  = _ask("Email 3 asset ID (join point)", "49760"); e3_sub = _ask("Email 3 subject")
    u4 = _ask("Wait 4 unit", "DAYS").upper(); w4 = int(_ask(f"Wait 4 duration ({u4.lower()})", "3"))

    print("\n-- YES branch of Split 2: Email 5 + Wait 5 → JOIN 2 --")
    e5_id  = _ask("Email 5 asset ID", "49759"); e5_sub = _ask("Email 5 subject")
    u5 = _ask("Wait 5 unit", "DAYS").upper(); w5 = int(_ask(f"Wait 5 duration ({u5.lower()})", "2"))

    print("\n-- NO branch of Split 2: Wait 6 → Email 7 → JOIN 2 --")
    u6 = _ask("Wait 6 unit", "DAYS").upper(); w6 = int(_ask(f"Wait 6 duration ({u6.lower()})", "1"))
    e7_id  = _ask("Email 7 asset ID", "49826"); e7_sub = _ask("Email 7 subject")

    print("\n-- JOIN 2: Email 6 (both branches merge here) + Wait 7 --")
    e6_id  = _ask("Email 6 asset ID (join point)", "49774"); e6_sub = _ask("Email 6 subject")
    u7 = _ask("Wait 7 unit", "DAYS").upper(); w7 = int(_ask(f"Wait 7 duration ({u7.lower()})", "4"))

    print("\n-- Tail: Email 8 (close / thank you) --")
    e8_id  = _ask("Email 8 asset ID", "49568"); e8_sub = _ask("Email 8 subject")

    desc = _ask("Description", "")

    payload = build_full_funnel_journey(
        name, de_key,
        int(e1_id), e1_sub, int(e2_id), e2_sub,
        int(e3_id), e3_sub, int(e4_id), e4_sub,
        int(e5_id), e5_sub, int(e6_id), e6_sub,
        int(e7_id), e7_sub, int(e8_id), e8_sub,
        w1, u1, w2, u2, w3, u3, w4, u4,
        w5, u5, w6, u6, w7, u7,
        split, desc,
    )
    create_journey(payload)
    # Activation disabled — uncomment when ready to enable publishing
    # if jid and input("Activate now? [y/N]: ").strip().lower() == "y":
    #     activate_journey(jid)


def run_cli():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print("\nSFMC Journey Agent")
    print('Type "help" for available commands.\n')
    while True:
        try:
            raw = input("sfmc> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nExiting.")
            break
        if not raw:
            continue
        parts   = raw.split(maxsplit=1)
        command = parts[0].lower()
        arg     = parts[1].strip() if len(parts) > 1 else ""
        try:
            if command in ("exit", "quit"):
                print("Goodbye.")
                break
            elif command == "help":
                print(HELP_TEXT)
            elif command == "token":
                tok = get_access_token()
                print(f"  Token (first 40): {tok[:40]}...")
                print(f"  Expires: {time.ctime(_token_cache['expires_at'])}\n")
            elif command == "list":
                _print_journey_list(list_journeys(status=arg or None))
            elif command == "get":
                if not arg:
                    print("Usage: get <journey_id>\n")
                else:
                    print(json.dumps(get_journey(arg), indent=2))
            elif command == "chain":
                if not arg:
                    print("Usage: chain <journey_id>\n")
                else:
                    _print_journey_chain(get_journey(arg))
            elif command == "create-simple":
                _cli_create_simple()
            elif command == "create-engagement":
                _cli_create_engagement()
            elif command == "create-date":
                _cli_create_date()
            elif command == "create-sms":
                _cli_create_sms()
            elif command == "create-complex":
                _cli_create_complex()
            elif command == "create-full-funnel":
                _cli_create_full_funnel()
            elif command == "activate":
                # Activation disabled — uncomment the block below when ready
                print("[BLOCKED] Journey activation is currently disabled.\n")
                # if not arg:
                #     print("Usage: activate <journey_id>\n")
                # else:
                #     activate_journey(arg)
            elif command == "event-defs":
                _print_event_defs()
            elif command == "emails":
                _print_known_emails()
            else:
                print(f"Unknown command: '{command}'. Type 'help'.\n")
        except RuntimeError as exc:
            print(f"\n[ERROR] {exc}\n")
        except Exception as exc:
            print(f"\n[UNEXPECTED] {type(exc).__name__}: {exc}\n")


if __name__ == "__main__":
    run_cli()
