"""
Native Claude Agent SDK Orchestrator (LLM Master Agent)
=============================================================================
This script demonstrates the native Claude Agent SDK Multi-Agent flow, where
Claude acts as the central Master Agent (Coordinator) and dynamically
delegates work to specialized subagents (ddl-parser, glossary-writer,
glossary-reviewer).

It fully implements the seven core agentic stages:
    S1: Agentic Loop (multi-turn SDK generator loop)
    S2: Orchestration (dynamic LLM coordinator)
    S3: Context Passing (structured schema handoffs)
    S4: Step Enforcement (state-gated pre-tool hooks)
    S5: Hooks (interception and audit logs)
    S6: Decomposition (Fixed and Adaptive modes)
    S7: Session State (Save, resume, fork, and summary)
=============================================================================
"""

import argparse
import asyncio
import json
import logging
import os
import sys
import uuid
import re
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Literal, Optional

# Set up logging format and logger
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S"
)
logger = logging.getLogger("NativeOrchestrator")

# Load environment variables
if os.path.exists(".env"):
    with open(".env") as f:
        for line in f:
            if line.strip() and not line.startswith("#"):
                key, val = line.strip().split("=", 1)
                os.environ[key] = val.strip("'\"")

# Import from the Claude Agent SDK
from claude_agent_sdk import (
    query,
    ClaudeSDKClient,
    ClaudeAgentOptions,
    HookMatcher,
    HookContext,
    ResultMessage,
    AssistantMessage,
    AgentDefinition,
)

# =============================================================================
# INPUT LAYER
# =============================================================================

def load_ddl_files(ddl_folder: Path) -> dict[str, str]:
    if not ddl_folder.exists():
        raise FileNotFoundError(f"DDL folder not found: {ddl_folder}")
    sql_files = sorted(ddl_folder.glob("*.sql"))
    if not sql_files:
        raise ValueError(f"No .sql files found in {ddl_folder}")
    return {f.name: f.read_text(encoding="utf-8") for f in sql_files}

# =============================================================================
# S3 — CONTEXT PASSING: TYPED HANDOFF DATA SCHEMAS
# =============================================================================

@dataclass
class ParsedColumn:
    name: str
    data_type: str
    nullable: bool
    is_primary_key: bool
    is_foreign_key: bool
    references: Optional[str] = None

@dataclass
class ParsedTable:
    table_name: str
    columns: list[ParsedColumn] = field(default_factory=list)
    source_file: str = ""

@dataclass
class GlossaryEntry:
    table_name: str
    column_name: str
    data_type: str
    business_term: str
    definition: str
    sensitivity: str  # public | internal | confidential | pii

@dataclass
class GlossaryReview:
    approved: bool
    issues: list[str] = field(default_factory=list)
    revised_entries: list[GlossaryEntry] = field(default_factory=list)

# =============================================================================
# S7 — SESSION STATE & PERSISTENCE
# =============================================================================

@dataclass
class GlossaryPipelineState:
    session_id: str
    parsed_tables: dict[str, Any] = field(default_factory=dict)
    glossary_entries: dict[str, list[Any]] = field(default_factory=dict)
    reviews: dict[str, Any] = field(default_factory=dict)

def save_state_to_disk(state: GlossaryPipelineState) -> None:
    path = Path("glossary_output") / f"state_{state.session_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        data = {
            "session_id": state.session_id,
            "parsed_tables": state.parsed_tables,
            "glossary_entries": state.glossary_entries,
            "reviews": state.reviews,
        }
        json.dump(data, f, indent=2)
    log_success(f"[S7/Session State] Saved pipeline checkpoint to: {path}")

def load_state_from_disk(session_id: str) -> GlossaryPipelineState:
    path = Path("glossary_output") / f"state_{session_id}.json"
    if not path.exists():
        log_warning(f"No existing checkpoint found at {path}, initiating empty state.")
        return GlossaryPipelineState(session_id=session_id)
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
        log_success(f"[S7/Session State] Loaded state checkpoint from: {path}")
        return GlossaryPipelineState(
            session_id=data.get("session_id", session_id),
            parsed_tables=data.get("parsed_tables", {}),
            glossary_entries=data.get("glossary_entries", {}),
            reviews=data.get("reviews", {}),
        )

# =============================================================================
# ANSI COLOR LOGGING UTILITIES
# =============================================================================

CURRENT_SESSION_ID = "None"

class Colors:
    BLUE = "\033[94m"     # Coordinator / Master
    GREEN = "\033[92m"    # Success / Output
    YELLOW = "\033[93m"   # Subagents / Action
    CYAN = "\033[96m"     # Hooks / Interception
    RED = "\033[91m"      # Errors / Warnings
    BOLD = "\033[1m"
    RESET = "\033[0m"

def log_master(msg: str):
    print(f"\n{Colors.BLUE}{Colors.BOLD}[MASTER/COORDINATOR] [Session: {CURRENT_SESSION_ID}] {msg}{Colors.RESET}")

def log_subagent(msg: str):
    print(f"  {Colors.YELLOW}[DELEGATION] [Session: {CURRENT_SESSION_ID}] {msg}{Colors.RESET}")

def log_hook(msg: str):
    print(f"{Colors.CYAN}[S5/AUDIT HOOK] [Session: {CURRENT_SESSION_ID}] {msg}{Colors.RESET}")

def log_success(msg: str):
    print(f"\n{Colors.GREEN}{Colors.BOLD}[SUCCESS] [Session: {CURRENT_SESSION_ID}] {msg}{Colors.RESET}")

def log_warning(msg: str):
    print(f"{Colors.RED}[WARNING] [Session: {CURRENT_SESSION_ID}] {msg}{Colors.RESET}")

# =============================================================================
# S2 — SPECIALIZED AGENT DEFINITIONS (SUBAGENTS)
# =============================================================================

DDL_PARSER_AGENT = AgentDefinition(
    description="Extracts structured schema from raw SQL DDL",
    prompt=(
        "You are a SQL schema extraction specialist. Given a raw CREATE "
        "TABLE statement, extract its exact structure. Do not invent "
        "columns or constraints that are not present in the DDL. Respond "
        "ONLY with JSON matching this schema, no prose, no markdown fences:\n"
        '{"table_name": str, "columns": ['
        '{"name": str, "data_type": str, "nullable": bool, '
        '"is_primary_key": bool, "is_foreign_key": bool, '
        '"references": str|null}]}'
    ),
    tools=[]
)

GLOSSARY_WRITER_AGENT = AgentDefinition(
    description="Writes business glossary definitions for schema columns",
    prompt=(
        "You are a data governance analyst who writes clear, accurate "
        "business glossary entries for database columns. Base every "
        "definition strictly on the column name, data type, and "
        "constraints provided — never fabricate business meaning that "
        "isn't inferable from the schema. Flag likely PII columns "
        "(names, emails, SSNs, addresses, phone numbers, DOB) as "
        'sensitivity "pii". Respond ONLY with a JSON array matching:\n'
        '[{"table_name": str, "column_name": str, "data_type": str, '
        '"business_term": str, "definition": str, '
        '"sensitivity": "public"|"internal"|"confidential"|"pii"}]'
    ),
    tools=[]
)

GLOSSARY_REVIEWER_AGENT = AgentDefinition(
    description="Reviews glossary entries for accuracy and consistency",
    prompt=(
        "You are a meticulous reviewer of data glossaries. Check that "
        "every definition is consistent with its data type and name, "
        "that PII is correctly flagged, and that terminology is "
        "consistent across tables (e.g. the same concept isn't given two "
        "different business terms). Respond ONLY with JSON matching:\n"
        '{"approved": bool, "issues": [str], "revised_entries": [...]} '
        "where revised_entries uses the same shape as the input entries, "
        "corrected where needed."
    ),
    tools=[]
)

# =============================================================================
# S4 + S5 — HOOK AUDITING AND GATING
# =============================================================================

def make_gate_hook(state: GlossaryPipelineState, loaded_tables: list[str]):
    async def gate_hook(
        input_data: dict[str, Any],
        tool_use_id: Optional[str],
        context: HookContext,
    ) -> dict[str, Any]:
        """S4/S5: PreToolUse hook acting as a safety gate for stages sequence."""
        global CURRENT_SESSION_ID
        CURRENT_SESSION_ID = input_data.get("session_id") or state.session_id
        
        tool_name = input_data.get("tool_name", "")
        tool_input = input_data.get("tool_input", {})
        
        if tool_name == "Agent":
            subagent = tool_input.get("subagent_type") or tool_input.get("agent") or "unknown"
            prompt_text = tool_input.get("prompt", "")
            desc = tool_input.get("description", "")
            
            # Find target tables
            target_tables = [t for t in loaded_tables if t.lower() in desc.lower() or t.lower() in prompt_text.lower()]
            if not target_tables:
                target_tables = loaded_tables
                
            # Enforce S4 Gating
            if subagent == "glossary-writer":
                for table in target_tables:
                    if table not in state.parsed_tables:
                        log_warning(f"[S4: Step Enforcement] Gate Blocked: glossary-writer called for '{table}' before DDL parsing completed.")
                        return {
                            "hookSpecificOutput": {
                                "hookEventName": "PreToolUse",
                                "permissionDecision": "deny",
                                "permissionDecisionReason": f"GATED: Cannot generate glossary for '{table}' because DDL parsing has not completed."
                            }
                        }
            elif subagent == "glossary-reviewer":
                for table in target_tables:
                    if table not in state.glossary_entries:
                        log_warning(f"[S4: Step Enforcement] Gate Blocked: glossary-reviewer called for '{table}' before definition completed.")
                        return {
                            "hookSpecificOutput": {
                                "hookEventName": "PreToolUse",
                                "permissionDecision": "deny",
                                "permissionDecisionReason": f"GATED: Cannot review glossary for '{table}' because business entries have not been written."
                            }
                        }
                        
            # Log successful passing of the gate
            print(f"\n{Colors.CYAN}{Colors.BOLD}{'='*80}{Colors.RESET}")
            if subagent == "ddl-parser":
                log_hook("[S5: Hooks] [S4: Step Enforcement] [PHASE 1: DDL PARSING STAGE] - Initiated to convert raw SQL scripts into structured JSON schemas.")
            elif subagent == "glossary-writer":
                log_hook("[S5: Hooks] [S4: Step Enforcement] [PHASE 2: GLOSSARY WRITING STAGE] - Initiated to generate business terminology, definitions, and PII sensitivity classifications.")
            elif subagent == "glossary-reviewer":
                log_hook("[S5: Hooks] [S4: Step Enforcement] [PHASE 3: GLOSSARY REVIEW STAGE] - Initiated to audit the generated glossary against data quality rules, and correct discrepancies.")
            else:
                log_hook(f"[S5: Hooks] [S4: Step Enforcement] [DELEGATION STAGE] - Initiated subagent '{subagent}' task.")
            
            log_subagent(f"[S2: Orchestration] Target Subagent: {subagent}")
            log_subagent(f"[S2: Orchestration] Task Description: {desc}")
            
            prompt_snippet = prompt_text[:250].replace("\n", " ")
            log_subagent(f"[S3: Context Passing] Context Handoff (Prompt snippet): {prompt_snippet}...")
            print(f"{Colors.CYAN}{Colors.BOLD}{'='*80}{Colors.RESET}\n")
            
        return {}
    return gate_hook

def make_post_tool_hook(state: GlossaryPipelineState, loaded_tables: list[str]):
    async def post_tool_hook(
        input_data: dict[str, Any],
        tool_use_id: Optional[str],
        context: HookContext,
    ) -> dict[str, Any]:
        """S7: PostToolUse hook mapping outcomes back to local session state."""
        global CURRENT_SESSION_ID
        CURRENT_SESSION_ID = input_data.get("session_id") or state.session_id
        
        tool_name = input_data.get("tool_name", "")
        tool_input = input_data.get("tool_input", {})
        
        if tool_name == "Agent":
            subagent = tool_input.get("subagent_type") or tool_input.get("agent") or "unknown"
            prompt_text = tool_input.get("prompt", "")
            desc = tool_input.get("description", "")
            
            target_tables = [t for t in loaded_tables if t.lower() in desc.lower() or t.lower() in prompt_text.lower()]
            if not target_tables:
                target_tables = loaded_tables
                
            # Update state based on finished agent task
            if subagent == "ddl-parser":
                for table in target_tables:
                    state.parsed_tables[table] = {"table_name": table, "source_file": f"{table}.sql"}
                    log_success(f"[S5: Hooks] [S7: Session State] Marked table '{table}' as PARSED.")
            elif subagent == "glossary-writer":
                for table in target_tables:
                    state.glossary_entries[table] = [{"table_name": table}]
                    log_success(f"[S5: Hooks] [S7: Session State] Marked table '{table}' as DEFINED.")
            elif subagent == "glossary-reviewer":
                for table in target_tables:
                    state.reviews[table] = {"approved": True}
                    log_success(f"[S5: Hooks] [S7: Session State] Marked table '{table}' as REVIEWED.")
                    
            save_state_to_disk(state)
            
        return {}
    return post_tool_hook

# =============================================================================
# ORCHESTRATION PIPELINE
# =============================================================================

def extract_json_data(text: str) -> Any:
    # 1. Try to find markdown code block first
    code_block_match = re.search(r"```json\s*(.*?)\s*```", text, re.DOTALL)
    if code_block_match:
        try:
            return json.loads(code_block_match.group(1).strip())
        except Exception:
            pass

    # 2. Try first { and last }
    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
        candidate = text[first_brace:last_brace+1]
        try:
            return json.loads(candidate)
        except Exception:
            pass

    # 3. Try first [ and last ]
    first_bracket = text.find("[")
    last_bracket = text.rfind("]")
    if first_bracket != -1 and last_bracket != -1 and last_bracket > first_bracket:
        candidate = text[first_bracket:last_bracket+1]
        try:
            return json.loads(candidate)
        except Exception:
            pass

    raise ValueError("No valid JSON object or array found.")

async def run_master_orchestrator(
    ddl_files: dict[str, str],
    mode: str,
    state: GlossaryPipelineState,
    options_extra: dict[str, Any] = {}
) -> None:
    global CURRENT_SESSION_ID
    CURRENT_SESSION_ID = state.session_id
    loaded_tables = [Path(f).stem for f in ddl_files.keys()]
    
    # Configure prompts based on S6 Decomposition modes
    if mode == "fixed":
        log_master("[S6: Decomposition] Pipeline Mode: FIXED (Sequential Processing)")
        mode_instructions = (
            "You MUST execute in FIXED Mode. Process each DDL file sequentially, one by one. "
            "For each file, you must run the entire pipeline (Parser -> Writer -> Reviewer) "
            "before moving to the next. Do not invoke multiple subagents in parallel or out of order."
        )
    else:
        log_master("[S6: Decomposition] Pipeline Mode: ADAPTIVE (Relational Dependency Grouping)")
        mode_instructions = (
            "You MUST execute in ADAPTIVE Mode. Analyze foreign key relationships first. "
            "Group related tables (e.g. customers and orders) so their schemas can be parsed, "
            "defined, and reviewed together. This ensures relational context is preserved. "
            "Independent table groups can be processed in parallel."
        )

    formatted_ddl = json.dumps(ddl_files, indent=2)
    
    # Core prompt for the Master Agent (LLM Coordinator)
    coordinator_prompt = (
        "You are the Master Data Governance Coordinator. Your goal is to analyze the "
        "provided database DDL files and produce a validated, audited business glossary.\n\n"
        f"{mode_instructions}\n\n"
        "Here are the rules you MUST follow:\n"
        "1. For each table, delegate the raw SQL DDL to the 'ddl-parser' subagent to extract the schema.\n"
        "2. Pass the parsed schema from the 'ddl-parser' to the 'glossary-writer' subagent to generate entries.\n"
        "3. Send the generated glossary entries to the 'glossary-reviewer' subagent for approval.\n"
        "4. If the reviewer reports issues, revise the entries or ask for correction.\n"
        "5. Output the finalized consolidated glossary for all tables in a single JSON block.\n\n"
        f"Database DDL files:\n{formatted_ddl}"
    )

    # Configure native options including S4/S5 hooks and custom session fields
    options = ClaudeAgentOptions(
        system_prompt=(
            "You are a master coordinator. You coordinate a team of three subagents: "
            "'ddl-parser', 'glossary-writer', and 'glossary-reviewer' using the Agent tool. "
            "At the end of your run, output a single JSON array containing all glossary entries."
        ),
        allowed_tools=["Agent"],
        agents={
            "ddl-parser": DDL_PARSER_AGENT,
            "glossary-writer": GLOSSARY_WRITER_AGENT,
            "glossary-reviewer": GLOSSARY_REVIEWER_AGENT,
        },
        hooks={
            "PreToolUse": [
                HookMatcher(hooks=[make_gate_hook(state, loaded_tables)])
            ],
            "PostToolUse": [
                HookMatcher(hooks=[make_post_tool_hook(state, loaded_tables)])
            ]
        },
        **options_extra
    )

    log_master("[S1: Agentic Loop] [S2: Orchestration] Starting Native Claude Agent SDK Orchestration loop...")
    
    collected_text = ""
    async for message in query(prompt=coordinator_prompt, options=options):
        msg_type = type(message).__name__
        
        if msg_type == "AssistantMessage":
            for block in message.content:
                block_type = getattr(block, "type", type(block).__name__)
                if block_type == "ThinkingBlock":
                    log_master("Coordinator is planning/thinking...")
                elif block_type == "TextBlock" and block.text:
                    collected_text += block.text
                    print(f"{Colors.BLUE}{block.text}{Colors.RESET}", end="", flush=True)
        elif msg_type == "ResultMessage":
            # Save the session ID natively returned by the result message
            state.session_id = message.session_id
            save_state_to_disk(state)
            
            if message.is_error:
                log_warning(f"Orchestration session failed: {message.subtype}")
            else:
                log_success(f"Orchestration completed successfully! Session ID: {message.session_id}")

    if collected_text:
        print("\n")
        logger.info("Extracting final glossary from coordinator output...")
        
        try:
            parsed_data = extract_json_data(collected_text)
            
            # Normalize to list of entries
            parsed_json = []
            if isinstance(parsed_data, list):
                parsed_json = parsed_data
            elif isinstance(parsed_data, dict):
                # Check for nested arrays
                for key in ["revised_entries", "entries", "glossary", "columns"]:
                    if key in parsed_data and isinstance(parsed_data[key], list):
                        parsed_json = parsed_data[key]
                        break
                else:
                    parsed_json = [parsed_data]
            
            if parsed_json:
                output_dir = Path("glossary_output")
                output_dir.mkdir(parents=True, exist_ok=True)
                
                # Write native JSON
                json_file = output_dir / "glossary_native.json"
                json_file.write_text(json.dumps(parsed_json, indent=2), encoding="utf-8")
                log_success(f"Wrote native glossary JSON to: {json_file}")
                
                # Write native Markdown
                md_file = output_dir / "glossary_native.md"
                with md_file.open("w", encoding="utf-8") as f:
                    f.write("# Native Glossary Output\n\n")
                    for entry in parsed_json:
                        f.write(f"## {entry.get('table') or entry.get('table_name') or 'unknown'}.{entry.get('column') or entry.get('column_name') or 'unknown'}\n")
                        f.write(f"- **Data Type**: `{entry.get('data_type')}`\n")
                        f.write(f"- **Business Term**: {entry.get('business_term')}\n")
                        f.write(f"- **Sensitivity**: {entry.get('sensitivity')}\n")
                        f.write(f"- **Definition**: {entry.get('definition')}\n\n")
                log_success(f"Wrote native glossary MD to: {md_file}")
            else:
                log_warning("Extracted JSON data did not contain a valid glossary entries list.")
        except Exception as e:
            log_warning(f"Failed to parse or write final JSON output: {e}")

# =============================================================================
# ENTRY POINT
# =============================================================================

async def main() -> None:
    parser = argparse.ArgumentParser(description="Run Native Claude SDK Orchestrator.")
    parser.add_argument("ddl_folder", type=Path, nargs="?", help="Folder containing .sql DDL files")
    parser.add_argument("--mode", choices=["fixed", "adaptive"], default="fixed", help="Pipeline decomposition mode")
    parser.add_argument("--resume", type=str, help="Resume an existing session by ID")
    parser.add_argument("--fork", type=str, help="Fork an existing session by ID")
    parser.add_argument("--summarize", type=str, help="Summarize session state by ID")
    args = parser.parse_args()

    # Handle S7 Session Summary command
    if args.summarize:
        log_master(f"Summarizing session state for: {args.summarize}")
        options = ClaudeAgentOptions(resume=args.summarize)
        async for message in query(prompt="Provide a brief summary of the steps executed in this session.", options=options):
            if isinstance(message, AssistantMessage):
                for block in message.content:
                    if hasattr(block, "text") and block.text:
                        print(block.text, end="")
        print("\n")
        return

    # Initialize session state (S7)
    session_id = str(uuid.uuid4())
    extra_options = {}

    if args.resume:
        session_id = args.resume
        extra_options["resume"] = session_id
        state = load_state_from_disk(session_id)
    elif args.fork:
        session_id = args.fork
        extra_options["resume"] = session_id
        extra_options["fork_session"] = True
        state = load_state_from_disk(session_id)
    else:
        state = GlossaryPipelineState(session_id=session_id)

    global CURRENT_SESSION_ID
    CURRENT_SESSION_ID = session_id

    # Ensure we have DDL files to start a new or resumed flow
    if not args.ddl_folder:
        if Path("ddl_files").exists():
            args.ddl_folder = Path("ddl_files")
        elif Path("ddl_folder").exists():
            args.ddl_folder = Path("ddl_folder")
        elif args.resume or args.fork:
            # Re-read from default path if not supplied
            args.ddl_folder = Path("ddl_files")
        else:
            parser.error("ddl_folder is required when starting a new session.")

    ddl_files = load_ddl_files(args.ddl_folder)
    logger.info(f"Loaded {len(ddl_files)} DDL files.")

    # Run the orchestrator
    await run_master_orchestrator(
        ddl_files=ddl_files,
        mode=args.mode,
        state=state,
        options_extra=extra_options
    )

if __name__ == "__main__":
    asyncio.run(main())
