import os
import sys
import json
from anthropic import Anthropic

# Load environment variables if .env exists
if os.path.exists(".env"):
    with open(".env") as f:
        for line in f:
            if line.strip() and not line.startswith("#"):
                key, val = line.strip().split("=", 1)
                os.environ[key] = val.strip("'\"")

MODEL_NAME = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-6")

# Define the three tool choice modes as per the lab requirements
modes = {
    "auto": {"type": "auto"},
    "any": {"type": "any"},
    "FORCED": {"type": "tool", "name": "classify_ticket"}
}

# The routing classification tool
CLASSIFY_TOOL = {
    "name": "classify_ticket",
    "description": "Classify a support ticket into exactly one routing category.",
    "input_schema": {
        "type": "object",
        "properties": {
            "category": {
                "type": "string",
                "enum": ["order_issue", "product_question", "return_request", "other"],
                "description": "The category of the ticket."
            },
            "reason": {
                "type": "string",
                "description": "A brief explanation of why this category was selected."
            }
        },
        "required": ["category", "reason"]
    }
}

# Sibling tool representing drafting a reply
DRAFT_REPLY_TOOL = {
    "name": "draft_customer_reply",
    "description": "Draft a helpful, customized customer response to send directly back to the customer.",
    "input_schema": {
        "type": "object",
        "properties": {
            "reply_text": {
                "type": "string",
                "description": "The full text of the draft customer reply."
            }
        },
        "required": ["reply_text"]
    }
}

ALL_TOOLS = [CLASSIFY_TOOL, DRAFT_REPLY_TOOL]

# 4 support tickets representing different user query categories
SAMPLE_TICKETS = [
    "I want to return my hiking boots, they don't fit well.",
    "Do you sell camping stoves?",
    "Where is my package? I ordered it last week.",
    "Hey! Just wanted to say you guys have a great store. Keep it up!"
]

def main():
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        print("Error: ANTHROPIC_API_KEY not found in environment variables.")
        print("Please check your .env file or export the API key.")
        sys.exit(1)

    client = Anthropic(api_key=api_key)

    for mode_name, tool_choice_value in modes.items():
        print("\n" + "=" * 80)
        print(f"RUNNING TICKETS UNDER TOOL_CHOICE MODE: {mode_name.upper()} ({json.dumps(tool_choice_value)})")
        print("=" * 80)
        
        for ticket in SAMPLE_TICKETS:
            print(f"\n[Ticket]: '{ticket}'")
            try:
                response = client.messages.create(
                    model=MODEL_NAME,
                    max_tokens=500,
                    system="You are NorthPeak's customer triage assistant. Help triage support tickets using your tools.",
                    messages=[{"role": "user", "content": ticket}],
                    tools=ALL_TOOLS,
                    tool_choice=tool_choice_value
                )
                
                # Check response type (did it call a tool, and which one?)
                tool_calls = [c for c in response.content if c.type == "tool_use"]
                if tool_calls:
                    for call in tool_calls:
                        print(f"  -> Called Tool: {call.name}")
                        print(f"     Parameters : {json.dumps(call.input)}")
                else:
                    print(f"  -> Returned Text Response: {response.content[0].text.strip()}")
            except Exception as e:
                print(f"  -> Error: {e}")

if __name__ == "__main__":
    main()
