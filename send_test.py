"""Sends one test post to your WhatsApp Channel."""
import os, sys, requests

token, channel = os.getenv("WHAPI_TOKEN"), os.getenv("WHATSAPP_CHANNEL")
if not token or not channel:
    sys.exit("Missing WHAPI_TOKEN or WHATSAPP_CHANNEL secret.")
text = ("👋 *Job Update Bot is live!*\n\n"
        "New Government, Tech and Remote job openings will be posted here automatically. Stay tuned! 🔔")
r = requests.post("https://gate.whapi.cloud/messages/text",
                  headers={"Authorization": f"Bearer {token}"},
                  json={"to": channel, "body": text}, timeout=30)
print("Status:", r.status_code)
import time
try:
    mid = (r.json().get("message") or {}).get("id")
    if mid:
        time.sleep(10)
        s = requests.get(f"https://gate.whapi.cloud/messages/{mid}", headers={"Authorization": f"Bearer {token}"}, timeout=30)
        print("Delivery check:", s.status_code, s.text[:400])
except Exception as ex:
    print("delivery check skipped:", ex)
print(r.text[:500])
if r.status_code >= 300:
    sys.exit("FAILED - check that WHATSAPP_CHANNEL is a channel you own and Whapi is still connected.")
print("\nSUCCESS - check your WhatsApp Channel!")
