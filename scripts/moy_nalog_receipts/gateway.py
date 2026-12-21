# -*- coding: utf-8 -*-
"""Шлюз к moy-nalog-api.

Здесь выполняется только преобразование моделей инструмента в модели
библиотеки и перевод её исключений в ошибки инструмента. Бизнес-логика
повторной выдачи находится в service.py.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from .config import AppConfig
from .errors import (
    ApiError,
    AuthRequiredError,
    DuplicateReceipt,
    GatewayReceiptUnknown,
    PlanValidationError,
)
from .plan import PlanReceipt


def _is_captcha_error(api_code: str | None, message: str) -> bool:
    haystack = f"{api_code or ''} {message or ''}".lower()
    return (
        "captcha" in haystack
        or "smartcaptcha" in haystack
        or ("validation.failed" in haystack and "верификац" in haystack)
    )


class MoyNalogGateway:
    def __init__(self, config: AppConfig) -> None:
        config.ensure_runtime_dirs()
        try:
            from moy_nalog import MoyNalogClientSync
        except ImportError as exc:
            raise ApiError(
                "Не установлена библиотека moy-nalog-api. "
                "Выполните: python -m pip install -r requirements.txt",
                code="dependency_missing",
            ) from exc

        self.config = config
        self._client = MoyNalogClientSync(
            session_file=str(config.session_file),
            timezone=config.timezone,
            timeout=config.timeout,
            max_retries=config.max_retries,
            strict_api_errors=config.strict_api_errors,
        )

    @property
    def is_authenticated(self) -> bool:
        return bool(self._client.is_authenticated)

    @property
    def inn(self) -> str | None:
        return self._client.inn

    def close(self) -> None:
        self._client.close()

    def request_sms_code(self, phone: str) -> Any:
        from moy_nalog import (
            InvalidSMSCodeError,
            MoyNalogError,
            SMSError,
            SMSRateLimitError,
        )

        try:
            return self._client.request_sms_code(phone)
        except SMSRateLimitError as exc:
            raise AuthRequiredError(
                "Слишком частый запрос SMS-кода. Подождите и повторите.",
                code="sms_rate_limit",
                details={"api_code": getattr(exc, "code", None)},
            ) from exc
        except InvalidSMSCodeError as exc:
            raise AuthRequiredError(
                "Неверный SMS-код.",
                code="invalid_sms_code",
                details={"api_code": getattr(exc, "code", None)},
            ) from exc
        except SMSError as exc:
            api_code = getattr(exc, "code", None)
            if _is_captcha_error(api_code, str(exc)):
                raise AuthRequiredError(
                    "ФНС требует Yandex SmartCaptcha для запроса SMS. "
                    "Используйте `auth browser` (вход через официальный сайт).",
                    code="sms_captcha_required",
                    details={"api_code": api_code},
                ) from exc
            raise AuthRequiredError(
                f"Ошибка SMS-авторизации: {exc}",
                code="sms_error",
                details={"api_code": api_code},
            ) from exc
        except MoyNalogError as exc:
            api_code = getattr(exc, "code", None)
            if _is_captcha_error(api_code, str(exc)):
                raise AuthRequiredError(
                    "ФНС требует Yandex SmartCaptcha для запроса SMS. "
                    "Используйте `auth browser` (вход через официальный сайт).",
                    code="sms_captcha_required",
                    details={"api_code": api_code},
                ) from exc
            raise AuthRequiredError(
                f"Ошибка запроса SMS: {exc}",
                code="sms_error",
                details={"api_code": api_code},
            ) from exc

    def auth_by_sms(self, phone: str, challenge_token: str, code: str) -> Any:
        from moy_nalog import (
            InvalidCredentialsError,
            InvalidSMSCodeError,
            MoyNalogError,
            SMSError,
            SMSRateLimitError,
            TokenExpiredError,
            AuthenticationError,
        )

        try:
            return self._client.auth_by_sms(phone, challenge_token, code)
        except InvalidSMSCodeError as exc:
            raise AuthRequiredError(
                "Неверный SMS-код.",
                code="invalid_sms_code",
                details={"api_code": getattr(exc, "code", None)},
            ) from exc
        except SMSRateLimitError as exc:
            raise AuthRequiredError(
                "Слишком частый запрос SMS-кода.",
                code="sms_rate_limit",
                details={"api_code": getattr(exc, "code", None)},
            ) from exc
        except SMSError as exc:
            raise AuthRequiredError(
                f"Ошибка подтверждения SMS: {exc}",
                code="sms_error",
                details={"api_code": getattr(exc, "code", None)},
            ) from exc
        except (AuthenticationError, InvalidCredentialsError, TokenExpiredError) as exc:
            raise AuthRequiredError(
                f"Не удалось авторизоваться: {exc}",
                code="auth_failed",
                details={"api_code": getattr(exc, "code", None)},
            ) from exc
        except MoyNalogError as exc:
            raise AuthRequiredError(
                f"Ошибка авторизации: {exc}",
                code="auth_failed",
                details={"api_code": getattr(exc, "code", None)},
            ) from exc

    def get_user_profile(self) -> Any:
        from moy_nalog import AuthenticationError, MoyNalogError

        try:
            return self._client.get_user_profile()
        except AuthenticationError as exc:
            raise AuthRequiredError(
                "Сессия недействительна. Выполните auth login.",
                code="not_authenticated",
                details={"api_code": getattr(exc, "code", None)},
            ) from exc
        except MoyNalogError as exc:
            raise ApiError(
                f"Не удалось получить профиль: {exc}",
                details={"api_code": getattr(exc, "code", None)},
            ) from exc

    def clear_session(self) -> None:
        self._client.clear_session()

    def create_receipt(self, receipt: PlanReceipt) -> Any:
        from moy_nalog import (
            AuthenticationError,
            Client,
            DuplicateReceiptError,
            IncomeType,
            InvalidCredentialsError,
            MoyNalogError,
            PaymentType,
            ReceiptCreationUnknownError,
            ServiceItem,
            TokenExpiredError,
            ValidationError,
        )

        try:
            items = [
                ServiceItem(name=item.name, amount=item.amount, quantity=item.quantity)
                for item in receipt.items
            ]
            client = Client(
                income_type=IncomeType(receipt.client.income_type),
                inn=receipt.client.inn,
                display_name=receipt.client.display_name,
                contact_phone=receipt.client.contact_phone,
            )
            return self._client.create_receipt_multi(
                items=items,
                client=client,
                payment_type=PaymentType(receipt.payment_type),
                operation_time=receipt.operation_time,
            )
        except DuplicateReceiptError as exc:
            raise DuplicateReceipt(
                str(exc) or "ФНС сообщила о дубликате чека.",
                payload=getattr(exc, "payload", None) or receipt.to_api_payload(),
                api_code=getattr(exc, "code", None),
                response=getattr(exc, "response", None),
            ) from exc
        except ReceiptCreationUnknownError as exc:
            raise GatewayReceiptUnknown(
                str(exc) or "Результат создания чека не подтверждён.",
                payload=getattr(exc, "payload", None) or receipt.to_api_payload(),
                api_code=getattr(exc, "code", None),
                response=getattr(exc, "response", None),
            ) from exc
        except (AuthenticationError, InvalidCredentialsError, TokenExpiredError) as exc:
            raise AuthRequiredError(
                "Сессия недействительна. Выполните auth login.",
                code="not_authenticated",
                details={"api_code": getattr(exc, "code", None)},
            ) from exc
        except ValidationError as exc:
            raise PlanValidationError(
                f"API отклонил данные чека до регистрации: {exc}",
                code="api_validation_error",
                details={"receipt_id": receipt.receipt_id, "api_code": getattr(exc, "code", None)},
            ) from exc
        except MoyNalogError as exc:
            # Консервативно: неизвестно, успел ли чек зарегистрироваться.
            raise GatewayReceiptUnknown(
                f"Неопределённый результат создания чека: {exc}",
                payload=receipt.to_api_payload(),
                api_code=getattr(exc, "code", None),
                response=getattr(exc, "response", None),
            ) from exc
        except Exception as exc:  # noqa: BLE001
            raise GatewayReceiptUnknown(
                f"Неожиданная ошибка создания чека: {exc}",
                payload=receipt.to_api_payload(),
                api_code=exc.__class__.__name__,
            ) from exc

    def find_candidates(self, payload: dict[str, Any]) -> list[Any]:
        from moy_nalog import AuthenticationError, MoyNalogError, ValidationError

        try:
            return list(self._client.find_receipt_candidates(payload))
        except AuthenticationError as exc:
            raise AuthRequiredError(
                "Сессия недействительна. Выполните auth login.",
                code="not_authenticated",
                details={"api_code": getattr(exc, "code", None)},
            ) from exc
        except ValidationError as exc:
            raise PlanValidationError(
                f"Некорректные данные для поиска кандидатов: {exc}",
                code="candidate_payload_invalid",
                details={"api_code": getattr(exc, "code", None)},
            ) from exc
        except MoyNalogError as exc:
            raise ApiError(
                f"Не удалось найти кандидатов: {exc}",
                details={"api_code": getattr(exc, "code", None)},
            ) from exc

    def list_incomes(
        self,
        *,
        from_date: datetime,
        to_date: datetime,
        offset: int = 0,
        limit: int = 50,
    ) -> dict[str, Any]:
        from moy_nalog import AuthenticationError, MoyNalogError, ValidationError

        try:
            incomes = self._client.get_incomes(
                from_date=from_date,
                to_date=to_date,
                offset=offset,
                limit=limit,
            )
        except AuthenticationError as exc:
            raise AuthRequiredError(
                "Сессия недействительна. Выполните auth login.",
                code="not_authenticated",
                details={"api_code": getattr(exc, "code", None)},
            ) from exc
        except ValidationError as exc:
            raise PlanValidationError(
                f"Некорректный период или параметры списка доходов: {exc}",
                code="income_list_invalid",
                details={"api_code": getattr(exc, "code", None)},
            ) from exc
        except MoyNalogError as exc:
            raise ApiError(
                f"Не удалось получить список доходов: {exc}",
                details={"api_code": getattr(exc, "code", None)},
            ) from exc

        items: list[dict[str, Any]] = []
        for receipt in getattr(incomes, "items", []) or []:
            if hasattr(receipt, "model_dump"):
                items.append(receipt.model_dump(mode="json"))
            elif isinstance(receipt, dict):
                items.append(dict(receipt))
        return {
            "items": items,
            "has_more": bool(getattr(incomes, "has_more", False)),
            "offset": int(getattr(incomes, "offset", offset)),
            "limit": int(getattr(incomes, "limit", limit)),
            "total": getattr(incomes, "total", None),
        }

    def get_receipt(self, receipt_uuid: str) -> dict[str, Any] | None:
        from moy_nalog import AuthenticationError, MoyNalogError

        try:
            data = self._client.get_receipt(receipt_uuid)
        except AuthenticationError as exc:
            raise AuthRequiredError(
                "Сессия недействительна. Выполните auth login.",
                code="not_authenticated",
                details={"api_code": getattr(exc, "code", None)},
            ) from exc
        except MoyNalogError as exc:
            raise ApiError(
                f"Не удалось получить чек {receipt_uuid}: {exc}",
                details={"api_code": getattr(exc, "code", None)},
            ) from exc
        return data if isinstance(data, dict) else None

    def download_receipt_raw(self, receipt_uuid: str, format: str = "json") -> bytes | None:
        from moy_nalog import AuthenticationError, MoyNalogError

        try:
            return self._client.download_receipt_raw(receipt_uuid, format)
        except AuthenticationError as exc:
            raise AuthRequiredError(
                "Сессия недействительна. Выполните auth login.",
                code="not_authenticated",
                details={"api_code": getattr(exc, "code", None)},
            ) from exc
        except MoyNalogError as exc:
            raise ApiError(
                f"Не удалось скачать {format} чека {receipt_uuid}: {exc}",
                details={"api_code": getattr(exc, "code", None)},
            ) from exc
