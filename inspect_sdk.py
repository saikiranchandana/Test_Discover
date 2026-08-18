import os
import sys
import inspect

try:
    import claude_agent_sdk
    print("Module imported successfully!")
    print("Available attributes:")
    for name in dir(claude_agent_sdk):
        attr = getattr(claude_agent_sdk, name)
        if not name.startswith("_"):
            print(f"- {name}: {type(attr)}")
except Exception as e:
    print(f"Error importing: {e}")
