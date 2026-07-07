# CCA-F Module 2: Lab 2.1 — Designing Reliable Tools: Interfaces, Errors & Selection Control

This lab covers three fundamental pillars of building reliable tool-use agents using a case study of a customer-support agent for **NorthPeak Outfitters** (an online outdoor-gear store).

---

## 1. Overview & Scenario

An agent is only as trustworthy as its tools. A production-ready agent must be resilient to three major tool-use issues:
1. **Wrong tool selection** (handled via **Tool Interfaces**).
2. **Transient/permanent backend failures** (handled via **Structured Errors & Retries**).
3. **Open-ended outputs when deterministic behavior is required** (handled via **Selection Control**).

### Core Scenario Details
* **Question A**: "Do you carry a four-person tent?" $\rightarrow$ **Catalog Search** (`search_products`)
* **Question B**: "Where is my order NP-100245?" $\rightarrow$ **Order Lookup** (`get_order_status`)
* **Order ID Format**: `NP-XXXXXX` (matching pattern `^NP-[0-9]{6}$`)
* **Backend Flakiness**: The Orders service is flaky, returning transient errors (503, timeouts) or permanent errors (404 for missing orders, 400 for malformed IDs).

---

## 2. Exercise 1: Tool Interfaces (S1)

Selection reliability is primarily an **interface design problem**, not a model-size problem. A strong interface forces the model to route requests correctly without upgrading to a larger model.

### The Three Levers of a Strong Toolset

| Lever | Weak Toolset | Strong Toolset |
| :--- | :--- | :--- |
| **Name** | Vague verbs (e.g., `search`, `lookup`) | Specific **Object + Action** (e.g., `search_products`, `get_order_status`) |
| **Description** | Overlapping/broad (e.g., "Search for stuff in the system.") | **Dual-contrast descriptions**: Explicitly states when to use **AND** when NOT to use (e.g., deferring to the sibling tool). |
| **Parameters** | Loose (e.g., `q: string`) | Strongly typed, documented, and constrained via regex pattern validation (e.g., `pattern: "^NP-[0-9]{6}$"`). |

### Reference Code: Strong Tools Schema

```json
[
  {
    "name": "search_products",
    "description": "Search the NorthPeak product CATALOG for items we sell (tents, sleeping bags, stoves, boots, etc.) by free-text query. Use this for availability, price, or whether a product exists. Do NOT use this to check something a customer already bought — for an existing purchase use get_order_status instead.",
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
    "description": "Retrieve the status of an EXISTING customer order by its order ID (shipping status, items, tracking). Use this whenever the customer gives an order number or references a purchase. Do NOT use this to browse the catalog — for products use search_products instead.",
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
```

---

## 3. Exercise 2: Structured Errors & Retries (S2)

If a tool raises a standard Python exception, the agentic loop crashes. Instead, tools should **return failures as data** within a structured envelope, enabling the execution loop to inspect and react to the failure.

### The Structured Error Envelope
* **Success**: `{"isError": False, ...order_fields}`
* **Failure**: `{"isError": True, "isRetryable": <bool>, "status": <int>, "error": "<msg>"}`

### Retry Strategy by HTTP Status Code

| Outcome | `isRetryable` | Loop Behavior |
| :--- | :--- | :--- |
| **408, 429, 500, 502, 503, 504** | `True` | Wait (exponential backoff) and retry until attempt cap is reached. |
| **400 (Malformed ID)** | `False` | Stop immediately; report error or request valid ID from user. |
| **404 (Not Found)** | `False` | Stop immediately; report that the order was not found. |
| **Success** | `n/a` | Stop; return order fields to the model. |

### Reference Code: Wrapper & Retry Logic

```python
RETRYABLE = {408, 429, 500, 502, 503, 504}

def call_order_tool(order_id):
    try:
        data = orders_service(order_id)
        return {"isError": False, **data}
    except ServiceError as err:
        return {
            "isError": True,
            "isRetryable": err.status in RETRYABLE,
            "status": err.status,
            "error": err.message,
        }

def run_with_retry(order_id, max_attempts=4):
    delay = 0.2
    for attempt in range(1, max_attempts + 1):
        result = call_order_tool(order_id)
        if not result["isError"]:
            return result
        
        # Retry only if error is transient and we have attempts left
        if result["isRetryable"] and attempt < max_attempts:
            time.sleep(delay)
            delay *= 2  # Exponential backoff
            continue
        
        # Stop immediately for permanent errors or out-of-attempts
        return result
```

---

## 4. Exercise 3: Selection Control with `tool_choice` (S3)

`tool_choice` scopes the model's options during a turn. Selecting the appropriate constraint level ensures deterministic execution.

### Tool Choice Modes

| `tool_choice` value | What the model may do on this turn | Best Use Case |
| :--- | :--- | :--- |
| **`{"type": "auto"}`** | Answer in plain text, call any tool, or call no tool. | Open-ended agent conversation. |
| **`{"type": "any"}`** | Must call **some** tool (the model decides which one). | Forcing a tool call when a response isn't allowed, but options exist. |
| **`{"type": "tool", "name": "classify_ticket"}`** | Must call **exactly** the specified tool. | **Deterministic steps** (e.g., triage/classification pipelines). |

> [!IMPORTANT]
> **Rule of Thumb**: Use the **narrowest** setting that still does the job. Over-constraining a turn prevents the model from asking necessary clarifying questions, but under-constraining a triage step can cause the model to write text replies instead of calling a routing tool.

### Reference Code: Classify Tool with Forced Choice

```python
modes = {
    "auto": {"type": "auto"},
    "any": {"type": "any"},
    "FORCED": {"type": "tool", "name": "classify_ticket"},
}

CLASSIFY_TOOL = {
    "name": "classify_ticket",
    "description": "Classify a support ticket into exactly one routing category.",
    "input_schema": {
      "type": "object",
      "properties": {
        "category": {
          "type": "string",
          "enum": ["order_issue", "product_question", "return_request", "other"]
        },
        "reason": {
          "type": "string"
        }
      },
      "required": ["category", "reason"]
    }
}
```

---

## 5. Self-Check & Debrief

### Key Takeaways & Common Mistakes

1. **What three things does a model read to choose a tool?**
   * Tool **name**, **description**, and the **parameter input schema**.

2. **Is upgrading to a bigger model the right solution for unreliable routing?**
   * No. Unreliable routing is typically an **interface problem**. Refining names, using negative contrast in descriptions, and constraining schemas with regex are faster, cheaper, and highly effective.

3. **What is the risk of tight retries without exponential backoff or caps?**
   * Tight retries will overwhelm/DDOS a struggling backend service. Uncapped loops can run indefinitely, wasting API tokens and causing the agent thread to hang.

4. **Why is calling the wrong tool worse than calling no tool in triage?**
   * Calling the wrong tool passes incorrect parameters downstream, triggering failures or serving irrelevant responses. Calling no tool (or a generic fallback) allows the system to gracefully log a triage error or prompt the user for clarification.

5. **Where should a safety net for a "confident-but-wrong" classification sit?**
   * A verification step immediately after classification (e.g., a secondary check or schema validation) or a fallback handler in the router that catches mismatch cases (e.g., if category is `order_issue` but no order ID is found).
