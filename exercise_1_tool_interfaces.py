import os
import sys
from anthropic import Anthropic

# Load environment variables if .env exists
if os.path.exists(".env"):
    with open(".env") as f:
        for line in f:
            if line.strip() and not line.startswith("#"):
                key, val = line.strip().split("=", 1)
                os.environ[key] = val.strip("'\"")

# Get model from environment or default to Claude 3.5 Sonnet
MODEL_NAME = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-6")

# Weak toolset (vague, overlapping, generic)
WEAK_TOOLS = [
    {
        "name": "search",
        "description": "Search for stuff in the system.",
        "input_schema": {
            "type": "object",
            "properties": {
                "q": {"type": "string"}
            },
            "required": ["q"]
        }
    },
    {
        "name": "lookup",
        "description": "Search for stuff in the system.",
        "input_schema": {
            "type": "object",
            "properties": {
                "q": {"type": "string"}
            },
            "required": ["q"]
        }
    }
]

# Strong toolset (clear object + action, contrastive descriptions, pattern-constrained schemas)
STRONG_TOOLS = [
    {
        "name": "search_products",
        "description": (
            "Search the NorthPeak product CATALOG for items we sell (tents, "
            "sleeping bags, stoves, boots, etc.) by free-text query. Use this for "
            "availability, price, or whether a product exists. Do NOT use this to "
            "check something a customer already bought — for an existing purchase "
            "use get_order_status instead."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Free-text product query, e.g. '4 person tent'."
                },
                "max_results": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 10
                }
            },
            "required": ["query"]
        }
    },
    {
        "name": "get_order_status",
        "description": (
            "Retrieve the status of an EXISTING customer order by its order ID "
            "(shipping status, items, tracking). Use this whenever the customer "
            "gives an order number or references a purchase. Do NOT use this to "
            "browse the catalog — for products use search_products instead."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "order_id": {
                    "type": "string",
                    "description": "Order ID in the format 'NP-XXXXXX'.",
                    "pattern": "^NP-[0-9]{6}$"
                }
            },
            "required": ["order_id"]
        }
    }
]

TEST_CASES = [
    {"query": "Do you carry a four-person tent?", "expected_weak": "search", "expected_strong": "search_products"},
    {"query": "Where is my order NP-100245?", "expected_weak": "lookup", "expected_strong": "get_order_status"},
    {"query": "Do you sell sleeping bags?", "expected_weak": "search", "expected_strong": "search_products"},
    {"query": "What is the shipping status of order NP-999999?", "expected_weak": "lookup", "expected_strong": "get_order_status"},
    {"query": "Check order 100245 please.", "expected_weak": "lookup", "expected_strong": "get_order_status"},
    {"query": "Do you have boots in stock?", "expected_weak": "search", "expected_strong": "search_products"}
]

def run_evaluation(client, tools, is_strong=False):
    correct_count = 0
    print("\n" + "=" * 50)
    print(f"Evaluating {'STRONG' if is_strong else 'WEAK'} toolset...")
    print("=" * 50)

    for i, test in enumerate(TEST_CASES, 1):
        query = test["query"]
        expected = test["expected_strong"] if is_strong else test["expected_weak"]
        
        try:
            # Force the model to choose some tool using tool_choice={"type": "any"}
            response = client.messages.create(
                model=MODEL_NAME,
                max_tokens=1000,
                system="You are NorthPeak's customer service agent. You must invoke a tool to fulfill the user request.",
                messages=[{"role": "user", "content": query}],
                tools=tools,
                tool_choice={"type": "any"}
            )
            
            # Find the selected tool name
            called_tool = None
            for content in response.content:
                if content.type == "tool_use":
                    called_tool = content.name
                    break
            
            if called_tool == expected:
                print(f"Q{i}: '{query}' -> Called: {called_tool} (Expected: {expected}) [OK]")
                correct_count += 1
            else:
                print(f"Q{i}: '{query}' -> Called: {called_tool} (Expected: {expected}) [MISS]")
        except Exception as e:
            print(f"Q{i}: '{query}' -> Failed to run: {e} [ERROR]")

    print("-" * 50)
    print(f"Score: {correct_count}/{len(TEST_CASES)}")
    print("=" * 50)

def main():
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        print("Error: ANTHROPIC_API_KEY not found in environment variables.")
        print("Please check your .env file or export the API key.")
        sys.exit(1)

    client = Anthropic(api_key=api_key)
    
    # Run weak evaluation
    run_evaluation(client, WEAK_TOOLS, is_strong=False)
    
    # Run strong evaluation
    run_evaluation(client, STRONG_TOOLS, is_strong=True)

if __name__ == "__main__":
    main()
