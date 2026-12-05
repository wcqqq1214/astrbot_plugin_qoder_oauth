"""Chat replies in the configured language or AstrBot's system locale.

When ``chat_language`` is ``"auto"``, handlers follow AstrBot's server-side
system locale via ``context.get_locale(umo)`` when available and fall back to
``DEFAULT_LANGUAGE``. The Plugin View follows the dashboard locale instead.
"""

from __future__ import annotations

import inspect
import math
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

AUTO_LANGUAGE = "auto"
DEFAULT_LANGUAGE = "zh-CN"
LANGUAGES = ("zh-CN", "en-US", "ru-RU", "ja-JP")
_PRIMARY_LANGUAGE_MAP = {
    "zh": "zh-CN",
    "en": "en-US",
    "ru": "ru-RU",
    "ja": "ja-JP",
}
_language = DEFAULT_LANGUAGE
_follow_system_locale = False
_session_language: ContextVar[str | None] = ContextVar(
    "qoder_oauth_chat_language", default=None
)

_CATALOGUE: dict[str, dict[str, str]] = {
    "zh-CN": {
        "error.empty_reply": "Qoder 返回了空回复，请重试。",
        "error.media_unsupported": "Qoder 插件暂不支持语音输入，请发送文字或图片。",
        "error.model_unknown": "Qoder 的模型目录里没有「{model}」，请在模型配置中重新获取模型列表。",
        "login.delete_pat_message": "请立即删除包含 PAT 的那条消息。",
        "error.reauth_required": "登录凭据已失效，请在插件详情页重新登录。",
        "error.plan_unsupported": "Qoder 拒绝了请求：当前账号或套餐可能不支持该模型。",
        "error.quota_exhausted": "当前账号的额度窗口已用尽，请等待重置或切换其他账号。",
        "error.upstream": "Qoder 请求失败，请稍后重试。",
        "error.pat_refused": "Qoder 拒绝了该 PAT，请确认它仍然有效且创建于 qoder.com。",
        "error.refresh_refused": "Qoder 拒绝了刷新令牌，请重新登录。",
        "error.identity": "Qoder 未返回该账号的用户 ID，无法签名请求。",
        "error.device_timeout": "Qoder 登录在完成授权前已超时，请重新发起登录。",
        "usage.title": "Qoder 订阅额度：",
        "usage.plan": "套餐：{plan}",
        "usage.line": "· {name}：已用 {used} / {total} {unit}，剩余 {remaining}",
        "usage.reset": "，重置 {when}",
        "usage.expires": "，到期 {when}",
        "usage.exhausted": "状态：额度已用尽，等待重置。",
        "usage.enterprise": "当前账号为企业版，接口未返回额度池。",
        "usage.cooldown": "Qoder 账号额度冷却中{reset}。",
        "usage.reauth_required": "凭据已失效，请在插件详情页重新登录。",
        "usage.unsupported": "凭据格式不受支持，请升级插件后重新登录。",
        "usage.incompatible": "AstrBot 版本不兼容，账号操作已暂停，请查看启动日志。",
        "usage.invalid": "无法读取登录凭据，请在插件详情页重新登录。",
        "usage.failed": "额度查询失败，请稍后重试。",
        "usage.select_model": "请先选择 Qoder Subscribe 模型。",
        "login.private_only": "/qoder_login 仅限管理员私聊使用。",
        "login.in_progress": "已有登录正在进行，请先完成或发送 /qoder_login cancel 取消。",
        "login.instructions": "在浏览器中打开链接并完成授权：\n{url}\n授权后账号将自动保存。",
        "login.expired": "登录等待超时，请重新开始。",
        "login.failed": "Qoder 登录失败：{reason}",
        "login.cancelled": "已取消登录。",
        "login.saving": "已授权，正在保存账号，请稍候。",
        "login.nothing_to_cancel": "没有进行中的登录。",
        "login.usage": "用法：/qoder_login pat <PAT> 使用 PAT 登录；/qoder_login device 设备流登录；/qoder_login cancel 取消登录。",
        "login.save_failed": "登录失败，请重试。",
        "login.success": "登录成功，已添加账号 {name}（{id}）。",
        "login.reason.pat_refused": "Qoder 拒绝了该 PAT",
        "login.reason.identity_unavailable": "Qoder 未返回账号的用户 ID",
        "login.reason.network_error": "网络请求失败",
        "login.reason.login_failed": "登录失败",
        "login.reason.account_mismatch": "该登录属于另一个 Qoder 账号，未覆盖已保存的账号。",
        "stream.interrupted": "回复输出中断，请重试。",
        "provider.disabled": "当前账号已停用，请在插件详情页启用或切换其他账号。",
        "provider.not_logged_in": "账号未登录，请先在插件详情页登录。",
        "provider.reauth_required": "登录凭据已失效，请在插件详情页重新登录。",
        "provider.attempt_limit": "登录凭据已刷新，但本次请求的尝试次数已用完，请重试。",
        "provider.refresh_failed": "刷新登录凭据失败，请稍后重试。",
        "provider.save_failed": "无法保存刷新后的凭据，请检查配置目录写权限。",
        "provider.source_error": "当前账号配置已变更或不可用，请重试或在插件详情页检查账号状态。",
        "provider.no_response": "未收到完整回复，请重试。",
        "provider.routing_exhausted": "当前没有可用的 Qoder 账号。",
        "provider.routing_timeout": "自动回退超时，暂无可用账号。",
        "provider.routing_attempt_limit": "已达自动回退重试上限，暂无可用账号。",
        "provider.routing_detail": "{summary}（{details}）",
        "provider.reason.disabled": "已停用",
        "provider.reason.cooling": "额度冷却中",
        "provider.reason.reauth_required": "需重新登录",
        "provider.reason.not_logged_in": "未登录",
        "provider.reason.invalid_credentials": "凭据无效",
        "provider.reason.temporary": "临时故障",
        "provider.reason.rate_limit": "请求受限",
        "provider.reason.duplicate_account": "重复账号",
        "provider.reason.attempt_limit": "达到重试上限",
    },
    "en-US": {
        "error.empty_reply": "Qoder returned an empty reply. Try again.",
        "error.media_unsupported": "This plugin does not accept audio input. Send text or images.",
        "error.model_unknown": 'Qoder\'s catalogue has no model named "{model}". Fetch the model list again in the model settings.',
        "login.delete_pat_message": "Delete the message that contains the PAT now.",
        "error.reauth_required": "Session expired. Sign in again on the plugin page.",
        "error.plan_unsupported": "Qoder refused the request: this model may not be included in the account's plan.",
        "error.quota_exhausted": "The quota window for this account is used up. Wait for it to reset, or switch to another account.",
        "error.upstream": "The Qoder request failed. Try again later.",
        "error.pat_refused": "Qoder refused the Personal Access Token. Check that it is still valid and was created on qoder.com.",
        "error.refresh_refused": "Qoder refused the refresh token. Sign in again.",
        "error.identity": "Qoder did not report a user id for this account, so no request can be signed.",
        "error.device_timeout": "The Qoder sign-in timed out before it was authorized. Start it again.",
        "usage.title": "Qoder subscription quota:",
        "usage.plan": "Plan: {plan}",
        "usage.line": "· {name}: {used} / {total} {unit} used, {remaining} left",
        "usage.reset": ", resets {when}",
        "usage.expires": ", expires {when}",
        "usage.exhausted": "Status: quota used up, waiting for reset.",
        "usage.enterprise": "This is an enterprise account; the endpoint reports no credit pools.",
        "usage.cooldown": "The Qoder account's quota is cooling down{reset}.",
        "usage.reauth_required": "Session expired. Sign in again on the plugin page.",
        "usage.unsupported": "Unsupported credential format. Update the plugin and sign in again.",
        "usage.incompatible": "Incompatible AstrBot version; account operations are paused. Check startup logs.",
        "usage.invalid": "Saved credentials could not be read. Sign in again on the plugin page.",
        "usage.failed": "Could not load quota. Try again later.",
        "usage.select_model": "Select a Qoder Subscribe model first.",
        "login.private_only": "/qoder_login can only be used in an admin private chat.",
        "login.in_progress": "A login is already in progress. Finish it or send /qoder_login cancel.",
        "login.instructions": "Open this link in a browser and authorize:\n{url}\nThe account will be saved automatically once authorized.",
        "login.expired": "The sign-in timed out. Start it again.",
        "login.failed": "Qoder login failed: {reason}",
        "login.cancelled": "Login cancelled.",
        "login.saving": "Authorized. Saving account, please wait.",
        "login.nothing_to_cancel": "No login in progress.",
        "login.usage": "Usage: /qoder_login pat <PAT> to sign in with a PAT; /qoder_login device for the device flow; /qoder_login cancel to cancel.",
        "login.save_failed": "Login failed. Try again.",
        "login.success": "Signed in and added account {name} ({id}).",
        "login.reason.pat_refused": "Qoder refused the PAT",
        "login.reason.identity_unavailable": "Qoder did not report a user id",
        "login.reason.network_error": "the network request failed",
        "login.reason.login_failed": "login failed",
        "login.reason.account_mismatch": "That sign-in belongs to a different Qoder account; the saved account was left unchanged.",
        "stream.interrupted": "Reply interrupted. Please try again.",
        "provider.disabled": "This account is disabled. Enable it on the plugin page or switch accounts.",
        "provider.not_logged_in": "Account not signed in. Sign in on the plugin page first.",
        "provider.reauth_required": "Session expired. Sign in again on the plugin page.",
        "provider.attempt_limit": "Login credentials were refreshed, but this request used all its attempts. Try again.",
        "provider.refresh_failed": "Could not refresh login credentials. Try again shortly.",
        "provider.save_failed": "Could not save refreshed credentials. Check write permissions for the config directory.",
        "provider.source_error": "The selected account changed or is unavailable. Try again or check the plugin page.",
        "provider.no_response": "Incomplete response from Qoder. Try again.",
        "provider.routing_exhausted": "No configured Qoder account is currently available.",
        "provider.routing_timeout": "Automatic fallback timed out with no available Qoder account.",
        "provider.routing_attempt_limit": "Automatic fallback reached its retry limit with no available Qoder account.",
        "provider.routing_detail": "{summary} ({details})",
        "provider.reason.disabled": "disabled",
        "provider.reason.cooling": "cooling down",
        "provider.reason.reauth_required": "sign-in expired",
        "provider.reason.not_logged_in": "not signed in",
        "provider.reason.invalid_credentials": "invalid login",
        "provider.reason.temporary": "temporary error",
        "provider.reason.rate_limit": "rate limited",
        "provider.reason.duplicate_account": "duplicate account",
        "provider.reason.attempt_limit": "attempt limit reached",
    },
    "ru-RU": {
        "error.empty_reply": "Qoder вернул пустой ответ. Повторите попытку.",
        "error.media_unsupported": "Этот плагин не принимает аудио. Отправляйте текст или изображения.",
        "error.model_unknown": "В каталоге Qoder нет модели «{model}». Обновите список моделей в настройках модели.",
        "login.delete_pat_message": "Удалите сообщение с PAT.",
        "error.reauth_required": "Сеанс истёк. Войдите снова на странице плагина.",
        "error.plan_unsupported": "Qoder отклонил запрос: эта модель может не входить в тариф аккаунта.",
        "error.quota_exhausted": "Окно лимита этого аккаунта исчерпано. Дождитесь сброса или выберите другой аккаунт.",
        "error.upstream": "Запрос к Qoder завершился ошибкой. Повторите попытку позже.",
        "error.pat_refused": "Qoder отклонил персональный токен. Проверьте, что он действителен и создан на qoder.com.",
        "error.refresh_refused": "Qoder отклонил токен обновления. Войдите снова.",
        "error.identity": "Qoder не вернул идентификатор пользователя для этого аккаунта, запрос нельзя подписать.",
        "error.device_timeout": "Время ожидания входа в Qoder истекло до подтверждения. Начните вход заново.",
        "usage.title": "Лимит подписки Qoder:",
        "usage.plan": "Тариф: {plan}",
        "usage.line": "· {name}: использовано {used} / {total} {unit}, осталось {remaining}",
        "usage.reset": ", сброс {when}",
        "usage.expires": ", истекает {when}",
        "usage.exhausted": "Статус: лимит исчерпан, ожидание сброса.",
        "usage.enterprise": "Это корпоративный аккаунт; сервис не сообщает пулы лимитов.",
        "usage.cooldown": "Лимит аккаунта Qoder восстанавливается{reset}.",
        "usage.reauth_required": "Сеанс истёк. Войдите снова на странице плагина.",
        "usage.unsupported": "Формат данных входа не поддерживается. Обновите плагин и войдите снова.",
        "usage.incompatible": "Несовместимая версия AstrBot; операции с аккаунтами приостановлены. Проверьте журнал запуска.",
        "usage.invalid": "Не удалось прочитать данные входа. Войдите снова на странице плагина.",
        "usage.failed": "Не удалось загрузить лимит. Повторите попытку позже.",
        "usage.select_model": "Сначала выберите модель Qoder Subscribe.",
        "login.private_only": "/qoder_login доступен только в личном чате администратора.",
        "login.in_progress": "Вход уже выполняется. Завершите его или отправьте /qoder_login cancel.",
        "login.instructions": "Откройте ссылку в браузере и подтвердите доступ:\n{url}\nПосле подтверждения аккаунт сохранится автоматически.",
        "login.expired": "Время ожидания входа истекло. Начните снова.",
        "login.failed": "Не удалось войти в Qoder: {reason}",
        "login.cancelled": "Вход отменён.",
        "login.saving": "Доступ подтверждён, сохраняем аккаунт.",
        "login.nothing_to_cancel": "Нет активного входа.",
        "login.usage": "Использование: /qoder_login pat <PAT> — вход по PAT; /qoder_login device — вход через устройство; /qoder_login cancel — отменить.",
        "login.save_failed": "Не удалось войти. Повторите попытку.",
        "login.success": "Вход выполнен, добавлен аккаунт {name} ({id}).",
        "login.reason.pat_refused": "Qoder отклонил PAT",
        "login.reason.identity_unavailable": "Qoder не вернул идентификатор пользователя",
        "login.reason.network_error": "сетевой запрос завершился ошибкой",
        "login.reason.login_failed": "не удалось войти",
        "login.reason.account_mismatch": "Этот вход принадлежит другому аккаунту Qoder; сохранённый аккаунт не изменён.",
        "stream.interrupted": "Ответ прервался. Повторите попытку.",
        "provider.disabled": "Этот аккаунт отключён. Включите его на странице плагина или выберите другой.",
        "provider.not_logged_in": "Вход в аккаунт не выполнен. Сначала войдите на странице плагина.",
        "provider.reauth_required": "Сеанс входа истёк. Войдите снова на странице плагина.",
        "provider.attempt_limit": "Данные входа обновлены, но в этом запросе исчерпаны все попытки. Повторите попытку.",
        "provider.refresh_failed": "Не удалось обновить данные входа. Повторите попытку позже.",
        "provider.save_failed": "Не удалось сохранить обновлённые данные входа. Проверьте права на запись в каталог конфигурации.",
        "provider.source_error": "Выбранный аккаунт изменился или недоступен. Повторите запрос или проверьте страницу плагина.",
        "provider.no_response": "Получен неполный ответ от Qoder. Повторите попытку.",
        "provider.routing_exhausted": "Нет доступных аккаунтов Qoder.",
        "provider.routing_timeout": "Превышено время ожидания автоперехода: нет доступных аккаунтов.",
        "provider.routing_attempt_limit": "Достигнут лимит попыток автоперехода: нет доступных аккаунтов.",
        "provider.routing_detail": "{summary} ({details})",
        "provider.reason.disabled": "отключён",
        "provider.reason.cooling": "восстановление лимита",
        "provider.reason.reauth_required": "требуется повторный вход",
        "provider.reason.not_logged_in": "не выполнен вход",
        "provider.reason.invalid_credentials": "неверные данные входа",
        "provider.reason.temporary": "временная ошибка",
        "provider.reason.rate_limit": "ограничение частоты",
        "provider.reason.duplicate_account": "дубликат аккаунта",
        "provider.reason.attempt_limit": "лимит попыток",
    },
    "ja-JP": {
        "error.empty_reply": "Qoder が空の応答を返しました。再試行してください。",
        "error.media_unsupported": "このプラグインは音声入力を受け付けません。テキストまたは画像を送信してください。",
        "error.model_unknown": "Qoder のカタログに「{model}」はありません。モデル設定でモデル一覧を取得し直してください。",
        "login.delete_pat_message": "PAT を含むメッセージをすぐに削除してください。",
        "error.reauth_required": "セッションの有効期限が切れました。プラグインページで再ログインしてください。",
        "error.plan_unsupported": "Qoder がリクエストを拒否しました。このモデルはアカウントのプランに含まれていない可能性があります。",
        "error.quota_exhausted": "このアカウントの利用枠は使い切られました。リセットを待つか、別のアカウントに切り替えてください。",
        "error.upstream": "Qoder へのリクエストが失敗しました。後で再試行してください。",
        "error.pat_refused": "Qoder が PAT を拒否しました。有効であり、qoder.com で作成されたものであることを確認してください。",
        "error.refresh_refused": "Qoder がリフレッシュトークンを拒否しました。再ログインしてください。",
        "error.identity": "Qoder がこのアカウントのユーザー ID を返さなかったため、リクエストに署名できません。",
        "error.device_timeout": "Qoder へのサインインが承認前にタイムアウトしました。やり直してください。",
        "usage.title": "Qoder サブスクリプションの利用枠：",
        "usage.plan": "プラン：{plan}",
        "usage.line": "・{name}：使用 {used} / {total} {unit}、残り {remaining}",
        "usage.reset": "、{when} にリセット",
        "usage.expires": "、{when} に期限切れ",
        "usage.exhausted": "状態：利用上限に達しました。リセット待ちです。",
        "usage.enterprise": "このアカウントは法人版のため、利用枠プールは返されません。",
        "usage.cooldown": "Qoder アカウントの利用枠はクールダウン中です{reset}。",
        "usage.reauth_required": "セッションの有効期限が切れました。プラグインページで再ログインしてください。",
        "usage.unsupported": "認証情報の形式が未対応です。プラグインを更新して再ログインしてください。",
        "usage.incompatible": "AstrBot のバージョンに互換性がないため、アカウント操作を停止しました。起動ログを確認してください。",
        "usage.invalid": "ログイン情報を読み取れません。プラグインページで再ログインしてください。",
        "usage.failed": "利用枠を取得できませんでした。後で再試行してください。",
        "usage.select_model": "先に Qoder Subscribe のモデルを選択してください。",
        "login.private_only": "/qoder_login は管理者の個人チャットでのみ使用できます。",
        "login.in_progress": "ログインが進行中です。完了するか /qoder_login cancel でキャンセルしてください。",
        "login.instructions": "ブラウザでリンクを開いて認可してください：\n{url}\n認可が完了するとアカウントは自動的に保存されます。",
        "login.expired": "ログインの待ち時間がタイムアウトしました。やり直してください。",
        "login.failed": "Qoder へのログインに失敗しました：{reason}",
        "login.cancelled": "ログインをキャンセルしました。",
        "login.saving": "認可完了。アカウントを保存しています。",
        "login.nothing_to_cancel": "進行中のログインはありません。",
        "login.usage": "使い方：/qoder_login pat <PAT> で PAT ログイン、/qoder_login device でデバイスフロー、/qoder_login cancel でキャンセル。",
        "login.save_failed": "ログインに失敗しました。再試行してください。",
        "login.success": "ログインしました。アカウント {name}（{id}）を追加しました。",
        "login.reason.pat_refused": "Qoder が PAT を拒否しました",
        "login.reason.identity_unavailable": "Qoder がユーザー ID を返しませんでした",
        "login.reason.network_error": "ネットワーク要求に失敗しました",
        "login.reason.login_failed": "ログインに失敗しました",
        "login.reason.account_mismatch": "このサインインは別の Qoder アカウントのものです。保存済みアカウントは変更していません。",
        "stream.interrupted": "応答が中断されました。再試行してください。",
        "provider.disabled": "このアカウントは無効です。プラグインページで有効にするか、別のアカウントに切り替えてください。",
        "provider.not_logged_in": "ログインしていません。先にプラグインページでログインしてください。",
        "provider.reauth_required": "ログインの有効期限が切れました。プラグインページで再ログインしてください。",
        "provider.attempt_limit": "ログイン情報を更新しましたが、このリクエストでは試行回数を使い切りました。再試行してください。",
        "provider.refresh_failed": "ログイン情報を更新できませんでした。しばらくしてから再試行してください。",
        "provider.save_failed": "更新した認証情報を保存できませんでした。設定ディレクトリの書き込み権限を確認してください。",
        "provider.source_error": "選択中のアカウントが変更されたか利用できません。再試行するかプラグインページを確認してください。",
        "provider.no_response": "Qoder から完全な応答が返されませんでした。再試行してください。",
        "provider.routing_exhausted": "利用可能な Qoder アカウントがありません。",
        "provider.routing_timeout": "自動切替がタイムアウトし、利用可能なアカウントが見つかりませんでした。",
        "provider.routing_attempt_limit": "自動切替の再試行上限に達し、利用可能なアカウントがありません。",
        "provider.routing_detail": "{summary}（{details}）",
        "provider.reason.disabled": "無効",
        "provider.reason.cooling": "クールダウン中",
        "provider.reason.reauth_required": "要再ログイン",
        "provider.reason.not_logged_in": "未ログイン",
        "provider.reason.invalid_credentials": "認証情報無効",
        "provider.reason.temporary": "一時的なエラー",
        "provider.reason.rate_limit": "レート制限",
        "provider.reason.duplicate_account": "重複アカウント",
        "provider.reason.attempt_limit": "再試行上限",
    },
}

_MONTHS_EN = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)
_MONTHS_RU = (
    "янв.",
    "февр.",
    "мар.",
    "апр.",
    "мая",
    "июн.",
    "июл.",
    "авг.",
    "сент.",
    "окт.",
    "нояб.",
    "дек.",
)


def normalize_language(value: Any) -> str:
    """Normalize a locale string to a supported catalogue key."""
    if not isinstance(value, str):
        return DEFAULT_LANGUAGE
    cleaned = value.strip()
    if cleaned in _CATALOGUE:
        return cleaned
    primary = cleaned.replace("_", "-").split("-", 1)[0].lower()
    return _PRIMARY_LANGUAGE_MAP.get(primary, DEFAULT_LANGUAGE)


def set_language(language: Any) -> None:
    """Choose the chat language; ``auto`` tracks AstrBot's system locale."""
    global _language, _follow_system_locale
    if language == AUTO_LANGUAGE:
        _follow_system_locale = True
        _language = DEFAULT_LANGUAGE
        return
    _follow_system_locale = False
    _language = language if language in _CATALOGUE else DEFAULT_LANGUAGE


def is_auto() -> bool:
    """Return whether replies follow AstrBot's system locale."""
    return _follow_system_locale


def language() -> str:
    return _session_language.get() or _language


@contextmanager
def use_language(lang: str | None) -> Iterator[None]:
    """Scope replies inside the current coroutine/task to ``lang``."""
    if lang is None:
        yield
        return
    token = _session_language.set(normalize_language(lang))
    try:
        yield
    finally:
        _session_language.reset(token)


async def resolve_language(context: Any, umo: Any = None) -> str:
    """Resolve the reply language for a session, respecting ``auto`` mode."""
    if not _follow_system_locale:
        return _language
    getter = getattr(context, "get_locale", None)
    if not callable(getter):
        return _language
    try:
        result = getter(umo) if isinstance(umo, str) and umo else getter()
        if inspect.isawaitable(result):
            result = await result
    except Exception:  # noqa: BLE001 - fall back cleanly on incompatible hosts
        return _language
    return normalize_language(result)


def has(key: str) -> bool:
    """Whether the catalogue defines ``key`` in the default language."""
    return key in _CATALOGUE[DEFAULT_LANGUAGE]


def text(key: str, *, lang: str | None = None, **values: Any) -> str:
    effective = normalize_language(lang) if lang is not None else language()
    template = _CATALOGUE[effective].get(key) or _CATALOGUE[DEFAULT_LANGUAGE][key]
    return template.format(**values) if values else template


def format_datetime(moment: datetime, now: datetime, *, lang: str | None = None) -> str:
    """Write a reset time the way each chat language usually does."""
    effective = normalize_language(lang) if lang is not None else language()
    same_year = moment.year == now.year
    clock = f"{moment:%H:%M}"
    if effective == "en-US":
        date = f"{_MONTHS_EN[moment.month - 1]} {moment.day}"
        return f"{date} {clock}" if same_year else f"{date}, {moment.year} {clock}"
    if effective == "ru-RU":
        date = f"{moment.day} {_MONTHS_RU[moment.month - 1]}"
        return f"{date} {clock}" if same_year else f"{moment.year} г. {date} {clock}"
    date = f"{moment.month}月{moment.day}日"
    return f"{date} {clock}" if same_year else f"{moment.year}年{date} {clock}"


def format_reset(moment: datetime, now: datetime, *, lang: str | None = None) -> str:
    """The localized ``, resets <when>`` suffix for a reset timestamp."""
    return text("usage.reset", lang=lang, when=format_datetime(moment, now, lang=lang))


def format_expiry(moment: datetime, now: datetime, *, lang: str | None = None) -> str:
    """The localized ``, expires <when>`` suffix for an expiry timestamp."""
    return text(
        "usage.expires", lang=lang, when=format_datetime(moment, now, lang=lang)
    )


def format_cooldown(cooldown_until: float | None, *, lang: str | None = None) -> str:
    """Format a cooldown notice with an optional localized reset timestamp."""
    reset = ""
    if (
        not isinstance(cooldown_until, bool)
        and isinstance(cooldown_until, (int, float))
        and math.isfinite(cooldown_until)
    ):
        try:
            dt = datetime.fromtimestamp(cooldown_until, tz=UTC).astimezone()
            now = datetime.now(UTC).astimezone()
            reset = format_reset(dt, now, lang=lang)
        except (OSError, OverflowError, ValueError):
            reset = ""
    return text("usage.cooldown", lang=lang, reset=reset)


def format_routing_exhausted(
    reason: str,
    failures: tuple[tuple[str, str], ...] | list[tuple[str, str]],
    *,
    lang: str | None = None,
) -> str:
    """Format a localized summary when automatic account routing fails."""
    if reason == "startup_timeout":
        summary_key = "provider.routing_timeout"
    elif reason == "attempt_limit":
        summary_key = "provider.routing_attempt_limit"
    else:
        summary_key = "provider.routing_exhausted"
    summary = text(summary_key, lang=lang)
    if not failures:
        return summary
    entries = []
    for source, status in failures:
        reason_key = f"provider.reason.{status}"
        label = text(reason_key, lang=lang) if has(reason_key) else status
        entries.append(f"{source}: {label}")
    return text(
        "provider.routing_detail",
        lang=lang,
        summary=summary,
        details="; ".join(entries),
    )
