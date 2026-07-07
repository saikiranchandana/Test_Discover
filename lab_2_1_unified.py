import os
import sys
import time
import json
import logging
from anthropic import Anthropic

# =====================================================================
# 1. LOGGING SETUP & UTILITIES
# =====================================================================
class ColoredFormatter(logging.Formatter):
    """Custom console formatter with readable prefix headers."""
    def format(self, record: logging.LogRecord) -> str:
        timestamp = self.formatTime(record, "%H:%M:%S")
        level = record.levelname
        # Simple text colors for terminal readability
        colors = {
            "DEBUG": "\033[36m",    # Cyan
            "INFO": "\033[32m",     # Green
            "WARNING": "\033[33m",  # Yellow
            "ERROR": "\033[31m"     # Red
        }
        reset = "\033[0m"
        color = colors.get(level, reset)
        return f"{color}[{timestamp}] [{level}] {record.getMessage()}{reset}"

logger = logging.getLogger("Lab2.1Logger")
logger.setLevel(logging.DEBUG)
console_handler = logging.StreamHandler(sys.stdout)
console_handler.setFormatter(ColoredFormatter())
logger.addHandler(console_handler)

# Load environment variables
if os.path.exists(".env"):
    logger.info("Loading environment variables from .env file...")
    with open(".env") as f:
        for line in f:
            if line.strip() and not line.startswith("#"):
                key, val = line.strip().split("=", 1)
                os.environ[key] = val.strip("'\"")

API_KEY = os.environ.get("ANTHROPIC_API_KEY")
MODEL_NAME = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-6")

if not API_KEY or API_KEY == "your-sk-ant-key-here":
    logger.error("ANTHROPIC_API_KEY is not set or contains the placeholder value.")
    logger.error("Please add your actual Anthropic API key to the .env file in this directory.")
    sys.exit(1)

client = Anthropic(api_key=API_KEY)
logger.info(f"Initialized Anthropic client successfully using model: {MODEL_NAME}")

# =====================================================================
# 2. EXERCISE 1: TOOL INTERFACES (S1) DEFINITIONS
# =====================================================================
WEAK_TOOLS = [
    {
        "name": "search",
        "description": "Search for stuff in the system.",
        "input_schema": {
            "type": "object",
            "properties": {"q": {"type": "string"}},
            "required": ["q"]
        }
    },
    {
        "name": "lookup",
        "description": "Search for stuff in the system.",
        "input_schema": {
            "type": "object",
            "properties": {"q": {"type": "string"}},
            "required": ["q"]
        }
    }
]

STRONG_TOOLS = [
    {
        "name": "search_products",
        "description": (
            "Search the NorthPeak product CATALOG for items we sell (tents, sleeping bags, stoves, boots, etc.) by free-text query. "
            "Use this for availability, price, or whether a product exists. "
            "Do NOT use this to check something a customer already bought — for an existing purchase use get_order_status instead."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Free-text product query, e.g. '4 person tent'."},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 10}
            },
            "required": ["query"]
        }
    },
    {
        "name": "get_order_status",
        "description": (
            "Retrieve the status of an EXISTING customer order by its order ID (shipping status, items, tracking). "
            "Use this whenever the customer gives an order number or references a purchase. "
            "Do NOT use this to browse the catalog — for products use search_products instead."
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

TEST_CASES_S1 = [
    {"query": "Do you carry a four-person tent?", "expected_weak": "search", "expected_strong": "search_products"},
    {"query": "Where is my order NP-100245?", "expected_weak": "lookup", "expected_strong": "get_order_status"},
    {"query": "Do you sell sleeping bags?", "expected_weak": "search", "expected_strong": "search_products"},
    {"query": "What is the shipping status of order NP-999999?", "expected_weak": "lookup", "expected_strong": "get_order_status"},
    {"query": "Check order 100245 please.", "expected_weak": "lookup", "expected_strong": "get_order_status"},
    {"query": "Do you have boots in stock?", "expected_weak": "search", "expected_strong": "search_products"}
]

# =====================================================================
# 3. EXERCISE 2: STRUCTURED ERRORS & RETRIES (S2) DEFINITIONS
# =====================================================================
class ServiceError(Exception):
    def __init__(self, status: int, message: str):
        self.status = status
        self.message = message
        super().__init__(message)

_service_attempts = {"attempt_count": 0}

def orders_service_mock(order_id: str) -> dict:
    _service_attempts["attempt_count"] += 1
    logger.debug(f"[Mock Orders Service] Called (Attempt: {_service_attempts['attempt_count']}) for Order ID: '{order_id}'")
    
    if order_id == "NP-999999":
        raise ServiceError(404, "Order not found in system")
    if order_id == "100245":
        raise ServiceError(400, "Malformed order ID. ID must start with 'NP-'")
    if order_id == "NP-100245":
        if _service_attempts["attempt_count"] == 1:
            raise ServiceError(504, "Gateway Timeout")
        else:
            return {"order_id": "NP-100245", "status": "Shipped", "carrier": "DHL", "delivery_date": "Tomorrow"}
    
    return {"order_id": order_id, "status": "Processing", "carrier": "FedEx", "delivery_date": "In 3 Days"}

RETRYABLE_STATUSES = {408, 429, 500, 502, 503, 504}

def call_order_tool(order_id: str) -> dict:
    try:
        data = orders_service_mock(order_id)
        logger.info(f"Tool execution succeeded for Order '{order_id}'")
        return {"isError": False, **data}
    except ServiceError as err:
        is_retryable = err.status in RETRYABLE_STATUSES
        logger.warning(f"Tool execution failed with status {err.status}: {err.message} (Retryable: {is_retryable})")
        return {
            "isError": True,
            "isRetryable": is_retryable,
            "status": err.status,
            "error": err.message
        }

def run_with_retry(order_id: str, max_attempts: int = 4) -> dict:
    delay = 0.2
    logger.info(f"Initiating retry loop for Order ID '{order_id}' (Max Attempts: {max_attempts})")
    
    for attempt in range(1, max_attempts + 1):
        result = call_order_tool(order_id)
        
        if not result["isError"]:
            return result
            
        if result["isRetryable"] and attempt < max_attempts:
            logger.info(f"Transient error detected. Sleeping for {delay}s before retrying...")
            time.sleep(delay)
            delay *= 2
            continue
            
        logger.error(f"Terminating retry loop. Permanent error or attempts exhausted.")
        return result

# =====================================================================
# 4. EXERCISE 3: SELECTION CONTROL (S3) DEFINITIONS
# =====================================================================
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

DRAFT_REPLY_TOOL = {
    "name": "draft_customer_reply",
    "description": "Draft a helpful customer response to send directly back to the user.",
    "input_schema": {
        "type": "object",
        "properties": {
            "reply_text": {"type": "string", "description": "The text of the customer response."}
        },
        "required": ["reply_text"]
    }
}

TICKET_TOOLS = [CLASSIFY_TOOL, DRAFT_REPLY_TOOL]

SAMPLE_TICKETS = [
    "I want to return my hiking boots, they don't fit well.",
    "Do you sell camping stoves?",
    "Where is my package? I ordered it last week.",
    "Hey! Just wanted to say you guys have a great store. Keep it up!"
]

# =====================================================================
# 5. EXECUTION PIPELINE
# =====================================================================
def run_exercise_1():
    logger.info("==================================================")
    logger.info("STARTING EXERCISE 1: TOOL INTERFACES (S1)")
    logger.info("==================================================")
    
    # 1. Weak Tools Evaluation
    logger.info("Running evaluation with WEAK_TOOLS...")
    weak_score = 0
    for idx, case in enumerate(TEST_CASES_S1, 1):
        q = case["query"]
        expected = case["expected_weak"]
        
        logger.debug(f"Query {idx}: '{q}'")
        res = client.messages.create(
            model=MODEL_NAME,
            max_tokens=500,
            messages=[{"role": "user", "content": q}],
            tools=WEAK_TOOLS,
            tool_choice={"type": "any"}
        )
        
        tool_call = next((c for c in res.content if c.type == "tool_use"), None)
        tool_name = tool_call.name if tool_call else None
        
        if tool_name == expected:
            logger.info(f"  -> Routed to: {tool_name} (Expected: {expected}) [OK]")
            weak_score += 1
        else:
            logger.warning(f"  -> Routed to: {tool_name} (Expected: {expected}) [MISS]")

    # 2. Strong Tools Evaluation
    logger.info("Running evaluation with STRONG_TOOLS...")
    strong_score = 0
    for idx, case in enumerate(TEST_CASES_S1, 1):
        q = case["query"]
        expected = case["expected_strong"]
        
        logger.debug(f"Query {idx}: '{q}'")
        res = client.messages.create(
            model=MODEL_NAME,
            max_tokens=500,
            messages=[{"role": "user", "content": q}],
            tools=STRONG_TOOLS,
            tool_choice={"type": "any"}
        )
        
        tool_call = next((c for c in res.content if c.type == "tool_use"), None)
        tool_name = tool_call.name if tool_call else None
        
        if tool_name == expected:
            logger.info(f"  -> Routed to: {tool_name} (Expected: {expected}) [OK]")
            strong_score += 1
        else:
            logger.warning(f"  -> Routed to: {tool_name} (Expected: {expected}) [MISS]")
            
    logger.info(f"Exercise 1 Results -> Weak Score: {weak_score}/6 | Strong Score: {strong_score}/6")


def run_exercise_2():
    logger.info("==================================================")
    logger.info("STARTING EXERCISE 2: STRUCTURED ERRORS & RETRIES (S2)")
    logger.info("==================================================")
    
    agent_tools = [
        {
            "name": "get_order_status",
            "description": "Retrieve shipping status of an existing order ID.",
            "input_schema": {
                "type": "object",
                "properties": {"order_id": {"type": "string"}},
                "required": ["order_id"]
            }
        }
    ]

    queries = [
        "Where is my order NP-100245?",
        "Check order NP-999999 please.",
        "Check order 100245 please."
    ]

    for idx, query in enumerate(queries, 1):
        logger.info(f"Running Query {idx}: '{query}'")
        _service_attempts["attempt_count"] = 0
        
        # 1. Send query to model to identify the tool call
        logger.debug("Calling model to request tool invocation...")
        res = client.messages.create(
            model=MODEL_NAME,
            max_tokens=500,
            messages=[{"role": "user", "content": query}],
            tools=agent_tools,
            tool_choice={"type": "auto"}
        )
        
        tool_call = next((c for c in res.content if c.type == "tool_use"), None)
        if not tool_call:
            logger.info(f"Model responded directly: {res.content[0].text.strip()}")
            continue
            
        order_id = tool_call.input.get("order_id")
        logger.info(f"Model requested tool 'get_order_status' for order ID: '{order_id}'")
        
        # 2. Run the retry loop
        tool_result = run_with_retry(order_id)
        
        # 3. Feed the result envelope back to the model
        logger.debug("Feeding structured tool results back to the model...")
        final_res = client.messages.create(
            model=MODEL_NAME,
            max_tokens=500,
            messages=[
                {"role": "user", "content": query},
                {"role": "assistant", "content": res.content},
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": tool_call.id,
                            "content": json.dumps(tool_result),
                            "is_error": tool_result["isError"]
                        }
                    ]
                }
            ],
            tools=agent_tools
        )
        logger.info(f"Model Final Response: {final_res.content[0].text.strip()}")


def run_exercise_3():
    logger.info("==================================================")
    logger.info("STARTING EXERCISE 3: SELECTION CONTROL (S3)")
    logger.info("==================================================")
    
    modes = {
        "auto": {"type": "auto"},
        "any": {"type": "any"},
        "FORCED": {"type": "tool", "name": "classify_ticket"}
    }
    
    for mode_name, choice in modes.items():
        logger.info(f"--- Running Tickets under mode: {mode_name.upper()} ---")
        for idx, ticket in enumerate(SAMPLE_TICKETS, 1):
            logger.debug(f"Ticket {idx}: '{ticket}'")
            res = client.messages.create(
                model=MODEL_NAME,
                max_tokens=500,
                system="You are NorthPeak's customer triage assistant. Help triage support tickets using your tools.",
                messages=[{"role": "user", "content": ticket}],
                tools=TICKET_TOOLS,
                tool_choice=choice
            )
            
            tool_calls = [c for c in res.content if c.type == "tool_use"]
            if tool_calls:
                for call in tool_calls:
                    logger.info(f"  -> Tool Called: {call.name} | Arguments: {json.dumps(call.input)}")
            else:
                logger.info(f"  -> Text Output: {res.content[0].text.strip()}")


def main():
    logger.info("Starting Lab 2.1 Unified Execution Pipeline...")
    
    # 1. Run interfaces exercise
    run_exercise_1()
    
    # 2. Run errors & retries exercise
    run_exercise_2()
    
    # 3. Run selection control exercise
    run_exercise_3()
    
    logger.info("Unified Execution Pipeline completed successfully.")

if __name__ == "__main__":
    main()
