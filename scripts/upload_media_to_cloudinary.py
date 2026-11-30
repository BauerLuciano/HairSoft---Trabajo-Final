#!/usr/bin/env python3
"""
Migra imágenes locales de media/ a Cloudinary conservando rutas/public IDs
compatibles con django-cloudinary-storage (prefijo media/).

SEGURIDAD:
- Dry-run por defecto. Solo sube con --apply.
- NO modifica la base de datos.
- NO sobrescribe ni elimina archivos en Cloudinary (overwrite=False).
- Requiere verificación explícita del destino DB con --expected-db-host.

Uso (Git Bash en Windows):
  cd "/d/Facultad/Trabajo final/HairSoft"
  export CLOUDINARY_CLOUD_NAME="..."
  export CLOUDINARY_API_KEY="..."
  export CLOUDINARY_API_SECRET="..."
  export DJANGO_SETTINGS_MODULE="hairsoft.settings"
  # Opcional: export DATABASE_URL="..." (Neon). Verificar host antes.

  python scripts/upload_media_to_cloudinary.py --expected-db-host "<HOST_NEON>"
  python scripts/upload_media_to_cloudinary.py --expected-db-host "<HOST_NEON>" --apply
  python scripts/upload_media_to_cloudinary.py --expected-db-host "<HOST_NEON>" --apply --limit 1
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def normalize_rel(value: str) -> str:
    return str(value).replace("\\", "/").lstrip("/")


def db_identity(db: dict) -> dict:
    return {
        "engine": db.get("ENGINE", ""),
        "host": db.get("HOST", "") or "",
        "name": db.get("NAME", "") or "",
        "port": str(db.get("PORT", "") or ""),
        "user": db.get("USER", "") or "",
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Dry-run por defecto: migra media local a Cloudinary sin tocar DB."
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Realiza la subida. Sin este flag, solo dry-run.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Limita la cantidad de referencias a procesar (útil para prueba).",
    )
    parser.add_argument(
        "--expected-db-host",
        required=True,
        help="Host esperado de la BD. El script aborta si la BD configurada no coincide.",
    )
    parser.add_argument(
        "--expected-db-name",
        default="",
        help="Nombre de BD esperado (opcional, verificación adicional).",
    )
    args = parser.parse_args()

    if args.limit < 0:
        eprint("ERROR: --limit debe ser >= 0")
        return 2

    cloud_name = os.environ.get("CLOUDINARY_CLOUD_NAME", "").strip()
    api_key = os.environ.get("CLOUDINARY_API_KEY", "").strip()
    api_secret = os.environ.get("CLOUDINARY_API_SECRET", "").strip()
    missing = [
        name
        for name, val in [
            ("CLOUDINARY_CLOUD_NAME", cloud_name),
            ("CLOUDINARY_API_KEY", api_key),
            ("CLOUDINARY_API_SECRET", api_secret),
        ]
        if not val
    ]
    if missing:
        eprint(f"ERROR: faltan variables de entorno: {', '.join(missing)}")
        return 2

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "hairsoft.settings")

    try:
        import django

        django.setup()
    except Exception as exc:
        eprint(f"ERROR: no se pudo inicializar Django: {exc}")
        return 2

    from django.conf import settings

    db = settings.DATABASES.get("default", {})
    ident = db_identity(db)
    expected_host = args.expected_db_host.strip()
    expected_name = args.expected_db_name.strip()

    if ident["host"] != expected_host:
        eprint("ERROR: verificación de BD falló (host no coincide).")
        eprint(f"  esperado host: {expected_host}")
        eprint(f"  actual   host: {ident['host']}")
        eprint(f"  actual   name: {ident['name']}")
        eprint(f"  actual   port: {ident['port']}")
        eprint(f"  actual   user: {ident['user']}")
        eprint("Abortado para evitar leer/modificar una BD distinta a la indicada.")
        return 3

    if expected_name and ident["name"] != expected_name:
        eprint("ERROR: verificación de BD falló (name no coincide).")
        eprint(f"  esperado name: {expected_name}")
        eprint(f"  actual   name: {ident['name']}")
        eprint("Abortado para evitar leer/modificar una BD distinta a la indicada.")
        return 3

    # Verificación explícita: solo lectura desde la BD confirmada.
    print("=== Verificación de base de datos ===")
    print(f"ENGINE: {ident['engine']}")
    print(f"HOST:   {ident['host']}")
    print(f"NAME:   {ident['name']}")
    print(f"PORT:   {ident['port']}")
    print(f"USER:   {ident['user']}")
    print("OK: la BD coincide con --expected-db-host/--expected-db-name.")

    try:
        import cloudinary
        import cloudinary.api
        import cloudinary.uploader
        from cloudinary.exceptions import NotFound
    except Exception as exc:
        eprint(f"ERROR: no se pudo importar cloudinary: {exc}")
        return 2

    from usuarios.models import ConfiguracionSistema, Producto

    cloudinary.config(cloud_name=cloud_name, api_key=api_key, api_secret=api_secret, secure=True)

    media_root = Path(settings.MEDIA_ROOT)
    prefix = "media/"  # compatible con MediaCloudinaryStorage default prefix

    # Recolectar referencias desde DB (solo lectura)
    refs: set[str] = set()
    for value in (
        Producto.objects.exclude(imagen="")
        .exclude(imagen__isnull=True)
        .values_list("imagen", flat=True)
    ):
        refs.add(normalize_rel(str(value)))

    cfg = ConfiguracionSistema.objects.first()
    if cfg:
        for field in ["logo", "imagen_portada", "imagen_login"]:
            file_field = getattr(cfg, field, None)
            name = getattr(file_field, "name", "") if file_field else ""
            if name:
                refs.add(normalize_rel(str(name)))

    refs_filtered = sorted(
        r for r in refs if r.startswith("productos/") or r.startswith("config/")
    )
    if args.limit > 0:
        refs_filtered = refs_filtered[: args.limit]

    print("\n=== Configuración de migración ===")
    print(f"MEDIA_ROOT: {media_root}")
    print(f"CLOUDINARY_CLOUD_NAME: {cloud_name}")
    print(f"Modo: {'APPLY' if args.apply else 'DRY-RUN'}")
    print(f"overwrite: False (fijo)")
    print(f"delete:    False (no soportado)")
    print(f"Referencias DB (filtradas): {len(refs_filtered)}")
    print("-" * 72)

    uploaded = 0
    would_upload = 0
    skipped_exists = 0
    missing_local = 0
    errors = 0

    for rel in refs_filtered:
        local_path = media_root / rel
        prefixed = normalize_rel(prefix + rel)
        root, ext = os.path.splitext(prefixed)
        fmt = ext.lstrip(".").lower() or None

        if not local_path.is_file():
            print(f"MISSING_LOCAL  {rel}")
            missing_local += 1
            continue

        try:
            cloudinary.api.resource(root, resource_type="image", type="upload")
            print(f"EXISTS         {rel} -> {root}.{fmt or ''}")
            skipped_exists += 1
            continue
        except NotFound:
            pass
        except Exception as exc:
            print(f"ERROR_CHECK    {rel} -> {type(exc).__name__}")
            errors += 1
            continue

        if not args.apply:
            print(f"WOULD_UPLOAD   {rel} -> public_id={root} format={fmt}")
            would_upload += 1
            continue

        try:
            res = cloudinary.uploader.upload(
                str(local_path),
                public_id=root,
                format=fmt,
                resource_type="image",
                overwrite=False,  # no sobrescribir
                unique_filename=False,
                use_filename=False,
                invalidate=False,
            )
            ok_id = res.get("public_id", root)
            print(f"UPLOADED       {rel} -> {ok_id}")
            uploaded += 1
        except Exception as exc:
            print(f"ERROR_UPLOAD   {rel} -> {type(exc).__name__}: {exc}")
            errors += 1

    print("-" * 72)
    print(
        "Resumen: "
        f"uploaded={uploaded} "
        f"would_upload={would_upload} "
        f"skipped_exists={skipped_exists} "
        f"missing_local={missing_local} "
        f"errors={errors}"
    )
    print("No se modificó la base de datos. No se eliminaron archivos de Cloudinary.")

    # Código de salida no cero si hubo errores para visibilidad en CI/terminal.
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
