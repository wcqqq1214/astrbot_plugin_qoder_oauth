"""AstrBot entry point for the Qoder subscription plugin."""

from __future__ import annotations

from typing import Any

from astrbot.api import AstrBotConfig
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, register

from .src import login, messages, runtime, usage, web_api
from .src.provider import ProviderQoder

__all__ = ["ProviderQoder", "Qoder_OAuth_Plugin"]


async def _resolve_reply_language(plugin_obj: Any, event: AstrMessageEvent) -> str:
    context = getattr(plugin_obj, "context", None) or runtime.get_context()
    return await messages.resolve_language(
        context, getattr(event, "unified_msg_origin", None)
    )


@register(
    "astrbot_plugin_qoder_oauth",
    "wcqqq1214",
    "用 Qoder 订阅在 AstrBot 聊天，无需 API Key。",
    "0.1.0",
)
class Qoder_OAuth_Plugin(Star):
    def __init__(
        self,
        context: Context,
        config: AstrBotConfig | None = None,
    ) -> None:
        super().__init__(context)
        self.config = config if config is not None else AstrBotConfig()
        runtime.configure(context, self.config)
        web_api.register_routes(self.context)

    async def initialize(self) -> None:
        """Consolidate account storage and reload models kept across reloads."""
        await runtime.initialize(self.context)

    @filter.command("qoder_usage")
    async def qoder_usage(self, event: AstrMessageEvent) -> None:
        """Show the remaining subscription quota for the selected account."""
        reply_language = await _resolve_reply_language(self, event)
        with messages.use_language(reply_language):
            await usage.handle_usage(self.context, event)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("qoder_login")
    async def qoder_login(
        self,
        event: AstrMessageEvent,
        action: str | None = None,
        value: str | None = None,
    ) -> None:
        """Sign in from an administrator private chat.

        ``/qoder_login pat <token>`` uses a Personal Access Token,
        ``/qoder_login device`` starts the browser device flow, and
        ``/qoder_login cancel`` stops a login that is still waiting.
        """
        reply_language = await _resolve_reply_language(self, event)
        with messages.use_language(reply_language):
            await login.handle_login(event, action, value)

    async def terminate(self) -> None:
        """Stop pending logins and remove hooks during plugin unload."""
        await login.terminate()
        runtime.terminate()
