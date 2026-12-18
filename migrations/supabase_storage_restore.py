"""Safe, opt-in restoration of Supabase Storage objects from a JAMES BUSINESS ZIP.

This helper is deliberately separate from the existing SQLite restore route. It never
overwrites existing objects and removes objects created by this call if a later upload
fails. The caller must obtain explicit owner confirmation before invoking it.
"""
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


def restore_supabase_storage_from_zip(
    archive, *, urlopen_fn=None, archive_prefix="supabase", bucket_env="SUPABASE_BUCKET"
):
    """Restore a selected ZIP prefix into its configured bucket; refuse overwrites."""
    opener = urlopen_fn or urlopen
    entries = []
    seen = set()
    for info in archive.infolist():
        name = info.filename.replace("\\", "/")
        if not name.startswith(archive_prefix + "/") or info.is_dir():
            continue
        key = name[len(archive_prefix) + 1:]
        parts = key.split("/")
        if (not key or any(p in ("", ".", "..") for p in parts)
                or ":" in parts[0] or "\\x00" in key):
            raise ValueError("Backup la gen yon chemen Supabase ki pa an sekirite.")
        if key in seen:
            raise ValueError("Backup la gen non foto Supabase ki repete.")
        if (info.external_attr >> 16) & 0o170000 == 0o120000:
            raise ValueError("Backup la gen yon lyen fichye ki pa otorize.")
        seen.add(key)
        entries.append((info, key))

    if not entries:
        return 0

    supabase_url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    supabase_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    bucket = os.environ.get(bucket_env, "").strip()
    if not (supabase_url and supabase_key and bucket):
        raise ValueError("Supabase Storage prive/piblik pa konfigire; restorasyon an kanpe.")

    created = []
    headers = {
        "Authorization": f"Bearer {supabase_key}",
        "apikey": supabase_key,
        "Content-Type": "application/octet-stream",
        "x-upsert": "false",
    }
    try:
        for info, key in entries:
            with archive.open(info) as source:
                data = source.read(50 * 1024 * 1024 + 1)
            if len(data) > 50 * 1024 * 1024:
                raise ValueError("Yon fichye Supabase depase limit 50 MB.")
            endpoint = (
                f"{supabase_url}/storage/v1/object/"
                f"{quote(bucket, safe='')}/{quote(key, safe='/')}"
            )
            req = Request(endpoint, data=data, headers=headers, method="POST")
            try:
                with opener(req, timeout=60):
                    pass
            except HTTPError as error:
                if error.code in (409, 400):
                    raise ValueError(
                        "Restorasyon kanpe: yon fichye deja egziste oswa Supabase refize li. "
                        "Pa gen fichye ki te ranplase."
                    ) from error
                raise ValueError(
                    f"Supabase pa t aksepte fichye a ({error.code})."
                ) from error
            except (URLError, TimeoutError, OSError) as error:
                raise ValueError(
                    f"Erè rezo pandan restorasyon Supabase ({type(error).__name__})."
                ) from error
            created.append(key)
    except Exception:
        if created:
            delete_url = (
                f"{supabase_url}/storage/v1/object/{quote(bucket, safe='')}"
            )
            import json
            delete_request = Request(
                delete_url,
                data=json.dumps({"prefixes": created}).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {supabase_key}",
                    "apikey": supabase_key,
                    "Content-Type": "application/json",
                },
                method="DELETE",
            )
            try:
                with opener(delete_request, timeout=60):
                    pass
            except Exception:
                # Preserve original failure; caller must be told to audit Storage.
                raise RuntimeError(
                    "Restorasyon Supabase echwe epi netwayaj otomatik la pa konfime. "
                    "Verifye fichye ki te ajoute yo nan Storage."
                )
        raise
    return len(created)
