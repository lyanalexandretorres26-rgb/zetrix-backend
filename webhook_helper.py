import hashlib
import hmac


def validar_assinatura_webhook(request, secret: str) -> bool:
    if not secret:
        return False

    x_signature = request.headers.get("x-signature")
    x_request_id = request.headers.get("x-request-id")
    data_id = request.args.get("data.id")
    if not data_id:
        body = request.get_json(silent=True) or {}
        data_id = (body.get("data") or {}).get("id")

    if not x_signature or not x_request_id or not data_id:
        return False

    partes = dict(p.strip().split("=", 1) for p in x_signature.split(",") if "=" in p)
    ts, v1 = partes.get("ts"), partes.get("v1")
    if not ts or not v1:
        return False

    manifest = f"id:{data_id};request-id:{x_request_id};ts:{ts};"
    esperado = hmac.new(secret.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperado, v1)