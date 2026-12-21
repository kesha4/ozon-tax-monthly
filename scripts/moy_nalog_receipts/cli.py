# -*- coding: utf-8 -*-
"""CLI инструмента выдачи чеков «Мой налог»."""
from __future__ import annotations

import argparse
import getpass
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

from .config import AppConfig, load_config
from .errors import AuthRequiredError, PlanValidationError, ToolError
from .export import EXPORT_REQUEST_DELAY_SECONDS, ReceiptExporter
from .journal import Journal
from .plan import Plan, load_plan
from .service import ReceiptService, ensure_expected_inn
from .utils import json_error_payload, mask_inn, mask_phone


def build_gateway(config: AppConfig) -> Any:
    """Точка расширения для тестов: реальный шлюз создаётся лениво."""
    from .gateway import MoyNalogGateway

    return MoyNalogGateway(config)


def build_service(
    config: AppConfig,
    plan: Plan,
    journal: Journal,
    gateway: Any,
) -> ReceiptService:
    return ReceiptService(config, plan, journal, gateway)


def _print_json(payload: dict[str, Any], *, pretty: bool, stream: Any = None) -> None:
    target = stream or sys.stdout
    json.dump(
        payload,
        target,
        ensure_ascii=False,
        indent=2 if pretty else None,
        sort_keys=False,
    )
    target.write("\n")
    target.flush()


def _parse_date_arg(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Дата должна быть в формате YYYY-MM-DD.") from exc


def _read_line(prompt: str) -> str:
    sys.stderr.write(prompt)
    sys.stderr.flush()
    value = sys.stdin.readline()
    if value == "":
        raise AuthRequiredError(
            "Ввод телефона прерван. Запустите auth login в интерактивном терминале."
        )
    return value.strip()


def _common_parent() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(add_help=False)
    # SUPPRESS не позволяет подпарсеру затереть значение, указанное до команды.
    parent.add_argument("--config", type=Path, default=argparse.SUPPRESS, help="Путь к config.json.")
    parent.add_argument(
        "--pretty",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Форматировать JSON с отступами.",
    )
    return parent


def build_parser() -> argparse.ArgumentParser:
    common = _common_parent()
    parser = argparse.ArgumentParser(
        prog="moy_nalog_tool.py",
        description="Автоматизированная выдача чеков «Мой налог» (НПД) по плану.",
    )
    parser.add_argument("--config", type=Path, default=None, help="Путь к config.json.")
    parser.add_argument("--pretty", action="store_true", help="Форматировать JSON с отступами.")
    sub = parser.add_subparsers(dest="command", required=True)

    auth = sub.add_parser("auth", help="Авторизация и сессия.")
    auth_sub = auth.add_subparsers(dest="auth_command", required=True)

    p = auth_sub.add_parser(
        "login",
        parents=[common],
        help="Войти по телефону и SMS (интерактивно).",
    )
    p.add_argument("--phone", default=None, help="Телефон, если его нет в config.json.")

    p = auth_sub.add_parser("status", parents=[common], help="Показать состояние сессии.")
    p = auth_sub.add_parser("logout", parents=[common], help="Удалить локальную сессию.")
    p = auth_sub.add_parser(
        "browser",
        parents=[common],
        help="Войти через официальный сайт в браузере и импортировать сессию.",
    )
    p.add_argument("--timeout", type=int, default=600, help="Сколько секунд ждать вход.")

    plan_group = sub.add_parser("plan", help="Работа с планом чеков.")
    plan_sub = plan_group.add_subparsers(dest="plan_command", required=True)
    for name in ("validate", "show"):
        p = plan_sub.add_parser(
            name,
            parents=[common],
            help="Проверить план." if name == "validate" else "Показать план.",
        )
        p.add_argument("--plan", type=Path, required=True, help="Путь к JSON-плану.")

    p = sub.add_parser("issue", parents=[common], help="Выдать чеки по плану.")
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--confirm", action="store_true", help="Подтвердить выдачу.")
    p.add_argument("--limit", type=int, default=None, help="Выдать не более N чеков.")
    p.add_argument("--only", default=None, help="Выдать только указанную позицию.")

    p = sub.add_parser("reconcile", parents=[common], help="Найти кандидатов для неразрешённых чеков.")
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--receipt-id", default=None, help="Проверить только одну позицию.")

    p = sub.add_parser("resolve", parents=[common], help="Подтвердить кандидата вручную.")
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--receipt-id", required=True)
    p.add_argument("--uuid", required=True, help="UUID существующего чека-кандидата.")
    p.add_argument("--confirm", action="store_true")

    p = sub.add_parser("fetch", parents=[common], help="Докачать печатную форму и PNG.")
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--receipt-id", required=True)

    p = sub.add_parser("status", parents=[common], help="Показать статус плана.")
    p.add_argument("--plan", type=Path, required=True)

    p = sub.add_parser(
        "export",
        parents=[common],
        help="Выгрузить все доходы за период: PNG/JSON, CSV и отчёт.",
    )
    p.add_argument("--year", type=int, default=None, help="Год целиком, например 2026.")
    p.add_argument(
        "--from",
        dest="date_from",
        type=_parse_date_arg,
        metavar="YYYY-MM-DD",
        default=None,
        help="Начало периода в формате YYYY-MM-DD.",
    )
    p.add_argument(
        "--to",
        dest="date_to",
        type=_parse_date_arg,
        metavar="YYYY-MM-DD",
        default=None,
        help="Конец периода в формате YYYY-MM-DD.",
    )
    p.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Каталог выгрузки; по умолчанию receipts/export-....",
    )
    p.add_argument(
        "--delay",
        type=float,
        default=EXPORT_REQUEST_DELAY_SECONDS,
        help="Пауза между запросами, секунд (по умолчанию 1).",
    )
    p.add_argument("--force", action="store_true", help="Перекачать уже сохранённые файлы.")

    p = sub.add_parser("reset", parents=[common], help="Вернуть позицию в pending (админ).")
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--receipt-id", required=True)
    p.add_argument("--reason", required=True, help="Причина ручного сброса.")
    p.add_argument("--force", action="store_true", help="Разрешить сброс unresolved/sending.")
    p.add_argument("--confirm", action="store_true")

    return parser


def _load(args: argparse.Namespace) -> tuple[AppConfig, Plan]:
    config = load_config(args.config)
    plan = load_plan(args.plan, config.tz)
    return config, plan


def _journal_command(args: argparse.Namespace) -> int:
    config, plan = _load(args)
    journal = Journal(config.journal_db)
    gateway = build_gateway(config)
    try:
        service = build_service(config, plan, journal, gateway)
        if args.command == "issue":
            result = service.issue(only=args.only, limit=args.limit, confirm=args.confirm)
            _print_json(result.to_dict(), pretty=args.pretty)
            return result.exit_code
        if args.command == "reconcile":
            result = service.reconcile(only=args.receipt_id)
            _print_json(result, pretty=args.pretty)
            return int(result.get("exit_code", 0))
        if args.command == "resolve":
            outcome = service.resolve(
                receipt_id=args.receipt_id,
                receipt_uuid=args.uuid,
                confirm=args.confirm,
            )
            exit_code = 0 if outcome.status == "created" else 6
            _print_json(
                {"ok": outcome.status == "created", "receipt": outcome.to_dict(), "exit_code": exit_code},
                pretty=args.pretty,
            )
            return exit_code
        if args.command == "fetch":
            outcome = service.fetch(receipt_id=args.receipt_id)
            exit_code = 0 if outcome.status == "created" else 6
            _print_json(
                {"ok": outcome.status == "created", "receipt": outcome.to_dict(), "exit_code": exit_code},
                pretty=args.pretty,
            )
            return exit_code
        if args.command == "reset":
            if not args.confirm:
                from .errors import ConfirmationRequiredError

                raise ConfirmationRequiredError("Для сброса позиции нужен --confirm.")
            result = service.reset(
                receipt_id=args.receipt_id,
                reason=args.reason,
                force=args.force,
                confirm=args.confirm,
            )
            _print_json(result, pretty=args.pretty)
            return 0
        raise PlanValidationError(f"Неизвестная команда: {args.command}")
    finally:
        gateway.close()
        journal.close()


def _auth_login(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    gateway = build_gateway(config)
    try:
        phone = args.phone or config.phone
        if not phone:
            phone = _read_line("Телефон: ")
        challenge = gateway.request_sms_code(phone)
        expire_in = getattr(challenge, "expire_in", None)
        suffix = f" Код действует {expire_in} сек." if expire_in else ""
        sys.stderr.write(f"SMS отправлен.{suffix}\n")
        code = getpass.getpass("SMS-код: ")
        profile = gateway.auth_by_sms(phone, challenge.challenge_token, code)
        ensure_expected_inn(gateway, config)
        inn = getattr(profile, "inn", None) or gateway.inn
        _print_json(
            {
                "ok": True,
                "status": "authenticated",
                "inn_masked": mask_inn(inn),
                "phone_masked": mask_phone(phone),
                "session_file": str(config.session_file),
            },
            pretty=args.pretty,
        )
        return 0
    finally:
        gateway.close()


def _auth_status(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    gateway = build_gateway(config)
    try:
        ensure_expected_inn(gateway, config)
        profile = gateway.get_user_profile()
        inn = getattr(profile, "inn", None) or gateway.inn
        phone = getattr(profile, "phone", None) or config.phone
        _print_json(
            {
                "ok": True,
                "authenticated": True,
                "inn_masked": mask_inn(inn),
                "phone_masked": mask_phone(phone),
                "session_file": str(config.session_file),
            },
            pretty=args.pretty,
        )
        return 0
    finally:
        gateway.close()


def _auth_logout(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    gateway = build_gateway(config)
    try:
        gateway.clear_session()
        _print_json({"ok": True, "status": "logged_out"}, pretty=args.pretty)
        return 0
    finally:
        gateway.close()


def _auth_browser(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    if not hasattr(args, "timeout") or args.timeout <= 0:
        raise AuthRequiredError("--timeout должен быть положительным числом.")
    from .browser_auth import import_session_from_browser

    summary = import_session_from_browser(config, timeout_seconds=args.timeout)
    gateway = build_gateway(config)
    try:
        profile = gateway.get_user_profile()
        actual_inn = getattr(profile, "inn", None) or gateway.inn
        expected = config.expected_inn or config.seller_inn
        if expected and actual_inn and str(actual_inn) != str(expected):
            gateway.clear_session()
            raise AuthRequiredError(
                "Сессия принадлежит другому пользователю; импорт отменён.",
                code="inn_mismatch",
                details={"expected_inn": mask_inn(expected), "actual_inn": mask_inn(actual_inn)},
            )
        _print_json(
            {
                "ok": True,
                "status": "session_imported",
                "inn_masked": mask_inn(actual_inn),
                "phone_masked": mask_phone(getattr(profile, "phone", None) or config.phone),
                "session_file": summary["session_file"],
            },
            pretty=args.pretty,
        )
        return 0
    finally:
        gateway.close()


def _plan_command(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    plan = load_plan(args.plan, config.tz)
    if args.plan_command == "show":
        _print_json(
            {
                "ok": True,
                "summary": plan.to_summary(),
                "receipts": [receipt.to_summary() for receipt in plan.receipts],
            },
            pretty=args.pretty,
        )
    else:
        _print_json({"ok": True, "summary": plan.to_summary()}, pretty=args.pretty)
    return 0


def _status_command(args: argparse.Namespace) -> int:
    config, plan = _load(args)
    journal = Journal(config.journal_db)
    try:
        service = ReceiptService(config, plan, journal, gateway=None)
        result = service.status()
        _print_json(result, pretty=args.pretty)
        return int(result.get("exit_code", 0))
    finally:
        journal.close()


def _export_command(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    if args.year is not None:
        if args.date_from is not None or args.date_to is not None:
            raise PlanValidationError(
                "Укажите либо --year, либо пару --from/--to, но не всё сразу."
            )
        try:
            date_from = date(args.year, 1, 1)
            date_to = date(args.year, 12, 31)
        except ValueError as exc:
            raise PlanValidationError(f"Некорректный год: {args.year}.") from exc
        default_output = config.receipts_dir / f"export-{args.year}"
    else:
        if args.date_from is None or args.date_to is None:
            raise PlanValidationError(
                "Нужно указать --year или оба параметра --from и --to."
            )
        date_from = args.date_from
        date_to = args.date_to
        default_output = config.receipts_dir / f"export-{date_from:%Y%m%d}-{date_to:%Y%m%d}"
    if date_from > date_to:
        raise PlanValidationError("--from не может быть позже --to.")
    if args.delay < 0:
        raise PlanValidationError("--delay не может быть отрицательным.")
    output = args.output if args.output is not None else default_output
    if not output.is_absolute():
        output = config.project_root / output
    gateway = build_gateway(config)
    try:
        exporter = ReceiptExporter(config, gateway, delay=args.delay, force=args.force)
        result = exporter.export(date_from=date_from, date_to=date_to, output=output)
        _print_json(result, pretty=args.pretty)
        return int(result.get("exit_code", 0))
    finally:
        gateway.close()


def _dispatch(args: argparse.Namespace) -> int:
    if args.command == "auth":
        if args.auth_command == "login":
            return _auth_login(args)
        if args.auth_command == "status":
            return _auth_status(args)
        if args.auth_command == "logout":
            return _auth_logout(args)
        if args.auth_command == "browser":
            return _auth_browser(args)
        raise PlanValidationError(f"Неизвестная команда auth: {args.auth_command}")
    if args.command == "plan":
        return _plan_command(args)
    if args.command == "export":
        return _export_command(args)
    if args.command == "status":
        return _status_command(args)
    return _journal_command(args)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return _dispatch(args)
    except ToolError as exc:
        _print_json(json_error_payload(exc), pretty=args.pretty, stream=sys.stderr)
        return exc.exit_code
    except KeyboardInterrupt:
        _print_json(
            {"ok": False, "error": {"code": "interrupted", "message": "Операция прервана."}},
            pretty=getattr(args, "pretty", False),
            stream=sys.stderr,
        )
        return 130
    except Exception as exc:  # noqa: BLE001
        _print_json(
            json_error_payload(exc),
            pretty=getattr(args, "pretty", False),
            stream=sys.stderr,
        )
        return 1
