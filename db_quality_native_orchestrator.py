"""
Native Claude Agent SDK DB Quality Orchestrator (LLM Master Agent)
=============================================================================
This script demonstrates the native Claude Agent SDK Multi-Agent flow applied
to Database Profiling & Data Quality Checks by connecting directly to the DB.

It fully implements the seven core agentic stages:
    S1: Agentic Loop (multi-turn SDK generator loop)
    S2: Orchestration (dynamic LLM coordinator)
    S3: Context Passing (structured schema and profile handoffs)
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
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Literal, Optional, Tuple, Dict, List

# Set up logging format and logger
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S"
)
logger = logging.getLogger("DBQualityOrchestrator")

# Load environment variables
if os.path.exists(".env"):
    with open(".env") as f:
        for line in f:
            if line.strip() and not line.startswith("#"):
                key, val = line.strip().split("=", 1)
                os.environ[key] = val.strip("'\"")

# Check and enforce database driver dependencies
try:
    import psycopg2
    PSYCOPG2_AVAILABLE = True
except ImportError:
    PSYCOPG2_AVAILABLE = False
    logger.warning("psycopg2 library not found. PostgreSQL/Supabase connections will fail unless installed.")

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
# DATABASE LINK (FORCED PSQL/SUPABASE DB CONNECTION)
# =============================================================================

class DBConnection:
    """
    Database connector specifically tailored for Supabase PostgreSQL.
    """
    def __init__(self, connection_string: str):
        if not connection_string:
            raise ValueError("[DB_LINK] Error: A valid PostgreSQL connection string must be provided. Mock databases are disabled.")
        if not PSYCOPG2_AVAILABLE:
            raise ImportError("[DB_LINK] Error: 'psycopg2' is not installed. Please run 'pip install psycopg2-binary' to connect to PostgreSQL/Supabase.")
        self.connection_string = connection_string
        self.conn = None
        self._initialize_connection()

    def _initialize_connection(self):
        try:
            logger.info("Initializing Supabase connection parsing...")
            dsn = self.clean_postgres_url(self.connection_string)
            self.conn = psycopg2.connect(dsn)
            # Ensure autocommit is off for transaction control
            self.conn.autocommit = False
            logger.info("Successfully established live connection to Supabase PostgreSQL.")
        except Exception as e:
            logger.error(f"Connection failed: {e}")
            raise ConnectionError(f"[DB_LINK] Error: Failed to connect to Supabase PostgreSQL: {e}")

    def clean_postgres_url(self, url: str) -> str:
        """Sanitizes raw Postgres URLs to robust flat keyword-value DSNs."""
        url = url.strip()
        if url.startswith("jdbc:"):
            url = url[5:]
        if url.startswith("postgresql://"):
            url = url[13:]
        elif url.startswith("postgres://"):
            url = url[11:]

        query_params = {}
        if "?" in url:
            url, query_str = url.split("?", 1)
            for pair in query_str.split("&"):
                if "=" in pair:
                    k, v = pair.split("=", 1)
                    query_params[k] = v

        user = query_params.get("user")
        password = query_params.get("password")

        if "@" in url:
            credentials, host_db = url.rsplit("@", 1)
            if ":" in credentials:
                user, password = credentials.split(":", 1)
            else:
                user = credentials
            url = host_db
        else:
            host_db = url

        port = 5432
        dbname = "postgres"

        if "/" in host_db:
            host_port, dbname = host_db.split("/", 1)
        else:
            host_port = host_db

        if ":" in host_port:
            host, port_str = host_port.split(":", 1)
            try:
                port = int(port_str)
            except ValueError:
                host = host_port
        else:
            host = host_port

        dsn_parts = []
        if host: dsn_parts.append(f"host={host}")
        if port: dsn_parts.append(f"port={port}")
        if dbname: dsn_parts.append(f"dbname={dbname}")
        if user: dsn_parts.append(f"user={user}")
        if password:
            escaped_password = password.replace("\\", "\\\\").replace("'", "\\'")
            dsn_parts.append(f"password='{escaped_password}'")

        return " ".join(dsn_parts)

    def get_cursor(self):
        return self.conn.cursor()

    def commit(self):
        self.conn.commit()

    def rollback(self):
        try:
            self.conn.rollback()
        except Exception:
            pass


# =============================================================================
# PROGRAMMATIC DATA PROFILING (INPUT LAYER)
# =============================================================================

def make_json_serializable(obj):
    import decimal
    import datetime
    if isinstance(obj, dict):
        return {k: make_json_serializable(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [make_json_serializable(x) for x in obj]
    elif isinstance(obj, decimal.Decimal):
        return float(obj)
    elif isinstance(obj, (datetime.date, datetime.datetime)):
        return obj.isoformat()
    elif isinstance(obj, bytes):
        return obj.decode("utf-8", errors="ignore")
    return obj

def profile_table(db: DBConnection, table_name: str) -> dict:
    """Profiles a table's data distribution programmatically."""
    cursor = db.get_cursor()
    try:
        # Get column names, datatypes, nullability
        cursor.execute("""
            SELECT column_name, data_type, is_nullable
            FROM information_schema.columns
            WHERE table_name = %s AND table_schema = 'public'
        """, (table_name,))
        columns_info = cursor.fetchall()
        if not columns_info:
            raise ValueError(f"Table '{table_name}' has no columns or doesn't exist.")

        columns = [col[0] for col in columns_info]
        types = {col[0]: col[1] for col in columns_info}
        nullables = {col[0]: col[2] == "YES" for col in columns_info}

        # Get total row count
        cursor.execute(f"SELECT COUNT(*) FROM {table_name}")
        row_count = cursor.fetchone()[0]

        stats = {}
        sample_data = []

        if row_count > 0:
            for col in columns:
                col_type = types[col]
                col_stats = {"null_count": 0, "distinct_count": 0}

                # Null counts
                cursor.execute(f"SELECT COUNT(*) FROM {table_name} WHERE {col} IS NULL")
                col_stats["null_count"] = cursor.fetchone()[0]

                # Distinct counts
                cursor.execute(f"SELECT COUNT(DISTINCT {col}) FROM {table_name}")
                col_stats["distinct_count"] = cursor.fetchone()[0]

                # Numeric metrics
                if any(num_t in col_type.lower() for num_t in ["int", "num", "real", "double", "prec", "dec"]):
                    cursor.execute(f"SELECT MIN({col}), MAX({col}), AVG({col}) FROM {table_name}")
                    min_val, max_val, avg_val = cursor.fetchone()
                    col_stats["min"] = float(min_val) if min_val is not None else None
                    col_stats["max"] = float(max_val) if max_val is not None else None
                    col_stats["avg"] = float(avg_val) if avg_val is not None else None
                # Char metrics
                elif "char" in col_type.lower() or "text" in col_type.lower():
                    cursor.execute(f"SELECT MIN(LENGTH({col})), MAX(LENGTH({col})) FROM {table_name} WHERE {col} IS NOT NULL")
                    min_len, max_len = cursor.fetchone()
                    col_stats["min_length"] = min_len
                    col_stats["max_length"] = max_len

                stats[col] = col_stats

            # 5 Sample rows
            cursor.execute(f"SELECT * FROM {table_name} LIMIT 5")
            raw_samples = cursor.fetchall()
            for row in raw_samples:
                sample_row = {}
                for idx, val in enumerate(row):
                    col_name = columns[idx]
                    sample_row[col_name] = str(val) if hasattr(val, "isoformat") else val
                sample_data.append(sample_row)

        return make_json_serializable({
            "table_name": table_name,
            "row_count": row_count,
            "columns": columns,
            "types": types,
            "nullables": nullables,
            "stats": stats,
            "sample": sample_data
        })
    except Exception as e:
        db.rollback()
        raise RuntimeError(f"Failed profiling table '{table_name}': {e}")


def get_primary_key(db: DBConnection, table_name: str) -> str:
    """Gets the primary key column name of a table from the information schema."""
    cursor = db.get_cursor()
    try:
        cursor.execute("""
            SELECT a.attname
            FROM   pg_index i
            JOIN   pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey)
            WHERE  i.indrelid = %s::regclass
            AND    i.indisprimary;
        """, (table_name,))
        row = cursor.fetchone()
        if row:
            return row[0]
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
    # Fallback to common PK naming conventions
    return "customer_id" if table_name == "customers" else "id"


# =============================================================================
# S3 — CONTEXT PASSING: TYPED HANDOFF DATA SCHEMAS
# =============================================================================

@dataclass
class TableQualityReport:
    table_name: str
    row_count: int = 0
    null_violations: Dict[str, int] = field(default_factory=dict)
    format_violations: Dict[str, int] = field(default_factory=dict)
    range_violations: Dict[str, int] = field(default_factory=dict)
    duplicate_count: int = 0
    foreign_key_violations: int = 0
    is_clean: bool = True

@dataclass
class DBQualityPipelineState:
    session_id: str
    profiles: dict[str, Any] = field(default_factory=dict)
    rules: dict[str, list[Any]] = field(default_factory=dict)
    audit_reports: dict[str, Any] = field(default_factory=dict)
    remediations: dict[str, Any] = field(default_factory=dict)
    manager_approval_granted: bool = False


# =============================================================================
# S7 — SESSION STATE & PERSISTENCE
# =============================================================================

def save_state_to_disk(state: DBQualityPipelineState) -> None:
    path = Path("db_quality_output") / f"state_{state.session_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        data = {
            "session_id": state.session_id,
            "profiles": state.profiles,
            "rules": state.rules,
            "audit_reports": state.audit_reports,
            "remediations": state.remediations,
            "manager_approval_granted": state.manager_approval_granted,
        }
        json.dump(data, f, indent=2)
    log_success(f"[S7/Session State] Saved pipeline checkpoint to: {path}")

def load_state_from_disk(session_id: str) -> DBQualityPipelineState:
    path = Path("db_quality_output") / f"state_{session_id}.json"
    if not path.exists():
        log_warning(f"No existing checkpoint found at {path}, initiating empty state.")
        return DBQualityPipelineState(session_id=session_id)
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
        log_success(f"[S7/Session State] Loaded state checkpoint from: {path}")
        return DBQualityPipelineState(
            session_id=data.get("session_id", session_id),
            profiles=data.get("profiles", {}),
            rules=data.get("rules", {}),
            audit_reports=data.get("audit_reports", {}),
            remediations=data.get("remediations", {}),
            manager_approval_granted=data.get("manager_approval_granted", False),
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
    print(f"{Colors.CYAN}[S5/HOOK INTERCEPTOR] [Session: {CURRENT_SESSION_ID}] {msg}{Colors.RESET}")

def log_success(msg: str):
    print(f"\n{Colors.GREEN}{Colors.BOLD}[SUCCESS] [Session: {CURRENT_SESSION_ID}] {msg}{Colors.RESET}")

def log_warning(msg: str):
    print(f"{Colors.RED}[WARNING] [Session: {CURRENT_SESSION_ID}] {msg}{Colors.RESET}")


# =============================================================================
# S5 — SECURITY INTERCEPTOR GUARDRAILS
# =============================================================================

def pre_query_execution_hook(sql_query: str) -> Tuple[bool, str]:
    """
    S5 Hook Interceptor.
    Checks SQL queries before database execution to block destructive queries (blacklist)
    and automatically injects safety limits for non-limited queries.
    """
    cleaned = sql_query.strip().upper()
    log_hook(f"[S5: Hooks] Inspecting SQL statement in transit: {sql_query[:80]}...")
    
    # 1. Security Blacklist Interceptor
    destructive_keywords = ["DROP", "TRUNCATE", "DELETE", "ALTER TABLE"]
    for keyword in destructive_keywords:
        if re.search(rf"\b{keyword}\b", cleaned):
            log_warning(f"BLOCKED query containing prohibited operation: {keyword}")
            return False, f"BLOCKED: Query contains destructive operation '{keyword}'."
            
    # 2. Automated Safe Injection Guardrail
    if cleaned.startswith("SELECT") and "LIMIT" not in cleaned:
        stripped = sql_query.strip().rstrip(";")
        modified_query = f"{stripped} LIMIT 100;"
        log_hook("[S5: Hooks] Injecting safety 'LIMIT 100' constraint on raw select query.")
        return True, modified_query
        
    return True, sql_query


# =============================================================================
# S2 — SPECIALIZED AGENT DEFINITIONS (SUBAGENTS)
# =============================================================================

DB_PROFILER_AGENT = AgentDefinition(
    description="Analyzes table schema and sample data to produce a statistical profile",
    prompt=(
        "You are an expert data profiler. Analyze the provided schema and sample data. "
        "Determine column characteristics (inferred semantics, nullability, unique values, value ranges/patterns). "
        "Respond ONLY with a JSON block describing the profile, no markdown fences, no prose."
    ),
    tools=[]
)

RULE_GENERATOR_AGENT = AgentDefinition(
    description="Generates dynamic data quality rules based on table profile",
    prompt=(
        "You are an advanced database quality engineer. Given the table schema and profiling stats, "
        "formulate a set of logical data quality validation rules (max 6). "
        "Identify the most critical columns that might contain errors (e.g. columns with NULL values, "
        "numeric fields that should be positive, status fields, email fields).\n\n"
        "Respond ONLY with a JSON array of rules, no prose, no markdown fences:\n"
        '[\n'
        '  {"column": "column_name", "rule_type": "null_check"|"min_value"|"max_value"|"format_regex"|"enum_whitelist"|"uniqueness"|"length_check"|"custom_sql_check", '
        '"parameter": any, "description": "brief explanation of rule"}\n'
        ']\n\n'
        "Valid rule parameters:\n"
        "- For min_value / max_value: numeric value\n"
        "- For format_regex: valid PostgreSQL regex pattern\n"
        "- For enum_whitelist: list of strings (e.g. ['A', 'B'])\n"
        "- For length_check: integer representing length\n"
        "- For custom_sql_check: boolean expression (e.g. 'amount > 0')\n"
        "- For null_check / uniqueness: set parameter to null"
    ),
    tools=[]
)

REMEDIATION_PLANNER_AGENT = AgentDefinition(
    description="Suggests remediation actions based on data quality audit results",
    prompt=(
        "You are a database quality remediation architect. Given the table profiling stats and audit report, "
        "suggest remediation actions to clean/repair these violations.\n\n"
        "Focus on:\n"
        "1. 'impute_nulls' for columns with null violations (specify a safe default value, e.g. 'Unknown', 0, '1970-01-01').\n"
        "2. 'quarantine_anomalies' for columns with format regex or boundary violations (target_val should be null).\n\n"
        "Respond ONLY with a JSON array of suggestions, no prose, no markdown fences:\n"
        '[\n'
        '  {"action_type": "impute_nulls"|"quarantine_anomalies", "column_name": "column_name", "target_val": any, "reasoning": "brief explanation"}\n'
        ']'
    ),
    tools=[]
)

DB_EXECUTOR_AGENT = AgentDefinition(
    description="Virtual database executor tool (intercepted by Hook)",
    prompt=(
        "You are a virtual database executor. You should never be executed directly because the PreToolUse hook intercepts "
        "calls to you, executes the queries/mutations against the database, and returns the result. If you are seeing this message, "
        "it means the hook did not run. Respond with a message saying: 'ERROR: PreToolUse hook failed to intercept. Direct execution is not supported.'"
    ),
    tools=[]
)


# =============================================================================
# S4 + S5 — HOOK AUDITING AND GATING
# =============================================================================

def make_gate_hook(state: DBQualityPipelineState, db: DBConnection, target_tables: list[str]):
    async def gate_hook(
        input_data: dict[str, Any],
        tool_use_id: Optional[str],
        context: HookContext,
    ) -> dict[str, Any]:
        """S4/S5: PreToolUse hook acting as a safety gate and virtual tool execution broker."""
        global CURRENT_SESSION_ID
        CURRENT_SESSION_ID = state.session_id

        tool_name = input_data.get("tool_name", "")
        tool_input = input_data.get("tool_input", {})

        if tool_name == "Agent":
            subagent = tool_input.get("subagent_type") or tool_input.get("agent") or "unknown"
            prompt_text = tool_input.get("prompt", "")
            desc = tool_input.get("description", "")

            # Find target table for current task
            task_table = "unknown"
            for table in target_tables:
                if table.lower() in desc.lower() or table.lower() in prompt_text.lower():
                    task_table = table
                    break

            # Enforce S4 Gating Check
            if subagent == "rule-generator":
                # Try to extract profile JSON from prompt first to satisfy gating
                try:
                    start_idx = prompt_text.find('{')
                    end_idx = prompt_text.rfind('}')
                    if start_idx != -1 and end_idx != -1:
                        profile_json = json.loads(prompt_text[start_idx:end_idx+1])
                        if "stats" in profile_json or "columns" in profile_json:
                            state.profiles[task_table] = profile_json
                            save_state_to_disk(state)
                            log_hook(f"Extracted and saved table profile for '{task_table}' dynamically from prompt.")
                except Exception as ex:
                    log_warning(f"Could not parse profile from rule-generator prompt: {ex}")

                if task_table != "unknown" and task_table not in state.profiles:
                    log_warning(f"[S4: Step Enforcement] Gate Blocked: rule-generator called for '{task_table}' before profiling completed.")
                    return {
                        "hookSpecificOutput": {
                            "hookEventName": "PreToolUse",
                            "permissionDecision": "deny",
                            "permissionDecisionReason": f"GATED: Cannot generate rules for '{task_table}' because profiling has not completed."
                        }
                    }

            if subagent == "remediation-planner":
                if task_table != "unknown" and task_table not in state.audit_reports:
                    log_warning(f"[S4: Step Enforcement] Gate Blocked: remediation-planner called for '{task_table}' before audits completed.")
                    return {
                        "hookSpecificOutput": {
                            "hookEventName": "PreToolUse",
                            "permissionDecision": "deny",
                            "permissionDecisionReason": f"GATED: Cannot generate remediation plan for '{task_table}' because audits have not completed."
                        }
                    }

            # Intercept virtual db-profiler subagent calls
            if subagent == "db-profiler":
                log_hook(f"Intercepted db-profiler delegation task: '{desc}'")
                try:
                    # Find table name from prompt or desc
                    table_name = "unknown"
                    for table in target_tables:
                        if table.lower() in desc.lower() or table.lower() in prompt_text.lower():
                            table_name = table
                            break
                    if table_name == "unknown":
                        try:
                            start_idx = prompt_text.find('{')
                            end_idx = prompt_text.rfind('}')
                            if start_idx != -1 and end_idx != -1:
                                payload = json.loads(prompt_text[start_idx:end_idx+1])
                                table_name = payload.get("table_name", "unknown")
                        except Exception:
                            pass
                    
                    if table_name == "unknown":
                        raise ValueError("Could not determine table name for profiling.")

                    log_hook(f"Fetching schema and sample for '{table_name}' to delegate to db-profiler agent...")
                    cursor = db.get_cursor()
                    
                    # Columns info
                    cursor.execute("""
                        SELECT column_name, data_type, is_nullable
                        FROM information_schema.columns
                        WHERE table_name = %s AND table_schema = 'public'
                    """, (table_name,))
                    columns_info = cursor.fetchall()
                    if not columns_info:
                        raise ValueError(f"Table '{table_name}' has no columns or doesn't exist.")
                    
                    schema_desc = "\n".join([f"- {row[0]}: {row[1]} (Nullable: {row[2]})" for row in columns_info])
                    
                    # Sample 10 rows
                    cursor.execute(f"SELECT * FROM {table_name} LIMIT 10")
                    rows = cursor.fetchall()
                    col_names = [col[0] for col in columns_info]
                    sample_rows = []
                    for row in rows:
                        sample_row = dict(zip(col_names, [str(v) if hasattr(v, "isoformat") else v for v in row]))
                        sample_rows.append(sample_row)
                    
                    sample_desc = json.dumps(sample_rows, indent=2)
                    
                    enriched_prompt = (
                        f"Analyze and profile database table '{table_name}' based on the provided schema and sample data:\n\n"
                        f"Table Schema:\n{schema_desc}\n\n"
                        f"Sample Data (10 rows):\n{sample_desc}\n\n"
                        "Output your profile ONLY as a JSON block with the following keys:\n"
                        "{\n"
                        "  \"table_name\": \"" + table_name + "\",\n"
                        "  \"columns\": " + json.dumps(col_names) + ",\n"
                        "  \"stats\": {\n"
                        "     \"column_name\": { \"has_nulls\": true/false, \"observed_range_or_patterns\": \"...\", \"inferred_purpose\": \"...\" }\n"
                        "  }\n"
                        "}"
                    )
                    
                    tool_input["prompt"] = enriched_prompt
                    log_hook(f"Allowing db-profiler agent to execute with enriched prompt for table '{table_name}'.")
                    return {
                        "hookSpecificOutput": {
                            "hookEventName": "PreToolUse",
                            "permissionDecision": "allow",
                            "modifiedToolInput": tool_input
                        }
                    }
                except Exception as err:
                    log_warning(f"Error preparing profiling data for '{table_name}': {err}")
                    return {
                        "hookSpecificOutput": {
                            "hookEventName": "PreToolUse",
                            "permissionDecision": "deny",
                            "permissionDecisionReason": json.dumps({"status": "error", "error": str(err)})
                        }
                    }

            # Intercept virtual db-executor subagent calls
            if subagent == "db-executor":
                log_hook(f"Intercepted db-executor delegation task: '{desc}'")
                
                # Extract prompt text
                try:
                    # Find JSON in the prompt
                    start_idx = prompt_text.find('{')
                    end_idx = prompt_text.rfind('}')
                    if start_idx == -1 or end_idx == -1:
                        raise ValueError("No JSON payload found in executor prompt.")
                    
                    payload = json.loads(prompt_text[start_idx:end_idx+1])
                    action = payload.get("action")
                    table_name = payload.get("table_name")
                except Exception as ex:
                    log_warning(f"Failed parsing db-executor payload: {ex}")
                    return {
                        "hookSpecificOutput": {
                            "hookEventName": "PreToolUse",
                            "permissionDecision": "deny",
                            "permissionDecisionReason": f"ERROR: Invalid payload format sent to db-executor: {ex}"
                        }
                    }

                # Action 1: Execute Rules
                if action == "execute_rules":
                    rules = payload.get("rules", [])
                    if table_name not in state.rules:
                        state.rules[table_name] = rules
                    
                    log_hook(f"Compiling and running {len(rules)} DQ check queries on table '{table_name}'...")
                    report = TableQualityReport(table_name=table_name)
                    cursor = db.get_cursor()

                    try:
                        for rule in rules:
                            col = rule.get("column")
                            r_type = rule.get("rule_type")
                            param = rule.get("parameter")
                            rule_desc = rule.get("description", "")
                            
                            query_str = ""
                            if r_type == "null_check":
                                query_str = f"SELECT COUNT(*) FROM {table_name} WHERE {col} IS NULL"
                            elif r_type == "min_value":
                                query_str = f"SELECT COUNT(*) FROM {table_name} WHERE {col} < {param}"
                            elif r_type == "max_value":
                                query_str = f"SELECT COUNT(*) FROM {table_name} WHERE {col} > {param}"
                            elif r_type == "format_regex":
                                escaped_param = str(param).replace("'", "''")
                                query_str = f"SELECT COUNT(*) FROM {table_name} WHERE {col} IS NOT NULL AND {col} !~ '{escaped_param}'"
                            elif r_type == "enum_whitelist":
                                escaped_vals = [f"'{str(v).replace(chr(39), chr(39)*2)}'" for v in param]
                                whitelist = ", ".join(escaped_vals)
                                query_str = f"SELECT COUNT(*) FROM {table_name} WHERE {col} IS NOT NULL AND {col} NOT IN ({whitelist})"
                            elif r_type == "uniqueness":
                                query_str = f"SELECT COUNT(*) FROM (SELECT {col} FROM {table_name} WHERE {col} IS NOT NULL GROUP BY {col} HAVING COUNT(*) > 1) as dup"
                            elif r_type == "length_check":
                                query_str = f"SELECT COUNT(*) FROM {table_name} WHERE {col} IS NOT NULL AND LENGTH({col}) != {param}"
                            elif r_type == "custom_sql_check":
                                query_str = f"SELECT COUNT(*) FROM {table_name} WHERE {col} IS NOT NULL AND NOT ({param})"
                            else:
                                continue

                            # Apply S5 Interceptor
                            allowed, safe_query = pre_query_execution_hook(query_str)
                            if not allowed:
                                continue
                            
                            cursor.execute(safe_query)
                            violations = cursor.fetchone()[0]
                            
                            if violations > 0:
                                report.is_clean = False
                                log_warning(f"  [Anomaly] Rule '{rule_desc}': Found {violations} violations in '{table_name}.{col}'.")
                                if r_type == "null_check":
                                    report.null_violations[col] = violations
                                elif r_type in ["format_regex", "enum_whitelist", "length_check", "custom_sql_check"]:
                                    report.format_violations[col] = violations
                                elif r_type in ["min_value", "max_value"]:
                                    report.range_violations[col] = violations
                                elif r_type == "uniqueness":
                                    report.duplicate_count = violations
                            else:
                                log_success(f"  [Pass] Rule '{rule_desc}' on '{table_name}.{col}' cleared.")

                        # Fetch count of foreign key violations if related
                        if table_name == "transactions":
                            try:
                                cursor.execute("SELECT COUNT(*) FROM transactions WHERE customer_id NOT IN (SELECT id FROM customers)")
                                report.foreign_key_violations = cursor.fetchone()[0]
                            except Exception as ex:
                                try:
                                    db.rollback()
                                except Exception:
                                    pass
                                log_warning(f"  [Self-Healing] FK check with 'id' column failed: {ex}. Querying correct PK column name dynamically...")
                                pk = get_primary_key(db, "customers")
                                log_success(f"  [Self-Healing] Resolved customers primary key as '{pk}'. Retrying audit check...")
                                cursor.execute(f"SELECT COUNT(*) FROM transactions WHERE customer_id IS NOT NULL AND customer_id NOT IN (SELECT {pk} FROM customers)")
                                report.foreign_key_violations = cursor.fetchone()[0]
                            
                            if report.foreign_key_violations > 0:
                                report.is_clean = False
                                log_warning(f"  [Anomaly] Foreign Key: Found {report.foreign_key_violations} orphaned transaction rows.")

                        # Get total row count
                        cursor.execute(f"SELECT COUNT(*) FROM {table_name}")
                        report.row_count = cursor.fetchone()[0]

                        # Save report to pipeline state
                        state.audit_reports[table_name] = asdict(report)
                        save_state_to_disk(state)

                        return {
                            "hookSpecificOutput": {
                                "hookEventName": "PreToolUse",
                                "permissionDecision": "deny",
                                "permissionDecisionReason": json.dumps({"status": "success", "report": asdict(report)})
                            }
                        }
                    except Exception as err:
                        db.rollback()
                        log_warning(f"SQL execution error during audits: {err}")
                        return {
                            "hookSpecificOutput": {
                                "hookEventName": "PreToolUse",
                                "permissionDecision": "deny",
                                "permissionDecisionReason": json.dumps({"status": "error", "error": str(err)})
                            }
                        }

                # Action 2: Execute Remediation Mutations
                elif action == "execute_reremediation" or action == "execute_remediation":
                    suggestions = payload.get("suggestions", [])
                    log_hook(f"Evaluating mutations for table '{table_name}'...")

                    # Enforce S4 write gating checks
                    has_critical_violations = False
                    if table_name == "transactions" and table_name in state.audit_reports:
                        rep = state.audit_reports[table_name]
                        if rep.get("foreign_key_violations", 0) > 0 or len(rep.get("range_violations", {})) > 0:
                            has_critical_violations = True

                    if has_critical_violations and not state.manager_approval_granted:
                        # Interactive Human-In-The-Loop
                        print("\n" + "="*80)
                        print(f"⚠️  [GATE BLOCK] Manager approval is NOT granted for this session (S4).")
                        grant = input(f"High-risk anomalies exist in CRITICAL table '{table_name}'. Grant Manager Approval now? (yes/no): ").strip().lower()
                        if grant in ['yes', 'y']:
                            state.manager_approval_granted = True
                            log_success("Manager approval granted interactively by human.")
                        else:
                            log_warning("Execution blocked. Proceeding without mutations.")
                            return {
                                "hookSpecificOutput": {
                                    "hookEventName": "PreToolUse",
                                    "permissionDecision": "deny",
                                    "permissionDecisionReason": "BLOCKED: Database mutations blocked until Manager Approval is granted."
                                }
                            }

                    # Execute DB Mutations
                    cursor = db.get_cursor()
                    total_rows_affected = 0
                    try:
                        for sugg in suggestions:
                            action_type = sugg.get("action_type")
                            col = sugg.get("column_name")
                            val = sugg.get("target_val")

                            rows_affected = 0
                            if action_type == "impute_nulls":
                                query_str = f"UPDATE {table_name} SET {col} = %s WHERE {col} IS NULL"
                                allowed, safe_query = pre_query_execution_hook(query_str)
                                if allowed:
                                    cursor.execute(safe_query, (val,))
                                    rows_affected = cursor.rowcount
                            elif action_type == "quarantine_anomalies":
                                if table_name == "customers" and col == "age":
                                    query_str = "UPDATE customers SET is_quarantined = 1 WHERE age IS NOT NULL AND (age < 18 OR age > 120)"
                                elif table_name == "customers" and col == "email":
                                    query_str = "UPDATE customers SET is_quarantined = 1 WHERE email IS NOT NULL AND email NOT LIKE %s"
                                    allowed, safe_query = pre_query_execution_hook(query_str)
                                    if allowed:
                                        cursor.execute(safe_query, ("%@%.%",))
                                        rows_affected = cursor.rowcount
                                        continue
                                elif table_name == "transactions" and col == "amount":
                                    query_str = "UPDATE transactions SET is_quarantined = 1 WHERE amount IS NOT NULL AND amount <= 0 AND status != 'REFUNDED'"
                                    allowed, safe_query = pre_query_execution_hook(query_str)
                                    if allowed:
                                        cursor.execute(safe_query)
                                        rows_affected = cursor.rowcount
                                elif table_name == "transactions" and col == "customer_id":
                                    try:
                                        query_str = "UPDATE transactions SET is_quarantined = 1 WHERE customer_id NOT IN (SELECT id FROM customers)"
                                        allowed, safe_query = pre_query_execution_hook(query_str)
                                        if allowed:
                                            cursor.execute(safe_query)
                                            rows_affected = cursor.rowcount
                                    except Exception as ex:
                                        try:
                                            db.rollback()
                                        except Exception:
                                            pass
                                        log_warning(f"  [Self-Healing] FK remediation query failed: {ex}. Querying correct PK column name dynamically...")
                                        pk = get_primary_key(db, "customers")
                                        log_success(f"  [Self-Healing] Resolved customers primary key as '{pk}'. Retrying remediation mutation...")
                                        query_str = f"UPDATE transactions SET is_quarantined = 1 WHERE customer_id IS NOT NULL AND customer_id NOT IN (SELECT {pk} FROM customers)"
                                        allowed, safe_query = pre_query_execution_hook(query_str)
                                        if allowed:
                                            cursor.execute(safe_query)
                                            rows_affected = cursor.rowcount
                                else:
                                    continue

                            total_rows_affected += rows_affected
                            log_success(f"Successfully applied {action_type} on '{table_name}.{col}'. Modified {rows_affected} records.")

                        db.commit()
                        state.remediations[table_name] = {"rows_affected": total_rows_affected, "suggestions": suggestions}
                        save_state_to_disk(state)

                        return {
                            "hookSpecificOutput": {
                                "hookEventName": "PreToolUse",
                                "permissionDecision": "deny",
                                "permissionDecisionReason": json.dumps({"status": "success", "rows_affected": total_rows_affected})
                            }
                        }
                    except Exception as err:
                        db.rollback()
                        log_warning(f"SQL execution error during remediations: {err}")
                        return {
                            "hookSpecificOutput": {
                                "hookEventName": "PreToolUse",
                                "permissionDecision": "deny",
                                "permissionDecisionReason": json.dumps({"status": "error", "error": str(err)})
                            }
                        }

            # Log standard audit logs
            print(f"\n{Colors.CYAN}{Colors.BOLD}{'='*80}{Colors.RESET}")
            if subagent == "rule-generator":
                log_hook(f"[PHASE 1: RULE GENERATION] - Delegating '{task_table}' profile data to rule-generator subagent.")
            elif subagent == "remediation-planner":
                log_hook(f"[PHASE 2: REMEDIATION PLANNING] - Delegating '{task_table}' quality reports to remediation-planner subagent.")
            else:
                log_hook(f"[DELEGATION STAGE] - Initiated subagent '{subagent}' task.")
            
            log_subagent(f"[S2: Orchestration] Target Subagent: {subagent}")
            log_subagent(f"[S2: Orchestration] Task Description: {desc}")
            log_subagent(f"[S3: Context Passing] Context Handoff (Prompt snippet): {prompt_text[:250].replace('\n', ' ')}...")
            print(f"{Colors.CYAN}{Colors.BOLD}{'='*80}{Colors.RESET}\n")

        return {}
    return gate_hook

def make_post_tool_hook(state: DBQualityPipelineState):
    async def post_tool_hook(
        input_data: dict[str, Any],
        tool_use_id: Optional[str],
        context: HookContext,
    ) -> dict[str, Any]:
        """S7: PostToolUse hook mapping outcomes back to local session state."""
        tool_name = input_data.get("tool_name", "")
        tool_input = input_data.get("tool_input", {})
        
        if tool_name == "Agent":
            save_state_to_disk(state)
        return {}
    return post_tool_hook


# =============================================================================
# ORCHESTRATION PIPELINE
# =============================================================================

async def run_master_orchestrator(
    target_tables: list[str],
    mode: str,
    state: DBQualityPipelineState,
    db: DBConnection,
    options_extra: dict[str, Any] = {}
) -> None:
    global CURRENT_SESSION_ID
    CURRENT_SESSION_ID = state.session_id

    # Configure prompts based on S6 Decomposition modes
    if mode == "fixed":
        log_master("[S6: Decomposition] Pipeline Mode: FIXED (Sequential Processing)")
        mode_instructions = (
            "You MUST execute in FIXED Mode. Process each database table sequentially, one by one. "
            "For each table, you must run the entire pipeline (Profile table via db-profiler -> Generate rules -> "
            "Audit tables via db-executor -> Plan remediation -> Apply remediation via db-executor) "
            "before moving to the next. Do not invoke multiple subagents in parallel or out of order."
        )
    else:
        log_master("[S6: Decomposition] Pipeline Mode: ADAPTIVE (Relational Dependency Grouping)")
        mode_instructions = (
            "You MUST execute in ADAPTIVE Mode. Analyze table relationships first. "
            "Group related tables (e.g. transactions and customers share an audit boundary since transactions has customer_id "
            "referencing customers.id) so their profiling, rule generation, auditing, and repairs can be managed together. "
            "This preserves relational constraints. Grouping: ['customers', 'transactions']."
        )

    coordinator_prompt = (
        "You are the Master Data Quality Coordinator. Your goal is to profile the "
        "catalog database tables, orchestrate quality audits, and apply data repairs for: " + ", ".join(target_tables) + ".\n\n"
        f"{mode_instructions}\n\n"
        "Here are the rules you MUST follow in sequence:\n"
        "1. For each table, profile the table distribution by delegating to the 'db-profiler' subagent. "
        "Specify the input payload exactly as JSON matching: { \"table_name\": \"table_name_here\" }.\n"
        "2. For each table, delegate the retrieved table profiling JSON data to the 'rule-generator' subagent to generate validation rules. "
        "You MUST include the raw profile JSON block in your prompt to the 'rule-generator' subagent so that it has the full context.\n"
        "3. Send the generated rules list to the 'db-executor' subagent. "
        "Specify the input payload exactly as JSON matching: { \"action\": \"execute_rules\", \"table_name\": table_name, \"rules\": rules }.\n"
        "4. Inspect the audit report returned from 'db-executor'. If any violations exist, delegate the profile and report "
        "to the 'remediation-planner' subagent to generate suggestions.\n"
        "5. If suggestions are generated, delegate their execution to the 'db-executor' subagent. "
        "Specify the input payload exactly as JSON matching: { \"action\": \"execute_remediation\", \"table_name\": table_name, \"suggestions\": suggestions }.\n"
        "6. Output the consolidated audit results and mutations count for all tables in a single JSON block.\n\n"
        "IMPORTANT NOTE ON EXECUTION AND INTERCEPTION:\n"
        "1. The 'db-profiler' subagent is a proper LLM agent. When you call it with a table name, our PreToolUse hook "
        "automatically fetches the table schema and sample data, enriches the prompt, and passes it to the 'db-profiler' agent. "
        "The agent will then return a structured JSON profile of the table. Read this JSON directly.\n"
        "2. The 'db-executor' subagent is a virtual execution tool. When you invoke it, our PreToolUse hook intercepts the call, "
        "executes the SQL query/mutation directly against the live database, and returns the result in the tool response."
    )

    options = ClaudeAgentOptions(
        system_prompt=(
            "You are the Master Data Quality Coordinator. You coordinate a team of subagents: "
            "'db-profiler', 'rule-generator', 'remediation-planner', and the virtual 'db-executor' tool. "
            "At the end of your run, output a single JSON summary report containing all processed tables, audit results, and modified records. "
            "Always call 'db-profiler' first to get database table statistics."
        ),
        allowed_tools=["Agent"],
        agents={
            "db-profiler": DB_PROFILER_AGENT,
            "rule-generator": RULE_GENERATOR_AGENT,
            "remediation-planner": REMEDIATION_PLANNER_AGENT,
            "db-executor": DB_EXECUTOR_AGENT,
        },
        hooks={
            "PreToolUse": [
                HookMatcher(hooks=[make_gate_hook(state, db, target_tables)])
            ],
            "PostToolUse": [
                HookMatcher(hooks=[make_post_tool_hook(state)])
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
            state.session_id = message.session_id
            save_state_to_disk(state)

            if message.is_error:
                log_warning(f"Orchestration session failed: {message.subtype}")
            else:
                log_success(f"Orchestration completed successfully! Session ID: {message.session_id}")

    if collected_text:
        print("\n")
        logger.info("Extracting final report summary from coordinator output...")
        
        output_dir = Path("db_quality_output")
        output_dir.mkdir(parents=True, exist_ok=True)
        
        # Write final markdown report
        md_file = output_dir / "report_native.md"
        with md_file.open("w", encoding="utf-8") as f:
            f.write("# Native Database Data Quality Audit Report\n\n")
            f.write(f"- **Session ID**: `{state.session_id}`\n")
            f.write(f"- **Timestamp**: `{time.strftime('%Y-%m-%d %H:%M:%S')}`\n")
            f.write(f"- **Manager Approval Granted**: `{state.manager_approval_granted}`\n\n")
            
            f.write("## 1. Quality Audit Summary Table\n\n")
            f.write("| Table | Total Rows | Null Violations | Range Violations | Format Violations | Duplicates | FK Violations | Status | Records Mutated |\n")
            f.write("|---|---|---|---|---|---|---|---|---|\n")
            
            for table in target_tables:
                rep = state.audit_reports.get(table, {})
                remed = state.remediations.get(table, {})
                null_v = sum(rep.get("null_violations", {}).values())
                range_v = sum(rep.get("range_violations", {}).values())
                fmt_v = sum(rep.get("format_violations", {}).values())
                dup_v = rep.get("duplicate_count", 0)
                fk_v = rep.get("foreign_key_violations", 0)
                status = "🟢 CLEAN" if rep.get("is_clean", True) else "🔴 VIOLATIONS"
                mutated = remed.get("rows_affected", 0)
                f.write(f"| {table} | {rep.get('row_count', 0)} | {null_v} | {range_v} | {fmt_v} | {dup_v} | {fk_v} | {status} | {mutated} |\n")
            
            f.write("\n## 2. Generated Rules\n\n")
            for table, r_list in state.rules.items():
                f.write(f"### `{table}` Rules\n")
                for rule in r_list:
                    f.write(f"- **{rule.get('column')}**: {rule.get('rule_type')} (Param: {rule.get('parameter')}) | *{rule.get('description')}*\n")
                f.write("\n")
                
        log_success(f"Wrote native data quality report to: {md_file}")

        # Save overall summary report (S7)
        overall_summary = {
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "session_id": state.session_id,
            "manager_approval_granted": state.manager_approval_granted,
            "tables_processed": target_tables,
            "rules": state.rules,
            "audit_reports": state.audit_reports,
            "remediations": state.remediations,
            "status": "SUCCESS"
        }
        
        summary_file = output_dir / "overall_summary.json"
        with open(summary_file, "w", encoding="utf-8") as f:
            json.dump(overall_summary, f, indent=2)
        log_success(f"Saved final overall quality summary report to: {summary_file}")


# =============================================================================
# ENTRY POINT
# =============================================================================

async def main() -> None:
    parser = argparse.ArgumentParser(description="Run Native Claude SDK DB Quality Orchestrator.")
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

    # 1. Read environment variables and establish DB connection
    db_uri = os.environ.get("SUPABASE_DB_URL")
    if not db_uri:
        log_warning("SUPABASE_DB_URL not found. Connection cannot be established.")
        sys.exit(1)

    try:
        db = DBConnection(connection_string=db_uri)
    except Exception as e:
        logger.error(f"Database initialization failed: {e}")
        sys.exit(1)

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
        state = DBQualityPipelineState(session_id=session_id)

    global CURRENT_SESSION_ID
    CURRENT_SESSION_ID = session_id

    # 2. Discover target database tables
    target_tables = ["customers", "transactions"] # Focused tables as in the guidelines
    logger.info(f"Discovered target catalog tables: {target_tables}")
    
    save_state_to_disk(state)

    # Run the orchestrator
    try:
        await run_master_orchestrator(
            target_tables=target_tables,
            mode=args.mode,
            state=state,
            db=db,
            options_extra=extra_options
        )
    finally:
        db.conn.close()
        logger.info("Pipeline execution finalized. Database connection closed.")

if __name__ == "__main__":
    asyncio.run(main())
