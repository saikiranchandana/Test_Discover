import os
import sys
import time
import json
import streamlit as st
from anthropic import Anthropic

# =====================================================================
# 1. STREAMLIT PAGE CONFIG & CUSTOM THEME (RICH AESTHETICS)
# =====================================================================
st.set_page_config(
    page_title="CCA-F Lab 2.1: Reliable Tools Dashboard",
    page_icon="🛠️",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Premium dark UI styling with glassmorphism & glowing borders
st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Outfit:wght@300;400;600;800&family=JetBrains+Mono&display=swap');
    
    html, body, [class*="css"] {
        font-family: 'Outfit', sans-serif;
    }
    
    /* Code block styling */
    code, pre, [class*="stCode"] {
        font-family: 'JetBrains Mono', monospace !important;
    }
    
    /* Glowing Title */
    .glowing-title {
        font-size: 2.2rem;
        font-weight: 800;
        background: linear-gradient(135deg, #FF8C00, #FF0080);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
        margin-bottom: 0.2rem;
    }
    
    .subtitle {
        font-size: 1.1rem;
        color: #A0AEC0;
        margin-bottom: 2rem;
    }
    
    /* Section Cards */
    .card {
        background-color: #1A202C;
        border: 1px solid #2D3748;
        border-radius: 12px;
        padding: 1.5rem;
        margin-bottom: 1rem;
        box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.1), 0 2px 4px -1px rgba(0, 0, 0, 0.06);
        color: #F7FAFC !important;
    }
    
    .card h1, .card h2, .card h3, .card h4, .card h5, .card p, .card code {
        color: #F7FAFC !important;
    }
    
    /* Live Terminal Log */
    .terminal-container {
        background-color: #0D1117;
        border: 1px solid #30363D;
        border-radius: 8px;
        padding: 1rem;
        color: #C9D1D9;
        font-family: 'JetBrains Mono', monospace;
        font-size: 0.9rem;
        line-height: 1.5;
        height: 250px;
        overflow-y: auto;
        margin-bottom: 1rem;
    }
    
    .terminal-line-info { color: #58A6FF; }
    .terminal-line-success { color: #56D364; }
    .terminal-line-warning { color: #E3B341; }
    .terminal-line-error { color: #F85149; }
    .terminal-line-debug { color: #8B949E; }
    
    /* Badges */
    .badge-ok {
        background-color: rgba(40, 167, 69, 0.2);
        color: #2ea44f;
        padding: 2px 8px;
        border-radius: 20px;
        border: 1px solid rgba(40, 167, 69, 0.3);
        font-weight: bold;
        font-size: 0.85rem;
    }
    .badge-miss {
        background-color: rgba(220, 53, 69, 0.2);
        color: #f85149;
        padding: 2px 8px;
        border-radius: 20px;
        border: 1px solid rgba(220, 53, 69, 0.3);
        font-weight: bold;
        font-size: 0.85rem;
    }
    </style>
    """,
    unsafe_allow_html=True
)

# =====================================================================
# 2. STATE MANAGEMENT & ENVIRONMENT LOADING
# =====================================================================
if os.path.exists(".env"):
    with open(".env") as f:
        for line in f:
            if line.strip() and not line.startswith("#"):
                key, val = line.strip().split("=", 1)
                os.environ[key] = val.strip("'\"")

api_key = os.environ.get("ANTHROPIC_API_KEY", "")
default_model = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-6")

# Sidebar setup
st.sidebar.image("https://img.icons8.com/nolan/96/worker-credentials.png", width=64)
st.sidebar.markdown("### Authentication Settings")
api_key_input = st.sidebar.text_input("Anthropic API Key", value=api_key, type="password")
model_selector = st.sidebar.selectbox("Model Selector", ["claude-sonnet-4-6", "claude-sonnet-5", "claude-opus-4-8", "claude-haiku-4-5-20251001"], index=0)

if not api_key_input:
    st.sidebar.error("❌ Please provide your API Key to enable live calls.")
    client = None
else:
    st.sidebar.success("🔑 API Key configured.")
    client = Anthropic(api_key=api_key_input)

# =====================================================================
# 3. EXERCISE SCHEMAS & IMPLEMENTATIONS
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

# S2: Structured Error & Retries Service State
class ServiceError(Exception):
    def __init__(self, status: int, message: str):
        self.status = status
        self.message = message
        super().__init__(message)

RETRYABLE_STATUSES = {408, 429, 500, 502, 503, 504}

def orders_service_mock(order_id: str, attempt_count: int) -> dict:
    if order_id == "NP-999999":
        raise ServiceError(404, "Order not found in system")
    if order_id == "100245":
        raise ServiceError(400, "Malformed order ID. ID must start with 'NP-'")
    if order_id == "NP-100245":
        if attempt_count == 1:
            raise ServiceError(504, "Gateway Timeout")
        else:
            return {"order_id": "NP-100245", "status": "Shipped", "carrier": "DHL", "delivery_date": "Tomorrow"}
    
    return {"order_id": order_id, "status": "Processing", "carrier": "FedEx", "delivery_date": "In 3 Days"}

# S3: Selection Control Tools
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
# 4. APP LAYOUT
# =====================================================================
st.markdown('<div class="glowing-title">Reliable Tools Studio</div>', unsafe_allow_html=True)
st.markdown('<div class="subtitle">Module 2, Lab 2.1 — Designing Tool Interfaces, Error Retries, & Forced Selection Controls</div>', unsafe_allow_html=True)

if not client:
    st.warning("⚠️ Please provide a valid Anthropic API key in the sidebar to activate interactive query testing.")

tab1, tab2, tab3 = st.tabs([
    "🎯 S1: Tool Interfaces", 
    "🔁 S2: Structured Errors & Retries", 
    "🎛️ S3: Selection Control"
])

# ---------------------------------------------------------------------
# TAB 1: TOOL INTERFACES (S1)
# ---------------------------------------------------------------------
with tab1:
    st.subheader("Exercise 1: Driving Correct Selection via Schema Design")
    st.markdown(
        "By setting up names with specific **Object + Action** syntax, negative boundary descriptors, "
        "and strict regex validations, we guarantee accurate routing without switching to a larger model."
    )
    
    col1, col2 = st.columns(2)
    with col1:
        st.markdown("### Test Custom Input Query")
        custom_query = st.text_input("Enter customer support query:", value="Where is my order NP-100245?")
        run_s1_button = st.button("Evaluate Routing Models", disabled=(client is None))
    
    with col2:
        st.markdown("### Pre-defined Eval Cases")
        eval_case_selection = st.selectbox("Select a standard query:", [
            "Do you carry a four-person tent?",
            "Where is my order NP-100245?",
            "Do you sell sleeping bags?",
            "What is the shipping status of order NP-999999?",
            "Check order 100245 please.",
            "Do you have boots in stock?"
        ])
        if st.button("Evaluate Standard Query", disabled=(client is None)):
            custom_query = eval_case_selection
            run_s1_button = True

    terminal_s1_placeholder = st.empty()

    if client and run_s1_button:
        terminal_lines = []
        def log_s1(level, msg):
            timestamp = time.strftime("%H:%M:%S")
            css_class = f"terminal-line-{level.lower()}"
            line = f'<div>[{timestamp}] <span class="{css_class}">[{level}] {msg}</span></div>'
            terminal_lines.append(line)
            terminal_s1_placeholder.markdown(
                f'<div class="terminal-container">{"".join(terminal_lines)}</div>',
                unsafe_allow_html=True
            )
            time.sleep(0.1)

        log_s1("INFO", f"Submitted Evaluation Query: '{custom_query}'")
        log_s1("DEBUG", "1. Compiling WEAK tool schemas (overlapping descriptions, vague object+action)...")
        log_s1("DEBUG", "   Tools: 'search' (Search for stuff), 'lookup' (Search for stuff)")
        log_s1("DEBUG", "2. Dispatching request to Claude under tool_choice: ANY...")
        
        # Weak routing
        weak_res = client.messages.create(
            model=model_selector,
            max_tokens=400,
            messages=[{"role": "user", "content": custom_query}],
            tools=WEAK_TOOLS,
            tool_choice={"type": "any"}
        )
        weak_tool = next((c.name for c in weak_res.content if c.type == "tool_use"), "No Tool Called")
        log_s1("WARNING", f"   WEAK Routing Result: Model selected tool '{weak_tool}' (High risk of misrouting)")

        log_s1("DEBUG", "3. Compiling STRONG tool schemas (contrastive descriptions, strict regex pattern checks)...")
        log_s1("DEBUG", "   Tools: 'search_products' (Catalog lookup only), 'get_order_status' (Existing orders, pattern: ^NP-[0-9]{6}$)")
        log_s1("DEBUG", "4. Dispatching request to Claude under tool_choice: ANY...")
        
        # Strong routing
        strong_res = client.messages.create(
            model=model_selector,
            max_tokens=400,
            messages=[{"role": "user", "content": custom_query}],
            tools=STRONG_TOOLS,
            tool_choice={"type": "any"}
        )
        strong_tool = next((c.name for c in strong_res.content if c.type == "tool_use"), "No Tool Called")
        log_s1("SUCCESS", f"   STRONG Routing Result: Model selected tool '{strong_tool}' (Deterministic match based on negative boundaries)")
        log_s1("INFO", "Schema evaluation completed.")

        # Display Results
        c_left, c_right = st.columns(2)
        with c_left:
            st.markdown(f'<div class="card"><h4>Weak Toolset Selection</h4><h2><code>{weak_tool}</code></h2></div>', unsafe_allow_html=True)
            st.markdown("##### Weak Schema Definition:")
            st.code(json.dumps(WEAK_TOOLS, indent=2), language="json")
            
        with c_right:
            st.markdown(f'<div class="card"><h4>Strong Toolset Selection</h4><h2><code>{strong_tool}</code></h2></div>', unsafe_allow_html=True)
            st.markdown("##### Strong Schema Definition:")
            st.code(json.dumps(STRONG_TOOLS, indent=2), language="json")

# ---------------------------------------------------------------------
# TAB 2: STRUCTURED ERRORS & RETRIES (S2)
# ---------------------------------------------------------------------
with tab2:
    st.subheader("Exercise 2: Structured Errors & Resilient Retry Loops")
    st.markdown(
        "Never let exceptions crash your agentic loop. Capture downstream failures as data, wrap them "
        "in an envelope, and run an exponential retry loop for transient failures (e.g. 504 Gateway Timeout)."
    )
    
    left_c, right_c = st.columns([1, 2])
    
    with left_c:
        st.markdown("### Trigger Live Failure Shapes")
        selected_order = st.selectbox("Select Order Simulation Scenario:", [
            "NP-100245 (Timeout once 504, then Success)",
            "NP-999999 (Permanent 404 - Not Found)",
            "100245 (Permanent 400 - Malformed ID)",
            "NP-100311 (Immediate Success 200)"
        ])
        
        # Parse inputs
        order_id = selected_order.split(" ")[0]
        run_s2_button = st.button("Run Simulation", disabled=(client is None))
        
    with right_c:
        st.markdown("### Execution Terminal Logs")
        terminal_placeholder = st.empty()
        
        st.markdown("### Agent Output Description")
        agent_placeholder = st.empty()

    if client and run_s2_button:
        terminal_lines = []
        
        def log_to_terminal(level, msg):
            timestamp = time.strftime("%H:%M:%S")
            css_class = f"terminal-line-{level.lower()}"
            line = f'<div>[{timestamp}] <span class="{css_class}">[{level}] {msg}</span></div>'
            terminal_lines.append(line)
            # Render to st
            terminal_placeholder.markdown(
                f'<div class="terminal-container">{"".join(terminal_lines)}</div>',
                unsafe_allow_html=True
            )
            time.sleep(0.1)

        log_to_terminal("INFO", f"Initiating query: 'Where is my order {order_id}?'")
        
        # 1. First model call
        log_to_terminal("DEBUG", "Calling Claude to request tool call...")
        res = client.messages.create(
            model=model_selector,
            max_tokens=400,
            messages=[{"role": "user", "content": f"Where is my order {order_id}?"}],
            tools=[{
                "name": "get_order_status",
                "description": "Retrieve status of an existing order ID.",
                "input_schema": {
                    "type": "object",
                    "properties": {"order_id": {"type": "string"}},
                    "required": ["order_id"]
                }
            }],
            tool_choice={"type": "auto"}
        )
        
        tool_call = next((c for c in res.content if c.type == "tool_use"), None)
        
        if not tool_call:
            log_to_terminal("INFO", "Model responded directly without tool call.")
            agent_placeholder.markdown(f'<div class="card">{res.content[0].text}</div>', unsafe_allow_html=True)
        else:
            log_to_terminal("INFO", f"Model requested 'get_order_status' for order_id: '{order_id}'")
            
            # 2. Run the retry loop manually with terminal updates
            max_attempts = 4
            delay = 0.3
            attempt_count = 0
            final_result = None
            
            for attempt in range(1, max_attempts + 1):
                attempt_count += 1
                log_to_terminal("DEBUG", f"Executing Retry Loop attempt {attempt} of {max_attempts}...")
                
                try:
                    # Mock Service Call
                    data = orders_service_mock(order_id, attempt_count)
                    log_to_terminal("SUCCESS", f"Service succeeded on attempt {attempt}.")
                    final_result = {"isError": False, **data}
                    break
                except ServiceError as err:
                    is_retryable = err.status in RETRYABLE_STATUSES
                    log_to_terminal("WARNING", f"Service threw ServiceError {err.status}: {err.message}")
                    
                    if is_retryable and attempt < max_attempts:
                        log_to_terminal("INFO", f"Error is transient. Backing off for {delay:.1f}s...")
                        time.sleep(delay)
                        delay *= 2
                        continue
                    
                    log_to_terminal("ERROR", f"Permanent failure or attempt limit exceeded.")
                    final_result = {
                        "isError": True,
                        "isRetryable": is_retryable,
                        "status": err.status,
                        "error": err.message
                    }
                    break
            
            # Show the final envelope in terminal
            log_to_terminal("SUCCESS", f"Execution envelope returned: {json.dumps(final_result)}")
            
            # 3. Feed the tool result back to the model
            log_to_terminal("DEBUG", "Submitting structured envelope to Claude...")
            final_res = client.messages.create(
                model=model_selector,
                max_tokens=400,
                messages=[
                    {"role": "user", "content": f"Where is my order {order_id}?"},
                    {"role": "assistant", "content": res.content},
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": tool_call.id,
                                "content": json.dumps(final_result),
                                "is_error": final_result["isError"]
                            }
                        ]
                    }
                ],
                tools=[{
                    "name": "get_order_status",
                    "description": "Retrieve status of an existing order ID.",
                    "input_schema": {
                        "type": "object",
                        "properties": {"order_id": {"type": "string"}},
                        "required": ["order_id"]
                    }
                }]
            )
            log_to_terminal("SUCCESS", "Conversation resolved.")
            agent_placeholder.markdown(f'<div class="card">{final_res.content[0].text}</div>', unsafe_allow_html=True)

# ---------------------------------------------------------------------
# TAB 3: SELECTION CONTROL (S3)
# ---------------------------------------------------------------------
with tab3:
    st.subheader("Exercise 3: Selection Control and Turn Scoping")
    st.markdown(
        "Using `tool_choice` constraints changes the options available to the model. "
        "A **FORCED** tool choice enforces that a specific triage tool runs, guaranteeing clean routing metadata."
    )
    
    col_input, col_action = st.columns([2, 1])
    with col_input:
        selected_ticket = st.selectbox("Select Support Ticket Content:", SAMPLE_TICKETS)
    with col_action:
        run_s3_button = st.button("Evaluate Selection Modes", disabled=(client is None))
        
    terminal_s3_placeholder = st.empty()

    if client and run_s3_button:
        terminal_lines = []
        def log_s3(level, msg):
            timestamp = time.strftime("%H:%M:%S")
            css_class = f"terminal-line-{level.lower()}"
            line = f'<div>[{timestamp}] <span class="{css_class}">[{level}] {msg}</span></div>'
            terminal_lines.append(line)
            terminal_s3_placeholder.markdown(
                f'<div class="terminal-container">{"".join(terminal_lines)}</div>',
                unsafe_allow_html=True
            )
            time.sleep(0.1)

        log_s3("INFO", f"Triage Ticket Submitted: '{selected_ticket}'")
        
        c_auto, c_any, c_forced = st.columns(3)
        
        # 1. AUTO
        log_s3("DEBUG", "1. Evaluating under AUTO choice (Model decides whether to reply or use any tool)...")
        res_auto = client.messages.create(
            model=model_selector,
            max_tokens=400,
            system="You are NorthPeak's customer triage assistant. Help triage support tickets using your tools.",
            messages=[{"role": "user", "content": selected_ticket}],
            tools=TICKET_TOOLS,
            tool_choice={"type": "auto"}
        )
        calls_auto = [c for c in res_auto.content if c.type == "tool_use"]
        if calls_auto:
            log_s3("INFO", f"   AUTO result: Model called tool '{calls_auto[0].name}'")
        else:
            log_s3("WARNING", "   AUTO result: Model output raw conversational text directly (skipped tools)")
            
        # 2. ANY
        log_s3("DEBUG", "2. Evaluating under ANY choice (Model must call a tool, but selects which one)...")
        res_any = client.messages.create(
            model=model_selector,
            max_tokens=400,
            system="You are NorthPeak's customer triage assistant. Help triage support tickets using your tools.",
            messages=[{"role": "user", "content": selected_ticket}],
            tools=TICKET_TOOLS,
            tool_choice={"type": "any"}
        )
        calls_any = [c for c in res_any.content if c.type == "tool_use"]
        if calls_any:
            log_s3("INFO", f"   ANY result: Model selected tool '{calls_any[0].name}'")
        else:
            log_s3("ERROR", "   ANY result: Model failed to select tool")
            
        # 3. FORCED
        log_s3("DEBUG", "3. Evaluating under FORCED choice (Model MUST call classify_ticket)...")
        res_forced = client.messages.create(
            model=model_selector,
            max_tokens=400,
            system="You are NorthPeak's customer triage assistant. Help triage support tickets using your tools.",
            messages=[{"role": "user", "content": selected_ticket}],
            tools=TICKET_TOOLS,
            tool_choice={"type": "tool", "name": "classify_ticket"}
        )
        calls_forced = [c for c in res_forced.content if c.type == "tool_use"]
        if calls_forced:
            log_s3("SUCCESS", f"   FORCED result: Model strictly executed '{calls_forced[0].name}' with parameters")
        else:
            log_s3("ERROR", "   FORCED result: Model failed to execute tool")
            
        log_s3("SUCCESS", "All modes processed successfully.")

        # Render UI Columns
        for mode_name, res in [("auto", res_auto), ("any", res_any), ("FORCED", res_forced)]:
            tool_calls = [c for c in res.content if c.type == "tool_use"]
            col = c_auto if mode_name == "auto" else (c_any if mode_name == "any" else c_forced)
            with col:
                st.markdown(f'<div class="card"><h4>Mode: {mode_name.upper()}</h4>', unsafe_allow_html=True)
                if tool_calls:
                    st.markdown(f'<span class="badge-ok">Called Tool</span> <b><code>{tool_calls[0].name}</code></b>', unsafe_allow_html=True)
                    st.json(tool_calls[0].input)
                else:
                    st.markdown('<span class="badge-miss">Direct Text Output</span>', unsafe_allow_html=True)
                    st.write(res.content[0].text)
                st.markdown('</div>', unsafe_allow_html=True)
