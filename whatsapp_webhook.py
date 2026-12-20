"""Lightweight ASGI webhook for real two-way Twilio WhatsApp Sandbox replies.

Run locally alongside Streamlit:
    .\\.venv\\Scripts\\uvicorn.exe whatsapp_webhook:app --host 0.0.0.0 --port 8001

Then expose port 8001 (e.g., `ngrok http 8001`) and paste
`https://<your-ngrok-domain>/whatsapp/webhook` into:
Twilio Console -> Messaging -> Try it out -> Send a WhatsApp message -> Sandbox Settings ->
"When a message comes in".
"""

import html
import json
from urllib.parse import parse_qs

from dotenv import load_dotenv

from tools.whatsapp_service import handle_inbound_whatsapp_reply

load_dotenv()


async def _read_body(receive) -> bytes:
    chunks: list[bytes] = []
    more_body = True
    while more_body:
        message = await receive()
        chunks.append(message.get("body", b""))
        more_body = message.get("more_body", False)
    return b"".join(chunks)


async def app(scope, receive, send) -> None:
    if scope["type"] != "http":
        return

    method = scope.get("method", "GET").upper()
    path = scope.get("path", "/")

    if method == "GET" and path in {"/", "/health"}:
        payload = json.dumps(
            {
                "service": "FoodLoop AI Twilio WhatsApp Webhook",
                "status": "ok",
                "webhook_path": "/whatsapp/webhook",
            }
        ).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/json; charset=utf-8")],
            }
        )
        await send({"type": "http.response.body", "body": payload})
        return

    if method == "POST" and path == "/whatsapp/webhook":
        raw_body = await _read_body(receive)
        form = parse_qs(raw_body.decode("utf-8", errors="replace"))
        from_number = form.get("From", [""])[0]
        body_text = form.get("Body", [""])[0]

        reply_text = handle_inbound_whatsapp_reply(from_number, body_text)
        twiml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f"<Response><Message>{html.escape(reply_text)}</Message></Response>"
        ).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/xml; charset=utf-8")],
            }
        )
        await send({"type": "http.response.body", "body": twiml})
        return

    await send(
        {
            "type": "http.response.start",
            "status": 404,
            "headers": [(b"content-type", b"text/plain; charset=utf-8")],
        }
    )
    await send({"type": "http.response.body", "body": b"Not Found"})
