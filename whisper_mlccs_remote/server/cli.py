from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import requests
import uvicorn

from whisper_mlccs_remote.common.auth import append_key, generate_key, key_hash, load_plain_keys
from whisper_mlccs_remote.common.certs import cert_fingerprint, ensure_self_signed_cert
from whisper_mlccs_remote.common.options import TranscriptionOptions
from whisper_mlccs_remote.common.protocol import AUTH_HEADER

from whisper_mlccs_remote.server.app import create_app
from whisper_mlccs_remote.server.config import ServerConfig, default_config_path, load_config, save_config
from whisper_mlccs_remote.server.runtime import copy_runtime, import_model, list_models


def _load_key_hash_for_cli(config: ServerConfig, key: str | None) -> str:
    if key:
        return key_hash(key)
    keys = load_plain_keys(config.key_file)
    if not keys:
        raise SystemExit(f"No keys found in {config.key_file}. Run: key generate")
    return key_hash(keys[0])


def cmd_init(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    path = save_config(config, args.config)
    ensure_self_signed_cert(config.cert_dir)
    print(f"Config ready: {path}")
    print(f"Certificate fingerprint: {cert_fingerprint(Path(config.cert_dir) / 'server.crt')}")


def cmd_serve(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    cert_path, key_path = ensure_self_signed_cert(config.cert_dir)
    app = create_app(config)
    uvicorn.run(
        app,
        host=args.host or config.host,
        port=args.port or config.port,
        ssl_certfile=str(cert_path),
        ssl_keyfile=str(key_path),
        log_level="info",
    )


def cmd_install_task(args: argparse.Namespace) -> None:
    config_path = Path(args.config or default_config_path()).resolve()
    save_config(load_config(config_path), config_path)
    exe = Path(sys.executable).resolve()
    if getattr(sys, "frozen", False):
        action = f'"{exe}" serve --config "{config_path}"'
    else:
        action = f'"{exe}" -m whisper_mlccs_remote.server.cli serve --config "{config_path}"'
    command = [
        "schtasks",
        "/Create",
        "/TN",
        args.name,
        "/SC",
        "ONLOGON",
        "/TR",
        action,
        "/F",
    ]
    subprocess.run(command, check=True)
    print(f"Scheduled task installed: {args.name}")


def cmd_uninstall_task(args: argparse.Namespace) -> None:
    subprocess.run(["schtasks", "/Delete", "/TN", args.name, "/F"], check=True)
    print(f"Scheduled task removed: {args.name}")


def cmd_key_generate(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    key = append_key(config.key_file, generate_key())
    print(key)


def cmd_key_add(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    key = append_key(config.key_file, args.key)
    print(f"Added: {key}")


def cmd_key_hashes(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    for key in load_plain_keys(config.key_file):
        print(f"{key} {key_hash(key)}")


def cmd_models_list(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    for model in list_models(config.model_dir):
        print(f"{model['name']}\t{model['path']}")


def cmd_models_import(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    target = import_model(args.source, config.model_dir, args.name, overwrite=args.overwrite)
    print(f"Imported: {target}")


def cmd_models_verify(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    missing: list[str] = []
    for path in (config.executable_path, Path(config.model_dir)):
        if not path.exists():
            missing.append(str(path))
    models = list_models(config.model_dir)
    if not models:
        missing.append(f"No model.bin found under {config.model_dir}")
    if missing:
        raise SystemExit("Verification failed:\n" + "\n".join(missing))
    print(f"Runtime OK. Models: {len(models)}")


def cmd_runtime_copy(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    copied = copy_runtime(args.source, config.runtime_bin, overwrite=args.overwrite)
    for path in copied:
        print(path)


def cmd_submit(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    source = args.path or args.url
    source_kind = "path" if args.path else "url"
    payload = {
        "source": source,
        "source_kind": source_kind,
        "options": TranscriptionOptions().to_mapping(),
    }
    key_hash_value = _load_key_hash_for_cli(config, args.key)
    url = args.server or f"https://127.0.0.1:{config.port}"
    verify = str(Path(config.cert_dir) / "server.crt") if (Path(config.cert_dir) / "server.crt").exists() else False
    response = requests.post(
        f"{url.rstrip('/')}/api/local-submit",
        json=payload,
        headers={AUTH_HEADER: key_hash_value},
        verify=verify,
        timeout=30,
    )
    response.raise_for_status()
    print(json.dumps(response.json(), indent=2))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="whisper-mlccs-remote-server")
    parser.add_argument("--config", default=None, help="Path to server.json")
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init")
    init.set_defaults(func=cmd_init)

    serve = sub.add_parser("serve")
    serve.add_argument("--host")
    serve.add_argument("--port", type=int)
    serve.set_defaults(func=cmd_serve)

    install = sub.add_parser("install-task")
    install.add_argument("--name", default="Whisper-MLCCS-Remote")
    install.set_defaults(func=cmd_install_task)

    uninstall = sub.add_parser("uninstall-task")
    uninstall.add_argument("--name", default="Whisper-MLCCS-Remote")
    uninstall.set_defaults(func=cmd_uninstall_task)

    key = sub.add_parser("key")
    key_sub = key.add_subparsers(dest="key_command", required=True)
    key_gen = key_sub.add_parser("generate")
    key_gen.set_defaults(func=cmd_key_generate)
    key_add = key_sub.add_parser("add")
    key_add.add_argument("key")
    key_add.set_defaults(func=cmd_key_add)
    key_hashes = key_sub.add_parser("list-hashes")
    key_hashes.set_defaults(func=cmd_key_hashes)

    models = sub.add_parser("models")
    models_sub = models.add_subparsers(dest="models_command", required=True)
    models_list = models_sub.add_parser("list")
    models_list.set_defaults(func=cmd_models_list)
    models_import = models_sub.add_parser("import")
    models_import.add_argument("source")
    models_import.add_argument("--name")
    models_import.add_argument("--overwrite", action="store_true")
    models_import.set_defaults(func=cmd_models_import)
    models_verify = models_sub.add_parser("verify")
    models_verify.set_defaults(func=cmd_models_verify)

    runtime = sub.add_parser("runtime-copy")
    runtime.add_argument("source")
    runtime.add_argument("--overwrite", action="store_true")
    runtime.set_defaults(func=cmd_runtime_copy)

    submit = sub.add_parser("submit")
    group = submit.add_mutually_exclusive_group(required=True)
    group.add_argument("--path")
    group.add_argument("--url")
    submit.add_argument("--server")
    submit.add_argument("--key")
    submit.set_defaults(func=cmd_submit)
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
