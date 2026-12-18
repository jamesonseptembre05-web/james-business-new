"""Private storage for customer payment proofs.

Payment evidence must never be written to the public product-media bucket.
The backend proxies reads after owner authentication; no public URL is created.
"""
import os
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

PRIVATE_MARKER = "private-supabase:"


def _configuration():
    base_url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    bucket = os.environ.get("SUPABASE_PRIVATE_BUCKET", "").strip()
    if not (base_url and service_key and bucket):
        raise ValueError(
            "Depo prive prèv peman yo poko konfigire. Pa voye prèv peman sou yon espas piblik."
        )
    if "/" in bucket or "\\" in bucket:
        raise ValueError("Non bucket prive a pa valab.")
    return base_url, service_key, bucket


def _safe_payment_key(key):
    parts = key.split("/")
    if (not key.startswith("payments/") or len(parts) < 2
            or any(part in ("", ".", "..") for part in parts)
            or "\\" in key or "\x00" in key or ":" in parts[0]):
        raise ValueError("Chemen prèv peman an pa valab.")
    return key


def upload_private_payment_proof(data, filename, content_type, *, urlopen_fn=None):
    """Upload an image to the private bucket and return an opaque DB reference."""
    base_url, service_key, bucket = _configuration()
    key = _safe_payment_key(f"payments/{filename}")
    request = Request(
        f"{base_url}/storage/v1/object/{quote(bucket, safe='')}/{quote(key, safe='/')}",
        data=data,
        method="POST",
        headers={
            "Authorization": f"Bearer {service_key}",
            "apikey": service_key,
            "Content-Type": content_type or "application/octet-stream",
            "x-upsert": "false",
        },
    )
    opener = urlopen_fn or urlopen
    try:
        with opener(request, timeout=30) as response:
            if response.status not in (200, 201):
                raise ValueError("Supabase pa t aksepte prèv peman an.")
    except HTTPError as error:
        if error.code in (400, 409):
            raise ValueError("Non fichye prèv peman sa a deja egziste.") from error
        raise ValueError(f"Upload prèv peman an echwe (HTTP {error.code}).") from error
    except (URLError, TimeoutError, OSError) as error:
        raise ValueError("Koneksyon ak depo prive prèv peman yo echwe.") from error
    return PRIVATE_MARKER + key


def download_private_payment_proof(reference, *, urlopen_fn=None):
    """Return (bytes, content-type) only for a validated private payment reference."""
    if not isinstance(reference, str) or not reference.startswith(PRIVATE_MARKER):
        raise ValueError("Prèv peman sa a pa nan depo prive a.")
    key = _safe_payment_key(reference[len(PRIVATE_MARKER):])
    base_url, service_key, bucket = _configuration()
    request = Request(
        f"{base_url}/storage/v1/object/authenticated/"
        f"{quote(bucket, safe='')}/{quote(key, safe='/')}",
        headers={"Authorization": f"Bearer {service_key}", "apikey": service_key},
        method="GET",
    )
    opener = urlopen_fn or urlopen
    try:
        with opener(request, timeout=30) as response:
            data = response.read(5 * 1024 * 1024 + 1)
            content_type = response.headers.get("Content-Type", "application/octet-stream")
    except HTTPError as error:
        raise ValueError(f"Prèv peman an pa disponib (HTTP {error.code}).") from error
    except (URLError, TimeoutError, OSError) as error:
        raise ValueError("Koneksyon ak depo prive prèv peman yo echwe.") from error
    if len(data) > 5 * 1024 * 1024:
        raise ValueError("Prèv peman an depase limit 5 MB.")
    if not content_type.lower().startswith("image/"):
        raise ValueError("Fichye prèv peman an pa yon imaj.")
    return data, content_type.split(";", 1)[0]
