# Execution Guide: Native Claude SDK Multi-Agent Glossary Pipeline (S1-S7)

This document provides a comprehensive operational guide to the hardened **Native Claude Agent SDK Multi-Agent Pipeline** (`week_1_native_orchestrator.py`). It details how the seven agentic stages (S1-S7) are structured in the codebase and traces their corresponding console log footprints.

---

## 1. Pipeline Execution Flow Diagram

```mermaid
sequenceDiagram
    autonumber
    actor CLI as Operator (CLI)
    participant Master as Master Coordinator (Claude)
    participant Hook as Audit & Gate Hook (S4/S5)
    participant Broker as SDK Tool Broker (S2)
    participant Parser as ddl-parser Subagent
    participant Writer as glossary-writer Subagent
    participant Reviewer as glossary-reviewer Subagent
    participant State as Local Checkpoint Store (S7)

    CLI->>State: 1. Initialize / Load Session State
    State-->>CLI: Return state (Session ID)
    
    CLI->>Master: 2. Start Query Loop (S1) with DDL files & Mode (S6)
    activate Master
    
    Note over Master: Plan execution layout<br/>(Sequential Fixed vs Relational Adaptive)
    
    %% PHASE 1: PARSING
    Master->>Hook: 3. PreToolUse: Delegate to ddl-parser
    activate Hook
    Note over Hook: [S4 Gate Check] & [S5 Hook Log]<br/>Permit Parser run
    Hook-->>Master: allow
    deactivate Hook
    Master->>Broker: 4. Invoke Agent Tool
    activate Broker
    Broker->>Parser: Parse Raw SQL DDL
    activate Parser
    Parser-->>Broker: Structured JSON Schema
    deactivate Parser
    Broker-->>Master: Return schema
    deactivate Broker
    
    Master->>Hook: 5. PostToolUse: ddl-parser complete
    activate Hook
    Hook->>State: [S7] Update parsed_tables = PARSED
    State->>State: Save state_session_id.json
    Hook-->>Master: Done
    deactivate Hook

    %% PHASE 2: WRITING
    Master->>Hook: 6. PreToolUse: Delegate to glossary-writer
    activate Hook
    Note over Hook: [S4 Gate Check]<br/>Verifies table is PARSED
    Hook-->>Master: allow
    deactivate Hook
    Master->>Broker: 7. Invoke Agent Tool
    activate Broker
    Broker->>Writer: Generate Business Definitions
    activate Writer
    Writer-->>Broker: Glossary entries array
    deactivate Writer
    Broker-->>Master: Return glossary entries
    deactivate Broker
    
    Master->>Hook: 8. PostToolUse: glossary-writer complete
    activate Hook
    Hook->>State: [S7] Update glossary_entries = DEFINED
    State->>State: Save state_session_id.json
    Hook-->>Master: Done
    deactivate Hook

    %% PHASE 3: REVIEWING
    Master->>Hook: 9. PreToolUse: Delegate to glossary-reviewer
    activate Hook
    Note over Hook: [S4 Gate Check]<br/>Verifies glossary is DEFINED
    Hook-->>Master: allow
    deactivate Hook
    Master->>Broker: 10. Invoke Agent Tool
    activate Broker
    Broker->>Reviewer: Audit Glossary Entries
    activate Reviewer
    Reviewer-->>Broker: Quality report & revisions
    deactivate Reviewer
    Broker-->>Master: Return review verdict
    deactivate Broker
    
    Master->>Hook: 11. PostToolUse: glossary-reviewer complete
    activate Hook
    Hook->>State: [S7] Update reviews = REVIEWED
    State->>State: Save state_session_id.json
    Hook-->>Master: Done
    deactivate Hook
    
    Master->>CLI: 12. Consolidate output & Return final ResultMessage
    deactivate Master
```

---

## 2. Deep Dive: Coding & Logging of the 7 Agentic Stages

### S1 — Agentic Loop
* **The Concept**: Native async query generator loops that handle multi-turn conversations and inspect termination options (`ResultMessage`).
* **Code Implementation**:
  ```python
  async for message in query(prompt=coordinator_prompt, options=options):
      msg_type = type(message).__name__
      if msg_type == "ResultMessage":
          # Natively capture final status and execution session ID
          state.session_id = message.session_id
  ```
* **Console Log Output**:
  ```text
  [MASTER/COORDINATOR] [Session: 50127b00-7301-40e8-93c9-d87c06d452b2] [S1: Agentic Loop] [S2: Orchestration] Starting Native Claude Agent SDK Orchestration loop...
  [MASTER/COORDINATOR] [Session: 50127b00-7301-40e8-93c9-d87c06d452b2] [S1: Agentic Loop] Coordinator is planning/thinking...
  [SUCCESS] [Session: 50127b00-7301-40e8-93c9-d87c06d452b2] [S1: Agentic Loop] [S7: Session State] Orchestration completed successfully! Session ID: 50127b00-7301-40e8-93c9-d87c06d452b2
  ```

### S2 — Orchestration (Subagent Team)
* **The Concept**: The Master LLM dynamically invokes specialized subagents as tools to split complex tasks.
* **Code Implementation**:
  ```python
  options = ClaudeAgentOptions(
      allowed_tools=["Agent"],
      agents={
          "ddl-parser": DDL_PARSER_AGENT,
          "glossary-writer": GLOSSARY_WRITER_AGENT,
          "glossary-reviewer": GLOSSARY_REVIEWER_AGENT,
      }
  )
  ```
* **Console Log Output**:
  ```text
  [DELEGATION] [Session: 50127b00-7301-40e8-93c9-d87c06d452b2] [S2: Orchestration] Target Subagent: glossary-reviewer
  [DELEGATION] [Session: 50127b00-7301-40e8-93c9-d87c06d452b2] [S2: Orchestration] Task Description: Review orders glossary
  ```

### S3 — Context Passing
* **The Concept**: Isolated subagents receive structured contextual handoffs generated dynamically by the Master.
* **Code Implementation**:
  ```python
  # Intercepted inside the hook's input data:
  prompt_text = tool_input.get("prompt", "")
  ```
* **Console Log Output**:
  ```text
  [DELEGATION] [Session: 50127b00-7301-40e8-93c9-d87c06d452b2] [S3: Context Passing] Context Handoff (Prompt snippet): Review the following business glossary entries for the 'orders' table for accuracy, consistency...
  ```

### S4 — Step Enforcement
* **The Concept**: Programmatic state-gates that audit incoming subagent requests and deny execution if pipeline dependencies are violated.
* **Code Implementation**:
  ```python
  if subagent == "glossary-writer" and table not in state.parsed_tables:
      log_warning(f"[S4: Step Enforcement] Gate Blocked: glossary-writer called for '{table}' before DDL parsing completed.")
      return {
          "hookSpecificOutput": {
              "permissionDecision": "deny",
              "permissionDecisionReason": "DDL parsing must complete first."
          }
      }
  ```
* **Console Log Output**:
  ```text
  [WARNING] [Session: 50127b00-7301-40e8-93c9-d87c06d452b2] [S4: Step Enforcement] Gate Blocked: glossary-writer called for 'orders' before DDL parsing completed.
  ```

### S5 — Hooks (Interception)
* **The Concept**: Registering lifecycle hooks (`PreToolUse`, `PostToolUse`) to monitor tool calls and execute gating and state-sync tasks.
* **Code Implementation**:
  ```python
  hooks={
      "PreToolUse": [HookMatcher(hooks=[make_gate_hook(state, loaded_tables)])],
      "PostToolUse": [HookMatcher(hooks=[make_post_tool_hook(state, loaded_tables)])]
  }
  ```
* **Console Log Output**:
  ```text
  [S5/AUDIT HOOK] [Session: 50127b00-7301-40e8-93c9-d87c06d452b2] [S5: Hooks] [S4: Step Enforcement] [PHASE 3: GLOSSARY REVIEW STAGE] - Initiated to audit the generated glossary...
  [SUCCESS] [Session: 50127b00-7301-40e8-93c9-d87c06d452b2] [S5: Hooks] [S7: Session State] Marked table 'orders' as REVIEWED.
  ```

### S6 — Decomposition
* **The Concept**: Decomposing large relational schemas using predefined logic paths: FIXED sequential loop vs ADAPTIVE dependency-aware parallel processing.
* **Code Implementation**:
  ```python
  if mode == "fixed":
      mode_instructions = "Process each DDL file sequentially, one by one..."
  else:
      mode_instructions = "Analyze foreign key relationships first. Group related tables..."
  ```
* **Console Log Output**:
  ```text
  [MASTER/COORDINATOR] [Session: 50127b00-7301-40e8-93c9-d87c06d452b2] [S6: Decomposition] Pipeline Mode: FIXED (Sequential Processing)
  ```

### S7 — Session State
* **The Concept**: Local serialization checkpointers coupled with native Claude SDK session loading, resume, fork, and summary logic.
* **Code Implementation**:
  ```python
  # Save state locally
  save_state_to_disk(state)
  # Native resume & fork
  options = ClaudeAgentOptions(resume=session_id, fork_session=is_fork)
  ```
* **Console Log Output**:
  ```text
  [SUCCESS] [Session: 50127b00-7301-40e8-93c9-d87c06d452b2] [S7: Session State] Saved pipeline checkpoint to: glossary_output\state_50127b00-7301-40e8-93c9-d87c06d452b2.json
  ```

---

## 3. CLI Command Guide

Ensure you have your environment set up with `ANTHROPIC_API_KEY`. You can run the orchestrator using the following operations:

*   **Start a New Sequential Pipeline (Fixed Mode)**:
    ```bash
    py week_1_native_orchestrator.py ddl_files --mode fixed
    ```
*   **Resume a Blocked or Stalled Pipeline Session**:
    ```bash
    py week_1_native_orchestrator.py ddl_files --resume <session_id>
    ```
*   **Fork a Session into a Customized Run (e.g., tailored style)**:
    ```bash
    py week_1_native_orchestrator.py ddl_files --fork <session_id>
    ```
*   **Summarize Session Steps and Completed State**:
    ```bash
    py week_1_native_orchestrator.py --summarize <session_id>
    ```
