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
    print(f"  Name: {n.get('name')}\n  ID:   {n.get('id')}   <-- copy this into WHATSAPP_CHANNEL\n")
print("=========================================================")
