import os
import sys
import anthropic

if os.path.exists(".env"):
    with open(".env") as f:
        for line in f:
            if line.strip() and not line.startswith("#"):
                key, val = line.strip().split("=", 1)
                os.environ[key] = val.strip("'\"")

api_key = os.environ.get("ANTHROPIC_API_KEY")
if not api_key:
    print("Error: No API key.")
    sys.exit(1)

client = anthropic.Anthropic(api_key=api_key)
print("Listing models via models.list():")
try:
    models = client.models.list()
    for m in models.data:
        print(f"  Available: {m.id}")
except Exception as e:
    print(f"Could not list: {e}")
    print("Running fallbacks:")
    fallbacks = ["claude-3-5-sonnet-20240620", "claude-3-5-haiku-20241022", "claude-3-haiku-20240307", "claude-3-5-sonnet-20241022"]
    for fb in fallbacks:
        try:
            client.messages.create(
                model=fb,
                max_tokens=5,
                messages=[{"role": "user", "content": "Ping"}]
            )
            print(f"  Available (fallback): {fb}")
        except Exception as ex:
            print(f"  Unavailable: {fb} ({ex})")
