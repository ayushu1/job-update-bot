"""Prints your WhatsApp Channel IDs using WHAPI_TOKEN."""
import os, sys, requests

token = os.getenv("WHAPI_TOKEN")
if not token:
    sys.exit("WHAPI_TOKEN secret is missing. Add it first in Settings > Secrets and variables > Actions.")
r = requests.get("https://gate.whapi.cloud/newsletters", params={"count": 100},
                 headers={"Authorization": f"Bearer {token}"}, timeout=30)
if r.status_code >= 300:
    sys.exit(f"Whapi error {r.status_code}: {r.text[:300]}")
data = r.json()
items = data.get("newsletters", data) if isinstance(data, dict) else data
if not items:
    print("No WhatsApp Channels found on this number.")
    print("Create one on your phone: WhatsApp > Updates > + > Create channel, then run this again.")
    sys.exit(0)
print("\n================ YOUR WHATSAPP CHANNELS ================")
for n in items:
    role = n.get('role') or (n.get('viewer_metadata') or {}).get('role') or 'unknown'
    can_post = str(role).lower() in ('owner', 'admin')
    print(f"  Name: {n.get('name')}")
    print(f"  ID:   {n.get('id')}")
    print(f"  Your role: {role}   {'<-- you CAN post here' if can_post else '(bot cannot post here unless you are owner/admin)'}")
    print("  Raw details:", {k: v for k, v in n.items() if k not in ('picture', 'preview', 'description')})
    print()
print("=========================================================")
