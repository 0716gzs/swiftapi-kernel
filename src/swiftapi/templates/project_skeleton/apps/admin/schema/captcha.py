"""验证码契约。"""

from __future__ import annotations

from swiftapi.core.validation.base import OutModel


class CaptchaOut(OutModel):
    captcha_id: str
    question: str
