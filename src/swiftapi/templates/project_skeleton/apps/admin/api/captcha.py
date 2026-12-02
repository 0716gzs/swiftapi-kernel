"""验证码接口：前端先取题，登录时回传 id + 答案。"""

from __future__ import annotations

from swiftapi.core.http import Router

from __PROJECT__.apps.admin.schema.captcha import CaptchaOut
from __PROJECT__.apps.admin.service.captcha_service import issue_captcha

router = Router(prefix="/captcha", tags=("admin",))


@router.get("", summary="获取验证码", response_model=CaptchaOut, include_in_schema=False)
async def get_captcha() -> CaptchaOut:
    captcha_id, question = issue_captcha()
    return CaptchaOut(captcha_id=captcha_id, question=question)
