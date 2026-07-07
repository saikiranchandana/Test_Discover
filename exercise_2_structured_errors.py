import os
import sys
import time
from anthropic import Anthropic

# Load environment variables if .env exists
if os.path.exists(".env"):
    with open(".env") as f:
        for line in f:
            if line.strip() and not line.startswith("#"):
                key, val = line.strip().split("=", 1)
                os.environ[key] = val.strip("'\"")

MODEL_NAME = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-6")

class ServiceError(Exception):
    def __init__(self, status: int, message: str):
        self.status = status
        self.message = message
        super().__init__(message)

# Mocked Flaky Orders Service State Tracker
_state = {"attempt_count": 0}

def reset_mock_state():
    _state["attempt_count"] = 0

def orders_service(order_id: str) -> dict:
    _state["attempt_count"] += 1
    
    # 1. 404 Not Found
    if order_id == "NP-999999":
        raise ServiceError(404, "Order not found")
        
    # 2. 400 Bad Request
    if order_id == "100245":
        raise ServiceError(400, "Malformed order ID")
        
    # 3. Flaky Timeout on first attempt, then success (NP-100245)
    if order_id == "NP-100245":
        if _state["attempt_count"] == 1:
            raise ServiceError(504, "Gateway Timeout")
        else:
            return {"order_id": "NP-100245", "status": "Shipped", "carrier": "DHL", "delivery_date": "Tomorrow"}
            
    # Standard success response for any other order ID
    return {"order_id": order_id, "status": "Processing", "carrier": "FedEx", "delivery_date": "In 3 Days"}

RETRYABLE = {408, 429, 500, 502, 503, 504}

def call_order_tool(order_id: str) -> dict:
    try:
        data = orders_service(order_id)
        return {"isError": False, **data}
    except ServiceError as err:
        return {
            "isError": True,
            "isRetryable": err.status in RETRYABLE,
            "status": err.status,
            "error": err.message
        }

def run_with_retry(order_id: str, max_attempts: int = 4) -> dict:
    delay = 0.2
    for attempt in range(1, max_attempts + 1):
        print(f"  [Retry Loop] Attempt {attempt} for order '{order_id}'...")
        result = call_order_tool(order_id)
        
        if not result["isError"]:
            return result
            
        if result["isRetryable"] and attempt < max_attempts:
            print(f"  [Retry Loop] Encountered retryable status {result['status']}. Retrying in {delay}s...")
            time.sleep(delay)
            delay *= 2
            continue
            
        print(f"  [Retry Loop] Permanent error {result['status']} or max attempts reached. Stopping.")
        return result

def run_offline_checks():
    print("=" * 60)
    print("Running Offline Checks (No API key needed)...")
    print("=" * 60)
    
    # Check 1: Normal Success (No retries needed)
    reset_mock_state()
    res = run_with_retry("NP-100311")
    assert res["isError"] is False
    assert res["status"] == "Processing"
    assert _state["attempt_count"] == 1
    print("Check 1: Normal Success Passed.")
    
    # Check 2: Transient Timeout (Succeeds on 2nd attempt)
    reset_mock_state()
    res = run_with_retry("NP-100245")
    assert res["isError"] is False
    assert res["status"] == "Shipped"
    assert _state["attempt_count"] == 2
    print("Check 2: Transient Retry Recovery Passed.")
    
    # Check 3: Permanent 404 (Stops immediately)
    reset_mock_state()
    res = run_with_retry("NP-999999")
    assert res["isError"] is True
    assert res["isRetryable"] is False
    assert res["status"] == 404
    assert _state["attempt_count"] == 1
    print("Check 3: Permanent 404 Boundary Passed.")
    
    # Check 4: Permanent 400 (Stops immediately)
    reset_mock_state()
    res = run_with_retry("100245")
    assert res["isError"] is True
    assert res["isRetryable"] is False
    assert res["status"] == 400
    assert _state["attempt_count"] == 1
    print("Check 4: Permanent 400 Boundary Passed.")
    
    print("=" * 60)
    print("All Offline Checks PASSED successfully!")
    print("=" * 60)

def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--check":
        run_offline_checks()
        return

    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        print("Error: ANTHROPIC_API_KEY not found in environment variables.")
        print("To run the live agent, set the API key. To run offline check, use: --check")
        sys.exit(1)

    client = Anthropic(api_key=api_key)
    
    tools = [
        {
            "name": "get_order_status",
            "description": "Retrieve shipping status of an existing order ID.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string"}
                },
                "required": ["order_id"]
            }
        }
    ]

    queries = [
        "Where is my order NP-100245?",  # Will trigger 504 then success
        "Check order NP-999999 please.", # Will trigger 404
        "Check order 100245 please."     # Will trigger 400
    ]

    print("\n" + "=" * 60)
    print("Running Live Agent Loop...")
    print("=" * 60)

    for query in queries:
        print(f"\nUser Query: '{query}'")
        reset_mock_state()
        
        # 1. Ask Model what tool to call
        response = client.messages.create(
            model=MODEL_NAME,
            max_tokens=1000,
            messages=[{"role": "user", "content": query}],
            tools=tools,
            tool_choice={"type": "auto"}
        )
        
        tool_use = next((c for c in response.content if c.type == "tool_use"), None)
        if not tool_use:
            print(f"Agent Response: {response.content[0].text}")
            continue

        # 2. Extract args and execute the retry loop
        order_id = tool_use.input.get("order_id")
        print(f"Agent requested get_order_status for order_id: {order_id}")
        
        tool_result = run_with_retry(order_id)
        
        # 3. Feed the structured envelope back to the model
        final_response = client.messages.create(
            model=MODEL_NAME,
            max_tokens=1000,
            messages=[
                {"role": "user", "content": query},
                {"role": "assistant", "content": response.content},
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": tool_use.id,
                            "content": json.dumps(tool_result),
                            "is_error": tool_result["isError"]
                        }
                    ]
                }
            ],
            tools=tools
        )
        print(f"Agent Response: {final_response.content[0].text}")

if __name__ == "__main__":
    main()
